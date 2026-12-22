"""Append-only multi-run replication campaigns and explicit recovery policy.

E0.18 deliberately reuses the verified single-run registry for each attempt.
Every attempt gets an isolated SQLite event chain and run root; this campaign
ledger groups those chains without weakening E0.17's one-run-per-registry model.
The first enabled policy is limited to the deterministic synthetic adapter and
keeps the preregistered manifest seed set unchanged.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from typing import Any

from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    GENESIS_HASH,
    canonical_json,
    canonical_sha256,
)

CAMPAIGN_SCHEMA_VERSION = "1.0"
RUNNER_ID = "synthetic-contract-assertions-v1"
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REASON_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,79}$")
_ROLE_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
_EVENT_TYPES = {
    "CAMPAIGN_CREATED",
    "ATTEMPT_RESERVED",
    "ATTEMPT_STARTED",
    "ATTEMPT_COMPLETED",
    "ATTEMPT_FAILED",
    "RETRY_AUTHORIZED",
}


class ReplicationCampaignError(ValueError):
    """Raised when campaign identity, attempt state or recovery policy is invalid."""


class ReplicationCampaign:
    """Append-only campaign ledger around isolated, E0.17-verified run registries."""

    def __init__(self, campaign_dir: str | Path) -> None:
        self.root = Path(campaign_dir).expanduser()
        self.db_path = self.root / "replication.sqlite3"
        self.creation_report: dict[str, Any] = {}

    def _connect(self) -> sqlite3.Connection:
        absolute_root = Path(os.path.abspath(self.root))
        if any(path.is_symlink() for path in (*absolute_root.parents, absolute_root)):
            raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_SYMLINK_REJECTED")
        if not absolute_root.exists() or not absolute_root.is_dir():
            raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_INVALID")
        self.root = absolute_root
        self.db_path = self.root / "replication.sqlite3"
        if self.db_path.is_symlink():
            raise ReplicationCampaignError("CAMPAIGN_DATABASE_SYMLINK_REJECTED")
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL,
                manifest_sha256 TEXT NOT NULL,
                bundle_sha256 TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                plan_sha256 TEXT NOT NULL,
                created_utc TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                campaign_id TEXT NOT NULL,
                sequence_number INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                previous_event_sha256 TEXT NOT NULL,
                event_sha256 TEXT NOT NULL,
                PRIMARY KEY (campaign_id, sequence_number),
                FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id)
            );
            CREATE TRIGGER IF NOT EXISTS campaigns_no_update
            BEFORE UPDATE ON campaigns BEGIN
                SELECT RAISE(ABORT, 'replication campaign plans are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS campaigns_no_delete
            BEFORE DELETE ON campaigns BEGIN
                SELECT RAISE(ABORT, 'replication campaign plans are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS events_no_update
            BEFORE UPDATE ON events BEGIN
                SELECT RAISE(ABORT, 'replication campaign events are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS events_no_delete
            BEFORE DELETE ON events BEGIN
                SELECT RAISE(ABORT, 'replication campaign events are append-only');
            END;
            """
        )
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Commit or roll back each operation, then release its SQLite handles."""
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _event_body(
        campaign_id: str,
        sequence: int,
        event_type: str,
        payload: dict[str, Any],
        created_utc: str,
        previous_hash: str,
    ) -> dict[str, Any]:
        return {
            "campaign_id": campaign_id,
            "sequence_number": sequence,
            "event_type": event_type,
            "payload": payload,
            "created_utc": created_utc,
            "previous_event_sha256": previous_hash,
        }

    @classmethod
    def create(
        cls,
        campaign_dir: str | Path,
        *,
        manifest: ExperimentManifest,
        bundle_registry: ExperimentRegistry,
        max_replicates: int = 3,
        max_attempts_per_replicate: int = 2,
    ) -> "ReplicationCampaign":
        """Create a campaign only from a verified, not-yet-started synthetic bundle."""
        manifest.validate()
        if (
            manifest.payload["data_scope"] != "SYNTHETIC_SOFTWARE_FIXTURES"
            or manifest.payload["pathway_id"] != "dataset-intake-governance"
        ):
            raise ReplicationCampaignError("REPLICATION_SCOPE_NOT_ENABLED")
        if (
            not isinstance(max_replicates, int)
            or isinstance(max_replicates, bool)
            or not 1 <= max_replicates <= 100
        ):
            raise ReplicationCampaignError("MAX_REPLICATES_OUT_OF_RANGE")
        if (
            not isinstance(max_attempts_per_replicate, int)
            or isinstance(max_attempts_per_replicate, bool)
            or not 1 <= max_attempts_per_replicate <= 5
        ):
            raise ReplicationCampaignError("MAX_ATTEMPTS_OUT_OF_RANGE")

        verification = bundle_registry.verify(manifest.experiment_id)
        if verification.get("status") != "PASS":
            raise ReplicationCampaignError("SOURCE_BUNDLE_REGISTRY_NOT_VALID")
        experiment_rows = verification.get("experiments", [])
        if (
            len(experiment_rows) != 1
            or experiment_rows[0].get("bundle_verified") is not True
            or experiment_rows[0].get("event_count") != 1
            or experiment_rows[0].get("last_event_type") != "BUNDLE_VERIFIED"
        ):
            raise ReplicationCampaignError("SOURCE_REGISTRY_MUST_CONTAIN_ONLY_VERIFIED_BUNDLE")
        with bundle_registry._connect() as source:
            event = source.execute(
                "SELECT payload_json FROM run_events WHERE experiment_id=? AND sequence_number=1",
                (manifest.experiment_id,),
            ).fetchone()
        if event is None:
            raise ReplicationCampaignError("VERIFIED_BUNDLE_RECEIPT_MISSING")
        bundle_receipt = json.loads(event[0])
        bundle_sha256 = bundle_receipt.get("bundle_sha256")
        if not isinstance(bundle_sha256, str) or not _SHA256_RE.fullmatch(bundle_sha256):
            raise ReplicationCampaignError("VERIFIED_BUNDLE_DIGEST_INVALID")

        root = Path(os.path.abspath(Path(campaign_dir).expanduser()))
        if any(path.is_symlink() for path in (*root.parents, root)):
            raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_SYMLINK_REJECTED")
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_MUST_BE_EMPTY")
        root = root.resolve(strict=True)
        created = datetime.now(timezone.utc).isoformat()
        seed_digest = canonical_sha256(manifest.payload["random_seeds"])
        campaign_id = f"{manifest.experiment_id}-replication-{manifest.sha256[:8]}"
        plan = {
            "schema_version": CAMPAIGN_SCHEMA_VERSION,
            "campaign_id": campaign_id,
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": bundle_sha256,
            "replication_unit": "SYNTHETIC_SOFTWARE_EXECUTION_REPETITION",
            "runner_id": RUNNER_ID,
            "seed_policy": "MANIFEST_FIXED",
            "random_seeds_sha256": seed_digest,
            "max_replicates": max_replicates,
            "max_attempts_per_replicate": max_attempts_per_replicate,
            "created_utc": created,
        }
        plan_json = canonical_json(plan)
        plan_sha256 = hashlib.sha256(plan_json.encode("utf-8")).hexdigest()
        instance = cls(root)
        with instance._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO campaigns VALUES(?,?,?,?,?,?,?)",
                (
                    campaign_id,
                    manifest.experiment_id,
                    manifest.sha256,
                    bundle_sha256,
                    plan_json,
                    plan_sha256,
                    created,
                ),
            )
            payload = {"plan": plan, "plan_sha256": plan_sha256}
            body = cls._event_body(
                campaign_id, 1, "CAMPAIGN_CREATED", payload, created, GENESIS_HASH
            )
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                (
                    campaign_id,
                    1,
                    "CAMPAIGN_CREATED",
                    canonical_json(payload),
                    created,
                    GENESIS_HASH,
                    digest,
                ),
            )
            connection.commit()
        (root / "attempts").mkdir()
        instance.creation_report = {
            "status": "CREATED",
            "campaign_id": campaign_id,
            "campaign_dir": str(root),
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": bundle_sha256,
            "max_replicates": max_replicates,
            "max_attempts_per_replicate": max_attempts_per_replicate,
            "seed_policy": "MANIFEST_FIXED",
            "campaign_event_sha256": digest,
            "limitations": [
                "Enabled only for the deterministic synthetic governance runner.",
                "Every replicate records the frozen manifest seed set; the current runner declares randomness_used=false.",
                "This is execution repeatability infrastructure, not stochastic model replication or scientific validation.",
            ],
        }
        return instance

    def _load(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT plan_json,plan_sha256 FROM campaigns ORDER BY created_utc LIMIT 1"
            ).fetchone()
            if row is None:
                raise ReplicationCampaignError("CAMPAIGN_NOT_FOUND")
            plan = json.loads(row[0])
            if canonical_sha256(plan) != row[1]:
                raise ReplicationCampaignError("CAMPAIGN_PLAN_HASH_MISMATCH")
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,previous_event_sha256,event_sha256 "
                "FROM events ORDER BY sequence_number"
            ).fetchall()
        events = [
            {
                "sequence_number": item[0],
                "event_type": item[1],
                "payload": json.loads(item[2]),
                "created_utc": item[3],
                "previous_event_sha256": item[4],
                "event_sha256": item[5],
            }
            for item in rows
        ]
        return plan, events

    @staticmethod
    def _validate_relative_ref(value: Any, expected: str) -> bool:
        if not isinstance(value, str) or value != expected:
            return False
        path = PurePosixPath(value)
        return (
            not path.is_absolute()
            and bool(path.parts)
            and all(part not in {"", ".", ".."} for part in path.parts)
            and "\\" not in value
        )

    @classmethod
    def _derive_state(
        cls,
        plan: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> tuple[dict[str, dict[str, Any]], list[str]]:
        attempts: dict[str, dict[str, Any]] = {}
        per_replicate: dict[str, list[str]] = {}
        authorized: dict[str, dict[str, Any]] = {}
        run_ids: set[str] = set()
        errors: list[str] = []
        previous_hash = GENESIS_HASH
        campaign_id = plan.get("campaign_id")
        for index, event in enumerate(events, start=1):
            event_type = event["event_type"]
            payload = event["payload"]
            if (
                event["sequence_number"] != index
                or event["previous_event_sha256"] != previous_hash
                or not isinstance(payload, dict)
                or canonical_sha256(
                    cls._event_body(
                        campaign_id,
                        index,
                        event_type,
                        payload,
                        event["created_utc"],
                        event["previous_event_sha256"],
                    )
                ) != event["event_sha256"]
            ):
                errors.append("CAMPAIGN_EVENT_CHAIN_INVALID")
                break
            if event_type not in _EVENT_TYPES:
                errors.append("CAMPAIGN_EVENT_TYPE_INVALID")
                break

            if index == 1:
                if event_type != "CAMPAIGN_CREATED" or set(payload) != {"plan", "plan_sha256"}:
                    errors.append("CAMPAIGN_GENESIS_INVALID")
                    break
                if payload["plan"] != plan or payload["plan_sha256"] != canonical_sha256(plan):
                    errors.append("CAMPAIGN_GENESIS_PLAN_MISMATCH")
                    break
            elif event_type == "ATTEMPT_RESERVED":
                required = {
                    "attempt_id", "replicate_id", "replicate_index", "attempt_number",
                    "run_id", "idempotency_key", "random_seeds_sha256",
                    "registry_relpath", "run_root_relpath", "report_relpath",
                }
                if set(payload) != required:
                    errors.append("ATTEMPT_RESERVATION_SCHEMA_INVALID")
                    break
                replicate_index = payload["replicate_index"]
                replicate_id = payload["replicate_id"]
                attempt_number = payload["attempt_number"]
                if (
                    not isinstance(replicate_index, int)
                    or isinstance(replicate_index, bool)
                    or not 1 <= replicate_index <= plan["max_replicates"]
                    or not isinstance(replicate_id, str)
                    or replicate_id != f"replicate-{replicate_index:03d}"
                    or not isinstance(attempt_number, int)
                    or isinstance(attempt_number, bool)
                    or not 1 <= attempt_number <= plan["max_attempts_per_replicate"]
                    or not isinstance(payload["attempt_id"], str)
                    or payload["attempt_id"] != f"{replicate_id}-attempt-{attempt_number:02d}"
                    or not isinstance(payload["run_id"], str)
                    or not _SLUG_RE.fullmatch(payload["run_id"])
                    or payload["run_id"] in run_ids
                    or payload["random_seeds_sha256"] != plan["random_seeds_sha256"]
                    or not isinstance(payload["idempotency_key"], str)
                    or not _SHA256_RE.fullmatch(payload["idempotency_key"])
                    or not cls._validate_relative_ref(
                        payload["registry_relpath"],
                        f"attempts/{payload['run_id']}/registry.sqlite3",
                    )
                    or not cls._validate_relative_ref(
                        payload["run_root_relpath"],
                        f"attempts/{payload['run_id']}/run-root",
                    )
                    or not cls._validate_relative_ref(
                        payload["report_relpath"],
                        f"attempts/{payload['run_id']}/run-root/result-report.json",
                    )
                ):
                    errors.append("ATTEMPT_RESERVATION_IDENTITY_INVALID")
                    break
                previous = per_replicate.get(replicate_id, [])
                expected_number = len(previous) + 1
                if attempt_number != expected_number:
                    errors.append("ATTEMPT_NUMBER_NOT_CONTIGUOUS")
                    break
                if previous:
                    prior = attempts[previous[-1]]
                    authorization = authorized.get(replicate_id)
                    if (
                        prior["status"] != "FAILED"
                        or authorization is None
                        or authorization["previous_attempt_id"] != prior["attempt_id"]
                        or authorization["next_attempt_number"] != attempt_number
                    ):
                        errors.append("RETRY_NOT_EXPLICITLY_AUTHORIZED")
                        break
                    authorized.pop(replicate_id, None)
                if any(
                    attempts[item]["status"] in {"RESERVED", "STARTED"}
                    for item in previous
                ):
                    errors.append("REPLICATE_HAS_ACTIVE_ATTEMPT")
                    break
                if payload["idempotency_key"] != canonical_sha256({
                    "campaign_id": campaign_id,
                    "replicate_id": replicate_id,
                    "attempt_number": attempt_number,
                    "run_id": payload["run_id"],
                }):
                    errors.append("ATTEMPT_IDEMPOTENCY_KEY_INVALID")
                    break
                attempts[payload["attempt_id"]] = {**payload, "status": "RESERVED"}
                per_replicate.setdefault(replicate_id, []).append(payload["attempt_id"])
                run_ids.add(payload["run_id"])
            elif event_type == "RETRY_AUTHORIZED":
                required = {
                    "replicate_id", "previous_attempt_id", "next_attempt_number",
                    "reason_code", "authorized_by_role",
                }
                if set(payload) != required:
                    errors.append("RETRY_AUTHORIZATION_SCHEMA_INVALID")
                    break
                prior = attempts.get(payload["previous_attempt_id"])
                if (
                    not isinstance(payload["replicate_id"], str)
                    or not _SLUG_RE.fullmatch(payload["replicate_id"])
                    or not isinstance(payload["previous_attempt_id"], str)
                    or not isinstance(payload["next_attempt_number"], int)
                    or isinstance(payload["next_attempt_number"], bool)
                    or prior is None
                    or prior["replicate_id"] != payload["replicate_id"]
                    or prior["status"] != "FAILED"
                    or payload["replicate_id"] in authorized
                    or payload["next_attempt_number"] != prior["attempt_number"] + 1
                    or payload["next_attempt_number"] > plan["max_attempts_per_replicate"]
                    or not isinstance(payload["reason_code"], str)
                    or not _REASON_RE.fullmatch(payload["reason_code"])
                    or not isinstance(payload["authorized_by_role"], str)
                    or not _ROLE_RE.fullmatch(payload["authorized_by_role"])
                ):
                    errors.append("RETRY_AUTHORIZATION_INVALID")
                    break
                authorized[payload["replicate_id"]] = payload
            elif event_type == "ATTEMPT_STARTED":
                required = {
                    "attempt_id", "run_id", "start_event_sha256", "executor_id",
                    "executor_key_id", "trust_store_sha256", "input_snapshot_sha256",
                }
                attempt = attempts.get(payload.get("attempt_id"))
                if (
                    set(payload) != required
                    or attempt is None
                    or attempt["status"] != "RESERVED"
                    or payload["run_id"] != attempt["run_id"]
                    or any(
                        not isinstance(payload[key], str) or not _SHA256_RE.fullmatch(payload[key])
                        for key in (
                            "start_event_sha256", "executor_key_id", "trust_store_sha256",
                            "input_snapshot_sha256",
                        )
                    )
                    or not isinstance(payload["executor_id"], str)
                    or not _SLUG_RE.fullmatch(payload["executor_id"])
                ):
                    errors.append("ATTEMPT_START_RECEIPT_INVALID")
                    break
                attempt["status"] = "STARTED"
                attempt["start_event_sha256"] = payload["start_event_sha256"]
                attempt["executor_id"] = payload["executor_id"]
                attempt["executor_key_id"] = payload["executor_key_id"]
                attempt["trust_store_sha256"] = payload["trust_store_sha256"]
                attempt["input_snapshot_sha256"] = payload["input_snapshot_sha256"]
            elif event_type == "ATTEMPT_COMPLETED":
                required = {
                    "attempt_id", "run_id", "result_report_sha256",
                    "completion_event_sha256", "result_status",
                }
                attempt = attempts.get(payload.get("attempt_id"))
                if (
                    set(payload) != required
                    or attempt is None
                    or attempt["status"] != "STARTED"
                    or payload["run_id"] != attempt["run_id"]
                    or any(
                        not isinstance(payload[key], str) or not _SHA256_RE.fullmatch(payload[key])
                        for key in ("result_report_sha256", "completion_event_sha256")
                    )
                    or payload["result_status"] not in {"COMPLETE", "COMPLETE_WITH_LIMITATIONS"}
                ):
                    errors.append("ATTEMPT_COMPLETION_RECEIPT_INVALID")
                    break
                attempt["status"] = "COMPLETED"
                attempt["result_report_sha256"] = payload["result_report_sha256"]
                attempt["completion_event_sha256"] = payload["completion_event_sha256"]
                attempt["result_status"] = payload["result_status"]
            elif event_type == "ATTEMPT_FAILED":
                required = {
                    "attempt_id", "run_id", "stage", "failure_code",
                    "terminal_event_sha256",
                }
                attempt = attempts.get(payload.get("attempt_id"))
                stage = payload.get("stage")
                started = attempt is not None and attempt["status"] == "STARTED"
                if (
                    set(payload) != required
                    or attempt is None
                    or attempt["status"] not in {"RESERVED", "STARTED"}
                    or payload["run_id"] != attempt["run_id"]
                    or stage not in {"PRE_START", "POST_START"}
                    or (stage == "POST_START") != started
                    or not isinstance(payload["failure_code"], str)
                    or not _REASON_RE.fullmatch(payload["failure_code"])
                    or (
                        stage == "POST_START"
                        and (
                            not isinstance(payload["terminal_event_sha256"], str)
                            or not _SHA256_RE.fullmatch(payload["terminal_event_sha256"])
                        )
                    )
                    or (
                        stage == "PRE_START"
                        and payload["terminal_event_sha256"] is not None
                    )
                ):
                    errors.append("ATTEMPT_FAILURE_RECEIPT_INVALID")
                    break
                attempt["status"] = "FAILED"
                attempt["failure_code"] = payload["failure_code"]
                attempt["failure_stage"] = stage
                attempt["terminal_event_sha256"] = payload["terminal_event_sha256"]
            previous_hash = event["event_sha256"]

        if not events:
            errors.append("CAMPAIGN_EVENTS_MISSING")
        return attempts, errors

    def _append(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        expected_head_sha256: str | None = None,
    ) -> dict[str, Any]:
        if event_type not in _EVENT_TYPES or event_type == "CAMPAIGN_CREATED":
            raise ReplicationCampaignError("CAMPAIGN_EVENT_TYPE_NOT_WRITABLE")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT campaign_id FROM campaigns"
            ).fetchone()
            if row is None:
                raise ReplicationCampaignError("CAMPAIGN_NOT_FOUND")
            campaign_id = row[0]
            plan_row = connection.execute(
                "SELECT plan_json,plan_sha256 FROM campaigns WHERE campaign_id=?",
                (campaign_id,),
            ).fetchone()
            if plan_row is None:
                raise ReplicationCampaignError("CAMPAIGN_PLAN_MISSING")
            plan = json.loads(plan_row[0])
            if canonical_sha256(plan) != plan_row[1]:
                raise ReplicationCampaignError("CAMPAIGN_PLAN_HASH_MISMATCH")
            stored_rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,previous_event_sha256,event_sha256 "
                "FROM events ORDER BY sequence_number"
            ).fetchall()
            stored_events = [
                {
                    "sequence_number": item[0],
                    "event_type": item[1],
                    "payload": json.loads(item[2]),
                    "created_utc": item[3],
                    "previous_event_sha256": item[4],
                    "event_sha256": item[5],
                }
                for item in stored_rows
            ]
            _, existing_errors = self._derive_state(plan, stored_events)
            if existing_errors:
                raise ReplicationCampaignError(existing_errors[0])
            last = connection.execute(
                "SELECT sequence_number,event_sha256 FROM events ORDER BY sequence_number DESC LIMIT 1"
            ).fetchone()
            if last is None:
                raise ReplicationCampaignError("CAMPAIGN_GENESIS_MISSING")
            if expected_head_sha256 is not None and last[1] != expected_head_sha256:
                raise ReplicationCampaignError("CAMPAIGN_CONCURRENT_MODIFICATION")
            sequence = last[0] + 1
            created = datetime.now(timezone.utc).isoformat()
            body = self._event_body(
                campaign_id, sequence, event_type, payload, created, last[1]
            )
            digest = canonical_sha256(body)
            candidate_events = stored_events + [{
                "sequence_number": sequence,
                "event_type": event_type,
                "payload": payload,
                "created_utc": created,
                "previous_event_sha256": last[1],
                "event_sha256": digest,
            }]
            _, new_errors = self._derive_state(plan, candidate_events)
            if new_errors:
                raise ReplicationCampaignError(new_errors[0])
            connection.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                (
                    campaign_id, sequence, event_type, canonical_json(payload),
                    created, last[1], digest,
                ),
            )
            connection.commit()
        return {**body, "event_sha256": digest}

    def reserve_attempt(self, *, replicate_index: int, run_id: str) -> dict[str, Any]:
        """Reserve one attempt; a repeated run_id is idempotent and never reruns work."""
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        if not isinstance(replicate_index, int) or isinstance(replicate_index, bool):
            raise ReplicationCampaignError("REPLICATE_INDEX_INVALID")
        if not isinstance(run_id, str) or not _SLUG_RE.fullmatch(run_id):
            raise ReplicationCampaignError("RUN_ID_INVALID")
        replicate_id = f"replicate-{replicate_index:03d}"
        if not 1 <= replicate_index <= plan["max_replicates"]:
            raise ReplicationCampaignError("REPLICATE_INDEX_OUT_OF_RANGE")
        same_run = next((item for item in attempts.values() if item["run_id"] == run_id), None)
        if same_run is not None:
            if same_run["replicate_id"] != replicate_id:
                raise ReplicationCampaignError("RUN_ID_ALREADY_BOUND_TO_ANOTHER_REPLICATE")
            return {
                "status": "ALREADY_RESERVED",
                "attempt_id": same_run["attempt_id"],
                "replicate_id": same_run["replicate_id"],
                "attempt_number": same_run["attempt_number"],
                "run_id": run_id,
                "idempotency_key": same_run["idempotency_key"],
                "limitations": ["Existing run IDs are never executed a second time."],
            }
        previous = [
            item for item in attempts.values() if item["replicate_id"] == replicate_id
        ]
        attempt_number = len(previous) + 1
        if attempt_number > plan["max_attempts_per_replicate"]:
            raise ReplicationCampaignError("MAX_ATTEMPTS_EXHAUSTED")
        if previous:
            prior = previous[-1]
            if prior["status"] != "FAILED":
                raise ReplicationCampaignError("PREVIOUS_ATTEMPT_NOT_FAILED")
            authorization = next(
                (
                    event["payload"] for event in reversed(events)
                    if event["event_type"] == "RETRY_AUTHORIZED"
                    and event["payload"].get("replicate_id") == replicate_id
                ),
                None,
            )
            if (
                authorization is None
                or authorization.get("previous_attempt_id") != prior["attempt_id"]
                or authorization.get("next_attempt_number") != attempt_number
            ):
                raise ReplicationCampaignError("RETRY_NOT_EXPLICITLY_AUTHORIZED")
        attempt_id = f"{replicate_id}-attempt-{attempt_number:02d}"
        idempotency_key = canonical_sha256({
            "campaign_id": plan["campaign_id"],
            "replicate_id": replicate_id,
            "attempt_number": attempt_number,
            "run_id": run_id,
        })
        payload = {
            "attempt_id": attempt_id,
            "replicate_id": replicate_id,
            "replicate_index": replicate_index,
            "attempt_number": attempt_number,
            "run_id": run_id,
            "idempotency_key": idempotency_key,
            "random_seeds_sha256": plan["random_seeds_sha256"],
            "registry_relpath": f"attempts/{run_id}/registry.sqlite3",
            "run_root_relpath": f"attempts/{run_id}/run-root",
            "report_relpath": f"attempts/{run_id}/run-root/result-report.json",
        }
        attempts_dir = self.root / "attempts"
        if attempts_dir.is_symlink() or not attempts_dir.is_dir():
            raise ReplicationCampaignError("CAMPAIGN_ATTEMPTS_DIRECTORY_INVALID")
        attempt_dir = attempts_dir / run_id
        try:
            attempt_dir.mkdir(parents=False, exist_ok=False)
            self._append(
                "ATTEMPT_RESERVED", payload,
                expected_head_sha256=events[-1]["event_sha256"],
            )
        except OSError:
            raise
        except Exception:
            if attempt_dir.exists() and not any(attempt_dir.iterdir()):
                attempt_dir.rmdir()
            raise
        return {"status": "RESERVED", **payload}

    def record_started(
        self,
        *,
        attempt_id: str,
        run_id: str,
        start_event_sha256: str,
        executor_id: str,
        executor_key_id: str,
        trust_store_sha256: str,
        input_snapshot_sha256: str,
    ) -> dict[str, Any]:
        payload = {
            "attempt_id": attempt_id,
            "run_id": run_id,
            "start_event_sha256": start_event_sha256,
            "executor_id": executor_id,
            "executor_key_id": executor_key_id,
            "trust_store_sha256": trust_store_sha256,
            "input_snapshot_sha256": input_snapshot_sha256,
        }
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        existing = attempts.get(attempt_id)
        if existing is None or existing["run_id"] != run_id:
            raise ReplicationCampaignError("ATTEMPT_NOT_FOUND")
        if existing["status"] in {"STARTED", "COMPLETED", "FAILED"}:
            if all(existing.get(key) == value for key, value in {
                "start_event_sha256": start_event_sha256,
                "executor_id": executor_id,
                "executor_key_id": executor_key_id,
                "trust_store_sha256": trust_store_sha256,
                "input_snapshot_sha256": input_snapshot_sha256,
            }.items()):
                return {
                    "status": "ALREADY_STARTED",
                    "attempt_id": attempt_id,
                    "start_event_sha256": start_event_sha256,
                }
            raise ReplicationCampaignError("ATTEMPT_START_IDENTITY_CONFLICT")
        return self._append(
            "ATTEMPT_STARTED", payload,
            expected_head_sha256=events[-1]["event_sha256"],
        )

    def record_completed(
        self,
        *,
        attempt_id: str,
        run_id: str,
        result_report_sha256: str,
        completion_event_sha256: str,
        result_status: str,
    ) -> dict[str, Any]:
        payload = {
            "attempt_id": attempt_id,
            "run_id": run_id,
            "result_report_sha256": result_report_sha256,
            "completion_event_sha256": completion_event_sha256,
            "result_status": result_status,
        }
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        existing = attempts.get(attempt_id)
        if existing is None or existing["run_id"] != run_id:
            raise ReplicationCampaignError("ATTEMPT_NOT_FOUND")
        if existing["status"] == "COMPLETED":
            if all(existing.get(key) == value for key, value in {
                "result_report_sha256": result_report_sha256,
                "completion_event_sha256": completion_event_sha256,
                "result_status": result_status,
            }.items()):
                completion = next(
                    event for event in reversed(events)
                    if event["event_type"] == "ATTEMPT_COMPLETED"
                    and event["payload"].get("attempt_id") == attempt_id
                )
                return {"status": "ALREADY_COMPLETED", "event_sha256": completion["event_sha256"]}
            raise ReplicationCampaignError("ATTEMPT_COMPLETION_IDENTITY_CONFLICT")
        if existing["status"] != "STARTED":
            raise ReplicationCampaignError("ATTEMPT_NOT_STARTED")
        return self._append(
            "ATTEMPT_COMPLETED", payload,
            expected_head_sha256=events[-1]["event_sha256"],
        )

    def record_failed(
        self,
        *,
        attempt_id: str,
        run_id: str,
        failure_code: str,
        terminal_event_sha256: str | None,
    ) -> dict[str, Any]:
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        attempt = attempts.get(attempt_id)
        if attempt is None or attempt["run_id"] != run_id:
            raise ReplicationCampaignError("ATTEMPT_NOT_FOUND")
        if attempt["status"] == "FAILED":
            if (
                attempt.get("failure_code") == failure_code
                and attempt.get("terminal_event_sha256") == terminal_event_sha256
            ):
                failure_event = next(
                    event for event in reversed(events)
                    if event["event_type"] == "ATTEMPT_FAILED"
                    and event["payload"].get("attempt_id") == attempt_id
                )
                return {"status": "ALREADY_FAILED", "event_sha256": failure_event["event_sha256"]}
            raise ReplicationCampaignError("ATTEMPT_FAILURE_IDENTITY_CONFLICT")
        if attempt["status"] not in {"RESERVED", "STARTED"}:
            raise ReplicationCampaignError("ATTEMPT_NOT_ACTIVE")
        stage = "POST_START" if attempt["status"] == "STARTED" else "PRE_START"
        payload = {
            "attempt_id": attempt_id,
            "run_id": run_id,
            "stage": stage,
            "failure_code": failure_code,
            "terminal_event_sha256": terminal_event_sha256,
        }
        return self._append(
            "ATTEMPT_FAILED", payload,
            expected_head_sha256=events[-1]["event_sha256"],
        )

    def authorize_retry(
        self,
        *,
        replicate_index: int,
        reason_code: str,
        authorized_by_role: str,
    ) -> dict[str, Any]:
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        if (
            not isinstance(replicate_index, int)
            or isinstance(replicate_index, bool)
            or not 1 <= replicate_index <= plan["max_replicates"]
        ):
            raise ReplicationCampaignError("REPLICATE_INDEX_OUT_OF_RANGE")
        replicate_id = f"replicate-{replicate_index:03d}"
        previous = [
            item for item in attempts.values() if item["replicate_id"] == replicate_id
        ]
        if not previous:
            raise ReplicationCampaignError("NO_FAILED_ATTEMPT_TO_RETRY")
        prior = previous[-1]
        next_attempt = prior["attempt_number"] + 1
        existing_authorization = next(
            (
                event for event in reversed(events)
                if event["event_type"] == "RETRY_AUTHORIZED"
                and event["payload"].get("replicate_id") == replicate_id
                and event["payload"].get("previous_attempt_id") == prior["attempt_id"]
            ),
            None,
        )
        if existing_authorization is not None:
            existing_payload = existing_authorization["payload"]
            if (
                existing_payload.get("reason_code") == reason_code
                and existing_payload.get("authorized_by_role") == authorized_by_role
            ):
                return {
                    "status": "ALREADY_AUTHORIZED",
                    "event_sha256": existing_authorization["event_sha256"],
                }
            raise ReplicationCampaignError("RETRY_ALREADY_AUTHORIZED")
        if prior["status"] != "FAILED":
            raise ReplicationCampaignError("PREVIOUS_ATTEMPT_NOT_FAILED")
        if next_attempt > plan["max_attempts_per_replicate"]:
            raise ReplicationCampaignError("MAX_ATTEMPTS_EXHAUSTED")
        payload = {
            "replicate_id": replicate_id,
            "previous_attempt_id": prior["attempt_id"],
            "next_attempt_number": next_attempt,
            "reason_code": reason_code,
            "authorized_by_role": authorized_by_role,
        }
        return self._append(
            "RETRY_AUTHORIZED", payload,
            expected_head_sha256=events[-1]["event_sha256"],
        )

    def recover_attempt(
        self,
        *,
        attempt_id: str,
        close_uncertain: bool = False,
        failure_code: str = "OPERATOR_RECOVERY_CLOSED_UNCERTAIN_RUN",
        trust_store_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Reconcile a crashed attempt without rerunning or overwriting its evidence.

        An active RUN_STARTED record is never closed automatically. The caller
        must explicitly assert that the executor process has stopped.
        """
        plan, events = self._load()
        attempts, errors = self._derive_state(plan, events)
        if errors:
            raise ReplicationCampaignError(errors[0])
        attempt = attempts.get(attempt_id)
        if attempt is None:
            raise ReplicationCampaignError("ATTEMPT_NOT_FOUND")
        if attempt["status"] == "COMPLETED":
            return {"status": "ALREADY_COMPLETED", "attempt_id": attempt_id}
        if attempt["status"] == "FAILED":
            return {"status": "ALREADY_FAILED", "attempt_id": attempt_id}
        registry, registry_path, run_root = self._attempt_registry(attempt)

        if not registry_path.exists():
            if attempt["status"] == "STARTED":
                raise ReplicationCampaignError("STARTED_ATTEMPT_REGISTRY_MISSING")
            failure = self.record_failed(
                attempt_id=attempt_id,
                run_id=attempt["run_id"],
                failure_code="ATTEMPT_INTERRUPTED_BEFORE_REGISTRY",
                terminal_event_sha256=None,
            )
            return {"status": "FAILED_BEFORE_START", "campaign_event_sha256": failure["event_sha256"]}

        checked = registry.verify(plan["experiment_id"])
        if checked.get("database_integrity") != "ok":
            raise ReplicationCampaignError("ATTEMPT_REGISTRY_INTEGRITY_FAILED")
        entries = checked.get("experiments", [])
        if not entries:
            with registry._connect() as connection:
                experiment_count = connection.execute("SELECT COUNT(*) FROM experiments").fetchone()[0]
                event_count = connection.execute("SELECT COUNT(*) FROM run_events").fetchone()[0]
            if (
                experiment_count == 0
                and event_count == 0
                and attempt["status"] == "RESERVED"
            ):
                failure = self.record_failed(
                    attempt_id=attempt_id,
                    run_id=attempt["run_id"],
                    failure_code="ATTEMPT_INTERRUPTED_BEFORE_REGISTRATION",
                    terminal_event_sha256=None,
                )
                return {"status": "FAILED_BEFORE_START", "campaign_event_sha256": failure["event_sha256"]}
            raise ReplicationCampaignError("ATTEMPT_REGISTRY_EXPERIMENT_MISSING")
        if (
            len(entries) != 1
            or entries[0].get("status") != "PASS"
            or entries[0].get("manifest_sha256") != plan["manifest_sha256"]
            or entries[0].get("bundle_sha256") != plan["bundle_sha256"]
        ):
            raise ReplicationCampaignError("ATTEMPT_REGISTRY_IDENTITY_INVALID")
        with registry._connect() as connection:
            run_events = connection.execute(
                "SELECT event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (plan["experiment_id"],),
            ).fetchall()
        if not run_events or run_events[0][0] != "BUNDLE_VERIFIED":
            raise ReplicationCampaignError("ATTEMPT_BUNDLE_RECEIPT_MISSING")
        start_event = next((row for row in run_events if row[0] == "RUN_STARTED"), None)
        if start_event is None:
            if attempt["status"] == "STARTED":
                raise ReplicationCampaignError("CAMPAIGN_START_WITHOUT_RUN_START")
            if entries[0].get("last_event_type") != "BUNDLE_VERIFIED":
                raise ReplicationCampaignError("PRE_START_REGISTRY_HAS_UNEXPECTED_EVENTS")
            failure = self.record_failed(
                attempt_id=attempt_id,
                run_id=attempt["run_id"],
                failure_code="ATTEMPT_INTERRUPTED_BEFORE_RUN_START",
                terminal_event_sha256=None,
            )
            return {"status": "FAILED_BEFORE_START", "campaign_event_sha256": failure["event_sha256"]}

        start_payload = json.loads(start_event[1])
        if start_payload.get("run_id") != attempt["run_id"]:
            raise ReplicationCampaignError("ATTEMPT_RUN_ID_MISMATCH")
        if attempt["status"] == "RESERVED":
            self.record_started(
                attempt_id=attempt_id,
                run_id=attempt["run_id"],
                start_event_sha256=start_event[2],
                executor_id=start_payload.get("executor_id", ""),
                executor_key_id=start_payload.get("executor_key_id", ""),
                trust_store_sha256=start_payload.get("trust_store_sha256", ""),
                input_snapshot_sha256=start_payload.get("input_snapshot_sha256", ""),
            )
            plan, events = self._load()
            attempts, errors = self._derive_state(plan, events)
            if errors:
                raise ReplicationCampaignError(errors[0])
            attempt = attempts[attempt_id]

        terminal = run_events[-1]
        if terminal[0] == "RUN_COMPLETED":
            result_event = next((row for row in run_events if row[0] == "RESULTS_RECORDED"), None)
            if result_event is None:
                raise ReplicationCampaignError("RUN_COMPLETION_WITHOUT_RESULT_RECEIPT")
            if trust_store_path is None:
                return {
                    "status": "RECOVERY_REQUIRES_TRUST_STORE",
                    "attempt_id": attempt_id,
                    "message": "Supply the current administrator trust store to reconcile a signed completed run.",
                }
            evidence = registry.verify_result_evidence(
                plan["experiment_id"],
                report_path=self.root / attempt["report_relpath"],
                run_root=run_root,
                trust_store_path=trust_store_path,
            )
            if evidence.get("status") != "PASS":
                raise ReplicationCampaignError("RECOVERED_RESULT_EVIDENCE_NOT_VALID")
            result_payload = json.loads(result_event[1])
            completion_payload = json.loads(terminal[1])
            if evidence.get("result_report_sha256") != result_payload.get("result_report_sha256"):
                raise ReplicationCampaignError("RECOVERED_RESULT_REPORT_HASH_MISMATCH")
            completed = self.record_completed(
                attempt_id=attempt_id,
                run_id=attempt["run_id"],
                result_report_sha256=result_payload["result_report_sha256"],
                completion_event_sha256=terminal[2],
                result_status=completion_payload["result_status"],
            )
            return {"status": "COMPLETED", "campaign_event_sha256": completed["event_sha256"]}

        if terminal[0] in {"RUN_FAILED", "RUN_ABORTED"}:
            failed = self.record_failed(
                attempt_id=attempt_id,
                run_id=attempt["run_id"],
                failure_code="RECOVERED_TERMINAL_RUN_FAILURE",
                terminal_event_sha256=terminal[2],
            )
            return {"status": "FAILED", "campaign_event_sha256": failed["event_sha256"]}

        if not close_uncertain:
            return {
                "status": "RECOVERY_REQUIRES_OPERATOR_CONFIRMATION",
                "attempt_id": attempt_id,
                "run_id": attempt["run_id"],
                "last_run_event": terminal[0],
                "message": "Confirm the executor process has stopped before closing this active run.",
            }
        if not isinstance(failure_code, str) or not _REASON_RE.fullmatch(failure_code):
            raise ReplicationCampaignError("RECOVERY_FAILURE_CODE_INVALID")
        registry.record_event(
            plan["experiment_id"],
            "RUN_FAILED",
            {
                "failure_code": failure_code,
                "runner_id": start_payload.get("runner", RUNNER_ID),
                "failed_utc": datetime.now(timezone.utc).isoformat(),
            },
        )
        with registry._connect() as connection:
            terminal_hash = connection.execute(
                "SELECT event_sha256 FROM run_events WHERE experiment_id=? "
                "ORDER BY sequence_number DESC LIMIT 1",
                (plan["experiment_id"],),
            ).fetchone()[0]
        failed = self.record_failed(
            attempt_id=attempt_id,
            run_id=attempt["run_id"],
            failure_code=failure_code,
            terminal_event_sha256=terminal_hash,
        )
        return {
            "status": "FAILED_AFTER_START",
            "attempt_id": attempt_id,
            "terminal_event_sha256": terminal_hash,
            "campaign_event_sha256": failed["event_sha256"],
        }

    def _attempt_registry(self, attempt: dict[str, Any]) -> tuple[ExperimentRegistry, Path, Path]:
        registry_path = self.root / attempt["registry_relpath"]
        run_root = self.root / attempt["run_root_relpath"]
        try:
            registry_path.parent.resolve().relative_to(self.root.resolve())
            run_root.resolve().relative_to(self.root.resolve())
        except (OSError, ValueError) as exc:
            raise ReplicationCampaignError("ATTEMPT_PATH_ESCAPES_CAMPAIGN") from exc
        if registry_path.is_symlink():
            raise ReplicationCampaignError("ATTEMPT_REGISTRY_SYMLINK_REJECTED")
        if any(
            item.is_symlink()
            for item in (self.root / "attempts", registry_path.parent, run_root)
        ):
            raise ReplicationCampaignError("ATTEMPT_PATH_SYMLINK_REJECTED")
        return ExperimentRegistry(registry_path), registry_path, run_root

    def verify(self, *, trust_store_path: str | Path | None = None) -> dict[str, Any]:
        """Verify campaign chain and every persisted attempt's E0.17 registry linkage."""
        try:
            with self._connection() as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                return {"status": "NOT_VALID", "errors": ["CAMPAIGN_DATABASE_INTEGRITY_FAILED"]}
            plan, events = self._load()
            attempts, errors = self._derive_state(plan, events)
            if errors:
                return {"status": "NOT_VALID", "errors": errors}
            incomplete: list[str] = []
            recovery_required: list[str] = []
            verification_required: list[str] = []
            evidence_reverified = True
            summaries: list[dict[str, Any]] = []
            for attempt in attempts.values():
                registry, registry_path, run_root = self._attempt_registry(attempt)
                state = attempt["status"]
                if not registry_path.exists():
                    if state == "FAILED" and attempt.get("failure_stage") == "PRE_START":
                        summaries.append({
                            "attempt_id": attempt["attempt_id"],
                            "run_id": attempt["run_id"],
                            "status": "FAILED_BEFORE_START",
                        })
                        continue
                    incomplete.append(f"RUN_REGISTRY_MISSING:{attempt['attempt_id']}")
                    continue
                checked = registry.verify(plan["experiment_id"])
                if checked.get("status") != "PASS":
                    errors.append(f"RUN_REGISTRY_NOT_VALID:{attempt['attempt_id']}")
                    continue
                entries = checked.get("experiments", [])
                if not entries and state in {"RESERVED", "FAILED"} and (
                    state == "RESERVED" or attempt.get("failure_stage") == "PRE_START"
                ):
                    with registry._connect() as connection:
                        experiment_count = connection.execute(
                            "SELECT COUNT(*) FROM experiments"
                        ).fetchone()[0]
                        event_count = connection.execute(
                            "SELECT COUNT(*) FROM run_events"
                        ).fetchone()[0]
                    if experiment_count != 0 or event_count != 0:
                        errors.append(f"PRE_START_EMPTY_REGISTRY_MISMATCH:{attempt['attempt_id']}")
                        continue
                    if state == "RESERVED":
                        incomplete.append(f"ATTEMPT_NOT_STARTED:{attempt['attempt_id']}")
                    summaries.append({
                        "attempt_id": attempt["attempt_id"],
                        "run_id": attempt["run_id"],
                        "status": "RESERVED_EMPTY_REGISTRY" if state == "RESERVED" else "FAILED_BEFORE_START",
                    })
                    continue
                if (
                    len(entries) != 1
                    or entries[0].get("manifest_sha256") != plan["manifest_sha256"]
                    or entries[0].get("bundle_sha256") != plan["bundle_sha256"]
                ):
                    errors.append(f"RUN_REGISTRY_IDENTITY_MISMATCH:{attempt['attempt_id']}")
                    continue
                if (
                    state == "RESERVED"
                    and entries[0].get("run_id") == attempt["run_id"]
                ):
                    with registry._connect() as connection:
                        orphan_start = connection.execute(
                            "SELECT payload_json,event_sha256 FROM run_events "
                            "WHERE experiment_id=? AND event_type='RUN_STARTED'",
                            (plan["experiment_id"],),
                        ).fetchone()
                    if orphan_start is None or json.loads(orphan_start[0]).get("run_id") != attempt["run_id"]:
                        errors.append(f"ORPHAN_RUN_START_IDENTITY_INVALID:{attempt['attempt_id']}")
                        continue
                    recovery_required.append(f"CAMPAIGN_START_RECEIPT_PENDING:{attempt['attempt_id']}")
                    summaries.append({
                        "attempt_id": attempt["attempt_id"],
                        "run_id": attempt["run_id"],
                        "status": "RECOVERY_REQUIRED",
                        "run_start_event_sha256": orphan_start[1],
                    })
                    continue
                if state == "RESERVED" or (
                    state == "FAILED" and attempt.get("failure_stage") == "PRE_START"
                ):
                    if (
                        entries[0].get("run_id") is not None
                        or entries[0].get("last_event_type") != "BUNDLE_VERIFIED"
                    ):
                        errors.append(f"PRE_START_REGISTRY_STATE_MISMATCH:{attempt['attempt_id']}")
                        continue
                    incomplete.append(f"ATTEMPT_NOT_STARTED:{attempt['attempt_id']}") if state == "RESERVED" else None
                    summaries.append({
                        "attempt_id": attempt["attempt_id"],
                        "run_id": attempt["run_id"],
                        "status": "RESERVED" if state == "RESERVED" else "FAILED_BEFORE_START",
                    })
                    continue
                if entries[0].get("run_id") != attempt["run_id"]:
                    errors.append(f"RUN_REGISTRY_IDENTITY_MISMATCH:{attempt['attempt_id']}")
                    continue
                with registry._connect() as connection:
                    run_events = connection.execute(
                        "SELECT event_type,payload_json,event_sha256 FROM run_events "
                        "WHERE experiment_id=? ORDER BY sequence_number",
                        (plan["experiment_id"],),
                    ).fetchall()
                start_event = next((item for item in run_events if item[0] == "RUN_STARTED"), None)
                if (
                    state == "STARTED"
                    and run_events
                    and run_events[-1][0] in {"RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED"}
                ):
                    recovery_required.append(f"ATTEMPT_TERMINAL_RECEIPT_PENDING:{attempt['attempt_id']}")
                    summaries.append({
                        "attempt_id": attempt["attempt_id"],
                        "replicate_id": attempt["replicate_id"],
                        "attempt_number": attempt["attempt_number"],
                        "run_id": attempt["run_id"],
                        "status": "RECOVERY_REQUIRED",
                        "run_terminal_event": run_events[-1][0],
                    })
                    continue
                if state in {"STARTED", "COMPLETED"} or (
                    state == "FAILED" and attempt.get("failure_stage") == "POST_START"
                ):
                    if start_event is None:
                        errors.append(f"RUN_START_EVENT_MISSING:{attempt['attempt_id']}")
                        continue
                    start_payload = json.loads(start_event[1])
                    if (
                        start_event[2] != attempt.get("start_event_sha256")
                        or any(
                            start_payload.get(key) != attempt.get(campaign_key)
                            for key, campaign_key in (
                                ("executor_id", "executor_id"),
                                ("executor_key_id", "executor_key_id"),
                                ("trust_store_sha256", "trust_store_sha256"),
                                ("input_snapshot_sha256", "input_snapshot_sha256"),
                            )
                        )
                    ):
                        errors.append(f"RUN_START_HASH_OR_PROVENANCE_MISMATCH:{attempt['attempt_id']}")
                        continue
                if state == "COMPLETED":
                    terminal = run_events[-1] if run_events else None
                    mismatch = None
                    if terminal is None:
                        mismatch = "RUN_COMPLETION_EVENT_MISSING"
                    elif terminal[0] != "RUN_COMPLETED":
                        mismatch = "RUN_TERMINAL_EVENT_TYPE_MISMATCH"
                    elif terminal[2] != attempt.get("completion_event_sha256"):
                        mismatch = "RUN_COMPLETION_EVENT_HASH_MISMATCH"
                    elif entries[0].get("results_recorded") is not True:
                        mismatch = "RUN_RESULT_RECEIPT_MISSING"
                    elif entries[0].get("result_report_sha256") != attempt.get("result_report_sha256"):
                        mismatch = "RUN_RESULT_REPORT_HASH_MISMATCH"
                    elif entries[0].get("result_status") != attempt.get("result_status"):
                        mismatch = (
                            "RUN_RESULT_STATUS_MISMATCH:"
                            f"campaign={attempt.get('result_status')!r}:"
                            f"registry={entries[0].get('result_status')!r}"
                        )
                    if mismatch is not None:
                        errors.append(f"{mismatch}:{attempt['attempt_id']}")
                        continue
                    if trust_store_path is not None:
                        evidence = registry.verify_result_evidence(
                            plan["experiment_id"],
                            report_path=self.root / attempt["report_relpath"],
                            run_root=run_root,
                            trust_store_path=trust_store_path,
                        )
                        if evidence.get("status") != "PASS":
                            errors.append(f"RUN_EVIDENCE_NOT_VALID:{attempt['attempt_id']}")
                            continue
                    else:
                        evidence_reverified = False
                        verification_required.append(
                            f"CURRENT_TRUST_STORE_REQUIRED:{attempt['attempt_id']}"
                        )
                elif state == "FAILED" and attempt.get("failure_stage") == "POST_START":
                    terminal = run_events[-1] if run_events else None
                    if (
                        terminal is None
                        or terminal[0] not in {"RUN_FAILED", "RUN_ABORTED"}
                        or terminal[2] != attempt.get("terminal_event_sha256")
                    ):
                        errors.append(f"RUN_FAILURE_LINK_MISMATCH:{attempt['attempt_id']}")
                        continue
                summaries.append({
                    "attempt_id": attempt["attempt_id"],
                    "replicate_id": attempt["replicate_id"],
                    "attempt_number": attempt["attempt_number"],
                    "run_id": attempt["run_id"],
                    "status": state,
                    "registry_event_count": entries[0].get("event_count"),
                    "evidence_files_reverified": (
                        state == "COMPLETED" and trust_store_path is not None
                    ),
                })
            completed_replicates = {
                item["replicate_id"]
                for item in attempts.values()
                if item["status"] == "COMPLETED"
            }
            latest_by_replicate: dict[str, dict[str, Any]] = {}
            for item in attempts.values():
                current = latest_by_replicate.get(item["replicate_id"])
                if current is None or item["attempt_number"] > current["attempt_number"]:
                    latest_by_replicate[item["replicate_id"]] = item
            for replicate_id, latest in latest_by_replicate.items():
                if latest["status"] == "FAILED" and replicate_id not in completed_replicates:
                    recovery_required.append(
                        f"RETRY_OR_COMPLETION_REQUIRED:{latest['attempt_id']}"
                    )
            overall = "NOT_VALID" if errors else (
                "RECOVERY_REQUIRED"
                if recovery_required
                else "EVIDENCE_VERIFICATION_REQUIRED"
                if verification_required
                else "IN_PROGRESS"
                if incomplete
                or len(completed_replicates) < plan["max_replicates"]
                or any(item["status"] in {"RESERVED", "STARTED"} for item in attempts.values())
                else "PASS"
            )
            return {
                "status": overall,
                "campaign_id": plan["campaign_id"],
                "experiment_id": plan["experiment_id"],
                "manifest_sha256": plan["manifest_sha256"],
                "bundle_sha256": plan["bundle_sha256"],
                "replicate_count_completed": len(completed_replicates),
                "replicate_count_required": plan["max_replicates"],
                "attempt_count": len(attempts),
                "attempts": summaries,
                "evidence_files_reverified": evidence_reverified,
                "event_count": len(events),
                "errors": errors + incomplete,
                "recovery_required": recovery_required,
                "verification_required": verification_required,
                "limitations": [
                    "The campaign and per-attempt registries are local SQLite ledgers, not WORM or remote transparency logs.",
                    "A privileged actor able to rewrite the campaign and per-attempt databases remains inside the local threat boundary.",
                    "Only the deterministic synthetic governance runner is enabled; seed sets are fixed by the immutable manifest and the runner declares that randomness is not consumed.",
                    "A campaign PASS means all configured synthetic execution repetitions and their registry links verify; it is not a model benchmark, statistical replication or clinical/physical validation.",
                    "To re-verify signed report bytes and current executor revocation, supply the current administrator trust store.",
                ],
            }
        except (OSError, ValueError, TypeError, sqlite3.Error, json.JSONDecodeError) as exc:
            return {
                "status": "NOT_VALID",
                "errors": [f"CAMPAIGN_VERIFICATION_FAILED:{type(exc).__name__}"],
            }
