"""Resumable local orchestration for streamed OncoPrecision image processing.

This worker automates authorized per-image AIME/BCQE exploratory processing. It is
not a substitute for cohort training, patient grouping, protocol freeze or registry
result verification. VinDr patient-level training remains explicitly out of scope.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from typing import Any, Mapping

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    ProcessedAsset,
    SQLiteAssetRegistry,
    StreamingAssetEngine,
)
from oncoprecision.experiments.registry import ExperimentRegistry
from oncoprecision.training.streamed_bcqe import (
    PROCESSOR_VERSION,
    ExperimentArtifactWriter,
    StreamedBCQEImageProcessor,
)

_QUEUE_STATES = {"QUEUED", "RUNNING", "COMPLETED", "FAILED"}
_SAFE_REASON = re.compile(r"^[A-Z0-9_.:-]{1,120}$")


class AutonomousQueueError(RuntimeError):
    """Persistent queue state or lease invariant failed."""


class ResourceBudgetExceeded(RuntimeError):
    """Worker paused because the configured local disk budget would be exceeded."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _external_database_path(path: str | Path) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink():
        raise AutonomousQueueError("QUEUE_DATABASE_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    repository = Path(__file__).resolve().parents[3]
    try:
        resolved.relative_to(repository)
    except ValueError:
        return resolved
    raise AutonomousQueueError("QUEUE_DATABASE_MUST_BE_OUTSIDE_REPOSITORY")


def _job_key(experiment_id: str, run_id: str, asset_id: str, stage: str) -> str:
    material = "\x00".join((experiment_id, run_id, asset_id, stage)).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


@dataclass(frozen=True)
class QueueClaim:
    job_id: str
    experiment_id: str
    run_id: str
    asset_id: str
    stage: str
    model_version: str
    worker_id: str
    attempt_count: int
    max_attempts: int
    lease_expires_at: float


class AutonomousQueue:
    """SQLite-backed queue with atomic claims, expiring leases and retry history."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = _external_database_path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('QUEUED','RUNNING','COMPLETED','FAILED')),
                    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
                    max_attempts INTEGER NOT NULL CHECK(max_attempts >= 1),
                    available_at REAL NOT NULL,
                    lease_owner TEXT,
                    lease_expires_at REAL,
                    result_reference TEXT,
                    last_error_code TEXT,
                    created_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL,
                    UNIQUE(experiment_id,run_id,asset_id,stage)
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_claim
                    ON jobs(status,available_at,created_utc);
                CREATE TABLE IF NOT EXISTS job_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id),
                    from_state TEXT,
                    to_state TEXT NOT NULL,
                    worker_id TEXT,
                    reason_code TEXT,
                    created_utc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_job_events_job
                    ON job_events(job_id,event_id);
                """
            )

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        *,
        job_id: str,
        from_state: str | None,
        to_state: str,
        worker_id: str | None,
        reason_code: str | None,
    ) -> None:
        connection.execute(
            """INSERT INTO job_events(
                   job_id,from_state,to_state,worker_id,reason_code,created_utc
               ) VALUES(?,?,?,?,?,?)""",
            (job_id, from_state, to_state, worker_id, reason_code, _utc_now()),
        )

    def enqueue(
        self,
        *,
        experiment_id: str,
        run_id: str,
        asset_id: str,
        stage: str,
        model_version: str,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        for value, name in (
            (experiment_id, "EXPERIMENT_ID"),
            (run_id, "RUN_ID"),
            (asset_id, "ASSET_ID"),
            (stage, "STAGE"),
            (model_version, "MODEL_VERSION"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise AutonomousQueueError(f"{name}_REQUIRED")
        if (
            not isinstance(max_attempts, int)
            or isinstance(max_attempts, bool)
            or max_attempts < 1
        ):
            raise AutonomousQueueError("MAX_ATTEMPTS_INVALID")
        job_id = _job_key(experiment_id, run_id, asset_id, stage)
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is not None:
                immutable = (
                    row["experiment_id"], row["run_id"], row["asset_id"],
                    row["stage"], row["model_version"], row["max_attempts"],
                )
                expected = (
                    experiment_id, run_id, asset_id, stage, model_version, max_attempts,
                )
                if immutable != expected:
                    raise AutonomousQueueError("QUEUE_JOB_IMMUTABLE_CONFLICT")
                return {
                    "job_id": job_id,
                    "status": row["status"],
                    "created": False,
                }
            connection.execute(
                """INSERT INTO jobs(
                    job_id,experiment_id,run_id,asset_id,stage,model_version,status,
                    attempt_count,max_attempts,available_at,created_utc,updated_utc
                ) VALUES(?,?,?,?,?,?,'QUEUED',0,?,?,?,?)""",
                (
                    job_id, experiment_id, run_id, asset_id, stage, model_version,
                    max_attempts, time.time(), now, now,
                ),
            )
            self._event(
                connection,
                job_id=job_id,
                from_state=None,
                to_state="QUEUED",
                worker_id=None,
                reason_code="ENQUEUED",
            )
        return {"job_id": job_id, "status": "QUEUED", "created": True}

    def enqueue_assets(
        self,
        *,
        asset_registry: SQLiteAssetRegistry,
        experiment_id: str,
        run_id: str,
        asset_ids: list[str],
        stage: str,
        model_version: str,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        """Enqueue only catalogued training-split assets; never enqueue sealed test rows."""
        created = 0
        existing = 0
        for asset_id in asset_ids:
            asset = asset_registry.get_asset(asset_id)
            if asset.source_split != "training":
                raise AutonomousQueueError("SEALED_OR_NONTRAINING_ASSET_CANNOT_BE_QUEUED")
            result = self.enqueue(
                experiment_id=experiment_id,
                run_id=run_id,
                asset_id=asset_id,
                stage=stage,
                model_version=model_version,
                max_attempts=max_attempts,
            )
            created += int(result["created"])
            existing += int(not result["created"])
        return {
            "requested": len(asset_ids),
            "created": created,
            "already_registered": existing,
        }

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 21600,
    ) -> QueueClaim | None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise AutonomousQueueError("WORKER_ID_REQUIRED")
        if (
            not isinstance(lease_seconds, int)
            or isinstance(lease_seconds, bool)
            or lease_seconds < 60
        ):
            raise AutonomousQueueError("QUEUE_LEASE_SECONDS_INVALID")
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expired = connection.execute(
                """SELECT job_id,attempt_count,max_attempts,lease_owner
                   FROM jobs
                   WHERE status='RUNNING' AND lease_expires_at<=?""",
                (now,),
            ).fetchall()
            for row in expired:
                exhausted = int(row["attempt_count"]) >= int(row["max_attempts"])
                new_state = "FAILED" if exhausted else "QUEUED"
                reason = "LEASE_EXPIRED_MAX_ATTEMPTS" if exhausted else "LEASE_EXPIRED_REQUEUED"
                connection.execute(
                    """UPDATE jobs
                       SET status=?,lease_owner=NULL,lease_expires_at=NULL,
                           last_error_code=?,available_at=?,updated_utc=?
                       WHERE job_id=?""",
                    (new_state, reason, now, _utc_now(), row["job_id"]),
                )
                self._event(
                    connection,
                    job_id=row["job_id"],
                    from_state="RUNNING",
                    to_state=new_state,
                    worker_id=row["lease_owner"],
                    reason_code=reason,
                )
            row = connection.execute(
                """SELECT * FROM jobs
                   WHERE status='QUEUED' AND available_at<=?
                   ORDER BY created_utc,job_id LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return None
            expires = now + lease_seconds
            attempt = int(row["attempt_count"]) + 1
            connection.execute(
                """UPDATE jobs
                   SET status='RUNNING',attempt_count=?,lease_owner=?,lease_expires_at=?,
                       updated_utc=?
                   WHERE job_id=? AND status='QUEUED'""",
                (attempt, worker_id, expires, _utc_now(), row["job_id"]),
            )
            self._event(
                connection,
                job_id=row["job_id"],
                from_state="QUEUED",
                to_state="RUNNING",
                worker_id=worker_id,
                reason_code=f"ATTEMPT_{attempt}",
            )
            return QueueClaim(
                job_id=row["job_id"],
                experiment_id=row["experiment_id"],
                run_id=row["run_id"],
                asset_id=row["asset_id"],
                stage=row["stage"],
                model_version=row["model_version"],
                worker_id=worker_id,
                attempt_count=attempt,
                max_attempts=int(row["max_attempts"]),
                lease_expires_at=expires,
            )

    def complete(self, claim: QueueClaim, *, result_reference: str) -> None:
        if not isinstance(result_reference, str) or not result_reference.strip():
            raise AutonomousQueueError("QUEUE_RESULT_REFERENCE_REQUIRED")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,lease_owner FROM jobs WHERE job_id=?",
                (claim.job_id,),
            ).fetchone()
            if row is None or row["status"] != "RUNNING" or row["lease_owner"] != claim.worker_id:
                raise AutonomousQueueError("QUEUE_LEASE_OWNERSHIP_LOST")
            connection.execute(
                """UPDATE jobs
                   SET status='COMPLETED',lease_owner=NULL,lease_expires_at=NULL,
                       result_reference=?,last_error_code=NULL,updated_utc=?
                   WHERE job_id=?""",
                (result_reference, _utc_now(), claim.job_id),
            )
            self._event(
                connection,
                job_id=claim.job_id,
                from_state="RUNNING",
                to_state="COMPLETED",
                worker_id=claim.worker_id,
                reason_code="RESULT_DURABLY_PERSISTED",
            )

    def fail(self, claim: QueueClaim, *, reason_code: str, retry_base_seconds: int = 30) -> str:
        safe_reason = reason_code if _SAFE_REASON.fullmatch(reason_code) else "PROCESSING_ERROR"
        if retry_base_seconds < 0:
            raise AutonomousQueueError("RETRY_BASE_SECONDS_INVALID")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,lease_owner,attempt_count,max_attempts FROM jobs WHERE job_id=?",
                (claim.job_id,),
            ).fetchone()
            if row is None or row["status"] != "RUNNING" or row["lease_owner"] != claim.worker_id:
                raise AutonomousQueueError("QUEUE_LEASE_OWNERSHIP_LOST")
            attempts = int(row["attempt_count"])
            exhausted = attempts >= int(row["max_attempts"])
            new_state = "FAILED" if exhausted else "QUEUED"
            delay = min(retry_base_seconds * (2 ** max(0, attempts - 1)), 3600)
            connection.execute(
                """UPDATE jobs SET status=?,lease_owner=NULL,lease_expires_at=NULL,
                   available_at=?,last_error_code=?,updated_utc=? WHERE job_id=?""",
                (new_state, time.time() + delay, safe_reason, _utc_now(), claim.job_id),
            )
            self._event(
                connection,
                job_id=claim.job_id,
                from_state="RUNNING",
                to_state=new_state,
                worker_id=claim.worker_id,
                reason_code=safe_reason,
            )
            return new_state

    def defer(self, claim: QueueClaim, *, reason_code: str, delay_seconds: int = 300) -> None:
        safe_reason = reason_code if _SAFE_REASON.fullmatch(reason_code) else "RESOURCE_BUDGET_PAUSE"
        if delay_seconds < 0:
            raise AutonomousQueueError("QUEUE_DEFER_DELAY_INVALID")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,lease_owner,attempt_count FROM jobs WHERE job_id=?",
                (claim.job_id,),
            ).fetchone()
            if row is None or row["status"] != "RUNNING" or row["lease_owner"] != claim.worker_id:
                raise AutonomousQueueError("QUEUE_LEASE_OWNERSHIP_LOST")
            attempts = max(0, int(row["attempt_count"]) - 1)
            connection.execute(
                """UPDATE jobs SET status='QUEUED',attempt_count=?,lease_owner=NULL,
                   lease_expires_at=NULL,available_at=?,last_error_code=?,updated_utc=?
                   WHERE job_id=?""",
                (attempts, time.time() + delay_seconds, safe_reason, _utc_now(), claim.job_id),
            )
            self._event(
                connection,
                job_id=claim.job_id,
                from_state="RUNNING",
                to_state="QUEUED",
                worker_id=claim.worker_id,
                reason_code=safe_reason,
            )

    def status(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status,COUNT(*) AS count FROM jobs GROUP BY status"
            ).fetchall()
            total = int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
            recent = connection.execute(
                """SELECT job_id,experiment_id,run_id,asset_id,stage,status,attempt_count,
                          max_attempts,last_error_code,updated_utc
                   FROM jobs ORDER BY updated_utc DESC LIMIT 20"""
            ).fetchall()
        counts = {state: 0 for state in _QUEUE_STATES}
        counts.update({row["status"]: int(row["count"]) for row in rows})
        return {
            "schema_version": "1.0",
            "total_jobs": total,
            "counts": counts,
            "recent_jobs": [dict(row) for row in recent],
        }


@dataclass(frozen=True)
class DiskBudgetReport:
    free_bytes_before: int
    free_bytes_after: int
    run_artifact_bytes: int
    cache_cleanup: Mapping[str, Any] | None
    status: str


class DiskBudgetManager:
    """Only evicts the bounded raw-image cache; never deletes source or run artifacts."""

    def __init__(
        self,
        *,
        run_root: str | Path,
        min_free_bytes: int = 10 * 1024**3,
        max_run_artifact_bytes: int = 50 * 1024**3,
    ) -> None:
        root = Path(run_root).expanduser()
        if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):
            raise ResourceBudgetExceeded("RUN_ROOT_SYMLINK_REJECTED")
        self.run_root = root.resolve(strict=True)
        if not self.run_root.is_dir():
            raise ResourceBudgetExceeded("RUN_ROOT_INVALID")
        if min_free_bytes < 1 or max_run_artifact_bytes < 1:
            raise ResourceBudgetExceeded("DISK_BUDGET_CONFIGURATION_INVALID")
        self.min_free_bytes = int(min_free_bytes)
        self.max_run_artifact_bytes = int(max_run_artifact_bytes)

    def _run_artifact_bytes(self) -> int:
        total = 0
        for path in self.run_root.rglob("*"):
            if path.is_symlink():
                raise ResourceBudgetExceeded("RUN_ARTIFACT_SYMLINK_REJECTED")
            if path.is_file():
                total += path.stat().st_size
        return total

    def ensure_capacity(self, cache: BoundedAssetCache) -> DiskBudgetReport:
        before = int(shutil.disk_usage(self.run_root).free)
        run_bytes = self._run_artifact_bytes()
        if run_bytes > self.max_run_artifact_bytes:
            raise ResourceBudgetExceeded("RUN_ARTIFACT_BUDGET_EXCEEDED")
        cleanup: Mapping[str, Any] | None = None
        after = before
        if before < self.min_free_bytes:
            cleanup = cache.cleanup(target_bytes=0, execute=True)
            after = int(shutil.disk_usage(self.run_root).free)
        if after < self.min_free_bytes:
            raise ResourceBudgetExceeded("MINIMUM_FREE_DISK_SPACE_NOT_AVAILABLE")
        return DiskBudgetReport(
            free_bytes_before=before,
            free_bytes_after=after,
            run_artifact_bytes=run_bytes,
            cache_cleanup=cleanup,
            status="CAPACITY_AVAILABLE",
        )


class AutonomousImageWorker:
    """Process queued training-split images with restart-safe queue and bounded storage."""

    def __init__(
        self,
        *,
        queue: AutonomousQueue,
        asset_registry: SQLiteAssetRegistry,
        cache: BoundedAssetCache,
        engine: StreamingAssetEngine,
        experiment_registry: ExperimentRegistry,
        artifact_writer: ExperimentArtifactWriter,
        processor: StreamedBCQEImageProcessor,
        disk_budget: DiskBudgetManager,
        worker_id: str = "local-worker-01",
        lease_seconds: int = 21600,
        retry_base_seconds: int = 30,
        max_attempts: int = 3,
        stage: str = "BCQE_FCM",
        model_version: str = PROCESSOR_VERSION,
        cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
    ) -> None:
        self.queue = queue
        self.asset_registry = asset_registry
        self.cache = cache
        self.engine = engine
        self.experiment_registry = experiment_registry
        self.artifact_writer = artifact_writer
        self.processor = processor
        self.disk_budget = disk_budget
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self.retry_base_seconds = retry_base_seconds
        self.max_attempts = max_attempts
        self.stage = stage
        self.model_version = model_version
        if cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}:
            raise AutonomousQueueError("CACHE_RETENTION_POLICY_INVALID")
        self.cache_retention_policy = cache_retention_policy
        context = self.experiment_registry.get_active_run_context(
            self.artifact_writer.experiment_id
        )
        active_run_id = context["start_receipt"].get("run_id")
        if active_run_id != self.artifact_writer.run_id:
            raise AutonomousQueueError("WORKER_EXPERIMENT_RUN_CONTEXT_MISMATCH")

    def enqueue_catalog_training_assets(self) -> dict[str, Any]:
        asset_ids = self.asset_registry.list_asset_ids(split="training")
        return self.queue.enqueue_assets(
            asset_registry=self.asset_registry,
            experiment_id=self.artifact_writer.experiment_id,
            run_id=self.artifact_writer.run_id,
            asset_ids=asset_ids,
            stage=self.stage,
            model_version=self.model_version,
            max_attempts=self.max_attempts,
        )

    def run_once(self) -> dict[str, Any]:
        try:
            disk = self.disk_budget.ensure_capacity(self.cache)
        except ResourceBudgetExceeded as exc:
            return {"status": "PAUSED_RESOURCE_GUARD", "reason": str(exc)}
        claim = self.queue.claim_next(
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        if claim is None:
            return {"status": "IDLE", "disk": disk.__dict__}
        try:
            if claim.experiment_id != self.artifact_writer.experiment_id:
                raise AutonomousQueueError("CLAIM_EXPERIMENT_ID_MISMATCH")
            if claim.run_id != self.artifact_writer.run_id:
                raise AutonomousQueueError("CLAIM_EXPERIMENT_RUN_ID_MISMATCH")
            asset = self.asset_registry.get_asset(claim.asset_id)
            if asset.source_split != "training":
                raise AutonomousQueueError("SEALED_OR_NONTRAINING_ASSET_REJECTED")
            processed: ProcessedAsset = self.engine.process_asset(
                asset_id=claim.asset_id,
                experiment_run_id=claim.run_id,
                stage=claim.stage,
                model_version=claim.model_version,
                processor=self.processor,
                persist_result=self.artifact_writer.persist_result,
                evict_after_use=self.cache_retention_policy == "EVICT_AFTER_USE",
            )
            self.queue.complete(
                claim,
                result_reference=processed.result_reference,
            )
            return {
                "status": "COMPLETED",
                "job_id": claim.job_id,
                "asset_key": claim.asset_id,
                "attempt": claim.attempt_count,
                "input_sha256": processed.input_sha256,
                "output_sha256": processed.output_sha256,
                "result_reference": processed.result_reference,
                "cache_retained": self.cache.contains(claim.asset_id),
                "cache_retention_policy": self.cache_retention_policy,
                "cache_metrics": self.cache.stats().__dict__,
                "disk": disk.__dict__,
            }
        except ResourceBudgetExceeded as exc:
            self.queue.defer(
                claim,
                reason_code=str(exc),
                delay_seconds=300,
            )
            return {"status": "PAUSED_RESOURCE_GUARD", "job_id": claim.job_id, "reason": str(exc)}
        except Exception as exc:
            reason = getattr(exc, "code", None)
            if not isinstance(reason, str) or not _SAFE_REASON.fullmatch(reason):
                reason = type(exc).__name__.upper()[:120]
                if not _SAFE_REASON.fullmatch(reason):
                    reason = "PROCESSING_ERROR"
            state = self.queue.fail(
                claim,
                reason_code=reason,
                retry_base_seconds=self.retry_base_seconds,
            )
            return {
                "status": "RETRY_SCHEDULED" if state == "QUEUED" else "FAILED",
                "job_id": claim.job_id,
                "attempt": claim.attempt_count,
                "reason_code": reason,
            }

    def run(
        self,
        *,
        max_jobs: int = 0,
        poll_seconds: float = 30.0,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run until idle when bounded, or continuously when max_jobs is zero."""
        if max_jobs < 0 or poll_seconds < 0:
            raise AutonomousQueueError("WORKER_LOOP_CONFIGURATION_INVALID")
        completed = 0
        attempted = 0
        failures = 0
        discovered_new = 0
        last: dict[str, Any] = {"status": "IDLE"}
        while stop_event is None or not stop_event.is_set():
            if max_jobs and attempted >= max_jobs:
                break
            last = self.run_once()
            if last["status"] == "IDLE":
                # Re-scan the persistent catalog on every idle cycle so newly
                # admitted images enter the queue without restarting the service.
                discovery = self.enqueue_catalog_training_assets()
                discovered_new += int(discovery["created"])
                if discovery["created"]:
                    continue
                if max_jobs:
                    break
                if poll_seconds:
                    if stop_event is not None and stop_event.wait(poll_seconds):
                        break
                    if stop_event is None:
                        time.sleep(poll_seconds)
                else:
                    break
                continue
            if last["status"] == "PAUSED_RESOURCE_GUARD":
                break
            attempted += 1
            completed += int(last["status"] == "COMPLETED")
            failures += int(last["status"] in {"FAILED", "RETRY_SCHEDULED"})
        return {
            "status": (
                "PAUSED_RESOURCE_GUARD"
                if last["status"] == "PAUSED_RESOURCE_GUARD"
                else "WORKER_STOPPED"
            ),
            "worker_id": self.worker_id,
            "attempted": attempted,
            "completed": completed,
            "failures": failures,
            "new_assets_discovered_during_run": discovered_new,
            "last_result": last,
            "queue": self.queue.status(),
        }
