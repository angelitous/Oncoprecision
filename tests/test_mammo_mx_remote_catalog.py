from __future__ import annotations

import csv
import hashlib
import io
import sqlite3
import zlib
from unittest.mock import patch

import pytest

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
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXMetadataSpec,
    MammoMXRemoteError,
    MammoMXRemoteMember,
    download_mammo_mx_metadata_csv,
    parse_mammo_mx_metadata_spec,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
    _aime_patient_internal_id,
    _opaque_hmac,
)
from oncoprecision.intake.engine import patient_internal_id_from_source_override
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


IDENTITY_KEY = b"synthetic-identity-key-for-remote-catalog-tests-32-bytes"
IDENTITY_KEY_VERSION = "test-key-v1"
IMAGE_IDS = [
    f"{index // 2 + 1:06d}_{'L' if index % 2 == 0 else 'R'}_"
    f"{'CC' if index % 3 else 'MLO'}_B1_D2"
    for index in range(len(COHORT_ARCHIVES))
]


def _metadata_csv_bytes(image_ids: list[str] | None = None) -> bytes:
    ids = image_ids or IMAGE_IDS
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(
        stream,
        fieldnames=[
            "ImageID",
            "Laterality",
            "View",
            "BIRADS",
            "Breast Density",
            "Patient Age",
            "Rows",
            "Columns",
        ],
    )
    writer.writeheader()
    for image_id in ids:
        patient, laterality, view, birads, density = image_id.split("_")
        writer.writerow(
            {
                "ImageID": image_id,
                "Laterality": laterality,
                "View": view,
                "BIRADS": birads,
                "Breast Density": density,
                "Patient Age": 50,
                "Rows": 1024,
                "Columns": 1024,
            }
        )
    return stream.getvalue().encode("utf-8")


def _dataset_record() -> DatasetRecord:
    record = DatasetRecord(
        dataset_id=DATASET_ID,
        name="Mammo-MX",
        source="Zenodo record 17740027",
        version=EXPECTED_VERSION,
        license_id=EXPECTED_LICENSE,
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="2D digital mammography (DICOM MG)",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        commercial_use=UsagePermission.UNKNOWN,
        rights_holder="Dataset rights holder documented",
        permitted_use_scope="Academic retrospective research",
        redistribution_conditions="No redistribution of source images",
        research_restrictions="Research use subject to local authorization",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        authorization_date="2026-12-22",
        authorization_evidence_reference="synthetic-test-authorization-evidence",
        responsible_for_intake="synthetic-test-operator",
    )
    record.validate()
    assert record.academic_research_use_gate == "PASS"
    return record


def _members(*, checksum_fallback: bool = False) -> dict[str, MammoMXRemoteMember]:
    result = {}
    for index, (archive_name, image_id) in enumerate(
        zip(sorted(COHORT_ARCHIVES), IMAGE_IDS, strict=True)
    ):
        member_name = f"{archive_name.removesuffix('.zip')}/{image_id}.dcm"
        result[image_id] = MammoMXRemoteMember(
            archive_name=archive_name,
            member_name=member_name,
            image_id=image_id,
            header_offset=100 + index,
            compressed_size=80,
            uncompressed_size=120,
            crc32=zlib.crc32(f"synthetic-member-{index}".encode()) & 0xFFFFFFFF,
            compression_method=8,
            archive_size_bytes=10_000 + index,
            archive_etag=None if checksum_fallback else f'"synthetic-{index}"',
            archive_validator_mode=(
                "ZENODO_PINNED_MD5_AND_SIZE"
                if checksum_fallback
                else "HTTP_STRONG_ETAG"
            ),
            archive_published_md5=EXPECTED_SOURCE_MD5[archive_name],
        )
    return result


def _zenodo_record() -> dict:
    entries = {
        "Metadata.csv": {
            "key": "Metadata.csv",
            "size": 4096,
            "checksum": f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}",
        }
    }
    for name in COHORT_ARCHIVES:
        entries[name] = {
            "key": name,
            "size": 10_000_000,
            "checksum": f"md5:{EXPECTED_SOURCE_MD5[name]}",
        }
    return {
        "id": RECORD_ID,
        "doi": RECORD_DOI,
        "metadata": {
            "version": EXPECTED_VERSION,
            "license": {"id": EXPECTED_LICENSE},
        },
        "files": {
            "enabled": True,
            "count": len(entries),
            "entries": entries,
        },
    }


