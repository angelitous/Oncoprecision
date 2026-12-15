"""On-demand remote image retrieval with a persistent metadata catalog and bounded cache.

The registry stores references and provenance, never DICOM pixel bytes. Remote retrieval
is explicit, access-gated, checksum-verified by PhysioNet, and processed under a cache
lease so an active worker cannot have its input evicted.
"""
from __future__ import annotations

import csv
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from typing import Any, Callable, Iterator, Mapping
import uuid

from oncoprecision.governance.contracts import DatasetRecord

DATASET_ID = "vindr-mammo"
DATASET_VERSION = "1.0.0"
DUA_VERSION = "1.5.0"
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BREAST_COLUMNS = {
    "image_id", "study_id", "series_id", "laterality", "view_position",
    "height", "width", "breast_birads", "breast_density", "split",
}
FINDING_COLUMNS = {
    "image_id", "study_id", "series_id", "laterality", "breast_birads",
    "finding_categories", "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
}
DUA_FIELDS = {
    "schema_version", "dataset_id", "dataset_version", "access_verified",
    "dua_version", "dua_evidence_reference", "credential_evidence_reference",
    "verified_on", "verified_by_role",
}


class StreamingAssetError(ValueError):
    """Raised when an asset, access, cache or provenance invariant fails."""


@dataclass(frozen=True)
class ImageAsset:
    asset_id: str
    dataset_id: str
    dataset_version: str
    study_id: str
    image_id: str
    remote_path: str
    source_split: str
    laterality: str
    view_position: str
    breast_birads: str
    breast_density: str
    annotations: Mapping[str, Any]
    source_sha256: str | None


@dataclass(frozen=True)
class CacheStats:
    used_bytes: int
    max_bytes: int
    object_count: int
    asset_count: int
    active_leases: int
    cache_hits: int = 0
    cache_misses: int = 0
    bytes_downloaded: int = 0
    bytes_evicted: int = 0
    eviction_count: int = 0

    @property
    def utilization(self) -> float:
        return self.used_bytes / self.max_bytes if self.max_bytes else 0.0


