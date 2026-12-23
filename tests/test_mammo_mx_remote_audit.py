from __future__ import annotations

from contextlib import contextmanager
import csv
import hashlib
import io
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
import threading
from unittest.mock import patch
import zipfile

import numpy as np
import pytest

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
)
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_audit import (
    MammoMXRemoteAuditError,
    RemoteMammoMXAuditJournal,
    audit_mammo_mx_remote,
    evaluate_remote_fcm_eligibility,
    _remote_acquisition_manifest,
    _validate_archive_index,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.intake.engine import IntakeStatus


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


@contextmanager
def test_remote_fcm_eligibility_does_not_require_complete_density_classes():
    dataset_record = _dataset_record()
    entries = [
        {
            "image_sha256": hashlib.sha256(f"image-{index}".encode()).hexdigest(),
            "pixel_sha256": hashlib.sha256(f"pixels-{index}".encode()).hexdigest(),
            "patient_internal_id": f"p_{index:032x}",
            "patient_identity_source": "IMAGE_ID_PATIENT_TOKEN_HMAC",
            "density_code": "D1",
        }
        for index in range(2)
    ]

    eligible, reasons = evaluate_remote_fcm_eligibility(
        entries=entries,
        full_cohort_archive_coverage=True,
        dataset_record=dataset_record,
    )

    assert eligible is True
    assert reasons == ()


def test_remote_fcm_eligibility_requires_full_coverage_and_patient_hmac():
    dataset_record = _dataset_record()
    entry = {
        "image_sha256": hashlib.sha256(b"image").hexdigest(),
        "pixel_sha256": hashlib.sha256(b"pixels").hexdigest(),
        "patient_internal_id": "raw-patient-token",
        "patient_identity_source": "IMAGE_ID_PATIENT_TOKEN_HMAC",
    }

    eligible, reasons = evaluate_remote_fcm_eligibility(
        entries=[entry],
        full_cohort_archive_coverage=False,
        dataset_record=dataset_record,
    )

    assert eligible is False
    assert "REMOTE_FCM_FULL_COHORT_COVERAGE_REQUIRED" in reasons
    assert "REMOTE_FCM_PATIENT_HMAC_LINKAGE_INVALID" in reasons


@contextmanager
def _release_inputs(
    tmp_path: Path,
    *,
    omit_etag: bool = False,
    omit_content_length: bool = False,
):
    rows = _source_rows()
    payloads: dict[str, bytes] = {}
    for archive_name, row in zip(sorted(COHORT_ARCHIVES), rows, strict=True):
        image_id = row["ImageID"]
        member_name = f"{archive_name.removesuffix('.zip')}/{image_id}.dcm"
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(
            archive_buffer,
            "w",
            compression=zipfile.ZIP_DEFLATED,
        ) as archive:
            archive.writestr(member_name, f"synthetic-dicom-member-{image_id}".encode())
        payloads[archive_name] = archive_buffer.getvalue()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            archive_name = self.path.split("?", 1)[0].lstrip("/")
            payload = payloads.get(archive_name)
            if payload is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            range_header = self.headers.get("Range", "")
            if not range_header.startswith("bytes="):
                self.send_response(400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            try:
                first, last = range_header.removeprefix("bytes=").split("-", 1)
                start_byte, end_byte = int(first), int(last)
            except (TypeError, ValueError):
                self.send_response(400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if start_byte < 0 or end_byte < start_byte or end_byte >= len(payload):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(payload)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = payload[start_byte : end_byte + 1]
            etag = '"' + hashlib.sha256(payload).hexdigest() + '"'
            self.send_response(206)
            self.send_header(
                "Content-Range",
                f"bytes {start_byte}-{end_byte}/{len(payload)}",
            )
            if not omit_content_length:
                self.send_header("Content-Length", str(len(body)))
            else:
                # Exercise close-delimited 206 framing without leaving an HTTP/1.1
                # keep-alive response open indefinitely.
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Content-Encoding", "identity")
            self.send_header("Accept-Ranges", "bytes")
            if not omit_etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        archives = [
            MammoMXArchiveSpec(
                name=name,
                size_bytes=len(payloads[name]),
                published_md5=EXPECTED_SOURCE_MD5[name],
                download_url=f"{base_url}/{name}",
            )
            for name in sorted(COHORT_ARCHIVES)
        ]
        provider = MammoMXRemoteZipProvider(
            timeout_seconds=10,
            block_size=1024,
            range_cache_bytes=4096,
            allowed_hosts=("127.0.0.1",),
            allow_insecure_http=True,
        )
        members = provider.build_release_index(archives)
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
        yield metadata, archives, members, catalog, provider
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _fake_remote_session(asset_id: str, lookup):
    metadata = lookup.get_asset_metadata(asset_id)
    token = lookup.resolve_source_patient_token(asset_id)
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
        pixels=pixels,
        dicom_image=SimpleNamespace(pixels=pixels, metadata=dicom_metadata),
        label_scope_status="IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED",
    )


def test_remote_audit_is_resumable_and_does_not_persist_source_identifiers(tmp_path):
    with _release_inputs(tmp_path) as (metadata, archives, members, catalog, provider):
        output_root = tmp_path / "audit-output"
        journal_path = tmp_path / "audit-state" / "release.sqlite3"
        cache = BoundedAssetCache(tmp_path / "bounded-cache", max_bytes=1024 * 1024)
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
            # The metadata map is built once by the audit runner in production.
            # This separate test lookup adapts the mocked AIME session.
            lookup = catalog.build_metadata_lookup(
                metadata_csv_bytes=metadata,
                identity_key=IDENTITY_KEY,
                identity_key_version=IDENTITY_KEY_VERSION,
            )
            partial = audit_mammo_mx_remote(
                metadata_csv_bytes=metadata,
                archives=archives,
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
        implementation_path = output_root / "mammo_mx_audit_implementation_manifest.json"
        execution_config_path = output_root / "mammo_mx_audit_execution_config.json"
        assert manifest_path.is_file()
        assert report_path.is_file()
        assert acquisition_path.is_file()
        assert implementation_path.is_file()
        assert execution_config_path.is_file()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        report = json.loads(report_path.read_text(encoding="utf-8"))
        acquisition = json.loads(acquisition_path.read_text(encoding="utf-8"))
        implementation = json.loads(implementation_path.read_text(encoding="utf-8"))
        execution_config = json.loads(execution_config_path.read_text(encoding="utf-8"))
        assert implementation["manifest_sha256"] == acquisition["implementation_manifest_sha256"]
        assert execution_config["config_sha256"] == acquisition["execution_config_sha256"]
        assert manifest["audit_implementation_manifest_sha256"] == implementation["manifest_sha256"]
        assert manifest["audit_execution_config_sha256"] == execution_config["config_sha256"]
        assert report["audit_implementation_manifest_sha256"] == implementation["manifest_sha256"]
        assert report["audit_execution_config_sha256"] == execution_config["config_sha256"]
        assert len(manifest["entries"]) == 13
        assert manifest["full_cohort_archive_coverage"] is True
        assert report["manifest_sha256"] == manifest["manifest_sha256"]
        assert acquisition["whole_archive_md5_verified"] is False
        assert acquisition["full_archive_downloaded"] is False
        assert len(acquisition["files"]) == 13
        assert all(
            item["range_status"] == "HTTP_206_VERIFIED_DURING_ZIP_INDEX"
            for item in acquisition["files"]
        )

        rows = _source_rows()
        raw_identifiers = [row["ImageID"].encode("utf-8") for row in rows]
        raw_patient_tokens = [
            row["ImageID"].split("_", 1)[0].encode("utf-8") for row in rows
        ]
        raw_member_names = [
            member.member_name.encode("utf-8") for member in members.values()
        ]
        journal_bytes = journal_path.read_bytes()
        output_bytes = b"".join(
            output_file.read_bytes()
            for output_file in output_root.iterdir()
            if output_file.is_file()
        )
        for sensitive_value in raw_identifiers + raw_patient_tokens + raw_member_names:
            assert sensitive_value not in journal_bytes
            assert sensitive_value not in output_bytes

        journal = RemoteMammoMXAuditJournal(journal_path)
        run_summary = journal.run_summary(partial["run_id"])
        assert run_summary["run_state"] == "COMPLETED"
        assert run_summary["expected_image_count"] == 13
        assert run_summary["code_manifest_sha256"] == implementation["manifest_sha256"]
        assert run_summary["execution_config_sha256"] == execution_config["config_sha256"]
        assert len(journal.entries(partial["run_id"])) == 13


def test_remote_acquisition_manifest_records_checksum_pinned_range_mode(tmp_path):
    with _release_inputs(
        tmp_path,
        omit_etag=True,
        omit_content_length=True,
    ) as (_metadata, archives, members, _catalog, _provider):
        archives_by_name = _validate_archive_index(archives, members)
        manifest = _remote_acquisition_manifest(
            archives_by_name,
            members,
            metadata_csv_sha256="1" * 64,
            catalog_sha256="2" * 64,
            identity_key_version=IDENTITY_KEY_VERSION,
            implementation_manifest_sha256="3" * 64,
            execution_config_sha256="4" * 64,
        )

    files = {item["filename"]: item for item in manifest["files"]}
    assert set(files) == set(COHORT_ARCHIVES)
    assert all(
        item["range_validator_mode"] == "ZENODO_PINNED_MD5_AND_SIZE"
        for item in files.values()
    )
    assert all(item["observed_etag_sha256"] is None for item in files.values())
    assert all(
        item["published_md5_sha256"]
        == hashlib.sha256(EXPECTED_SOURCE_MD5[name].encode("ascii")).hexdigest()
        for name, item in files.items()
    )


def test_remote_audit_blocks_identity_lookup_drift_before_journal(tmp_path):
    with _release_inputs(tmp_path) as (metadata, _archives, _members, catalog, _provider):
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
        "code_manifest_sha256": "5" * 64,
        "execution_config_sha256": "6" * 64,
        "identity_key_version": IDENTITY_KEY_VERSION,
        "expected_image_count": 13,
    }
    assert journal.start_or_resume(binding) == set()
    changed = dict(binding)
    changed["metadata_csv_sha256"] = "5" * 64
    with pytest.raises(MammoMXRemoteAuditError, match="REMOTE_AUDIT_RUN_BINDING_CHANGED"):
        journal.start_or_resume(changed)

def test_remote_audit_journal_migrates_v1_and_pins_code_configuration(tmp_path):
    database = tmp_path / "legacy-state" / "audit.sqlite3"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE audit_runs (
                run_id TEXT PRIMARY KEY,
                dataset_id TEXT NOT NULL,
                source_version TEXT NOT NULL,
                catalog_sha256 TEXT NOT NULL,
                metadata_csv_sha256 TEXT NOT NULL,
                acquisition_manifest_sha256 TEXT NOT NULL,
                dataset_record_sha256 TEXT NOT NULL,
                identity_key_version TEXT NOT NULL,
                expected_image_count INTEGER NOT NULL,
                run_state TEXT NOT NULL,
                last_failure_code TEXT,
                created_utc TEXT NOT NULL,
                updated_utc TEXT NOT NULL,
                schema_version INTEGER NOT NULL
            );
            CREATE TRIGGER audit_runs_identity_no_update
            BEFORE UPDATE OF run_id, dataset_id ON audit_runs BEGIN
                SELECT RAISE(ABORT, 'identity immutable');
            END;
            PRAGMA user_version=1;
            """
        )

    journal = RemoteMammoMXAuditJournal(database)
    with sqlite3.connect(database) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(audit_runs)").fetchall()
        }
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        trigger_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='audit_runs_identity_no_update'"
        ).fetchone()[0]
    assert schema_version == 2
    assert "code_manifest_sha256" in columns
    assert "execution_config_sha256" in columns
    assert "code_manifest_sha256" in trigger_sql
    assert "execution_config_sha256" in trigger_sql

    binding = {
        "run_id": "remote-mammo-mx-audit-code-config-pinned",
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "catalog_sha256": "1" * 64,
        "metadata_csv_sha256": "2" * 64,
        "acquisition_manifest_sha256": "3" * 64,
        "dataset_record_sha256": "4" * 64,
        "code_manifest_sha256": "5" * 64,
        "execution_config_sha256": "6" * 64,
        "identity_key_version": IDENTITY_KEY_VERSION,
        "expected_image_count": 13,
    }
    assert journal.start_or_resume(binding) == set()
    changed_code = dict(binding)
    changed_code["code_manifest_sha256"] = "7" * 64
    with pytest.raises(
        MammoMXRemoteAuditError,
        match="REMOTE_AUDIT_RUN_BINDING_CHANGED",
    ):
        journal.start_or_resume(changed_code)