def test_metadata_csv_bytes_reuse_canonical_source_validation():
    rows = parse_mammo_mx_metadata_csv_bytes(_metadata_csv_bytes())
    assert len(rows) == 13
    assert rows[0]["density_code"] == "D2"
    assert rows[0]["birads"] == "B1"
    assert "ImageID" not in rows[0]


def test_metadata_csv_bytes_reject_duplicate_image_identity():
    duplicate_ids = [IMAGE_IDS[0], IMAGE_IDS[0]]
    with pytest.raises(ValueError, match="METADATA_DUPLICATE_IMAGE_ID"):
        parse_mammo_mx_metadata_csv_bytes(_metadata_csv_bytes(duplicate_ids))


def test_metadata_spec_accepts_inveniordm_files_entries_and_pins_checksums():
    spec = parse_mammo_mx_metadata_spec(_zenodo_record())
    assert spec.name == "Metadata.csv"
    assert spec.size_bytes == 4096
    assert spec.published_md5 == EXPECTED_SOURCE_MD5["Metadata.csv"]
    assert f"/records/{RECORD_ID}/files/Metadata.csv" in spec.download_url


def test_metadata_spec_rejects_checksum_drift():
    record = _zenodo_record()
    record["files"]["entries"]["Metadata.csv"]["checksum"] = f"md5:{'0' * 32}"
    with pytest.raises(MammoMXRemoteError, match="ZENODO_METADATA_CSV_CHECKSUM_DRIFT"):
        parse_mammo_mx_metadata_spec(record)


def test_metadata_csv_download_verifies_size_md5_and_sha256(monkeypatch):
    payload = _metadata_csv_bytes()
    monkeypatch.setitem(
        EXPECTED_SOURCE_MD5,
        "Metadata.csv",
        hashlib.md5(payload, usedforsecurity=False).hexdigest(),
    )
    spec = MammoMXMetadataSpec(
        name="Metadata.csv",
        size_bytes=len(payload),
        published_md5=EXPECTED_SOURCE_MD5["Metadata.csv"],
        download_url="https://zenodo.org/records/17740027/files/Metadata.csv?download=1",
    )
    # Exercise the bounded transfer validator without making a network request.
    class Headers(dict):
        def get(self, name, default=None):
            return super().get(name, default)

    class Response:
        status = 200
        headers = Headers(
            {
                "Content-Encoding": "identity",
                "Content-Length": str(len(payload)),
            }
        )

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def getcode(self):
            return self.status

        def geturl(self):
            return spec.download_url

        def read(self, size=-1):
            return payload[:size]

    class Opener:
        def open(self, _request, timeout):
            assert timeout > 0
            return Response()

    with patch(
        "oncoprecision.datasets.mammo_mx_remote._build_opener",
        return_value=Opener(),
    ):
        downloaded, digest = download_mammo_mx_metadata_csv(
            spec,
            allowed_hosts=("zenodo.org",),
        )
    assert downloaded == payload
    assert digest == hashlib.sha256(payload).hexdigest()


def test_remote_catalog_builds_immutable_hmac_index_and_matches_aime(tmp_path):
    database = tmp_path / "protected-catalog" / "mammo-mx.sqlite3"
    catalog = MammoMXRemoteCatalog(database)
    payload = _metadata_csv_bytes()
    members = _members()
    summary = catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )

    assert summary["image_count"] == 13
    assert summary["patient_count"] == 7
    assert summary["patient_linkage_status"] == "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK"
    assert summary["label_scope_status"] == "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED"

    rows = list(catalog.iter_assets())
    assert len(rows) == 13
    assert all("asset_id" in row for row in rows)
    assert all("member_name" not in row for row in rows)
    expected_patient = _aime_patient_internal_id(IDENTITY_KEY, "000001")
    aime_patient = patient_internal_id_from_source_override(
        IDENTITY_KEY,
        DATASET_ID,
        "000001",
    )
    assert rows[0]["patient_internal_id"].startswith("p_")
    assert expected_patient == aime_patient
    assert expected_patient in {row["patient_internal_id"] for row in rows}
    grouped = catalog.assets_by_patient()
    assert len(grouped[expected_patient]) == 2

    raw_source_values = [
        image_id.encode("utf-8") for image_id in IMAGE_IDS
    ] + [
        member.member_name.encode("utf-8") for member in members.values()
    ] + [b"000001"]
    database_bytes = database.read_bytes()
    for value in raw_source_values:
        assert value not in database_bytes

    runtime = catalog.bind_runtime_members(
        members_by_image_id=members,
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
    )
    assert len(runtime) == 13
    assert all(member.member_name == members[member.image_id].member_name for member in runtime.values())

    repeated = catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    assert repeated["catalog_sha256"] == summary["catalog_sha256"]