@dataclass(frozen=True)
class ProcessedAsset:
    asset_id: str
    experiment_run_id: str
    input_sha256: str
    output_sha256: str
    result_reference: str
    result: Mapping[str, Any]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise StreamingAssetError("RESULT_NOT_CANONICAL_JSON") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _require_external_path(path: Path, code: str) -> Path:
    candidate = path.expanduser()
    if candidate.is_symlink():
        raise StreamingAssetError(f"{code}_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(_repository_root())
    except ValueError:
        return resolved
    raise StreamingAssetError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")


def _read_json_object(path: str | Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StreamingAssetError(code) from exc
    if not isinstance(value, dict):
        raise StreamingAssetError(code)
    return value


def validate_vindr_authorization(
    dataset_record_path: str | Path,
    dua_attestation_path: str | Path,
) -> dict[str, str]:
    """Fail closed unless local AIME admission and the exact PhysioNet DUA are recorded."""
    try:
        record = DatasetRecord.from_dict(
            _read_json_object(dataset_record_path, "DATASET_GOVERNANCE_RECORD_INVALID")
        )
    except (TypeError, ValueError) as exc:
        raise StreamingAssetError("DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if record.dataset_id != DATASET_ID or record.version != DATASET_VERSION:
        raise StreamingAssetError("DATASET_GOVERNANCE_DATASET_VERSION_MISMATCH")
    if record.admission_status.value != "ACCEPTED":
        raise StreamingAssetError("DATASET_AIME_ADMISSION_NOT_ACCEPTED")

    dua = _read_json_object(dua_attestation_path, "DUA_ATTESTATION_INVALID")
    if set(dua) != DUA_FIELDS:
        raise StreamingAssetError("DUA_ATTESTATION_SCHEMA_INVALID")
    if (
        dua.get("schema_version") != "1.0"
        or dua.get("dataset_id") != DATASET_ID
        or dua.get("dataset_version") != DATASET_VERSION
        or dua.get("dua_version") != DUA_VERSION
        or dua.get("access_verified") is not True
    ):
        raise StreamingAssetError("DUA_OR_ACCESS_ATTESTATION_NOT_VERIFIED")
    for key in ("dua_evidence_reference", "credential_evidence_reference", "verified_by_role"):
        if not isinstance(dua.get(key), str) or not dua[key].strip():
            raise StreamingAssetError("DUA_ATTESTATION_EVIDENCE_MISSING")
    try:
        date.fromisoformat(str(dua.get("verified_on", "")))
    except ValueError as exc:
        raise StreamingAssetError("DUA_ATTESTATION_DATE_INVALID") from exc
    return {
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "dua_version": DUA_VERSION,
        "dataset_record_admission": "ACCEPTED",
        "access_attestation": "RECORDED",
    }


class SQLiteAssetRegistry:
    """Persistent pointer/annotation catalog. No DICOM bytes or credentials are stored."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = _require_external_path(Path(database_path), "ASSET_REGISTRY_PATH")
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
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS assets (
                    asset_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    dataset_version TEXT NOT NULL,
                    study_id TEXT NOT NULL,
                    image_id TEXT NOT NULL,
                    remote_path TEXT NOT NULL,
                    source_split TEXT NOT NULL CHECK(source_split IN ('training','test')),
                    laterality TEXT NOT NULL CHECK(laterality IN ('L','R')),
                    view_position TEXT NOT NULL CHECK(view_position IN ('CC','MLO')),
                    breast_birads TEXT NOT NULL,
                    breast_density TEXT NOT NULL,
                    annotations_json TEXT NOT NULL,
                    source_sha256 TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(dataset_id, dataset_version, study_id, image_id)
                );
                CREATE TABLE IF NOT EXISTS processing_uses (
                    use_id TEXT PRIMARY KEY,
                    asset_id TEXT NOT NULL REFERENCES assets(asset_id),
                    experiment_run_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    input_sha256 TEXT NOT NULL,
                    output_sha256 TEXT NOT NULL,
                    result_reference TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    UNIQUE(asset_id, experiment_run_id, stage)
                );
                CREATE INDEX IF NOT EXISTS idx_assets_split ON assets(source_split);
                CREATE INDEX IF NOT EXISTS idx_processing_run ON processing_uses(experiment_run_id);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(processing_uses)").fetchall()
            }
            if "result_reference" not in columns:
                connection.execute(
                    "ALTER TABLE processing_uses ADD COLUMN result_reference TEXT NOT NULL DEFAULT ''"
                )

    @staticmethod
    def asset_id(dataset_id: str, version: str, study_id: str, image_id: str) -> str:
        token = "\x00".join((dataset_id, version, study_id, image_id)).encode("utf-8")
        return "asset-sha256:" + hashlib.sha256(token).hexdigest()

    def register_asset(
        self,
        *,
        study_id: str,
        image_id: str,
        source_split: str,
        laterality: str,
        view_position: str,
        breast_birads: str = "UNKNOWN",
        breast_density: str = "UNKNOWN",
        annotations: Mapping[str, Any] | None = None,
    ) -> str:
        if not IMAGE_ID_RE.fullmatch(study_id) or not IMAGE_ID_RE.fullmatch(image_id):
            raise StreamingAssetError("VINDr_SOURCE_IDENTIFIER_INVALID")
        if source_split not in {"training", "test"}:
            raise StreamingAssetError("SOURCE_SPLIT_INVALID")
        if laterality not in {"L", "R"} or view_position not in {"CC", "MLO"}:
            raise StreamingAssetError("IMAGE_ORIENTATION_INVALID")
        remote_path = f"images/{study_id}/{image_id}.dicom"
        asset_id = self.asset_id(DATASET_ID, DATASET_VERSION, study_id, image_id)
        annotation_json = _canonical_json(dict(annotations or {})).decode("utf-8")
        now = _utc_now()
        immutable = (
            DATASET_ID, DATASET_VERSION, study_id, image_id, remote_path, source_split,
            laterality, view_position, breast_birads, breast_density, annotation_json,
        )
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is not None:
                existing = tuple(row[key] for key in (
                    "dataset_id", "dataset_version", "study_id", "image_id", "remote_path",
                    "source_split", "laterality", "view_position", "breast_birads",
                    "breast_density", "annotations_json",
                ))
                if existing != immutable:
                    raise StreamingAssetError("ASSET_REGISTRY_IMMUTABLE_METADATA_CONFLICT")
                return asset_id
            connection.execute(
                """INSERT INTO assets (
                    asset_id,dataset_id,dataset_version,study_id,image_id,remote_path,
                    source_split,laterality,view_position,breast_birads,breast_density,
                    annotations_json,source_sha256,created_at,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?)""",
                (asset_id, *immutable, now, now),
            )
        return asset_id

    def bind_source_sha256(self, asset_id: str, digest: str) -> None:
        if not SHA256_RE.fullmatch(digest):
            raise StreamingAssetError("SOURCE_SHA256_INVALID")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT source_sha256 FROM assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                raise StreamingAssetError("ASSET_NOT_REGISTERED")
            previous = row["source_sha256"]
            if previous is not None and previous != digest:
                raise StreamingAssetError("SOURCE_CONTENT_HASH_DRIFT")
            connection.execute(
                "UPDATE assets SET source_sha256=?, updated_at=? WHERE asset_id=?",
                (digest, _utc_now(), asset_id),
            )

    def get_asset(self, asset_id: str) -> ImageAsset:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
        if row is None:
            raise StreamingAssetError("ASSET_NOT_REGISTERED")
        return ImageAsset(
            asset_id=row["asset_id"], dataset_id=row["dataset_id"],
            dataset_version=row["dataset_version"], study_id=row["study_id"],
            image_id=row["image_id"], remote_path=row["remote_path"],
            source_split=row["source_split"], laterality=row["laterality"],
            view_position=row["view_position"], breast_birads=row["breast_birads"],
            breast_density=row["breast_density"],
            annotations=json.loads(row["annotations_json"]),
            source_sha256=row["source_sha256"],
        )

    def find_asset(self, *, study_id: str, image_id: str) -> ImageAsset:
        asset_id = self.asset_id(DATASET_ID, DATASET_VERSION, study_id, image_id)
        return self.get_asset(asset_id)

    def list_asset_ids(self, *, split: str = "training", limit: int | None = None) -> list[str]:
        """List stable keys in deterministic order; test rows are never returned by default."""
        if split not in {"training", "test", "all"}:
            raise StreamingAssetError("SOURCE_SPLIT_FILTER_INVALID")
        if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 1):
            raise StreamingAssetError("ASSET_LIST_LIMIT_INVALID")
        query = "SELECT asset_id FROM assets"
        parameters: list[Any] = []
        if split != "all":
            query += " WHERE source_split=?"
            parameters.append(split)
        query += " ORDER BY study_id,image_id"
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(limit)
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [str(row["asset_id"]) for row in rows]

    def catalog_summary(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT source_split, COUNT(*) AS count FROM assets GROUP BY source_split"
            ).fetchall()
            total = connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
            hashed = connection.execute(
                "SELECT COUNT(*) FROM assets WHERE source_sha256 IS NOT NULL"
            ).fetchone()[0]
        counts = {row["source_split"]: int(row["count"]) for row in rows}
        return {
            "dataset_id": DATASET_ID,
            "dataset_version": DATASET_VERSION,
            "asset_count": int(total),
            "assets_with_verified_local_sha256": int(hashed),
            "training_assets": counts.get("training", 0),
            "sealed_test_assets": counts.get("test", 0),
            "pixel_bytes_stored_in_registry": 0,
        }

    def record_processing_use(
        self,
        *,
        asset_id: str,
        experiment_run_id: str,
        stage: str,
        model_version: str,
        input_sha256: str,
        output_sha256: str,
        result_reference: str,
    ) -> None:
        for value, code in (
            (experiment_run_id, "EXPERIMENT_RUN_ID_REQUIRED"),
            (stage, "PROCESSING_STAGE_REQUIRED"),
            (model_version, "MODEL_VERSION_REQUIRED"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise StreamingAssetError(code)
        if not SHA256_RE.fullmatch(input_sha256) or not SHA256_RE.fullmatch(output_sha256):
            raise StreamingAssetError("PROCESSING_HASH_INVALID")
        if (
            not isinstance(result_reference, str)
            or not result_reference.strip()
            or len(result_reference) > 1024
        ):
            raise StreamingAssetError("DURABLE_RESULT_REFERENCE_INVALID")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT source_sha256, source_split FROM assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
            if row is None:
                raise StreamingAssetError("ASSET_NOT_REGISTERED")
            if row["source_split"] == "test":
                raise StreamingAssetError("SEALED_TEST_ASSET_MUST_NOT_BE_ACCESSED")
            if row["source_sha256"] != input_sha256:
                raise StreamingAssetError("PROCESSING_INPUT_HASH_NOT_BOUND_TO_ASSET")
            existing = connection.execute(
                """SELECT model_version,input_sha256,output_sha256,result_reference
                   FROM processing_uses
                   WHERE asset_id=? AND experiment_run_id=? AND stage=?""",
                (asset_id, experiment_run_id, stage),
            ).fetchone()
            if existing is not None:
                observed = (
                    existing["model_version"],
                    existing["input_sha256"],
                    existing["output_sha256"],
                    existing["result_reference"],
                )
                expected = (model_version, input_sha256, output_sha256, result_reference)
                if observed != expected:
                    raise StreamingAssetError("PROCESSING_USE_IMMUTABLE_CONFLICT")
                return
            connection.execute(
                """INSERT INTO processing_uses (
                    use_id,asset_id,experiment_run_id,stage,model_version,
                    input_sha256,output_sha256,result_reference,recorded_at
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()), asset_id, experiment_run_id, stage, model_version,
                    input_sha256, output_sha256, result_reference, _utc_now(),
                ),
            )


def _validate_vindr_dua(
    dataset_record_path: str | Path,
    dua_attestation_path: str | Path,
) -> None:
    validate_vindr_authorization(dataset_record_path, dua_attestation_path)


def import_vindr_annotation_catalog(
    *,
    breast_annotations_csv: str | Path,
    finding_annotations_csv: str | Path,
    registry: SQLiteAssetRegistry,
    dataset_record_path: str | Path,
    dua_attestation_path: str | Path,
) -> dict[str, Any]:
    """Index IDs/labels only; test records are sealed and their findings are not parsed."""
    _validate_vindr_dua(dataset_record_path, dua_attestation_path)
    breast_path = Path(breast_annotations_csv).expanduser().resolve(strict=True)
    finding_path = Path(finding_annotations_csv).expanduser().resolve(strict=True)
    findings: dict[tuple[str, str], list[dict[str, Any]]] = {}
    with finding_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = set(reader.fieldnames or [])
        if not FINDING_COLUMNS.issubset(fields):
            raise StreamingAssetError("FINDING_ANNOTATION_COLUMNS_INVALID")
        for row in reader:
            if str(row.get("split", "")).strip().lower() == "test":
                continue
            if str(row.get("split", "")).strip().lower() != "training":
                raise StreamingAssetError("FINDING_ANNOTATION_SPLIT_INVALID")
            study_id = str(row.get("study_id", "")).strip().lower()
            image_id = str(row.get("image_id", "")).strip().lower()
            if not IMAGE_ID_RE.fullmatch(study_id) or not IMAGE_ID_RE.fullmatch(image_id):
                raise StreamingAssetError("FINDING_ANNOTATION_IDENTIFIER_INVALID")
            try:
                categories = json.loads(row["finding_categories"])
                box = [float(row[key]) for key in ("xmin", "ymin", "xmax", "ymax")]
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise StreamingAssetError("FINDING_ANNOTATION_VALUE_INVALID") from exc
            if (
                not isinstance(categories, list)
                or not categories
                or any(not isinstance(value, str) or not value.strip() for value in categories)
                or any(not math.isfinite(value) for value in box)
                or box[0] >= box[2]
                or box[1] >= box[3]
            ):
                raise StreamingAssetError("FINDING_ANNOTATION_GEOMETRY_INVALID")
            findings.setdefault((study_id, image_id), []).append({
                "categories": sorted({value.strip() for value in categories}),
                "finding_birads": str(row.get("finding_birads", "")).strip(),
                "box_xyxy": box,
                "coordinate_semantics": "SOURCE_CONVENTION_PRESERVED_UNVERIFIED",
            })

    registered = {"training": 0, "test": 0}
    seen: set[tuple[str, str]] = set()
    with breast_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not BREAST_COLUMNS.issubset(set(reader.fieldnames or [])):
            raise StreamingAssetError("BREAST_ANNOTATION_COLUMNS_INVALID")
        for row in reader:
            split = str(row.get("split", "")).strip().lower()
            if split not in {"training", "test"}:
                raise StreamingAssetError("BREAST_ANNOTATION_SPLIT_INVALID")
            study_id = str(row.get("study_id", "")).strip().lower()
            image_id = str(row.get("image_id", "")).strip().lower()
            key = (study_id, image_id)
            if key in seen:
                raise StreamingAssetError("BREAST_ANNOTATION_DUPLICATE_ASSET")
            seen.add(key)
            laterality = str(row.get("laterality", "")).strip().upper()
            view = str(row.get("view_position", "")).strip().upper()
            if split == "test":
                # Test annotations and test DICOM are intentionally not parsed or opened.
                annotations: dict[str, Any] = {"sealed": True}
                birads = "SEALED"
                density = "SEALED"
            else:
                annotations = {
                    "findings": findings.get(key, []),
                    "finding_coordinate_semantics": "SOURCE_CONVENTION_PRESERVED_UNVERIFIED",
                }
                birads = str(row.get("breast_birads", "UNKNOWN")).strip() or "UNKNOWN"
                density = str(row.get("breast_density", "UNKNOWN")).strip().upper() or "UNKNOWN"
            registry.register_asset(
                study_id=study_id,
                image_id=image_id,
                source_split=split,
                laterality=laterality,
                view_position=view,
                breast_birads=birads,
                breast_density=density,
                annotations=annotations,
            )
            registered[split] += 1
    return {
        "status": "CATALOG_IMPORTED",
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "registered_training_assets": registered["training"],
        "registered_sealed_test_assets": registered["test"],
        "pixel_bytes_downloaded": 0,
        "test_dicom_files_accessed": 0,
        "patient_level_training_eligibility": "BLOCKED_LONGITUDINAL_PATIENT_KEY_UNVERIFIED",
    }


class CacheLease:
    def __init__(
        self, path: Path, sha256: str, byte_size: int, lease_id: str | None = None
    ) -> None:
        self.path = path
        self.sha256 = sha256
        self.byte_size = byte_size
        self.lease_id = lease_id


class BoundedAssetCache:
    """Content-deduplicated LRU cache with expiring leases and a hard byte ceiling."""

    def __init__(
        self,
        root: str | Path,
        *,
        max_bytes: int,
        lease_seconds: int = 6 * 60 * 60,
    ) -> None:
        if not isinstance(max_bytes, int) or max_bytes <= 0:
            raise StreamingAssetError("CACHE_MAX_BYTES_MUST_BE_POSITIVE")
        if not isinstance(lease_seconds, int) or lease_seconds <= 0:
            raise StreamingAssetError("CACHE_LEASE_SECONDS_INVALID")
        self.root = _require_external_path(Path(root), "ASSET_CACHE_ROOT")
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise StreamingAssetError("ASSET_CACHE_ROOT_SYMLINK_REJECTED")
        self.objects_root = self.root / "objects"
        self.objects_root.mkdir(exist_ok=True)
        if self.objects_root.is_symlink():
            raise StreamingAssetError("CACHE_OBJECT_ROOT_SYMLINK_REJECTED")
        try:
            self.objects_root.resolve(strict=True).relative_to(self.root)
        except (OSError, ValueError) as exc:
            raise StreamingAssetError("CACHE_OBJECT_ROOT_PATH_INVALID") from exc
        self.database = self.root / "index.sqlite3"
        if self.database.is_symlink():
            raise StreamingAssetError("CACHE_INDEX_DATABASE_SYMLINK_REJECTED")
        self.max_bytes = max_bytes
        self.lease_seconds = lease_seconds
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS cache_objects (
                    sha256 TEXT PRIMARY KEY,
                    object_path TEXT NOT NULL,
                    byte_size INTEGER NOT NULL CHECK(byte_size >= 0),
                    last_access REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cache_assets (
                    asset_id TEXT PRIMARY KEY,
                    sha256 TEXT NOT NULL REFERENCES cache_objects(sha256)
                );
                CREATE TABLE IF NOT EXISTS cache_leases (
                    lease_id TEXT PRIMARY KEY,
                    asset_id TEXT NOT NULL REFERENCES cache_assets(asset_id) ON DELETE CASCADE,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cache_lru ON cache_objects(last_access);
                CREATE INDEX IF NOT EXISTS idx_cache_lease_expiry ON cache_leases(expires_at);
                CREATE TABLE IF NOT EXISTS cache_metrics (
                    metric TEXT PRIMARY KEY,
                    value INTEGER NOT NULL CHECK(value >= 0)
                );
                INSERT OR IGNORE INTO cache_metrics(metric,value) VALUES
                    ('cache_hits',0),('cache_misses',0),('bytes_downloaded',0),
                    ('bytes_evicted',0),('eviction_count',0);
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            self._reconcile_storage(connection)

    def _reconcile_storage(self, connection: sqlite3.Connection) -> None:
        """Repair database/filesystem crash gaps and remove unindexed cache orphans."""
        indexed_paths: set[Path] = set()
        rows = connection.execute(
            "SELECT sha256,object_path,byte_size FROM cache_objects"
        ).fetchall()
        now = time.time()
        for row in rows:
            digest = row["sha256"]
            expected = self.objects_root / digest[:2] / digest
            path = Path(row["object_path"])
            if not SHA256_RE.fullmatch(digest) or path != expected:
                raise StreamingAssetError("CACHE_INDEX_PATH_INVALID")
            if path.is_symlink():
                raise StreamingAssetError("CACHE_INDEX_SYMLINK_REJECTED")
            valid = path.is_file() and path.stat().st_size == row["byte_size"]
            if not valid:
                active = connection.execute(
                    """SELECT COUNT(*) FROM cache_leases l
                       JOIN cache_assets a ON a.asset_id=l.asset_id
                       WHERE a.sha256=? AND l.expires_at >= ?""",
                    (digest, now),
                ).fetchone()[0]
                if active:
                    raise StreamingAssetError("CACHE_INDEX_OBJECT_DAMAGED_WITH_ACTIVE_LEASE")
                path.unlink(missing_ok=True)
                connection.execute("DELETE FROM cache_assets WHERE sha256=?", (digest,))
                connection.execute("DELETE FROM cache_objects WHERE sha256=?", (digest,))
                continue
            indexed_paths.add(path.resolve(strict=True))

        for shard in self.objects_root.iterdir():
            if shard.is_symlink():
                raise StreamingAssetError("CACHE_SHARD_SYMLINK_REJECTED")
            if not shard.is_dir():
                if shard.is_file():
                    shard.unlink()
                continue
            for entry in shard.iterdir():
                if entry.is_symlink():
                    raise StreamingAssetError("CACHE_OBJECT_SYMLINK_REJECTED")
                if entry.is_dir():
                    raise StreamingAssetError("CACHE_UNEXPECTED_NESTED_CACHE_DIRECTORY")
                if entry.is_file() and entry.resolve(strict=True) not in indexed_paths:
                    entry.unlink()
            try:
                shard.rmdir()
            except OSError:
                pass

    def _object_path(self, digest: str) -> Path:
        if not SHA256_RE.fullmatch(digest):
            raise StreamingAssetError("CACHE_SHA256_INVALID")
        shard = self.objects_root / digest[:2]
        if shard.is_symlink():
            raise StreamingAssetError("CACHE_SHARD_SYMLINK_REJECTED")
        shard.mkdir(exist_ok=True)
        path = shard / digest
        if path.is_symlink():
            raise StreamingAssetError("CACHE_OBJECT_SYMLINK_REJECTED")
        try:
            path.resolve(strict=False).relative_to(self.objects_root)
        except ValueError as exc:
            raise StreamingAssetError("CACHE_OBJECT_PATH_ESCAPES_ROOT") from exc
        return path

    def _purge_expired_leases(self, connection: sqlite3.Connection) -> None:
        connection.execute("DELETE FROM cache_leases WHERE expires_at < ?", (time.time(),))

    @staticmethod
    def _increment_metric(
        connection: sqlite3.Connection,
        metric: str,
        amount: int = 1,
    ) -> None:
        allowed = {
            "cache_hits", "cache_misses", "bytes_downloaded",
            "bytes_evicted", "eviction_count",
        }
        if metric not in allowed or not isinstance(amount, int) or amount < 0:
            raise StreamingAssetError("CACHE_METRIC_UPDATE_INVALID")
        connection.execute(
            "UPDATE cache_metrics SET value=value+? WHERE metric=?",
            (amount, metric),
        )

    def record_downloaded_bytes(self, byte_count: int) -> None:
        """Persist network/provider transfer bytes after a verified cache admission."""
        if not isinstance(byte_count, int) or byte_count < 0:
            raise StreamingAssetError("CACHE_DOWNLOAD_BYTE_COUNT_INVALID")
        with self._connect() as connection:
            self._increment_metric(connection, "bytes_downloaded", byte_count)

    def _used_bytes(self, connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT COALESCE(SUM(byte_size),0) FROM cache_objects"
        ).fetchone()
        return int(row[0])

    def _evict_one(self, connection: sqlite3.Connection) -> bool:
        candidates = connection.execute(
            """
            SELECT o.sha256,o.object_path,o.byte_size
            FROM cache_objects o
            WHERE NOT EXISTS (
                SELECT 1 FROM cache_assets a
                JOIN cache_leases l ON l.asset_id=a.asset_id
                WHERE a.sha256=o.sha256 AND l.expires_at >= ?
            )
            ORDER BY o.last_access ASC
            """,
            (time.time(),),
        ).fetchall()
        if not candidates:
            return False
        candidate = candidates[0]
        path = Path(candidate["object_path"])
        try:
            path.resolve(strict=True).relative_to(self.objects_root)
        except (OSError, ValueError) as exc:
            raise StreamingAssetError("CACHE_EVICTION_PATH_INVALID") from exc
        if path.is_symlink():
            raise StreamingAssetError("CACHE_EVICTION_SYMLINK_REJECTED")
        path.unlink(missing_ok=True)
        connection.execute("DELETE FROM cache_assets WHERE sha256=?", (candidate["sha256"],))
        connection.execute("DELETE FROM cache_objects WHERE sha256=?", (candidate["sha256"],))
        self._increment_metric(connection, "bytes_evicted", int(candidate["byte_size"]))
        self._increment_metric(connection, "eviction_count")
        return True

    def put(
        self,
        asset_id: str,
        source_path: str | Path,
        *,
        expected_sha256: str | None = None,
        pin: bool = False,
    ) -> CacheLease:
        source = Path(source_path).expanduser()
        if source.is_symlink() or not source.is_file():
            raise StreamingAssetError("CACHE_SOURCE_FILE_MISSING_OR_SYMLINK")
        digest = _sha256_file(source)
        if expected_sha256 is not None and digest != expected_sha256:
            raise StreamingAssetError("CACHE_SOURCE_HASH_MISMATCH")
        size = source.stat().st_size
        if size > self.max_bytes:
            raise StreamingAssetError("CACHE_OBJECT_EXCEEDS_HARD_CAPACITY")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            destination = self._object_path(digest)
            self._purge_expired_leases(connection)
            previous = connection.execute(
                "SELECT sha256 FROM cache_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if previous is not None and previous["sha256"] != digest:
                raise StreamingAssetError("CACHE_ASSET_CONTENT_CONFLICT")
            existing = connection.execute(
                "SELECT byte_size,object_path FROM cache_objects WHERE sha256=?", (digest,)
            ).fetchone()
            if existing is not None:
                existing_path = Path(existing["object_path"])
                if not existing_path.is_file() or existing_path.is_symlink():
                    raise StreamingAssetError("CACHE_INDEX_OBJECT_MISSING")
                if existing_path.stat().st_size != size or _sha256_file(existing_path) != digest:
                    raise StreamingAssetError("CACHE_EXISTING_OBJECT_INTEGRITY_FAILURE")
            else:
                while self._used_bytes(connection) + size > self.max_bytes:
                    if not self._evict_one(connection):
                        raise StreamingAssetError("CACHE_CAPACITY_PINNED_BY_ACTIVE_LEASES")
                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=".asset-", suffix=".part", dir=destination.parent
                )
                temporary = Path(temporary_name)
                try:
                    with os.fdopen(descriptor, "wb") as output, source.open("rb") as input_stream:
                        shutil.copyfileobj(input_stream, output, length=8 * 1024 * 1024)
                        output.flush()
                        os.fsync(output.fileno())
                    if _sha256_file(temporary) != digest or temporary.stat().st_size != size:
                        raise StreamingAssetError("CACHE_COPY_INTEGRITY_FAILURE")
                    os.replace(temporary, destination)
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
                connection.execute(
                    "INSERT INTO cache_objects(sha256,object_path,byte_size,last_access) VALUES(?,?,?,?)",
                    (digest, str(destination), size, time.time()),
                )
            connection.execute(
                "INSERT OR IGNORE INTO cache_assets(asset_id,sha256) VALUES(?,?)",
                (asset_id, digest),
            )
            connection.execute(
                "UPDATE cache_objects SET last_access=? WHERE sha256=?",
                (time.time(), digest),
            )
            lease_id = str(uuid.uuid4()) if pin else None
            if lease_id is not None:
                connection.execute(
                    "INSERT INTO cache_leases(lease_id,asset_id,expires_at) VALUES(?,?,?)",
                    (lease_id, asset_id, time.time() + self.lease_seconds),
                )
        return CacheLease(destination, digest, size, lease_id)

    @contextmanager
    def acquire(self, asset_id: str) -> Iterator[CacheLease]:
        lease_id = str(uuid.uuid4())
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._purge_expired_leases(connection)
            row = connection.execute(
                """SELECT o.sha256,o.object_path,o.byte_size
                   FROM cache_assets a JOIN cache_objects o ON o.sha256=a.sha256
                   WHERE a.asset_id=?""",
                (asset_id,),
            ).fetchone()
            if row is None:
                self._increment_metric(connection, "cache_misses")
                connection.commit()
                raise StreamingAssetError("CACHE_MISS")
            path = Path(row["object_path"])
            if path.is_symlink() or not path.is_file():
                self._increment_metric(connection, "cache_misses")
                connection.commit()
                raise StreamingAssetError("CACHE_OBJECT_MISSING_OR_SYMLINK")
            try:
                path.resolve(strict=True).relative_to(self.objects_root)
            except (OSError, ValueError) as exc:
                raise StreamingAssetError("CACHE_OBJECT_PATH_INVALID") from exc
            if path.stat().st_size != row["byte_size"] or _sha256_file(path) != row["sha256"]:
                self._increment_metric(connection, "cache_misses")
                connection.commit()
                raise StreamingAssetError("CACHE_OBJECT_INTEGRITY_FAILURE")
            connection.execute(
                "INSERT INTO cache_leases(lease_id,asset_id,expires_at) VALUES(?,?,?)",
                (lease_id, asset_id, time.time() + self.lease_seconds),
            )
            self._increment_metric(connection, "cache_hits")
            connection.execute(
                "UPDATE cache_objects SET last_access=? WHERE sha256=?",
                (time.time(), row["sha256"]),
            )
        try:
            yield CacheLease(path, row["sha256"], int(row["byte_size"]), lease_id)
        finally:
            self.release_lease(lease_id)

    def release_lease(self, lease_id: str) -> None:
        if not isinstance(lease_id, str) or not lease_id:
            raise StreamingAssetError("CACHE_LEASE_ID_INVALID")
        with self._connect() as connection:
            connection.execute("DELETE FROM cache_leases WHERE lease_id=?", (lease_id,))

    def contains(self, asset_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM cache_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
        return row is not None

    def evict_asset(self, asset_id: str) -> bool:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._purge_expired_leases(connection)
            leases = connection.execute(
                "SELECT COUNT(*) FROM cache_leases WHERE asset_id=?", (asset_id,)
            ).fetchone()[0]
            if leases:
                raise StreamingAssetError("CACHE_ASSET_HAS_ACTIVE_LEASE")
            row = connection.execute(
                "SELECT sha256 FROM cache_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                return False
            digest = row["sha256"]
            connection.execute("DELETE FROM cache_assets WHERE asset_id=?", (asset_id,))
            references = connection.execute(
                "SELECT COUNT(*) FROM cache_assets WHERE sha256=?", (digest,)
            ).fetchone()[0]
            if references == 0:
                active = connection.execute(
                    "SELECT COUNT(*) FROM cache_leases l JOIN cache_assets a ON a.asset_id=l.asset_id WHERE a.sha256=?",
                    (digest,),
                ).fetchone()[0]
                if active:
                    raise StreamingAssetError("CACHE_OBJECT_HAS_ACTIVE_LEASE")
                obj = connection.execute(
                    "SELECT object_path,byte_size FROM cache_objects WHERE sha256=?", (digest,)
                ).fetchone()
                if obj:
                    path = Path(obj["object_path"])
                    if path.is_symlink():
                        raise StreamingAssetError("CACHE_EVICTION_SYMLINK_REJECTED")
                    path.unlink(missing_ok=True)
                    self._increment_metric(connection, "bytes_evicted", int(obj["byte_size"]))
                    self._increment_metric(connection, "eviction_count")
                connection.execute("DELETE FROM cache_objects WHERE sha256=?", (digest,))
        return True

    def invalidate_object_for_asset(self, asset_id: str) -> bool:
        """Remove every reference to one damaged content object, unless it is leased."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._purge_expired_leases(connection)
            row = connection.execute(
                "SELECT sha256 FROM cache_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                return False
            digest = row["sha256"]
            active = connection.execute(
                """SELECT COUNT(*) FROM cache_leases l
                   JOIN cache_assets a ON a.asset_id=l.asset_id
                   WHERE a.sha256=? AND l.expires_at >= ?""",
                (digest, time.time()),
            ).fetchone()[0]
            if active:
                raise StreamingAssetError("CACHE_CORRUPT_OBJECT_HAS_ACTIVE_LEASE")
            obj = connection.execute(
                "SELECT object_path,byte_size FROM cache_objects WHERE sha256=?", (digest,)
            ).fetchone()
            if obj is not None:
                path = Path(obj["object_path"])
                if path.is_symlink():
                    raise StreamingAssetError("CACHE_EVICTION_SYMLINK_REJECTED")
                try:
                    path.resolve(strict=False).relative_to(self.objects_root)
                except ValueError as exc:
                    raise StreamingAssetError("CACHE_EVICTION_PATH_INVALID") from exc
                path.unlink(missing_ok=True)
                self._increment_metric(connection, "bytes_evicted", int(obj["byte_size"]))
                self._increment_metric(connection, "eviction_count")
            connection.execute("DELETE FROM cache_assets WHERE sha256=?", (digest,))
            connection.execute("DELETE FROM cache_objects WHERE sha256=?", (digest,))
        return True

    def cleanup(self, *, target_bytes: int = 0, execute: bool = False) -> dict[str, Any]:
        if target_bytes < 0 or target_bytes > self.max_bytes:
            raise StreamingAssetError("CACHE_TARGET_BYTES_INVALID")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._purge_expired_leases(connection)
            before = self._used_bytes(connection)
            deleted: list[str] = []
            used = before
            if execute:
                while used > target_bytes and self._evict_one(connection):
                    deleted.append("sha256-object")
                    used = self._used_bytes(connection)
            else:
                # A dry run calculates how much could be freed without touching objects.
                candidates = connection.execute(
                    """SELECT o.byte_size FROM cache_objects o
                       WHERE NOT EXISTS (
                         SELECT 1 FROM cache_assets a JOIN cache_leases l ON l.asset_id=a.asset_id
                         WHERE a.sha256=o.sha256 AND l.expires_at >= ?
                       ) ORDER BY o.last_access ASC""",
                    (time.time(),),
                ).fetchall()
                for item in candidates:
                    if used <= target_bytes:
                        break
                    used -= int(item["byte_size"])
                    deleted.append("sha256-object")
        return {
            "executed": execute,
            "bytes_before": before,
            "bytes_after_or_projected": used,
            "bytes_reclaimable_or_reclaimed": before - used,
            "object_deletions_projected_or_performed": len(deleted),
            "active_leases_protected": True,
        }

    def stats(self) -> CacheStats:
        with self._connect() as connection:
            self._purge_expired_leases(connection)
            used = self._used_bytes(connection)
            objects = int(connection.execute("SELECT COUNT(*) FROM cache_objects").fetchone()[0])
            assets = int(connection.execute("SELECT COUNT(*) FROM cache_assets").fetchone()[0])
            leases = int(connection.execute("SELECT COUNT(*) FROM cache_leases").fetchone()[0])
            metrics = {
                str(row["metric"]): int(row["value"])
                for row in connection.execute("SELECT metric,value FROM cache_metrics").fetchall()
            }
        return CacheStats(
            used, self.max_bytes, objects, assets, leases,
            cache_hits=metrics.get("cache_hits", 0),
            cache_misses=metrics.get("cache_misses", 0),
            bytes_downloaded=metrics.get("bytes_downloaded", 0),
            bytes_evicted=metrics.get("bytes_evicted", 0),
            eviction_count=metrics.get("eviction_count", 0),
        )


class PhysioNetCLIProvider:
    """Restricted-source adapter; relies on the user's own saved PhysioNet session."""

    def __init__(
        self,
        *,
        executable: str = "physionet",
        runner: Callable[..., Any] = subprocess.run,
        timeout: float = 1800.0,
        staging_root: str | Path | None = None,
    ) -> None:
        self.executable = executable
        self.runner = runner
        self.timeout = timeout
        self.staging_root = (
            _require_external_path(Path(staging_root), "PHYSIONET_STAGING_ROOT")
            if staging_root is not None else None
        )
        if self.staging_root is not None:
            self.staging_root.mkdir(parents=True, exist_ok=True)

    def _run(self, command: list[str], timeout: float) -> Any:
        try:
            completed = self.runner(
                command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=timeout, check=False, shell=False,
            )
        except FileNotFoundError as exc:
            raise StreamingAssetError("PHYSIONET_CLI_NOT_INSTALLED") from exc
        except subprocess.TimeoutExpired as exc:
            raise StreamingAssetError("PHYSIONET_COMMAND_TIMEOUT") from exc
        except OSError as exc:
            raise StreamingAssetError("PHYSIONET_COMMAND_FAILED") from exc
        return completed

    def check_access(self) -> dict[str, Any]:
        completed = self._run(
            [self.executable, "access", DATASET_ID, "--version", DATASET_VERSION, "--json"],
            timeout=min(self.timeout, 60.0),
        )
        if int(completed.returncode) != 0:
            raise StreamingAssetError("PHYSIONET_ACCESS_CHECK_FAILED")
        try:
            report = json.loads(str(completed.stdout or ""))
        except json.JSONDecodeError as exc:
            raise StreamingAssetError("PHYSIONET_ACCESS_REPORT_INVALID") from exc
        if not isinstance(report, dict):
            raise StreamingAssetError("PHYSIONET_ACCESS_REPORT_INVALID")
        if report.get("authenticated") is not True or report.get("can_download") is not True:
            raise StreamingAssetError("PHYSIONET_ACCESS_OR_DUA_NOT_APPROVED")
        # Deliberately discard account details, requirement URLs and other provider output.
        return {"authenticated": True, "can_download": True, "dataset_version": DATASET_VERSION}

    @contextmanager
    def retrieve(self, asset: ImageAsset) -> Iterator[Path]:
        if asset.dataset_id != DATASET_ID or asset.dataset_version != DATASET_VERSION:
            raise StreamingAssetError("PHYSIONET_DATASET_VERSION_NOT_SUPPORTED")
        expected_path = f"images/{asset.study_id}/{asset.image_id}.dicom"
        if asset.remote_path != expected_path:
            raise StreamingAssetError("PHYSIONET_REMOTE_PATH_NOT_CANONICAL")
        self.check_access()
        with tempfile.TemporaryDirectory(
            prefix="oncoprecision-vindr-", dir=self.staging_root
        ) as temporary:
            output = Path(temporary)
            command = [
                self.executable, "download", DATASET_ID,
                "--version", DATASET_VERSION,
                "--output", str(output),
                "--include", asset.remote_path,
                "--jobs", "1",
            ]
            completed = self._run(command, self.timeout)
            if int(completed.returncode) != 0:
                raise StreamingAssetError("PHYSIONET_SELECTIVE_DOWNLOAD_FAILED")
            downloaded = output / asset.remote_path
            if downloaded.is_symlink() or not downloaded.is_file():
                raise StreamingAssetError("PHYSIONET_EXPECTED_FILE_NOT_FOUND")
            try:
                downloaded.resolve(strict=True).relative_to(output.resolve(strict=True))
            except (OSError, ValueError) as exc:
                raise StreamingAssetError("PHYSIONET_DOWNLOAD_PATH_INVALID") from exc
            yield downloaded


class StreamingAssetEngine:
    """Joins the persistent catalog, selective provider, bounded cache and processor."""

    def __init__(
        self,
        *,
        registry: SQLiteAssetRegistry,
        cache: BoundedAssetCache,
        provider: PhysioNetCLIProvider,
        dataset_record_path: str | Path,
        dua_attestation_path: str | Path,
    ) -> None:
        self.registry = registry
        self.cache = cache
        self.provider = provider
        self.authorization = validate_vindr_authorization(
            dataset_record_path, dua_attestation_path
        )

    @contextmanager
    def _lease_asset(self, asset: ImageAsset) -> Iterator[CacheLease]:
        if asset.source_split == "test":
            raise StreamingAssetError("SEALED_TEST_ASSET_MUST_NOT_BE_ACCESSED")
        try:
            with self.cache.acquire(asset.asset_id) as cached:
                yield cached
                return
        except StreamingAssetError as exc:
            reason = str(exc)
            if reason == "CACHE_MISS":
                pass
            elif reason in {
                "CACHE_OBJECT_INTEGRITY_FAILURE",
                "CACHE_OBJECT_MISSING_OR_SYMLINK",
            }:
                # Invalidate all deduplicated references to a damaged object together.
                # A symlink is not recoverable: the invalidator rejects it and fails closed.
                self.cache.invalidate_object_for_asset(asset.asset_id)
            else:
                raise
        # Publish the cache object and its lease in one SQLite write transaction.
        # This closes the race where another worker evicts the file between put()
        # and acquire().
        with self.provider.retrieve(asset) as downloaded:
            self.cache.record_downloaded_bytes(downloaded.stat().st_size)
            cached = self.cache.put(
                asset.asset_id,
                downloaded,
                expected_sha256=asset.source_sha256,
                pin=True,
            )
            # The content-addressed cache copy is already verified and pinned.
            # Remove the provider staging copy before any processor holds the asset.
            downloaded.unlink(missing_ok=True)
            try:
                self.registry.bind_source_sha256(asset.asset_id, cached.sha256)
                yield cached
            finally:
                if cached.lease_id is not None:
                    self.cache.release_lease(cached.lease_id)

    def process_asset(
        self,
        *,
        asset_id: str,
        experiment_run_id: str,
        stage: str,
        model_version: str,
        processor: Callable[[Path, ImageAsset], Mapping[str, Any]],
        persist_result: Callable[
            [ImageAsset, str, str, str, Mapping[str, Any]], str
        ],
        evict_after_use: bool = False,
    ) -> ProcessedAsset:
        asset = self.registry.get_asset(asset_id)
        if asset.source_split == "test":
            raise StreamingAssetError("SEALED_TEST_ASSET_MUST_NOT_BE_ACCESSED")
        with self._lease_asset(asset) as cached:
            self.registry.bind_source_sha256(asset_id, cached.sha256)
            output = processor(cached.path, asset)
            if not isinstance(output, Mapping):
                raise StreamingAssetError("PROCESSOR_RESULT_MUST_BE_MAPPING")
            output_digest = hashlib.sha256(_canonical_json(dict(output))).hexdigest()
            result_reference = persist_result(
                asset, experiment_run_id, stage, model_version, dict(output)
            )
            if (
                not isinstance(result_reference, str)
                or not result_reference.strip()
                or len(result_reference) > 1024
            ):
                raise StreamingAssetError("DURABLE_RESULT_PERSISTENCE_NOT_CONFIRMED")
            self.registry.record_processing_use(
                asset_id=asset_id,
                experiment_run_id=experiment_run_id,
                stage=stage,
                model_version=model_version,
                input_sha256=cached.sha256,
                output_sha256=output_digest,
                result_reference=result_reference,
            )
            processed = ProcessedAsset(
                asset_id=asset_id,
                experiment_run_id=experiment_run_id,
                input_sha256=cached.sha256,
                output_sha256=output_digest,
                result_reference=result_reference,
                result=dict(output),
            )
        if evict_after_use:
            self.cache.evict_asset(asset_id)
        return processed

    def release_asset(self, asset_id: str) -> bool:
        """Release a cached local copy; the persistent pointer and provenance remain."""
        return self.cache.evict_asset(asset_id)
