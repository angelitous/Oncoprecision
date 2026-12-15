"""Durable, content-addressed experiment artifacts and checkpoint rehydration.

The archive stores immutable bytes outside the repository and a small SQLite index
that binds each object to one experiment/run, artifact kind and retention class.
It is a local reference adapter, not a distributed production object store.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Mapping

from oncoprecision.storage.local import LocalContentAddressedObjectStore, ObjectStoreError
from oncoprecision.storage.ports import ObjectReference

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_RETENTION = {
    "REGENERABLE_INTERMEDIATE": 0,
    "REUSABLE_FEATURE": 1,
    "DURABLE": 2,
    "SELECTED_CHECKPOINT": 3,
}
_METADATA_KEYS = {
    "pathway_id",
    "pathway_version",
    "source_sha256",
    "transform_sha256",
    "model_sha256",
    "model_version",
    "config_sha256",
    "checkpoint_role",
    "geometry_sha256",
    "split_manifest_sha256",
    "protocol_sha256",
    "stage",
    "epoch",
    "selection_metric",
    "selection_direction",
    "selection_reason",
}


class ArtifactArchiveError(ValueError):
    """An artifact reference, retention or restoration invariant failed."""


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    experiment_id: str
    run_id: str
    artifact_kind: str
    retention_class: str
    object_reference: ObjectReference
    metadata: Mapping[str, Any]
    created_utc: str


@dataclass(frozen=True)
class ArtifactArchiveStats:
    artifact_count: int
    unique_object_count: int
    unique_object_bytes: int
    durable_artifact_count: int
    reusable_feature_count: int
    selected_checkpoint_count: int


def _external_path(path: str | Path, code: str) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink():
        raise ArtifactArchiveError(f"{code}_SYMLINK_REJECTED")
    if any(parent.is_symlink() for parent in candidate.parents):
        raise ArtifactArchiveError(f"{code}_PARENT_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    repository_root = Path(__file__).resolve().parents[3]
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        return resolved
    raise ArtifactArchiveError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ArtifactArchiveError("ARTIFACT_METADATA_NOT_CANONICAL_JSON") from exc


class LocalArtifactArchive:
    """Local immutable archive for result artifacts, reusable features and checkpoints."""

    def __init__(
        self,
        *,
        object_root: str | Path,
        catalog_path: str | Path,
    ) -> None:
        self.object_store = LocalContentAddressedObjectStore(object_root)
        self.catalog_path = _external_path(catalog_path, "ARTIFACT_CATALOG_PATH")
        if self.catalog_path == self.object_store.root:
            raise ArtifactArchiveError("ARTIFACT_CATALOG_OBJECT_ROOT_COLLISION")
        try:
            self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize()
        except OSError as exc:
            raise ArtifactArchiveError("ARTIFACT_CATALOG_INITIALIZATION_FAILED") from exc

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.catalog_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        if self.catalog_path.is_symlink():
            raise ArtifactArchiveError("ARTIFACT_CATALOG_SYMLINK_REJECTED")
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    artifact_kind TEXT NOT NULL,
                    retention_class TEXT NOT NULL CHECK (
                        retention_class IN (
                            'REGENERABLE_INTERMEDIATE',
                            'REUSABLE_FEATURE',
                            'DURABLE',
                            'SELECTED_CHECKPOINT'
                        )
                    ),
                    object_id TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    byte_size INTEGER NOT NULL CHECK(byte_size >= 0),
                    media_type TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    UNIQUE(experiment_id, run_id, artifact_kind, sha256)
                );
                CREATE INDEX IF NOT EXISTS idx_artifacts_run
                    ON artifacts(experiment_id, run_id);
                CREATE INDEX IF NOT EXISTS idx_artifacts_sha256
                    ON artifacts(sha256);
                CREATE INDEX IF NOT EXISTS idx_artifacts_retention
                    ON artifacts(retention_class);
                """
            )

    @staticmethod
    def _validate_context(
        experiment_id: str,
        run_id: str,
        artifact_kind: str,
        retention_class: str,
    ) -> None:
        if not isinstance(experiment_id, str) or not _SLUG.fullmatch(experiment_id):
            raise ArtifactArchiveError("ARTIFACT_EXPERIMENT_ID_INVALID")
        if not isinstance(run_id, str) or not _SLUG.fullmatch(run_id):
            raise ArtifactArchiveError("ARTIFACT_RUN_ID_INVALID")
        if not isinstance(artifact_kind, str) or not _SLUG.fullmatch(artifact_kind):
            raise ArtifactArchiveError("ARTIFACT_KIND_INVALID")
        if retention_class not in _RETENTION:
            raise ArtifactArchiveError("ARTIFACT_RETENTION_CLASS_INVALID")
        if retention_class == "SELECTED_CHECKPOINT" and artifact_kind != "MODEL_CHECKPOINT":
            raise ArtifactArchiveError("SELECTED_RETENTION_REQUIRES_MODEL_CHECKPOINT")

    @staticmethod
    def _validate_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
        if metadata is None:
            return {}
        if not isinstance(metadata, Mapping):
            raise ArtifactArchiveError("ARTIFACT_METADATA_INVALID")
        value = dict(metadata)
        if set(value) - _METADATA_KEYS:
            raise ArtifactArchiveError("ARTIFACT_METADATA_FIELD_NOT_ALLOWED")
        for key, item in value.items():
            if isinstance(item, str):
                if not item or len(item) > 256 or any(char in item for char in ("/", "\\", "\x00")):
                    raise ArtifactArchiveError("ARTIFACT_METADATA_VALUE_INVALID")
                if key.endswith("_sha256") and not _SHA256.fullmatch(item):
                    raise ArtifactArchiveError("ARTIFACT_METADATA_HASH_INVALID")
            elif isinstance(item, (int, float, bool)):
                if isinstance(item, float) and not (item == item and abs(item) != float("inf")):
                    raise ArtifactArchiveError("ARTIFACT_METADATA_VALUE_INVALID")
            else:
                raise ArtifactArchiveError("ARTIFACT_METADATA_VALUE_INVALID")
        _canonical_json(value)
        return value

    @staticmethod
    def _artifact_id(
        experiment_id: str,
        run_id: str,
        artifact_kind: str,
        digest: str,
    ) -> str:
        material = "\x00".join((experiment_id, run_id, artifact_kind, digest)).encode("utf-8")
        return "artifact-sha256:" + hashlib.sha256(material).hexdigest()

    def _promote_retention(
        self,
        connection: sqlite3.Connection,
        artifact_id: str,
        retention_class: str,
    ) -> None:
        row = connection.execute(
            "SELECT retention_class FROM artifacts WHERE artifact_id=?",
            (artifact_id,),
        ).fetchone()
        if row is None:
            return
        current = str(row["retention_class"])
        if _RETENTION[retention_class] > _RETENTION[current]:
            connection.execute(
                "UPDATE artifacts SET retention_class=? WHERE artifact_id=?",
                (retention_class, artifact_id),
            )

    def _record(
        self,
        row: sqlite3.Row,
    ) -> ArtifactRecord:
        try:
            metadata = json.loads(str(row["metadata_json"]))
            reference = ObjectReference(
                object_id=str(row["object_id"]),
                sha256=str(row["sha256"]),
                byte_size=int(row["byte_size"]),
                media_type=str(row["media_type"]),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ArtifactArchiveError("ARTIFACT_CATALOG_RECORD_INVALID") from exc
        return ArtifactRecord(
            artifact_id=str(row["artifact_id"]),
            experiment_id=str(row["experiment_id"]),
            run_id=str(row["run_id"]),
            artifact_kind=str(row["artifact_kind"]),
            retention_class=str(row["retention_class"]),
            object_reference=reference,
            metadata=metadata,
            created_utc=str(row["created_utc"]),
        )

    def _put_reference(
        self,
        reference: ObjectReference,
        *,
        experiment_id: str,
        run_id: str,
        artifact_kind: str,
        retention_class: str,
        metadata: Mapping[str, Any] | None,
    ) -> ArtifactRecord:
        self._validate_context(experiment_id, run_id, artifact_kind, retention_class)
        safe_metadata = self._validate_metadata(metadata)
        if retention_class == "REUSABLE_FEATURE":
            required_feature = {
                "source_sha256",
                "pathway_id",
                "pathway_version",
                "transform_sha256",
                "config_sha256",
            }
            if required_feature - set(safe_metadata):
                raise ArtifactArchiveError("REUSABLE_FEATURE_PROVENANCE_REQUIRED")
        if retention_class == "SELECTED_CHECKPOINT":
            required_selection = {
                "model_version",
                "checkpoint_role",
                "selection_reason",
                "epoch",
                "selection_metric",
                "selection_direction",
                "config_sha256",
                "protocol_sha256",
                "split_manifest_sha256",
            }
            if required_selection - set(safe_metadata):
                raise ArtifactArchiveError("CHECKPOINT_SELECTION_EVIDENCE_REQUIRED")
            if (
                not isinstance(safe_metadata.get("checkpoint_role"), str)
                or not safe_metadata["checkpoint_role"].strip()
                or not isinstance(safe_metadata.get("selection_reason"), str)
                or not safe_metadata["selection_reason"].strip()
                or not isinstance(safe_metadata.get("epoch"), int)
                or isinstance(safe_metadata.get("epoch"), bool)
                or safe_metadata["epoch"] < 0
                or not isinstance(safe_metadata.get("selection_metric"), (int, float))
                or isinstance(safe_metadata.get("selection_metric"), bool)
                or safe_metadata["selection_direction"] not in {"MAXIMIZE", "MINIMIZE"}
            ):
                raise ArtifactArchiveError("CHECKPOINT_SELECTION_EVIDENCE_REQUIRED")
        artifact_id = self._artifact_id(
            experiment_id,
            run_id,
            artifact_kind,
            reference.sha256,
        )
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO artifacts(
                        artifact_id,experiment_id,run_id,artifact_kind,retention_class,
                        object_id,sha256,byte_size,media_type,metadata_json,created_utc
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        artifact_id,
                        experiment_id,
                        run_id,
                        artifact_kind,
                        retention_class,
                        reference.object_id,
                        reference.sha256,
                        reference.byte_size,
                        reference.media_type,
                        _canonical_json(safe_metadata),
                        created,
                    ),
                )
            else:
                if (
                    existing["experiment_id"] != experiment_id
                    or existing["run_id"] != run_id
                    or existing["artifact_kind"] != artifact_kind
                    or existing["sha256"] != reference.sha256
                    or int(existing["byte_size"]) != reference.byte_size
                    or existing["media_type"] != reference.media_type
                ):
                    raise ArtifactArchiveError("ARTIFACT_IMMUTABLE_REFERENCE_CONFLICT")
                self._promote_retention(connection, artifact_id, retention_class)
                previous_metadata = json.loads(str(existing["metadata_json"]))
                if previous_metadata != safe_metadata and safe_metadata:
                    raise ArtifactArchiveError("ARTIFACT_METADATA_IMMUTABLE_CONFLICT")
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
            if row is None:
                raise ArtifactArchiveError("ARTIFACT_RECORD_NOT_PERSISTED")
            return self._record(row)

    def put_bytes(
        self,
        payload: bytes,
        *,
        experiment_id: str,
        run_id: str,
        artifact_kind: str,
        media_type: str,
        retention_class: str = "DURABLE",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        self._validate_context(experiment_id, run_id, artifact_kind, retention_class)
        safe_metadata = self._validate_metadata(metadata)
        try:
            reference = self.object_store.put_bytes(payload, media_type)
        except ObjectStoreError as exc:
            raise ArtifactArchiveError(str(exc)) from exc
        return self._put_reference(
            reference,
            experiment_id=experiment_id,
            run_id=run_id,
            artifact_kind=artifact_kind,
            retention_class=retention_class,
            metadata=safe_metadata,
        )

    def put_file(
        self,
        source_path: str | Path,
        *,
        experiment_id: str,
        run_id: str,
        artifact_kind: str,
        media_type: str,
        retention_class: str = "DURABLE",
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        self._validate_context(experiment_id, run_id, artifact_kind, retention_class)
        safe_metadata = self._validate_metadata(metadata)
        if retention_class == "REUSABLE_FEATURE":
            required_feature = {
                "source_sha256",
                "pathway_id",
                "pathway_version",
                "transform_sha256",
                "config_sha256",
            }
            if required_feature - set(safe_metadata):
                raise ArtifactArchiveError("REUSABLE_FEATURE_PROVENANCE_REQUIRED")
        try:
            reference = self.object_store.put_file(source_path, media_type)
        except ObjectStoreError as exc:
            raise ArtifactArchiveError(str(exc)) from exc
        return self._put_reference(
            reference,
            experiment_id=experiment_id,
            run_id=run_id,
            artifact_kind=artifact_kind,
            retention_class=retention_class,
            metadata=safe_metadata,
        )

    def put_checkpoint(
        self,
        source_path: str | Path,
        *,
        experiment_id: str,
        run_id: str,
        model_version: str,
        selected: bool = True,
        metadata: Mapping[str, Any] | None = None,
    ) -> ArtifactRecord:
        safe = dict(metadata or {})
        safe["model_version"] = model_version
        if selected:
            required_selection = {
                "checkpoint_role",
                "selection_reason",
                "epoch",
                "selection_metric",
                "selection_direction",
                "config_sha256",
                "protocol_sha256",
                "split_manifest_sha256",
            }
            if required_selection - set(safe):
                raise ArtifactArchiveError("CHECKPOINT_SELECTION_EVIDENCE_REQUIRED")
            if (
                not isinstance(safe.get("checkpoint_role"), str)
                or not safe["checkpoint_role"].strip()
                or not isinstance(safe.get("selection_reason"), str)
                or not safe["selection_reason"].strip()
                or not isinstance(safe.get("epoch"), int)
                or isinstance(safe.get("epoch"), bool)
                or safe["epoch"] < 0
                or not isinstance(safe.get("selection_metric"), (int, float))
                or isinstance(safe.get("selection_metric"), bool)
                or not isinstance(safe.get("selection_direction"), str)
                or safe["selection_direction"] not in {"MAXIMIZE", "MINIMIZE"}
            ):
                raise ArtifactArchiveError("CHECKPOINT_SELECTION_EVIDENCE_REQUIRED")
        return self.put_file(
            source_path,
            experiment_id=experiment_id,
            run_id=run_id,
            artifact_kind="MODEL_CHECKPOINT",
            media_type="application/octet-stream",
            retention_class="SELECTED_CHECKPOINT" if selected else "DURABLE",
            metadata=safe,
        )

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        if not isinstance(artifact_id, str) or not artifact_id.startswith("artifact-sha256:"):
            raise ArtifactArchiveError("ARTIFACT_ID_INVALID")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise ArtifactArchiveError("ARTIFACT_NOT_FOUND")
        return self._record(row)

    def restore_artifact(
        self,
        artifact_id: str,
        destination: str | Path,
        *,
        expected_experiment_id: str | None = None,
        expected_run_id: str | None = None,
    ) -> ArtifactRecord:
        record = self.get_artifact(artifact_id)
        if (
            expected_experiment_id is not None
            and record.experiment_id != expected_experiment_id
        ):
            raise ArtifactArchiveError("ARTIFACT_EXPERIMENT_BINDING_MISMATCH")
        if expected_run_id is not None and record.run_id != expected_run_id:
            raise ArtifactArchiveError("ARTIFACT_RUN_BINDING_MISMATCH")
        try:
            self.object_store.get_to_file(record.object_reference, destination)
        except ObjectStoreError as exc:
            raise ArtifactArchiveError(str(exc)) from exc
        return record

    def stats(self) -> ArtifactArchiveStats:
        with self._connect() as connection:
            artifact_count = int(connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0])
            totals = connection.execute(
                """
                SELECT COUNT(*), COUNT(DISTINCT sha256),
                       COALESCE(SUM(byte_size),0)
                FROM (
                    SELECT sha256, MAX(byte_size) AS byte_size
                    FROM artifacts GROUP BY sha256
                )
                """
            ).fetchone()
            kinds = connection.execute(
                """
                SELECT retention_class, COUNT(*) AS count
                FROM artifacts GROUP BY retention_class
                """
            ).fetchall()
        by_class = {str(row["retention_class"]): int(row["count"]) for row in kinds}
        return ArtifactArchiveStats(
            artifact_count=artifact_count,
            unique_object_count=int(totals[1]),
            unique_object_bytes=int(totals[2]),
            durable_artifact_count=by_class.get("DURABLE", 0),
            reusable_feature_count=by_class.get("REUSABLE_FEATURE", 0),
            selected_checkpoint_count=by_class.get("SELECTED_CHECKPOINT", 0),
        )
