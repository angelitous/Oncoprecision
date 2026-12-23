"""Privacy-preserving persistent index for remote Mammo-MX ZIP members.

This is a source-specific remote asset index, not a replacement for the canonical
DataCatalog. It stores only HMAC references, source labels, and ZIP member offsets;
raw ImageID, patient tokens, and ZIP member names remain process-local.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sqlite3
import zipfile
from typing import Any, Iterator, Mapping, Sequence

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
    RECORD_DOI,
    RECORD_ID,
    parse_mammo_mx_metadata_csv_bytes,
)
from oncoprecision.datasets.mammo_mx_remote import MammoMXRemoteMember
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.engine import patient_internal_id_from_source_override

_SCHEMA_VERSION = 2
_KEY_VERSION_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class MammoMXRemoteCatalogError(ValueError):
    """Stable reason-coded failure for the protected Mammo-MX asset index."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _opaque_hmac(key: bytes, namespace: str, value: str) -> str:
    message = f"{DATASET_ID}\x00{namespace}\x00{value}".encode("utf-8")
    digest = hmac.new(key, message, hashlib.sha256).hexdigest()
    return f"{namespace}-hmac-sha256:{digest}"


def _aime_patient_internal_id(identity_key: bytes, source_patient_token: str) -> str:
    """Use the exact canonical AIME source-override patient pseudonym implementation."""
    return patient_internal_id_from_source_override(
        identity_key,
        DATASET_ID,
        source_patient_token,
    )

def _canonical_image_id(row: Mapping[str, Any]) -> str:
    try:
        patient = str(row["patient"])
        laterality = str(row["laterality"])
        view = str(row["view"])
        birads = str(row["birads"])
        density = str(row["density_code"])
    except (KeyError, TypeError) as exc:
        raise MammoMXRemoteCatalogError("METADATA_ROW_FIELDS_INVALID") from exc
    return f"{patient}_{laterality}_{view}_{birads}_{density}"


