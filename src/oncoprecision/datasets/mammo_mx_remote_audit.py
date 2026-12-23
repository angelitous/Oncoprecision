"""Resumable, privacy-preserving audit of the complete remote Mammo-MX release.

Each DICOM member is fetched through verified HTTP Range, admitted through canonical
AIME and DICOM decoding under a bounded-cache lease, and journaled before the lease
is released. Raw ImageID, source patient tokens, member paths and source DICOM bytes
are never written to the audit journal or output manifests.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import importlib.metadata
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Mapping, Sequence

import numpy as np
import pydicom

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    DENSITY_LABELS,
    DENSITY_INDEX,
    EXPECTED_LICENSE,
    EXPECTED_VERSION,
    RECORD_DOI,
    RECORD_ID,
)
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteError,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_aime import (
    MammoMXRemoteAIMEError,
    acquire_remote_mammo_mx_image,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.governance.contracts import DatasetRecord

_SCHEMA_VERSION = 2
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_LABEL_SCOPE_UNRESOLVED = "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED"
_PATIENT_LINKAGE_PENDING = "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK"


class MammoMXRemoteAuditError(ValueError):
    """Stable reason-coded failure for the remote release audit."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _implementation_manifest() -> dict[str, Any]:
    """Hash executable source modules which determine a remote audit result."""
    module_root = Path(__file__).resolve().parent
    package_root = module_root.parent
    module_paths = {
        "datasets.mammo_mx_remote_audit": Path(__file__).resolve(),
        "datasets.mammo_mx_remote_aime": module_root / "mammo_mx_remote_aime.py",
        "datasets.mammo_mx_remote_catalog": module_root / "mammo_mx_remote_catalog.py",
        "datasets.mammo_mx_remote": module_root / "mammo_mx_remote.py",
        "datasets.mammo_mx": module_root / "mammo_mx.py",
        "datasets.streaming_assets": module_root / "streaming_assets.py",
        "intake.engine": package_root / "intake" / "engine.py",
        "dicom.reader": package_root / "dicom" / "reader.py",
    }
    module_digests: dict[str, str] = {}
    for logical_name, source_path in module_paths.items():
        if source_path.is_symlink() or not source_path.is_file():
            raise MammoMXRemoteAuditError("AUDIT_IMPLEMENTATION_SOURCE_MODULE_MISSING")
        module_digests[logical_name] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    try:
        package_version = importlib.metadata.version("oncoprecision")
    except importlib.metadata.PackageNotFoundError:
        package_version = "UNKNOWN"
    payload = {
        "schema_version": "1.0",
        "package": "oncoprecision",
        "package_version": package_version,
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "pydicom_version": pydicom.__version__,
        "module_sha256": module_digests,
    }
    payload["manifest_sha256"] = _canonical_sha256(payload)
    return payload


def _execution_configuration(
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
) -> dict[str, Any]:
    payload = {
        "schema_version": "1.0",
        "transfer_mode": "SELECTIVE_HTTP_RANGE_MEMBER_ONLY",
        "provider": {
            "timeout_seconds": provider.timeout_seconds,
            "block_size": provider.block_size,
            "range_cache_bytes": provider.range_cache_bytes,
            "max_central_directory_bytes": provider.max_central_directory_bytes,
            "max_member_bytes": provider.max_member_bytes,
            "max_compression_ratio": provider.max_compression_ratio,
            "max_archive_entries": provider.max_archive_entries,
            "allowed_hosts": sorted(provider.allowed_hosts),
            "allow_insecure_http": provider.allow_insecure_http,
        },
        "cache": {
            "max_bytes": cache.max_bytes,
            "lease_seconds": cache.lease_seconds,
        },
        "audit": {
            "one_member_per_lease": True,
            "journal_before_lease_release": True,
            "resume_by_hmac_asset_id": True,
            "label_scope_status": _LABEL_SCOPE_UNRESOLVED,
            "patient_linkage_status": _PATIENT_LINKAGE_PENDING,
        },
    }
    payload["config_sha256"] = _canonical_sha256(payload)
    return payload


def _safe_external_path(path: str | Path, code: str) -> Path:
    target = Path(path).expanduser().absolute()
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
        raise MammoMXRemoteAuditError(f"{code}_SYMLINK_REJECTED")
    try:
        target.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteAuditError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.parent.resolve(strict=True).relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteAuditError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")
    if target.exists() and not target.is_file():
        raise MammoMXRemoteAuditError(f"{code}_NOT_REGULAR_FILE")
    return target


