"""Privacy-preserving, dataset-size-independent Mammo-MX ZIP member source.

The catalog persists keyed HMAC references and encrypted member locators, never raw
ImageID/patient tokens or DICOM bytes. Central-directory reconciliation uses HTTP
ranges only. Image bytes flow through the existing BoundedAssetCache and remain leased
until the caller closes the context. The caller must register a verified experiment
result before purging a task's cache working set.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import threading
from typing import Any, Iterator, Mapping, Sequence
import zipfile

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    DENSITY_INDEX,
    RECORD_DOI,
    RECORD_ID,
    _load_metadata,
    _sha256,
    load_dataset_record,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache, StreamingAssetError
from oncoprecision.datasets.zenodo_zip_ranges import (
    EXPECTED_ARCHIVE_MD5,
    HTTPRangeFile,
    MemberReceipt,
    RemoteArchive,
    ZenodoRangeError,
    _safe_member_name,
    resolve_remote_archive,
    stream_zip_member_to_cache,
)
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.engine import patient_pseudonym_from_source_token

EXPECTED_VERSION = "1.0.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ASSET_ID = re.compile(r"^a_[0-9a-f]{64}$")
_PATIENT_ID = re.compile(r"^p_[0-9a-f]{32}$")
_DICOM_SUFFIXES = {".dcm", ".dicom", ".ima"}
_B2_ARCHIVES = tuple(
    f"B2_Part_{part}_of_VII.zip"
    for part in ("I", "II", "III", "IV", "V", "VI", "VII")
)
_ARCHIVE_FOR_COHORT = {
    "B0": ("B0.zip",),
    "B1": ("B1.zip",),
    "B2": _B2_ARCHIVES,
    "B3": ("B3.zip",),
    "B4": ("B4.zip",),
    "B5": ("B5.zip",),
    "B6": ("B6.zip",),
}


class MammoMXRemoteError(RuntimeError):
    """Raised when private locator, source reconciliation, cache or split policy fails."""


@dataclass(frozen=True)
class RemoteAsset:
    asset_id: str
    patient_internal_id: str
    archive_filename: str
    locator_fingerprint: str
    density_code: str
    density_index: int
    birads_code: str
    laterality: str
    view: str
    rows: int
    columns: int
    member_size_bytes: int
    member_compressed_size: int
    member_crc32: str
    source_sha256: str | None
    pixel_sha256: str | None
    transfer_syntax_uid: str | None
    photometric_interpretation: str | None
    manufacturer: str | None
    burned_in_annotation: str | None


@dataclass(frozen=True)
class RemoteCachedImage:
    asset_id: str
    path: Path
    sha256: str
    byte_size: int


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise MammoMXRemoteError("REMOTE_CATALOG_JSON_NOT_CANONICAL") from exc


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _external_path(path: str | Path, code: str) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise MammoMXRemoteError(f"{code}_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    repository = Path(__file__).resolve().parents[3]
    try:
        resolved.relative_to(repository)
    except ValueError:
        return resolved
    raise MammoMXRemoteError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")


def _asset_id(identity_key: bytes, image_id: str) -> str:
    message = f"mammo-mx-image\x00{DATASET_ID}\x00{EXPECTED_VERSION}\x00{image_id}".encode()
    return "a_" + hmac.new(identity_key, message, hashlib.sha256).hexdigest()


def _expected_archives(birads_code: str) -> tuple[str, ...]:
    try:
        return _ARCHIVE_FOR_COHORT[birads_code]
    except KeyError as exc:
        raise MammoMXRemoteError("METADATA_BIRADS_ARCHIVE_MAPPING_INVALID") from exc


def _image_id(row: Mapping[str, Any]) -> str:
    return (
        f"{row['patient']}_{row['laterality']}_{row['view']}_"
        f"{row['birads']}_{row['density_code']}"
    )


def decode_locator_key(value: str) -> bytes:
    """Decode a URL-safe base64 locator key. The key must be stored outside the catalog."""
    import base64
    try:
        key = base64.urlsafe_b64decode(value.encode("ascii") + b"=" * (-len(value) % 4))
    except (ValueError, UnicodeError) as exc:
        raise MammoMXRemoteError("LOCATOR_ENCRYPTION_KEY_ENCODING_INVALID") from exc
    if len(key) != 32:
        raise MammoMXRemoteError("LOCATOR_ENCRYPTION_KEY_MUST_BE_32_BYTES")
    return key


class MammoMXRemoteLocatorCatalog:
    """SQLite metadata catalog with AES-GCM encrypted member paths and HMAC identities."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        identity_key: bytes,
        locator_encryption_key: bytes,
    ) -> None:
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
        if not isinstance(locator_encryption_key, bytes) or len(locator_encryption_key) != 32:
            raise MammoMXRemoteError("LOCATOR_ENCRYPTION_KEY_MUST_BE_32_BYTES")
        self.path = _external_path(database_path, "REMOTE_LOCATOR_DATABASE")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self.identity_key = bytes(identity_key)
        self.locator_key = bytes(locator_encryption_key)
        self._aes = AESGCM(self.locator_key)
        self._lock = threading.RLock()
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
                CREATE TABLE IF NOT EXISTS dataset_index (
                    dataset_id TEXT PRIMARY KEY,
                    dataset_version TEXT NOT NULL,
                    record_id INTEGER NOT NULL,
                    doi TEXT NOT NULL,
                    metadata_sha256 TEXT NOT NULL,
                    locator_index_sha256 TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    asset_count INTEGER NOT NULL,
                    patient_count INTEGER NOT NULL,
                    created_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS asset_locators (
                    asset_id TEXT PRIMARY KEY,
                    patient_internal_id TEXT NOT NULL,
                    archive_filename TEXT NOT NULL,
                    locator_nonce BLOB NOT NULL,
                    locator_ciphertext BLOB NOT NULL,
                    locator_fingerprint TEXT NOT NULL,
                    density_code TEXT NOT NULL,
                    density_index INTEGER NOT NULL CHECK(density_index BETWEEN 0 AND 3),
                    birads_code TEXT NOT NULL,
                    laterality TEXT NOT NULL CHECK(laterality IN ('L','R')),
                    view TEXT NOT NULL CHECK(view IN ('CC','MLO')),
                    rows INTEGER NOT NULL CHECK(rows > 0),
                    columns INTEGER NOT NULL CHECK(columns > 0),
                    member_size_bytes INTEGER NOT NULL CHECK(member_size_bytes > 0),
                    member_compressed_size INTEGER NOT NULL CHECK(member_compressed_size > 0),
                    member_crc32 TEXT NOT NULL,
                    source_sha256 TEXT,
                    pixel_sha256 TEXT,
                    transfer_syntax_uid TEXT,
                    photometric_interpretation TEXT,
                    manufacturer TEXT,
                    burned_in_annotation TEXT,
                    indexed_utc TEXT NOT NULL,
                    audited_utc TEXT,
                    UNIQUE(archive_filename, locator_fingerprint)
                );
                CREATE INDEX IF NOT EXISTS idx_mammo_remote_patient
                    ON asset_locators(patient_internal_id);
                CREATE INDEX IF NOT EXISTS idx_mammo_remote_source_sha
                    ON asset_locators(source_sha256);
                CREATE TABLE IF NOT EXISTS sealed_test_access (
                    dataset_id TEXT PRIMARY KEY,
                    split_manifest_sha256 TEXT NOT NULL,
                    receipt_sha256 TEXT NOT NULL,
                    best_model_sha256 TEXT NOT NULL,
                    configuration_sha256 TEXT NOT NULL,
                    protocol_sha256 TEXT NOT NULL,
                    code_commit_sha TEXT NOT NULL,
                    code_tree_sha TEXT NOT NULL,
                    authorized_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sealed_test_asset_access (
                    asset_id TEXT PRIMARY KEY,
                    split_manifest_sha256 TEXT NOT NULL,
                    receipt_sha256 TEXT NOT NULL,
                    opened_utc TEXT NOT NULL
                );
                """
            )
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(dataset_index)")}
            if "manifest_sha256" not in columns:
                connection.execute("""ALTER TABLE dataset_index ADD COLUMN manifest_sha256 TEXT NOT NULL DEFAULT ''""")
            sealed_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(sealed_test_access)")
            }
            for column in ("protocol_sha256", "code_commit_sha", "code_tree_sha"):
                if column not in sealed_columns:
                    connection.execute(
                        f"ALTER TABLE sealed_test_access ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                    )
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            # Windows ACLs are inherited from the user-owned LocalAppData directory.
            pass

    def _locator_aad(self, asset_id: str, archive_filename: str) -> bytes:
        return (
            f"{DATASET_ID}\x00{EXPECTED_VERSION}\x00{asset_id}\x00{archive_filename}"
        ).encode("utf-8")

    def _encrypt_locator(
        self,
        *,
        asset_id: str,
        archive_filename: str,
        member_path: str,
        patient_token: str,
    ) -> tuple[bytes, bytes, str]:
        safe_path = _safe_member_name(member_path)
        if not isinstance(patient_token, str) or not re.fullmatch(r"\d{6}", patient_token):
            raise MammoMXRemoteError("SOURCE_PATIENT_TOKEN_SCHEMA_INVALID")
        plain = _canonical_bytes({
            "member_path": safe_path,
            "patient_token": patient_token,
        })
        aad = self._locator_aad(asset_id, archive_filename)
        nonce = os.urandom(12)
        cipher = self._aes.encrypt(nonce, plain, aad)
        fingerprint = hmac.new(
            self.locator_key,
            b"mammo-mx-locator-fingerprint\x00" + aad + plain,
            hashlib.sha256,
        ).hexdigest()
        return nonce, cipher, fingerprint

    def register_index(
        self,
        *,
        metadata_sha256: str,
        locator_index_sha256: str,
        manifest_sha256: str,
        records: Sequence[Mapping[str, Any]],
    ) -> None:
        if not all(_SHA256.fullmatch(value) for value in (
            metadata_sha256, locator_index_sha256, manifest_sha256
        )):
            raise MammoMXRemoteError("REMOTE_INDEX_SHA256_INVALID")
        now = datetime.now(timezone.utc).isoformat()
        patient_ids = {str(item["patient_internal_id"]) for item in records}
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM dataset_index WHERE dataset_id=?", (DATASET_ID,)
            ).fetchone()
            if existing is not None and (
                existing["dataset_version"] != EXPECTED_VERSION
                or existing["metadata_sha256"] != metadata_sha256
                or existing["locator_index_sha256"] != locator_index_sha256
                or existing["manifest_sha256"] != manifest_sha256
            ):
                raise MammoMXRemoteError("REMOTE_INDEX_IMMUTABLE_SOURCE_CONFLICT")
            if existing is None:
                connection.execute(
                    """INSERT INTO dataset_index (
                        dataset_id,dataset_version,record_id,doi,metadata_sha256,
                        locator_index_sha256,manifest_sha256,asset_count,patient_count,created_utc
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        DATASET_ID, EXPECTED_VERSION, RECORD_ID, RECORD_DOI,
                        metadata_sha256, locator_index_sha256, manifest_sha256,
                        len(records), len(patient_ids), now,
                    ),
                )
            for item in records:
                connection.execute(
                    """INSERT OR IGNORE INTO asset_locators (
                        asset_id,patient_internal_id,archive_filename,locator_nonce,
                        locator_ciphertext,locator_fingerprint,density_code,density_index,
                        birads_code,laterality,view,rows,columns,member_size_bytes,
                        member_compressed_size,member_crc32,source_sha256,pixel_sha256,
                        transfer_syntax_uid,photometric_interpretation,manufacturer,
                        burned_in_annotation,indexed_utc,audited_utc
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL,NULL,?,NULL)""",
                    (
                        item["asset_id"], item["patient_internal_id"], item["archive_filename"],
                        item["locator_nonce"], item["locator_ciphertext"],
                        item["locator_fingerprint"], item["density_code"], item["density_index"],
                        item["birads_code"], item["laterality"], item["view"], item["rows"],
                        item["columns"], item["member_size_bytes"], item["member_compressed_size"],
                        item["member_crc32"], now,
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM asset_locators WHERE asset_id=?", (item["asset_id"],)
                ).fetchone()
                if row is None or (
                    row["patient_internal_id"] != item["patient_internal_id"]
                    or row["archive_filename"] != item["archive_filename"]
                    or row["locator_fingerprint"] != item["locator_fingerprint"]
                    or row["density_code"] != item["density_code"]
                    or row["birads_code"] != item["birads_code"]
                    or row["member_crc32"] != item["member_crc32"]
                    or row["member_size_bytes"] != item["member_size_bytes"]
                ):
                    raise MammoMXRemoteError("REMOTE_LOCATOR_IMMUTABLE_CONFLICT")

    def index_summary(self) -> dict[str, Any]:
        with self._connect() as connection:
            dataset = connection.execute(
                "SELECT * FROM dataset_index WHERE dataset_id=?", (DATASET_ID,)
            ).fetchone()
            if dataset is None:
                raise MammoMXRemoteError("REMOTE_LOCATOR_INDEX_NOT_CREATED")
            counts = connection.execute(
                "SELECT density_code,COUNT(*) AS n FROM asset_locators GROUP BY density_code"
            ).fetchall()
            total = connection.execute("SELECT COUNT(*) FROM asset_locators").fetchone()[0]
            patients = connection.execute(
                "SELECT COUNT(DISTINCT patient_internal_id) FROM asset_locators"
            ).fetchone()[0]
        return {
            "dataset_id": DATASET_ID,
            "dataset_version": EXPECTED_VERSION,
            "record_id": RECORD_ID,
            "metadata_sha256": dataset["metadata_sha256"],
            "locator_index_sha256": dataset["locator_index_sha256"],
            "manifest_sha256": dataset["manifest_sha256"],
            "asset_count": int(total),
            "patient_count": int(patients),
            "cohort_image_counts": {row["density_code"]: int(row["n"]) for row in counts},
            "pixel_bytes_stored_in_catalog": 0,
            "raw_member_paths_encrypted": True,
        }

    def list_assets(self) -> list[RemoteAsset]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM asset_locators ORDER BY asset_id"
            ).fetchall()
        return [self._to_asset(row) for row in rows]

    def get_asset(self, asset_id: str) -> RemoteAsset:
        if not _ASSET_ID.fullmatch(asset_id):
            raise MammoMXRemoteError("REMOTE_ASSET_ID_INVALID")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM asset_locators WHERE asset_id=?", (asset_id,)
            ).fetchone()
        if row is None:
            raise MammoMXRemoteError("REMOTE_ASSET_NOT_INDEXED")
        return self._to_asset(row)

    @staticmethod
    def _to_asset(row: sqlite3.Row) -> RemoteAsset:
        return RemoteAsset(
            asset_id=row["asset_id"],
            patient_internal_id=row["patient_internal_id"],
            archive_filename=row["archive_filename"],
            locator_fingerprint=row["locator_fingerprint"],
            density_code=row["density_code"],
            density_index=int(row["density_index"]),
            birads_code=row["birads_code"],
            laterality=row["laterality"],
            view=row["view"],
            rows=int(row["rows"]),
            columns=int(row["columns"]),
            member_size_bytes=int(row["member_size_bytes"]),
            member_compressed_size=int(row["member_compressed_size"]),
            member_crc32=row["member_crc32"],
            source_sha256=row["source_sha256"],
            pixel_sha256=row["pixel_sha256"],
            transfer_syntax_uid=row["transfer_syntax_uid"],
            photometric_interpretation=row["photometric_interpretation"],
            manufacturer=row["manufacturer"],
            burned_in_annotation=row["burned_in_annotation"],
        )

    def decrypt_locator(self, asset: RemoteAsset) -> tuple[str, str]:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT locator_nonce,locator_ciphertext
                   FROM asset_locators WHERE asset_id=?""",
                (asset.asset_id,),
            ).fetchone()
        if row is None:
            raise MammoMXRemoteError("REMOTE_ASSET_NOT_INDEXED")
        try:
            plain = self._aes.decrypt(
                bytes(row["locator_nonce"]),
                bytes(row["locator_ciphertext"]),
                self._locator_aad(asset.asset_id, asset.archive_filename),
            )
            payload = json.loads(plain.decode("utf-8"))
        except Exception as exc:
            raise MammoMXRemoteError("REMOTE_LOCATOR_AUTHENTICATION_FAILED") from exc
        if not isinstance(payload, dict) or set(payload) != {"member_path", "patient_token"}:
            raise MammoMXRemoteError("REMOTE_LOCATOR_PLAINTEXT_SCHEMA_INVALID")
        member_path = _safe_member_name(payload["member_path"])
        patient_token = payload["patient_token"]
        if not isinstance(patient_token, str) or not re.fullmatch(r"\d{6}", patient_token):
            raise MammoMXRemoteError("REMOTE_LOCATOR_PATIENT_TOKEN_INVALID")
        return member_path, patient_token

    def bind_content(
        self,
        asset_id: str,
        *,
        source_sha256: str,
        pixel_sha256: str,
        transfer_syntax_uid: str | None,
        photometric_interpretation: str | None,
        manufacturer: str | None,
        burned_in_annotation: str | None,
    ) -> None:
        if not _SHA256.fullmatch(source_sha256) or not _SHA256.fullmatch(pixel_sha256):
            raise MammoMXRemoteError("REMOTE_DICOM_CONTENT_HASH_INVALID")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT source_sha256,pixel_sha256,transfer_syntax_uid,photometric_interpretation,
                   manufacturer,burned_in_annotation FROM asset_locators WHERE asset_id=?""",
                (asset_id,),
            ).fetchone()
            if row is None:
                raise MammoMXRemoteError("REMOTE_ASSET_NOT_INDEXED")
            if row["source_sha256"] not in (None, source_sha256):
                raise MammoMXRemoteError("REMOTE_SOURCE_HASH_DRIFT")
            if row["pixel_sha256"] not in (None, pixel_sha256):
                raise MammoMXRemoteError("REMOTE_PIXEL_HASH_DRIFT")
            for key, value in (
                ("transfer_syntax_uid", transfer_syntax_uid),
                ("photometric_interpretation", photometric_interpretation),
                ("manufacturer", manufacturer),
                ("burned_in_annotation", burned_in_annotation),
            ):
                if row[key] not in (None, value):
                    raise MammoMXRemoteError("REMOTE_DICOM_METADATA_DRIFT")
            connection.execute(
                """UPDATE asset_locators SET source_sha256=?,pixel_sha256=?,
                   transfer_syntax_uid=?,photometric_interpretation=?,manufacturer=?,
                   burned_in_annotation=?,audited_utc=?
                   WHERE asset_id=?""",
                (
                    source_sha256, pixel_sha256, transfer_syntax_uid,
                    photometric_interpretation, manufacturer, burned_in_annotation,
                    datetime.now(timezone.utc).isoformat(), asset_id,
                ),
            )

    def configure_sealed_split(
        self,
        split_manifest: Mapping[str, Any],
        *,
        verified_split_sha256: str | None = None,
    ) -> dict[str, str]:
        """Bind every pseudonymous patient to one hash-verified patient partition."""
        split_payload = dict(split_manifest)
        declared_split_sha = split_payload.pop("split_manifest_sha256", None)
        if declared_split_sha is not None:
            if (
                not isinstance(declared_split_sha, str)
                or not _SHA256.fullmatch(declared_split_sha)
                or _canonical_sha256(split_payload) != declared_split_sha
            ):
                raise MammoMXRemoteError("REMOTE_SPLIT_MANIFEST_HASH_MISMATCH")
        if verified_split_sha256 is not None:
            if not _SHA256.fullmatch(verified_split_sha256):
                raise MammoMXRemoteError("REMOTE_SPLIT_VERIFIED_HASH_INVALID")
            if declared_split_sha is not None and declared_split_sha != verified_split_sha256:
                # Bundles use a raw file SHA-256 while generated local split manifests
                # embed a canonical payload SHA; explicit verified bundle SHA is authoritative.
                pass
            resolved_split_sha = verified_split_sha256
        else:
            resolved_split_sha = declared_split_sha
        if not isinstance(resolved_split_sha, str) or not _SHA256.fullmatch(resolved_split_sha):
            raise MammoMXRemoteError("REMOTE_SPLIT_MANIFEST_HASH_REQUIRED")
        with self._connect() as connection:
            dataset = connection.execute(
                "SELECT manifest_sha256 FROM dataset_index WHERE dataset_id=?",
                (DATASET_ID,),
            ).fetchone()
            catalog_patients = {
                row[0] for row in connection.execute(
                    "SELECT DISTINCT patient_internal_id FROM asset_locators"
                ).fetchall()
            }
        if dataset is None:
            raise MammoMXRemoteError("REMOTE_LOCATOR_INDEX_NOT_CREATED")
        if split_manifest.get("dataset_manifest_sha256") != dataset["manifest_sha256"]:
            raise MammoMXRemoteError("REMOTE_SPLIT_INDEX_HASH_MISMATCH")
        if split_manifest.get("split_unit") != "PATIENT":
            raise MammoMXRemoteError("REMOTE_SPLIT_UNIT_MUST_BE_PATIENT")
        allowed_test_policies = {
            "NO_TEST_ACCESS_BEFORE_FREEZE",
            "TEST_PATIENTS_ARE_NOT_USED_FOR_CHECKPOINT_SELECTION",
        }
        if split_manifest.get("sealed_test_policy") not in allowed_test_policies:
            raise MammoMXRemoteError("REMOTE_SEALED_TEST_POLICY_INVALID")
        patient_to_split: dict[str, str] = {}
        splits = split_manifest.get("splits")
        if isinstance(splits, dict):
            if set(splits) != {"train", "validation", "test"}:
                raise MammoMXRemoteError("REMOTE_SPLIT_PARTITIONS_INVALID")
            for name, values in splits.items():
                if not isinstance(values, list) or not values:
                    raise MammoMXRemoteError("REMOTE_SPLIT_PARTITION_EMPTY_OR_INVALID")
                for patient in values:
                    if not isinstance(patient, str) or not _PATIENT_ID.fullmatch(patient):
                        raise MammoMXRemoteError("REMOTE_SPLIT_PATIENT_TOKEN_INVALID")
                    if patient in patient_to_split:
                        raise MammoMXRemoteError("REMOTE_SPLIT_PATIENT_LEAKAGE")
                    patient_to_split[patient] = name
        else:
            # Experiment Bundle schema stores opaque SHA-256 patient group keys.
            # Reverse only against the catalog's own HMAC patient IDs; raw IDs are never introduced.
            patient_by_group_hash = {
                hashlib.sha256(patient.encode("utf-8")).hexdigest(): patient
                for patient in catalog_patients
            }
            groups = split_manifest.get("groups")
            partition_names = {"TRAIN": "train", "VALIDATION": "validation", "TEST": "test"}
            if not isinstance(groups, list) or not groups:
                raise MammoMXRemoteError("REMOTE_SPLIT_PARTITIONS_INVALID")
            for group in groups:
                if (
                    not isinstance(group, dict)
                    or set(group) != {"group_sha256", "partition"}
                    or group.get("partition") not in partition_names
                ):
                    raise MammoMXRemoteError("REMOTE_SPLIT_GROUP_INVALID")
                group_hash = group.get("group_sha256")
                patient = patient_by_group_hash.get(group_hash)
                if patient is None or patient in patient_to_split:
                    raise MammoMXRemoteError("REMOTE_SPLIT_UNKNOWN_OR_DUPLICATE_GROUP")
                patient_to_split[patient] = partition_names[group["partition"]]
        if set(patient_to_split) != catalog_patients:
            raise MammoMXRemoteError("REMOTE_SPLIT_PATIENT_COVERAGE_MISMATCH")
        if set(patient_to_split.values()) != {"train", "validation", "test"}:
            raise MammoMXRemoteError("REMOTE_SPLIT_REQUIRED_PARTITION_EMPTY")
        self._split_manifest_sha256 = resolved_split_sha
        return patient_to_split

    def claim_sealed_test_access(
        self,
        *,
        split_manifest_sha256: str,
        receipt_sha256: str,
        best_model_sha256: str,
        configuration_sha256: str,
        protocol_sha256: str,
        code_commit_sha: str,
        code_tree_sha: str,
    ) -> None:
        for digest in (
            split_manifest_sha256, receipt_sha256, best_model_sha256,
            configuration_sha256, protocol_sha256,
        ):
            if not _SHA256.fullmatch(digest):
                raise MammoMXRemoteError("SEALED_TEST_RECEIPT_HASH_INVALID")
        for value in (code_commit_sha, code_tree_sha):
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
                raise MammoMXRemoteError("SEALED_TEST_CODE_PROVENANCE_INVALID")
        with self._connect() as connection:
            try:
                connection.execute(
                    """INSERT INTO sealed_test_access (
                        dataset_id,split_manifest_sha256,receipt_sha256,best_model_sha256,
                        configuration_sha256,protocol_sha256,code_commit_sha,code_tree_sha,
                        authorized_utc
                    ) VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        DATASET_ID, split_manifest_sha256, receipt_sha256,
                        best_model_sha256, configuration_sha256, protocol_sha256,
                        code_commit_sha, code_tree_sha,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise MammoMXRemoteError("SEALED_TEST_ALREADY_ACCESSED_FOR_DATASET") from exc

    def sealed_test_is_authorized(
        self,
        split_manifest_sha256: str,
        *,
        protocol_sha256: str,
        code_commit_sha: str,
        code_tree_sha: str,
    ) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT 1 FROM sealed_test_access
                   WHERE dataset_id=? AND split_manifest_sha256=? AND protocol_sha256=?
                   AND code_commit_sha=? AND code_tree_sha=?""",
                (
                    DATASET_ID, split_manifest_sha256, protocol_sha256,
                    code_commit_sha, code_tree_sha,
                ),
            ).fetchone()
        return row is not None


    def claim_sealed_test_asset_access(
        self,
        asset_id: str,
        *,
        split_manifest_sha256: str,
    ) -> None:
        if not _ASSET_ID.fullmatch(asset_id) or not _SHA256.fullmatch(split_manifest_sha256):
            raise MammoMXRemoteError("SEALED_TEST_ASSET_ACCESS_BINDING_INVALID")
        with self._connect() as connection:
            try:
                connection.execute(
                    """INSERT INTO sealed_test_asset_access (
                        asset_id,split_manifest_sha256,receipt_sha256,opened_utc
                    ) SELECT ?,?,?,?
                    WHERE EXISTS (
                        SELECT 1 FROM sealed_test_access
                        WHERE dataset_id=? AND split_manifest_sha256=?
                    )""",
                    (
                        asset_id, split_manifest_sha256,
                        self._sealed_test_receipt_sha256(split_manifest_sha256),
                        datetime.now(timezone.utc).isoformat(),
                        DATASET_ID, split_manifest_sha256,
                    ),
                )
                if connection.execute(
                    "SELECT changes()"
                ).fetchone()[0] != 1:
                    raise MammoMXRemoteError("SEALED_TEST_NOT_AUTHORIZED_BEFORE_REMOTE_FETCH")
            except sqlite3.IntegrityError as exc:
                raise MammoMXRemoteError("SEALED_TEST_ASSET_ALREADY_ACCESSED") from exc

    def _sealed_test_receipt_sha256(self, split_manifest_sha256: str) -> str:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT receipt_sha256 FROM sealed_test_access
                   WHERE dataset_id=? AND split_manifest_sha256=?""",
                (DATASET_ID, split_manifest_sha256),
            ).fetchone()
        if row is None:
            raise MammoMXRemoteError("SEALED_TEST_NOT_AUTHORIZED_BEFORE_REMOTE_FETCH")
        return str(row["receipt_sha256"])

    def task_receipt_entries(self, asset_ids: Sequence[str]) -> list[dict[str, Any]]:
        records = []
        for asset_id in sorted(set(asset_ids)):
            asset = self.get_asset(asset_id)
            if asset.source_sha256 is None or asset.pixel_sha256 is None:
                raise MammoMXRemoteError("TASK_ASSET_NOT_PIXEL_AUDITED")
            records.append({
                "asset_id": asset.asset_id,
                "source_sha256": asset.source_sha256,
                "pixel_sha256": asset.pixel_sha256,
                "member_size_bytes": asset.member_size_bytes,
                "member_crc32": asset.member_crc32,
            })
        return records


def build_mammo_mx_remote_locator_index(
    *,
    metadata_csv: str | Path,
    dataset_record_path: str | Path,
    catalog: MammoMXRemoteLocatorCatalog,
    output_manifest_path: str | Path,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Build an encrypted remote source manifest without downloading a DICOM member."""
    metadata_path = Path(metadata_csv).expanduser().resolve(strict=True)
    _external_path(metadata_path, "MAMMO_METADATA_CSV")
    record_path = Path(dataset_record_path).expanduser().resolve(strict=True)
    _external_path(record_path, "MAMMO_DATASET_RECORD")
    record = load_dataset_record(record_path)
    if record.dataset_id != DATASET_ID:
        raise MammoMXRemoteError("DATASET_RECORD_ID_MISMATCH")
    if record.version not in {"UNKNOWN", EXPECTED_VERSION}:
        raise MammoMXRemoteError("DATASET_RECORD_VERSION_MISMATCH")
    if record.license_id != "cc-by-4.0":
        raise MammoMXRemoteError("DATASET_RECORD_LICENSE_MISMATCH")

    metadata_sha256 = _sha256(metadata_path)
    rows = _load_metadata(metadata_path)
    metadata_by_id = {_image_id(row): row for row in rows}
    if len(metadata_by_id) != len(rows):
        raise MammoMXRemoteError("METADATA_IMAGE_ID_COLLISION")

    required_archives = sorted(COHORT_ARCHIVES)
    found: dict[str, tuple[str, str, int, int, str]] = {}
    archive_image_counts: dict[str, int] = {}
    for filename in required_archives:
        archive = resolve_remote_archive(filename, timeout=timeout)
        count = 0
        with HTTPRangeFile(
            archive.url,
            size_bytes=archive.size_bytes,
            etag=archive.etag,
            timeout=timeout,
        ) as remote:
            try:
                with zipfile.ZipFile(remote, "r", allowZip64=True) as source:
                    duplicate_names: set[str] = set()
                    for info in source.infolist():
                        if info.is_dir():
                            continue
                        member = _safe_member_name(info.filename)
                        if member in duplicate_names:
                            raise MammoMXRemoteError("ZIP_ARCHIVE_DUPLICATE_MEMBER_NAME")
                        duplicate_names.add(member)
                        basename = PurePosixPath(member).name
                        suffix = PurePosixPath(basename).suffix.lower()
                        image_id = (
                            PurePosixPath(basename).stem
                            if suffix in _DICOM_SUFFIXES else basename
                        )
                        row = metadata_by_id.get(image_id)
                        if row is None:
                            if suffix in _DICOM_SUFFIXES:
                                raise MammoMXRemoteError("ZIP_ARCHIVE_HAS_UNMAPPED_DICOM_MEMBER")
                            continue
                        if filename not in _expected_archives(row["birads"]):
                            raise MammoMXRemoteError("ZIP_IMAGE_MEMBER_IN_WRONG_COHORT_ARCHIVE")
                        if image_id in found:
                            raise MammoMXRemoteError("METADATA_IMAGE_HAS_DUPLICATE_ZIP_MEMBERS")
                        if info.file_size <= 0 or info.compress_size <= 0:
                            raise MammoMXRemoteError("ZIP_MEMBER_SIZE_INVALID")
                        if info.flag_bits & 0x1:
                            raise MammoMXRemoteError("ZIP_MEMBER_ENCRYPTED")
                        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                            raise MammoMXRemoteError("ZIP_MEMBER_COMPRESSION_UNSUPPORTED")
                        found[image_id] = (
                            filename, member, int(info.file_size), int(info.compress_size),
                            f"{info.CRC:08x}",
                        )
                        count += 1
            except zipfile.BadZipFile as exc:
                raise MammoMXRemoteError("REMOTE_ZIP_CENTRAL_DIRECTORY_INVALID") from exc
        archive_image_counts[filename] = count

    if set(found) != set(metadata_by_id):
        raise MammoMXRemoteError("REMOTE_ZIP_METADATA_MEMBER_SET_MISMATCH")

    records: list[dict[str, Any]] = []
    manifest_entries: list[dict[str, Any]] = []
    for image_id, row in metadata_by_id.items():
        archive_name, member_name, member_size, compressed_size, crc32 = found[image_id]
        asset_id = _asset_id(catalog.identity_key, image_id)
        patient_id = patient_pseudonym_from_source_token(
            catalog.identity_key,
            dataset_id=DATASET_ID,
            source_token=row["patient"],
        )
        nonce, ciphertext, fingerprint = catalog._encrypt_locator(
            asset_id=asset_id,
            archive_filename=archive_name,
            member_path=member_name,
            patient_token=row["patient"],
        )
        records.append({
            "asset_id": asset_id,
            "patient_internal_id": patient_id,
            "archive_filename": archive_name,
            "locator_nonce": nonce,
            "locator_ciphertext": ciphertext,
            "locator_fingerprint": fingerprint,
            "density_code": row["density_code"],
            "density_index": int(row["density_index"]),
            "birads_code": row["birads"],
            "laterality": row["laterality"],
            "view": row["view"],
            "rows": int(row["rows"]),
            "columns": int(row["columns"]),
            "member_size_bytes": member_size,
            "member_compressed_size": compressed_size,
            "member_crc32": crc32,
        })
        manifest_entries.append({
            "asset_id": asset_id,
            "patient_internal_id": patient_id,
            "density_code": row["density_code"],
            "density_index": int(row["density_index"]),
            "birads_code": row["birads"],
            "laterality": row["laterality"],
            "view": row["view"],
            "rows": int(row["rows"]),
            "columns": int(row["columns"]),
        })

    index_projection = [
        {
            key: item[key] for key in (
                "asset_id", "patient_internal_id", "archive_filename",
                "locator_fingerprint", "density_code", "density_index",
                "birads_code", "laterality", "view", "rows", "columns",
                "member_size_bytes", "member_compressed_size", "member_crc32",
            )
        }
        for item in sorted(records, key=lambda item: item["asset_id"])
    ]
    locator_index_sha256 = _canonical_sha256({
        "dataset_id": DATASET_ID,
        "dataset_version": EXPECTED_VERSION,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "metadata_sha256": metadata_sha256,
        "assets": index_projection,
    })
    manifest = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "source_version": EXPECTED_VERSION,
        "source_mode": "ZENODO_ZIP_MEMBER_RANGE",
        "license_id": record.license_id,
        "admission_status": record.admission_status.value,
        "metadata_sha256": metadata_sha256,
        "locator_index_sha256": locator_index_sha256,
        "full_cohort_archive_coverage": (
            set(archive_image_counts) == set(required_archives)
            and len(found) == len(metadata_by_id)
        ),
        "asset_count": len(records),
        "patient_count": len({item["patient_internal_id"] for item in records}),
        "archive_member_counts": archive_image_counts,
        "patient_identity": "AIME_SOURCE_OVERRIDE_HMAC_V1",
        "locator_storage": "AES-256-GCM_ENCRYPTED_MEMBER_PATH_AND_SOURCE_PATIENT_TOKEN",
        "pixel_bytes_downloaded": 0,
        "pixel_bytes_stored_in_catalog": 0,
        "entries": sorted(manifest_entries, key=lambda item: item["asset_id"]),
        "source_integrity_status": "MEMBER_DIRECTORY_METADATA_RECONCILED_PIXELS_NOT_ACCESSED",
        "training_eligible": False,
        "clinical_use": False,
        "limitations": [
            "ZIP central-directory and Metadata.csv linkage is verified; DICOM member contents and CRC are not yet retrieved or checked.",
            "The index does not grant dataset admission, rights, ethics/privacy authorization or training eligibility.",
            "Raw member paths and source patient tokens are AES-GCM encrypted in the SQLite catalog.",
        ],
    }
    manifest["manifest_sha256"] = _canonical_sha256(manifest)
    catalog.register_index(
        metadata_sha256=metadata_sha256,
        locator_index_sha256=locator_index_sha256,
        manifest_sha256=manifest["manifest_sha256"],
        records=records,
    )
    target = _external_path(output_manifest_path, "REMOTE_LOCATOR_MANIFEST")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    temporary.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return manifest