def _validate_database_path(path: str | Path) -> Path:
    target = Path(path).expanduser()
    if target.name in {"", ".", ".."}:
        raise MammoMXRemoteCatalogError("CATALOG_DATABASE_PATH_INVALID")
    absolute = target.absolute()
    try:
        absolute.relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteCatalogError("CATALOG_DATABASE_MUST_BE_OUTSIDE_REPOSITORY")
    if absolute.is_symlink() or any(parent.is_symlink() for parent in absolute.parents):
        raise MammoMXRemoteCatalogError("CATALOG_DATABASE_SYMLINK_REJECTED")
    absolute.parent.mkdir(parents=True, exist_ok=True)
    try:
        absolute.parent.resolve(strict=True).relative_to(_PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise MammoMXRemoteCatalogError("CATALOG_DATABASE_MUST_BE_OUTSIDE_REPOSITORY")
    if absolute.exists() and not absolute.is_file():
        raise MammoMXRemoteCatalogError("CATALOG_DATABASE_NOT_REGULAR_FILE")
    return absolute


@dataclass(frozen=True)
class MammoMXRemoteAssetMetadata:
    """Sanitized source metadata for one HMAC-addressed asset."""

    asset_id: str
    patient_internal_id: str
    laterality: str
    view: str
    birads_code: str
    density_code: str
    density_index: int
    rows: int
    cols: int


class MammoMXRemoteMetadataLookup:
    """Ephemeral O(1) asset lookup; raw patient tokens are memory-only and redacted."""

    __slots__ = (
        "metadata_csv_sha256",
        "catalog_sha256",
        "identity_key_version",
        "_entries",
    )

    def __init__(
        self,
        *,
        metadata_csv_sha256: str,
        catalog_sha256: str,
        identity_key_version: str,
        entries: Mapping[str, tuple[str, MammoMXRemoteAssetMetadata]],
    ) -> None:
        self.metadata_csv_sha256 = metadata_csv_sha256
        self.catalog_sha256 = catalog_sha256
        self.identity_key_version = identity_key_version
        self._entries = dict(entries)

    def __repr__(self) -> str:
        return (
            "MammoMXRemoteMetadataLookup("
            f"asset_count={len(self._entries)}, "
            f"metadata_csv_sha256={self.metadata_csv_sha256!r}, "
            f"catalog_sha256={self.catalog_sha256!r}, "
            f"identity_key_version={self.identity_key_version!r}, "
            "source_patient_tokens=<redacted>)"
        )

    def __len__(self) -> int:
        return len(self._entries)

    def resolve_source_patient_token(self, asset_id: str) -> str:
        entry = self._entries.get(asset_id)
        if entry is None:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_MATCH_NOT_FOUND")
        return entry[0]

    def get_asset_metadata(self, asset_id: str) -> MammoMXRemoteAssetMetadata:
        entry = self._entries.get(asset_id)
        if entry is None:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_MATCH_NOT_FOUND")
        return entry[1]

    def restricted_to(
        self,
        asset_ids: Sequence[str],
    ) -> "MammoMXRemoteMetadataLookup":
        """Return a new in-memory lookup restricted to an explicit HMAC asset set.

        Used after split validation so the sealed TEST partition's raw source patient
        tokens are no longer present in the remote BCQE runtime context.
        """
        selected = tuple(asset_ids)
        if (
            not selected
            or len(selected) != len(set(selected))
            or any(asset_id not in self._entries for asset_id in selected)
        ):
            raise MammoMXRemoteCatalogError("REMOTE_METADATA_LOOKUP_ASSET_SCOPE_INVALID")
        return MammoMXRemoteMetadataLookup(
            metadata_csv_sha256=self.metadata_csv_sha256,
            catalog_sha256=self.catalog_sha256,
            identity_key_version=self.identity_key_version,
            entries={asset_id: self._entries[asset_id] for asset_id in selected},
        )


class MammoMXRemoteCatalog:
    """Immutable per-release index for HMAC references and remote ZIP locators."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = _validate_database_path(database_path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        if self.database_path.is_symlink():
            raise MammoMXRemoteCatalogError("CATALOG_DATABASE_SYMLINK_REJECTED")
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA secure_delete=ON")
        return connection

    def _initialize(self) -> None:
        if self.database_path.is_symlink():
            raise MammoMXRemoteCatalogError("CATALOG_DATABASE_SYMLINK_REJECTED")
        with closing(self._connect()) as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > _SCHEMA_VERSION:
                raise MammoMXRemoteCatalogError("CATALOG_SCHEMA_VERSION_NEWER_THAN_RUNTIME")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS remote_release (
                    dataset_id TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    record_id INTEGER NOT NULL,
                    doi TEXT NOT NULL,
                    license_id TEXT NOT NULL,
                    metadata_csv_sha256 TEXT NOT NULL,
                    identity_key_version TEXT NOT NULL,
                    catalog_sha256 TEXT NOT NULL,
                    image_count INTEGER NOT NULL CHECK(image_count > 0),
                    patient_count INTEGER NOT NULL CHECK(patient_count > 0),
                    patient_linkage_status TEXT NOT NULL,
                    label_scope_status TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    PRIMARY KEY(dataset_id, source_version)
                );

                CREATE TABLE IF NOT EXISTS remote_asset (
                    dataset_id TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    patient_internal_id TEXT NOT NULL,
                    member_name_hmac_sha256 TEXT NOT NULL,
                    archive_name TEXT NOT NULL,
                    header_offset INTEGER NOT NULL CHECK(header_offset >= 0),
                    compressed_size INTEGER NOT NULL CHECK(compressed_size >= 0),
                    uncompressed_size INTEGER NOT NULL CHECK(uncompressed_size > 0),
                    crc32 INTEGER NOT NULL CHECK(crc32 >= 0),
                    compression_method INTEGER NOT NULL,
                    archive_size_bytes INTEGER NOT NULL CHECK(archive_size_bytes > 0),
                    archive_etag TEXT,
                    archive_validator_mode TEXT NOT NULL,
                    archive_published_md5 TEXT NOT NULL,
                    laterality TEXT NOT NULL,
                    view TEXT NOT NULL,
                    birads_code TEXT NOT NULL,
                    density_code TEXT NOT NULL,
                    density_index INTEGER NOT NULL,
                    rows INTEGER NOT NULL CHECK(rows > 0),
                    cols INTEGER NOT NULL CHECK(cols > 0),
                    PRIMARY KEY(dataset_id, source_version, asset_id),
                    FOREIGN KEY(dataset_id, source_version)
                        REFERENCES remote_release(dataset_id, source_version)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS remote_asset_patient_idx
                    ON remote_asset(dataset_id, source_version, patient_internal_id, asset_id);
                CREATE INDEX IF NOT EXISTS remote_asset_archive_idx
                    ON remote_asset(dataset_id, source_version, archive_name, header_offset);
                """
            )
            columns = {
                row["name"]: row
                for row in connection.execute("PRAGMA table_info(remote_asset)").fetchall()
            }
            if "archive_etag" not in columns:
                raise MammoMXRemoteCatalogError("REMOTE_CATALOG_SCHEMA_VALIDATOR_COLUMNS_MISSING")
            needs_validator_migration = (
                "archive_validator_mode" not in columns
                or "archive_published_md5" not in columns
                or int(columns["archive_etag"]["notnull"]) == 1
            )

            # SQLite cannot relax NOT NULL on an existing column in place. Rebuild
            # schema-v1 catalogs transactionally so checksum-backed Range identities
            # can be represented without fabricating an HTTP ETag.
            if needs_validator_migration:
                if version not in {0, 1}:
                    raise MammoMXRemoteCatalogError("REMOTE_CATALOG_SCHEMA_MIGRATION_UNSAFE")
                old_rows = connection.execute("SELECT * FROM remote_asset").fetchall()
                connection.execute(
                    """
                    CREATE TABLE remote_asset_v2 (
                        dataset_id TEXT NOT NULL,
                        source_version TEXT NOT NULL,
                        asset_id TEXT NOT NULL,
                        patient_internal_id TEXT NOT NULL,
                        member_name_hmac_sha256 TEXT NOT NULL,
                        archive_name TEXT NOT NULL,
                        header_offset INTEGER NOT NULL CHECK(header_offset >= 0),
                        compressed_size INTEGER NOT NULL CHECK(compressed_size >= 0),
                        uncompressed_size INTEGER NOT NULL CHECK(uncompressed_size > 0),
                        crc32 INTEGER NOT NULL CHECK(crc32 >= 0),
                        compression_method INTEGER NOT NULL,
                        archive_size_bytes INTEGER NOT NULL CHECK(archive_size_bytes > 0),
                        archive_etag TEXT,
                        archive_validator_mode TEXT NOT NULL,
                        archive_published_md5 TEXT NOT NULL,
                        laterality TEXT NOT NULL,
                        view TEXT NOT NULL,
                        birads_code TEXT NOT NULL,
                        density_code TEXT NOT NULL,
                        density_index INTEGER NOT NULL,
                        rows INTEGER NOT NULL CHECK(rows > 0),
                        cols INTEGER NOT NULL CHECK(cols > 0),
                        PRIMARY KEY(dataset_id, source_version, asset_id),
                        FOREIGN KEY(dataset_id, source_version)
                            REFERENCES remote_release(dataset_id, source_version)
                            ON DELETE CASCADE
                    )
                    """
                )
                for old in old_rows:
                    archive_name = str(old["archive_name"])
                    published_md5 = EXPECTED_SOURCE_MD5.get(archive_name)
                    etag = old["archive_etag"]
                    if (
                        published_md5 is None
                        or not isinstance(etag, str)
                        or not (etag.startswith('"') and etag.endswith('"'))
                        or etag.startswith("W/")
                    ):
                        raise MammoMXRemoteCatalogError("REMOTE_CATALOG_SCHEMA_MIGRATION_SOURCE_IDENTITY_INVALID")
                    connection.execute(
                        """
                        INSERT INTO remote_asset_v2 (
                            dataset_id, source_version, asset_id, patient_internal_id,
                            member_name_hmac_sha256, archive_name, header_offset,
                            compressed_size, uncompressed_size, crc32, compression_method,
                            archive_size_bytes, archive_etag, archive_validator_mode,
                            archive_published_md5, laterality, view, birads_code,
                            density_code, density_index, rows, cols
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            old["dataset_id"], old["source_version"], old["asset_id"],
                            old["patient_internal_id"], old["member_name_hmac_sha256"],
                            old["archive_name"], old["header_offset"], old["compressed_size"],
                            old["uncompressed_size"], old["crc32"], old["compression_method"],
                            old["archive_size_bytes"], etag, "HTTP_STRONG_ETAG", published_md5,
                            old["laterality"], old["view"], old["birads_code"],
                            old["density_code"], old["density_index"], old["rows"], old["cols"],
                        ),
                    )
                connection.execute("DROP TABLE remote_asset")
                connection.execute("ALTER TABLE remote_asset_v2 RENAME TO remote_asset")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS remote_asset_patient_idx "
                    "ON remote_asset(dataset_id, source_version, patient_internal_id, asset_id)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS remote_asset_archive_idx "
                    "ON remote_asset(dataset_id, source_version, archive_name, header_offset)"
                )

            connection.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
            connection.commit()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _validate_governance(dataset_record: DatasetRecord) -> None:
        try:
            dataset_record.validate()
        except (TypeError, ValueError) as exc:
            raise MammoMXRemoteCatalogError("DATASET_GOVERNANCE_RECORD_INVALID") from exc
        if (
            dataset_record.dataset_id != DATASET_ID
            or dataset_record.version != EXPECTED_VERSION
            or dataset_record.admission_status.value != "ACCEPTED"
            or dataset_record.academic_research_use_gate != "PASS"
        ):
            raise MammoMXRemoteCatalogError("DATASET_GOVERNANCE_ADMISSION_NOT_ACCEPTED")

    def build_release(
        self,
        *,
        metadata_csv_bytes: bytes,
        members_by_image_id: Mapping[str, MammoMXRemoteMember],
        dataset_record: DatasetRecord,
        identity_key: bytes,
        identity_key_version: str,
        expected_metadata_sha256: str,
    ) -> dict[str, Any]:
        """Build an immutable release catalog; raw source identifiers never reach SQLite."""
        self._validate_governance(dataset_record)
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_TOO_SHORT")
        if not isinstance(identity_key_version, str) or not _KEY_VERSION_RE.fullmatch(identity_key_version):
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_VERSION_INVALID")
        if not isinstance(metadata_csv_bytes, bytes) or not metadata_csv_bytes:
            raise MammoMXRemoteCatalogError("METADATA_CSV_BYTES_INVALID")

        metadata_sha256 = hashlib.sha256(metadata_csv_bytes).hexdigest()
        if not isinstance(expected_metadata_sha256, str) or not _SHA256_RE.fullmatch(
            expected_metadata_sha256
        ):
            raise MammoMXRemoteCatalogError("METADATA_CSV_EXPECTED_SHA256_INVALID")
        if metadata_sha256 != expected_metadata_sha256:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SHA256_MISMATCH")

        try:
            rows = parse_mammo_mx_metadata_csv_bytes(metadata_csv_bytes)
        except ValueError as exc:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SCHEMA_INVALID") from exc
        if not isinstance(members_by_image_id, Mapping) or not members_by_image_id:
            raise MammoMXRemoteCatalogError("REMOTE_MEMBER_INDEX_EMPTY")

        metadata_ids = [_canonical_image_id(row) for row in rows]
        if len(metadata_ids) != len(set(metadata_ids)):
            raise MammoMXRemoteCatalogError("METADATA_IMAGE_ID_DUPLICATE")
        if set(metadata_ids) != set(members_by_image_id):
            raise MammoMXRemoteCatalogError("METADATA_MEMBER_COVERAGE_MISMATCH")
        if {member.archive_name for member in members_by_image_id.values()} != set(COHORT_ARCHIVES):
            raise MammoMXRemoteCatalogError("REMOTE_ARCHIVE_COVERAGE_INCOMPLETE")

        assets: list[dict[str, Any]] = []
        patients: set[str] = set()
        seen_asset_ids: set[str] = set()
        for row in rows:
            image_id = _canonical_image_id(row)
            member = members_by_image_id.get(image_id)
            if member is None or member.image_id != image_id:
                raise MammoMXRemoteCatalogError("REMOTE_MEMBER_IMAGE_ID_MISMATCH")
            if member.archive_name not in COHORT_ARCHIVES:
                raise MammoMXRemoteCatalogError("REMOTE_MEMBER_ARCHIVE_NOT_IN_RELEASE")
            member_integer_fields = (
                member.header_offset,
                member.compressed_size,
                member.uncompressed_size,
                member.crc32,
                member.compression_method,
                member.archive_size_bytes,
            )
            if not isinstance(member.member_name, str):
                raise MammoMXRemoteCatalogError("REMOTE_MEMBER_PATH_INVALID")
            member_path = PurePosixPath(member.member_name)
            windows_member_path = PureWindowsPath(member.member_name)
            member_basename = member_path.name.casefold()
            if (
                any(isinstance(value, bool) or not isinstance(value, int) for value in member_integer_fields)
                or member.header_offset < 0
                or member.compressed_size < 0
                or member.uncompressed_size <= 0
                or member.uncompressed_size > 512 * 1024 * 1024
                or member.crc32 < 0
                or member.crc32 > 0xFFFFFFFF
                or member.compression_method not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                or member.archive_size_bytes <= 0
                or member.header_offset >= member.archive_size_bytes
                or member.header_offset + member.compressed_size > member.archive_size_bytes
                or member.archive_published_md5 != EXPECTED_SOURCE_MD5[member.archive_name]
                or member.archive_validator_mode not in {
                    "HTTP_STRONG_ETAG",
                    "ZENODO_PINNED_MD5_AND_SIZE",
                }
                or (
                    member.archive_validator_mode == "HTTP_STRONG_ETAG"
                    and (
                        not isinstance(member.archive_etag, str)
                        or not (member.archive_etag.startswith('"') and member.archive_etag.endswith('"'))
                        or member.archive_etag.startswith("W/")
                    )
                )
                or (
                    member.archive_validator_mode == "ZENODO_PINNED_MD5_AND_SIZE"
                    and member.archive_etag is not None
                )
                or not member.member_name
                or "\x00" in member.member_name
                or "\\" in member.member_name
                or member_path.is_absolute()
                or windows_member_path.is_absolute()
                or windows_member_path.drive
                or any(part in {"", ".", ".."} for part in member_path.parts)
                or member_basename not in {
                    f"{image_id}.dcm".casefold(),
                    f"{image_id}.dicom".casefold(),
                    f"{image_id}.ima".casefold(),
                }
                or member.image_id != image_id
            ):
                raise MammoMXRemoteCatalogError("REMOTE_MEMBER_LOCATOR_INVALID")
            asset_id = _opaque_hmac(identity_key, "mammo-mx-asset", image_id)
            if asset_id in seen_asset_ids:
                raise MammoMXRemoteCatalogError("REMOTE_ASSET_HMAC_COLLISION")
            seen_asset_ids.add(asset_id)
            patient_internal_id = _aime_patient_internal_id(identity_key, str(row["patient"]))
            patients.add(patient_internal_id)
            member_name_hmac = _opaque_hmac(
                identity_key,
                "mammo-mx-member-name",
                member.member_name,
            )
            assets.append(
                {
                    "dataset_id": DATASET_ID,
                    "source_version": EXPECTED_VERSION,
                    "asset_id": asset_id,
                    "patient_internal_id": patient_internal_id,
                    "member_name_hmac_sha256": member_name_hmac,
                    "archive_name": member.archive_name,
                    "header_offset": member.header_offset,
                    "compressed_size": member.compressed_size,
                    "uncompressed_size": member.uncompressed_size,
                    "crc32": member.crc32,
                    "compression_method": member.compression_method,
                    "archive_size_bytes": member.archive_size_bytes,
                    "archive_etag": member.archive_etag,
                    "archive_validator_mode": member.archive_validator_mode,
                    "archive_published_md5": member.archive_published_md5,
                    "laterality": str(row["laterality"]),
                    "view": str(row["view"]),
                    "birads_code": str(row["birads"]),
                    "density_code": str(row["density_code"]),
                    "density_index": int(row["density_index"]),
                    "rows": int(row["rows"]),
                    "cols": int(row["columns"]),
                }
            )

        assets.sort(key=lambda item: item["asset_id"])
        canonical_payload = {
            "schema_version": _SCHEMA_VERSION,
            "dataset_id": DATASET_ID,
            "source_version": EXPECTED_VERSION,
            "record_id": RECORD_ID,
            "doi": RECORD_DOI,
            "license_id": EXPECTED_LICENSE,
            "metadata_csv_sha256": metadata_sha256,
            "identity_key_version": identity_key_version,
            "patient_linkage_status": "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK",
            "label_scope_status": "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED",
            "assets": assets,
        }
        catalog_sha256 = hashlib.sha256(
            json.dumps(
                canonical_payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        created_utc = datetime.now(timezone.utc).isoformat()
        summary = {
            "dataset_id": DATASET_ID,
            "source_version": EXPECTED_VERSION,
            "metadata_csv_sha256": metadata_sha256,
            "identity_key_version": identity_key_version,
            "catalog_sha256": catalog_sha256,
            "image_count": len(assets),
            "patient_count": len(patients),
            "patient_linkage_status": canonical_payload["patient_linkage_status"],
            "label_scope_status": canonical_payload["label_scope_status"],
            "created_utc": created_utc,
        }

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT catalog_sha256, metadata_csv_sha256, identity_key_version "
                "FROM remote_release WHERE dataset_id=? AND source_version=?",
                (DATASET_ID, EXPECTED_VERSION),
            ).fetchone()
            if existing is not None:
                if (
                    existing["catalog_sha256"] == catalog_sha256
                    and existing["metadata_csv_sha256"] == metadata_sha256
                    and existing["identity_key_version"] == identity_key_version
                ):
                    connection.rollback()
                    return self.release_summary()
                raise MammoMXRemoteCatalogError("REMOTE_RELEASE_CATALOG_ALREADY_FROZEN")
            connection.execute(
                """
                INSERT INTO remote_release (
                    dataset_id, source_version, record_id, doi, license_id,
                    metadata_csv_sha256, identity_key_version, catalog_sha256,
                    image_count, patient_count, patient_linkage_status,
                    label_scope_status, created_utc, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    DATASET_ID,
                    EXPECTED_VERSION,
                    RECORD_ID,
                    RECORD_DOI,
                    EXPECTED_LICENSE,
                    metadata_sha256,
                    identity_key_version,
                    catalog_sha256,
                    len(assets),
                    len(patients),
                    canonical_payload["patient_linkage_status"],
                    canonical_payload["label_scope_status"],
                    created_utc,
                    _SCHEMA_VERSION,
                ),
            )
            connection.executemany(
                """
                INSERT INTO remote_asset (
                    dataset_id, source_version, asset_id, patient_internal_id,
                    member_name_hmac_sha256, archive_name, header_offset,
                    compressed_size, uncompressed_size, crc32, compression_method,
                    archive_size_bytes, archive_etag, archive_validator_mode,
                    archive_published_md5, laterality, view, birads_code,
                    density_code, density_index, rows, cols
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["dataset_id"], item["source_version"], item["asset_id"],
                        item["patient_internal_id"], item["member_name_hmac_sha256"],
                        item["archive_name"], item["header_offset"], item["compressed_size"],
                        item["uncompressed_size"], item["crc32"], item["compression_method"],
                        item["archive_size_bytes"], item["archive_etag"],
                        item["archive_validator_mode"], item["archive_published_md5"],
                        item["laterality"], item["view"], item["birads_code"], item["density_code"],
                        item["density_index"], item["rows"], item["cols"],
                    )
                    for item in assets
                ],
            )
            connection.commit()
        except MammoMXRemoteCatalogError:
            connection.rollback()
            raise
        except sqlite3.Error as exc:
            connection.rollback()
            raise MammoMXRemoteCatalogError("REMOTE_CATALOG_TRANSACTION_FAILED") from exc
        finally:
            connection.close()
        return self.release_summary()

    def release_summary(self) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM remote_release WHERE dataset_id=? AND source_version=?",
                (DATASET_ID, EXPECTED_VERSION),
            ).fetchone()
        if row is None:
            raise MammoMXRemoteCatalogError("REMOTE_RELEASE_CATALOG_NOT_FOUND")
        return dict(row)

    def iter_assets(self) -> Iterator[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT asset_id, patient_internal_id, member_name_hmac_sha256,
                       archive_name, header_offset, compressed_size, uncompressed_size,
                       crc32, compression_method,
                       archive_size_bytes, archive_etag, archive_validator_mode,
                       archive_published_md5, laterality, view, birads_code,
                       density_code, density_index, rows, cols
                FROM remote_asset
                WHERE dataset_id=? AND source_version=?
                ORDER BY patient_internal_id, asset_id
                """,
                (DATASET_ID, EXPECTED_VERSION),
            ).fetchall()
        for row in rows:
            yield dict(row)

    def assets_by_patient(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in self.iter_assets():
            grouped[item["patient_internal_id"]].append(item)
        return dict(grouped)


    def _get_asset_row(self, asset_id: str) -> dict[str, Any]:
        """Read one indexed catalog row without scanning the full cohort."""
        if not isinstance(asset_id, str) or not asset_id.startswith("mammo-mx-asset-hmac-sha256:"):
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_ID_INVALID")
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT asset_id, patient_internal_id, member_name_hmac_sha256,
                       archive_name, header_offset, compressed_size, uncompressed_size,
                       crc32, compression_method, archive_size_bytes, archive_etag,
                       archive_validator_mode, archive_published_md5,
                       laterality, view, birads_code, density_code, density_index, rows, cols
                FROM remote_asset
                WHERE dataset_id=? AND source_version=? AND asset_id=?
                """,
                (DATASET_ID, EXPECTED_VERSION, asset_id),
            ).fetchone()
        if row is None:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_NOT_FOUND")
        return dict(row)

    def get_asset_metadata(self, asset_id: str) -> MammoMXRemoteAssetMetadata:
        """Return only sanitized metadata for one opaque asset identifier."""
        match = self._get_asset_row(asset_id)
        return MammoMXRemoteAssetMetadata(
            asset_id=match["asset_id"],
            patient_internal_id=match["patient_internal_id"],
            laterality=match["laterality"],
            view=match["view"],
            birads_code=match["birads_code"],
            density_code=match["density_code"],
            density_index=match["density_index"],
            rows=match["rows"],
            cols=match["cols"],
        )

    def build_metadata_lookup(
        self,
        *,
        metadata_csv_bytes: bytes,
        identity_key: bytes,
        identity_key_version: str,
    ) -> MammoMXRemoteMetadataLookup:
        """Parse Metadata.csv once, cross-check every HMAC row, and retain tokens in memory only."""
        summary = self.release_summary()
        if summary["identity_key_version"] != identity_key_version:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_VERSION_MISMATCH")
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_TOO_SHORT")
        if not isinstance(metadata_csv_bytes, bytes) or not metadata_csv_bytes:
            raise MammoMXRemoteCatalogError("METADATA_CSV_BYTES_INVALID")
        metadata_sha256 = hashlib.sha256(metadata_csv_bytes).hexdigest()
        if metadata_sha256 != summary["metadata_csv_sha256"]:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SHA256_MISMATCH")
        try:
            rows = parse_mammo_mx_metadata_csv_bytes(metadata_csv_bytes)
        except ValueError as exc:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SCHEMA_INVALID") from exc
        if len(rows) != int(summary["image_count"]):
            raise MammoMXRemoteCatalogError("REMOTE_METADATA_ROW_COUNT_MISMATCH")

        stored_by_asset_id = {
            item["asset_id"]: item
            for item in self.iter_assets()
        }
        if len(stored_by_asset_id) != int(summary["image_count"]):
            raise MammoMXRemoteCatalogError("REMOTE_CATALOG_ASSET_COUNT_MISMATCH")

        entries: dict[str, tuple[str, MammoMXRemoteAssetMetadata]] = {}
        for row in rows:
            image_id = _canonical_image_id(row)
            asset_id = _opaque_hmac(identity_key, "mammo-mx-asset", image_id)
            patient_token = str(row["patient"])
            patient_internal_id = _aime_patient_internal_id(identity_key, patient_token)
            observed = (
                patient_internal_id,
                str(row["laterality"]),
                str(row["view"]),
                str(row["birads"]),
                str(row["density_code"]),
                int(row["density_index"]),
                int(row["rows"]),
                int(row["columns"]),
            )
            stored = stored_by_asset_id.get(asset_id)
            if stored is None:
                raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_MATCH_NOT_FOUND")
            pinned = (
                stored["patient_internal_id"],
                stored["laterality"],
                stored["view"],
                stored["birads_code"],
                stored["density_code"],
                stored["density_index"],
                stored["rows"],
                stored["cols"],
            )
            if observed != pinned:
                raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_DRIFT")
            if asset_id in entries:
                raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_MATCH_NOT_UNIQUE")
            entries[asset_id] = (
                patient_token,
                MammoMXRemoteAssetMetadata(
                    asset_id=asset_id,
                    patient_internal_id=patient_internal_id,
                    laterality=str(row["laterality"]),
                    view=str(row["view"]),
                    birads_code=str(row["birads"]),
                    density_code=str(row["density_code"]),
                    density_index=int(row["density_index"]),
                    rows=int(row["rows"]),
                    cols=int(row["columns"]),
                ),
            )
        if len(entries) != int(summary["image_count"]):
            raise MammoMXRemoteCatalogError("REMOTE_METADATA_CATALOG_COVERAGE_MISMATCH")
        return MammoMXRemoteMetadataLookup(
            metadata_csv_sha256=metadata_sha256,
            catalog_sha256=str(summary["catalog_sha256"]),
            identity_key_version=identity_key_version,
            entries=entries,
        )

    def resolve_source_patient_token(
        self,
        *,
        asset_id: str,
        metadata_csv_bytes: bytes,
        identity_key: bytes,
        identity_key_version: str,
    ) -> str:
        """Resolve the raw source patient token in memory for a single AIME call only.

        The token is never written to SQLite, returned in metadata objects or logged.
        The exact Metadata.csv SHA and HMAC identity must match the frozen catalog.
        """
        summary = self.release_summary()
        if summary["identity_key_version"] != identity_key_version:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_VERSION_MISMATCH")
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_TOO_SHORT")
        if not isinstance(metadata_csv_bytes, bytes) or not metadata_csv_bytes:
            raise MammoMXRemoteCatalogError("METADATA_CSV_BYTES_INVALID")
        digest = hashlib.sha256(metadata_csv_bytes).hexdigest()
        if digest != summary["metadata_csv_sha256"]:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SHA256_MISMATCH")
        stored = {item["asset_id"]: item for item in self.iter_assets()}
        expected = stored.get(asset_id)
        if expected is None:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_NOT_FOUND")

        try:
            rows = parse_mammo_mx_metadata_csv_bytes(metadata_csv_bytes)
        except ValueError as exc:
            raise MammoMXRemoteCatalogError("METADATA_CSV_SCHEMA_INVALID") from exc
        matches = []
        for row in rows:
            image_id = _canonical_image_id(row)
            candidate_asset_id = _opaque_hmac(identity_key, "mammo-mx-asset", image_id)
            if candidate_asset_id == asset_id:
                matches.append(row)
        if len(matches) != 1:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_MATCH_NOT_UNIQUE")

        row = matches[0]
        patient_token = str(row["patient"])
        observed_patient_id = _aime_patient_internal_id(identity_key, patient_token)
        observed_fields = (
            observed_patient_id,
            str(row["laterality"]),
            str(row["view"]),
            str(row["birads"]),
            str(row["density_code"]),
            int(row["density_index"]),
            int(row["rows"]),
            int(row["columns"]),
        )
        pinned_fields = (
            expected["patient_internal_id"],
            expected["laterality"],
            expected["view"],
            expected["birads_code"],
            expected["density_code"],
            expected["density_index"],
            expected["rows"],
            expected["cols"],
        )
        if observed_fields != pinned_fields:
            raise MammoMXRemoteCatalogError("REMOTE_ASSET_METADATA_DRIFT")
        return patient_token

    def bind_runtime_member(
        self,
        *,
        asset_id: str,
        member: MammoMXRemoteMember,
        identity_key: bytes,
        identity_key_version: str,
    ) -> MammoMXRemoteMember:
        """Verify one freshly indexed ZIP member against the persistent HMAC locator."""
        summary = self.release_summary()
        if summary["identity_key_version"] != identity_key_version:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_VERSION_MISMATCH")
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_TOO_SHORT")
        expected = self._get_asset_row(asset_id)
        member_name_hmac = _opaque_hmac(
            identity_key,
            "mammo-mx-member-name",
            member.member_name,
        )
        observed = (
            member_name_hmac,
            member.archive_name,
            member.header_offset,
            member.compressed_size,
            member.uncompressed_size,
            member.crc32,
            member.compression_method,
            member.archive_size_bytes,
            member.archive_etag,
            member.archive_validator_mode,
            member.archive_published_md5,
        )
        pinned = (
            expected["member_name_hmac_sha256"],
            expected["archive_name"],
            expected["header_offset"],
            expected["compressed_size"],
            expected["uncompressed_size"],
            expected["crc32"],
            expected["compression_method"],
            expected["archive_size_bytes"],
            expected["archive_etag"],
            expected["archive_validator_mode"],
            expected["archive_published_md5"],
        )
        if observed != pinned:
            raise MammoMXRemoteCatalogError("REMOTE_MEMBER_INDEX_DRIFT")
        if _opaque_hmac(identity_key, "mammo-mx-asset", member.image_id) != asset_id:
            raise MammoMXRemoteCatalogError("REMOTE_MEMBER_ASSET_ID_MISMATCH")
        return member

    def bind_runtime_members(
        self,
        *,
        members_by_image_id: Mapping[str, MammoMXRemoteMember],
        identity_key: bytes,
        identity_key_version: str,
    ) -> dict[str, MammoMXRemoteMember]:
        """Bind persisted opaque asset IDs to a freshly scanned in-memory ZIP index."""
        summary = self.release_summary()
        if summary["identity_key_version"] != identity_key_version:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_VERSION_MISMATCH")
        if not isinstance(identity_key, bytes) or len(identity_key) < 32:
            raise MammoMXRemoteCatalogError("IDENTITY_KEY_TOO_SHORT")

        stored = {item["asset_id"]: item for item in self.iter_assets()}
        runtime: dict[str, MammoMXRemoteMember] = {}
        for image_id, member in members_by_image_id.items():
            asset_id = _opaque_hmac(identity_key, "mammo-mx-asset", image_id)
            expected = stored.get(asset_id)
            if expected is None:
                continue
            member_name_hmac = _opaque_hmac(
                identity_key,
                "mammo-mx-member-name",
                member.member_name,
            )
            observed = (
                member_name_hmac,
                member.archive_name,
                member.header_offset,
                member.compressed_size,
                member.uncompressed_size,
                member.crc32,
                member.compression_method,
                member.archive_size_bytes,
                member.archive_etag,
                member.archive_validator_mode,
                member.archive_published_md5,
            )
            pinned = (
                expected["member_name_hmac_sha256"],
                expected["archive_name"],
                expected["header_offset"],
                expected["compressed_size"],
                expected["uncompressed_size"],
                expected["crc32"],
                expected["compression_method"],
                expected["archive_size_bytes"],
                expected["archive_etag"],
                expected["archive_validator_mode"],
                expected["archive_published_md5"],
            )
            if observed != pinned:
                raise MammoMXRemoteCatalogError("REMOTE_MEMBER_INDEX_DRIFT")
            runtime[asset_id] = member

        if set(runtime) != set(stored):
            raise MammoMXRemoteCatalogError("REMOTE_MEMBER_CATALOG_BINDING_INCOMPLETE")
        return runtime
