"""Local append-only experiment registry with manifest and event-chain integrity."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

SCHEMA_VERSION = "1.0"
GENESIS_HASH = "0" * 64
MANIFEST_FIELDS = {
    "schema_version", "experiment_id", "pathway_id", "protocol_id",
    "protocol_status", "protocol_sha256", "dataset_id", "dataset_version",
    "dataset_manifest_sha256", "split_manifest_sha256", "split_audit_sha256",
    "split_unit", "split_strategy", "preprocessing_sha256", "config_sha256",
    "code_commit_sha", "code_tree_sha", "environment", "random_seeds",
    "endpoint_ids", "primary_endpoint_id", "reference_standard_id",
    "statistical_analysis_plan_sha256", "data_scope", "created_utc",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_EVENT_TYPES = {
    "RUN_STARTED", "ARTIFACT_RECORDED", "PROTOCOL_DEVIATION",
    "RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED",
}
_TERMINAL_EVENTS = {"RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED"}


class ExperimentRegistryError(ValueError):
    """Raised for invalid experiment manifests or registry state transitions."""


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _strict_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ExperimentRegistryError("Duplicate manifest JSON key.")
            result[key] = value
        return result

    try:
        result = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ExperimentRegistryError("Non-finite JSON values are prohibited.")
            ),
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise ExperimentRegistryError(f"Unable to read strict manifest JSON ({type(exc).__name__}).") from exc
    if not isinstance(result, dict):
        raise ExperimentRegistryError("Experiment manifest root must be an object.")
    return result


@dataclass(frozen=True)
class ExperimentManifest:
    """Validated canonical experiment definition; no direct patient identifiers or data paths."""

    payload: dict[str, Any]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ExperimentManifest":
        value = cls(payload=payload)
        value.validate()
        return value

    @classmethod
    def from_file(cls, path: str | Path) -> "ExperimentManifest":
        return cls.from_dict(_strict_json(Path(path)))

    @property
    def experiment_id(self) -> str:
        return str(self.payload["experiment_id"])

    @property
    def sha256(self) -> str:
        return canonical_sha256(self.payload)

    @property
    def canonical(self) -> str:
        return canonical_json(self.payload)

    def validate(self) -> None:
        value = self.payload
        if not isinstance(value, dict) or set(value) != MANIFEST_FIELDS:
            raise ExperimentRegistryError("Experiment manifest has missing or unknown fields.")
        if value["schema_version"] != SCHEMA_VERSION:
            raise ExperimentRegistryError("Experiment manifest schema version is unsupported.")
        for key in ("experiment_id", "pathway_id", "protocol_id"):
            if not isinstance(value[key], str) or not _SLUG_RE.fullmatch(value[key]):
                raise ExperimentRegistryError(f"{key} must be a kebab-case identifier.")
        if value["protocol_status"] not in {"FROZEN", "PREREGISTERED"}:
            raise ExperimentRegistryError("Only frozen or preregistered protocols may enter an experiment registry.")
        for key in (
            "protocol_sha256", "dataset_manifest_sha256", "split_manifest_sha256",
            "split_audit_sha256", "preprocessing_sha256", "config_sha256",
            "statistical_analysis_plan_sha256",
        ):
            if not isinstance(value[key], str) or not _SHA256_RE.fullmatch(value[key]):
                raise ExperimentRegistryError(f"{key} must be a lowercase SHA-256 digest.")
        for key in ("code_commit_sha", "code_tree_sha"):
            if not isinstance(value[key], str) or not _COMMIT_RE.fullmatch(value[key]):
                raise ExperimentRegistryError(f"{key} must be a full Git commit/tree SHA.")
        for key in ("dataset_id", "dataset_version", "split_unit", "split_strategy", "reference_standard_id"):
            if not isinstance(value[key], str) or not value[key].strip():
                raise ExperimentRegistryError(f"{key} must be non-empty.")
        scope = value["data_scope"]
        expected_unit = {
            "RESEARCH_COHORT": "PATIENT",
            "PHANTOM_MEASUREMENTS": "INDEPENDENT_ACQUISITION_BLOCK",
            "SYNTHETIC_SOFTWARE_FIXTURES": "TEST_CASE",
        }
        if scope not in expected_unit:
            raise ExperimentRegistryError("data_scope is unsupported.")
        if value["split_unit"] != expected_unit[scope]:
            raise ExperimentRegistryError("split_unit does not match the declared data scope.")
        endpoints = value["endpoint_ids"]
        if (
            not isinstance(endpoints, list) or not endpoints
            or any(not isinstance(item, str) or not item.strip() for item in endpoints)
            or len(endpoints) != len(set(endpoints))
        ):
            raise ExperimentRegistryError("endpoint_ids must be a unique non-empty string array.")
        if value["primary_endpoint_id"] not in endpoints:
            raise ExperimentRegistryError("primary_endpoint_id must be declared in endpoint_ids.")
        environment = value["environment"]
        if not isinstance(environment, dict) or set(environment) != {
            "python_version", "platform", "oncoprecision_version"
        } or any(not isinstance(item, str) or not item.strip() for item in environment.values()):
            raise ExperimentRegistryError("environment must record Python, platform and package versions.")
        seeds = value["random_seeds"]
        if (
            not isinstance(seeds, dict) or not seeds
            or any(not isinstance(key, str) or not key.strip() for key in seeds)
            or any(not isinstance(seed, int) or isinstance(seed, bool) or seed < 0 for seed in seeds.values())
        ):
            raise ExperimentRegistryError("random_seeds must be a non-empty map of named non-negative integers.")
        try:
            timestamp = datetime.fromisoformat(value["created_utc"].replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ExperimentRegistryError("created_utc must be an ISO-8601 timestamp.") from exc
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ExperimentRegistryError("created_utc must include a timezone offset.")


class ExperimentRegistry:
    """SQLite-backed, local-only append-only registry for one immutable experiment per manifest."""

    def __init__(self, path: str | Path = ".oncoprecision/experiments.sqlite3") -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                experiment_id TEXT PRIMARY KEY,
                manifest_json TEXT NOT NULL,
                manifest_sha256 TEXT NOT NULL,
                created_utc TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_events (
                experiment_id TEXT NOT NULL,
                sequence_number INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                previous_event_sha256 TEXT NOT NULL,
                event_sha256 TEXT NOT NULL,
                PRIMARY KEY (experiment_id, sequence_number),
                FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id)
            );
            CREATE TRIGGER IF NOT EXISTS experiments_no_update
            BEFORE UPDATE ON experiments BEGIN
                SELECT RAISE(ABORT, 'experiment manifests are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS experiments_no_delete
            BEFORE DELETE ON experiments BEGIN
                SELECT RAISE(ABORT, 'experiment manifests are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS run_events_no_update
            BEFORE UPDATE ON run_events BEGIN
                SELECT RAISE(ABORT, 'experiment events are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS run_events_no_delete
            BEFORE DELETE ON run_events BEGIN
                SELECT RAISE(ABORT, 'experiment events are append-only');
            END;
            """
        )
        return connection

    def register(self, manifest: ExperimentManifest) -> dict[str, Any]:
        manifest.validate()
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            if existing:
                if existing[0] != manifest.sha256:
                    raise ExperimentRegistryError("experiment_id already exists with a different immutable manifest.")
                return {
                    "status": "ALREADY_REGISTERED",
                    "experiment_id": manifest.experiment_id,
                    "manifest_sha256": manifest.sha256,
                }
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO experiments(experiment_id,manifest_json,manifest_sha256,created_utc) VALUES(?,?,?,?)",
                (
                    manifest.experiment_id,
                    manifest.canonical,
                    manifest.sha256,
                    manifest.payload["created_utc"],
                ),
            )
            connection.commit()
        return {
            "status": "REGISTERED",
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
        }

    def _load_manifest(self, connection: sqlite3.Connection, experiment_id: str) -> dict[str, Any]:
        row = connection.execute(
            "SELECT manifest_json FROM experiments WHERE experiment_id=?", (experiment_id,)
        ).fetchone()
        if row is None:
            raise ExperimentRegistryError("Unknown experiment_id.")
        return json.loads(row[0])

    @staticmethod
    def _validate_event_payload(event_type: str, payload: dict[str, Any], manifest: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise ExperimentRegistryError("Event payload must be an object.")
        if event_type == "ARTIFACT_RECORDED":
            required = {"artifact_id", "artifact_sha256", "media_type", "byte_size", "role"}
            if set(payload) != required:
                raise ExperimentRegistryError("Artifact event has missing or unknown fields.")
            if not isinstance(payload["artifact_id"], str) or not _SLUG_RE.fullmatch(payload["artifact_id"]):
                raise ExperimentRegistryError("artifact_id must be kebab-case.")
            if not isinstance(payload["artifact_sha256"], str) or not _SHA256_RE.fullmatch(payload["artifact_sha256"]):
                raise ExperimentRegistryError("artifact_sha256 must be a SHA-256 digest.")
            if not isinstance(payload["media_type"], str) or "/" not in payload["media_type"]:
                raise ExperimentRegistryError("media_type must be an IANA-style type/subtype.")
            if not isinstance(payload["byte_size"], int) or isinstance(payload["byte_size"], bool) or payload["byte_size"] < 0:
                raise ExperimentRegistryError("byte_size must be a non-negative integer.")
            if not isinstance(payload["role"], str) or not payload["role"].strip():
                raise ExperimentRegistryError("role must be non-empty.")
        elif event_type == "PROTOCOL_DEVIATION":
            required = {
                "deviation_id", "deviation_type", "description", "justification",
                "severity", "affected_endpoint_id", "recorded_by_role",
                "reviewed_by_role", "approved", "protocol_sha256",
                "changes_primary_endpoint",
            }
            if set(payload) != required:
                raise ExperimentRegistryError("Protocol deviation has missing or unknown fields.")
            if not isinstance(payload["deviation_id"], str) or not _SLUG_RE.fullmatch(payload["deviation_id"]):
                raise ExperimentRegistryError("deviation_id must be kebab-case.")
            for key in ("deviation_type", "description", "justification", "severity", "recorded_by_role", "reviewed_by_role"):
                if not isinstance(payload[key], str) or not payload[key].strip():
                    raise ExperimentRegistryError(f"{key} must be non-empty.")
            if payload["protocol_sha256"] != manifest["protocol_sha256"]:
                raise ExperimentRegistryError("Deviation must cite the frozen protocol hash for this experiment.")
            if payload["affected_endpoint_id"] not in manifest["endpoint_ids"]:
                raise ExperimentRegistryError("Deviation references an endpoint outside the frozen protocol.")
            if payload["changes_primary_endpoint"] is not False:
                raise ExperimentRegistryError(
                    "A primary endpoint change requires a new protocol version and experiment, not a deviation."
                )
            if not isinstance(payload["approved"], bool):
                raise ExperimentRegistryError("approved must be boolean; unapproved deviations remain recorded.")
        elif event_type in {"RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED"}:
            if not isinstance(payload, dict) or not payload:
                raise ExperimentRegistryError("Terminal run event requires a non-empty outcome payload.")
        elif event_type == "RUN_STARTED":
            if set(payload) - {"runner", "host_class"}:
                raise ExperimentRegistryError("RUN_STARTED accepts only runner and host_class metadata.")

    def record_event(
        self,
        experiment_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if event_type not in _EVENT_TYPES:
            raise ExperimentRegistryError("Unsupported experiment event type.")
        event_payload = {} if payload is None else payload
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            manifest = self._load_manifest(connection, experiment_id)
            self._validate_event_payload(event_type, event_payload, manifest)
            rows = connection.execute(
                "SELECT sequence_number,event_type,event_sha256 FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (experiment_id,),
            ).fetchall()
            if not rows:
                if event_type != "RUN_STARTED":
                    raise ExperimentRegistryError("A run must start before artifacts, deviations or terminal events.")
                previous_hash = GENESIS_HASH
            else:
                last_sequence, last_type, previous_hash = rows[-1]
                if last_type in _TERMINAL_EVENTS:
                    raise ExperimentRegistryError("A terminal run state cannot accept further events.")
                if event_type == "RUN_STARTED":
                    raise ExperimentRegistryError("Run has already started; register a new experiment manifest for another run.")
                if last_sequence != len(rows):
                    raise ExperimentRegistryError("Existing event sequence is not contiguous.")
            sequence = len(rows) + 1
            body = {
                "experiment_id": experiment_id,
                "sequence_number": sequence,
                "event_type": event_type,
                "payload": event_payload,
                "created_utc": created,
                "previous_event_sha256": previous_hash,
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    experiment_id, sequence, event_type, canonical_json(event_payload),
                    created, previous_hash, digest,
                ),
            )
            connection.commit()
        return {**body, "event_sha256": digest}

    def verify(self, experiment_id: str | None = None) -> dict[str, Any]:
        with self._connect() as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                return {"status": "NOT_VALID", "integrity_check": integrity, "experiments": []}
            if experiment_id is None:
                ids = [
                    row[0] for row in connection.execute(
                        "SELECT experiment_id FROM experiments ORDER BY experiment_id"
                    ).fetchall()
                ]
            else:
                ids = [experiment_id]
            results: list[dict[str, Any]] = []
            for identifier in ids:
                row = connection.execute(
                    "SELECT manifest_json,manifest_sha256 FROM experiments WHERE experiment_id=?",
                    (identifier,),
                ).fetchone()
                if row is None:
                    results.append({"experiment_id": identifier, "status": "NOT_FOUND"})
                    continue
                manifest_json, expected_manifest_hash = row
                try:
                    manifest = json.loads(manifest_json)
                    parsed = ExperimentManifest.from_dict(manifest)
                    if parsed.sha256 != expected_manifest_hash:
                        raise ExperimentRegistryError("Manifest content hash mismatch.")
                    events = connection.execute(
                        "SELECT sequence_number,event_type,payload_json,created_utc,previous_event_sha256,event_sha256 FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                        (identifier,),
                    ).fetchall()
                    previous = GENESIS_HASH
                    valid = True
                    errors: list[str] = []
                    last_type: str | None = None
                    for index, event in enumerate(events, start=1):
                        seq, event_type, payload_json, created, previous_hash, event_hash = event
                        if seq != index or previous_hash != previous:
                            valid = False
                            errors.append("Event sequence or previous-hash link is invalid.")
                            break
                        payload = json.loads(payload_json)
                        self._validate_event_payload(event_type, payload, manifest)
                        body = {
                            "experiment_id": identifier,
                            "sequence_number": seq,
                            "event_type": event_type,
                            "payload": payload,
                            "created_utc": created,
                            "previous_event_sha256": previous_hash,
                        }
                        if canonical_sha256(body) != event_hash:
                            valid = False
                            errors.append("Event hash-chain integrity check failed.")
                            break
                        if event_type not in _EVENT_TYPES:
                            valid = False
                            errors.append("Unknown event type is present.")
                            break
                        if (seq == 1 and event_type != "RUN_STARTED") or (
                            seq > 1 and (last_type in _TERMINAL_EVENTS or event_type == "RUN_STARTED")
                        ):
                            valid = False
                            errors.append("Event sequence violates the run state machine.")
                            break
                        previous = event_hash
                        last_type = event_type
                    results.append({
                        "experiment_id": identifier,
                        "status": "PASS" if valid else "NOT_VALID",
                        "manifest_sha256": expected_manifest_hash,
                        "event_count": len(events),
                        "last_event_type": last_type,
                        "errors": errors,
                    })
                except (ValueError, TypeError, json.JSONDecodeError, ExperimentRegistryError) as exc:
                    results.append({
                        "experiment_id": identifier,
                        "status": "NOT_VALID",
                        "errors": [f"Registry verification failed ({type(exc).__name__})."],
                    })
        overall = "PASS" if results and all(item["status"] == "PASS" for item in results) else (
            "PASS" if not results else "NOT_VALID"
        )
        return {
            "status": overall,
            "database_integrity": integrity,
            "experiment_count": len(results),
            "experiments": results,
            "limitations": [
                "SQLite append-only triggers and hash chaining provide application-level immutability and tamper evidence, not WORM storage.",
                "A privileged actor who can rewrite the database and its schema can also rewrite the chain; external signatures or WORM anchoring are not implemented.",
                "The registry stores metadata and hashes, not DICOM, PHI, patient identifiers, dataset pixels or model weights.",
            ],
        }
