from __future__ import annotations

from contextlib import contextmanager
import csv
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import zipfile
import zlib

import numpy as np
import pytest

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
    RECORD_DOI,
    RECORD_ID,
)
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteMember,
)
from oncoprecision.datasets.mammo_mx_remote_audit import (
    MammoMXRemoteAuditError,
    RemoteMammoMXAuditJournal,
    audit_mammo_mx_remote,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.intake.engine import (
    IntakeStatus,
    patient_internal_id_from_source_override,
)


IDENTITY_KEY = b"synthetic-remote-audit-identity-key-at-least-32-bytes"
IDENTITY_KEY_VERSION = "remote-audit-test-v1"


def _source_rows() -> list[dict[str, str]]:
    rows = []
    classes = ["D1"] * 4 + ["D2"] * 3 + ["D3"] * 3 + ["D4"] * 3
    for index, density in enumerate(classes, start=1):
        patient = f"{index:06d}"
        laterality = "L" if index % 2 else "R"
        view = "CC" if index % 3 else "MLO"
        image_id = f"{patient}_{laterality}_{view}_B1_{density}"
        rows.append(
            {
                "ImageID": image_id,
                "Laterality": laterality,
                "View": view,
                "BIRADS": "B1",
                "Breast Density": density,
                "Patient Age": "52",
                "Rows": "8",
                "Columns": "8",
            }
        )
    return rows


def _metadata_csv() -> bytes:
    stream = io.StringIO(newline="")
    fieldnames = [
        "ImageID",
        "Laterality",
        "View",
        "BIRADS",
        "Breast Density",
        "Patient Age",
        "Rows",
        "Columns",
    ]
    writer = csv.DictWriter(stream, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(_source_rows())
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
        rights_holder="Synthetic test rights holder",
        permitted_use_scope="Synthetic software verification",
        redistribution_conditions="No redistribution of source images",
        research_restrictions="Test-only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        authorization_date="2026-12-22",
        authorization_evidence_reference="synthetic-test-authorization",
        responsible_for_intake="OncoPrecision synthetic test suite",
    )
    record.validate()
    assert record.academic_research_use_gate == "PASS"
    return record


def _release_inputs(tmp_path: Path):
    rows = _source_rows()
    members: dict[str, MammoMXRemoteMember] = {}
    for index, (archive_name, row) in enumerate(
        zip(sorted(COHORT_ARCHIVES), rows, strict=True)
    ):
        image_id = row["ImageID"]
        member_name = f"{archive_name.removesuffix('.zip')}/{image_id}.dcm"
        members[image_id] = MammoMXRemoteMember(
            archive_name=archive_name,
            member_name=member_name,
            image_id=image_id,
            header_offset=100 + index,
            compressed_size=80,
            uncompressed_size=120,
            crc32=zlib.crc32(f"remote-audit-{index}".encode()) & 0xFFFFFFFF,
            compression_method=zipfile.ZIP_DEFLATED,
            archive_size_bytes=20_000,
            archive_etag=f'"remote-audit-{index:02d}"',
        )
    archives = [
        MammoMXArchiveSpec(
            name=name,
            size_bytes=20_000,
            published_md5=EXPECTED_SOURCE_MD5[name],
            download_url=f"https://zenodo.org/records/{RECORD_ID}/files/{name}?download=1",
        )
        for name in sorted(COHORT_ARCHIVES)
    ]
    metadata = _metadata_csv()
    catalog = MammoMXRemoteCatalog(tmp_path / "protected" / "catalog.sqlite3")
    catalog.build_release(
        metadata_csv_bytes=metadata,
        members_by_image_id=members,
        dataset_record=_dataset_record(),
        identity_key=IDENTITY_KEY,
        identity_key_version=IDENTITY_KEY_VERSION,
        expected_metadata_sha256=hashlib.sha256(metadata).hexdigest(),
    )
    return metadata, archives, members, catalog


def _fake_remote_session(asset_id: str, lookup):
    metadata = lookup.get_asset_metadata(asset_id)
    token = lookup.resolve_source_patient_token(asset_id)
    row = next(row for row in _source_rows() if row["ImageID"].startswith(token + "_"))
    index = int(token) - 1
    pixels = np.full((8, 8), index + 1, dtype=np.uint8)
    pixels.setflags(write=False)
    source_sha = hashlib.sha256(f"source-dicom-{index}".encode()).hexdigest()
    intake = SimpleNamespace(
        status=IntakeStatus.VALID,
        reason_codes=(),
        patient_internal_id=metadata.patient_internal_id,
        study_internal_id=f"s_{hashlib.sha256(f'study-{index}'.encode()).hexdigest()[:32]}",
        series_internal_id=f"s_{hashlib.sha256(f'series-{index}'.encode()).hexdigest()[:32]}",
        instance_internal_id=f"i_{hashlib.sha256(f'instance-{index}'.encode()).hexdigest()[:32]}",
    )
    dicom_metadata = SimpleNamespace(
        rows=8,
        columns=8,
        transfer_syntax_uid="1.2.840.10008.1.2.1",
        photometric_interpretation="MONOCHROME2",
        sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2",
        manufacturer="SYNTHETIC",
        burned_in_annotation="NO",
    )
    return SimpleNamespace(
        asset_id=asset_id,
        patient_internal_id=metadata.patient_internal_id,
        source_file_sha256=source_sha,
        source_file_size_bytes=4096,
        laterality=metadata.laterality,
        view=metadata.view,
        birads_code=metadata.birads_code,
        density_code=metadata.density_code,
        density_index=metadata.density_index,
        intake_record=intake,
        dicom_image=SimpleNamespace(pixels=pixels, metadata=dicom_metadata),
        label_scope_status="IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED",
    )


def test_remote_audit_is_resumable_and_does_not_persist_source_identifiers(tmp_path):
    metadata, archives, members, catalog = _release_inputs(tmp_path)
    output_root = tmp_path / "audit-output"
    journal_path = tmp_path / "audit-state" / "release.sqlite3"
    provider = object()
    cache = object()
    dataset_record = _dataset_record()
    calls: list[str] = []

    @contextmanager
    def fake_acquire(**kwargs):
        asset_id = kwargs["asset_id"]
        calls.append(asset_id)
        yield _fake_remote_session(asset_id, lookup)

    with patch(
        "oncoprecision.datasets.mammo_mx_remote_audit.acquire_remote_mammo_mx_image",
        side_effect=fake_acquire,
    ):
        # The metadata map is constructed by the production runner. Retrieve it
        # through a one-time catalog call only for the synthetic session adapter.
        lookup = catalog.build_metadata_lookup(
            metadata_csv_bytes=metadata,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
        )
        partial = audit_mammo_mx_remote(
            metadata_csv_bytes=metadata,
            archives=archives,
            members_by_image_id=members,
            dataset_record=dataset_record,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
            catalog=catalog,
            provider=provider,
            cache=cache,
            journal_path=journal_path,
            output_directory=output_root,
            max_images_per_invocation=4,
        )
        assert partial["status"] == "PARTIAL"
        assert partial["completed_image_count"] == 4
        assert partial["remaining_image_count"] == 9
        assert len(calls) == 4

        final = audit_mammo_mx_remote(
            metadata_csv_bytes=metadata,
            archives=archives,
            members_by_image_id=members,
            dataset_record=dataset_record,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
            catalog=catalog,
            provider=provider,
            cache=cache,
            journal_path=journal_path,
            output_directory=output_root,
        )

    assert final["status"] == "AUDITED"
    assert final["training_eligible"] is True
    assert final["full_cohort_archive_coverage"] is True
    assert final["acquired_image_count"] == 13
    assert final["matched_image_count"] == 13
    assert final["decoded_image_count"] == 13
    assert final["patient_count"] == 13
    assert final["label_scope_status"] == "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED"
    assert final["patient_linkage_status"] == "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK"
    assert len(calls) == 13  # The first four completed receipts were not reprocessed.

    manifest_path = output_root / "bcqe_density_dataset_manifest.json"
    report_path = output_root / "bcqe_density_audit_report.json"
    acquisition_path = output_root / "mammo_mx_acquisition_manifest.json"
    assert manifest_path.is_file()
    assert report_path.is_file()
    assert acquisition_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    acquisition = json.loads(acquisition_path.read_text(encoding="utf-8"))
    assert len(manifest["entries"]) == 13
    assert manifest["full_cohort_archive_coverage"] is True
    assert report["manifest_sha256"] == manifest["manifest_sha256"]
    assert acquisition["whole_archive_md5_verified"] is False
    assert acquisition["full_archive_downloaded"] is False
    assert len(acquisition["files"]) == 13
    assert all(item["range_status"] == "HTTP_206_VERIFIED_DURING_ZIP_INDEX" for item in acquisition["files"])

    raw_identifiers = [
        row["ImageID"].encode("utf-8") for row in rows
    ] if (rows := _source_rows()) else []
    raw_patient_tokens = [
        row["ImageID"].split("_", 1)[0].encode("utf-8") for row in rows
    ]
    raw_member_names = [
        member.member_name.encode("utf-8") for member in members.values()
    ]
    journal_bytes = journal_path.read_bytes()
    output_bytes = b"".join(
        path.read_bytes()
        for path in output_root.iterdir()
        if path.is_file()
    )
    for sensitive_value in raw_identifiers + raw_patient_tokens + raw_member_names:
        assert sensitive_value not in journal_bytes
        assert sensitive_value not in output_bytes

    journal = RemoteMammoMXAuditJournal(journal_path)
    run_summary = journal.run_summary(partial["run_id"])
    assert run_summary["run_state"] == "COMPLETED"
    assert run_summary["expected_image_count"] == 13
    assert len(journal.entries(partial["run_id"])) == 13


def test_remote_audit_blocks_identity_lookup_drift_before_journal(tmp_path):
    metadata, archives, members, catalog = _release_inputs(tmp_path)
    wrong_metadata = metadata + b"\n"
    with pytest.raises(MammoMXRemoteCatalogError, match="METADATA_CSV_SHA256_MISMATCH"):
        catalog.build_metadata_lookup(
            metadata_csv_bytes=wrong_metadata,
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
        )


def test_remote_audit_journal_rejects_run_binding_changes(tmp_path):
    journal = RemoteMammoMXAuditJournal(tmp_path / "state" / "audit.sqlite3")
    binding = {
        "run_id": "remote-mammo-mx-audit-synthetic-run",
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "catalog_sha256": "1" * 64,
        "metadata_csv_sha256": "2" * 64,
        "acquisition_manifest_sha256": "3" * 64,
        "dataset_record_sha256": "4" * 64,
        "identity_key_version": IDENTITY_KEY_VERSION,
        "expected_image_count": 13,
    }
    assert journal.start_or_resume(binding) == set()
    changed = dict(binding)
    changed["metadata_csv_sha256"] = "5" * 64
    with pytest.raises(MammoMXRemoteAuditError, match="REMOTE_AUDIT_RUN_BINDING_CHANGED"):
        journal.start_or_resume(changed)