def test_remote_catalog_persists_and_rebinds_checksum_pinned_validator_mode(tmp_path):
    database = tmp_path / "protected-catalog" / "checksum-fallback.sqlite3"
    catalog = MammoMXRemoteCatalog(database)
    payload = _metadata_csv_bytes()
    members = _members(checksum_fallback=True)
    summary = catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )

    stored = list(catalog.iter_assets())
    assert len(stored) == len(members)
    assert all(item["archive_etag"] is None for item in stored)
    assert all(
        item["archive_validator_mode"] == "ZENODO_PINNED_MD5_AND_SIZE"
        for item in stored
    )
    assert all(
        item["archive_published_md5"] == EXPECTED_SOURCE_MD5[item["archive_name"]]
        for item in stored
    )

    rebound = catalog.bind_runtime_members(
        members_by_image_id=members,
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
    )
    assert len(rebound) == len(members)
    assert summary["catalog_sha256"] == catalog.release_summary()["catalog_sha256"]


def test_remote_catalog_fails_closed_on_legacy_schema_without_mutating_it(tmp_path):
    database = tmp_path / "legacy-catalog.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE remote_asset (
                dataset_id TEXT NOT NULL,
                source_version TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                patient_internal_id TEXT NOT NULL,
                member_name_hmac_sha256 TEXT NOT NULL,
                archive_name TEXT NOT NULL,
                header_offset INTEGER NOT NULL,
                compressed_size INTEGER NOT NULL,
                uncompressed_size INTEGER NOT NULL,
                crc32 INTEGER NOT NULL,
                compression_method INTEGER NOT NULL,
                archive_size_bytes INTEGER NOT NULL,
                archive_etag TEXT NOT NULL,
                laterality TEXT NOT NULL,
                view TEXT NOT NULL,
                birads_code TEXT NOT NULL,
                density_code TEXT NOT NULL,
                density_index INTEGER NOT NULL,
                rows INTEGER NOT NULL,
                cols INTEGER NOT NULL,
                PRIMARY KEY(dataset_id, source_version, asset_id)
            );
            PRAGMA user_version=1;
            """
        )

    with pytest.raises(
        MammoMXRemoteCatalogError,
        match="REMOTE_CATALOG_SCHEMA_REBUILD_REQUIRED",
    ):
        MammoMXRemoteCatalog(database)

    with sqlite3.connect(database) as connection:
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(remote_asset)")
        }
        release_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_release'"
        ).fetchone()
    assert schema_version == 1
    assert release_table is None
    assert "archive_validator_mode" not in columns
    assert "archive_published_md5" not in columns


def test_remote_catalog_rejects_governance_review_required(tmp_path):
    record = _dataset_record()
    record = DatasetRecord(
        dataset_id=record.dataset_id,
        name=record.name,
        version=record.version,
        license_id=record.license_id,
    )
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    with pytest.raises(MammoMXRemoteCatalogError, match="DATASET_GOVERNANCE_ADMISSION_NOT_ACCEPTED"):
        catalog.build_release(
            metadata_csv_bytes=_metadata_csv_bytes(),
            members_by_image_id=_members(),
            dataset_record=record,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
            expected_metadata_sha256=hashlib.sha256(_metadata_csv_bytes()).hexdigest(),
        )


def test_remote_catalog_rejects_member_index_drift(tmp_path):
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    payload = _metadata_csv_bytes()
    members = _members()
    catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    changed = dict(members)
    image_id = IMAGE_IDS[0]
    original = changed[image_id]
    changed[image_id] = MammoMXRemoteMember(
        archive_name=original.archive_name,
        member_name=original.member_name,
        image_id=original.image_id,
        header_offset=original.header_offset + 1,
        compressed_size=original.compressed_size,
        uncompressed_size=original.uncompressed_size,
        crc32=original.crc32,
        compression_method=original.compression_method,
        archive_size_bytes=original.archive_size_bytes,
        archive_etag=original.archive_etag,
        archive_validator_mode=original.archive_validator_mode,
        archive_published_md5=original.archive_published_md5,
    )
    with pytest.raises(MammoMXRemoteCatalogError, match="REMOTE_MEMBER_INDEX_DRIFT"):
        catalog.bind_runtime_members(
            members_by_image_id=changed,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
        )


def test_remote_catalog_rejects_identity_key_version_drift(tmp_path):
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    payload = _metadata_csv_bytes()
    members = _members()
    catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    with pytest.raises(MammoMXRemoteCatalogError, match="IDENTITY_KEY_VERSION_MISMATCH"):
        catalog.bind_runtime_members(
            members_by_image_id=members,
            identity_key=IDENTITY_KEY,
            identity_key_version="rotated-key-v2",
        )

def test_remote_catalog_rejects_rebuild_with_rotated_identity_key(tmp_path):
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    payload = _metadata_csv_bytes()
    members = _members()
    catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    with pytest.raises(
        MammoMXRemoteCatalogError,
        match="REMOTE_RELEASE_CATALOG_ALREADY_FROZEN",
    ):
        catalog.build_release(
            metadata_csv_bytes=payload,
            members_by_image_id=members,
            dataset_record=_dataset_record(),
            identity_key=b"rotated-identity-key-with-different-contents-32-bytes",
            identity_key_version="test-key-v2",
            expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
        )

def test_remote_catalog_resolves_single_source_patient_token_only_after_hash_and_hmac_checks(tmp_path):
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    payload = _metadata_csv_bytes()
    members = _members()
    catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    asset_id = _opaque_hmac(IDENTITY_KEY, "mammo-mx-asset", IMAGE_IDS[0])

    token = catalog.resolve_source_patient_token(
        asset_id=asset_id,
        metadata_csv_bytes=payload,
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
    )
    assert token == "000001"
    metadata = catalog.get_asset_metadata(asset_id)
    assert metadata.asset_id == asset_id
    assert metadata.patient_internal_id == _aime_patient_internal_id(IDENTITY_KEY, token)
    assert metadata.laterality == "L"
    assert metadata.view == "MLO"

    with pytest.raises(MammoMXRemoteCatalogError, match="METADATA_CSV_SHA256_MISMATCH"):
        catalog.resolve_source_patient_token(
            asset_id=asset_id,
            metadata_csv_bytes=payload + b" ",
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
        )


def test_remote_catalog_binds_one_member_without_indexing_all_13_archives(tmp_path):
    catalog = MammoMXRemoteCatalog(tmp_path / "mammo-mx.sqlite3")
    payload = _metadata_csv_bytes()
    members = _members()
    catalog.build_release(
        metadata_csv_bytes=payload,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(payload).hexdigest(),
    )
    image_id = IMAGE_IDS[0]
    asset_id = _opaque_hmac(IDENTITY_KEY, "mammo-mx-asset", image_id)
    assert catalog.bind_runtime_member(
        asset_id=asset_id,
        member=members[image_id],
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
    ) == members[image_id]

    changed = members[image_id]
    drifted = MammoMXRemoteMember(
        archive_name=changed.archive_name,
        member_name=changed.member_name,
        image_id=changed.image_id,
        header_offset=changed.header_offset + 1,
        compressed_size=changed.compressed_size,
        uncompressed_size=changed.uncompressed_size,
        crc32=changed.crc32,
        compression_method=changed.compression_method,
        archive_size_bytes=changed.archive_size_bytes,
        archive_etag=changed.archive_etag,
        archive_validator_mode=changed.archive_validator_mode,
        archive_published_md5=changed.archive_published_md5,
    )
    with pytest.raises(MammoMXRemoteCatalogError, match="REMOTE_MEMBER_INDEX_DRIFT"):
        catalog.bind_runtime_member(
            asset_id=asset_id,
            member=drifted,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
        )

