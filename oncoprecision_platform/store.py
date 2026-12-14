"""Local restricted persistence and services for OncoPrecision Modules 01, 02, 03 and 05.

The store keeps DICOMs, pixel arrays, masks, and patient-linked experiment
records outside the Git checkout. It is not an encrypted vault: operators must
use an encrypted local volume and operating-system access controls.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from bcqe.integration import array_sha256, validate_tc04_input_bundle
from bcqe.schema_validation import validate_contract
from oncoprecision_platform.dicom import decode_mammography_dicom


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PARTITIONS = {"TRAIN", "VALIDATION", "TEST", "EXTERNAL_TEST", "UNASSIGNED"}
_VERIFICATION = {"UNVERIFIED", "REVIEWER_VERIFIED", "ADJUDICATED", "EXPERT"}
_CANDIDATE_TRANSITIONS = {
    "UNVERIFIED": {"REVIEWER_VERIFIED", "EXPERT", "ADJUDICATED"},
    "REVIEWER_VERIFIED": {"EXPERT", "ADJUDICATED"},
    "EXPERT": {"ADJUDICATED"},
    "ADJUDICATED": set(),
}
_SAFE_REFERENCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_ROI_STATUSES = {"MODEL", "EXPERT", "ADJUDICATED"}
_PECTORAL = {"EXCLUDED", "RETAINED", "NOT_APPLICABLE", "REVIEW_REQUIRED", "NOT_ASSESSED"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _npy_bytes(array: np.ndarray) -> bytes:
    buffer = BytesIO()
    np.save(buffer, np.asarray(array), allow_pickle=False)
    return buffer.getvalue()


def _load_npy(payload: bytes) -> np.ndarray:
    try:
        return np.load(BytesIO(payload), allow_pickle=False)
    except Exception as exc:
        raise ValueError("Stored numerical artifact is corrupt or unsupported.") from exc


def _require_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError(f"{field} must be a lowercase SHA-256/HMAC-SHA256 value.")
    return value


class PlatformStore:
    """SQLite metadata registry plus content-addressed local artifact storage."""

    privacy_scope = "LOCAL_RESTRICTED"

    def __init__(self, data_root: str | Path, *, code_commit: str = "UNPINNED_LOCAL",
                 environment_id: str = "LOCAL_UNPINNED") -> None:
        root = Path(data_root).expanduser().resolve()
        repository_root = Path(__file__).resolve().parents[1]
        if root == repository_root or repository_root in root.parents:
            raise ValueError("OP_DATA_ROOT must be outside the Git checkout.")
        if not root.is_absolute():
            raise ValueError("OP_DATA_ROOT must be an absolute path.")
        self.root = root
        self.artifact_root = root / "artifacts"
        self.run_root = root / "runs"
        self.db_path = root / "platform.sqlite3"
        self.code_commit = code_commit
        self.environment_id = environment_id
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        self.run_root.mkdir(parents=True, exist_ok=True)
        self._restrict_permissions(self.root)
        self._initialize()

    @staticmethod
    def _restrict_permissions(path: Path) -> None:
        if os.name != "nt":
            try:
                path.chmod(0o700)
            except OSError:
                pass

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS datasets (
                    dataset_id TEXT NOT NULL,
                    dataset_version TEXT NOT NULL,
                    access_basis_id TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    patient_group_manifest_sha256 TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    patient_groups_json TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    PRIMARY KEY(dataset_id, dataset_version)
                );
                CREATE TABLE IF NOT EXISTS images (
                    image_sha256 TEXT PRIMARY KEY,
                    image_key TEXT NOT NULL UNIQUE,
                    dataset_id TEXT NOT NULL,
                    dataset_version TEXT NOT NULL,
                    subject_key TEXT NOT NULL,
                    study_key TEXT NOT NULL,
                    partition_name TEXT NOT NULL,
                    dicom_artifact_ref TEXT NOT NULL,
                    pixel_artifact_ref TEXT NOT NULL,
                    pixel_array_sha256 TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    qc_json TEXT NOT NULL,
                    roi_status TEXT,
                    roi_artifact_ref TEXT,
                    roi_sha256 TEXT,
                    pectoral_exclusion_status TEXT,
                    created_utc TEXT NOT NULL,
                    FOREIGN KEY(dataset_id, dataset_version)
                        REFERENCES datasets(dataset_id, dataset_version)
                );
                CREATE INDEX IF NOT EXISTS idx_images_subject
                    ON images(dataset_id, dataset_version, subject_key);
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_key TEXT PRIMARY KEY,
                    source_image_sha256 TEXT NOT NULL,
                    geometry_type TEXT NOT NULL,
                    bbox_json TEXT,
                    mask_artifact_ref TEXT,
                    mask_sha256 TEXT,
                    verification_status TEXT NOT NULL,
                    verification_source_id TEXT,
                    annotator_key TEXT,
                    created_utc TEXT NOT NULL,
                    FOREIGN KEY(source_image_sha256) REFERENCES images(image_sha256)
                );
                CREATE TABLE IF NOT EXISTS candidate_verification_events (
                    event_id TEXT PRIMARY KEY,
                    candidate_key TEXT NOT NULL,
                    event_sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    previous_status TEXT,
                    new_status TEXT NOT NULL,
                    verification_source_id TEXT,
                    annotator_key TEXT,
                    previous_event_id TEXT,
                    event_hash TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    UNIQUE(candidate_key, event_sequence),
                    FOREIGN KEY(candidate_key) REFERENCES candidates(candidate_key)
                );
                CREATE INDEX IF NOT EXISTS idx_candidate_verification_events
                    ON candidate_verification_events(candidate_key, event_sequence);
                CREATE TRIGGER IF NOT EXISTS candidate_verification_events_no_update
                    BEFORE UPDATE ON candidate_verification_events
                    BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_CANDIDATE_VERIFICATION_EVENT'); END;
                CREATE TRIGGER IF NOT EXISTS candidate_verification_events_no_delete
                    BEFORE DELETE ON candidate_verification_events
                    BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_CANDIDATE_VERIFICATION_EVENT'); END;
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    result_path TEXT NOT NULL,
                    result_sha256 TEXT NOT NULL,
                    image_sha256 TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    FOREIGN KEY(image_sha256) REFERENCES images(image_sha256)
                );
                CREATE TABLE IF NOT EXISTS experiments (
                    idempotency_key TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL UNIQUE,
                    registry_revision TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    created_utc TEXT NOT NULL
                );
                """
            )
            # Existing candidate rows predate the append-only verification ledger.
            # Preserve their recorded state as a baseline; never invent reviewer history.
            legacy_candidates = db.execute(
                """SELECT c.* FROM candidates c
                   WHERE NOT EXISTS (
                       SELECT 1 FROM candidate_verification_events e
                       WHERE e.candidate_key=c.candidate_key
                   )"""
            ).fetchall()
            for candidate in legacy_candidates:
                self._append_candidate_event(
                    db,
                    candidate_key=candidate["candidate_key"],
                    event_type="MIGRATION_BASELINE",
                    previous_status=None,
                    new_status=candidate["verification_status"],
                    verification_source_id=candidate["verification_source_id"],
                    annotator_key=candidate["annotator_key"],
                    created_utc=candidate["created_utc"],
                )

    def _append_candidate_event(
        self, db: sqlite3.Connection, *, candidate_key: str, event_type: str,
        previous_status: str | None, new_status: str,
        verification_source_id: str | None, annotator_key: str | None,
        created_utc: str,
    ) -> dict[str, Any]:
        payload = {
            "candidate_key": candidate_key,
            "event_type": event_type,
            "previous_status": previous_status,
            "new_status": new_status,
            "verification_source_id": verification_source_id,
            "annotator_key": annotator_key,
        }
        event_id = sha256_json(payload)
        existing = db.execute(
            "SELECT * FROM candidate_verification_events WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if existing:
            return dict(existing)
        tail = db.execute(
            """SELECT event_id,event_sequence FROM candidate_verification_events
               WHERE candidate_key=? ORDER BY event_sequence DESC LIMIT 1""",
            (candidate_key,),
        ).fetchone()
        sequence = int(tail["event_sequence"]) + 1 if tail else 1
        previous_event_id = tail["event_id"] if tail else None
        event_hash = sha256_json({
            "event_id": event_id,
            "event_sequence": sequence,
            "previous_event_id": previous_event_id,
        })
        db.execute(
            """INSERT INTO candidate_verification_events (
                event_id,candidate_key,event_sequence,event_type,previous_status,
                new_status,verification_source_id,annotator_key,previous_event_id,
                event_hash,created_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                event_id, candidate_key, sequence, event_type, previous_status,
                new_status, verification_source_id, annotator_key,
                previous_event_id, event_hash, created_utc,
            ),
        )
        return {
            **payload,
            "event_id": event_id,
            "event_sequence": sequence,
            "previous_event_id": previous_event_id,
            "event_hash": event_hash,
            "created_utc": created_utc,
        }

    def _put_artifact(self, payload: bytes) -> tuple[str, str]:
        if not isinstance(payload, bytes):
            raise TypeError("Artifact payload must be bytes.")
        digest = hashlib.sha256(payload).hexdigest()
        relative = PurePosixPath("artifacts") / digest[:2] / digest
        target = self.root.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._restrict_permissions(target.parent)
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise RuntimeError("Content-addressed artifact collision/corruption.")
        else:
            fd, temporary = tempfile.mkstemp(prefix=".artifact-", dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
                if os.name != "nt":
                    target.chmod(0o600)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return digest, relative.as_posix()

    def _read_artifact(self, relative: str) -> bytes:
        candidate = PurePosixPath(relative)
        if candidate.is_absolute() or ".." in candidate.parts or "\\" in relative:
            raise ValueError("Artifact reference is not confined to the platform data root.")
        path = self.root.joinpath(*candidate.parts).resolve()
        if self.root not in path.parents or not path.is_file():
            raise FileNotFoundError("Referenced local artifact does not exist.")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != path.name:
            raise RuntimeError("Stored content-addressed artifact failed SHA-256 integrity verification.")
        return payload

    # ------------------------------------------------------------------
    # Module 01 — dataset catalogue, access basis, patient group manifest.
    # ------------------------------------------------------------------
    def register_dataset(self, dataset_manifest: dict[str, Any],
                         patient_group_manifest: dict[str, Any]) -> dict[str, Any]:
        required_dataset = {"dataset_id", "dataset_version", "source_id", "license_id", "access_basis_id"}
        required_groups = {"dataset_id", "dataset_version", "grouping_method", "groups"}
        if not isinstance(dataset_manifest, dict) or set(dataset_manifest) != required_dataset:
            raise ValueError(f"Dataset manifest must contain exactly {sorted(required_dataset)}.")
        if not isinstance(patient_group_manifest, dict) or set(patient_group_manifest) != required_groups:
            raise ValueError(f"Patient-group manifest must contain exactly {sorted(required_groups)}.")
        for key in required_dataset:
            if not isinstance(dataset_manifest[key], str) or not dataset_manifest[key].strip():
                raise ValueError(f"Dataset manifest field {key} must be a non-empty string.")
        dataset_id = dataset_manifest["dataset_id"]
        version = dataset_manifest["dataset_version"]
        if patient_group_manifest["dataset_id"] != dataset_id or patient_group_manifest["dataset_version"] != version:
            raise ValueError("Dataset and patient-group manifest identities do not match.")
        if patient_group_manifest["grouping_method"] != "HMAC-SHA256_V1":
            raise ValueError("Patient grouping must use the declared HMAC-SHA256_V1 method.")
        groups = patient_group_manifest["groups"]
        if not isinstance(groups, list) or not groups:
            raise ValueError("Patient-group manifest must contain at least one subject group.")
        normalized_groups: dict[str, str] = {}
        for item in groups:
            if not isinstance(item, dict) or set(item) != {"subject_key", "partition"}:
                raise ValueError("Each patient group must contain only subject_key and partition.")
            subject_key = _require_hash(item["subject_key"], "subject_key")
            partition = item["partition"]
            if partition not in _PARTITIONS:
                raise ValueError(f"Unsupported patient partition: {partition}")
            if subject_key in normalized_groups:
                raise ValueError("Duplicate subject_key in patient-group manifest.")
            normalized_groups[subject_key] = partition
        manifest_hash = sha256_json(dataset_manifest)
        groups_hash = sha256_json(patient_group_manifest)
        created = utc_now()
        with self._connect() as db:
            existing = db.execute(
                "SELECT * FROM datasets WHERE dataset_id=? AND dataset_version=?",
                (dataset_id, version),
            ).fetchone()
            if existing:
                if existing["manifest_sha256"] != manifest_hash or existing["patient_group_manifest_sha256"] != groups_hash:
                    raise ValueError("DATASET_VERSION_IMMUTABLE_CONFLICT")
                return {
                    "status": "ALREADY_REGISTERED", "dataset_id": dataset_id,
                    "dataset_version": version, "manifest_sha256": manifest_hash,
                    "patient_group_manifest_sha256": groups_hash,
                    "subject_count": len(normalized_groups),
                }
            db.execute(
                """INSERT INTO datasets VALUES (?,?,?,?,?,?,?,?)""",
                (dataset_id, version, dataset_manifest["access_basis_id"], manifest_hash,
                 groups_hash, canonical_json(dataset_manifest), canonical_json(normalized_groups), created),
            )
        return {
            "status": "REGISTERED", "dataset_id": dataset_id, "dataset_version": version,
            "manifest_sha256": manifest_hash, "patient_group_manifest_sha256": groups_hash,
            "subject_count": len(normalized_groups),
        }

    def get_dataset(self, dataset_id: str, dataset_version: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM datasets WHERE dataset_id=? AND dataset_version=?",
                (dataset_id, dataset_version),
            ).fetchone()
        if not row:
            raise KeyError("DATASET_NOT_FOUND")
        return dict(row)

    # ------------------------------------------------------------------
    # Module 02 — native DICOM decoding, QC and geometry/ROI registration.
    # ------------------------------------------------------------------
    def ingest_dicom(self, dicom_bytes: bytes, metadata: dict[str, Any]) -> dict[str, Any]:
        required = {"dataset_id", "dataset_version", "subject_key", "study_key"}
        if not isinstance(metadata, dict) or set(metadata) != required:
            raise ValueError(f"Image-ingest metadata must contain exactly {sorted(required)}.")
        subject_key = _require_hash(metadata["subject_key"], "subject_key")
        study_key = _require_hash(metadata["study_key"], "study_key")
        dataset = self.get_dataset(metadata["dataset_id"], metadata["dataset_version"])
        groups = json.loads(dataset["patient_groups_json"])
        if subject_key not in groups:
            raise ValueError("SUBJECT_NOT_IN_REGISTERED_PATIENT_GROUP_MANIFEST")
        decoded = decode_mammography_dicom(dicom_bytes)
        image_sha = hashlib.sha256(dicom_bytes).hexdigest()
        image_key = hashlib.sha256(
            f"{metadata['dataset_id']}:{metadata['dataset_version']}:{image_sha}".encode()
        ).hexdigest()
        pixel_sha = array_sha256(decoded.pixels)
        dicom_artifact_sha, dicom_ref = self._put_artifact(dicom_bytes)
        pixel_artifact_sha, pixel_ref = self._put_artifact(_npy_bytes(decoded.pixels))
        if dicom_artifact_sha != image_sha:
            raise RuntimeError("Original DICOM hash mismatch during artifact persistence.")
        if groups[subject_key] not in _PARTITIONS:
            raise ValueError("Patient partition is invalid.")
        created = utc_now()
        with self._connect() as db:
            existing = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha,)).fetchone()
            if existing:
                if (
                    existing["dataset_id"] != metadata["dataset_id"]
                    or existing["dataset_version"] != metadata["dataset_version"]
                    or existing["subject_key"] != subject_key
                ):
                    raise ValueError("IMAGE_HASH_ALREADY_BOUND_TO_DIFFERENT_DATASET_OR_SUBJECT")
                return self._image_response(dict(existing), idempotent=True)
            db.execute(
                """INSERT INTO images (
                    image_sha256,image_key,dataset_id,dataset_version,subject_key,study_key,
                    partition_name,dicom_artifact_ref,pixel_artifact_ref,pixel_array_sha256,
                    metadata_json,qc_json,roi_status,roi_artifact_ref,roi_sha256,
                    pectoral_exclusion_status,created_utc
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (image_sha, image_key, metadata["dataset_id"], metadata["dataset_version"],
                 subject_key, study_key, groups[subject_key], dicom_ref, pixel_ref, pixel_sha,
                 canonical_json(decoded.metadata), canonical_json(decoded.qc), None, None, None, None, created),
            )
            row = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha,)).fetchone()
        return self._image_response(dict(row), idempotent=False)

    @staticmethod
    def _image_response(row: dict[str, Any], *, idempotent: bool) -> dict[str, Any]:
        metadata = json.loads(row["metadata_json"])
        qc = json.loads(row["qc_json"])
        return {
            "status": "ALREADY_INGESTED" if idempotent else "INGESTED",
            "image_sha256": row["image_sha256"],
            "image_key": row["image_key"],
            "dataset_id": row["dataset_id"],
            "dataset_version": row["dataset_version"],
            "partition": row["partition_name"],
            "rows": metadata["rows"], "columns": metadata["columns"],
            "modality": metadata["modality"], "view_position": metadata["view_position"],
            "laterality": metadata["laterality"], "qc": qc,
            "roi_status": row["roi_status"],
        }

    def get_image(self, image_sha256: str) -> dict[str, Any]:
        _require_hash(image_sha256, "image_sha256")
        with self._connect() as db:
            row = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha256,)).fetchone()
        if not row:
            raise KeyError("IMAGE_NOT_FOUND")
        response = self._image_response(dict(row), idempotent=True)
        response["status"] = "FOUND"
        return response

    def attach_breast_roi(self, image_sha256: str, mask: np.ndarray, *,
                          status: str, provenance: str,
                          pectoral_exclusion_status: str,
                          annotator_key: str | None = None) -> dict[str, Any]:
        image_sha256 = _require_hash(image_sha256, "image_sha256")
        if status not in _ROI_STATUSES:
            raise ValueError("Unsupported breast ROI status.")
        if pectoral_exclusion_status not in _PECTORAL:
            raise ValueError("Unsupported pectoral_exclusion_status.")
        if not isinstance(provenance, str) or not provenance.strip():
            raise ValueError("ROI provenance is required.")
        if status in {"EXPERT", "ADJUDICATED"}:
            _require_hash(annotator_key, "annotator_key")
        with self._connect() as db:
            image = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha256,)).fetchone()
        if not image:
            raise KeyError("IMAGE_NOT_FOUND")
        metadata = json.loads(image["metadata_json"])
        value = np.asarray(mask)
        if value.ndim != 2 or value.shape != (metadata["rows"], metadata["columns"]):
            raise ValueError("ROI_GEOMETRY_MISMATCH")
        if not np.isin(value, [0, 1, False, True]).all():
            raise ValueError("ROI_MASK_MUST_BE_BINARY")
        normalized = np.asarray(value, dtype=np.uint8)
        if not normalized.any():
            raise ValueError("ROI_MASK_IS_EMPTY")
        pixels = _load_npy(self._read_artifact(image["pixel_artifact_ref"]))
        padding_value = metadata.get("pixel_padding_value")
        padding_limit = metadata.get("pixel_padding_range_limit")
        if padding_value is not None:
            lower = min(padding_value, padding_limit if padding_limit is not None else padding_value)
            upper = max(padding_value, padding_limit if padding_limit is not None else padding_value)
            padding_mask = (pixels >= lower) & (pixels <= upper)
            if np.any(normalized.astype(bool) & padding_mask):
                raise ValueError("ROI_INCLUDES_DICOM_PIXEL_PADDING")
        digest = array_sha256(normalized)
        _, artifact_ref = self._put_artifact(_npy_bytes(normalized))
        with self._connect() as db:
            db.execute(
                """UPDATE images SET roi_status=?,roi_artifact_ref=?,roi_sha256=?,
                   pectoral_exclusion_status=? WHERE image_sha256=?""",
                (status, artifact_ref, digest, pectoral_exclusion_status, image_sha256),
            )
        return {
            "status": "ROI_REGISTERED", "image_sha256": image_sha256,
            "roi_sha256": digest, "roi_status": status,
            "pectoral_exclusion_status": pectoral_exclusion_status,
        }

    # ------------------------------------------------------------------
    # Module 03 — candidate/lesion reference registry, not a detector.
    # ------------------------------------------------------------------
    def register_candidate(self, image_sha256: str, *, geometry_type: str,
                           verification_status: str = "UNVERIFIED",
                           bbox_xyxy: list[float] | None = None,
                           mask: np.ndarray | None = None,
                           verification_source_id: str | None = None,
                           annotator_key: str | None = None) -> dict[str, Any]:
        image_sha256 = _require_hash(image_sha256, "image_sha256")
        if verification_status != "UNVERIFIED" or verification_source_id is not None or annotator_key is not None:
            raise ValueError(
                "CANDIDATE_CREATION_MUST_START_UNVERIFIED; use the verification-events endpoint."
            )
        with self._connect() as db:
            row = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha256,)).fetchone()
        if not row:
            raise KeyError("IMAGE_NOT_FOUND")
        metadata = json.loads(row["metadata_json"])
        mask_ref = None
        mask_sha = None
        normalized_bbox = None
        if geometry_type == "BBOX_2D":
            if bbox_xyxy is None or len(bbox_xyxy) != 4 or mask is not None:
                raise ValueError("BBOX_2D candidate requires bbox_xyxy only.")
            x0, y0, x1, y1 = [float(v) for v in bbox_xyxy]
            if not np.isfinite([x0, y0, x1, y1]).all():
                raise ValueError("Candidate bbox must be finite.")
            if not (0 <= x0 < x1 <= metadata["columns"] and 0 <= y0 < y1 <= metadata["rows"]):
                raise ValueError("CANDIDATE_BBOX_OUT_OF_IMAGE_BOUNDS")
            normalized_bbox = [x0, y0, x1, y1]
        elif geometry_type == "MASK_2D":
            if mask is None or bbox_xyxy is not None:
                raise ValueError("MASK_2D candidate requires mask only.")
            value = np.asarray(mask)
            if value.shape != (metadata["rows"], metadata["columns"]) or not np.isin(value, [0, 1, False, True]).all():
                raise ValueError("CANDIDATE_MASK_GEOMETRY_OR_VALUES_INVALID")
            normalized_mask = np.asarray(value, dtype=np.uint8)
            if not normalized_mask.any():
                raise ValueError("CANDIDATE_MASK_IS_EMPTY")
            pixels = _load_npy(self._read_artifact(row["pixel_artifact_ref"]))
            padding_value = metadata.get("pixel_padding_value")
            padding_limit = metadata.get("pixel_padding_range_limit")
            if padding_value is not None:
                lower = min(padding_value, padding_limit if padding_limit is not None else padding_value)
                upper = max(padding_value, padding_limit if padding_limit is not None else padding_value)
                padding_mask = (pixels >= lower) & (pixels <= upper)
                if np.any(normalized_mask.astype(bool) & padding_mask):
                    raise ValueError("CANDIDATE_MASK_INCLUDES_DICOM_PIXEL_PADDING")
            mask_sha = array_sha256(normalized_mask)
            _, mask_ref = self._put_artifact(_npy_bytes(normalized_mask))
        else:
            raise ValueError("Candidate geometry_type must be BBOX_2D or MASK_2D.")
        identity = {
            "source_image_sha256": image_sha256, "geometry_type": geometry_type,
            "bbox_xyxy": normalized_bbox, "mask_sha256": mask_sha,
            "verification_status": verification_status,
            "verification_source_id": verification_source_id,
        }
        candidate_key = sha256_json(identity)
        created = utc_now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT OR IGNORE INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (candidate_key, image_sha256, geometry_type,
                 canonical_json(normalized_bbox) if normalized_bbox is not None else None,
                 mask_ref, mask_sha, verification_status, None, None, created),
            )
            has_events = db.execute(
                "SELECT 1 FROM candidate_verification_events WHERE candidate_key=? LIMIT 1",
                (candidate_key,),
            ).fetchone()
            if not has_events:
                self._append_candidate_event(
                    db,
                    candidate_key=candidate_key,
                    event_type="CREATED",
                    previous_status=None,
                    new_status="UNVERIFIED",
                    verification_source_id=None,
                    annotator_key=None,
                    created_utc=created,
                )
        return {
            "status": "REGISTERED", "candidate_key": candidate_key,
            "source_image_sha256": image_sha256,
            "verification_status": verification_status, "geometry_type": geometry_type,
            "bbox_xyxy": normalized_bbox, "mask_sha256": mask_sha,
        }


    def record_candidate_verification(
        self, candidate_key: str, *, expected_current_status: str,
        verification_status: str, verification_source_id: str,
        annotator_key: str,
    ) -> dict[str, Any]:
        """Append a verified state transition with optimistic concurrency control."""
        candidate_key = _require_hash(candidate_key, "candidate_key")
        if expected_current_status not in _VERIFICATION:
            raise ValueError("expected_current_status is unsupported.")
        if verification_status not in _VERIFICATION or verification_status == "UNVERIFIED":
            raise ValueError("verification_status must be a verified state.")
        if not isinstance(verification_source_id, str) or not _SAFE_REFERENCE_ID.fullmatch(verification_source_id):
            raise ValueError("verification_source_id must be an opaque non-PHI reference token.")
        annotator_key = _require_hash(annotator_key, "annotator_key")

        request_payload = {
            "candidate_key": candidate_key,
            "event_type": "VERIFICATION",
            "previous_status": expected_current_status,
            "new_status": verification_status,
            "verification_source_id": verification_source_id,
            "annotator_key": annotator_key,
        }
        event_id = sha256_json(request_payload)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute(
                "SELECT verification_status FROM candidates WHERE candidate_key=?",
                (candidate_key,),
            ).fetchone()
            if not candidate:
                raise KeyError("CANDIDATE_NOT_FOUND")

            # A retry of the same request remains idempotent even after a later
            # adjudication has advanced the current state.
            existing = db.execute(
                "SELECT * FROM candidate_verification_events WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if existing:
                return {"status": "ALREADY_RECORDED", **dict(existing)}

            current_status = candidate["verification_status"]
            if current_status != expected_current_status:
                raise ValueError(
                    "CANDIDATE_VERIFICATION_CONFLICT: expected current state does not match."
                )
            if verification_status not in _CANDIDATE_TRANSITIONS[current_status]:
                raise ValueError(
                    f"CANDIDATE_VERIFICATION_TRANSITION_INVALID: {current_status} -> {verification_status}."
                )

            event = self._append_candidate_event(
                db,
                candidate_key=candidate_key,
                event_type="VERIFICATION",
                previous_status=current_status,
                new_status=verification_status,
                verification_source_id=verification_source_id,
                annotator_key=annotator_key,
                created_utc=utc_now(),
            )
            updated = db.execute(
                """UPDATE candidates
                   SET verification_status=?, verification_source_id=?, annotator_key=?
                   WHERE candidate_key=? AND verification_status=?""",
                (
                    verification_status, verification_source_id, annotator_key,
                    candidate_key, current_status,
                ),
            ).rowcount
            if updated != 1:
                raise ValueError("CANDIDATE_VERIFICATION_CONFLICT: candidate state changed concurrently.")
        return {"status": "VERIFIED", **event}

    def get_candidate_verification_events(self, candidate_key: str) -> dict[str, Any]:
        candidate_key = _require_hash(candidate_key, "candidate_key")
        with self._connect() as db:
            candidate = db.execute(
                "SELECT verification_status FROM candidates WHERE candidate_key=?",
                (candidate_key,),
            ).fetchone()
            if not candidate:
                raise KeyError("CANDIDATE_NOT_FOUND")
            rows = db.execute(
                """SELECT * FROM candidate_verification_events
                   WHERE candidate_key=? ORDER BY event_sequence ASC""",
                (candidate_key,),
            ).fetchall()

        events: list[dict[str, Any]] = []
        previous_event_id: str | None = None
        for expected_sequence, row in enumerate(rows, start=1):
            item = dict(row)
            payload = {
                "candidate_key": item["candidate_key"],
                "event_type": item["event_type"],
                "previous_status": item["previous_status"],
                "new_status": item["new_status"],
                "verification_source_id": item["verification_source_id"],
                "annotator_key": item["annotator_key"],
            }
            if item["event_sequence"] != expected_sequence or item["previous_event_id"] != previous_event_id:
                raise RuntimeError("CANDIDATE_VERIFICATION_CHAIN_INTEGRITY_FAILURE")
            if sha256_json(payload) != item["event_id"]:
                raise RuntimeError("CANDIDATE_VERIFICATION_EVENT_HASH_MISMATCH")
            expected_hash = sha256_json({
                "event_id": item["event_id"],
                "event_sequence": item["event_sequence"],
                "previous_event_id": item["previous_event_id"],
            })
            if expected_hash != item["event_hash"]:
                raise RuntimeError("CANDIDATE_VERIFICATION_CHAIN_HASH_MISMATCH")
            previous_event_id = item["event_id"]
            events.append(item)
        return {
            "candidate_key": candidate_key,
            "current_verification_status": candidate["verification_status"],
            "event_count": len(events),
            "events": events,
        }

    # ------------------------------------------------------------------
    # Module 01/02/03 -> 04 bridge.
    # ------------------------------------------------------------------
    def load_tc04_input(self, image_sha256: str, *, allow_qc_warning: bool = False,
                        require_physical_geometry: bool = False) -> Any:
        image_sha256 = _require_hash(image_sha256, "image_sha256")
        with self._connect() as db:
            image = db.execute("SELECT * FROM images WHERE image_sha256=?", (image_sha256,)).fetchone()
            if not image:
                raise KeyError("IMAGE_NOT_FOUND")
            dataset = db.execute(
                "SELECT * FROM datasets WHERE dataset_id=? AND dataset_version=?",
                (image["dataset_id"], image["dataset_version"]),
            ).fetchone()
            candidates = db.execute(
                "SELECT * FROM candidates WHERE source_image_sha256=? ORDER BY candidate_key",
                (image_sha256,),
            ).fetchall()
        if not image["roi_artifact_ref"] or not image["roi_sha256"] or not image["roi_status"]:
            raise ValueError("MODULE02_BREAST_ROI_MISSING")
        metadata = json.loads(image["metadata_json"])
        qc = json.loads(image["qc_json"])
        groups = json.loads(dataset["patient_groups_json"])
        dataset_manifest = json.loads(dataset["manifest_json"])
        pixels = _load_npy(self._read_artifact(image["pixel_artifact_ref"]))
        roi = _load_npy(self._read_artifact(image["roi_artifact_ref"]))
        patient_manifest_hash = dataset["patient_group_manifest_sha256"]
        preproc_hash = hashlib.sha256(b"DICOM_NATIVE_NO_RESAMPLE_V1").hexdigest()
        candidate_refs: list[dict[str, Any]] = []
        for candidate in candidates:
            if candidate["geometry_type"] == "MASK_2D":
                candidate_mask = _load_npy(self._read_artifact(candidate["mask_artifact_ref"]))
                if candidate_mask.shape != pixels.shape or not np.isin(candidate_mask, [0, 1, False, True]).all():
                    raise ValueError("MODULE03_CANDIDATE_MASK_GEOMETRY_OR_VALUES_INVALID")
                if array_sha256(np.asarray(candidate_mask, dtype=np.uint8)) != candidate["mask_sha256"]:
                    raise ValueError("MODULE03_CANDIDATE_MASK_HASH_MISMATCH")
            ref = {
                "producer_module": "03",
                "candidate_key": candidate["candidate_key"],
                "source_image_sha256": image_sha256,
                "verification_status": candidate["verification_status"],
                "geometry_type": candidate["geometry_type"],
            }
            if candidate["geometry_type"] == "BBOX_2D":
                ref["bbox_xyxy"] = json.loads(candidate["bbox_json"])
            else:
                ref["mask_ref"] = candidate["mask_artifact_ref"]
                ref["mask_sha256"] = candidate["mask_sha256"]
            candidate_refs.append(ref)
        manifest = {
            "schema_version": "1.0.0",
            "contract_id": "OP-TC04-UPSTREAM-INPUT",
            "dataset": {
                "producer_module": "01",
                "dataset_id": image["dataset_id"],
                "dataset_version": image["dataset_version"],
                "access_basis_id": dataset["access_basis_id"],
                "manifest_sha256": dataset["manifest_sha256"],
                "patient_group_manifest_sha256": patient_manifest_hash,
                "partition": image["partition_name"],
            },
            "image": {
                "producer_module": "02",
                "subject_key": image["subject_key"],
                "study_key": image["study_key"],
                "image_key": image["image_key"],
                "image_sha256": image_sha256,
                "decoded_pixel_array_sha256": image["pixel_array_sha256"],
                "modality": metadata["modality"],
                "view_position": metadata["view_position"],
                "laterality": metadata["laterality"],
                "source_image_type": metadata["source_image_type"],
                "rows": metadata["rows"], "columns": metadata["columns"],
            },
            "image_qc": {
                "producer_module": "02",
                "status": qc["status"],
                "reason_codes": qc["reason_codes"],
            },
            "breast_roi": {
                "producer_module": "02",
                "status": image["roi_status"],
                "mask_ref": image["roi_artifact_ref"],
                "mask_sha256": image["roi_sha256"],
                "provenance": "MODULE02_LOCAL_ROI_REGISTRY",
                "pectoral_exclusion_status": image["pectoral_exclusion_status"] or "NOT_ASSESSED",
            },
            "pixel_spacing": {
                "row_mm": metadata["pixel_spacing_row_mm"],
                "column_mm": metadata["pixel_spacing_column_mm"],
                "validated": metadata["pixel_spacing_validated"],
                "source_tag": metadata["pixel_spacing_source_tag"],
            },
            "preprocessing": {
                "producer_module": "02",
                "preprocessing_id": "DICOM_NATIVE_NO_RESAMPLE_V1",
                "config_sha256": preproc_hash,
            },
            "candidate_references": candidate_refs,
        }
        return validate_tc04_input_bundle(
            manifest, pixels, roi,
            allow_qc_warning=allow_qc_warning,
            require_physical_geometry=require_physical_geometry,
        )

    # ------------------------------------------------------------------
    # Module 05 — immutable local experiment registry and receipt.
    # ------------------------------------------------------------------
    def register_experiment_event(self, event: dict[str, Any]) -> dict[str, Any]:
        validate_contract(event, "experiment-registry-ingest.v1.schema.json")
        payload = event["payload"]
        identity = {
            "event_schema": event["event_schema"],
            "source_module": event["source_module"],
            "target_module": event["target_module"],
            "dataset_id": payload["dataset_id"],
            "dataset_version": payload["dataset_version"],
            "code_commit": payload["code_commit"],
            "environment_id": payload["environment_id"],
            "split_manifest_sha256": payload["split_manifest_sha256"],
            "task_results": payload["task_results"],
        }
        expected_key = sha256_json(identity)
        if expected_key != event["idempotency_key"]:
            raise ValueError("EXPERIMENT_IDEMPOTENCY_KEY_DOES_NOT_BIND_TO_CONTENT")
        encoded = canonical_json(event)
        payload_encoded = canonical_json(payload)
        revision = hashlib.sha256(payload_encoded.encode("utf-8")).hexdigest()
        created = utc_now()
        status = "REGISTERED"
        with self._connect() as db:
            existing = db.execute(
                "SELECT * FROM experiments WHERE idempotency_key=?",
                (event["idempotency_key"],),
            ).fetchone()
            if existing:
                previous = json.loads(existing["event_json"])
                if canonical_json(previous["payload"]) != payload_encoded:
                    raise ValueError("IDEMPOTENCY_KEY_REUSE_WITH_DIFFERENT_CONTENT")
                status = "ALREADY_REGISTERED"
                revision = existing["registry_revision"]
                created = existing["created_utc"]
            else:
                db.execute(
                    "INSERT INTO experiments VALUES (?,?,?,?,?)",
                    (event["idempotency_key"], payload["experiment_id"], revision, encoded, created),
                )
        receipt = {
            "receipt_schema": "OP-EXPERIMENT-REGISTRY-RECEIPT-1.0.0",
            "accepted": True,
            "status": status,
            "idempotency_key": event["idempotency_key"],
            "experiment_id": payload["experiment_id"],
            "registry_id": "ONCOPRECISION_LOCAL_SQLITE",
            "registry_revision": revision,
            "privacy_scope": "LOCAL_RESTRICTED",
            "created_utc": created,
        }
        validate_contract(receipt, "tc04-module05-registry-receipt.v1.schema.json")
        return receipt

    def get_experiment_event(self, idempotency_key: str) -> dict[str, Any]:
        _require_hash(idempotency_key, "idempotency_key")
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM experiments WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
        if not row:
            raise KeyError("EXPERIMENT_NOT_FOUND")
        return json.loads(row["event_json"])

    # ------------------------------------------------------------------
    # Module 04 execution and durable research run artifacts.
    # ------------------------------------------------------------------
    def execute_fcm(self, image_sha256: str, *, allow_qc_warning: bool = False,
                    config_values: dict[str, Any] | None = None,
                    seeds: tuple[int, ...] = (42, 43, 44),
                    perturbation_std: float = 0.005) -> dict[str, Any]:
        from dataclasses import asdict
        from uuid import uuid4
        from bcqe.fcm import FCMConfig
        from bcqe.integration import run_fcm_from_validated_input

        validated = self.load_tc04_input(image_sha256, allow_qc_warning=allow_qc_warning)
        config_data = dict(config_values or {})
        allowed = set(FCMConfig.__dataclass_fields__)
        unknown = set(config_data) - allowed
        if unknown:
            raise ValueError(f"Unknown FCM config fields: {sorted(unknown)}")
        config = FCMConfig(**config_data)
        config.validate()
        result, stability = run_fcm_from_validated_input(
            validated, config=config, seeds=seeds,
            perturbation_std=perturbation_std,
        )
        config_payload = {
            "fcm_config": asdict(config),
            "seeds": list(seeds),
            "perturbation_std": perturbation_std,
            "input_array_sha256": validated.manifest["image"]["decoded_pixel_array_sha256"],
            "roi_sha256": validated.manifest["breast_roi"]["mask_sha256"],
        }
        config_hash = sha256_json(config_payload)
        run_id = str(uuid4())
        image_key = validated.manifest["image"]["image_key"]
        result_dir = self.run_root / run_id / f"image_{image_key[:16]}"
        result_dir.mkdir(parents=True, exist_ok=False)
        self._restrict_permissions(result_dir)
        cluster_path = result_dir / "cluster_map.npy"
        membership_path = result_dir / "membership_maps.npy"
        entropy_path = result_dir / "entropy_map.npy"
        ambiguity_path = result_dir / "ambiguity_mask.npy"
        for path, array in (
            (cluster_path, result.cluster_map),
            (membership_path, result.membership_maps),
            (entropy_path, result.entropy_map),
            (ambiguity_path, result.ambiguous_mask),
        ):
            payload = _npy_bytes(array)
            path.write_bytes(payload)
            if os.name != "nt":
                path.chmod(0o600)
        metrics = {
            key: value for key, value in stability.items()
            if isinstance(value, (str, int, float, bool)) or value is None
        }
        result_input = validated.result_context_fields()
        result_payload = {
            "schema_version": "1.0.0",
            "contract_id": "OP-TC04",
            "run_id": run_id,
            "task_id": "TC04-FCM-001",
            "method_id": "TC04_FCM_INTENSITY_ONLY_B0_1.1.0",
            "status": "COMPLETED",
            **result_input,
            "provenance": {
                "code_commit": self.code_commit,
                "config_sha256": config_hash,
                "environment_id": self.environment_id,
                "model_sha256": None,
                "reference_mask_sha256": None,
                "split_manifest_sha256": validated.manifest["dataset"]["patient_group_manifest_sha256"],
                "random_seed": int(seeds[0]),
            },
            "artifacts": {
                "cluster_map": {
                    "cluster_map_ref": cluster_path.name,
                    "membership_map_ref": membership_path.name,
                    "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
                    "n_clusters": int(config.n_clusters),
                    "config_sha256": config_hash,
                    "cluster_reference_mapping_ref": None,
                }
            },
            "reference": {
                "kind": "NONE", "reference_id": None,
                "reader_count": None, "adjudication_status": "NOT_APPLICABLE",
            },
            "evaluation": {
                "scope": "EXPLORATORY_NO_REFERENCE",
                "metrics": metrics,
                "confidence_intervals": {},
                "denominator": int(validated.breast_roi_mask.sum()),
                "unit_of_analysis": "IMAGE",
            },
            "warnings": [
                "Exploratory FCM intensity partitions only; cluster IDs are not anatomical tissue labels.",
                "No independent expert tissue reference was supplied; anatomical accuracy was not evaluated.",
            ],
        }
        validate_contract(result_payload, "tissue-characterization-result.schema.json")
        result_path = result_dir / "result.json"
        result_bytes = (json.dumps(result_payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        temporary = result_path.with_suffix(".json.tmp")
        temporary.write_bytes(result_bytes)
        os.replace(temporary, result_path)
        result_sha = hashlib.sha256(result_bytes).hexdigest()
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?)",
                (run_id, "TC04-FCM-001", str(result_path), result_sha, image_sha256, utc_now()),
            )
        return {
            "status": "COMPLETED", "run_id": run_id, "task_id": "TC04-FCM-001",
            "method_id": result_payload["method_id"],
            "result_sha256": result_sha, "metrics": metrics,
            "cluster_map_artifact_sha256": hashlib.sha256(cluster_path.read_bytes()).hexdigest(),
            "membership_map_artifact_sha256": hashlib.sha256(membership_path.read_bytes()).hexdigest(),
            "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
        }


    def execute_nvce(
        self, image_sha256: str, *, allow_qc_warning: bool = False,
        noise_levels: tuple[float, ...] = (0.001, 0.003, 0.005),
        random_state: int = 42,
    ) -> dict[str, Any]:
        """Extract native image descriptors on the shared TC04-normalized scale."""
        from uuid import uuid4
        from bcqe.fcm import FCMConfig, build_feature_matrix
        from bcqe.nvce import (
            catalog_payload, evaluate_nvce_perturbation_stability,
            extract_nvce_features,
        )

        validated = self.load_tc04_input(
            image_sha256, allow_qc_warning=allow_qc_warning,
        )
        if isinstance(random_state, bool) or not isinstance(random_state, int):
            raise ValueError("NVCE random_state must be an integer.")
        if not noise_levels or len(noise_levels) > 10:
            raise ValueError("NVCE requires 1 to 10 perturbation noise levels.")
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not np.isfinite(value) or value < 0 or value > 0.1
            for value in noise_levels
        ):
            raise ValueError("NVCE noise levels must be finite values in [0, 0.1].")

        # Reuse the declared FCM B0 percentile normalization; do not normalize
        # independently or convert the stored native-scale DICOM artifact.
        _, normalized, normalization = build_feature_matrix(
            validated.pixel_array,
            validated.breast_roi_mask,
            FCMConfig(feature_profile="INTENSITY_ONLY_B0"),
        )
        result = extract_nvce_features(
            normalized, validated.breast_roi_mask, cluster_map=None,
        )
        stability = evaluate_nvce_perturbation_stability(
            normalized, validated.breast_roi_mask,
            cluster_map=None,
            noise_levels=tuple(float(value) for value in noise_levels),
            random_state=random_state,
        )
        catalog = catalog_payload()
        config_payload = {
            "feature_schema_id": result["feature_schema_id"],
            "catalog_sha256": catalog["catalog_sha256"],
            "normalization": normalization,
            "noise_levels": [float(value) for value in noise_levels],
            "random_state": random_state,
            "image_sha256": validated.manifest["image"]["decoded_pixel_array_sha256"],
            "roi_sha256": validated.manifest["breast_roi"]["mask_sha256"],
        }
        config_hash = sha256_json(config_payload)
        run_id = str(uuid4())
        image_key = validated.manifest["image"]["image_key"]
        result_dir = self.run_root / run_id / f"image_{image_key[:16]}"
        result_dir.mkdir(parents=True, exist_ok=False)
        self._restrict_permissions(result_dir)
        result_payload = {
            "schema_version": "1.0.0",
            "contract_id": "OP-TC04-NVCE-RESULT",
            "run_id": run_id,
            "task_id": "TC04-NVCE-001",
            "method_id": "TC04_NVCE_IMAGE_FEATURES_1.0.0",
            "status": "COMPLETED",
            **validated.result_context_fields(),
            "feature_schema_id": result["feature_schema_id"],
            "catalog_sha256": result["catalog_sha256"],
            "catalog_feature_count": int(catalog["feature_count"]),
            "computed_feature_count": len(result["features"]),
            "computed_feature_names": result["feature_names"],
            "features": result["features"],
            "feature_definitions": result["feature_definitions"],
            "feature_semantics": result["feature_semantics"],
            "normalization": normalization,
            "stability": stability,
            "provenance": {
                "code_commit": self.code_commit,
                "config_sha256": config_hash,
                "environment_id": self.environment_id,
                "model_sha256": None,
                "reference_mask_sha256": None,
                "random_seed": random_state,
            },
            "warnings": [
                "Only image-derived descriptors were computed; FCM occupancy features require a separately recorded FCM run and are not imputed.",
                "Single-image perturbation sensitivity is not population repeatability, test-retest reliability, biological validity or clinical utility.",
                "Computed features are not anatomical tissue labels or diagnosis.",
            ],
        }
        result_path = result_dir / "result.json"
        result_bytes = (
            json.dumps(result_payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        ).encode("utf-8")
        temporary = result_path.with_suffix(".json.tmp")
        temporary.write_bytes(result_bytes)
        os.replace(temporary, result_path)
        result_sha = hashlib.sha256(result_bytes).hexdigest()
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?)",
                (run_id, "TC04-NVCE-001", str(result_path), result_sha, image_sha256, utc_now()),
            )
        return {
            "status": "COMPLETED",
            "run_id": run_id,
            "task_id": "TC04-NVCE-001",
            "method_id": result_payload["method_id"],
            "result_sha256": result_sha,
            "feature_schema_id": result["feature_schema_id"],
            "catalog_sha256": result["catalog_sha256"],
            "catalog_feature_count": int(catalog["feature_count"]),
            "computed_feature_count": len(result["features"]),
            "stability_evidence_type": stability["evidence_type"],
            "feature_semantics": result["feature_semantics"],
        }

    def execute_mlle(
        self, image_sha256: str, *, allow_qc_warning: bool = False,
        require_physical_geometry: bool = False,
    ) -> dict[str, Any]:
        """Measure registered Module 03 geometry without upgrading its evidence state."""
        from uuid import uuid4
        from bcqe.mlle import measure_bounding_box_2d, measure_mask_2d

        validated = self.load_tc04_input(
            image_sha256,
            allow_qc_warning=allow_qc_warning,
            require_physical_geometry=require_physical_geometry,
        )
        with self._connect() as db:
            candidates = db.execute(
                """SELECT * FROM candidates WHERE source_image_sha256=?
                   ORDER BY candidate_key""",
                (image_sha256,),
            ).fetchall()
        if not candidates:
            raise ValueError("MODULE03_CANDIDATE_REFERENCE_REQUIRED")

        metadata = validated.manifest["pixel_spacing"]
        spacing_validated = bool(metadata["validated"])
        spacing = (
            [metadata["row_mm"], metadata["column_mm"]]
            if spacing_validated else None
        )
        measurements: list[dict[str, Any]] = []
        source_types = {
            "UNVERIFIED": "UNVERIFIED_MODEL_CANDIDATE",
            "REVIEWER_VERIFIED": "REVIEWER_VERIFIED_CANDIDATE",
            "EXPERT": "EXPERT_REVIEWED_CANDIDATE",
            "ADJUDICATED": "ADJUDICATED_REFERENCE_CANDIDATE",
        }
        for candidate in candidates:
            key = candidate["candidate_key"]
            status = candidate["verification_status"]
            if candidate["geometry_type"] == "BBOX_2D":
                geometry = measure_bounding_box_2d(
                    json.loads(candidate["bbox_json"]),
                    image_shape=validated.pixel_array.shape,
                    pixel_spacing_mm=spacing,
                    pixel_spacing_validated=spacing_validated,
                    geometry_ref=key,
                )
            elif candidate["geometry_type"] == "MASK_2D":
                mask = _load_npy(self._read_artifact(candidate["mask_artifact_ref"]))
                if (
                    mask.shape != validated.pixel_array.shape
                    or not np.isin(mask, [0, 1, False, True]).all()
                    or array_sha256(np.asarray(mask, dtype=np.uint8)) != candidate["mask_sha256"]
                ):
                    raise ValueError("MODULE03_CANDIDATE_MASK_INTEGRITY_FAILURE")
                geometry = measure_mask_2d(
                    np.asarray(mask, dtype=np.uint8),
                    pixel_spacing_mm=spacing,
                    pixel_spacing_validated=spacing_validated,
                    measurement_source_type=source_types[status],
                    geometry_ref=key,
                )
            else:
                raise ValueError("MODULE03_CANDIDATE_GEOMETRY_UNSUPPORTED")
            measurements.append({
                "candidate_key": key,
                "verification_status": status,
                "geometry_type": candidate["geometry_type"],
                "measurement": geometry,
            })

        config_payload = {
            "method_id": "TC04_MLLE_2D_GEOMETRY_1.0.0",
            "pixel_spacing": metadata,
            "require_physical_geometry": require_physical_geometry,
            "candidates": [
                {
                    "candidate_key": item["candidate_key"],
                    "verification_status": item["verification_status"],
                    "geometry_type": item["geometry_type"],
                    "mask_sha256": item["mask_sha256"],
                }
                for item in candidates
            ],
            "image_sha256": validated.manifest["image"]["decoded_pixel_array_sha256"],
            "roi_sha256": validated.manifest["breast_roi"]["mask_sha256"],
        }
        config_hash = sha256_json(config_payload)
        run_id = str(uuid4())
        image_key = validated.manifest["image"]["image_key"]
        result_dir = self.run_root / run_id / f"image_{image_key[:16]}"
        result_dir.mkdir(parents=True, exist_ok=False)
        self._restrict_permissions(result_dir)
        result_payload = {
            "schema_version": "1.0.0",
            "contract_id": "OP-TC04-MLLE-RESULT",
            "run_id": run_id,
            "task_id": "TC04-MLLE-001",
            "method_id": "TC04_MLLE_2D_GEOMETRY_1.0.0",
            "status": "COMPLETED",
            **validated.result_context_fields(),
            "candidate_count": len(measurements),
            "physical_units_valid": spacing_validated,
            "pixel_spacing_mm": spacing,
            "measurement_scope": "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE",
            "measurements": measurements,
            "provenance": {
                "code_commit": self.code_commit,
                "config_sha256": config_hash,
                "environment_id": self.environment_id,
                "model_sha256": None,
                "reference_mask_sha256": None,
            },
            "warnings": [
                "Measurements describe the registered 2D geometry only and are not true 3D tumor size.",
                "Bounding-box area is not lesion contour area.",
                "Candidate verification status is preserved; measurement does not upgrade an annotation or establish pathology truth.",
            ],
        }
        result_path = result_dir / "result.json"
        result_bytes = (
            json.dumps(result_payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        ).encode("utf-8")
        temporary = result_path.with_suffix(".json.tmp")
        temporary.write_bytes(result_bytes)
        os.replace(temporary, result_path)
        result_sha = hashlib.sha256(result_bytes).hexdigest()
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?)",
                (run_id, "TC04-MLLE-001", str(result_path), result_sha, image_sha256, utc_now()),
            )
        return {
            "status": "COMPLETED",
            "run_id": run_id,
            "task_id": "TC04-MLLE-001",
            "method_id": result_payload["method_id"],
            "result_sha256": result_sha,
            "candidate_count": len(measurements),
            "physical_units_valid": spacing_validated,
            "measurement_scope": result_payload["measurement_scope"],
        }

    def run_artifact_path(self, run_id: str, artifact_name: str) -> Path:
        """Resolve an allow-listed research artifact without exposing local paths."""
        allowed = {
            "result.json", "cluster_map.npy", "membership_maps.npy",
            "entropy_map.npy", "ambiguity_mask.npy",
        }
        if artifact_name not in allowed:
            raise ValueError("RUN_ARTIFACT_NOT_ALLOWLISTED")
        result_paths = self.result_paths_for_run(run_id)
        run_dir = result_paths[0].parent
        target = (run_dir / artifact_name).resolve()
        if run_dir.resolve() not in target.parents or not target.is_file():
            raise FileNotFoundError("RUN_ARTIFACT_NOT_FOUND")
        return target

    def result_paths_for_run(self, run_id: str) -> list[Path]:
        with self._connect() as db:
            rows = db.execute("SELECT result_path FROM runs WHERE run_id=?", (run_id,)).fetchall()
        if not rows:
            raise KeyError("RUN_NOT_FOUND")
        paths = [Path(row["result_path"]).resolve() for row in rows]
        for path in paths:
            if self.run_root.resolve() not in path.parents or not path.is_file():
                raise ValueError("Run result path is missing or escapes the restricted data root.")
        return paths