class MammoMXRemoteAssetSource:
    """Remote DICOM source over encrypted locators + existing bounded cache."""

    def __init__(
        self,
        *,
        catalog: MammoMXRemoteLocatorCatalog,
        cache: BoundedAssetCache,
        split_manifest: Mapping[str, Any],
        split_manifest_sha256: str | None = None,
        expected_protocol_sha256: str | None = None,
        expected_code_commit_sha: str | None = None,
        expected_code_tree_sha: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.catalog = catalog
        self.cache = cache
        self.timeout = timeout
        self.patient_to_split = catalog.configure_sealed_split(
            split_manifest,
            verified_split_sha256=split_manifest_sha256,
        )
        self.split_manifest_sha256 = catalog._split_manifest_sha256
        self.expected_protocol_sha256 = expected_protocol_sha256
        self.expected_code_commit_sha = expected_code_commit_sha
        self.expected_code_tree_sha = expected_code_tree_sha
        self._used_asset_ids: set[str] = set()
        self._lock = threading.RLock()
        self._archives: dict[str, RemoteArchive] = {}

    def _archive(self, filename: str) -> RemoteArchive:
        with self._lock:
            archive = self._archives.get(filename)
            if archive is None:
                archive = resolve_remote_archive(filename, timeout=self.timeout)
                self._archives[filename] = archive
            return archive

    @contextmanager
    def open_asset(
        self,
        asset_id: str,
        *,
        purpose: str,
        evict_after_use: bool = False,
    ) -> Iterator[RemoteCachedImage]:
        asset = self.catalog.get_asset(asset_id)
        split = self.patient_to_split.get(asset.patient_internal_id)
        if split is None:
            raise MammoMXRemoteError("REMOTE_ASSET_PATIENT_NOT_IN_FROZEN_SPLIT")
        allowed = {
            "TRAINING": "train",
            "VALIDATION": "validation",
            "SEALED_TEST": "test",
        }
        if purpose not in allowed or split != allowed[purpose]:
            raise MammoMXRemoteError("REMOTE_ASSET_SPLIT_PURPOSE_MISMATCH")
        if purpose == "SEALED_TEST":
            if not all((
                self.expected_protocol_sha256,
                self.expected_code_commit_sha,
                self.expected_code_tree_sha,
            )):
                raise MammoMXRemoteError("SEALED_TEST_FROZEN_PROTOCOL_AND_CODE_REQUIRED")
            if not self.catalog.sealed_test_is_authorized(
                self.split_manifest_sha256,
                protocol_sha256=self.expected_protocol_sha256,
                code_commit_sha=self.expected_code_commit_sha,
                code_tree_sha=self.expected_code_tree_sha,
            ):
                raise MammoMXRemoteError("SEALED_TEST_NOT_AUTHORIZED_BEFORE_REMOTE_FETCH")
            self.catalog.claim_sealed_test_asset_access(
                asset_id,
                split_manifest_sha256=self.split_manifest_sha256,
            )

        cache_context = None
        lease = None
        direct_lease_id: str | None = None
        invalidate_after_release = False
        processing_failed = False
        try:
            try:
                cache_context = self.cache.acquire(asset_id)
                lease = cache_context.__enter__()
            except StreamingAssetError as exc:
                cache_context = None
                if str(exc) == "CACHE_MISS":
                    pass
                elif str(exc) in {
                    "CACHE_OBJECT_INTEGRITY_FAILURE",
                    "CACHE_OBJECT_MISSING_OR_SYMLINK",
                }:
                    self.cache.invalidate_object_for_asset(asset_id)
                else:
                    raise
                member_path, _patient_token = self.catalog.decrypt_locator(asset)
                receipt: MemberReceipt = stream_zip_member_to_cache(
                    self._archive(asset.archive_filename),
                    member_path,
                    asset_id=asset_id,
                    cache=self.cache,
                    staging_root=self.cache.root / "staging",
                    max_member_bytes=self.cache.max_bytes,
                )
                lease = receipt.cache_lease
                direct_lease_id = lease.lease_id
                if (
                    receipt.member_size_bytes != asset.member_size_bytes
                    or receipt.member_compressed_size != asset.member_compressed_size
                    or receipt.crc32 != asset.member_crc32
                ):
                    invalidate_after_release = True
                    raise MammoMXRemoteError("ZIP_MEMBER_DIRECTORY_RECEIPT_MISMATCH")
            if lease is None:
                raise MammoMXRemoteError("REMOTE_CACHE_LEASE_NOT_ACQUIRED")
            if asset.source_sha256 is not None and lease.sha256 != asset.source_sha256:
                invalidate_after_release = True
                raise MammoMXRemoteError("REMOTE_SOURCE_HASH_DRIFT")
            self.catalog.bind_content(
                asset_id,
                source_sha256=lease.sha256,
                pixel_sha256=asset.pixel_sha256 or "0" * 64,
                transfer_syntax_uid=asset.transfer_syntax_uid,
                photometric_interpretation=asset.photometric_interpretation,
                manufacturer=asset.manufacturer,
                burned_in_annotation=asset.burned_in_annotation,
            ) if asset.pixel_sha256 is not None else self._bind_source_only(asset_id, lease.sha256)
            try:
                yield RemoteCachedImage(
                    asset_id=asset_id,
                    path=lease.path,
                    sha256=lease.sha256,
                    byte_size=lease.byte_size,
                )
            except BaseException:
                processing_failed = True
                raise
        finally:
            if cache_context is not None and lease is not None:
                cache_context.__exit__(None, None, None)
            elif direct_lease_id is not None:
                self.cache.release_lease(direct_lease_id)
            if evict_after_use or invalidate_after_release or processing_failed:
                try:
                    self.cache.evict_asset(asset_id)
                except StreamingAssetError as exc:
                    if str(exc) != "CACHE_ASSET_HAS_ACTIVE_LEASE":
                        raise

    def _bind_source_only(self, asset_id: str, digest: str) -> None:
        # Pixel hashes are deliberately bound only after DICOM decode/validation.
        with self.catalog._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT source_sha256 FROM asset_locators WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
            if row is None or row["source_sha256"] not in (None, digest):
                raise MammoMXRemoteError("REMOTE_SOURCE_HASH_DRIFT")
            connection.execute(
                "UPDATE asset_locators SET source_sha256=? WHERE asset_id=?",
                (digest, asset_id),
            )

    def verify_decoded_image(self, asset_id: str, image: Any, *, path: str | Path) -> None:
        asset = self.catalog.get_asset(asset_id)
        source_sha = getattr(image, "source_file_sha256", None)
        if source_sha != asset.source_sha256:
            raise MammoMXRemoteError("REMOTE_DICOM_SOURCE_HASH_MISMATCH")
        pixels = getattr(image, "pixels", None)
        if pixels is None or getattr(pixels, "ndim", None) != 2:
            raise MammoMXRemoteError("REMOTE_DICOM_PIXEL_MATRIX_INVALID")
        if tuple(pixels.shape) != (asset.rows, asset.columns):
            raise MammoMXRemoteError("REMOTE_DICOM_DIMENSIONS_MISMATCH")
        metadata = getattr(image, "metadata", None)
        if metadata is None:
            raise MammoMXRemoteError("REMOTE_DICOM_METADATA_MISSING")
        if metadata.laterality and str(metadata.laterality).upper() != asset.laterality:
            raise MammoMXRemoteError("REMOTE_DICOM_LATERALITY_MISMATCH")
        if metadata.view_position and str(metadata.view_position).upper() != asset.view:
            raise MammoMXRemoteError("REMOTE_DICOM_VIEW_MISMATCH")
        if getattr(metadata, "burned_in_annotation", None) == "YES":
            raise MammoMXRemoteError("REMOTE_DICOM_BURNED_IN_ANNOTATION_YES")
        pixel_sha = hashlib.sha256(
            __import__("numpy").ascontiguousarray(pixels).tobytes(order="C")
        ).hexdigest()
        if asset.pixel_sha256 is not None and asset.pixel_sha256 != pixel_sha:
            raise MammoMXRemoteError("REMOTE_PIXEL_HASH_DRIFT")
        _member_path, patient_token = self.catalog.decrypt_locator(asset)
        try:
            import pydicom
            ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=False)
        except Exception as exc:
            raise MammoMXRemoteError("REMOTE_DICOM_HEADER_READ_FAILED") from exc
        dicom_patient_id = str(getattr(ds, "PatientID", "") or "").strip()
        if dicom_patient_id and dicom_patient_id != patient_token:
            raise MammoMXRemoteError("REMOTE_DICOM_PATIENT_LINKAGE_MISMATCH")
        self.catalog.bind_content(
            asset_id,
            source_sha256=source_sha,
            pixel_sha256=pixel_sha,
            transfer_syntax_uid=metadata.transfer_syntax_uid,
            photometric_interpretation=metadata.photometric_interpretation,
            manufacturer=metadata.manufacturer,
            burned_in_annotation=metadata.burned_in_annotation or "UNKNOWN",
        )
        with self._lock:
            self._used_asset_ids.add(asset_id)

    def authorize_sealed_test(
        self,
        *,
        receipt_payload: Mapping[str, Any],
        receipt_sha256: str,
    ) -> None:
        if receipt_payload.get("dataset_manifest_sha256") != self.catalog.index_summary()["manifest_sha256"]:
            raise MammoMXRemoteError("SEALED_TEST_DATASET_MANIFEST_MISMATCH")
        if receipt_payload.get("split_manifest_sha256") != self.split_manifest_sha256:
            raise MammoMXRemoteError("SEALED_TEST_SPLIT_MANIFEST_MISMATCH")
        for key, expected in (
            ("protocol_sha256", self.expected_protocol_sha256),
            ("code_commit_sha", self.expected_code_commit_sha),
            ("code_tree_sha", self.expected_code_tree_sha),
        ):
            if not expected or receipt_payload.get(key) != expected:
                raise MammoMXRemoteError("SEALED_TEST_FROZEN_PROTOCOL_OR_CODE_MISMATCH")
        payload = dict(receipt_payload)
        declared_payload_sha = payload.pop("receipt_sha256", None)
        if not isinstance(declared_payload_sha, str) or _canonical_sha256(payload) != declared_payload_sha:
            raise MammoMXRemoteError("SEALED_TEST_RECEIPT_PAYLOAD_HASH_MISMATCH")
        serialized = (
            json.dumps(
                dict(receipt_payload),
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ) + "\n"
        ).encode("utf-8")
        if hashlib.sha256(serialized).hexdigest() != receipt_sha256:
            raise MammoMXRemoteError("SEALED_TEST_RECEIPT_FILE_HASH_MISMATCH")
        self.catalog.claim_sealed_test_access(
            split_manifest_sha256=self.split_manifest_sha256,
            receipt_sha256=receipt_sha256,
            best_model_sha256=str(receipt_payload.get("best_model_sha256") or ""),
            configuration_sha256=str(receipt_payload.get("configuration_sha256") or ""),
            protocol_sha256=str(receipt_payload.get("protocol_sha256") or ""),
            code_commit_sha=str(receipt_payload.get("code_commit_sha") or ""),
            code_tree_sha=str(receipt_payload.get("code_tree_sha") or ""),
        )


    def finalize_task_receipt(
        self,
        output_path: str | Path,
        *,
        task_id: str,
        dataset_manifest_sha256: str,
        protocol_sha256: str,
        configuration_sha256: str,
    ) -> dict[str, Any]:
        with self._lock:
            asset_ids = sorted(self._used_asset_ids)
        entries = self.catalog.task_receipt_entries(asset_ids)
        payload = {
            "schema_version": "1.0",
            "dataset_id": DATASET_ID,
            "dataset_manifest_sha256": dataset_manifest_sha256,
            "split_manifest_sha256": self.split_manifest_sha256,
            "task_id": task_id,
            "protocol_sha256": protocol_sha256,
            "configuration_sha256": configuration_sha256,
            "asset_count": len(entries),
            "assets": entries,
            "created_utc": datetime.now(timezone.utc).isoformat(),
        }
        payload["receipt_sha256"] = _canonical_sha256(payload)
        target = _external_path(output_path, "REMOTE_TASK_RECEIPT")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".part")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(target)
        return payload

    def purge_after_verified_result(self, registration: Mapping[str, Any]) -> dict[str, Any]:
        evidence = registration.get("result_evidence")
        if (
            registration.get("status") != "REGISTERED_AND_VERIFIED"
            or not isinstance(evidence, dict)
            or evidence.get("status") != "PASS"
        ):
            raise MammoMXRemoteError("RAW_CACHE_PURGE_REQUIRES_VERIFIED_EXPERIMENT_RESULT")
        with self._lock:
            asset_ids = sorted(self._used_asset_ids)
        purged = 0
        for asset_id in asset_ids:
            try:
                purged += int(self.cache.evict_asset(asset_id))
            except StreamingAssetError as exc:
                if str(exc) == "CACHE_ASSET_HAS_ACTIVE_LEASE":
                    raise MammoMXRemoteError("TASK_CACHE_PURGE_BLOCKED_BY_ACTIVE_LEASE") from exc
                raise MammoMXRemoteError("TASK_CACHE_PURGE_FAILED") from exc
        return {
            "status": "TASK_RAW_CACHE_PURGED_AFTER_VERIFIED_REGISTRY_RESULT",
            "asset_count": len(asset_ids),
            "evicted_asset_count": purged,
            "raw_cache_bytes_after": self.cache.stats().used_bytes,
        }
