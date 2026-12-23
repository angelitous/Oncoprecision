from __future__ import annotations

from contextlib import contextmanager
import csv
import hashlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import zipfile

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
)
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_aime import (
    MammoMXRemoteAIMEError,
    acquire_remote_mammo_mx_image,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    _opaque_hmac,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


IDENTITY_KEY = b"synthetic-remote-aime-identity-key-32-bytes"
IDENTITY_KEY_VERSION = "remote-aime-test-v1"
IMAGE_IDS = [
    f"{index // 2 + 1:06d}_{'L' if index % 2 == 0 else 'R'}_"
    f"{'CC' if index % 3 else 'MLO'}_B1_D2"
    for index in range(len(COHORT_ARCHIVES))
]
TARGET_IMAGE_ID = IMAGE_IDS[0]
TARGET_PATIENT_ID = "000001"
SOP_CLASS = "1.2.840.10008.5.1.4.1.1.1.2"


def _metadata_csv_bytes() -> bytes:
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
    for image_id in IMAGE_IDS:
        patient, laterality, view, birads, density = image_id.split("_")
        writer.writerow(
            {
                "ImageID": image_id,
                "Laterality": laterality,
                "View": view,
                "BIRADS": birads,
                "Breast Density": density,
                "Patient Age": 50,
                "Rows": 8,
                "Columns": 8,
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
        rights_holder="Synthetic test rights holder",
        permitted_use_scope="Synthetic software verification",
        redistribution_conditions="No redistribution",
        research_restrictions="Test-only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-22",
        authorization_evidence_reference="synthetic-test",
        responsible_for_intake="test-suite",
    )
    record.validate()
    assert record.academic_research_use_gate == "PASS"
    return record


def _make_dicom(path, *, patient_id: str) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SOP_CLASS
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = SOP_CLASS
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = patient_id
    ds.Modality = "MG"
    ds.ImageLaterality = "L"
    ds.ViewPosition = "MLO"
    ds.BurnedInAnnotation = "NO"
    ds.Rows = 8
    ds.Columns = 8
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    ds.PixelData = np.arange(64, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path.read_bytes()


@contextmanager
def _http_range_server(payload: bytes):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            value = self.headers.get("Range", "")
            if not value.startswith("bytes="):
                self.send_response(400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = value.removeprefix("bytes=").split("-", 1)
            start, end = int(first), int(last)
            if start < 0 or end < start or end >= len(payload):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(payload)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = payload[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Encoding", "identity")
            self.send_header("ETag", '"remote-aime-synthetic-v1"')
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/B0.zip"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _build_members(actual_member):
    members = {}
    for archive_name, image_id in zip(sorted(COHORT_ARCHIVES), IMAGE_IDS, strict=True):
        if image_id == TARGET_IMAGE_ID:
            members[image_id] = actual_member
        else:
            members[image_id] = MammoMXRemoteMember(
                archive_name=archive_name,
                member_name=f"synthetic/{image_id}.dcm",
                image_id=image_id,
                header_offset=100,
                compressed_size=80,
                uncompressed_size=120,
                crc32=12345,
                compression_method=zipfile.ZIP_DEFLATED,
                archive_size_bytes=20_000,
                archive_etag=f'"synthetic-{archive_name}"',
                archive_validator_mode="HTTP_STRONG_ETAG",
                archive_published_md5=EXPECTED_SOURCE_MD5[archive_name],
            )
    return members


def _build_system(tmp_path, *, dicom_patient_id: str = TARGET_PATIENT_ID):
    dicom_path = tmp_path / "one.dcm"
    dicom_bytes = _make_dicom(dicom_path, patient_id=dicom_patient_id)
    member_name = f"B0/{TARGET_IMAGE_ID}.dcm"
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member_name, dicom_bytes)
    zip_bytes = zip_buffer.getvalue()
    metadata_bytes = _metadata_csv_bytes()

    server_context = _http_range_server(zip_bytes)
    download_url = server_context.__enter__()
    archive_spec = MammoMXArchiveSpec(
        name="B0.zip",
        size_bytes=len(zip_bytes),
        published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
        download_url=download_url,
    )
    provider = MammoMXRemoteZipProvider(
        timeout_seconds=10,
        block_size=1024,
        range_cache_bytes=8192,
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
    )
    try:
        actual_member = provider.build_archive_index(archive_spec)[TARGET_IMAGE_ID]
        members = _build_members(actual_member)
        catalog = MammoMXRemoteCatalog(tmp_path / "protected" / "mammo-mx.sqlite3")
        catalog.build_release(
            metadata_csv_bytes=metadata_bytes,
            members_by_image_id=members,
            dataset_record=_dataset_record(),
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
            expected_metadata_sha256=hashlib.sha256(metadata_bytes).hexdigest(),
        )
        asset_id = _opaque_hmac(IDENTITY_KEY, "mammo-mx-asset", TARGET_IMAGE_ID)
        cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
        return (
            server_context,
            archive_spec,
            actual_member,
            metadata_bytes,
            catalog,
            asset_id,
            cache,
            provider,
        )
    except Exception:
        server_context.__exit__(None, None, None)
        raise


def test_remote_member_runs_aime_and_dicom_under_active_cache_lease(tmp_path):
    (
        server_context,
        archive_spec,
        member,
        metadata_bytes,
        catalog,
        asset_id,
        cache,
        provider,
    ) = _build_system(tmp_path)
    try:
        with acquire_remote_mammo_mx_image(
            asset_id=asset_id,
            archive=archive_spec,
            member=member,
            metadata_csv_bytes=metadata_bytes,
            dataset_record=_dataset_record(),
            identity_key=IDENTITY_KEY,
            identity_key_version=IDENTITY_KEY_VERSION,
            catalog=catalog,
            provider=provider,
            cache=cache,
        ) as session:
            assert session.asset_id == asset_id
            assert session.patient_internal_id.startswith("p_")
            assert session.intake_record.status.value == "VALID"
            assert session.intake_record.patient_internal_id == session.patient_internal_id
            assert session.source_file_sha256 == session.intake_record.file_sha256
            assert session.source_file_size_bytes > 0
            assert session.laterality == "L"
            assert session.view == "MLO"
            assert session.birads_code == "B1"
            assert session.density_code == "D2"
            assert session.pixels.shape == (8, 8)
            assert session.pixels.flags.writeable is False
            with pytest.raises(StreamingAssetError, match="CACHE_ASSET_HAS_ACTIVE_LEASE"):
                cache.evict_asset(asset_id)

            serialized = repr(session) + repr(session.intake_record.to_dict())
            assert TARGET_PATIENT_ID not in serialized
            assert TARGET_IMAGE_ID not in serialized
            assert member.member_name not in serialized
        assert cache.evict_asset(asset_id) is True
    finally:
        server_context.__exit__(None, None, None)


def test_remote_member_patient_id_mismatch_blocks_and_releases_lease(tmp_path):
    (
        server_context,
        archive_spec,
        member,
        metadata_bytes,
        catalog,
        asset_id,
        cache,
        provider,
    ) = _build_system(tmp_path, dicom_patient_id="DICOM-PATIENT-MISMATCH")
    try:
        with pytest.raises(
            MammoMXRemoteAIMEError,
            match="AIME_SINGLE_FILE_INTAKE_NOT_VALID",
        ):
            with acquire_remote_mammo_mx_image(
                asset_id=asset_id,
                archive=archive_spec,
                member=member,
                metadata_csv_bytes=metadata_bytes,
                dataset_record=_dataset_record(),
                identity_key=IDENTITY_KEY,
                identity_key_version=IDENTITY_KEY_VERSION,
                catalog=catalog,
                provider=provider,
                cache=cache,
            ):
                pytest.fail("Mismatched DICOM PatientID must block AIME intake")
        assert cache.evict_asset(asset_id) is True
    finally:
        server_context.__exit__(None, None, None)


def test_remote_member_index_drift_blocks_before_cache_acquisition(tmp_path):
    (
        server_context,
        archive_spec,
        member,
        metadata_bytes,
        catalog,
        asset_id,
        cache,
        provider,
    ) = _build_system(tmp_path)
    drifted = MammoMXRemoteMember(
        archive_name=member.archive_name,
        member_name=member.member_name,
        image_id=member.image_id,
        header_offset=member.header_offset + 1,
        compressed_size=member.compressed_size,
        uncompressed_size=member.uncompressed_size,
        crc32=member.crc32,
        compression_method=member.compression_method,
        archive_size_bytes=member.archive_size_bytes,
        archive_etag=member.archive_etag,
        archive_validator_mode=member.archive_validator_mode,
        archive_published_md5=member.archive_published_md5,
    )
    try:
        with pytest.raises(MammoMXRemoteAIMEError, match="REMOTE_MEMBER_INDEX_DRIFT"):
            with acquire_remote_mammo_mx_image(
                asset_id=asset_id,
                archive=archive_spec,
                member=drifted,
                metadata_csv_bytes=metadata_bytes,
                dataset_record=_dataset_record(),
                identity_key=IDENTITY_KEY,
                identity_key_version=IDENTITY_KEY_VERSION,
                catalog=catalog,
                provider=provider,
                cache=cache,
            ):
                pytest.fail("Index drift must be blocked before cache retrieval")
        assert not cache.contains(asset_id)
    finally:
        server_context.__exit__(None, None, None)