def _safe_output_directory(path: str | Path) -> Path:
    target = Path(path).expanduser().absolute()
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
        raise MammoMXRemoteAuditError("AUDIT_OUTPUT_DIRECTORY_SYMLINK_REJECTED")
    try:
        target.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteAuditError("AUDIT_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    target.mkdir(parents=True, exist_ok=True)
    resolved = target.resolve(strict=True)
    try:
        resolved.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteAuditError("AUDIT_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    return resolved


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise MammoMXRemoteAuditError("AUDIT_OUTPUT_SYMLINK_REJECTED")
    try:
        path.resolve(strict=False).relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteAuditError("AUDIT_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".mammo-mx-audit-",
        suffix=".json.tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                value,
                stream,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _validate_dataset_record(record: DatasetRecord) -> None:
    try:
        record.validate()
    except (TypeError, ValueError) as exc:
        raise MammoMXRemoteAuditError("DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if (
        record.dataset_id != DATASET_ID
        or record.version != EXPECTED_VERSION
        or record.admission_status.value != "ACCEPTED"
        or record.academic_research_use_gate != "PASS"
    ):
        raise MammoMXRemoteAuditError("DATASET_GOVERNANCE_ADMISSION_NOT_ACCEPTED")


def _validate_archive_index(
    archives: Sequence[MammoMXArchiveSpec],
    members_by_image_id: Mapping[str, MammoMXRemoteMember],
) -> dict[str, MammoMXArchiveSpec]:
    by_name = {archive.name: archive for archive in archives}
    if len(by_name) != len(archives) or set(by_name) != set(COHORT_ARCHIVES):
        raise MammoMXRemoteAuditError("REMOTE_ARCHIVE_SET_INCOMPLETE_OR_DUPLICATE")
    if not isinstance(members_by_image_id, Mapping) or not members_by_image_id:
        raise MammoMXRemoteAuditError("REMOTE_MEMBER_INDEX_EMPTY")

    counts = Counter()
    validators: dict[str, set[tuple[str | None, str, str]]] = defaultdict(set)
    for image_id, member in members_by_image_id.items():
        if (
            not isinstance(image_id, str)
            or member.image_id != image_id
            or member.archive_name not in by_name
        ):
            raise MammoMXRemoteAuditError("REMOTE_MEMBER_INDEX_IDENTITY_INVALID")
        archive = by_name[member.archive_name]
        if member.archive_size_bytes != archive.size_bytes:
            raise MammoMXRemoteAuditError("REMOTE_MEMBER_ARCHIVE_SIZE_MISMATCH")
        if member.archive_published_md5 != archive.published_md5:
            raise MammoMXRemoteAuditError("REMOTE_MEMBER_ARCHIVE_CHECKSUM_ANCHOR_MISMATCH")
        if member.archive_validator_mode == "HTTP_STRONG_ETAG":
            if (
                not isinstance(member.archive_etag, str)
                or not (member.archive_etag.startswith('"') and member.archive_etag.endswith('"'))
                or member.archive_etag.startswith("W/")
            ):
                raise MammoMXRemoteAuditError("REMOTE_MEMBER_STRONG_ETAG_INVALID")
        elif member.archive_validator_mode == "ZENODO_PINNED_MD5_AND_SIZE":
            if member.archive_etag is not None:
                raise MammoMXRemoteAuditError("REMOTE_MEMBER_FALLBACK_ETAG_MUST_BE_NULL")
        else:
            raise MammoMXRemoteAuditError("REMOTE_MEMBER_VALIDATOR_MODE_INVALID")
        counts[member.archive_name] += 1
        validators[member.archive_name].add(
            (
                member.archive_etag,
                member.archive_validator_mode,
                member.archive_published_md5,
            )
        )

    if set(counts) != set(COHORT_ARCHIVES) or any(
        len(validators[name]) != 1 for name in COHORT_ARCHIVES
    ):
        raise MammoMXRemoteAuditError("REMOTE_ARCHIVE_MEMBER_OR_VALIDATOR_COVERAGE_INVALID")
    return by_name


def _remote_acquisition_manifest(
    archives_by_name: Mapping[str, MammoMXArchiveSpec],
    members_by_image_id: Mapping[str, MammoMXRemoteMember],
    *,
    metadata_csv_sha256: str,
    catalog_sha256: str,
    identity_key_version: str,
    implementation_manifest_sha256: str,
    execution_config_sha256: str,
) -> dict[str, Any]:
    member_counts = Counter(member.archive_name for member in members_by_image_id.values())
    files = []
    for name in sorted(COHORT_ARCHIVES):
        spec = archives_by_name[name]
        representative = next(
            member
            for member in members_by_image_id.values()
            if member.archive_name == name
        )
        observed_etag = representative.archive_etag
        files.append(
            {
                "filename": name,
                "size_bytes": spec.size_bytes,
                "published_md5": spec.published_md5,
                "published_md5_sha256": hashlib.sha256(
                    spec.published_md5.encode("ascii")
                ).hexdigest(),
                "member_count": int(member_counts[name]),
                "range_validator_mode": representative.archive_validator_mode,
                "observed_etag_sha256": (
                    hashlib.sha256(observed_etag.encode("utf-8")).hexdigest()
                    if observed_etag is not None
                    else None
                ),
                "range_status": "HTTP_206_VERIFIED_DURING_ZIP_INDEX",
                "whole_archive_md5_verified": False,
                "whole_archive_downloaded": False,
                "transfer_mode": "SELECTIVE_HTTP_RANGE_MEMBER_ONLY",
            }
        )
    payload = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "version": EXPECTED_VERSION,
        "license": EXPECTED_LICENSE,
        "metadata_csv_sha256": metadata_csv_sha256,
        "remote_catalog_sha256": catalog_sha256,
        "identity_key_version": identity_key_version,
        "implementation_manifest_sha256": implementation_manifest_sha256,
        "execution_config_sha256": execution_config_sha256,
        "scope": sorted(COHORT_ARCHIVES),
        "files": files,
        "data_stored_in_git": False,
        "full_cohort_archive_coverage": True,
        "transfer_mode": "SELECTIVE_HTTP_RANGE_MEMBER_ONLY",
        "full_archive_downloaded": False,
        "whole_archive_md5_verified": False,
        "limitations": [
            "Published archive MD5 values are pinned release metadata; selective member retrieval does not recompute an entire ZIP's MD5.",
            "When a strong ETag is unavailable or weak, the exact version-specific Zenodo record, published archive MD5 metadata and total size anchor the source identity; a weak or absent ETag is never sent in If-Range.",
            "Each range still requires HTTP 206, exact Content-Range and exact response-body length; each extracted DICOM member is independently checked by ZIP size/CRC-32 and local SHA-256.",
            "HTTP Range capability is established by actual 206 responses while ZIP central directories are read; this is not a guarantee of future endpoint availability.",
        ],
    }
    payload["manifest_sha256"] = _canonical_sha256(payload)
    return payload


class RemoteMammoMXAuditJournal:
    """Append-only per-image audit receipt store; no raw source identifiers are allowed."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = _safe_external_path(database_path, "REMOTE_AUDIT_JOURNAL")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        if self.path.is_symlink():
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_JOURNAL_SYMLINK_REJECTED")
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA secure_delete=ON")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > _SCHEMA_VERSION:
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_SCHEMA_VERSION_NEWER_THAN_RUNTIME")
            if version == 1:
                columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(audit_runs)").fetchall()
                }
                if "code_manifest_sha256" not in columns:
                    connection.execute(
                        "ALTER TABLE audit_runs ADD COLUMN code_manifest_sha256 TEXT NOT NULL DEFAULT ''"
                    )
                if "execution_config_sha256" not in columns:
                    connection.execute(
                        "ALTER TABLE audit_runs ADD COLUMN execution_config_sha256 TEXT NOT NULL DEFAULT ''"
                    )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_runs (
                    run_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    catalog_sha256 TEXT NOT NULL,
                    metadata_csv_sha256 TEXT NOT NULL,
                    acquisition_manifest_sha256 TEXT NOT NULL,
                    dataset_record_sha256 TEXT NOT NULL,
                    code_manifest_sha256 TEXT NOT NULL,
                    execution_config_sha256 TEXT NOT NULL,
                    identity_key_version TEXT NOT NULL,
                    expected_image_count INTEGER NOT NULL CHECK(expected_image_count > 0),
                    run_state TEXT NOT NULL,
                    last_failure_code TEXT,
                    created_utc TEXT NOT NULL,
                    updated_utc TEXT NOT NULL,
                    schema_version INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_entries (
                    run_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    image_sha256 TEXT NOT NULL,
                    pixel_sha256 TEXT NOT NULL,
                    patient_internal_id TEXT NOT NULL,
                    study_internal_id TEXT,
                    series_internal_id TEXT,
                    instance_internal_id TEXT,
                    intake_status TEXT NOT NULL,
                    intake_reason_codes_json TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL CHECK(file_size_bytes > 0),
                    density_code TEXT NOT NULL,
                    density_label TEXT NOT NULL,
                    density_index INTEGER NOT NULL,
                    birads_code TEXT NOT NULL,
                    laterality TEXT NOT NULL,
                    view TEXT NOT NULL,
                    rows INTEGER NOT NULL CHECK(rows > 0),
                    cols INTEGER NOT NULL CHECK(cols > 0),
                    pixel_dtype TEXT NOT NULL,
                    transfer_syntax_uid TEXT NOT NULL,
                    photometric_interpretation TEXT NOT NULL,
                    sop_class_uid TEXT NOT NULL,
                    manufacturer TEXT NOT NULL,
                    burned_in_annotation TEXT NOT NULL,
                    entry_sha256 TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    PRIMARY KEY(run_id, asset_id),
                    FOREIGN KEY(run_id) REFERENCES audit_runs(run_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS audit_entries_image_hash_idx
                    ON audit_entries(run_id, image_sha256);
                CREATE INDEX IF NOT EXISTS audit_entries_patient_idx
                    ON audit_entries(run_id, patient_internal_id, asset_id);

                CREATE TRIGGER IF NOT EXISTS audit_entries_no_update
                BEFORE UPDATE ON audit_entries BEGIN
                    SELECT RAISE(ABORT, 'remote audit receipts are immutable');
                END;

                CREATE TRIGGER IF NOT EXISTS audit_entries_no_delete
                BEFORE DELETE ON audit_entries BEGIN
                    SELECT RAISE(ABORT, 'remote audit receipts are append-only');
                END;

                DROP TRIGGER IF EXISTS audit_runs_identity_no_update;

                CREATE TRIGGER audit_runs_identity_no_update
                BEFORE UPDATE OF
                    run_id, dataset_id, source_version, catalog_sha256,
                    metadata_csv_sha256, acquisition_manifest_sha256,
                    dataset_record_sha256, code_manifest_sha256,
                    execution_config_sha256, identity_key_version,
                    expected_image_count, created_utc, schema_version
                ON audit_runs BEGIN
                    SELECT RAISE(ABORT, 'remote audit run identity is immutable');
                END;

                CREATE TRIGGER IF NOT EXISTS audit_runs_no_delete
                BEFORE DELETE ON audit_runs BEGIN
                    SELECT RAISE(ABORT, 'remote audit runs are append-only');
                END;
                """
            )
            connection.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
        if os.name != "nt":
            os.chmod(self.path, 0o600)

    def start_or_resume(self, run_metadata: Mapping[str, Any]) -> set[str]:
        now = datetime.now(timezone.utc).isoformat()
        run_id = str(run_metadata["run_id"])
        fields = (
            "dataset_id",
            "source_version",
            "catalog_sha256",
            "metadata_csv_sha256",
            "acquisition_manifest_sha256",
            "dataset_record_sha256",
            "code_manifest_sha256",
            "execution_config_sha256",
            "identity_key_version",
            "expected_image_count",
        )
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT * FROM audit_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if current is None:
                connection.execute(
                    """
                    INSERT INTO audit_runs (
                        run_id, dataset_id, source_version, catalog_sha256,
                        metadata_csv_sha256, acquisition_manifest_sha256,
                        dataset_record_sha256, code_manifest_sha256,
                        execution_config_sha256, identity_key_version,
                        expected_image_count, run_state, last_failure_code,
                        created_utc, updated_utc, schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', NULL, ?, ?, ?)
                    """,
                    (
                        run_id,
                        *(run_metadata[field] for field in fields),
                        now,
                        now,
                        _SCHEMA_VERSION,
                    ),
                )
            else:
                if any(current[field] != run_metadata[field] for field in fields):
                    raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_BINDING_CHANGED")
                if int(current["schema_version"]) != _SCHEMA_VERSION:
                    raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_SCHEMA_MISMATCH")
                if current["run_state"] == "COMPLETED":
                    connection.commit()
                    rows = connection.execute(
                        "SELECT asset_id FROM audit_entries WHERE run_id=?",
                        (run_id,),
                    ).fetchall()
                    return {str(row["asset_id"]) for row in rows}
                connection.execute(
                    """
                    UPDATE audit_runs
                    SET run_state='RUNNING', last_failure_code=NULL, updated_utc=?
                    WHERE run_id=?
                    """,
                    (now, run_id),
                )
            connection.commit()
            rows = connection.execute(
                "SELECT asset_id FROM audit_entries WHERE run_id=?",
                (run_id,),
            ).fetchall()
        return {str(row["asset_id"]) for row in rows}

    def append_entry(self, run_id: str, entry: Mapping[str, Any]) -> bool:
        """Commit one image receipt. Returns False only for an identical prior receipt."""
        required = {
            "asset_id",
            "image_sha256",
            "pixel_sha256",
            "patient_internal_id",
            "study_internal_id",
            "series_internal_id",
            "instance_internal_id",
            "intake_status",
            "intake_reason_codes",
            "file_size_bytes",
            "density_code",
            "density_label",
            "density_index",
            "birads_code",
            "laterality",
            "view",
            "rows",
            "cols",
            "pixel_dtype",
            "transfer_syntax_uid",
            "photometric_interpretation",
            "sop_class_uid",
            "manufacturer",
            "burned_in_annotation",
        }
        if set(entry) != required:
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_FIELDS_INVALID")
        for field in ("image_sha256", "pixel_sha256"):
            if not isinstance(entry[field], str) or not _SHA256_RE.fullmatch(entry[field]):
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_HASH_INVALID")
        if (
            not isinstance(entry["asset_id"], str)
            or not entry["asset_id"].startswith("mammo-mx-asset-hmac-sha256:")
            or not isinstance(entry["patient_internal_id"], str)
            or not re.fullmatch(r"p_[0-9a-f]{32}", entry["patient_internal_id"])
            or entry["intake_status"] != "VALID"
            or entry["density_code"] not in DENSITY_LABELS
            or entry["density_label"] != DENSITY_LABELS.get(entry["density_code"])
            or entry["density_index"] != DENSITY_INDEX.get(entry["density_code"])
            or entry["birads_code"] not in {f"B{index}" for index in range(7)}
            or entry["laterality"] not in {"L", "R"}
            or entry["view"] not in {"CC", "MLO"}
            or entry["burned_in_annotation"] not in {"NO", "UNKNOWN"}
            or not isinstance(entry["intake_reason_codes"], (list, tuple))
            or any(
                not isinstance(code, str)
                or not re.fullmatch(r"[A-Z0-9_]{1,128}", code)
                for code in entry["intake_reason_codes"]
            )
        ):
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_IDENTITY_OR_STATUS_INVALID")
        for field in ("file_size_bytes", "rows", "cols"):
            value = entry[field]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_DIMENSION_OR_SIZE_INVALID")
        for field in (
            "density_index",
        ):
            if isinstance(entry[field], bool) or not isinstance(entry[field], int):
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_NUMERIC_FIELD_INVALID")
        for field in (
            "pixel_dtype",
            "transfer_syntax_uid",
            "photometric_interpretation",
            "sop_class_uid",
            "manufacturer",
            "burned_in_annotation",
        ):
            if not isinstance(entry[field], str) or not entry[field].strip():
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_METADATA_INVALID")

        body = dict(entry)
        body["intake_reason_codes"] = list(body["intake_reason_codes"])
        entry_sha256 = _canonical_sha256(body)
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            run = connection.execute(
                "SELECT run_state FROM audit_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if run is None:
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_NOT_FOUND")
            if run["run_state"] != "RUNNING":
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_NOT_WRITABLE")
            existing = connection.execute(
                """
                SELECT entry_sha256 FROM audit_entries
                WHERE run_id=? AND asset_id=?
                """,
                (run_id, entry["asset_id"]),
            ).fetchone()
            if existing is not None:
                if existing["entry_sha256"] != entry_sha256:
                    raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_IMMUTABLE_CONFLICT")
                connection.rollback()
                return False
            duplicate = connection.execute(
                """
                SELECT COUNT(*) FROM audit_entries
                WHERE run_id=? AND image_sha256=?
                """,
                (run_id, entry["image_sha256"]),
            ).fetchone()[0]
            if duplicate:
                raise MammoMXRemoteAuditError("EXACT_CONTENT_DUPLICATES_REQUIRE_ADJUDICATION")
            connection.execute(
                """
                INSERT INTO audit_entries (
                    run_id, asset_id, image_sha256, pixel_sha256, patient_internal_id,
                    study_internal_id, series_internal_id, instance_internal_id,
                    intake_status, intake_reason_codes_json, file_size_bytes,
                    density_code, density_label, density_index, birads_code,
                    laterality, view, rows, cols, pixel_dtype, transfer_syntax_uid,
                    photometric_interpretation, sop_class_uid, manufacturer,
                    burned_in_annotation, entry_sha256, created_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    entry["asset_id"],
                    entry["image_sha256"],
                    entry["pixel_sha256"],
                    entry["patient_internal_id"],
                    entry["study_internal_id"],
                    entry["series_internal_id"],
                    entry["instance_internal_id"],
                    entry["intake_status"],
                    _canonical_json(body["intake_reason_codes"]),
                    entry["file_size_bytes"],
                    entry["density_code"],
                    entry["density_label"],
                    entry["density_index"],
                    entry["birads_code"],
                    entry["laterality"],
                    entry["view"],
                    entry["rows"],
                    entry["cols"],
                    entry["pixel_dtype"],
                    entry["transfer_syntax_uid"],
                    entry["photometric_interpretation"],
                    entry["sop_class_uid"],
                    entry["manufacturer"],
                    entry["burned_in_annotation"],
                    entry_sha256,
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE audit_runs SET updated_utc=? WHERE run_id=?
                """,
                (now, run_id),
            )
            connection.commit()
        return True

    def set_run_state(
        self,
        run_id: str,
        state: str,
        *,
        failure_code: str | None = None,
    ) -> None:
        allowed = {"RUNNING", "PARTIAL", "BLOCKED", "COMPLETED"}
        if state not in allowed:
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_STATE_INVALID")
        if failure_code is not None and not re.fullmatch(r"[A-Z0-9_]{1,128}", failure_code):
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_FAILURE_CODE_INVALID")
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                """
                UPDATE audit_runs
                SET run_state=?, last_failure_code=?, updated_utc=?
                WHERE run_id=?
                """,
                (state, failure_code, datetime.now(timezone.utc).isoformat(), run_id),
            )
            if cursor.rowcount != 1:
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_NOT_FOUND")
            connection.commit()

    def completed_asset_ids(self, run_id: str) -> set[str]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT asset_id FROM audit_entries WHERE run_id=?",
                (run_id,),
            ).fetchall()
        return {str(row["asset_id"]) for row in rows}

    def entries(self, run_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT asset_id, image_sha256, pixel_sha256, patient_internal_id,
                       study_internal_id, series_internal_id, instance_internal_id,
                       intake_status, intake_reason_codes_json, file_size_bytes,
                       density_code, density_label, density_index, birads_code,
                       laterality, view, rows, cols, pixel_dtype, transfer_syntax_uid,
                       photometric_interpretation, sop_class_uid, manufacturer,
                       burned_in_annotation, entry_sha256
                FROM audit_entries
                WHERE run_id=?
                ORDER BY asset_id
                """,
                (run_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["intake_reason_codes"] = json.loads(item.pop("intake_reason_codes_json"))
            entry_sha256 = item.pop("entry_sha256")
            if _canonical_sha256(item) != entry_sha256:
                raise MammoMXRemoteAuditError("REMOTE_AUDIT_ENTRY_HASH_MISMATCH")
            result.append(item)
        return result

    def run_summary(self, run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM audit_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise MammoMXRemoteAuditError("REMOTE_AUDIT_RUN_NOT_FOUND")
        return dict(row)


def evaluate_remote_fcm_eligibility(
    *,
    entries: Sequence[Mapping[str, Any]],
    full_cohort_archive_coverage: bool,
    dataset_record: DatasetRecord,
) -> tuple[bool, tuple[str, ...]]:
    """Evaluate FCM source eligibility independently of supervised D1-D4 class support.

    The unsupervised FCM experiment does not fit density labels. It requires complete
    source coverage and valid AIME patient/image/pixel evidence, not a minimum count
    in every reader-density class.
    """
    reasons: list[str] = []
    if full_cohort_archive_coverage is not True:
        reasons.append("REMOTE_FCM_FULL_COHORT_COVERAGE_REQUIRED")
    if (
        dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
    ):
        reasons.append("REMOTE_FCM_DATASET_GOVERNANCE_NOT_ACCEPTED")
    if not entries:
        reasons.append("REMOTE_FCM_AIME_RECEIPTS_EMPTY")
    image_hashes: set[str] = set()
    for item in entries:
        image_sha256 = item.get("image_sha256")
        pixel_sha256 = item.get("pixel_sha256")
        patient_id = item.get("patient_internal_id")
        if (
            not isinstance(image_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", image_sha256) is None
            or not isinstance(pixel_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", pixel_sha256) is None
        ):
            reasons.append("REMOTE_FCM_IMAGE_OR_PIXEL_HASH_INVALID")
            break
        if image_sha256 in image_hashes:
            reasons.append("REMOTE_FCM_DUPLICATE_IMAGE_CONTENT")
            break
        image_hashes.add(image_sha256)
        if (
            not isinstance(patient_id, str)
            or re.fullmatch(r"p_[0-9a-f]{32}", patient_id) is None
            or item.get("patient_identity_source") != "IMAGE_ID_PATIENT_TOKEN_HMAC"
        ):
            reasons.append("REMOTE_FCM_PATIENT_HMAC_LINKAGE_INVALID")
            break
    return not reasons, tuple(reasons)


def audit_mammo_mx_remote(
    *,
    metadata_csv_bytes: bytes,
    archives: Sequence[MammoMXArchiveSpec],
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
    journal_path: str | Path,
    output_directory: str | Path,
    max_images_per_invocation: int | None = None,
) -> dict[str, Any]:
    """Audit the full release one remote DICOM at a time, journaling before lease release.

    This function never downloads whole ZIPs or persists Metadata.csv. A bounded
    cache lease is held while AIME/DICOM checks, SHA-256 calculations and the
    per-image SQLite receipt commit run. A process interruption leaves completed
    receipts reusable; only assets without a receipt are fetched again.
    """
    _validate_dataset_record(dataset_record)
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise MammoMXRemoteAuditError("IDENTITY_KEY_TOO_SHORT")
    if (
        not isinstance(identity_key_version, str)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", identity_key_version)
    ):
        raise MammoMXRemoteAuditError("IDENTITY_KEY_VERSION_INVALID")
    if max_images_per_invocation is not None and (
        isinstance(max_images_per_invocation, bool)
        or not isinstance(max_images_per_invocation, int)
        or max_images_per_invocation < 1
    ):
        raise MammoMXRemoteAuditError("MAX_IMAGES_PER_INVOCATION_INVALID")
    output_root = _safe_output_directory(output_directory)
    archive_sequence = tuple(archives)
    archives_by_name = {archive.name: archive for archive in archive_sequence}
    if (
        len(archives_by_name) != len(archive_sequence)
        or set(archives_by_name) != set(COHORT_ARCHIVES)
    ):
        raise MammoMXRemoteAuditError("REMOTE_ARCHIVE_SET_INCOMPLETE_OR_DUPLICATE")
    try:
        # The strict provider only returns an index after real 206 Range reads,
        # ZIP central-directory validation, and duplicate/member-path checks.
        members_by_image_id = provider.build_release_index(archive_sequence)
    except MammoMXRemoteError as exc:
        raise MammoMXRemoteAuditError(exc.code) from exc
    archives_by_name = _validate_archive_index(archive_sequence, members_by_image_id)

    try:
        lookup = catalog.build_metadata_lookup(
            metadata_csv_bytes=metadata_csv_bytes,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
        )
        runtime_members_by_asset_id = catalog.bind_runtime_members(
            members_by_image_id=members_by_image_id,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
        )
        release_summary = catalog.release_summary()
    except MammoMXRemoteCatalogError as exc:
        raise MammoMXRemoteAuditError(exc.code) from exc

    if len(members_by_image_id) != len(runtime_members_by_asset_id):
        raise MammoMXRemoteAuditError("REMOTE_MEMBER_INDEX_CONTAINS_UNMAPPED_IMAGES")
    if len(lookup) != len(runtime_members_by_asset_id):
        raise MammoMXRemoteAuditError("REMOTE_METADATA_MEMBER_COVERAGE_MISMATCH")
    if len(lookup) != int(release_summary["image_count"]):
        raise MammoMXRemoteAuditError("REMOTE_CATALOG_IMAGE_COUNT_MISMATCH")

    implementation_manifest = _implementation_manifest()
    execution_config = _execution_configuration(provider, cache)
    implementation_manifest_sha256 = str(implementation_manifest["manifest_sha256"])
    execution_config_sha256 = str(execution_config["config_sha256"])
    _atomic_json(
        output_root / "mammo_mx_audit_implementation_manifest.json",
        implementation_manifest,
    )
    _atomic_json(
        output_root / "mammo_mx_audit_execution_config.json",
        execution_config,
    )
    acquisition_manifest = _remote_acquisition_manifest(
        archives_by_name,
        members_by_image_id,
        metadata_csv_sha256=lookup.metadata_csv_sha256,
        catalog_sha256=lookup.catalog_sha256,
        identity_key_version=identity_key_version,
        implementation_manifest_sha256=implementation_manifest_sha256,
        execution_config_sha256=execution_config_sha256,
    )
    acquisition_manifest_path = output_root / "mammo_mx_acquisition_manifest.json"
    _atomic_json(acquisition_manifest_path, acquisition_manifest)
    acquisition_manifest_sha256 = hashlib.sha256(
        acquisition_manifest_path.read_bytes()
    ).hexdigest()
    dataset_record_sha256 = _canonical_sha256(dataset_record.to_dict())
    run_binding = {
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "catalog_sha256": lookup.catalog_sha256,
        "metadata_csv_sha256": lookup.metadata_csv_sha256,
        "acquisition_manifest_sha256": acquisition_manifest_sha256,
        "dataset_record_sha256": dataset_record_sha256,
        "code_manifest_sha256": implementation_manifest_sha256,
        "execution_config_sha256": execution_config_sha256,
        "identity_key_version": identity_key_version,
        "expected_image_count": len(runtime_members_by_asset_id),
    }
    run_id = "remote-mammo-mx-audit-" + _canonical_sha256(run_binding)[:32]
    run_metadata = {"run_id": run_id, **run_binding}
    journal = RemoteMammoMXAuditJournal(journal_path)
    completed = journal.start_or_resume(run_metadata)
    if not completed.issubset(runtime_members_by_asset_id):
        raise MammoMXRemoteAuditError("REMOTE_AUDIT_JOURNAL_CONTAINS_UNKNOWN_ASSET")
    if len(completed) > len(runtime_members_by_asset_id):
        raise MammoMXRemoteAuditError("REMOTE_AUDIT_COMPLETED_COUNT_EXCEEDS_RELEASE")

    remaining_limit = max_images_per_invocation
    newly_completed = 0
    archive_by_name = archives_by_name
    try:
        for asset_id in sorted(runtime_members_by_asset_id):
            if asset_id in completed:
                continue
            if remaining_limit is not None and newly_completed >= remaining_limit:
                break
            member = runtime_members_by_asset_id[asset_id]
            archive = archive_by_name[member.archive_name]
            try:
                with acquire_remote_mammo_mx_image(
                    asset_id=asset_id,
                    archive=archive,
                    member=member,
                    metadata_lookup=lookup,
                    dataset_record=dataset_record,
                    identity_key=identity_key,
                    identity_key_version=identity_key_version,
                    catalog=catalog,
                    provider=provider,
                    cache=cache,
                ) as session:
                    pixel_bytes = np.ascontiguousarray(session.pixels).tobytes(order="C")
                    pixel_sha256 = hashlib.sha256(pixel_bytes).hexdigest()
                    metadata = session.dicom_image.metadata
                    entry = {
                        "asset_id": session.asset_id,
                        "image_sha256": session.source_file_sha256,
                        "pixel_sha256": pixel_sha256,
                        "patient_internal_id": session.patient_internal_id,
                        "study_internal_id": session.intake_record.study_internal_id,
                        "series_internal_id": session.intake_record.series_internal_id,
                        "instance_internal_id": session.intake_record.instance_internal_id,
                        "intake_status": session.intake_record.status.value,
                        "intake_reason_codes": list(session.intake_record.reason_codes),
                        "file_size_bytes": session.source_file_size_bytes,
                        "density_code": session.density_code,
                        "density_label": DENSITY_LABELS[session.density_code],
                        "density_index": session.density_index,
                        "birads_code": session.birads_code,
                        "laterality": session.laterality,
                        "view": session.view,
                        "rows": int(metadata.rows or 0),
                        "cols": int(metadata.columns or 0),
                        "pixel_dtype": str(session.pixels.dtype),
                        "transfer_syntax_uid": metadata.transfer_syntax_uid or "UNKNOWN",
                        "photometric_interpretation": metadata.photometric_interpretation or "UNKNOWN",
                        "sop_class_uid": metadata.sop_class_uid or "UNKNOWN",
                        "manufacturer": metadata.manufacturer or "UNKNOWN",
                        "burned_in_annotation": metadata.burned_in_annotation or "UNKNOWN",
                    }
                    if session.label_scope_status != _LABEL_SCOPE_UNRESOLVED:
                        raise MammoMXRemoteAuditError("REMOTE_LABEL_SCOPE_STATUS_UNEXPECTED")
                    if session.intake_record.patient_internal_id != session.patient_internal_id:
                        raise MammoMXRemoteAuditError("REMOTE_AIME_PATIENT_IDENTITY_DRIFT")
                    expected_metadata = lookup.get_asset_metadata(asset_id)
                    if (
                        session.density_code not in DENSITY_INDEX
                        or session.density_index != DENSITY_INDEX[session.density_code]
                        or session.density_code != expected_metadata.density_code
                        or session.birads_code != expected_metadata.birads_code
                        or session.laterality != expected_metadata.laterality
                        or session.view != expected_metadata.view
                    ):
                        raise MammoMXRemoteAuditError("REMOTE_SOURCE_METADATA_DRIFT")
                    if (
                        entry["rows"] != int(session.dicom_image.pixels.shape[0])
                        or entry["cols"] != int(session.dicom_image.pixels.shape[1])
                        or entry["rows"] != expected_metadata.rows
                        or entry["cols"] != expected_metadata.cols
                    ):
                        raise MammoMXRemoteAuditError("REMOTE_AIME_DIMENSION_INVALID")
                    journal.append_entry(run_id, entry)
            except MammoMXRemoteAIMEError as exc:
                journal.set_run_state(run_id, "BLOCKED", failure_code=exc.code)
                raise MammoMXRemoteAuditError(exc.code) from exc
            except MammoMXRemoteError as exc:
                journal.set_run_state(run_id, "BLOCKED", failure_code=exc.code)
                raise MammoMXRemoteAuditError(exc.code) from exc
            except MammoMXRemoteAuditError as exc:
                journal.set_run_state(run_id, "BLOCKED", failure_code=exc.code)
                raise
            completed.add(asset_id)
            newly_completed += 1

    except Exception:
        raise

    entries = journal.entries(run_id)
    if len(entries) != len(runtime_members_by_asset_id):
        journal.set_run_state(run_id, "PARTIAL")
        return {
            "schema_version": "1.0",
            "run_id": run_id,
            "status": "PARTIAL",
            "completed_image_count": len(entries),
            "expected_image_count": len(runtime_members_by_asset_id),
            "remaining_image_count": len(runtime_members_by_asset_id) - len(entries),
            "newly_completed_image_count": newly_completed,
            "acquisition_manifest_sha256": acquisition_manifest_sha256,
            "metadata_csv_sha256": lookup.metadata_csv_sha256,
            "catalog_sha256": lookup.catalog_sha256,
            "audit_implementation_manifest_sha256": implementation_manifest_sha256,
            "audit_execution_config_sha256": execution_config_sha256,
            "journal_entries_are_durable": True,
            "full_cohort_archive_coverage": True,
            "training_eligible": False,
        }

    image_hashes = [item["image_sha256"] for item in entries]
    if len(image_hashes) != len(set(image_hashes)):
        journal.set_run_state(run_id, "BLOCKED", failure_code="EXACT_CONTENT_DUPLICATES_REQUIRE_ADJUDICATION")
        raise MammoMXRemoteAuditError("EXACT_CONTENT_DUPLICATES_REQUIRE_ADJUDICATION")

    class_images = {code: 0 for code in DENSITY_LABELS}
    patient_sets: dict[str, set[str]] = {code: set() for code in DENSITY_LABELS}
    birads_counts = {f"B{index}": 0 for index in range(7)}
    view_counts = {"CC": 0, "MLO": 0}
    laterality_counts = {"L": 0, "R": 0}
    transfer_counts: Counter[str] = Counter()
    manufacturer_counts: Counter[str] = Counter()
    patient_ids: set[str] = set()

    manifest_entries = []
    intake_receipts = []
    for item in entries:
        density = item["density_code"]
        if density not in class_images or item["birads_code"] not in birads_counts:
            journal.set_run_state(run_id, "BLOCKED", failure_code="REMOTE_SOURCE_LABEL_SCHEMA_INVALID")
            raise MammoMXRemoteAuditError("REMOTE_SOURCE_LABEL_SCHEMA_INVALID")
        patient_sets[density].add(item["patient_internal_id"])
        patient_ids.add(item["patient_internal_id"])
        class_images[density] += 1
        birads_counts[item["birads_code"]] += 1
        view_counts[item["view"]] += 1
        laterality_counts[item["laterality"]] += 1
        transfer_counts[item["transfer_syntax_uid"]] += 1
        manufacturer_counts[item["manufacturer"]] += 1

        manifest_entries.append(
            {
                "image_sha256": item["image_sha256"],
                "pixel_sha256": item["pixel_sha256"],
                "patient_internal_id": item["patient_internal_id"],
                "patient_identity_source": "IMAGE_ID_PATIENT_TOKEN_HMAC",
                "density_code": density,
                "density_label": item["density_label"],
                "density_index": item["density_index"],
                "birads_code": item["birads_code"],
                "laterality": item["laterality"],
                "view": item["view"],
                "rows": item["rows"],
                "columns": item["cols"],
                "pixel_dtype": item["pixel_dtype"],
                "transfer_syntax_uid": item["transfer_syntax_uid"],
                "photometric_interpretation": item["photometric_interpretation"],
                "sop_class_uid": item["sop_class_uid"],
                "manufacturer": item["manufacturer"],
                "burned_in_annotation": item["burned_in_annotation"],
            }
        )
        intake_receipts.append(
            {
                "file_sha256": item["image_sha256"],
                "file_size_bytes": item["file_size_bytes"],
                "status": item["intake_status"],
                "reason_codes": item["intake_reason_codes"],
                "patient_internal_id": item["patient_internal_id"],
                "study_internal_id": item["study_internal_id"],
                "series_internal_id": item["series_internal_id"],
                "instance_internal_id": item["instance_internal_id"],
                "duplicate_count": 1,
            }
        )

    manifest_entries.sort(key=lambda item: item["image_sha256"])
    intake_receipts.sort(key=lambda item: item["file_sha256"])
    intake_manifest_payload = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "entries": intake_receipts,
    }
    intake_manifest_sha256 = _canonical_sha256(intake_manifest_payload)
    canonical = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "source_version": EXPECTED_VERSION,
        "license_id": EXPECTED_LICENSE,
        "acquisition_manifest_sha256": acquisition_manifest_sha256,
        "metadata_sha256": lookup.metadata_csv_sha256,
        "intake_manifest_sha256": intake_manifest_sha256,
        "audit_implementation_manifest_sha256": implementation_manifest_sha256,
        "audit_execution_config_sha256": execution_config_sha256,
        "admission_status": dataset_record.admission_status.value,
        "selected_cohort_archives": sorted(COHORT_ARCHIVES),
        "full_cohort_archive_coverage": True,
        "patient_linkage_status": _PATIENT_LINKAGE_PENDING,
        "label_scope_status": _LABEL_SCOPE_UNRESOLVED,
        "entries": manifest_entries,
    }
    canonical["manifest_sha256"] = _canonical_sha256(canonical)
    manifest_path = output_root / "bcqe_density_dataset_manifest.json"
    _atomic_json(manifest_path, canonical)

    class_patient_counts = {
        code: len(patient_sets[code])
        for code in DENSITY_LABELS
    }
    class_complete = all(
        class_images[code] > 0 and class_patient_counts[code] >= 3
        for code in DENSITY_LABELS
    )
    training_eligible = (
        bool(canonical["full_cohort_archive_coverage"])
        and class_complete
        and dataset_record.admission_status.value == "ACCEPTED"
    )
    remote_fcm_eligible, remote_fcm_reasons = evaluate_remote_fcm_eligibility(
        entries=manifest_entries,
        full_cohort_archive_coverage=bool(canonical["full_cohort_archive_coverage"]),
        dataset_record=dataset_record,
    )
    report = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "source_version": EXPECTED_VERSION,
        "license_id": EXPECTED_LICENSE,
        "admission_status": dataset_record.admission_status.value,
        "status": "AUDITED" if training_eligible else "CLASS_COVERAGE_INCOMPLETE",
        "training_eligible": training_eligible,
        "density_classifier_eligible": training_eligible,
        "remote_fcm_eligible": remote_fcm_eligible,
        "remote_fcm_eligibility_reason_codes": list(remote_fcm_reasons),
        "pilot_only": False,
        "full_cohort_archive_coverage": True,
        "acquired_image_count": len(entries),
        "matched_image_count": len(entries),
        "decoded_image_count": len(entries),
        "patient_count": len(patient_ids),
        "class_image_counts": class_images,
        "class_patient_counts": class_patient_counts,
        "birads_image_counts": birads_counts,
        "view_counts": view_counts,
        "laterality_counts": laterality_counts,
        "transfer_syntax_counts": dict(transfer_counts),
        "manufacturer_counts": dict(manufacturer_counts),
        "manifest_sha256": canonical["manifest_sha256"],
        "audit_implementation_manifest_sha256": implementation_manifest_sha256,
        "audit_execution_config_sha256": execution_config_sha256,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "patient_linkage_status": _PATIENT_LINKAGE_PENDING,
        "label_scope_status": _LABEL_SCOPE_UNRESOLVED,
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "whole_archive_md5_verified": False,
        "limitations": [
            "Selective member retrieval does not verify the publisher's whole-archive MD5; members are checked by ZIP CRC-32 and local SHA-256.",
            "ImageID-derived patient HMACs are cross-checked against DICOM PatientID when present, but do not establish longitudinal biological identity.",
            "BI-RADS and density are source metadata assertions; label scope remains unresolved and these fields are not histopathology ground truth or pixel masks.",
            "The FCM density pathway remains exploratory and unsupervised; cluster indices are not tissue labels.",
            "No clinical interpretation, diagnostic performance claim or malignancy pathway is enabled.",
        ],
    }
    _atomic_json(output_root / "bcqe_density_audit_report.json", report)
    journal.set_run_state(run_id, "COMPLETED")
    _atomic_json(
        output_root / "mammo_mx_remote_audit_receipt.json",
        {
            "schema_version": "1.0",
            "run_id": run_id,
            "status": "COMPLETED",
            "completed_image_count": len(entries),
            "manifest_sha256": canonical["manifest_sha256"],
            "remote_fcm_eligible": remote_fcm_eligible,
            "density_classifier_eligible": training_eligible,
            "audit_report_sha256": _canonical_sha256(report),
            "acquisition_manifest_sha256": acquisition_manifest_sha256,
            "metadata_csv_sha256": lookup.metadata_csv_sha256,
            "catalog_sha256": lookup.catalog_sha256,
            "audit_implementation_manifest_sha256": implementation_manifest_sha256,
            "audit_execution_config_sha256": execution_config_sha256,
            "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
            "full_cohort_archive_coverage": True,
            "whole_archive_md5_verified": False,
        },
    )
    return report
