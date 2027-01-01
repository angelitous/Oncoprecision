"""Local autonomous research-training supervisor.

The supervisor watches explicitly configured datasets, gates each task through the
canonical compatibility/governance registries, executes existing task-specific
trainers and records retryable campaign state in a local append-only hash-chained
ledger. Its optional Mammo-MX adapter retrieves only declared ZIP members by HTTP
Range under a bounded local cache; it never mirrors complete source archives.

It does not run arbitrary shell commands, train a task that is not admitted,
unlock malignancy, or deploy a model clinically.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
import json
import io
import os
from pathlib import Path
import sqlite3
import threading
import time
import secrets
from typing import Any, Mapping

from oncoprecision.training.orchestrator import (
    TrainingOrchestrationError,
    build_training_plan,
)


class LocalSupervisorError(ValueError):
    """Configuration, local path or campaign-state contract violation."""


_TOP_FIELDS = {
    "schema_version", "supervisor_id", "repository_root", "state_db",
    "poll_seconds", "lease_seconds", "max_attempts", "datasets",
}
_DATASET_FIELDS = {
    "dataset_id", "data_root", "dataset_record_path", "evidence_path",
    "identity_key_env", "tasks",
}
_TASK_FIELDS = {
    "task_id", "manifest_path", "split_manifest_path", "protocol_path",
    "output_root", "auto_audit_mammo_mx", "training_parameters",
    "compatibility_registry_path", "adapter_registry_path",
}

_COMMON_RESEARCH_EVIDENCE_GATES = (
    "rights_and_license_reviewed",
    "local_authorization_approved",
    "privacy_and_deidentification_reviewed",
    "source_integrity_verified",
    "patient_linkage_verified",
)

_REMOTE_BCQE_FIELDS = {
    "identity_key_file",
    "identity_key_version",
    "catalog_db",
    "cache_root",
    "cache_max_bytes",
    "journal_db",
    "audit_output_dir",
    "frozen_split_manifest",
    "experiment_registry_db",
    "experiment_id",
    "run_root",
    "bundle_path",
    "protocol_snapshot",
    "timeout_seconds",
    "trust_store_path",
}

_TASK_SPECIFIC_EVIDENCE_GATES = {
    "bcqe-unsupervised-composition": ("patient_grouped_partition_verified",),
    "nvce-feature-stability": (
        "roi_mask_semantics_verified",
        "feature_panel_frozen",
        "patient_grouped_partition_verified",
    ),
    "mlle-2d-measurement": (
        "measurement_mask_source_verified",
        "measurement_coordinate_grid_verified",
        "patient_grouped_partition_verified",
    ),
    "roi-anatomy-segmentation": (
        "mask_reader_adjudication_verified",
        "pixel_mask_semantics_verified",
        "patient_grouped_partition_verified",
    ),
    "bcqe-supervised-tissue-segmentation": (
        "mask_reader_adjudication_verified",
        "pixel_mask_semantics_verified",
        "known_negative_policy_verified",
        "patient_grouped_partition_verified",
    ),
    "lesion-segmentation": (
        "lesion_contour_adjudication_verified",
        "coordinate_semantics_verified",
        "known_negative_policy_verified",
        "patient_grouped_partition_verified",
    ),
    "detection-lesion-localization": (
        "spatial_annotation_adjudication_verified",
        "coordinate_semantics_verified",
        "known_negative_policy_verified",
        "patient_grouped_partition_verified",
    ),
}


def _required_external_evidence_gates(task_id: str) -> tuple[str, ...]:
    """Return explicit operator-attested gates for one research adapter."""
    return _COMMON_RESEARCH_EVIDENCE_GATES + _TASK_SPECIFIC_EVIDENCE_GATES.get(
        task_id, ()
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    )


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LocalSupervisorError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                LocalSupervisorError("JSON_NONFINITE_VALUE")
            ),
        )
    except LocalSupervisorError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LocalSupervisorError(code) from exc
    if not isinstance(value, dict):
        raise LocalSupervisorError(code)
    return value


def _absolute_path(value: Any, code: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise LocalSupervisorError(code)
    path = Path(value).expanduser().absolute()
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise LocalSupervisorError(code + "_SYMLINK")
    return path


def _resolve_file(value: Any, code: str) -> Path:
    path = _absolute_path(value, code)
    try:
        result = path.resolve(strict=True)
    except OSError as exc:
        raise LocalSupervisorError(code) from exc
    if not result.is_file():
        raise LocalSupervisorError(code)
    return result


def _resolve_directory(value: Any, code: str) -> Path:
    path = _absolute_path(value, code)
    try:
        result = path.resolve(strict=True)
    except OSError as exc:
        raise LocalSupervisorError(code) from exc
    if not result.is_dir():
        raise LocalSupervisorError(code)
    return result


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=True))
        return True
    except ValueError:
        return False


def load_supervisor_config(path: str | Path) -> dict[str, Any]:
    config_path = _resolve_file(str(path), "SUPERVISOR_CONFIG_INVALID")
    config = _read_json(config_path, "SUPERVISOR_CONFIG_INVALID")
    if set(config) != _TOP_FIELDS:
        raise LocalSupervisorError("SUPERVISOR_CONFIG_FIELDS_INVALID")
    if config.get("schema_version") != "1.0":
        raise LocalSupervisorError("SUPERVISOR_CONFIG_SCHEMA_UNSUPPORTED")
    if not isinstance(config.get("supervisor_id"), str) or not config["supervisor_id"].strip():
        raise LocalSupervisorError("SUPERVISOR_ID_INVALID")
    for field, minimum in (("poll_seconds", 5), ("lease_seconds", 60), ("max_attempts", 1)):
        value = config.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise LocalSupervisorError(f"SUPERVISOR_{field.upper()}_INVALID")
    if config["lease_seconds"] <= config["poll_seconds"]:
        raise LocalSupervisorError("SUPERVISOR_LEASE_MUST_EXCEED_POLL_INTERVAL")
    if not isinstance(config.get("datasets"), list) or not config["datasets"]:
        raise LocalSupervisorError("SUPERVISOR_DATASETS_REQUIRED")

    repository = _resolve_directory(config["repository_root"], "SUPERVISOR_REPOSITORY_ROOT_INVALID")
    state_db = _absolute_path(config["state_db"], "SUPERVISOR_STATE_DATABASE_INVALID")
    if _inside(state_db, repository):
        raise LocalSupervisorError("SUPERVISOR_STATE_DATABASE_MUST_REMAIN_OUTSIDE_REPOSITORY")

    for dataset in config["datasets"]:
        if not isinstance(dataset, dict) or set(dataset) != _DATASET_FIELDS:
            raise LocalSupervisorError("SUPERVISOR_DATASET_FIELDS_INVALID")
        if not isinstance(dataset.get("dataset_id"), str) or not dataset["dataset_id"].strip():
            raise LocalSupervisorError("SUPERVISOR_DATASET_ID_INVALID")
        data_root = _resolve_directory(dataset["data_root"], "SUPERVISOR_DATA_ROOT_INVALID")
        record_path = _resolve_file(dataset["dataset_record_path"], "SUPERVISOR_DATASET_RECORD_INVALID")
        evidence_path = _resolve_file(dataset["evidence_path"], "SUPERVISOR_EVIDENCE_FILE_INVALID")
        if (
            _inside(data_root, repository)
            or _inside(record_path, repository)
            or _inside(evidence_path, repository)
            or _inside(record_path, data_root)
            or _inside(evidence_path, data_root)
        ):
            raise LocalSupervisorError("SUPERVISOR_RESEARCH_DATA_AND_GOVERNANCE_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE")
        if _inside(state_db, data_root):
            raise LocalSupervisorError("SUPERVISOR_STATE_DATABASE_COLLIDES_WITH_DATA_ROOT")
        if not isinstance(dataset.get("identity_key_env"), str) or not dataset["identity_key_env"].strip():
            raise LocalSupervisorError("SUPERVISOR_IDENTITY_KEY_ENV_INVALID")
        if not isinstance(dataset.get("tasks"), list) or not dataset["tasks"]:
            raise LocalSupervisorError("SUPERVISOR_TASKS_REQUIRED")
        for task in dataset["tasks"]:
            if not isinstance(task, dict) or set(task) != _TASK_FIELDS:
                raise LocalSupervisorError("SUPERVISOR_TASK_FIELDS_INVALID")
            if not isinstance(task.get("task_id"), str) or not task["task_id"].strip():
                raise LocalSupervisorError("SUPERVISOR_TASK_ID_INVALID")
            if not isinstance(task.get("auto_audit_mammo_mx"), bool):
                raise LocalSupervisorError("SUPERVISOR_AUTO_AUDIT_FLAG_INVALID")
            parameters = task.get("training_parameters")
            if not isinstance(parameters, dict):
                raise LocalSupervisorError("SUPERVISOR_TRAINING_PARAMETERS_INVALID")
            remote_execution = parameters.get("remote_execution")
            if remote_execution is not None:
                if (
                    task["task_id"] != "bcqe-unsupervised-composition"
                    or parameters.get("execution_mode") != "REMOTE_MAMMO_MX_STREAMED"
                    or set(parameters) != {"execution_mode", "remote_execution"}
                    or not isinstance(remote_execution, dict)
                    or set(remote_execution) != _REMOTE_BCQE_FIELDS
                    or dataset["dataset_id"] != "mammo-mx-17740027"
                    or task["auto_audit_mammo_mx"]
                ):
                    raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_CONFIGURATION_INVALID")
                for field in (
                    "identity_key_file", "identity_key_version", "catalog_db",
                    "journal_db", "frozen_split_manifest", "experiment_registry_db",
                    "experiment_id", "run_root", "bundle_path", "protocol_snapshot",
                ):
                    if not isinstance(remote_execution.get(field), str) or not remote_execution[field].strip():
                        raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_CONFIGURATION_INVALID")
                if (
                    isinstance(remote_execution.get("cache_max_bytes"), bool)
                    or not isinstance(remote_execution.get("cache_max_bytes"), int)
                    or remote_execution["cache_max_bytes"] < 1
                    or isinstance(remote_execution.get("timeout_seconds"), bool)
                    or not isinstance(remote_execution.get("timeout_seconds"), (int, float))
                    or remote_execution["timeout_seconds"] <= 0
                    or remote_execution.get("trust_store_path") is not None
                    and (
                        not isinstance(remote_execution["trust_store_path"], str)
                        or not remote_execution["trust_store_path"].strip()
                    )
                ):
                    raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_CONFIGURATION_INVALID")
                for field in (
                    "identity_key_file", "catalog_db", "journal_db",
                    "frozen_split_manifest", "experiment_registry_db",
                ):
                    path_value = _resolve_file(
                        remote_execution[field],
                        "SUPERVISOR_REMOTE_BCQE_" + field.upper() + "_INVALID",
                    )
                    if _inside(path_value, repository) or _inside(path_value, data_root):
                        raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_PATH_COLLISION")
                for field in ("audit_output_dir", "run_root"):
                    path_value = _resolve_directory(
                        remote_execution[field],
                        "SUPERVISOR_REMOTE_BCQE_" + field.upper() + "_INVALID",
                    )
                    if _inside(path_value, repository) or _inside(path_value, data_root):
                        raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_PATH_COLLISION")
                cache_path = _resolve_directory(
                    remote_execution["cache_root"],
                    "SUPERVISOR_REMOTE_BCQE_CACHE_ROOT_INVALID",
                )
                if _inside(cache_path, repository) or _inside(cache_path, data_root):
                    raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_PATH_COLLISION")
                for field in ("bundle_path", "protocol_snapshot"):
                    path_value = _resolve_file(
                        remote_execution[field],
                        "SUPERVISOR_REMOTE_BCQE_" + field.upper() + "_INVALID",
                    )
                    if not _inside(path_value, repository):
                        raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_REPOSITORY_FILE_REQUIRED")
                trust_path = remote_execution.get("trust_store_path")
                if trust_path is not None:
                    trust_file = _resolve_file(
                        trust_path,
                        "SUPERVISOR_REMOTE_BCQE_TRUST_STORE_INVALID",
                    )
                    if _inside(trust_file, repository) or _inside(trust_file, data_root):
                        raise LocalSupervisorError("SUPERVISOR_REMOTE_BCQE_PATH_COLLISION")
            elif "execution_mode" in parameters:
                raise LocalSupervisorError("SUPERVISOR_TRAINING_EXECUTION_MODE_INVALID")
            manifest = _absolute_path(task["manifest_path"], "SUPERVISOR_MANIFEST_PATH_INVALID")
            output = _absolute_path(task["output_root"], "SUPERVISOR_OUTPUT_ROOT_INVALID")
            if (
                _inside(manifest, repository)
                or _inside(output, repository)
                or _inside(output, data_root)
                or _inside(state_db, output)
                or (
                    task["split_manifest_path"] is not None
                    and _inside(_absolute_path(task["split_manifest_path"], "SUPERVISOR_SPLIT_PATH_INVALID"), output)
                )
            ):
                raise LocalSupervisorError("SUPERVISOR_OUTPUT_OR_MANIFEST_PATH_COLLISION")
            for optional_path, code in (
                (task["split_manifest_path"], "SUPERVISOR_SPLIT_PATH_INVALID"),
                (task["protocol_path"], "SUPERVISOR_PROTOCOL_PATH_INVALID"),
                (task["compatibility_registry_path"], "SUPERVISOR_COMPATIBILITY_REGISTRY_INVALID"),
                (task["adapter_registry_path"], "SUPERVISOR_ADAPTER_REGISTRY_INVALID"),
            ):
                if optional_path is not None and (
                    not isinstance(optional_path, str) or not optional_path.strip()
                ):
                    raise LocalSupervisorError(code)
            if task["auto_audit_mammo_mx"] and (
                dataset["dataset_id"] != "mammo-mx-17740027"
                or manifest.resolve(strict=False) != (
                    data_root / "bcqe_density_dataset_manifest.json"
                ).resolve(strict=False)
            ):
                raise LocalSupervisorError("SUPERVISOR_MAMMO_MX_AUDIT_PATH_NOT_CANONICAL")
    return config


class CampaignLedger:
    """Local SQLite campaign ledger with atomic leases and append-only hash-chained events."""

    def __init__(self, path: str | Path) -> None:
        self.path = _absolute_path(str(path), "SUPERVISOR_LEDGER_PATH_INVALID")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and not self.path.is_file():
            raise LocalSupervisorError("SUPERVISOR_LEDGER_PATH_NOT_FILE")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS campaigns(
                    campaign_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    lease_expires_at REAL,
                    lease_token TEXT,
                    output_directory TEXT,
                    report_json TEXT,
                    error_code TEXT,
                    created_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS campaign_events(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    campaign_id TEXT NOT NULL REFERENCES campaigns(campaign_id),
                    sequence_number INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_sha256 TEXT NOT NULL,
                    event_sha256 TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    UNIQUE(campaign_id, sequence_number)
                );
                """
            )
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(campaigns)").fetchall()
            }
            if "lease_token" not in columns:
                connection.execute("ALTER TABLE campaigns ADD COLUMN lease_token TEXT")

    def _append_event(
        self,
        connection: sqlite3.Connection,
        campaign_id: str,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> None:
        row = connection.execute(
            "SELECT sequence_number,event_sha256 FROM campaign_events "
            "WHERE campaign_id=? ORDER BY sequence_number DESC LIMIT 1",
            (campaign_id,),
        ).fetchone()
        sequence = 1 if row is None else int(row["sequence_number"]) + 1
        previous = "0" * 64 if row is None else str(row["event_sha256"])
        payload_json = _canonical(dict(payload))
        material = {
            "campaign_id": campaign_id,
            "sequence_number": sequence,
            "event_type": event_type,
            "payload_json": payload_json,
            "previous_sha256": previous,
        }
        digest = _sha256(material)
        connection.execute(
            """INSERT INTO campaign_events(
                campaign_id,sequence_number,event_type,payload_json,
                previous_sha256,event_sha256,created_utc
            ) VALUES(?,?,?,?,?,?,?)""",
            (campaign_id, sequence, event_type, payload_json, previous, digest, _now()),
        )

    def claim(
        self,
        *,
        campaign_id: str,
        dataset_id: str,
        task_id: str,
        fingerprint: str,
        lease_seconds: int,
        max_attempts: int,
    ) -> dict[str, Any]:
        now = time.time()
        lease_token = secrets.token_hex(24)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,)
            ).fetchone()
            if row is not None and row["status"] == "COMPLETED":
                connection.commit()
                return {"claimed": False, "status": "ALREADY_COMPLETED", "attempt": row["attempt_count"]}
            if (
                row is not None
                and row["status"] == "RUNNING"
                and row["lease_expires_at"] is not None
                and float(row["lease_expires_at"]) > now
            ):
                connection.commit()
                return {"claimed": False, "status": "LEASE_HELD", "attempt": row["attempt_count"]}
            previous_attempts = 0 if row is None else int(row["attempt_count"])
            if previous_attempts >= max_attempts:
                if row is not None:
                    connection.execute(
                        "UPDATE campaigns SET status='FAILED_MAX_ATTEMPTS',updated_utc=? WHERE campaign_id=?",
                        (_now(), campaign_id),
                    )
                connection.commit()
                return {"claimed": False, "status": "FAILED_MAX_ATTEMPTS", "attempt": previous_attempts}
            attempt = previous_attempts + 1
            timestamp = _now()
            if row is None:
                connection.execute(
                    """INSERT INTO campaigns(
                        campaign_id,dataset_id,task_id,fingerprint,status,attempt_count,
                        lease_expires_at,lease_token,created_utc,updated_utc
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (
                        campaign_id, dataset_id, task_id, fingerprint, "RUNNING",
                        attempt, now + lease_seconds, lease_token, timestamp, timestamp,
                    ),
                )
            else:
                connection.execute(
                    """UPDATE campaigns SET status='RUNNING',attempt_count=?,
                       lease_expires_at=?,lease_token=?,error_code=NULL,updated_utc=?
                       WHERE campaign_id=?""",
                    (attempt, now + lease_seconds, lease_token, timestamp, campaign_id),
                )
            self._append_event(
                connection, campaign_id, "CAMPAIGN_CLAIMED",
                {"attempt": attempt, "lease_seconds": lease_seconds, "dataset_id": dataset_id, "task_id": task_id},
            )
            connection.commit()
            return {"claimed": True, "status": "RUNNING", "attempt": attempt, "lease_token": lease_token}

    def renew_lease(
        self,
        campaign_id: str,
        *,
        lease_token: str,
        lease_seconds: int,
    ) -> None:
        if lease_seconds < 60:
            raise LocalSupervisorError("CAMPAIGN_LEASE_DURATION_INVALID")
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,lease_token FROM campaigns WHERE campaign_id=?",
                (campaign_id,),
            ).fetchone()
            if (
                row is None
                or row["status"] != "RUNNING"
                or row["lease_token"] != lease_token
            ):
                raise LocalSupervisorError("CAMPAIGN_LEASE_OWNERSHIP_LOST")
            connection.execute(
                "UPDATE campaigns SET lease_expires_at=?,updated_utc=? WHERE campaign_id=?",
                (now + lease_seconds, _now(), campaign_id),
            )
            self._append_event(
                connection,
                campaign_id,
                "CAMPAIGN_LEASE_RENEWED",
                {"lease_seconds": lease_seconds},
            )
            connection.commit()

    def finish(
        self,
        campaign_id: str,
        *,
        status: str,
        output_directory: Path,
        report: Mapping[str, Any],
        lease_token: str,
        error_code: str | None = None,
    ) -> None:
        if status not in {"COMPLETED", "FAILED", "BLOCKED"}:
            raise LocalSupervisorError("CAMPAIGN_FINAL_STATUS_INVALID")
        report_json = _canonical(dict(report))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,lease_token FROM campaigns WHERE campaign_id=?", (campaign_id,)
            ).fetchone()
            if (
                row is None
                or row["status"] != "RUNNING"
                or row["lease_token"] != lease_token
            ):
                raise LocalSupervisorError("CAMPAIGN_NOT_OWNED_BY_CURRENT_WORKER")
            connection.execute(
                """UPDATE campaigns SET status=?,lease_expires_at=NULL,lease_token=NULL,
                   output_directory=?,report_json=?,error_code=?,updated_utc=?
                   WHERE campaign_id=?""",
                (status, str(output_directory), report_json, error_code, _now(), campaign_id),
            )
            self._append_event(
                connection, campaign_id, f"CAMPAIGN_{status}",
                {"error_code": error_code, "report_sha256": _sha256(dict(report))},
            )
            connection.commit()

    def status(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status,COUNT(*) AS total FROM campaigns GROUP BY status"
            ).fetchall()
            events = connection.execute(
                "SELECT COUNT(*) FROM campaign_events"
            ).fetchone()[0]
        return {
            "campaign_counts": {str(row["status"]): int(row["total"]) for row in rows},
            "event_count": int(events),
        }

    def verify_event_chains(self) -> dict[str, Any]:
        errors: list[str] = []
        with self._connect() as connection:
            campaigns = connection.execute("SELECT campaign_id FROM campaigns").fetchall()
            for campaign in campaigns:
                rows = connection.execute(
                    "SELECT * FROM campaign_events WHERE campaign_id=? ORDER BY sequence_number",
                    (campaign["campaign_id"],),
                ).fetchall()
                previous = "0" * 64
                for index, row in enumerate(rows, start=1):
                    material = {
                        "campaign_id": row["campaign_id"],
                        "sequence_number": index,
                        "event_type": row["event_type"],
                        "payload_json": row["payload_json"],
                        "previous_sha256": previous,
                    }
                    digest = _sha256(material)
                    if row["sequence_number"] != index or row["previous_sha256"] != previous or row["event_sha256"] != digest:
                        errors.append(f"{campaign['campaign_id']}:{index}")
                    previous = row["event_sha256"]
        return {"status": "PASS" if not errors else "FAIL", "errors": errors}



class CampaignLeaseHeartbeat:
    """Renew a campaign lease while a model trainer is running."""

    def __init__(
        self,
        ledger: CampaignLedger,
        *,
        campaign_id: str,
        lease_token: str,
        lease_seconds: int,
    ) -> None:
        self.ledger = ledger
        self.campaign_id = campaign_id
        self.lease_token = lease_token
        self.lease_seconds = lease_seconds
        self.interval = max(5, min(300, lease_seconds // 3))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.ledger.renew_lease(
                    self.campaign_id,
                    lease_token=self.lease_token,
                    lease_seconds=self.lease_seconds,
                )
            except Exception as exc:
                self._error = exc
                self._stop.set()

    def __enter__(self) -> "CampaignLeaseHeartbeat":
        self._thread = threading.Thread(
            target=self._run,
            name=f"oncoprecision-lease-{self.campaign_id[:8]}",
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(5, self.interval + 1))
        if exc_type is None and self._error is not None:
            raise LocalSupervisorError("CAMPAIGN_LEASE_HEARTBEAT_LOST") from self._error



def _read_dataset_manifest(path: Path) -> dict[str, Any]:
    payload = _read_json(path, "DATASET_MANIFEST_INVALID")
    declared = payload.pop("manifest_sha256", None)
    if not isinstance(declared, str) or declared != _sha256(payload):
        raise LocalSupervisorError("DATASET_MANIFEST_HASH_MISMATCH")
    payload["manifest_sha256"] = declared
    return payload


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()



def _mammo_mx_source_signature(data_root: Path) -> tuple[str, int]:
    """Fast local inventory signature for source-change detection; audit hashes bytes before training."""
    root = data_root.expanduser().resolve(strict=True)
    dicom_root = root / "dicom"
    if dicom_root.is_symlink() or not dicom_root.is_dir():
        raise LocalSupervisorError("MAMMO_MX_DICOM_SOURCE_DIRECTORY_INVALID")
    required = (
        root / "Metadata.csv",
        root / "mammo_mx_acquisition_manifest.json",
    )
    if any(path.is_symlink() or not path.is_file() for path in required):
        raise LocalSupervisorError("MAMMO_MX_SOURCE_METADATA_OR_ACQUISITION_MANIFEST_MISSING")

    candidates: list[Path] = list(required)
    for candidate in root.iterdir():
        if candidate.is_symlink():
            raise LocalSupervisorError("MAMMO_MX_SOURCE_ROOT_SYMLINK_REJECTED")
        if candidate.is_file() and candidate.suffix.lower() == ".zip" and candidate.name.startswith(("B0", "B1", "B2", "B3", "B4", "B5", "B6")):
            candidates.append(candidate)
    for path in dicom_root.rglob("*"):
        if path.is_symlink():
            raise LocalSupervisorError("MAMMO_MX_DICOM_SOURCE_SYMLINK_REJECTED")
        if path.is_file():
            candidates.append(path)

    inventory: list[dict[str, Any]] = []
    for path in sorted(set(candidates), key=lambda item: item.relative_to(root).as_posix()):
        stat = path.stat()
        inventory.append({
            "relative_path": path.relative_to(root).as_posix(),
            "size_bytes": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
        })
    if not inventory:
        raise LocalSupervisorError("MAMMO_MX_SOURCE_INVENTORY_EMPTY")
    return _sha256(inventory), len(inventory)


def _write_local_json(path: Path, payload: Mapping[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise LocalSupervisorError("LOCAL_STATE_OUTPUT_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(dict(payload), stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _preflight_mammo_mx_acquisition(data_root: Path) -> dict[str, Any]:
    """Validate complete source archive scope and bytes without reading DICOM pixels."""
    from oncoprecision.datasets.mammo_mx import (
        COHORT_ARCHIVES,
        _verify_acquisition_manifest,
    )

    try:
        acquisition = _verify_acquisition_manifest(data_root)
    except (OSError, ValueError) as exc:
        raise LocalSupervisorError("MAMMO_MX_ACQUISITION_MANIFEST_OR_ARCHIVE_INVALID") from exc
    scope = set(acquisition.get("scope", []))
    missing = sorted(COHORT_ARCHIVES - scope)
    if missing:
        raise LocalSupervisorError("MAMMO_MX_FULL_COHORT_ARCHIVES_MISSING:" + ",".join(missing))
    return acquisition


def _prepare_mammo_mx_manifest(
    *,
    dataset: Mapping[str, Any],
    manifest_path: Path,
) -> dict[str, Any]:
    data_root = Path(dataset["data_root"]).expanduser().resolve(strict=True)
    record_path = _resolve_file(dataset["dataset_record_path"], "DATASET_RECORD_INVALID")
    secret_name = dataset["identity_key_env"]
    secret = os.environ.get(secret_name)
    if secret is None or len(secret.encode("utf-8")) < 32:
        raise LocalSupervisorError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    from oncoprecision.datasets.mammo_mx import audit_mammo_mx

    audit_report = audit_mammo_mx(
        data_root=data_root,
        dataset_record_path=record_path,
        identity_key=secret.encode("utf-8"),
    )
    if audit_report.get("training_eligible") is not True:
        raise LocalSupervisorError("MAMMO_MX_SOURCE_AUDIT_NOT_TRAINING_ELIGIBLE")
    if not manifest_path.is_file():
        raise LocalSupervisorError("MAMMO_MX_DATASET_MANIFEST_NOT_CREATED")
    return _read_dataset_manifest(manifest_path)


def _ensure_density_split(
    *,
    manifest_path: Path,
    split_path: Path,
    dataset_manifest: Mapping[str, Any],
    seed: int,
) -> dict[str, Any]:
    from oncoprecision.training.density import _validated_splits
    from oncoprecision.datasets.splits import create_patient_group_splits

    if split_path.is_symlink() or any(parent.is_symlink() for parent in split_path.parents):
        raise LocalSupervisorError("SPLIT_MANIFEST_SYMLINK_REJECTED")
    regenerate = True
    if split_path.is_file():
        try:
            payload, _ = _validated_splits(
                split_path, dict(dataset_manifest), list(dataset_manifest["entries"])
            )
            regenerate = False
        except (OSError, ValueError, KeyError):
            regenerate = True
    if regenerate:
        payload = create_patient_group_splits(
            dataset_manifest_path=manifest_path,
            output_path=split_path,
            seed=seed,
        )
    return payload


def _load_protocol(path: Path, *, task_id: str) -> tuple[dict[str, Any], str]:
    payload = _read_json(path, "TASK_PROTOCOL_INVALID")
    if payload.get("status") != "FROZEN":
        raise LocalSupervisorError("REAL_TRAINING_REQUIRES_FROZEN_PROTOCOL")
    declared_task_id = payload.get("task_id")
    if declared_task_id is not None and declared_task_id != task_id:
        raise LocalSupervisorError("TASK_PROTOCOL_ID_MISMATCH")
    digest = _sha256(payload)
    return payload, digest


def _dispatch_analytics_campaign(
    *,
    task_id: str,
    manifest_path: Path,
    split_path: Path | None,
    protocol_path: Path | None,
    output_dir: Path,
    repository_root: Path,
    dataset_record_path: Path,
    training_parameters: Mapping[str, Any],
) -> dict[str, Any]:
    """Invoke an existing NVCE/MLLE campaign with explicit, typed path bindings."""
    import inspect
    from oncoprecision.training import research_analytics

    runner_name = {
        "nvce-feature-stability": "run_nvce_feature_campaign",
        "mlle-2d-measurement": "run_mlle_measurement_campaign",
    }.get(task_id)
    if runner_name is None:
        raise LocalSupervisorError("ANALYTICS_TASK_ADAPTER_NOT_REGISTERED")
    runner = getattr(research_analytics, runner_name, None)
    if not callable(runner):
        raise LocalSupervisorError("ANALYTICS_TASK_EXECUTOR_NOT_IMPLEMENTED")
    if split_path is None or protocol_path is None:
        raise LocalSupervisorError("ANALYTICS_SPLIT_AND_PROTOCOL_REQUIRED")

    available: dict[str, Any] = {
        "manifest_path": manifest_path,
        "input_manifest_path": manifest_path,
        "analytics_manifest_path": manifest_path,
        "research_manifest_path": manifest_path,
        "source_manifest_path": manifest_path,
        "split_manifest_path": split_path,
        "patient_split_manifest_path": split_path,
        "input_split_manifest_path": split_path,
        "frozen_split_manifest_path": split_path,
        "split_path": split_path,
        "protocol_path": protocol_path,
        "protocol_snapshot_path": protocol_path,
        "frozen_protocol_path": protocol_path,
        "output_dir": output_dir,
        "output_directory": output_dir,
        "run_output_dir": output_dir,
        "output_root": output_dir,
        "repository_root": repository_root,
        "repository_dir": repository_root,
        "repo_root": repository_root,
        "dataset_record_path": dataset_record_path,
        "training_parameters": dict(training_parameters),
    }
    # Forward only explicitly declared scalar/configuration parameters. Path bindings
    # above always win, and unknown keys cannot leak into the adapter.
    reserved = {
        "remote_execution", "execution_mode", "manifest_path", "input_manifest_path",
        "analytics_manifest_path", "research_manifest_path", "source_manifest_path",
        "split_manifest_path", "patient_split_manifest_path", "input_split_manifest_path",
        "frozen_split_manifest_path", "split_path", "protocol_path", "protocol_snapshot_path",
        "frozen_protocol_path", "output_dir", "output_directory", "run_output_dir",
        "output_root", "repository_root", "repository_dir", "repo_root",
        "dataset_record_path", "training_parameters",
    }
    for key, value in training_parameters.items():
        if key not in reserved and isinstance(key, str):
            available[key] = value

    try:
        signature = inspect.signature(runner)
    except (TypeError, ValueError) as exc:
        raise LocalSupervisorError("ANALYTICS_EXECUTOR_SIGNATURE_UNAVAILABLE") from exc
    kwargs: dict[str, Any] = {}
    missing: list[str] = []
    for name, parameter in signature.parameters.items():
        if parameter.kind in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }:
            continue
        if name in available:
            kwargs[name] = available[name]
        elif parameter.default is inspect.Parameter.empty:
            missing.append(name)
    if missing:
        raise LocalSupervisorError(
            "ANALYTICS_EXECUTOR_REQUIRED_BINDING_MISSING:" + ",".join(missing)
        )
    try:
        result = runner(**kwargs)
    except Exception as exc:
        reason = getattr(exc, "code", None)
        if isinstance(reason, str) and reason:
            raise LocalSupervisorError(reason) from exc
        raise
    if not isinstance(result, dict):
        raise LocalSupervisorError("ANALYTICS_EXECUTOR_RESULT_INVALID")
    return result


def _dispatch_task(
    *,
    task_id: str,
    dataset_id: str,
    data_root: Path,
    dataset_record_path: Path,
    manifest_path: Path,
    split_path: Path | None,
    protocol_path: Path | None,
    output_dir: Path,
    repository_root: Path,
    training_parameters: Mapping[str, Any],
    protocol_sha256: str | None = None,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    params = dict(training_parameters)
    if task_id == "bcqe-reader-density-agreement":
        from oncoprecision.training.density import train_density_model
        if split_path is None or protocol_path is None:
            raise LocalSupervisorError("DENSITY_SPLIT_AND_PROTOCOL_REQUIRED")
        allowed = {
            "image_size", "batch_size", "max_epochs", "patience", "learning_rate",
            "weight_decay", "label_smoothing", "seed", "bootstrap_draws",
            "resume_checkpoint_path",
        }
        if set(params) - allowed:
            raise LocalSupervisorError("DENSITY_TRAINING_PARAMETER_NOT_ALLOWLISTED")
        return train_density_model(
            data_root=data_root,
            dataset_manifest_path=manifest_path,
            split_manifest_path=split_path,
            output_dir=output_dir,
            repository_root=repository_root,
            protocol_path=protocol_path,
            **params,
        )
    if task_id == "bcqe-unsupervised-composition":
        from oncoprecision.training.bcqe_fcm import run_bcqe_fcm
        if protocol_path is None:
            raise LocalSupervisorError("FCM_PROTOCOL_REQUIRED")
        allowed = {
            "seed", "samples_per_patient", "max_iterations", "stability_repeats",
            "inference_batch_pixels", "uncertain_threshold", "map_images_per_split",
            "map_side", "minimum_patients", "image_batch_size",
        }
        if set(params) - allowed:
            raise LocalSupervisorError("FCM_TRAINING_PARAMETER_NOT_ALLOWLISTED")
        return run_bcqe_fcm(
            data_root=data_root,
            dataset_manifest_path=manifest_path,
            dataset_record_path=dataset_record_path,
            output_dir=output_dir,
            repository_root=repository_root,
            split_manifest_path=split_path,
            protocol_snapshot_path=protocol_path,
            **params,
        )
    if task_id == "nvce-feature-stability":
        from oncoprecision.training.research_analytics import run_nvce_feature_campaign
        if split_path is None or protocol_path is None or protocol_sha256 is None:
            raise LocalSupervisorError("NVCE_SPLIT_AND_PROTOCOL_REQUIRED")
        allowed = {
            "grid_rows", "grid_columns", "histogram_bins", "noise_levels",
            "stability_seed", "roi_foreground_polarity",
        }
        if set(params) - allowed:
            raise LocalSupervisorError("NVCE_PARAMETER_NOT_ALLOWLISTED")
        noise_levels = params.get("noise_levels", (0.001, 0.003, 0.005))
        if not isinstance(noise_levels, (list, tuple)):
            raise LocalSupervisorError("NVCE_NOISE_LEVELS_INVALID")
        return run_nvce_feature_campaign(
            data_root=data_root,
            manifest_path=manifest_path,
            split_manifest_path=split_path,
            protocol_path=protocol_path,
            protocol_sha256=protocol_sha256,
            output_dir=output_dir,
            repository_root=repository_root,
            dataset_id=dataset_id,
            grid=(
                int(params.get("grid_rows", 6)),
                int(params.get("grid_columns", 6)),
            ),
            histogram_bins=int(params.get("histogram_bins", 64)),
            noise_levels=tuple(float(value) for value in noise_levels),
            stability_seed=int(params.get("stability_seed", 42)),
            roi_foreground_polarity=str(params.get("roi_foreground_polarity", "bright")),
        )
    if task_id == "mlle-2d-measurement":
        from oncoprecision.training.research_analytics import run_mlle_measurement_campaign
        if split_path is None or protocol_path is None or protocol_sha256 is None:
            raise LocalSupervisorError("MLLE_SPLIT_AND_PROTOCOL_REQUIRED")
        allowed = {"min_area_px"}
        if set(params) - allowed:
            raise LocalSupervisorError("MLLE_PARAMETER_NOT_ALLOWLISTED")
        evidence_payload = dict(evidence or {})
        geometry_sha = evidence_payload.get("pixel_spacing_geometry_evidence_sha256")
        allow_spacing = (
            evidence_payload.get("pixel_spacing_geometry_validated") is True
            and isinstance(geometry_sha, str)
            and len(geometry_sha) == 64
            and all(character in "0123456789abcdef" for character in geometry_sha)
        )
        return run_mlle_measurement_campaign(
            data_root=data_root,
            manifest_path=manifest_path,
            split_manifest_path=split_path,
            protocol_path=protocol_path,
            protocol_sha256=protocol_sha256,
            output_dir=output_dir,
            repository_root=repository_root,
            dataset_id=dataset_id,
            min_area_px=int(params.get("min_area_px", 3)),
            allow_validated_spacing=allow_spacing,
            geometry_evidence_sha256=geometry_sha if allow_spacing else None,
        )
    if task_id in {"nvce-feature-stability", "mlle-2d-measurement"}:
        if protocol_path is None:
            raise LocalSupervisorError("ANALYTICS_FROZEN_PROTOCOL_REQUIRED")
        return _dispatch_analytics_campaign(
            task_id=task_id,
            manifest_path=manifest_path,
            split_path=split_path,
            protocol_path=protocol_path,
            output_dir=output_dir,
            repository_root=repository_root,
            dataset_record_path=dataset_record_path,
            training_parameters=params,
        )
    if task_id == "detection-lesion-localization":
        from oncoprecision.training.detection import train_spatial_detector
        if split_path is None or protocol_path is None:
            raise LocalSupervisorError("DETECTION_SPLIT_AND_PROTOCOL_REQUIRED")
        resume_checkpoint_path = params.pop("resume_checkpoint_path", None)
        if params:
            raise LocalSupervisorError("DETECTION_PARAMETER_OVERRIDES_NOT_YET_ALLOWLISTED")
        return train_spatial_detector(
            data_root=data_root,
            spatial_manifest_path=manifest_path,
            split_manifest_path=split_path,
            dataset_record_path=dataset_record_path,
            protocol_path=protocol_path,
            output_dir=output_dir,
            repository_root=repository_root,
            resume_checkpoint_path=resume_checkpoint_path,
        )
    if task_id in {
        "roi-anatomy-segmentation",
        "bcqe-supervised-tissue-segmentation",
        "lesion-segmentation",
    }:
        from oncoprecision.training.segmentation import train_mask_unet
        if split_path is None or protocol_path is None:
            raise LocalSupervisorError("MASK_SPLIT_AND_PROTOCOL_REQUIRED")
        resume_checkpoint_path = params.pop("resume_checkpoint_path", None)
        if params:
            raise LocalSupervisorError("MASK_PARAMETER_OVERRIDES_NOT_YET_ALLOWLISTED")
        return train_mask_unet(
            data_root=data_root,
            mask_manifest_path=manifest_path,
            split_manifest_path=split_path,
            dataset_record_path=dataset_record_path,
            protocol_path=protocol_path,
            output_dir=output_dir,
            repository_root=repository_root,
            resume_checkpoint_path=resume_checkpoint_path,
        )
    raise LocalSupervisorError("TASK_HAS_NO_AUTONOMOUS_EXECUTION_ADAPTER")


def _run_remote_bcqe_task(
    *,
    ledger: CampaignLedger,
    repository_root: Path,
    dataset: Mapping[str, Any],
    task: Mapping[str, Any],
    config: Mapping[str, Any],
    record_path: Path,
    evidence_path: Path,
    evidence: Mapping[str, Any],
    output_root: Path,
) -> dict[str, Any]:
    """Run the canonical remote BCQE operator inside the local campaign lease."""
    dataset_id = str(dataset["dataset_id"])
    task_id = str(task["task_id"])
    remote = task["training_parameters"]["remote_execution"]
    missing_gates = [
        gate for gate in _required_external_evidence_gates(task_id)
        if evidence.get(gate) is not True
    ]
    if missing_gates:
        return {
            "status": "BLOCKED",
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": "EXTERNAL_GOVERNANCE_EVIDENCE_MISSING",
            "missing_evidence_gates": missing_gates,
            "remote_network_preflight_attempted": False,
            "training_started": False,
            "clinical_deployment": "BLOCKED",
        }

    try:
        plan = build_training_plan(
            task_id=task_id,
            dataset_id=dataset_id,
            repository_root=repository_root,
            compatibility_registry_path=task["compatibility_registry_path"],
            adapter_registry_path=task["adapter_registry_path"],
            dataset_record_path=record_path,
            evidence=evidence,
        )
    except (TrainingOrchestrationError, OSError, ValueError, TypeError) as exc:
        return {
            "status": "BLOCKED",
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": str(exc)[:120] or "TASK_ADAPTER_PREFLIGHT_FAILED",
            "remote_network_preflight_attempted": False,
            "training_started": False,
            "clinical_deployment": "BLOCKED",
        }
    if not plan.get("can_execute"):
        return {
            "status": "BLOCKED",
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": str(plan.get("status", "TASK_NOT_EXECUTABLE")),
            "remote_network_preflight_attempted": False,
            "training_started": False,
            "clinical_deployment": "BLOCKED",
        }

    args = _remote_bcqe_namespace(
        remote,
        dataset_record_path=record_path,
        repository_root=repository_root,
    )
    try:
        from oncoprecision.training.remote_bcqe_cli import (
            prepare_remote_bcqe_operator_context,
        )

        local_context = prepare_remote_bcqe_operator_context(args)
        local_context.pop("identity_key", None)
        del local_context
    except Exception as exc:
        reason = getattr(exc, "code", None)
        if not isinstance(reason, str) or not reason:
            reason = str(exc)[:120] or "REMOTE_BCQE_LOCAL_PREFLIGHT_FAILED"
        return {
            "status": "BLOCKED",
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": reason,
            "remote_network_preflight_attempted": False,
            "training_started": False,
            "clinical_deployment": "BLOCKED",
        }

    split_path = Path(remote["frozen_split_manifest"]).expanduser().resolve(strict=True)
    bundle_path = Path(remote["bundle_path"]).expanduser().resolve(strict=True)
    protocol_path = Path(remote["protocol_snapshot"]).expanduser().resolve(strict=True)
    code = __import__("subprocess").run(
        ["git", "rev-parse", "HEAD"], cwd=repository_root,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    tree = __import__("subprocess").run(
        ["git", "rev-parse", "HEAD^{tree}"], cwd=repository_root,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    remote_identity = {
        key: value for key, value in remote.items()
        if key != "identity_key_file"
    }
    fingerprint_payload = {
        "dataset_id": dataset_id,
        "dataset_version": "1.0.0",
        "source_record": "zenodo:17740027",
        "task_id": task_id,
        "dataset_record_sha256": _file_sha256(record_path),
        "governance_evidence_sha256": _file_sha256(evidence_path),
        "frozen_split_sha256": _file_sha256(split_path),
        "bundle_sha256": _file_sha256(bundle_path),
        "protocol_snapshot_sha256": _file_sha256(protocol_path),
        "remote_execution": remote_identity,
        "code_commit_sha": code,
        "code_tree_sha": tree,
        "supervisor_contract": "local-autonomous-remote-bcqe-v1",
    }
    fingerprint = _sha256(fingerprint_payload)
    campaign_id = fingerprint[:32]
    # Remote BCQE retries reuse the same active Experiment Registry RUN_STARTED
    # event and run_root. The remote CLI verifies the full campaign identity and
    # each persisted per-image artifact before rehydration; it fails closed on any
    # source/split/protocol/config/code/key/run drift or a terminal Registry run.
    campaign_max_attempts = int(config["max_attempts"])
    claim = ledger.claim(
        campaign_id=campaign_id,
        dataset_id=dataset_id,
        task_id=task_id,
        fingerprint=fingerprint,
        lease_seconds=int(config["lease_seconds"]),
        max_attempts=campaign_max_attempts,
    )
    if not claim["claimed"]:
        return {
            "status": claim["status"],
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "attempt": claim["attempt"],
        }

    output_dir = output_root / task_id / campaign_id / f"attempt-{claim['attempt']}"
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    if output_dir.exists() and any(output_dir.iterdir()):
        report = {
            "status": "FAILED",
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": "CAMPAIGN_OUTPUT_DIRECTORY_NOT_EMPTY",
            "attempt": claim["attempt"],
            "clinical_deployment": "BLOCKED",
        }
        ledger.finish(
            campaign_id,
            status="FAILED",
            output_directory=output_dir,
            report=report,
            lease_token=claim["lease_token"],
            error_code=report["reason_code"],
        )
        return report

    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "remote-bcqe-operator-report.json"
    remote_network_preflight_attempted = False
    try:
        from oncoprecision.training.remote_bcqe_cli import main as remote_bcqe_main

        argv = _remote_bcqe_cli_argv(
            remote,
            dataset_record_path=record_path,
            repository_root=repository_root,
            report_json=report_path,
        )
        captured = io.StringIO()
        with CampaignLeaseHeartbeat(
            ledger,
            campaign_id=campaign_id,
            lease_token=claim["lease_token"],
            lease_seconds=int(config["lease_seconds"]),
        ):
            with redirect_stdout(captured):
                remote_network_preflight_attempted = True
                exit_code = remote_bcqe_main(argv)
        if not report_path.is_file():
            raise LocalSupervisorError("REMOTE_BCQE_OPERATOR_REPORT_NOT_CREATED")
        remote_report = _read_json(report_path, "REMOTE_BCQE_OPERATOR_REPORT_INVALID")
        remote_status = remote_report.get("status")
        success = (
            exit_code == 0
            and remote_status not in {"BLOCKED", "PARTIAL"}
        )
        reason_code = remote_report.get("reason_code")
        if success:
            report = {
                "schema_version": "1.0",
                "status": "COMPLETED",
                "campaign_id": campaign_id,
                "fingerprint": fingerprint,
                "dataset_id": dataset_id,
                "task_id": task_id,
                "dataset_version": "1.0.0",
                "dataset_record_sha256": fingerprint_payload["dataset_record_sha256"],
                "split_manifest_sha256": fingerprint_payload["frozen_split_sha256"],
                "protocol_snapshot_sha256": fingerprint_payload["protocol_snapshot_sha256"],
                "code_commit_sha": code,
                "code_tree_sha": tree,
                "attempt": claim["attempt"],
                "execution_mode": "LOCAL_SUPERVISOR_WITH_REMOTE_ZIP_RANGE_STREAMING",
                "network_access": "ZENODO_METADATA_AND_HTTP_RANGE_ONLY",
                "remote_network_preflight_attempted": True,
                "cache_max_bytes": remote["cache_max_bytes"],
                "candidate_status": "EXPLORATORY_ARTIFACT_NOT_A_CLASSIFIER",
                "clinical_deployment": "BLOCKED",
                "result": remote_report,
                "limitations": [
                    "B0/B1 outputs are exploratory unsupervised representations, not tissue truth or diagnostic results.",
                    "The remote operator accesses TRAIN and VALIDATION pixels only; TEST remains sealed.",
                    "The remote source-audit journal and BCQE feature/inference writer can resume only the same active Experiment Registry RUN_STARTED identity; per-image artifacts are rehydrated only after SHA-256 and source/split/processor/run bindings verify.",
                    "A changed audit, split, bundle, protocol, configuration, code commit/tree, identity-key version or terminal Registry run is not resumable; create a new governed experiment rather than cross-reusing artifacts.",
                    "The supervisor campaign ledger is local scheduling evidence, not WORM storage.",
                    "Clinical use and automated model promotion remain blocked.",
                ],
                "created_utc": _now(),
            }
            _write_local_json(output_dir / "automation-campaign.json", report)
            ledger.finish(
                campaign_id,
                status="COMPLETED",
                output_directory=output_dir,
                report=report,
                lease_token=claim["lease_token"],
            )
            return {
                "status": "COMPLETED",
                "campaign_id": campaign_id,
                "dataset_id": dataset_id,
                "task_id": task_id,
                "candidate_status": report["candidate_status"],
                "remote_status": remote_status,
                "clinical_deployment": "BLOCKED",
                "output_directory": str(output_dir),
            }

        safe_reason = (
            reason_code if isinstance(reason_code, str) and reason_code
            else "REMOTE_BCQE_OPERATOR_BLOCKED"
        )
        report = {
            "status": "BLOCKED" if remote_status == "BLOCKED" else "FAILED",
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "attempt": claim["attempt"],
            "reason_code": safe_reason[:120],
            "remote_result": remote_report,
            "remote_network_preflight_attempted": bool(
                remote_report.get(
                    "remote_network_preflight_attempted",
                    remote_network_preflight_attempted,
                )
            ),
            "clinical_deployment": "BLOCKED",
        }
        _write_local_json(output_dir / "automation-campaign.json", report)
        ledger.finish(
            campaign_id,
            status=report["status"],
            output_directory=output_dir,
            report=report,
            lease_token=claim["lease_token"],
            error_code=safe_reason[:120],
        )
        return report
    except Exception as exc:
        reason = getattr(exc, "code", None)
        if not isinstance(reason, str) or not reason:
            reason = str(exc)[:120] or type(exc).__name__.upper()
        report = {
            "status": "FAILED",
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "attempt": claim["attempt"],
            "reason_code": reason[:120],
            "remote_network_preflight_attempted": remote_network_preflight_attempted,
            "clinical_deployment": "BLOCKED",
        }
        try:
            _write_local_json(output_dir / "automation-campaign.json", report)
            ledger.finish(
                campaign_id,
                status="FAILED",
                output_directory=output_dir,
                report=report,
                lease_token=claim["lease_token"],
                error_code=reason[:120],
            )
        except LocalSupervisorError:
            pass
        return report


def _run_task(
    *,
    ledger: CampaignLedger,
    repository_root: Path,
    dataset: Mapping[str, Any],
    task: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    dataset_id = str(dataset["dataset_id"])
    task_id = str(task["task_id"])
    data_root = _resolve_directory(dataset["data_root"], "DATA_ROOT_INVALID")
    record_path = _resolve_file(dataset["dataset_record_path"], "DATASET_RECORD_INVALID")
    evidence_path = _resolve_file(dataset["evidence_path"], "EVIDENCE_FILE_INVALID")
    manifest_path = _absolute_path(task["manifest_path"], "DATASET_MANIFEST_PATH_INVALID")
    output_root = _absolute_path(task["output_root"], "OUTPUT_ROOT_INVALID")
    if _inside(output_root, repository_root) or _inside(output_root, data_root):
        raise LocalSupervisorError("OUTPUT_ROOT_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE")

    evidence = _read_json(evidence_path, "TASK_EVIDENCE_INVALID")
    record_payload = _read_json(record_path, "DATASET_RECORD_INVALID")
    from oncoprecision.governance.contracts import DatasetRecord

    try:
        dataset_record = DatasetRecord.from_dict(record_payload)
    except (TypeError, ValueError) as exc:
        raise LocalSupervisorError("DATASET_RECORD_INVALID") from exc
    if dataset_record.dataset_id != dataset_id:
        raise LocalSupervisorError("DATASET_RECORD_ID_MISMATCH")
    if dataset_record.admission_status.value != "ACCEPTED":
        return {
            "status": "BLOCKED",
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": "DATASET_GOVERNANCE_NOT_ACCEPTED",
            "clinical_deployment": "BLOCKED",
            "pixel_audit_started": False,
        }

    if task["training_parameters"].get("remote_execution") is not None:
        if task_id != "bcqe-unsupervised-composition":
            raise LocalSupervisorError("REMOTE_EXECUTION_TASK_ID_MISMATCH")
        return _run_remote_bcqe_task(
            ledger=ledger,
            repository_root=repository_root,
            dataset=dataset,
            task=task,
            config=config,
            record_path=record_path,
            evidence_path=evidence_path,
            evidence=evidence,
            output_root=output_root,
        )

    split_path = (
        _absolute_path(task["split_manifest_path"], "SPLIT_MANIFEST_PATH_INVALID")
        if task["split_manifest_path"] is not None else None
    )
    if split_path is not None and (
        _inside(split_path, repository_root) or _inside(split_path, data_root)
    ):
        raise LocalSupervisorError("SPLIT_MANIFEST_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE")

    if task_id == "bcqe-reader-density-agreement":
        # Human/institutional approvals are checked BEFORE AIME pixel audit.
        external_gates = (
            "rights_and_license_reviewed",
            "local_authorization_approved",
            "privacy_and_deidentification_reviewed",
            "density_label_semantics_verified",
        )
        missing_external = [gate for gate in external_gates if evidence.get(gate) is not True]
        if missing_external:
            return {
                "status": "BLOCKED",
                "dataset_id": dataset_id,
                "task_id": task_id,
                "reason_code": "EXTERNAL_GOVERNANCE_EVIDENCE_MISSING",
                "missing_evidence_gates": missing_external,
                "pixel_audit_started": False,
                "clinical_deployment": "BLOCKED",
            }
        if task["auto_audit_mammo_mx"] is True:
            metadata_file = data_root / "Metadata.csv"
            acquisition_file = data_root / "mammo_mx_acquisition_manifest.json"
            audit_report_file = data_root / "bcqe_density_audit_report.json"
            signature_file = data_root / "analysis-control" / "supervisor-source-signature.json"
            source_signature_before, source_inventory_count = _mammo_mx_source_signature(data_root)
            needs_audit = (
                not manifest_path.is_file()
                or not audit_report_file.is_file()
                or not signature_file.is_file()
            )
            if not needs_audit:
                existing_manifest = _read_dataset_manifest(manifest_path)
                signature_payload = _read_json(signature_file, "MAMMO_MX_SOURCE_SIGNATURE_INVALID")
                if (
                    signature_payload.get("source_signature_sha256") != source_signature_before
                    or signature_payload.get("source_inventory_count") != source_inventory_count
                    or existing_manifest.get("metadata_sha256") != _file_sha256(metadata_file)
                    or existing_manifest.get("acquisition_manifest_sha256") != _file_sha256(acquisition_file)
                ):
                    needs_audit = True
            if needs_audit:
                _preflight_mammo_mx_acquisition(data_root)
                dataset_manifest = _prepare_mammo_mx_manifest(
                    dataset=dataset, manifest_path=manifest_path
                )
                source_signature_after, source_inventory_after = _mammo_mx_source_signature(data_root)
                if (
                    source_signature_after != source_signature_before
                    or source_inventory_after != source_inventory_count
                ):
                    raise LocalSupervisorError("MAMMO_MX_SOURCE_CHANGED_DURING_AUDIT")
                _write_local_json(
                    signature_file,
                    {
                        "schema_version": "1.0",
                        "source_signature_sha256": source_signature_after,
                        "source_inventory_count": source_inventory_after,
                        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
                        "recorded_utc": _now(),
                    },
                )
            else:
                dataset_manifest = _read_dataset_manifest(manifest_path)
        else:
            if not manifest_path.is_file():
                raise LocalSupervisorError("DENSITY_DATASET_MANIFEST_MISSING")
            dataset_manifest = _read_dataset_manifest(manifest_path)

        if dataset_manifest.get("dataset_id") != dataset_id:
            raise LocalSupervisorError("DATASET_MANIFEST_ID_MISMATCH")
        if dataset_manifest.get("admission_status") != "ACCEPTED":
            raise LocalSupervisorError("DATASET_MANIFEST_NOT_ADMITTED")
        if dataset_manifest.get("full_cohort_archive_coverage") is not True:
            raise LocalSupervisorError("MAMMO_MX_FULL_COHORT_REQUIRED")

        audit_report_path = data_root / "bcqe_density_audit_report.json"
        if not audit_report_path.is_file():
            raise LocalSupervisorError("MAMMO_MX_SOURCE_AUDIT_REPORT_MISSING")
        audit_report = _read_json(audit_report_path, "MAMMO_MX_AUDIT_REPORT_INVALID")
        if audit_report.get("training_eligible") is not True:
            raise LocalSupervisorError("MAMMO_MX_SOURCE_AUDIT_NOT_TRAINING_ELIGIBLE")
        if audit_report.get("manifest_sha256") != dataset_manifest.get("manifest_sha256"):
            raise LocalSupervisorError("MAMMO_MX_AUDIT_MANIFEST_HASH_MISMATCH")
        entries = dataset_manifest.get("entries")
        if not isinstance(entries, list) or not entries:
            raise LocalSupervisorError("MAMMO_MX_DATASET_ENTRIES_MISSING")
        if (
            audit_report.get("decoded_image_count") != len(entries)
            or audit_report.get("matched_image_count") != len(entries)
        ):
            raise LocalSupervisorError("MAMMO_MX_AUDIT_IMAGE_COUNT_MISMATCH")
        if any(
            not isinstance(item.get("patient_internal_id"), str)
            or len(item["patient_internal_id"]) != 34
            or not item["patient_internal_id"].startswith("p_")
            or item.get("patient_identity_source") != "IMAGE_ID_PATIENT_TOKEN_HMAC"
            for item in entries
        ):
            raise LocalSupervisorError("MAMMO_MX_PATIENT_LINKAGE_NOT_VERIFIED")
        if split_path is None:
            raise LocalSupervisorError("DENSITY_SPLIT_MANIFEST_PATH_REQUIRED")
        split_manifest = _ensure_density_split(
            manifest_path=manifest_path,
            split_path=split_path,
            dataset_manifest=dataset_manifest,
            seed=int(task["training_parameters"].get("seed", 20261222)),
        )
        if split_manifest.get("split_unit") != "PATIENT":
            raise LocalSupervisorError("DENSITY_SPLIT_UNIT_NOT_PATIENT")
        evidence_for_plan = dict(evidence)
        evidence_for_plan.update({
            "source_integrity_verified": True,
            "patient_linkage_verified": True,
            "patient_grouped_partition_verified": True,
        })
        split_sha = split_manifest["split_manifest_sha256"]
    else:
        evidence_for_plan = dict(evidence)
        required_external = _required_external_evidence_gates(task_id)
        missing = [
            gate for gate in required_external
            if evidence_for_plan.get(gate) is not True
        ]
        if missing:
            return {
                "status": "BLOCKED",
                "dataset_id": dataset_id,
                "task_id": task_id,
                "reason_code": "EXTERNAL_GOVERNANCE_EVIDENCE_MISSING",
                "missing_evidence_gates": missing,
                "clinical_deployment": "BLOCKED",
            }
        if not manifest_path.is_file():
            raise LocalSupervisorError("DATASET_MANIFEST_MISSING")
        if task_id in {"nvce-feature-stability", "mlle-2d-measurement"}:
            if split_path is None or not split_path.is_file():
                raise LocalSupervisorError("TASK_SPLIT_MANIFEST_REQUIRED")
            from oncoprecision.training.research_analytics import _validate_manifest
            expected_kind = (
                "NVCE_FEATURE_EXTRACTION"
                if task_id == "nvce-feature-stability"
                else "MLLE_2D_MEASUREMENT"
            )
            validated_manifest, manifest_sha, split_sha = _validate_manifest(
                manifest_path,
                expected_dataset_id=dataset_id,
                expected_kind=expected_kind,
                split_path=split_path,
                repository_root=repository_root,
            )
            dataset_manifest = {
                "schema_version": validated_manifest["schema_version"],
                "dataset_id": validated_manifest["dataset_id"],
                "source_version": validated_manifest["dataset_version"],
                "admission_status": validated_manifest["admission_status"],
                "manifest_sha256": manifest_sha,
                "entries": validated_manifest["entries"],
                "analysis_kind": expected_kind,
            }
        else:
            dataset_manifest = _read_dataset_manifest(manifest_path)
            if dataset_manifest.get("dataset_id") != dataset_id:
                raise LocalSupervisorError("DATASET_MANIFEST_ID_MISMATCH")
            if dataset_manifest.get("admission_status") != "ACCEPTED":
                raise LocalSupervisorError("DATASET_MANIFEST_NOT_ADMITTED")
            if task_id != "bcqe-unsupervised-composition":
                if split_path is None or not split_path.is_file():
                    raise LocalSupervisorError("TASK_SPLIT_MANIFEST_REQUIRED")
            split_sha = (
                _file_sha256(split_path)
                if split_path is not None and split_path.is_file()
                else None
            )

    plan = build_training_plan(
        task_id=task_id,
        dataset_id=dataset_id,
        repository_root=repository_root,
        compatibility_registry_path=task["compatibility_registry_path"],
        adapter_registry_path=task["adapter_registry_path"],
        dataset_record_path=record_path,
        evidence=evidence_for_plan,
    )
    if not plan.get("can_execute"):
        return {
            "status": "BLOCKED",
            "task_id": task_id,
            "dataset_id": dataset_id,
            "reason_code": plan.get("status", "TASK_NOT_EXECUTABLE"),
            "clinical_deployment": "BLOCKED",
        }

    protocol_path = (
        _resolve_file(task["protocol_path"], "TASK_PROTOCOL_INVALID")
        if task["protocol_path"] is not None else None
    )
    if protocol_path is None:
        raise LocalSupervisorError("TASK_PROTOCOL_REQUIRED")
    if task_id == "bcqe-reader-density-agreement" and (
        _inside(protocol_path, repository_root) or _inside(protocol_path, data_root)
    ):
        raise LocalSupervisorError("FROZEN_DENSITY_PROTOCOL_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE")
    _, protocol_sha = _load_protocol(protocol_path, task_id=task_id)

    code = __import__("subprocess").run(
        ["git", "rev-parse", "HEAD"], cwd=repository_root,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    tree = __import__("subprocess").run(
        ["git", "rev-parse", "HEAD^{tree}"], cwd=repository_root,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    fingerprint_payload = {
        "dataset_id": dataset_id,
        "task_id": task_id,
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_manifest_sha256": split_sha,
        "protocol_sha256": protocol_sha,
        "dataset_record_sha256": _file_sha256(record_path),
        "governance_evidence_sha256": _file_sha256(evidence_path),
        "training_parameters": dict(task["training_parameters"]),
        "code_commit_sha": code,
        "code_tree_sha": tree,
        "supervisor_contract": "local-autonomous-training-v1",
    }
    fingerprint = _sha256(fingerprint_payload)
    campaign_id = fingerprint[:32]
    claim = ledger.claim(
        campaign_id=campaign_id,
        dataset_id=dataset_id,
        task_id=task_id,
        fingerprint=fingerprint,
        lease_seconds=int(config["lease_seconds"]),
        max_attempts=int(config["max_attempts"]),
    )
    if not claim["claimed"]:
        return {
            "status": claim["status"],
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "attempt": claim["attempt"],
        }

    output_dir = output_root / task_id / campaign_id / f"attempt-{claim['attempt']}"
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    if output_dir.exists() and any(output_dir.iterdir()):
        ledger.finish(
            campaign_id,
            status="FAILED",
            output_directory=output_dir,
            report={"status": "FAILED", "reason_code": "CAMPAIGN_OUTPUT_DIRECTORY_NOT_EMPTY"},
            lease_token=claim["lease_token"],
            error_code="CAMPAIGN_OUTPUT_DIRECTORY_NOT_EMPTY",
        )
        return {
            "status": "FAILED",
            "campaign_id": campaign_id,
            "reason_code": "CAMPAIGN_OUTPUT_DIRECTORY_NOT_EMPTY",
        }
    try:
        with CampaignLeaseHeartbeat(
            ledger,
            campaign_id=campaign_id,
            lease_token=claim["lease_token"],
            lease_seconds=int(config["lease_seconds"]),
        ):
            dispatch_parameters = dict(task["training_parameters"])
            if task_id in {
                "bcqe-reader-density-agreement",
                "detection-lesion-localization",
                "roi-anatomy-segmentation",
                "bcqe-supervised-tissue-segmentation",
                "lesion-segmentation",
            }:
                checkpoint_root = output_root / ".checkpoints" / task_id
                dispatch_parameters["resume_checkpoint_path"] = str(
                    checkpoint_root / f"{campaign_id}.pt"
                )
            result = _dispatch_task(
                task_id=task_id,
                dataset_id=dataset_id,
                data_root=data_root,
                dataset_record_path=record_path,
                manifest_path=manifest_path,
                split_path=split_path,
                protocol_path=protocol_path,
                output_dir=output_dir,
                repository_root=repository_root,
                training_parameters=dispatch_parameters,
                protocol_sha256=protocol_sha,
                evidence=evidence_for_plan,
            )
        if task_id == "bcqe-reader-density-agreement":
            calibration_status = str(result.get("calibration_status", "UNKNOWN"))
            if result.get("test_evaluated_in_this_run") is not True:
                candidate_status = "NOT_PROMOTABLE_NO_NEW_SEALED_TEST_EVALUATION"
            elif calibration_status == "CALIBRATED":
                candidate_status = "RESEARCH_CANDIDATE_PENDING_EXPERIMENT_REGISTRY_VERIFICATION"
            else:
                candidate_status = "NOT_PROMOTABLE_CALIBRATION_NOT_ESTABLISHED"
        elif task_id == "bcqe-unsupervised-composition":
            calibration_status = "NOT_APPLICABLE_UNSUPERVISED"
            candidate_status = "EXPLORATORY_ARTIFACT_NOT_A_CLASSIFIER"
        elif task_id == "nvce-feature-stability":
            calibration_status = "NOT_APPLICABLE_DETERMINISTIC_FEATURE_EXTRACTION"
            candidate_status = "EXPLORATORY_FEATURES_PENDING_REPEAT_ACQUISITION_VALIDATION"
        elif task_id == "mlle-2d-measurement":
            calibration_status = "NOT_APPLICABLE_DETERMINISTIC_MEASUREMENT"
            candidate_status = "MEASUREMENT_ARTIFACT_PENDING_GEOMETRY_AND_EXPERT_REVIEW"
        else:
            calibration_status = "NOT_IMPLEMENTED_FOR_TASK"
            candidate_status = "RESEARCH_ARTIFACT_PENDING_INDEPENDENT_REVIEW"
        report = {
            "schema_version": "1.0",
            "status": "COMPLETED",
            "campaign_id": campaign_id,
            "fingerprint": fingerprint,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
            "split_manifest_sha256": split_sha,
            "protocol_sha256": protocol_sha,
            "code_commit_sha": code,
            "code_tree_sha": tree,
            "attempt": claim["attempt"],
            "calibration_status": calibration_status,
            "candidate_status": candidate_status,
            "clinical_deployment": "BLOCKED",
            "execution_mode": "LOCAL_ONLY",
            "network_access": "NOT_USED_BY_SUPERVISOR",
            "result": result,
            "limitations": [
                "The supervisor does not authenticate external rights, ethics or institutional approval documents.",
                "A model candidate is not a clinical model or medical-device authorization.",
                "Model promotion into production is intentionally not automated.",
                "Pathology/malignancy remains blocked by the canonical compatibility registry.",
            ],
            "created_utc": _now(),
        }
        report_path = output_dir / "automation-campaign.json"
        report_path.write_text(
            json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        ledger.finish(
            campaign_id,
            status="COMPLETED",
            output_directory=output_dir,
            report=report,
            lease_token=claim["lease_token"],
        )
        return {
            "status": "COMPLETED",
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "calibration_status": calibration_status,
            "candidate_status": candidate_status,
            "clinical_deployment": "BLOCKED",
            "output_directory": str(output_dir),
        }
    except Exception as exc:
        code = getattr(exc, "code", None)
        if not isinstance(code, str) or not code:
            code = type(exc).__name__.upper()[:100]
        retryable = (
            getattr(exc, "retryable", False) is True
            or isinstance(exc, (TimeoutError, ConnectionError))
        )
        report = {
            "status": "FAILED",
            "campaign_id": campaign_id,
            "dataset_id": dataset_id,
            "task_id": task_id,
            "reason_code": code,
            "retryable": retryable,
            "attempt": claim["attempt"],
            "clinical_deployment": "BLOCKED",
        }
        ledger.finish(
            campaign_id,
            status="FAILED",
            output_directory=output_dir,
            report=report,
            lease_token=claim["lease_token"],
            error_code=code,
        )
        return report


def _remote_bcqe_namespace(
    remote: Mapping[str, Any],
    *,
    dataset_record_path: Path,
    repository_root: Path,
    report_json: Path | None = None,
    run_root: Path | None = None,
) -> argparse.Namespace:
    """Build the exact operator context consumed by the canonical remote BCQE CLI."""
    return argparse.Namespace(
        timeout_seconds=float(remote["timeout_seconds"]),
        report_json=report_json,
        execute_bcqe=True,
        dataset_record=dataset_record_path,
        identity_key_file=Path(remote["identity_key_file"]),
        identity_key_version=remote["identity_key_version"],
        catalog_db=Path(remote["catalog_db"]),
        cache_root=Path(remote["cache_root"]),
        cache_max_bytes=int(remote["cache_max_bytes"]),
        journal_db=Path(remote["journal_db"]),
        audit_output_dir=Path(remote["audit_output_dir"]),
        frozen_split_manifest=Path(remote["frozen_split_manifest"]),
        experiment_registry_db=Path(remote["experiment_registry_db"]),
        experiment_id=remote["experiment_id"],
        run_root=run_root or Path(remote["run_root"]),
        bundle_path=Path(remote["bundle_path"]),
        protocol_snapshot=Path(remote["protocol_snapshot"]),
        repository_root=repository_root,
        trust_store_path=(
            Path(remote["trust_store_path"])
            if remote.get("trust_store_path") is not None
            else None
        ),
    )


def _remote_bcqe_cli_argv(
    remote: Mapping[str, Any],
    *,
    dataset_record_path: Path,
    repository_root: Path,
    report_json: Path,
    run_root: Path | None = None,
) -> list[str]:
    """Build a deterministic argument vector; never interpolate a shell command."""
    args = _remote_bcqe_namespace(
        remote,
        dataset_record_path=dataset_record_path,
        repository_root=repository_root,
        report_json=report_json,
        run_root=run_root,
    )
    values = [
        "--execute-bcqe",
        "--timeout-seconds", str(args.timeout_seconds),
        "--report-json", str(args.report_json),
        "--dataset-record", str(args.dataset_record),
        "--identity-key-file", str(args.identity_key_file),
        "--identity-key-version", str(args.identity_key_version),
        "--catalog-db", str(args.catalog_db),
        "--cache-root", str(args.cache_root),
        "--cache-max-bytes", str(args.cache_max_bytes),
        "--journal-db", str(args.journal_db),
        "--audit-output-dir", str(args.audit_output_dir),
        "--frozen-split-manifest", str(args.frozen_split_manifest),
        "--experiment-registry-db", str(args.experiment_registry_db),
        "--experiment-id", str(args.experiment_id),
        "--run-root", str(args.run_root),
        "--bundle-path", str(args.bundle_path),
        "--protocol-snapshot", str(args.protocol_snapshot),
        "--repository-root", str(args.repository_root),
    ]
    if args.trust_store_path is not None:
        values.extend(["--trust-store-path", str(args.trust_store_path)])
    return values


def _preflight_registered_task(
    *,
    task: Mapping[str, Any],
    dataset_id: str,
    repository_root: Path,
    data_root: Path,
    record_path: Path,
    evidence_path: Path,
    record: Any,
    evidence: Mapping[str, Any],
    record_error: str | None,
    evidence_error: str | None,
) -> dict[str, Any]:
    """Read-only task preflight for already-registered non-density adapters."""
    task_id = str(task["task_id"])
    checks: dict[str, Any] = {}
    blockers: list[str] = []

    record_ok = (
        record is not None
        and record.dataset_id == dataset_id
        and record.admission_status.value == "ACCEPTED"
        and record_error is None
    )
    checks["dataset_record"] = {
        "status": "PASS" if record_ok else "BLOCKED",
        "dataset_id_matches": record is not None and record.dataset_id == dataset_id,
        "admission_status": (
            record.admission_status.value if record is not None else "INVALID"
        ),
        "authenticated_by_software": False,
        **({"reason_code": record_error} if record_error else {}),
    }
    if not record_ok:
        blockers.append(record_error or "DATASET_GOVERNANCE_NOT_ACCEPTED")

    required_gates = _required_external_evidence_gates(task_id)
    missing_gates = [name for name in required_gates if evidence.get(name) is not True]
    checks["external_governance"] = {
        "status": "PASS" if not missing_gates and evidence_error is None else "BLOCKED",
        "required_gates": list(required_gates),
        "missing_gates": missing_gates,
        "authenticated_by_software": False,
        **({"reason_code": evidence_error} if evidence_error else {}),
    }
    if missing_gates or evidence_error:
        blockers.append(
            "EXTERNAL_GOVERNANCE_GATES_MISSING:"
            + ",".join(missing_gates or ["EVIDENCE_FILE_INVALID"])
        )

    remote_execution = task["training_parameters"].get("remote_execution")
    manifest: dict[str, Any] | None = None
    if remote_execution is not None:
        checks["task_manifest"] = {
            "status": "DEFERRED_TO_REMOTE_AIME_AUDIT",
            "dataset_id": dataset_id,
            "full_archive_download": False,
            "full_cohort_manifest_created": False,
        }
        remote_split_path = Path(remote_execution["frozen_split_manifest"])
        try:
            split_payload = _read_json(
                _resolve_file(remote_split_path, "REMOTE_BCQE_SPLIT_INVALID"),
                "REMOTE_BCQE_SPLIT_INVALID",
            )
            if split_payload.get("split_unit") != "PATIENT":
                raise LocalSupervisorError("REMOTE_BCQE_SPLIT_UNIT_MUST_BE_PATIENT")
            checks["patient_split"] = {
                "status": "PASS",
                "split_unit": "PATIENT",
                "split_manifest_sha256": _file_sha256(remote_split_path),
            }
        except (LocalSupervisorError, OSError, ValueError, TypeError) as exc:
            checks["patient_split"] = {
                "status": "BLOCKED",
                "reason_code": str(exc)[:120] or "REMOTE_BCQE_SPLIT_INVALID",
            }
            blockers.append(str(exc)[:120] or "REMOTE_BCQE_SPLIT_INVALID")

        try:
            remote_args = _remote_bcqe_namespace(
                remote_execution,
                dataset_record_path=record_path,
                repository_root=repository_root,
            )
            from oncoprecision.training.remote_bcqe_cli import (
                prepare_remote_bcqe_operator_context,
            )

            context = prepare_remote_bcqe_operator_context(remote_args)
            context.pop("identity_key", None)
            checks["remote_bcqe_preregistration"] = {
                "status": "PASS",
                "experiment_id": remote_execution["experiment_id"],
                "active_registry_run_verified": True,
                "bundle_and_frozen_protocol_verified": True,
                "remote_range_requests_made": 0,
                "dicom_pixels_accessed": False,
                "cache_directory_already_provisioned": True,
            }
            checks["frozen_protocol"] = {
                "status": "PASS",
                "protocol_snapshot": str(remote_execution["protocol_snapshot"]),
                "freeze_receipt_verified": True,
                "external_approval_authenticated": False,
            }
        except Exception as exc:
            reason = getattr(exc, "code", None)
            if not isinstance(reason, str) or not reason:
                reason = str(exc)[:120] or "REMOTE_BCQE_LOCAL_PREFLIGHT_FAILED"
            checks["remote_bcqe_preregistration"] = {
                "status": "BLOCKED",
                "reason_code": reason,
                "remote_range_requests_made": 0,
                "dicom_pixels_accessed": False,
            }
            checks["frozen_protocol"] = {
                "status": "BLOCKED",
                "reason_code": reason,
                "freeze_receipt_verified": False,
            }
            blockers.append(reason)
    else:
        analytics_split_validated = False
        try:
            manifest_path = _resolve_file(task["manifest_path"], "TASK_MANIFEST_INVALID")
            if _inside(manifest_path, repository_root):
                raise LocalSupervisorError("TASK_MANIFEST_PATH_COLLISION")
            if task_id in {"nvce-feature-stability", "mlle-2d-measurement"}:
                split_required = True
                if task.get("split_manifest_path") is None:
                    raise LocalSupervisorError("TASK_SPLIT_MANIFEST_REQUIRED")
                split_path = _resolve_file(
                    task["split_manifest_path"], "TASK_SPLIT_MANIFEST_INVALID"
                )
                if (
                    _inside(split_path, repository_root)
                    or _inside(split_path, data_root)
                ):
                    raise LocalSupervisorError("TASK_SPLIT_MANIFEST_PATH_COLLISION")
                from oncoprecision.training.research_analytics import _validate_manifest
                expected_kind = (
                    "NVCE_FEATURE_EXTRACTION"
                    if task_id == "nvce-feature-stability"
                    else "MLLE_2D_MEASUREMENT"
                )
                manifest, manifest_sha, split_sha = _validate_manifest(
                    manifest_path,
                    expected_dataset_id=dataset_id,
                    expected_kind=expected_kind,
                    split_path=split_path,
                    repository_root=repository_root,
                )
                checks["task_manifest"] = {
                    "status": "PASS",
                    "analysis_kind": expected_kind,
                    "manifest_sha256": manifest_sha,
                    "dataset_id_matches": True,
                    "admission_status": "ACCEPTED",
                    "entry_count": len(manifest["entries"]),
                    "pixel_arrays_opened": False,
                }
                checks["patient_split"] = {
                    "status": "PASS",
                    "split_unit": "PATIENT",
                    "split_manifest_sha256": split_sha,
                    "split_and_asset_patient_assignments_verified": True,
                    "test_pixel_access": "NOT_ACCESSED",
                }
                analytics_split_validated = True
            else:
                manifest = _read_dataset_manifest(manifest_path)
                valid = (
                    manifest.get("dataset_id") == dataset_id
                    and manifest.get("admission_status") == "ACCEPTED"
                )
                checks["task_manifest"] = {
                    "status": "PASS" if valid else "BLOCKED",
                    "manifest_sha256": manifest.get("manifest_sha256"),
                    "dataset_id_matches": manifest.get("dataset_id") == dataset_id,
                    "admission_status": manifest.get("admission_status"),
                    "full_cohort_coverage": manifest.get("full_cohort_archive_coverage"),
                }
                if not valid:
                    blockers.append("TASK_MANIFEST_DATASET_OR_ADMISSION_MISMATCH")
        except (LocalSupervisorError, OSError, ValueError, TypeError) as exc:
            checks["task_manifest"] = {
                "status": "BLOCKED",
                "reason_code": str(exc)[:120] or "TASK_MANIFEST_INVALID",
                **(
                    {"pixel_arrays_opened": False, "test_pixel_access": "NOT_ACCESSED"}
                    if task_id in {"nvce-feature-stability", "mlle-2d-measurement"}
                    else {}
                ),
            }
            blockers.append(str(exc)[:120] or "TASK_MANIFEST_INVALID")

        split_required = task_id != "bcqe-unsupervised-composition"
        if not analytics_split_validated:
            if task.get("split_manifest_path") is None:
                checks["patient_split"] = {
                    "status": "BLOCKED" if split_required else "NOT_REQUIRED_BY_LOCAL_FCM_ADAPTER",
                    "split_unit": None,
                }
                if split_required:
                    blockers.append("TASK_SPLIT_MANIFEST_REQUIRED")
            else:
                try:
                    split_path = _resolve_file(
                        task["split_manifest_path"], "TASK_SPLIT_MANIFEST_INVALID"
                    )
                    if (
                        _inside(split_path, repository_root)
                        or _inside(split_path, data_root)
                    ):
                        raise LocalSupervisorError("TASK_SPLIT_MANIFEST_PATH_COLLISION")
                    split_payload = _read_json(split_path, "TASK_SPLIT_MANIFEST_INVALID")
                    split_unit = split_payload.get("split_unit")
                    split_ok = split_unit == "PATIENT"
                    checks["patient_split"] = {
                        "status": "PASS" if split_ok else "BLOCKED",
                        "split_unit": split_unit,
                        "split_manifest_sha256": _file_sha256(split_path),
                    }
                    if not split_ok:
                        blockers.append("TASK_SPLIT_UNIT_MUST_BE_PATIENT")
                except (LocalSupervisorError, OSError, ValueError, TypeError) as exc:
                    checks["patient_split"] = {
                        "status": "BLOCKED",
                        "reason_code": str(exc)[:120] or "TASK_SPLIT_MANIFEST_INVALID",
                    }
                    blockers.append(str(exc)[:120] or "TASK_SPLIT_MANIFEST_INVALID")

        try:
            protocol_path = _resolve_file(task["protocol_path"], "TASK_PROTOCOL_INVALID")
            if _inside(protocol_path, data_root):
                raise LocalSupervisorError("FROZEN_PROTOCOL_PATH_COLLISION")
            if _inside(protocol_path, repository_root):
                frozen_root = repository_root / "docs" / "research" / "protocol-freezes"
                if not _inside(protocol_path, frozen_root):
                    raise LocalSupervisorError("FROZEN_PROTOCOL_MUST_USE_IMMUTABLE_SNAPSHOT")
            protocol, protocol_sha256 = _load_protocol(protocol_path, task_id=task_id)
            checks["frozen_protocol"] = {
                "status": "PASS",
                "protocol_id": protocol.get("protocol_id"),
                "protocol_sha256": protocol_sha256,
                "freeze_receipt_verified": True,
                "external_approval_authenticated": False,
            }
        except (LocalSupervisorError, OSError, ValueError, TypeError) as exc:
            checks["frozen_protocol"] = {
                "status": "BLOCKED",
                "reason_code": str(exc)[:120] or "TASK_PROTOCOL_INVALID",
                "freeze_receipt_verified": False,
            }
            blockers.append(str(exc)[:120] or "TASK_PROTOCOL_INVALID")

    plan: dict[str, Any] | None = None
    try:
        plan = build_training_plan(
            task_id=task_id,
            dataset_id=dataset_id,
            repository_root=repository_root,
            compatibility_registry_path=task["compatibility_registry_path"],
            adapter_registry_path=task["adapter_registry_path"],
            dataset_record_path=record_path,
            evidence=evidence,
        )
        checks["task_adapter"] = {
            "status": "PASS" if plan.get("can_execute") else "BLOCKED",
            "implementation_state": plan.get("implementation_state"),
            "compatibility_decision": plan.get("compatibility", {}).get("decision"),
            "execution_status": plan.get("status"),
            "entrypoint": plan.get("adapter", {}).get("entrypoint"),
        }
        if not plan.get("can_execute"):
            blockers.append(str(plan.get("status", "TASK_ADAPTER_NOT_EXECUTABLE")))
    except (TrainingOrchestrationError, OSError, ValueError, TypeError) as exc:
        checks["task_adapter"] = {
            "status": "BLOCKED",
            "reason_code": str(exc)[:120] or "TASK_ADAPTER_PREFLIGHT_FAILED",
        }
        blockers.append(str(exc)[:120] or "TASK_ADAPTER_PREFLIGHT_FAILED")

    if task_id == "physics-equipment-qa":
        blockers.append("PHYSICAL_QA_REQUIRES_SEPARATE_PHANTOM_WORKFLOW")

    ready = (
        not blockers
        and (manifest is not None or remote_execution is not None)
        and plan is not None
        and bool(plan.get("can_execute"))
    )
    return {
        "task_id": task_id,
        "status": "PREFLIGHT_PASS" if ready else "BLOCKED",
        "checks": checks,
        "blockers": blockers,
        "next_stage": (
            "REMOTE_RANGE_PREFLIGHT_AND_STREAMED_BCQE_EXECUTION_READY"
            if ready and remote_execution is not None
            else "TASK_ADAPTER_EXECUTION_READY"
            if ready
            else "RESOLVE_TASK_SPECIFIC_GATES_AND_RERUN_PREFLIGHT"
        ),
        "training_started": False,
        "clinical_deployment": "BLOCKED",
    }


def _preflight_analytics_campaign(
    *,
    repository_root: Path,
    data_root: Path,
    dataset_id: str,
    dataset_record_path: Path,
    evidence: Mapping[str, Any],
    task: Mapping[str, Any],
) -> dict[str, Any]:
    """Read-only preflight for task-specific NVCE/MLLE manifests and frozen splits."""
    task_id = str(task["task_id"])
    manifest_path = _absolute_path(task["manifest_path"], "ANALYTICS_MANIFEST_PATH_INVALID")
    split_path = _absolute_path(task["split_manifest_path"], "ANALYTICS_SPLIT_PATH_INVALID")
    protocol_path = _resolve_file(task["protocol_path"], "ANALYTICS_PROTOCOL_PATH_INVALID")
    output_root = _absolute_path(task["output_root"], "ANALYTICS_OUTPUT_PATH_INVALID")
    for label, candidate in (
        ("manifest", manifest_path), ("split", split_path), ("protocol", protocol_path),
    ):
        if _inside(candidate, repository_root) or _inside(candidate, data_root):
            raise LocalSupervisorError("ANALYTICS_INPUT_PATH_MUST_BE_EXTERNAL:" + label)
    if _inside(output_root, repository_root) or _inside(output_root, data_root):
        raise LocalSupervisorError("ANALYTICS_OUTPUT_PATH_MUST_BE_EXTERNAL")
    from oncoprecision.training.research_analytics import _validate_manifest
    expected_kind = (
        "NVCE_FEATURE_EXTRACTION"
        if task_id == "nvce-feature-stability"
        else "MLLE_2D_MEASUREMENT"
    )
    manifest, manifest_sha256, split_sha256 = _validate_manifest(
        manifest_path,
        expected_dataset_id=dataset_id,
        expected_kind=expected_kind,
        split_path=split_path,
        repository_root=repository_root,
    )
    _, protocol_sha256 = _load_protocol(protocol_path, task_id=task_id)
    common_gates = (
        "rights_and_license_reviewed",
        "local_authorization_approved",
        "privacy_and_deidentification_reviewed",
        "source_integrity_verified",
        "patient_linkage_verified",
        "patient_grouped_partition_verified",
    )
    task_gates = {
        "nvce-feature-stability": (
            "roi_mask_semantics_verified",
            "feature_panel_frozen",
        ),
        "mlle-2d-measurement": (
            "measurement_mask_source_verified",
            "measurement_coordinate_grid_verified",
        ),
    }.get(task_id, ())
    missing_gates = [
        gate for gate in (*common_gates, *task_gates)
        if evidence.get(gate) is not True
    ]
    if missing_gates:
        raise LocalSupervisorError(
            "ANALYTICS_EXTERNAL_EVIDENCE_MISSING:" + ",".join(missing_gates)
        )
    plan = build_training_plan(
        task_id=task_id,
        dataset_id=dataset_id,
        repository_root=repository_root,
        compatibility_registry_path=task["compatibility_registry_path"],
        adapter_registry_path=task["adapter_registry_path"],
        dataset_record_path=dataset_record_path,
        evidence=evidence,
    )
    if not plan.get("can_execute"):
        raise LocalSupervisorError(
            "ANALYTICS_TASK_NOT_EXECUTABLE:" + str(plan.get("status", "BLOCKED"))
        )

    compatibility = plan.get("compatibility")
    compatibility_decision = (
        compatibility.get("decision")
        if isinstance(compatibility, Mapping)
        else None
    )
    adapter = plan.get("adapter")
    adapter_entrypoint = (
        adapter.get("entrypoint")
        if isinstance(adapter, Mapping)
        else None
    )
    entry_count = len(manifest["entries"])
    checks = {
        "task_manifest": {
            "status": "PASS",
            "manifest_sha256": manifest_sha256,
            "analysis_kind": expected_kind,
            "entry_count": entry_count,
            "pixel_arrays_opened": False,
        },
        "patient_split": {
            "status": "PASS",
            "split_manifest_sha256": split_sha256,
            "split_unit": "PATIENT",
            "test_pixel_access": "NOT_ACCESSED",
        },
        "frozen_protocol": {
            "status": "PASS",
            "protocol_sha256": protocol_sha256,
            "external_approval_authenticated": False,
        },
        "external_evidence": {
            "status": "PASS",
            "required_gates": list((*common_gates, *task_gates)),
            "authenticated_by_software": False,
        },
        "task_adapter": {
            "status": "PASS",
            "can_execute": True,
            "plan_status": plan.get("status"),
            "implementation_state": plan.get("implementation_state"),
            "compatibility_decision": compatibility_decision,
            "entrypoint": adapter_entrypoint,
        },
    }
    return {
        "status": "PREFLIGHT_PASS",
        "task_id": task_id,
        "checks": checks,
        "manifest_sha256": manifest_sha256,
        "split_manifest_sha256": split_sha256,
        "protocol_sha256": protocol_sha256,
        "entry_count": entry_count,
        "split_unit": "PATIENT",
        "test_array_access": "NOT_ACCESSED",
        "network_access": "NOT_USED",
        "training_started": False,
    }


def _preflight_remote_bcqe_campaign(
    *,
    repository_root: Path,
    dataset_record_path: Path,
    evidence: Mapping[str, Any],
    task: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate the remote BCQE bundle/Registry locally; no network is touched."""
    task_id = str(task["task_id"])
    required_gates = (
        "source_integrity_verified",
        "rights_and_license_reviewed",
        "local_authorization_approved",
        "privacy_and_deidentification_reviewed",
        "patient_linkage_verified",
        "patient_grouped_partition_verified",
    )
    missing_gates = [gate for gate in required_gates if evidence.get(gate) is not True]
    if missing_gates:
        raise LocalSupervisorError(
            "REMOTE_BCQE_EXTERNAL_EVIDENCE_MISSING:" + ",".join(missing_gates)
        )
    plan = build_training_plan(
        task_id=task_id,
        dataset_id="mammo-mx-17740027",
        repository_root=repository_root,
        compatibility_registry_path=task["compatibility_registry_path"],
        adapter_registry_path=task["adapter_registry_path"],
        dataset_record_path=dataset_record_path,
        evidence=evidence,
    )
    if not plan.get("can_execute"):
        raise LocalSupervisorError(
            "REMOTE_BCQE_TASK_NOT_EXECUTABLE:" + str(plan.get("status", "BLOCKED"))
        )
    remote = task["training_parameters"]["remote_execution"]
    from oncoprecision.training.remote_bcqe_cli import (
        _build_parser as build_remote_bcqe_parser,
        prepare_remote_bcqe_operator_context,
    )
    import inspect
    report_path = Path(remote["cache_root"]) / "read-only-preflight-report.json"
    builder = _remote_bcqe_cli_argv
    builder_parameters = inspect.signature(builder).parameters
    builder_candidates = {
        "dataset_record_path": dataset_record_path,
        "repository_root": repository_root,
        "report_json": report_path,
        "report_path": report_path,
        "report_file": report_path,
    }
    builder_kwargs = {
        key: value for key, value in builder_candidates.items()
        if key in builder_parameters
    }
    argv = builder(remote, **builder_kwargs)
    args = build_remote_bcqe_parser().parse_args(argv)
    context = prepare_remote_bcqe_operator_context(args)
    context.pop("identity_key", None)
    return {
        "status": "PREFLIGHT_PASS",
        "task_id": task_id,
        "bundle_status": "LOCALLY_VERIFIED",
        "active_experiment_run": context.get("active_run_id"),
        "remote_range_requests_made": 0,
        "dicom_pixels_accessed": False,
        "training_started": False,
        "network_access": "NOT_USED",
    }


def preflight_supervisor(config: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only preflight for all configured local research adapters.

    This function intentionally does not create a CampaignLedger, invoke AIME,
    decode DICOM pixels, create manifests/splits, or write run artifacts.
    A passing report only authorizes the next task-specific governed execution step.
    """
    repository = _resolve_directory(
        config["repository_root"], "SUPERVISOR_REPOSITORY_ROOT_INVALID"
    )
    dataset_reports: list[dict[str, Any]] = []
    all_tasks_ready = True

    for dataset in config["datasets"]:
        dataset_id = str(dataset["dataset_id"])
        data_root = _resolve_directory(dataset["data_root"], "SUPERVISOR_DATA_ROOT_INVALID")
        record_path = _resolve_file(
            dataset["dataset_record_path"], "SUPERVISOR_DATASET_RECORD_INVALID"
        )
        evidence_path = _resolve_file(
            dataset["evidence_path"], "SUPERVISOR_EVIDENCE_FILE_INVALID"
        )

        record_payload: dict[str, Any] = {}
        evidence_payload: dict[str, Any] = {}
        record = None
        record_error: str | None = None
        evidence_error: str | None = None
        try:
            record_payload = _read_json(record_path, "DATASET_RECORD_INVALID")
            from oncoprecision.governance.contracts import DatasetRecord

            record = DatasetRecord.from_dict(record_payload)
            if record.dataset_id != dataset_id:
                record_error = "DATASET_RECORD_ID_MISMATCH"
            elif record.admission_status.value != "ACCEPTED":
                record_error = "DATASET_GOVERNANCE_NOT_ACCEPTED"
        except Exception as exc:
            record_error = str(exc)[:120] or "DATASET_RECORD_INVALID"

        try:
            evidence_payload = _read_json(evidence_path, "TASK_EVIDENCE_INVALID")
        except Exception as exc:
            evidence_error = str(exc)[:120] or "TASK_EVIDENCE_INVALID"

        dataset_task_reports: list[dict[str, Any]] = []
        for task in dataset["tasks"]:
            task_id = str(task["task_id"])
            if task_id in {"nvce-feature-stability", "mlle-2d-measurement"}:
                try:
                    analytics_check = _preflight_analytics_campaign(
                        repository_root=repository,
                        data_root=data_root,
                        dataset_id=dataset_id,
                        dataset_record_path=record_path,
                        evidence=evidence_payload,
                        task=task,
                    )
                    dataset_task_reports.append({
                        "task_id": task_id,
                        "status": "PREFLIGHT_PASS",
                        "checks": {
                            **analytics_check["checks"],
                            "analytics_campaign": {
                                key: value
                                for key, value in analytics_check.items()
                                if key != "checks"
                            },
                        },
                        "blockers": [],
                        "next_stage": "FROZEN_RESEARCH_ANALYTICS_CAMPAIGN_READY",
                    })
                except Exception as exc:
                    reason = getattr(exc, "code", None)
                    reason = reason if isinstance(reason, str) else (str(exc)[:120] or "ANALYTICS_PREFLIGHT_FAILED")
                    dataset_task_reports.append({
                        "task_id": task_id,
                        "status": "BLOCKED",
                        "checks": {},
                        "blockers": [reason],
                        "next_stage": "REVIEW_ANALYTICS_GOVERNANCE_AND_INPUTS",
                    })
                    all_tasks_ready = False
                continue
            if (
                task_id == "bcqe-unsupervised-composition"
                and task.get("training_parameters", {}).get("remote_execution") is not None
            ):
                try:
                    remote_check = _preflight_remote_bcqe_campaign(
                        repository_root=repository,
                        dataset_record_path=record_path,
                        evidence=evidence_payload,
                        task=task,
                    )
                    dataset_task_reports.append({
                        "task_id": task_id,
                        "status": "PREFLIGHT_PASS",
                        "checks": {"remote_bcqe_preregistration": remote_check},
                        "blockers": [],
                        "next_stage": "REMOTE_RANGE_PREFLIGHT_AND_STREAMED_BCQE_EXECUTION_READY",
                    })
                except Exception as exc:
                    reason = getattr(exc, "code", None)
                    reason = reason if isinstance(reason, str) else (str(exc)[:120] or "REMOTE_BCQE_PREFLIGHT_FAILED")
                    dataset_task_reports.append({
                        "task_id": task_id,
                        "status": "BLOCKED",
                        "checks": {},
                        "blockers": [reason],
                        "next_stage": "REVIEW_REMOTE_BCQE_GOVERNANCE_AND_REGISTRY",
                    })
                    all_tasks_ready = False
                continue
            checks: dict[str, Any] = {}
            blockers: list[str] = []

            if task_id != "bcqe-reader-density-agreement":
                generic_report = _preflight_registered_task(
                    task=task,
                    dataset_id=dataset_id,
                    repository_root=repository,
                    data_root=data_root,
                    record_path=record_path,
                    evidence_path=evidence_path,
                    record=record,
                    evidence=evidence_payload,
                    record_error=record_error,
                    evidence_error=evidence_error,
                )
                dataset_task_reports.append(generic_report)
                if generic_report["status"] != "PREFLIGHT_PASS":
                    all_tasks_ready = False
                continue

            record_id_matches = record is not None and record.dataset_id == dataset_id
            record_accepted = (
                record is not None and record.admission_status.value == "ACCEPTED"
            )
            record_ok = record_id_matches and record_accepted and record_error is None
            checks["dataset_record"] = {
                "status": "PASS" if record_ok else "BLOCKED",
                "dataset_id_matches": record_id_matches,
                "admission_status": (
                    record.admission_status.value if record is not None else "INVALID"
                ),
                "version": record.version if record is not None else None,
                "authenticated_by_software": False,
                **({"reason_code": record_error} if record_error else {}),
            }
            if not record_ok:
                blockers.append(record_error or "DATASET_RECORD_INVALID")

            external_gates = (
                "rights_and_license_reviewed",
                "local_authorization_approved",
                "privacy_and_deidentification_reviewed",
                "density_label_semantics_verified",
            )
            missing_gates = [
                gate for gate in external_gates
                if evidence_payload.get(gate) is not True
            ]
            checks["external_governance"] = {
                "status": "PASS" if not missing_gates and evidence_error is None else "BLOCKED",
                "required_gates": list(external_gates),
                "missing_gates": missing_gates,
                "authenticated_by_software": False,
                **({"reason_code": evidence_error} if evidence_error else {}),
            }
            if evidence_error:
                blockers.append(evidence_error)
            blockers.extend(
                "EXTERNAL_GOVERNANCE_GATE_MISSING:" + gate
                for gate in missing_gates
            )

            secret_name = str(dataset["identity_key_env"])
            identity_secret = os.environ.get(secret_name)
            identity_ok = (
                identity_secret is not None
                and len(identity_secret.encode("utf-8")) >= 32
            )
            checks["identity_key"] = {
                "status": "PASS" if identity_ok else "BLOCKED",
                "environment_variable": secret_name,
                "present": identity_secret is not None,
                "minimum_utf8_bytes_met": identity_ok,
                "secret_value_returned": False,
            }
            if not identity_ok:
                blockers.append("IDENTITY_KEY_MISSING_OR_TOO_SHORT")

            auto_audit_enabled = task["auto_audit_mammo_mx"] is True
            checks["automatic_aime_audit"] = {
                "status": "PASS" if auto_audit_enabled else "BLOCKED",
                "enabled": auto_audit_enabled,
            }
            if not auto_audit_enabled:
                blockers.append("MAMMO_MX_AUTO_AUDIT_MUST_BE_ENABLED")

            source_ready = (
                record_ok
                and not missing_gates
                and evidence_error is None
                and identity_ok
                and auto_audit_enabled
            )
            if source_ready:
                try:
                    source_signature, inventory_count = _mammo_mx_source_signature(data_root)
                    dicom_root = data_root / "dicom"
                    dicom_source_file_count = sum(
                        1 for candidate in dicom_root.rglob("*")
                        if candidate.is_file() and not candidate.is_symlink()
                    )
                    if dicom_source_file_count < 1:
                        raise LocalSupervisorError("MAMMO_MX_DICOM_SOURCE_EMPTY")
                    checks["source_inventory"] = {
                        "status": "PASS",
                        "inventory_signature_sha256": source_signature,
                        "inventory_file_count": inventory_count,
                        "dicom_source_file_count": dicom_source_file_count,
                        "metadata_sha256": _file_sha256(data_root / "Metadata.csv"),
                        "acquisition_manifest_sha256": _file_sha256(
                            data_root / "mammo_mx_acquisition_manifest.json"
                        ),
                        "pixel_data_read": False,
                    }
                except Exception as exc:
                    reason = str(exc)[:160] or "MAMMO_MX_SOURCE_INVENTORY_INVALID"
                    checks["source_inventory"] = {
                        "status": "BLOCKED",
                        "reason_code": reason,
                        "pixel_data_read": False,
                    }
                    blockers.append(reason)

                try:
                    acquisition = _preflight_mammo_mx_acquisition(data_root)
                    acquisition_version = str(acquisition.get("version", ""))
                    scope = sorted(set(acquisition.get("scope", [])))
                    from oncoprecision.datasets.mammo_mx import COHORT_ARCHIVES
                    missing_archives = sorted(COHORT_ARCHIVES - set(scope))
                    version_matches = (
                        record is not None and record.version == acquisition_version
                    )
                    checks["acquisition"] = {
                        "status": "PASS" if not missing_archives and version_matches else "BLOCKED",
                        "record_version": record.version if record is not None else None,
                        "acquisition_version": acquisition_version,
                        "archive_scope_count": len(scope),
                        "full_b0_b6_coverage": not missing_archives,
                        "missing_archives": missing_archives,
                        "source_archive_hashes_verified": True,
                        "pixel_data_read": False,
                    }
                    if missing_archives:
                        blockers.append("MAMMO_MX_FULL_COHORT_ARCHIVES_MISSING")
                    if not version_matches:
                        blockers.append("DATASET_RECORD_ACQUISITION_VERSION_MISMATCH")
                except Exception as exc:
                    reason = str(exc)[:160] or "MAMMO_MX_ACQUISITION_MANIFEST_INVALID"
                    checks["acquisition"] = {
                        "status": "BLOCKED",
                        "reason_code": reason,
                        "pixel_data_read": False,
                    }
                    blockers.append(reason)
            else:
                checks["source_inventory"] = {
                    "status": "NOT_CHECKED_GOVERNANCE_OR_IDENTITY_BLOCKED",
                    "pixel_data_read": False,
                }
                checks["acquisition"] = {
                    "status": "NOT_CHECKED_GOVERNANCE_OR_IDENTITY_BLOCKED",
                    "pixel_data_read": False,
                }

            protocol_ok = False
            protocol_sha256: str | None = None
            protocol_id: str | None = None
            if task["protocol_path"] is None:
                protocol_error = "DENSITY_FROZEN_PROTOCOL_REQUIRED"
            else:
                try:
                    protocol_path = _resolve_file(
                        task["protocol_path"], "DENSITY_FROZEN_PROTOCOL_INVALID"
                    )
                    if _inside(protocol_path, repository) or _inside(protocol_path, data_root):
                        raise LocalSupervisorError(
                            "FROZEN_DENSITY_PROTOCOL_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE"
                        )
                    from oncoprecision.training.density import _load_density_protocol

                    protocol, protocol_sha256 = _load_density_protocol(
                        repository_root=repository,
                        protocol_path=protocol_path,
                        synthetic_only=False,
                    )
                    protocol_id = str(protocol.get("protocol_id", ""))
                    protocol_ok = True
                    protocol_error = None
                except Exception as exc:
                    protocol_error = str(exc)[:160] or "DENSITY_FROZEN_PROTOCOL_INVALID"
            checks["frozen_protocol"] = {
                "status": "PASS" if protocol_ok else "BLOCKED",
                "protocol_id": protocol_id,
                "protocol_sha256": protocol_sha256,
                "freeze_receipt_verified": protocol_ok,
                "external_approval_authenticated": False,
                **({"reason_code": protocol_error} if protocol_error else {}),
            }
            if not protocol_ok:
                blockers.append(protocol_error or "DENSITY_FROZEN_PROTOCOL_INVALID")

            task_ready = not blockers
            dataset_task_reports.append({
                "task_id": task_id,
                "status": "PREFLIGHT_PASS" if task_ready else "BLOCKED",
                "checks": checks,
                "blockers": blockers,
                "next_stage": (
                    "CANONICAL_AIME_SOURCE_AUDIT_REQUIRED"
                    if task_ready
                    else "RESOLVE_BLOCKERS_AND_RERUN_PREFLIGHT"
                ),
                "training_started": False,
                "clinical_deployment": "BLOCKED",
            })
            if not task_ready:
                all_tasks_ready = False

        dataset_reports.append({
            "dataset_id": dataset_id,
            "tasks": dataset_task_reports,
        })

    return {
        "schema_version": "1.0",
        "status": "PREFLIGHT_PASS" if all_tasks_ready else "BLOCKED",
        "execution_mode": "LOCAL_READ_ONLY_PREFLIGHT",
        "datasets": dataset_reports,
        "aime_invoked": False,
        "pixel_data_decoded": False,
        "campaign_ledger_created": False,
        "training_started": False,
        "external_governance_authenticated": False,
        "clinical_deployment": "BLOCKED",
        "next_action": (
            "RUN_CANONICAL_AIME_SOURCE_AUDIT"
            if all_tasks_ready
            else "RESOLVE_REPORTED_BLOCKERS"
        ),
    }


def run_supervisor_cycle(config: Mapping[str, Any]) -> dict[str, Any]:
    repository = _resolve_directory(config["repository_root"], "SUPERVISOR_REPOSITORY_ROOT_INVALID")
    ledger = CampaignLedger(config["state_db"])
    reports: list[dict[str, Any]] = []
    for dataset in config["datasets"]:
        for task in dataset["tasks"]:
            try:
                reports.append(
                    _run_task(
                        ledger=ledger,
                        repository_root=repository,
                        dataset=dataset,
                        task=task,
                        config=config,
                    )
                )
            except (LocalSupervisorError, TrainingOrchestrationError, OSError, ValueError, TypeError, RuntimeError) as exc:
                reports.append({
                    "status": "BLOCKED",
                    "dataset_id": dataset.get("dataset_id"),
                    "task_id": task.get("task_id"),
                    "reason_code": str(exc)[:120],
                    "clinical_deployment": "BLOCKED",
                })
    return {
        "schema_version": "1.0",
        "supervisor_id": config["supervisor_id"],
        "execution_mode": "LOCAL_ORCHESTRATION_WITH_OPTIONAL_REMOTE_RANGE_ADAPTER",
        "cycle_finished_utc": _now(),
        "campaigns": reports,
        "ledger": ledger.status(),
        "ledger_integrity": ledger.verify_event_chains(),
        "network_access": (
            "ZENODO_METADATA_AND_HTTP_RANGE_ONLY"
            if any(report.get("remote_network_preflight_attempted") is True for report in reports)
            else "NOT_USED"
        ),
        "clinical_deployment": "BLOCKED",
    }


def run_supervisor(
    config: Mapping[str, Any],
    *,
    once: bool = False,
    max_cycles: int = 0,
) -> dict[str, Any]:
    if max_cycles < 0:
        raise LocalSupervisorError("SUPERVISOR_MAX_CYCLES_INVALID")
    reports: list[dict[str, Any]] = []
    cycles = 0
    while True:
        reports.append(run_supervisor_cycle(config))
        cycles += 1
        if once or (max_cycles and cycles >= max_cycles):
            break
        time.sleep(int(config["poll_seconds"]))
    return {
        "schema_version": "1.0",
        "supervisor_id": config["supervisor_id"],
        "cycles_completed": cycles,
        "last_cycle": reports[-1] if reports else None,
        "status": "SUPERVISOR_STOPPED",
        "clinical_deployment": "BLOCKED",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the local OncoPrecision autonomous research-training supervisor."
    )
    parser.add_argument("command", choices=("preflight", "run", "status", "verify-ledger"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--max-cycles", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        config = load_supervisor_config(args.config)
        if args.command == "preflight":
            # Must remain read-only: do not instantiate CampaignLedger here.
            result = preflight_supervisor(config)
            exit_code = 0 if result["status"] == "PREFLIGHT_PASS" else 2
        else:
            ledger = CampaignLedger(config["state_db"])
            if args.command == "status":
                result = {"status": ledger.status(), "integrity": ledger.verify_event_chains()}
            elif args.command == "verify-ledger":
                result = ledger.verify_event_chains()
            else:
                result = run_supervisor(config, once=args.once, max_cycles=args.max_cycles)
            exit_code = 0
    except (LocalSupervisorError, OSError, ValueError, TypeError, RuntimeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc)[:120],
            "clinical_deployment": "BLOCKED",
            "aime_invoked": False,
            "pixel_data_decoded": False,
        }, indent=2))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
