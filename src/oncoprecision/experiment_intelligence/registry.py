"""SQLite-backed immutable experiment and artifact registry."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .canonical import canonicalize_json, digest_json, sha256_bytes
from .contracts import validate_experiment_manifest, validate_schema_instance


class RegistryError(RuntimeError):
    """Base exception for registry operations."""


class RegistryConflictError(RegistryError):
    """Raised for stale revisions, duplicate identifiers, or immutable writes."""


class RegistryNotFoundError(RegistryError):
    """Raised when a requested experiment or artifact does not exist."""


class RegistryStateError(RegistryError):
    """Raised when a state transition is not allowed."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class ExperimentRegistry:
    """A local transactional registry suitable for the first research MVP.

    SQLite stores only canonical manifests and metadata. DICOMs, metadata tables,
    image arrays, checkpoints, and other artifact bytes remain in a separate
    controlled object store referenced by opaque object keys.
    """

    def __init__(self, database_path: str | Path, schema_dir: str | Path | None = None):
        self.database_path = Path(database_path).expanduser().resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.schema_dir = Path(schema_dir).resolve() if schema_dir else None
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.database_path),
            timeout=30.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS experiment_heads (
                    experiment_id TEXT PRIMARY KEY,
                    current_revision INTEGER NOT NULL CHECK (current_revision >= 1),
                    lifecycle TEXT NOT NULL CHECK (lifecycle IN ('DRAFT', 'SEALED')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    parent_experiment_id TEXT
                );

                CREATE TABLE IF NOT EXISTS experiment_revisions (
                    experiment_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision >= 1),
                    canonical_manifest BLOB NOT NULL,
                    manifest_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    PRIMARY KEY (experiment_id, revision),
                    UNIQUE (experiment_id, manifest_digest),
                    FOREIGN KEY (experiment_id)
                        REFERENCES experiment_heads(experiment_id) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS seal_records (
                    experiment_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    manifest_digest TEXT NOT NULL,
                    canonicalization TEXT NOT NULL CHECK (canonicalization = 'RFC8785'),
                    hash_algorithm TEXT NOT NULL CHECK (hash_algorithm = 'SHA-256'),
                    sealed_at TEXT NOT NULL,
                    sealed_by TEXT NOT NULL,
                    PRIMARY KEY (experiment_id, revision),
                    UNIQUE (experiment_id, manifest_digest),
                    FOREIGN KEY (experiment_id, revision)
                        REFERENCES experiment_revisions(experiment_id, revision) ON DELETE RESTRICT
                );

                CREATE TABLE IF NOT EXISTS artifact_registry (
                    artifact_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    canonical_manifest BLOB NOT NULL,
                    manifest_digest TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    integrity_state TEXT NOT NULL CHECK (integrity_state IN ('registered', 'verified')),
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (experiment_id)
                        REFERENCES experiment_heads(experiment_id) ON DELETE RESTRICT
                );

                CREATE INDEX IF NOT EXISTS idx_experiment_heads_updated
                    ON experiment_heads(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_experiment_revisions_digest
                    ON experiment_revisions(manifest_digest);

                CREATE TRIGGER IF NOT EXISTS immutable_experiment_revisions_update
                BEFORE UPDATE ON experiment_revisions
                BEGIN SELECT RAISE(ABORT, 'experiment revisions are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS immutable_experiment_revisions_delete
                BEFORE DELETE ON experiment_revisions
                BEGIN SELECT RAISE(ABORT, 'experiment revisions are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS immutable_seal_records_update
                BEFORE UPDATE ON seal_records
                BEGIN SELECT RAISE(ABORT, 'seal records are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS immutable_seal_records_delete
                BEFORE DELETE ON seal_records
                BEGIN SELECT RAISE(ABORT, 'seal records are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS immutable_artifact_registry_update
                BEFORE UPDATE ON artifact_registry
                BEGIN SELECT RAISE(ABORT, 'artifact manifests are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS immutable_artifact_registry_delete
                BEFORE DELETE ON artifact_registry
                BEGIN SELECT RAISE(ABORT, 'artifact manifests are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS sealed_experiment_lifecycle_is_final
                BEFORE UPDATE OF lifecycle ON experiment_heads
                WHEN OLD.lifecycle = 'SEALED' AND NEW.lifecycle <> 'SEALED'
                BEGIN SELECT RAISE(ABORT, 'SEALED lifecycle cannot be downgraded'); END;

                CREATE TRIGGER IF NOT EXISTS experiment_parent_lineage_is_final
                BEFORE UPDATE OF parent_experiment_id ON experiment_heads
                WHEN OLD.parent_experiment_id IS NOT NEW.parent_experiment_id
                BEGIN SELECT RAISE(ABORT, 'parent experiment lineage is immutable'); END;
                """
            )
            try:
                os.chmod(self.database_path, 0o600)
            except OSError:
                # Windows ACLs should be managed by the host; never weaken them here.
                pass
        finally:
            connection.close()

    def create_draft(self, manifest: dict[str, Any]) -> dict[str, Any]:
        candidate = json.loads(json.dumps(manifest))
        if candidate.get("lifecycle") != "DRAFT":
            raise RegistryStateError("new experiments must start in DRAFT lifecycle")
        validate_experiment_manifest(candidate, self.schema_dir)
        payload = canonicalize_json(candidate)
        digest = sha256_bytes(payload)
        now = _utc_now()
        experiment_id = candidate["experiment_id"]
        parent_id = candidate.get("parent_experiment_id")

        try:
            with self._transaction() as connection:
                if parent_id:
                    parent = connection.execute(
                        "SELECT lifecycle FROM experiment_heads WHERE experiment_id = ?",
                        (parent_id,),
                    ).fetchone()
                    if parent is None:
                        raise RegistryNotFoundError(f"parent experiment not found: {parent_id}")
                    if parent["lifecycle"] != "SEALED":
                        raise RegistryStateError("replication parent must be SEALED")

                connection.execute(
                    """
                    INSERT INTO experiment_heads
                    (experiment_id, current_revision, lifecycle, created_at, updated_at, parent_experiment_id)
                    VALUES (?, 1, 'DRAFT', ?, ?, ?)
                    """,
                    (experiment_id, now, now, parent_id),
                )
                connection.execute(
                    """
                    INSERT INTO experiment_revisions
                    (experiment_id, revision, canonical_manifest, manifest_digest, created_at, created_by)
                    VALUES (?, 1, ?, ?, ?, ?)
                    """,
                    (experiment_id, payload, digest, now, candidate["created_by"]),
                )
        except sqlite3.IntegrityError as exc:
            raise RegistryConflictError(f"experiment already exists or violates registry constraints: {experiment_id}") from exc

        return self.get_experiment(experiment_id)

    def update_draft(
        self,
        experiment_id: str,
        manifest: dict[str, Any],
        expected_revision: int,
    ) -> dict[str, Any]:
        candidate = json.loads(json.dumps(manifest))
        if candidate.get("experiment_id") != experiment_id:
            raise RegistryConflictError("manifest experiment_id cannot be changed")
        if candidate.get("lifecycle") != "DRAFT":
            raise RegistryStateError("draft update must retain DRAFT lifecycle")
        validate_experiment_manifest(candidate, self.schema_dir)
        payload = canonicalize_json(candidate)
        digest = sha256_bytes(payload)
        now = _utc_now()

        with self._transaction() as connection:
            head = connection.execute(
                "SELECT current_revision, lifecycle, parent_experiment_id "
                "FROM experiment_heads WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if head is None:
                raise RegistryNotFoundError(f"experiment not found: {experiment_id}")
            if head["lifecycle"] != "DRAFT":
                raise RegistryStateError("SEALED experiments cannot be modified")
            if head["current_revision"] != expected_revision:
                raise RegistryConflictError(
                    f"stale draft revision: expected {expected_revision}, current {head['current_revision']}"
                )

            previous = connection.execute(
                "SELECT canonical_manifest FROM experiment_revisions "
                "WHERE experiment_id = ? AND revision = ?",
                (experiment_id, expected_revision),
            ).fetchone()
            previous_manifest = json.loads(previous["canonical_manifest"])
            if previous_manifest.get("parent_experiment_id") != candidate.get("parent_experiment_id"):
                raise RegistryConflictError("parent experiment lineage cannot be changed")

            new_revision = expected_revision + 1
            connection.execute(
                """
                INSERT INTO experiment_revisions
                (experiment_id, revision, canonical_manifest, manifest_digest, created_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (experiment_id, new_revision, payload, digest, now, candidate["created_by"]),
            )
            connection.execute(
                "UPDATE experiment_heads SET current_revision = ?, updated_at = ? WHERE experiment_id = ?",
                (new_revision, now, experiment_id),
            )

        return self.get_experiment(experiment_id)

    def seal_experiment(
        self,
        experiment_id: str,
        expected_revision: int,
        sealed_by: str,
    ) -> dict[str, Any]:
        if not isinstance(sealed_by, str) or not sealed_by.strip():
            raise ValueError("sealed_by must be a non-empty actor reference")
        now = _utc_now()

        with self._transaction() as connection:
            head = connection.execute(
                "SELECT current_revision, lifecycle FROM experiment_heads WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if head is None:
                raise RegistryNotFoundError(f"experiment not found: {experiment_id}")

            if head["lifecycle"] == "SEALED":
                record = connection.execute(
                    "SELECT * FROM seal_records WHERE experiment_id = ? ORDER BY revision DESC LIMIT 1",
                    (experiment_id,),
                ).fetchone()
                if record is None:
                    raise RegistryError("SEALED experiment has no corresponding seal record")
                return dict(record)

            if head["current_revision"] != expected_revision:
                raise RegistryConflictError(
                    f"stale revision for sealing: expected {expected_revision}, current {head['current_revision']}"
                )

            current = connection.execute(
                "SELECT canonical_manifest, created_by FROM experiment_revisions "
                "WHERE experiment_id = ? AND revision = ?",
                (experiment_id, expected_revision),
            ).fetchone()
            if current is None:
                raise RegistryError("current experiment revision is missing")

            sealed_manifest = json.loads(current["canonical_manifest"])
            sealed_manifest["lifecycle"] = "SEALED"
            validate_experiment_manifest(sealed_manifest, self.schema_dir)
            payload = canonicalize_json(sealed_manifest)
            digest = sha256_bytes(payload)
            sealed_revision = expected_revision + 1

            connection.execute(
                """
                INSERT INTO experiment_revisions
                (experiment_id, revision, canonical_manifest, manifest_digest, created_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (experiment_id, sealed_revision, payload, digest, now, current["created_by"]),
            )
            connection.execute(
                """
                INSERT INTO seal_records
                (experiment_id, revision, manifest_digest, canonicalization, hash_algorithm, sealed_at, sealed_by)
                VALUES (?, ?, ?, 'RFC8785', 'SHA-256', ?, ?)
                """,
                (experiment_id, sealed_revision, digest, now, sealed_by),
            )
            connection.execute(
                """
                UPDATE experiment_heads
                SET current_revision = ?, lifecycle = 'SEALED', updated_at = ?
                WHERE experiment_id = ?
                """,
                (sealed_revision, now, experiment_id),
            )

        return self.get_seal_record(experiment_id)

    def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT h.experiment_id, h.current_revision, h.lifecycle, h.created_at, h.updated_at,
                       h.parent_experiment_id, r.canonical_manifest, r.manifest_digest, r.created_by
                FROM experiment_heads AS h
                JOIN experiment_revisions AS r
                  ON r.experiment_id = h.experiment_id AND r.revision = h.current_revision
                WHERE h.experiment_id = ?
                """,
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise RegistryNotFoundError(f"experiment not found: {experiment_id}")
            manifest = json.loads(row["canonical_manifest"])
            seal = connection.execute(
                "SELECT * FROM seal_records WHERE experiment_id = ? AND revision = ?",
                (experiment_id, row["current_revision"]),
            ).fetchone()
            return {
                "experiment_id": row["experiment_id"],
                "revision": row["current_revision"],
                "lifecycle": row["lifecycle"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "parent_experiment_id": row["parent_experiment_id"],
                "created_by": row["created_by"],
                "manifest_digest": row["manifest_digest"],
                "manifest": manifest,
                "seal_record": dict(seal) if seal is not None else None,
            }
        finally:
            connection.close()

    def get_revision(self, experiment_id: str, revision: int) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT canonical_manifest, manifest_digest, created_at, created_by
                FROM experiment_revisions WHERE experiment_id = ? AND revision = ?
                """,
                (experiment_id, revision),
            ).fetchone()
            if row is None:
                raise RegistryNotFoundError(f"revision {revision} not found for experiment {experiment_id}")
            return {
                "experiment_id": experiment_id,
                "revision": revision,
                "manifest": json.loads(row["canonical_manifest"]),
                "manifest_digest": row["manifest_digest"],
                "created_at": row["created_at"],
                "created_by": row["created_by"],
            }
        finally:
            connection.close()

    def get_seal_record(self, experiment_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM seal_records WHERE experiment_id = ? ORDER BY revision DESC LIMIT 1",
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise RegistryNotFoundError(f"seal record not found for experiment {experiment_id}")
            return dict(row)
        finally:
            connection.close()

    def list_experiments(self, lifecycle: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if lifecycle not in (None, "DRAFT", "SEALED"):
            raise ValueError("lifecycle must be DRAFT, SEALED, or None")
        connection = self._connect()
        try:
            if lifecycle is None:
                rows = connection.execute(
                    "SELECT experiment_id, current_revision, lifecycle, created_at, updated_at "
                    "FROM experiment_heads ORDER BY updated_at DESC, experiment_id LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT experiment_id, current_revision, lifecycle, created_at, updated_at "
                    "FROM experiment_heads WHERE lifecycle = ? "
                    "ORDER BY updated_at DESC, experiment_id LIMIT ?",
                    (lifecycle, limit),
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def register_artifact(
        self,
        manifest: dict[str, Any],
        content: bytes | None = None,
    ) -> dict[str, Any]:
        candidate = json.loads(json.dumps(manifest))
        validate_schema_instance(candidate, "artifact-manifest.schema.json", self.schema_dir)

        content_digest = candidate["digest"]["value"]
        state = candidate["integrity_state"]
        if content is None:
            if state != "registered":
                raise RegistryStateError("artifact without supplied bytes must use integrity_state='registered'")
        else:
            if not isinstance(content, bytes):
                raise TypeError("artifact content must be bytes")
            computed = sha256_bytes(content)
            if computed != content_digest:
                raise RegistryConflictError("artifact content SHA-256 does not match its manifest")
            if len(content) != candidate["size_bytes"]:
                raise RegistryConflictError("artifact byte length does not match size_bytes")
            if state != "verified":
                raise RegistryStateError("artifact with verified bytes must use integrity_state='verified'")

        payload = canonicalize_json(candidate)
        manifest_digest = sha256_bytes(payload)
        now = _utc_now()
        artifact_id = candidate["artifact_id"]

        with self._transaction() as connection:
            experiment = connection.execute(
                "SELECT 1 FROM experiment_heads WHERE experiment_id = ?",
                (candidate["provenance"]["experiment_id"],),
            ).fetchone()
            if experiment is None:
                raise RegistryNotFoundError(
                    f"artifact provenance experiment not found: {candidate['provenance']['experiment_id']}"
                )
            existing = connection.execute(
                "SELECT canonical_manifest, manifest_digest FROM artifact_registry WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            if existing is not None:
                if existing["manifest_digest"] == manifest_digest:
                    return json.loads(existing["canonical_manifest"])
                raise RegistryConflictError(f"artifact_id is immutable and already registered: {artifact_id}")

            connection.execute(
                """
                INSERT INTO artifact_registry
                (artifact_id, experiment_id, canonical_manifest, manifest_digest, content_digest, integrity_state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (artifact_id, candidate["provenance"]["experiment_id"], payload, manifest_digest, content_digest, state, now),
            )

        return candidate

    def get_artifact(self, artifact_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT canonical_manifest FROM artifact_registry WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            if row is None:
                raise RegistryNotFoundError(f"artifact not found: {artifact_id}")
            return json.loads(row["canonical_manifest"])
        finally:
            connection.close()
