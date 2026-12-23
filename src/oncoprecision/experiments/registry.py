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
_PROVENANCE_FIELDS = {
    "executor_id", "executor_key_id", "trust_store_sha256", "provenance_nonce",
}
_PROVENANCE_RESULT_FIELDS = {
    "execution_attestation_sha256", "executor_id", "executor_key_id", "trust_store_sha256",
}
_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_EVENT_TYPES = {
    "BUNDLE_VERIFIED", "RUN_STARTED", "ARTIFACT_RECORDED", "PROTOCOL_DEVIATION",
    "RESULTS_RECORDED", "RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED",
}
_REQUIRED_BUNDLE_ARTIFACT_ROLES = {
    "experiment-bundle", "experiment-manifest", "protocol-snapshot",
    "protocol-freeze-record", "pathway", "evidence-registry",
    "source-audit-registry", "validation-matrix", "endpoint-contract",
    "split-manifest", "split-audit", "preprocessing", "configuration",
    "statistical-analysis-plan", "dataset-manifest", "intake-report",
    "run-integrity-manifest",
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

    def register_verified(
        self,
        manifest: ExperimentManifest,
        *,
        manifest_path: str | Path,
        bundle_path: str | Path,
        intake_run_dir: str | Path,
        source_dir: str | Path,
        repository_root: str | Path = ".",
    ) -> dict[str, Any]:
        """Revalidate the complete bundle and only then append BUNDLE_VERIFIED."""
        manifest.validate()
        # Local import avoids a module cycle: the bundle validator uses the typed
        # ExperimentManifest contract but never mutates the registry.
        from oncoprecision.experiments.bundle import validate_experiment_bundle

        validation_report = validate_experiment_bundle(
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run_dir,
            source_dir=source_dir,
            repository_root=repository_root,
        )
        if (
            validation_report.get("status") != "PASS"
            or validation_report.get("experiment_id") != manifest.experiment_id
            or validation_report.get("manifest_sha256") != manifest.sha256
        ):
            reason_codes = validation_report.get("reason_codes", ["BUNDLE_NOT_VALID"])
            reason = reason_codes[0] if isinstance(reason_codes, list) and reason_codes else "BUNDLE_NOT_VALID"
            raise ExperimentRegistryError(f"Experiment bundle validation failed ({reason}).")

        payload = {
            "bundle_sha256": validation_report.get("bundle_sha256"),
            "manifest_sha256": validation_report.get("manifest_sha256"),
            "validation_report_sha256": validation_report.get("validation_report_sha256"),
            "dataset_manifest_sha256": validation_report.get("dataset_manifest_sha256"),
            "intake_report_sha256": validation_report.get("intake_report_sha256"),
            "run_integrity_manifest_sha256": validation_report.get("run_integrity_manifest_sha256"),
            "split_manifest_sha256": validation_report.get("split_manifest_sha256"),
            "split_audit_sha256": validation_report.get("split_audit_sha256"),
            "artifact_records": validation_report.get("artifact_records"),
        }
        self._validate_event_payload("BUNDLE_VERIFIED", payload, manifest.payload)
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            if existing is not None and existing[0] != manifest.sha256:
                raise ExperimentRegistryError(
                    "experiment_id already exists with a different immutable manifest."
                )
            if existing is None:
                connection.execute(
                    "INSERT INTO experiments(experiment_id,manifest_json,manifest_sha256,created_utc) VALUES(?,?,?,?)",
                    (
                        manifest.experiment_id,
                        manifest.canonical,
                        manifest.sha256,
                        manifest.payload["created_utc"],
                    ),
                )
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if rows:
                first_type = rows[0][1]
                if first_type != "BUNDLE_VERIFIED":
                    raise ExperimentRegistryError(
                        "Existing experiment was registered without a verified bundle; create a new experiment ID."
                    )
                existing_payload = json.loads(rows[0][2])
                if existing_payload != payload:
                    raise ExperimentRegistryError(
                        "Experiment ID already has a different verified bundle receipt."
                    )
                connection.commit()
                return {
                    "status": "ALREADY_REGISTERED",
                    "experiment_id": manifest.experiment_id,
                    "manifest_sha256": manifest.sha256,
                    "bundle_sha256": payload["bundle_sha256"],
                    "bundle_event_sha256": rows[0][3],
                }
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 1,
                "event_type": "BUNDLE_VERIFIED",
                "payload": payload,
                "created_utc": created,
                "previous_event_sha256": GENESIS_HASH,
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id,
                    1,
                    "BUNDLE_VERIFIED",
                    canonical_json(payload),
                    created,
                    GENESIS_HASH,
                    digest,
                ),
            )
            connection.commit()
        return {
            "status": "REGISTERED",
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": payload["bundle_sha256"],
            "bundle_event_sha256": digest,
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
        if event_type == "BUNDLE_VERIFIED":
            required = {
                "bundle_sha256", "manifest_sha256", "validation_report_sha256",
                "dataset_manifest_sha256", "intake_report_sha256",
                "run_integrity_manifest_sha256", "split_manifest_sha256",
                "split_audit_sha256", "artifact_records",
            }
            if set(payload) != required:
                raise ExperimentRegistryError("Verified bundle event has missing or unknown fields.")
            for key in (
                "bundle_sha256", "manifest_sha256", "validation_report_sha256",
                "dataset_manifest_sha256", "intake_report_sha256",
                "run_integrity_manifest_sha256", "split_manifest_sha256",
                "split_audit_sha256",
            ):
                if not isinstance(payload[key], str) or not _SHA256_RE.fullmatch(payload[key]):
                    raise ExperimentRegistryError(f"{key} must be a SHA-256 digest.")
            if payload["manifest_sha256"] != canonical_sha256(manifest):
                raise ExperimentRegistryError("Verified bundle references a different experiment manifest.")
            if payload["dataset_manifest_sha256"] != manifest["dataset_manifest_sha256"]:
                raise ExperimentRegistryError("Verified bundle dataset hash differs from the experiment manifest.")
            if payload["split_manifest_sha256"] != manifest["split_manifest_sha256"]:
                raise ExperimentRegistryError("Verified bundle split hash differs from the experiment manifest.")
            if payload["split_audit_sha256"] != manifest["split_audit_sha256"]:
                raise ExperimentRegistryError("Verified bundle split-audit hash differs from the experiment manifest.")
            records = payload["artifact_records"]
            if not isinstance(records, list) or not records:
                raise ExperimentRegistryError("Verified bundle artifact records must be a non-empty array.")
            identifiers: set[str] = set()
            roles: set[str] = set()
            for item in records:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"artifact_id", "artifact_sha256", "media_type", "byte_size", "role"}
                ):
                    raise ExperimentRegistryError("Verified bundle artifact record has missing or unknown fields.")
                artifact_id = item["artifact_id"]
                role = item["role"]
                if (
                    not isinstance(artifact_id, str)
                    or not _SLUG_RE.fullmatch(artifact_id)
                    or artifact_id in identifiers
                    or not isinstance(role, str)
                    or not _SLUG_RE.fullmatch(role)
                    or role in roles
                    or not isinstance(item["artifact_sha256"], str)
                    or not _SHA256_RE.fullmatch(item["artifact_sha256"])
                    or not isinstance(item["media_type"], str)
                    or "/" not in item["media_type"]
                    or not isinstance(item["byte_size"], int)
                    or isinstance(item["byte_size"], bool)
                    or item["byte_size"] < 0
                ):
                    raise ExperimentRegistryError("Verified bundle artifact metadata is invalid or duplicated.")
                identifiers.add(artifact_id)
                roles.add(role)
            if roles != _REQUIRED_BUNDLE_ARTIFACT_ROLES:
                raise ExperimentRegistryError("Verified bundle artifact role inventory is incomplete or unexpected.")
        elif event_type == "RESULTS_RECORDED":
            required = {
                "run_id", "result_report_sha256", "execution_context_sha256",
                "result_status", "endpoint_result_count", "endpoint_ids",
                "primary_endpoint_id", "artifact_count", "artifact_ids", "artifact_set_sha256",
            }
            if frozenset(payload) not in {
                frozenset(required), frozenset(required | _PROVENANCE_RESULT_FIELDS)
            }:
                raise ExperimentRegistryError("Result receipt has missing or unknown fields.")
            for key in ("result_report_sha256", "execution_context_sha256", "artifact_set_sha256"):
                if not isinstance(payload[key], str) or not _SHA256_RE.fullmatch(payload[key]):
                    raise ExperimentRegistryError(f"{key} must be a SHA-256 digest.")
            if set(payload) != required:
                for key in ("execution_attestation_sha256", "trust_store_sha256"):
                    if not isinstance(payload[key], str) or not _SHA256_RE.fullmatch(payload[key]):
                        raise ExperimentRegistryError(f"{key} must be a SHA-256 digest.")
                if (
                    not isinstance(payload["executor_id"], str)
                    or not _SLUG_RE.fullmatch(payload["executor_id"])
                    or not isinstance(payload["executor_key_id"], str)
                    or not _SHA256_RE.fullmatch(payload["executor_key_id"])
                ):
                    raise ExperimentRegistryError("Result provenance executor identity is invalid.")
            if (
                not isinstance(payload["run_id"], str)
                or not _SLUG_RE.fullmatch(payload["run_id"])
                or payload["result_status"] not in {"COMPLETE", "COMPLETE_WITH_LIMITATIONS"}
                or payload["endpoint_result_count"] != len(manifest["endpoint_ids"])
                or not isinstance(payload["endpoint_result_count"], int)
                or isinstance(payload["endpoint_result_count"], bool)
                or payload["endpoint_ids"] != manifest["endpoint_ids"]
                or payload["primary_endpoint_id"] != manifest["primary_endpoint_id"]
                or not isinstance(payload["artifact_count"], int)
                or isinstance(payload["artifact_count"], bool)
                or payload["artifact_count"] < 1
                or not isinstance(payload["artifact_ids"], list)
                or len(payload["artifact_ids"]) != payload["artifact_count"]
                or any(not isinstance(item, str) or not _SLUG_RE.fullmatch(item) for item in payload["artifact_ids"])
                or len(set(payload["artifact_ids"])) != len(payload["artifact_ids"])
            ):
                raise ExperimentRegistryError("Result receipt does not match the immutable experiment endpoints.")
        elif event_type == "ARTIFACT_RECORDED":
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
        elif event_type == "RUN_COMPLETED":
            required = {
                "run_id", "result_report_sha256", "result_status",
                "endpoint_result_count", "primary_endpoint_id", "completed_utc",
            }
            if set(payload) != required:
                raise ExperimentRegistryError("RUN_COMPLETED requires a verified result receipt.")
            if (
                not isinstance(payload["run_id"], str)
                or not _SLUG_RE.fullmatch(payload["run_id"])
                or not isinstance(payload["result_report_sha256"], str)
                or not _SHA256_RE.fullmatch(payload["result_report_sha256"])
                or payload["result_status"] not in {"COMPLETE", "COMPLETE_WITH_LIMITATIONS"}
                or not isinstance(payload["endpoint_result_count"], int)
                or isinstance(payload["endpoint_result_count"], bool)
                or payload["endpoint_result_count"] != len(manifest["endpoint_ids"])
                or payload["primary_endpoint_id"] != manifest["primary_endpoint_id"]
                or not isinstance(payload["completed_utc"], str)
            ):
                raise ExperimentRegistryError("RUN_COMPLETED payload is inconsistent with the experiment.")
            try:
                completed = datetime.fromisoformat(payload["completed_utc"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ExperimentRegistryError("RUN_COMPLETED timestamp is invalid.") from exc
            if completed.tzinfo is None or completed.utcoffset() is None:
                raise ExperimentRegistryError("RUN_COMPLETED timestamp must include a timezone.")
        elif event_type in {"RUN_FAILED", "RUN_ABORTED"}:
            if not isinstance(payload, dict) or not payload:
                raise ExperimentRegistryError("Terminal run event requires a non-empty outcome payload.")
        elif event_type == "RUN_STARTED":
            legacy_fields = {"runner", "host_class"}
            execution_fields = {
                "run_id", "runner", "host_class", "bundle_sha256",
                "manifest_sha256", "execution_context_sha256", "runtime",
                "random_seeds", "started_utc",
            }
            snapshot_execution_fields = execution_fields | {"input_snapshot_sha256"}
            attested_execution_fields = snapshot_execution_fields | _PROVENANCE_FIELDS
            if set(payload) - attested_execution_fields:
                raise ExperimentRegistryError("RUN_STARTED contains unsupported metadata.")
            if "run_id" in payload:
                if frozenset(payload) not in {
                    frozenset(execution_fields),
                    frozenset(snapshot_execution_fields),
                    frozenset(attested_execution_fields),
                }:
                    raise ExperimentRegistryError("Verified RUN_STARTED receipt has missing or unknown fields.")
                if (
                    not isinstance(payload["run_id"], str)
                    or not _SLUG_RE.fullmatch(payload["run_id"])
                    or any(not isinstance(payload[key], str) or not _SLUG_RE.fullmatch(payload[key])
                           for key in ("runner", "host_class"))
                    or not isinstance(payload["bundle_sha256"], str)
                    or not _SHA256_RE.fullmatch(payload["bundle_sha256"])
                    or payload["manifest_sha256"] != canonical_sha256(manifest)
                    or not isinstance(payload["execution_context_sha256"], str)
                    or not _SHA256_RE.fullmatch(payload["execution_context_sha256"])
                    or payload["runtime"] != manifest["environment"]
                    or payload["random_seeds"] != manifest["random_seeds"]
                    or (
                        "input_snapshot_sha256" in payload
                        and (
                            not isinstance(payload["input_snapshot_sha256"], str)
                            or not _SHA256_RE.fullmatch(payload["input_snapshot_sha256"])
                        )
                    )
                    or (
                        frozenset(payload) == frozenset(attested_execution_fields)
                        and (
                            not isinstance(payload["executor_id"], str)
                            or not _SLUG_RE.fullmatch(payload["executor_id"])
                            or not isinstance(payload["executor_key_id"], str)
                            or not _SHA256_RE.fullmatch(payload["executor_key_id"])
                            or not isinstance(payload["trust_store_sha256"], str)
                            or not _SHA256_RE.fullmatch(payload["trust_store_sha256"])
                            or not isinstance(payload["provenance_nonce"], str)
                            or not re.fullmatch(r"[0-9a-f]{64}", payload["provenance_nonce"])
                        )
                    )
                ):
                    raise ExperimentRegistryError("Verified RUN_STARTED context does not match the manifest.")
                execution_context = {
                    key: payload[key]
                    for key in (
                        "run_id", "runner", "host_class", "bundle_sha256",
                        "manifest_sha256", "runtime", "random_seeds", "started_utc",
                    )
                }
                if "input_snapshot_sha256" in payload:
                    execution_context["input_snapshot_sha256"] = payload["input_snapshot_sha256"]
                if frozenset(payload) == frozenset(attested_execution_fields):
                    for key in _PROVENANCE_FIELDS:
                        execution_context[key] = payload[key]
                if canonical_sha256(execution_context) != payload["execution_context_sha256"]:
                    raise ExperimentRegistryError("RUN_STARTED execution-context hash mismatch.")
                try:
                    started = datetime.fromisoformat(payload["started_utc"].replace("Z", "+00:00"))
                except (AttributeError, TypeError, ValueError) as exc:
                    raise ExperimentRegistryError("RUN_STARTED timestamp is invalid.") from exc
                if started.tzinfo is None or started.utcoffset() is None:
                    raise ExperimentRegistryError("RUN_STARTED timestamp must include a timezone.")
            elif set(payload) - legacy_fields:
                raise ExperimentRegistryError("Legacy RUN_STARTED accepts only runner and host_class metadata.")

    def register_analytics_verified(
        self,
        manifest: ExperimentManifest,
        *,
        task_id: str,
        manifest_path: str | Path,
        bundle_path: str | Path,
        dataset_record_path: str | Path,
        evidence_path: str | Path,
        analytics_manifest_path: str | Path,
        source_manifest_path: str | Path,
        split_manifest_path: str | Path,
        protocol_snapshot_path: str | Path,
        repository_root: str | Path = ".",
    ) -> dict[str, Any]:
        """Register an NVCE/MLLE analytics bundle after task-specific revalidation."""
        manifest.validate()
        from oncoprecision.experiments.analytics_bundle import (
            AnalyticsExperimentBundleError,
            validate_analytics_experiment,
        )
        try:
            validation = validate_analytics_experiment(
                task_id=task_id,
                manifest_path=manifest_path,
                bundle_path=bundle_path,
                dataset_record_path=dataset_record_path,
                evidence_path=evidence_path,
                analytics_manifest_path=analytics_manifest_path,
                source_manifest_path=source_manifest_path,
                split_manifest_path=split_manifest_path,
                protocol_snapshot_path=protocol_snapshot_path,
                repository_root=repository_root,
            )
        except (AnalyticsExperimentBundleError, OSError, ValueError, TypeError) as exc:
            raise ExperimentRegistryError(
                "Analytics experiment bundle validation failed ("
                + str(getattr(exc, "code", "ANALYTICS_BUNDLE_NOT_VALID")) + ")."
            ) from exc
        if (
            validation.get("status") != "PASS"
            or validation.get("experiment_id") != manifest.experiment_id
            or validation.get("manifest_sha256") != manifest.sha256
        ):
            raise ExperimentRegistryError("Analytics experiment bundle validation failed (ANALYTICS_BUNDLE_NOT_VALID).")

        payload = {
            "bundle_sha256": validation.get("bundle_sha256"),
            "manifest_sha256": validation.get("manifest_sha256"),
            "validation_report_sha256": validation.get("validation_report_sha256"),
            "dataset_manifest_sha256": validation.get("dataset_manifest_sha256"),
            "intake_report_sha256": validation.get("intake_report_sha256"),
            "run_integrity_manifest_sha256": validation.get("run_integrity_manifest_sha256"),
            "split_manifest_sha256": validation.get("split_manifest_sha256"),
            "split_audit_sha256": validation.get("split_audit_sha256"),
            "artifact_records": validation.get("artifact_records"),
        }
        self._validate_event_payload("BUNDLE_VERIFIED", payload, manifest.payload)
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            if existing is not None and existing[0] != manifest.sha256:
                raise ExperimentRegistryError(
                    "experiment_id already exists with a different immutable manifest."
                )
            if existing is None:
                connection.execute(
                    "INSERT INTO experiments(experiment_id,manifest_json,manifest_sha256,created_utc) VALUES(?,?,?,?)",
                    (
                        manifest.experiment_id,
                        manifest.canonical,
                        manifest.sha256,
                        manifest.payload["created_utc"],
                    ),
                )
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if rows:
                if rows[0][1] != "BUNDLE_VERIFIED" or json.loads(rows[0][2]) != payload:
                    raise ExperimentRegistryError(
                        "Experiment ID already has a different verified analytics bundle receipt."
                    )
                connection.commit()
                return {
                    "status": "ALREADY_REGISTERED",
                    "experiment_id": manifest.experiment_id,
                    "manifest_sha256": manifest.sha256,
                    "bundle_sha256": payload["bundle_sha256"],
                    "bundle_event_sha256": rows[0][3],
                    "validation_report_sha256": payload["validation_report_sha256"],
                }
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 1,
                "event_type": "BUNDLE_VERIFIED",
                "payload": payload,
                "created_utc": created,
                "previous_event_sha256": GENESIS_HASH,
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id,
                    1,
                    "BUNDLE_VERIFIED",
                    canonical_json(payload),
                    created,
                    GENESIS_HASH,
                    digest,
                ),
            )
            connection.commit()
        return {
            "status": "REGISTERED",
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": payload["bundle_sha256"],
            "bundle_event_sha256": digest,
            "validation_report_sha256": payload["validation_report_sha256"],
        }

    def start_analytics_verified_run(
        self,
        manifest: ExperimentManifest,
        *,
        task_id: str,
        manifest_path: str | Path,
        bundle_path: str | Path,
        dataset_record_path: str | Path,
        evidence_path: str | Path,
        analytics_manifest_path: str | Path,
        source_manifest_path: str | Path,
        split_manifest_path: str | Path,
        protocol_snapshot_path: str | Path,
        repository_root: str | Path = ".",
        run_id: str,
        runner: str = "oncoprecision-analytics-supervisor",
        host_class: str = "local-operator",
        input_snapshot_sha256: str | None = None,
        executor_id: str | None = None,
        executor_key_id: str | None = None,
        trust_store_sha256: str | None = None,
        provenance_nonce: str | None = None,
    ) -> dict[str, Any]:
        """Start an analytics run using the canonical immutable RUN_STARTED event."""
        manifest.validate()
        from oncoprecision.experiments.execution import (
            ExperimentResultError,
            build_execution_context,
        )
        from oncoprecision.experiments.analytics_bundle import (
            AnalyticsExperimentBundleError,
            validate_analytics_experiment,
        )
        try:
            validation = validate_analytics_experiment(
                task_id=task_id,
                manifest_path=manifest_path,
                bundle_path=bundle_path,
                dataset_record_path=dataset_record_path,
                evidence_path=evidence_path,
                analytics_manifest_path=analytics_manifest_path,
                source_manifest_path=source_manifest_path,
                split_manifest_path=split_manifest_path,
                protocol_snapshot_path=protocol_snapshot_path,
                repository_root=repository_root,
            )
        except (AnalyticsExperimentBundleError, OSError, ValueError, TypeError) as exc:
            raise ExperimentRegistryError(
                "Analytics experiment bundle validation failed ("
                + str(getattr(exc, "code", "ANALYTICS_BUNDLE_NOT_VALID")) + ")."
            ) from exc
        if validation.get("status") != "PASS" or validation.get("manifest_sha256") != manifest.sha256:
            raise ExperimentRegistryError("Analytics experiment bundle is no longer valid.")

        with self._connect() as connection:
            stored = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,event_sha256 "
                "FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
        if stored is None or stored[0] != manifest.sha256:
            raise ExperimentRegistryError("Verified analytics experiment manifest is not registered.")
        if len(rows) != 1 or rows[0][0] != 1 or rows[0][1] != "BUNDLE_VERIFIED":
            raise ExperimentRegistryError(
                "A fresh analytics run requires exactly one verified bundle receipt and no prior run."
            )
        bundle_receipt = json.loads(rows[0][2])
        if (
            validation.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
            or validation.get("validation_report_sha256") != bundle_receipt.get("validation_report_sha256")
            or validation.get("artifact_records") != bundle_receipt.get("artifact_records")
        ):
            raise ExperimentRegistryError("Analytics bundle/source receipt changed after registration.")

        started = datetime.now(timezone.utc).isoformat()
        try:
            execution_payload = build_execution_context(
                manifest,
                bundle_sha256=bundle_receipt["bundle_sha256"],
                run_id=run_id,
                runner=runner,
                host_class=host_class,
                started_utc=started,
                input_snapshot_sha256=input_snapshot_sha256,
                executor_id=executor_id,
                executor_key_id=executor_key_id,
                trust_store_sha256=trust_store_sha256,
                provenance_nonce=provenance_nonce,
            )
        except ExperimentResultError as exc:
            raise ExperimentRegistryError(str(exc)) from exc
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_manifest = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            current_rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if current_manifest is None or current_manifest[0] != manifest.sha256:
                raise ExperimentRegistryError("Analytics experiment manifest changed before run start.")
            if (
                len(current_rows) != 1
                or current_rows[0][0] != 1
                or current_rows[0][1] != "BUNDLE_VERIFIED"
                or json.loads(current_rows[0][2]) != bundle_receipt
                or execution_payload["bundle_sha256"] != bundle_receipt.get("bundle_sha256")
            ):
                raise ExperimentRegistryError("Verified analytics bundle receipt changed before run start.")
            self._validate_event_payload("RUN_STARTED", execution_payload, manifest.payload)
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 2,
                "event_type": "RUN_STARTED",
                "payload": execution_payload,
                "created_utc": started,
                "previous_event_sha256": current_rows[0][3],
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id,
                    2,
                    "RUN_STARTED",
                    canonical_json(execution_payload),
                    started,
                    current_rows[0][3],
                    digest,
                ),
            )
            connection.commit()
        return {**body, "event_sha256": digest}

    def register_remote_verified(
        self,
        manifest: ExperimentManifest,
        *,
        manifest_path: str | Path,
        bundle_path: str | Path,
        dataset_record_path: str | Path,
        audit_output_dir: str | Path,
        split_manifest_path: str | Path,
        repository_root: str | Path = ".",
    ) -> dict[str, Any]:
        """Register a remote HTTP-Range FCM bundle after source/audit validation.

        Unlike register_verified(), this does not require a local DICOM intake
        directory. It validates the remote AIME audit, accepted DatasetRecord,
        patient-only split, frozen protocol and all bundle component hashes.
        The BUNDLE_VERIFIED event retains the canonical registry schema.
        """
        manifest.validate()
        from oncoprecision.experiments.remote_bundle import (
            RemoteExperimentBundleError,
            validate_remote_fcm_experiment,
        )
        try:
            validation = validate_remote_fcm_experiment(
                manifest_path=manifest_path,
                bundle_path=bundle_path,
                dataset_record_path=dataset_record_path,
                audit_output_dir=audit_output_dir,
                split_manifest_path=split_manifest_path,
                repository_root=repository_root,
            )
        except (RemoteExperimentBundleError, OSError, ValueError, TypeError) as exc:
            raise ExperimentRegistryError(
                f"Remote experiment bundle validation failed ({getattr(exc, 'code', 'REMOTE_BUNDLE_NOT_VALID')})."
            ) from exc
        if (
            validation.get("status") != "PASS"
            or validation.get("experiment_id") != manifest.experiment_id
            or validation.get("manifest_sha256") != manifest.sha256
        ):
            raise ExperimentRegistryError("Remote experiment bundle validation failed (REMOTE_BUNDLE_NOT_VALID).")

        payload = {
            "bundle_sha256": validation.get("bundle_sha256"),
            "manifest_sha256": validation.get("manifest_sha256"),
            "validation_report_sha256": validation.get("validation_report_sha256"),
            "dataset_manifest_sha256": validation.get("dataset_manifest_sha256"),
            "intake_report_sha256": validation.get("intake_report_sha256"),
            "run_integrity_manifest_sha256": validation.get("run_integrity_manifest_sha256"),
            "split_manifest_sha256": validation.get("split_manifest_sha256"),
            "split_audit_sha256": validation.get("split_audit_sha256"),
            "artifact_records": validation.get("artifact_records"),
        }
        self._validate_event_payload("BUNDLE_VERIFIED", payload, manifest.payload)
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            if existing is not None and existing[0] != manifest.sha256:
                raise ExperimentRegistryError(
                    "experiment_id already exists with a different immutable manifest."
                )
            if existing is None:
                connection.execute(
                    "INSERT INTO experiments(experiment_id,manifest_json,manifest_sha256,created_utc) VALUES(?,?,?,?)",
                    (manifest.experiment_id, manifest.canonical, manifest.sha256, manifest.payload["created_utc"]),
                )
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if rows:
                if rows[0][1] != "BUNDLE_VERIFIED" or json.loads(rows[0][2]) != payload:
                    raise ExperimentRegistryError(
                        "Experiment ID already has a different verified remote bundle receipt."
                    )
                connection.commit()
                return {
                    "status": "ALREADY_REGISTERED",
                    "experiment_id": manifest.experiment_id,
                    "manifest_sha256": manifest.sha256,
                    "bundle_sha256": payload["bundle_sha256"],
                    "bundle_event_sha256": rows[0][3],
                    "validation_report_sha256": payload["validation_report_sha256"],
                }
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 1,
                "event_type": "BUNDLE_VERIFIED",
                "payload": payload,
                "created_utc": created,
                "previous_event_sha256": GENESIS_HASH,
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id, 1, "BUNDLE_VERIFIED", canonical_json(payload),
                    created, GENESIS_HASH, digest,
                ),
            )
            connection.commit()
        return {
            "status": "REGISTERED",
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": payload["bundle_sha256"],
            "bundle_event_sha256": digest,
            "validation_report_sha256": payload["validation_report_sha256"],
        }

    def start_remote_verified_run(
        self,
        manifest: ExperimentManifest,
        *,
        manifest_path: str | Path,
        bundle_path: str | Path,
        dataset_record_path: str | Path,
        audit_output_dir: str | Path,
        split_manifest_path: str | Path,
        repository_root: str | Path = ".",
        run_id: str,
        runner: str = "oncoprecision-remote-bcqe",
        host_class: str = "local-operator",
        input_snapshot_sha256: str | None = None,
        executor_id: str | None = None,
        executor_key_id: str | None = None,
        trust_store_sha256: str | None = None,
        provenance_nonce: str | None = None,
    ) -> dict[str, Any]:
        """Start a remote Range run using the normal append-only RUN_STARTED event."""
        manifest.validate()
        from oncoprecision.experiments.execution import (
            ExperimentResultError,
            build_execution_context,
        )
        from oncoprecision.experiments.remote_bundle import (
            RemoteExperimentBundleError,
            validate_remote_fcm_experiment,
        )
        try:
            validation = validate_remote_fcm_experiment(
                manifest_path=manifest_path,
                bundle_path=bundle_path,
                dataset_record_path=dataset_record_path,
                audit_output_dir=audit_output_dir,
                split_manifest_path=split_manifest_path,
                repository_root=repository_root,
            )
        except (RemoteExperimentBundleError, OSError, ValueError, TypeError) as exc:
            raise ExperimentRegistryError(
                f"Remote experiment bundle validation failed ({getattr(exc, 'code', 'REMOTE_BUNDLE_NOT_VALID')})."
            ) from exc
        if (
            validation.get("status") != "PASS"
            or validation.get("manifest_sha256") != manifest.sha256
        ):
            raise ExperimentRegistryError("Remote experiment bundle is no longer valid.")

        with self._connect() as connection:
            stored = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,event_sha256 "
                "FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
        if stored is None or stored[0] != manifest.sha256:
            raise ExperimentRegistryError("Verified remote experiment manifest is not registered.")
        if len(rows) != 1 or rows[0][0] != 1 or rows[0][1] != "BUNDLE_VERIFIED":
            raise ExperimentRegistryError(
                "A fresh remote run requires exactly one verified bundle receipt and no prior run."
            )
        bundle_receipt = json.loads(rows[0][2])
        if (
            validation.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
            or validation.get("validation_report_sha256") != bundle_receipt.get("validation_report_sha256")
            or validation.get("artifact_records") != bundle_receipt.get("artifact_records")
        ):
            raise ExperimentRegistryError("Remote source/bundle receipt changed after registration.")

        started = datetime.now(timezone.utc).isoformat()
        try:
            execution_payload = build_execution_context(
                manifest,
                bundle_sha256=bundle_receipt["bundle_sha256"],
                run_id=run_id,
                runner=runner,
                host_class=host_class,
                started_utc=started,
                input_snapshot_sha256=input_snapshot_sha256,
                executor_id=executor_id,
                executor_key_id=executor_key_id,
                trust_store_sha256=trust_store_sha256,
                provenance_nonce=provenance_nonce,
            )
        except ExperimentResultError as exc:
            raise ExperimentRegistryError(str(exc)) from exc
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_manifest = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            current_rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if current_manifest is None or current_manifest[0] != manifest.sha256:
                raise ExperimentRegistryError("Remote experiment manifest changed before run start.")
            if (
                len(current_rows) != 1 or current_rows[0][0] != 1
                or current_rows[0][1] != "BUNDLE_VERIFIED"
                or json.loads(current_rows[0][2]) != bundle_receipt
                or execution_payload["bundle_sha256"] != bundle_receipt.get("bundle_sha256")
            ):
                raise ExperimentRegistryError("Verified remote bundle receipt changed before run start.")
            self._validate_event_payload("RUN_STARTED", execution_payload, manifest.payload)
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 2,
                "event_type": "RUN_STARTED",
                "payload": execution_payload,
                "created_utc": started,
                "previous_event_sha256": current_rows[0][3],
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id, 2, "RUN_STARTED", canonical_json(execution_payload),
                    started, current_rows[0][3], digest,
                ),
            )
            connection.commit()
        return {**body, "event_sha256": digest}

    def start_verified_run(
        self,
        manifest: ExperimentManifest,
        *,
        manifest_path: str | Path,
        bundle_path: str | Path,
        intake_run_dir: str | Path,
        source_dir: str | Path,
        repository_root: str | Path = ".",
        run_id: str,
        runner: str,
        host_class: str,
        input_snapshot_sha256: str | None = None,
        executor_id: str | None = None,
        executor_key_id: str | None = None,
        trust_store_sha256: str | None = None,
        provenance_nonce: str | None = None,
    ) -> dict[str, Any]:
        """Revalidate the bundle and append a run identity bound to its receipt."""
        manifest.validate()
        from oncoprecision.experiments.bundle import validate_experiment_bundle
        from oncoprecision.experiments.execution import (
            ExperimentResultError,
            build_execution_context,
        )

        with self._connect() as connection:
            stored = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            rows = connection.execute(
                "SELECT event_type,payload_json FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
        if stored is None or stored[0] != manifest.sha256:
            raise ExperimentRegistryError("Verified experiment manifest is not registered.")
        if len(rows) != 1 or rows[0][0] != "BUNDLE_VERIFIED":
            raise ExperimentRegistryError("A fresh run requires exactly one verified bundle receipt and no prior run.")
        bundle_receipt = json.loads(rows[0][1])
        validation = validate_experiment_bundle(
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run_dir,
            source_dir=source_dir,
            repository_root=repository_root,
        )
        if (
            validation.get("status") != "PASS"
            or validation.get("manifest_sha256") != manifest.sha256
            or validation.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
        ):
            raise ExperimentRegistryError("Run start rejected: current bundle differs from the registered receipt.")
        started = datetime.now(timezone.utc).isoformat()
        provenance_values = (executor_id, executor_key_id, trust_store_sha256, provenance_nonce)
        if any(value is not None for value in provenance_values) and (
            input_snapshot_sha256 is None or any(value is None for value in provenance_values)
        ):
            raise ExperimentRegistryError("Execution provenance requires an immutable snapshot and a complete executor identity.")
        if input_snapshot_sha256 is not None and all(value is None for value in provenance_values):
            # E0.16 direct-library compatibility; the production CLI requires E0.17 signing.
            pass
        try:
            payload = build_execution_context(
                manifest,
                bundle_sha256=bundle_receipt["bundle_sha256"],
                run_id=run_id,
                runner=runner,
                host_class=host_class,
                started_utc=started,
                input_snapshot_sha256=input_snapshot_sha256,
                executor_id=executor_id,
                executor_key_id=executor_key_id,
                trust_store_sha256=trust_store_sha256,
                provenance_nonce=provenance_nonce,
            )
        except ExperimentResultError as exc:
            raise ExperimentRegistryError(str(exc)) from exc
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_manifest = connection.execute(
                "SELECT manifest_sha256 FROM experiments WHERE experiment_id=?",
                (manifest.experiment_id,),
            ).fetchone()
            current_rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (manifest.experiment_id,),
            ).fetchall()
            if current_manifest is None or current_manifest[0] != manifest.sha256:
                raise ExperimentRegistryError("Experiment manifest changed before run start.")
            if (
                len(current_rows) != 1
                or current_rows[0][0] != 1
                or current_rows[0][1] != "BUNDLE_VERIFIED"
                or json.loads(current_rows[0][2]) != bundle_receipt
                or payload["bundle_sha256"] != bundle_receipt.get("bundle_sha256")
            ):
                raise ExperimentRegistryError("The verified bundle receipt changed before run start.")
            self._validate_event_payload("RUN_STARTED", payload, manifest.payload)
            body = {
                "experiment_id": manifest.experiment_id,
                "sequence_number": 2,
                "event_type": "RUN_STARTED",
                "payload": payload,
                "created_utc": started,
                "previous_event_sha256": current_rows[0][3],
            }
            digest = canonical_sha256(body)
            connection.execute(
                "INSERT INTO run_events VALUES(?,?,?,?,?,?,?)",
                (
                    manifest.experiment_id, 2, "RUN_STARTED", canonical_json(payload),
                    started, current_rows[0][3], digest,
                ),
            )
            connection.commit()
        return {**body, "event_sha256": digest}

    def record_verified_results(
        self,
        experiment_id: str,
        *,
        report_path: str | Path,
        run_root: str | Path,
        trust_store_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Verify a result report and its files, then atomically append evidence and completion."""
        from oncoprecision.experiments.execution import (
            ExperimentResultError,
            validate_execution_result,
        )

        if self.verify(experiment_id)["status"] != "PASS":
            raise ExperimentRegistryError("Experiment registry must verify before result registration.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            manifest = self._load_manifest(connection, experiment_id)
            parsed = ExperimentManifest.from_dict(manifest)
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,previous_event_sha256,event_sha256 "
                "FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (experiment_id,),
            ).fetchall()
            if (
                len(rows) < 2
                or rows[0][1] != "BUNDLE_VERIFIED"
                or rows[1][1] != "RUN_STARTED"
                or any(row[1] in {"RESULTS_RECORDED", *_TERMINAL_EVENTS} for row in rows[2:])
            ):
                raise ExperimentRegistryError("A single active verified run is required before recording results.")
            bundle_receipt = json.loads(rows[0][2])
            start_receipt = json.loads(rows[1][2])
            if "run_id" not in start_receipt:
                raise ExperimentRegistryError("Run was not started through start_verified_run().")
            try:
                if "input_snapshot_sha256" in start_receipt:
                    from oncoprecision.experiments.input_snapshot import verify_input_snapshot

                    verify_input_snapshot(
                        Path(run_root) / "input-snapshot",
                        expected_sha256=start_receipt["input_snapshot_sha256"],
                    )
                validation = validate_execution_result(
                    report_path,
                    run_root=run_root,
                    manifest=parsed,
                    bundle_receipt=bundle_receipt,
                    start_receipt=start_receipt,
                )
                provenance_validation = None
                if "executor_id" in start_receipt:
                    if trust_store_path is None:
                        raise ExperimentRegistryError("A current executor trust store is required to verify the run attestation.")
                    from oncoprecision.experiments.provenance import verify_execution_attestation

                    report_raw = Path(report_path).read_bytes()
                    if hashlib.sha256(report_raw).hexdigest() != validation["result_report_sha256"]:
                        raise ExperimentRegistryError("Result report changed during provenance verification.")
                    report_payload = json.loads(report_raw.decode("utf-8"))
                    provenance_validation = verify_execution_attestation(
                        attestation_path=Path(run_root) / "execution-attestation.json",
                        trust_store_path=trust_store_path,
                        run_root=run_root,
                        report=report_payload,
                        manifest=parsed,
                        bundle_receipt=bundle_receipt,
                        start_receipt=start_receipt,
                        start_event_sha256=rows[1][5],
                    )
            except (ExperimentResultError, ValueError, OSError) as exc:
                raise ExperimentRegistryError(str(exc)) from exc
            if validation.get("status") != "PASS":
                raise ExperimentRegistryError("Execution result validation did not pass.")
            previous_ids = {
                item.get("artifact_id")
                for item in bundle_receipt.get("artifact_records", [])
                if isinstance(item, dict)
            }
            previous_ids.update(
                json.loads(row[2]).get("artifact_id")
                for row in rows if row[1] == "ARTIFACT_RECORDED"
            )
            if any(item["artifact_id"] in previous_ids for item in validation["artifact_records"]):
                raise ExperimentRegistryError("Result artifact ID already exists in this run.")

            previous_hash = rows[-1][5]
            sequence = rows[-1][0] + 1
            appended: list[dict[str, Any]] = []

            def append_event(event_type: str, event_payload: dict[str, Any]) -> None:
                nonlocal previous_hash, sequence
                self._validate_event_payload(event_type, event_payload, manifest)
                created = datetime.now(timezone.utc).isoformat()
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
                appended.append({**body, "event_sha256": digest})
                previous_hash = digest
                sequence += 1

            for item in validation["artifact_records"]:
                append_event("ARTIFACT_RECORDED", item)
            result_payload = {
                "run_id": validation["run_id"],
                "result_report_sha256": validation["result_report_sha256"],
                "execution_context_sha256": validation["execution_context_sha256"],
                "result_status": validation["result_status"],
                "endpoint_result_count": validation["endpoint_result_count"],
                "endpoint_ids": validation["endpoint_ids"],
                "primary_endpoint_id": validation["primary_endpoint_id"],
                "artifact_count": validation["artifact_count"],
                "artifact_ids": [item["artifact_id"] for item in validation["artifact_records"]],
                "artifact_set_sha256": validation["artifact_set_sha256"],
            }
            if provenance_validation is not None:
                result_payload.update({
                    "execution_attestation_sha256": provenance_validation["attestation_sha256"],
                    "executor_id": provenance_validation["executor_id"],
                    "executor_key_id": provenance_validation["executor_key_id"],
                    "trust_store_sha256": provenance_validation["trust_store_sha256"],
                })
            append_event("RESULTS_RECORDED", result_payload)
            completion_payload = {
                "run_id": validation["run_id"],
                "result_report_sha256": validation["result_report_sha256"],
                "result_status": validation["result_status"],
                "endpoint_result_count": validation["endpoint_result_count"],
                "primary_endpoint_id": validation["primary_endpoint_id"],
                "completed_utc": validation["finished_utc"],
            }
            append_event("RUN_COMPLETED", completion_payload)
            connection.commit()
        return {
            **validation,
            "status": "RECORDED",
            "event_count": len(appended),
            "last_event_sha256": appended[-1]["event_sha256"],
        }

    def verify_result_evidence(
        self,
        experiment_id: str,
        *,
        report_path: str | Path,
        run_root: str | Path,
        trust_store_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Re-open a committed result report and re-hash its evidence files."""
        from oncoprecision.experiments.execution import (
            ExperimentResultError,
            validate_execution_result,
        )

        if self.verify(experiment_id).get("status") != "PASS":
            raise ExperimentRegistryError("Experiment registry hash chain is not valid.")
        with self._connect() as connection:
            manifest_payload = self._load_manifest(connection, experiment_id)
            manifest = ExperimentManifest.from_dict(manifest_payload)
            rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,event_sha256 FROM run_events "
                "WHERE experiment_id=? ORDER BY sequence_number",
                (experiment_id,),
            ).fetchall()
        events = [
            {
                "sequence_number": row[0],
                "event_type": row[1],
                "payload": json.loads(row[2]),
                "event_sha256": row[3],
            }
            for row in rows
        ]
        bundle_receipt = next((item["payload"] for item in events if item["event_type"] == "BUNDLE_VERIFIED"), None)
        start_receipt = next((item["payload"] for item in events if item["event_type"] == "RUN_STARTED"), None)
        result_receipt = next((item["payload"] for item in events if item["event_type"] == "RESULTS_RECORDED"), None)
        completion_receipt = next((item["payload"] for item in events if item["event_type"] == "RUN_COMPLETED"), None)
        if not all(isinstance(item, dict) for item in (
            bundle_receipt, start_receipt, result_receipt, completion_receipt
        )):
            raise ExperimentRegistryError("A completed verified result receipt is not present.")
        if "run_id" not in start_receipt:
            raise ExperimentRegistryError("Legacy RUN_STARTED events cannot verify result files.")
        try:
            if "input_snapshot_sha256" in start_receipt:
                from oncoprecision.experiments.input_snapshot import verify_input_snapshot

                verify_input_snapshot(
                    Path(run_root) / "input-snapshot",
                    expected_sha256=start_receipt["input_snapshot_sha256"],
                )
            validation = validate_execution_result(
                report_path,
                run_root=run_root,
                manifest=manifest,
                bundle_receipt=bundle_receipt,
                start_receipt=start_receipt,
            )
            provenance_validation = None
            if "executor_id" in start_receipt:
                if trust_store_path is None:
                    raise ExperimentRegistryError("A current executor trust store is required to verify the run attestation.")
                from oncoprecision.experiments.provenance import verify_execution_attestation

                report_raw = Path(report_path).read_bytes()
                if hashlib.sha256(report_raw).hexdigest() != validation["result_report_sha256"]:
                    raise ExperimentRegistryError("Result report changed during provenance verification.")
                report_payload = json.loads(report_raw.decode("utf-8"))
                start_event = next(
                    (item for item in events if item["event_type"] == "RUN_STARTED"), None
                )
                if start_event is None:
                    raise ExperimentRegistryError("Verified run start event is missing.")
                provenance_validation = verify_execution_attestation(
                    attestation_path=Path(run_root) / "execution-attestation.json",
                    trust_store_path=trust_store_path,
                    run_root=run_root,
                    report=report_payload,
                    manifest=manifest,
                    bundle_receipt=bundle_receipt,
                    start_receipt=start_receipt,
                    start_event_sha256=start_event["event_sha256"],
                )
        except (ExperimentResultError, ValueError, OSError) as exc:
            raise ExperimentRegistryError(str(exc)) from exc
        expected_result_payload = {
            "run_id": validation["run_id"],
            "result_report_sha256": validation["result_report_sha256"],
            "execution_context_sha256": validation["execution_context_sha256"],
            "result_status": validation["result_status"],
            "endpoint_result_count": validation["endpoint_result_count"],
            "endpoint_ids": validation["endpoint_ids"],
            "primary_endpoint_id": validation["primary_endpoint_id"],
            "artifact_count": validation["artifact_count"],
            "artifact_ids": [item["artifact_id"] for item in validation["artifact_records"]],
            "artifact_set_sha256": validation["artifact_set_sha256"],
        }
        if provenance_validation is not None:
            expected_result_payload.update({
                "execution_attestation_sha256": provenance_validation["attestation_sha256"],
                "executor_id": provenance_validation["executor_id"],
                "executor_key_id": provenance_validation["executor_key_id"],
                "trust_store_sha256": provenance_validation["trust_store_sha256"],
            })
        expected_completion_payload = {
            "run_id": validation["run_id"],
            "result_report_sha256": validation["result_report_sha256"],
            "result_status": validation["result_status"],
            "endpoint_result_count": validation["endpoint_result_count"],
            "primary_endpoint_id": validation["primary_endpoint_id"],
            "completed_utc": validation["finished_utc"],
        }
        if result_receipt != expected_result_payload or completion_receipt != expected_completion_payload:
            raise ExperimentRegistryError("Stored result/completion receipt differs from the current evidence files.")
        stored_artifacts = {
            item["payload"]["artifact_id"]: item["payload"]
            for item in events
            if item["event_type"] == "ARTIFACT_RECORDED"
        }
        for artifact in validation["artifact_records"]:
            if stored_artifacts.get(artifact["artifact_id"]) != artifact:
                raise ExperimentRegistryError("Stored artifact event differs from the current result artifact.")
        return {
            "status": "PASS",
            "experiment_id": experiment_id,
            "run_id": validation["run_id"],
            "result_report_sha256": validation["result_report_sha256"],
            "input_snapshot_sha256": validation.get("input_snapshot_sha256"),
            "executor_id": validation.get("executor_id"),
            "executor_key_id": validation.get("executor_key_id"),
            "trust_store_sha256": validation.get("trust_store_sha256"),
            "execution_attestation_sha256": validation.get("execution_attestation_sha256"),
            "artifact_count": validation["artifact_count"],
            "result_status": validation["result_status"],
            "evidence_files_reverified": True,
            "limitations": [
                "This verifies local report and artifact bytes against the recorded hashes; it does not authenticate the scientific truth of endpoint values or their reference labels."
            ],
        }

    def record_event(
        self,
        experiment_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if event_type == "BUNDLE_VERIFIED":
            raise ExperimentRegistryError(
                "BUNDLE_VERIFIED can only be created by register_verified() after bundle validation."
            )
        if event_type == "RESULTS_RECORDED":
            raise ExperimentRegistryError(
                "RESULTS_RECORDED can only be created by record_verified_results() after file/hash validation."
            )
        if event_type == "RUN_COMPLETED":
            raise ExperimentRegistryError(
                "RUN_COMPLETED can only be created with a verified result report through record_verified_results()."
            )
        if event_type == "RUN_STARTED" and isinstance(payload, dict) and "run_id" in payload:
            raise ExperimentRegistryError(
                "Verified RUN_STARTED can only be created by start_verified_run() after bundle revalidation."
            )
        if event_type not in _EVENT_TYPES:
            raise ExperimentRegistryError("Unsupported experiment event type.")
        event_payload = {} if payload is None else payload
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            manifest = self._load_manifest(connection, experiment_id)
            rows = connection.execute(
                "SELECT sequence_number,event_type,event_sha256 FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (experiment_id,),
            ).fetchall()
            if not rows:
                if event_type != "BUNDLE_VERIFIED":
                    raise ExperimentRegistryError(
                        "A verified BUNDLE_VERIFIED event is required before RUN_STARTED."
                    )
                previous_hash = GENESIS_HASH
            else:
                last_sequence, last_type, previous_hash = rows[-1]
                if last_type in _TERMINAL_EVENTS:
                    raise ExperimentRegistryError("A terminal run state cannot accept further events.")
                if last_type == "BUNDLE_VERIFIED" and event_type != "RUN_STARTED":
                    raise ExperimentRegistryError("A verified bundle must be followed by RUN_STARTED.")
                if event_type == "RUN_STARTED" and last_type != "BUNDLE_VERIFIED":
                    raise ExperimentRegistryError(
                        "RUN_STARTED requires the immediately preceding BUNDLE_VERIFIED receipt."
                    )
                if last_type == "RESULTS_RECORDED" and event_type != "RUN_COMPLETED":
                    raise ExperimentRegistryError("A verified result receipt must be followed by RUN_COMPLETED.")
                if event_type == "RESULTS_RECORDED":
                    raise ExperimentRegistryError("Use record_verified_results() to append a result receipt.")
                if event_type == "RUN_COMPLETED":
                    raise ExperimentRegistryError("RUN_COMPLETED requires a verified result receipt.")
                if last_sequence != len(rows):
                    raise ExperimentRegistryError("Existing event sequence is not contiguous.")
            self._validate_event_payload(event_type, event_payload, manifest)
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

    def get_active_run_context(self, experiment_id: str) -> dict[str, Any]:
        """Return immutable verified context for the one active run, without exposing file paths."""
        verification = self.verify(experiment_id)
        if verification.get("status") != "PASS":
            raise ExperimentRegistryError("EXPERIMENT_REGISTRY_NOT_VALID")
        with self._connect() as connection:
            experiment_row = connection.execute(
                "SELECT manifest_json,manifest_sha256 FROM experiments WHERE experiment_id=?",
                (experiment_id,),
            ).fetchone()
            event_rows = connection.execute(
                "SELECT sequence_number,event_type,payload_json,created_utc,event_sha256 "
                "FROM run_events WHERE experiment_id=? ORDER BY sequence_number",
                (experiment_id,),
            ).fetchall()
        if experiment_row is None:
            raise ExperimentRegistryError("UNKNOWN_EXPERIMENT_ID")
        manifest = json.loads(experiment_row[0])
        parsed = ExperimentManifest.from_dict(manifest)
        if parsed.sha256 != experiment_row[1]:
            raise ExperimentRegistryError("EXPERIMENT_MANIFEST_HASH_MISMATCH")
        if (
            len(event_rows) < 2
            or event_rows[0][0] != 1
            or event_rows[0][1] != "BUNDLE_VERIFIED"
            or event_rows[1][0] != 2
            or event_rows[1][1] != "RUN_STARTED"
            or any(row[1] in {"RESULTS_RECORDED", *_TERMINAL_EVENTS} for row in event_rows[2:])
        ):
            raise ExperimentRegistryError("EXPERIMENT_HAS_NO_ACTIVE_VERIFIED_RUN")
        bundle_receipt = json.loads(event_rows[0][2])
        start_receipt = json.loads(event_rows[1][2])
        if (
            start_receipt.get("manifest_sha256") != parsed.sha256
            or start_receipt.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
            or not isinstance(start_receipt.get("execution_context_sha256"), str)
            or not _SHA256_RE.fullmatch(start_receipt["execution_context_sha256"])
        ):
            raise ExperimentRegistryError("ACTIVE_RUN_CONTEXT_BINDING_INVALID")
        return {
            "experiment_id": experiment_id,
            "manifest": manifest,
            "manifest_sha256": parsed.sha256,
            "bundle_receipt": bundle_receipt,
            "bundle_event_sha256": event_rows[0][4],
            "start_receipt": start_receipt,
            "start_event_sha256": event_rows[1][4],
            "last_event_type": event_rows[-1][1],
            "last_event_sha256": event_rows[-1][4],
        }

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
                    valid = bool(events)
                    errors: list[str] = (
                        [] if events else ["No verified bundle receipt is present."]
                    )
                    last_type: str | None = None
                    for index, event in enumerate(events, start=1):
                        seq, event_type, payload_json, created, previous_hash, event_hash = event
                        if seq != index or previous_hash != previous:
                            valid = False
                            errors.append("Event sequence or previous-hash link is invalid.")
                            break
                        payload = json.loads(payload_json)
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
                        self._validate_event_payload(event_type, payload, manifest)
                        if event_type not in _EVENT_TYPES:
                            valid = False
                            errors.append("Unknown event type is present.")
                            break
                        if (
                            (seq == 1 and event_type != "BUNDLE_VERIFIED")
                            or (seq == 2 and event_type != "RUN_STARTED")
                            or (seq > 1 and (
                                last_type in _TERMINAL_EVENTS
                                or last_type == "BUNDLE_VERIFIED" and event_type != "RUN_STARTED"
                                or event_type == "RUN_STARTED" and last_type != "BUNDLE_VERIFIED"
                                or last_type == "RESULTS_RECORDED" and event_type != "RUN_COMPLETED"
                                or event_type == "RESULTS_RECORDED"
                                and last_type not in {"RUN_STARTED", "ARTIFACT_RECORDED", "PROTOCOL_DEVIATION"}
                                or event_type == "RUN_COMPLETED" and last_type != "RESULTS_RECORDED"
                                or event_type == "BUNDLE_VERIFIED"
                            ))
                        ):
                            valid = False
                            errors.append("Event sequence violates the run state machine.")
                            break
                        previous = event_hash
                        last_type = event_type
                    bundle_event = next(
                        (
                            json.loads(event[2])
                            for event in events
                            if event[1] == "BUNDLE_VERIFIED"
                        ),
                        None,
                    )
                    start_event = next(
                        (
                            json.loads(event[2])
                            for event in events
                            if event[1] == "RUN_STARTED"
                        ),
                        None,
                    )
                    result_event = next(
                        (
                            json.loads(event[2])
                            for event in events
                            if event[1] == "RESULTS_RECORDED"
                        ),
                        None,
                    )
                    completion_event = next(
                        (
                            json.loads(event[2])
                            for event in events
                            if event[1] == "RUN_COMPLETED"
                        ),
                        None,
                    )
                    if start_event is not None and "run_id" in start_event and (
                        bundle_event is None
                        or start_event.get("bundle_sha256") != bundle_event.get("bundle_sha256")
                        or start_event.get("manifest_sha256") != expected_manifest_hash
                    ):
                        valid = False
                        errors.append("Run start is not linked to the verified bundle and manifest.")
                    if result_event is not None and (
                        start_event is None
                        or result_event.get("run_id") != start_event.get("run_id")
                        or result_event.get("execution_context_sha256")
                        != start_event.get("execution_context_sha256")
                    ):
                        valid = False
                        errors.append("Result receipt is not linked to the verified run start.")
                    if start_event is not None and "executor_id" in start_event and result_event is not None:
                        if any(
                            result_event.get(key) != start_event.get(key)
                            for key in ("executor_id", "executor_key_id", "trust_store_sha256")
                        ):
                            valid = False
                            errors.append("Execution provenance receipt is not linked to its trusted run-start identity.")
                    if result_event is not None:
                        result_artifact_ids = result_event.get("artifact_ids", [])
                        artifact_events = [
                            json.loads(event[2])
                            for event in events
                            if event[1] == "ARTIFACT_RECORDED"
                            and json.loads(event[2]).get("artifact_id") in result_artifact_ids
                        ]
                        artifact_map = {
                            item.get("artifact_id"): item for item in artifact_events
                            if isinstance(item, dict)
                        }
                        if (
                            len(artifact_events) != len(result_artifact_ids)
                            or set(artifact_map) != set(result_artifact_ids)
                            or any(
                                sum(
                                    1 for item in artifact_events
                                    if item.get("artifact_id") == identifier
                                ) != 1
                                for identifier in result_artifact_ids
                            )
                        ):
                            valid = False
                            errors.append("Result receipt artifact inventory is not present exactly once in the event chain.")
                        if start_event is not None and "executor_id" in start_event:
                            attestation_artifact = artifact_map.get("execution-attestation")
                            trust_store_artifact = artifact_map.get("provenance-trust-store")
                            if (
                                result_event is None
                                or attestation_artifact is None
                                or trust_store_artifact is None
                                or result_event.get("execution_attestation_sha256")
                                != attestation_artifact.get("artifact_sha256")
                                or trust_store_artifact.get("artifact_sha256")
                                != start_event.get("trust_store_sha256")
                            ):
                                valid = False
                                errors.append("Execution attestation/trust policy artifacts are not bound to the recorded run identity.")
                    if completion_event is not None and (
                        result_event is None
                        or completion_event.get("run_id") != result_event.get("run_id")
                        or completion_event.get("result_report_sha256")
                        != result_event.get("result_report_sha256")
                    ):
                        valid = False
                        errors.append("Run completion is not linked to its verified result receipt.")
                    results.append({
                        "experiment_id": identifier,
                        "status": "PASS" if valid else "NOT_VALID",
                        "manifest_sha256": expected_manifest_hash,
                        "event_count": len(events),
                        "last_event_type": last_type,
                        "bundle_verified": bundle_event is not None,
                        "bundle_sha256": (
                            bundle_event.get("bundle_sha256")
                            if isinstance(bundle_event, dict) else None
                        ),
                        "run_id": start_event.get("run_id") if isinstance(start_event, dict) else None,
                        "results_recorded": result_event is not None,
                        "result_report_sha256": (
                            result_event.get("result_report_sha256")
                            if isinstance(result_event, dict) else None
                        ),
                        "result_status": result_event.get("result_status")
                        if isinstance(result_event, dict) else None,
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
