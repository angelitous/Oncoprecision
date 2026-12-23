"""Single-member Mammo-MX remote → AIME → DICOM vertical slice.

The caller supplies a protected asset ID, current metadata bytes and the in-memory
member locator obtained from the ZIP central-directory index. The source patient
token is resolved only in memory, checked against any DICOM PatientID, then
immediately HMACed by the canonical AIME helper. The cache lease remains held for
the full lifetime of the context manager.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteError,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteAssetMetadata,
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
    MammoMXRemoteMetadataLookup,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache, CacheLease
from oncoprecision.dicom.reader import DicomImage, DicomReadError, read_dicom
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.engine import IntakeRecord, IntakeStatus, ingest_single_file


class MammoMXRemoteAIMEError(ValueError):
    """Stable reason-coded failure for the streamed Mammo-MX AIME boundary."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RemoteMammoMXImageSession:
    """One admitted source image. Valid only while its enclosing lease context is open."""

    asset_id: str
    patient_internal_id: str
    source_file_sha256: str
    source_file_size_bytes: int
    laterality: str
    view: str
    birads_code: str
    density_code: str
    density_index: int
    intake_record: IntakeRecord
    dicom_image: DicomImage
    label_scope_status: str = "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED"

    @property
    def pixels(self):
        """Read-only decoded pixel matrix owned by the in-memory DICOM image."""
        return self.dicom_image.pixels


def _validate_dataset_record(dataset_record: DatasetRecord) -> None:
    try:
        dataset_record.validate()
    except (TypeError, ValueError) as exc:
        raise MammoMXRemoteAIMEError("DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if (
        dataset_record.dataset_id != "mammo-mx-17740027"
        or dataset_record.version != "1.0.0"
        or dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
    ):
        raise MammoMXRemoteAIMEError("DATASET_GOVERNANCE_ADMISSION_NOT_ACCEPTED")


def _validate_identity_key(identity_key: bytes, identity_key_version: str) -> None:
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise MammoMXRemoteAIMEError("IDENTITY_KEY_TOO_SHORT")
    if not isinstance(identity_key_version, str) or not identity_key_version.strip():
        raise MammoMXRemoteAIMEError("IDENTITY_KEY_VERSION_INVALID")


@contextmanager
def acquire_remote_mammo_mx_image(
    *,
    asset_id: str,
    archive: MammoMXArchiveSpec,
    member: MammoMXRemoteMember,
    metadata_csv_bytes: bytes | None = None,
    metadata_lookup: MammoMXRemoteMetadataLookup | None = None,
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
    expected_member_sha256: str | None = None,
) -> Iterator[RemoteMammoMXImageSession]:
    """Acquire one verified remote DICOM, run canonical AIME + DICOM checks, and yield it.

    Keep downstream image processing and any required durable artifact persistence
    inside the with-block. Exiting the block releases the PR #29 cache lease.
    No raw source ID, member path or local source path is included in the session.
    """
    _validate_dataset_record(dataset_record)
    _validate_identity_key(identity_key, identity_key_version)

    if (metadata_lookup is None) == (metadata_csv_bytes is None):
        raise MammoMXRemoteAIMEError("REMOTE_METADATA_LOOKUP_INPUT_INVALID")

    try:
        member = catalog.bind_runtime_member(
            asset_id=asset_id,
            member=member,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
        )
        release_summary = catalog.release_summary()
        if metadata_lookup is not None:
            if (
                metadata_lookup.metadata_csv_sha256 != release_summary["metadata_csv_sha256"]
                or metadata_lookup.catalog_sha256 != release_summary["catalog_sha256"]
                or metadata_lookup.identity_key_version != identity_key_version
            ):
                raise MammoMXRemoteCatalogError("REMOTE_METADATA_LOOKUP_RELEASE_MISMATCH")
            source_patient_token = metadata_lookup.resolve_source_patient_token(asset_id)
            metadata: MammoMXRemoteAssetMetadata = metadata_lookup.get_asset_metadata(asset_id)
        else:
            assert metadata_csv_bytes is not None
            source_patient_token = catalog.resolve_source_patient_token(
                asset_id=asset_id,
                metadata_csv_bytes=metadata_csv_bytes,
                identity_key=identity_key,
                identity_key_version=identity_key_version,
            )
            metadata = catalog.get_asset_metadata(asset_id)
    except MammoMXRemoteCatalogError as exc:
        raise MammoMXRemoteAIMEError(exc.code) from exc

    if member.archive_name != archive.name:
        raise MammoMXRemoteAIMEError("REMOTE_MEMBER_ARCHIVE_REFERENCE_MISMATCH")

    try:
        with provider.acquire_member(
            archive=archive,
            member=member,
            asset_id=asset_id,
            cache=cache,
            expected_sha256=expected_member_sha256,
        ) as lease:
            if not isinstance(lease, CacheLease) or not lease.lease_id:
                raise MammoMXRemoteAIMEError("REMOTE_MEMBER_CACHE_LEASE_MISSING")
            try:
                intake_record = ingest_single_file(
                    lease.path,
                    dataset_record,
                    identity_key,
                    patient_identity_override=source_patient_token,
                    expected_source_patient_id=source_patient_token,
                )
            except (OSError, ValueError) as exc:
                raise MammoMXRemoteAIMEError("AIME_SINGLE_FILE_INTAKE_FAILED") from exc

            if intake_record.status is not IntakeStatus.VALID:
                raise MammoMXRemoteAIMEError("AIME_SINGLE_FILE_INTAKE_NOT_VALID")
            if intake_record.file_sha256 != lease.sha256:
                raise MammoMXRemoteAIMEError("AIME_CACHE_SOURCE_HASH_MISMATCH")
            if intake_record.patient_internal_id != metadata.patient_internal_id:
                raise MammoMXRemoteAIMEError("AIME_PATIENT_IDENTITY_CROSSCHECK_FAILED")
            if intake_record.burned_in_annotation == "YES":
                raise MammoMXRemoteAIMEError("BURNED_IN_ANNOTATION_YES_REQUIRES_REVIEW")

            try:
                dicom_image = read_dicom(lease.path)
            except (DicomReadError, OSError, ValueError, RuntimeError) as exc:
                reason = exc.code if isinstance(exc, DicomReadError) else "DICOM_DECODE_FAILED"
                raise MammoMXRemoteAIMEError(reason) from exc

            if dicom_image.source_file_sha256 != lease.sha256:
                raise MammoMXRemoteAIMEError("DICOM_SOURCE_HASH_MISMATCH")
            if dicom_image.acquisition_support.value != "MAMMOGRAPHY_2D":
                raise MammoMXRemoteAIMEError("DICOM_ACQUISITION_SUPPORT_NOT_2D_MAMMOGRAPHY")
            if tuple(int(value) for value in dicom_image.pixels.shape) != (
                metadata.rows,
                metadata.cols,
            ):
                raise MammoMXRemoteAIMEError("DICOM_METADATA_DIMENSIONS_MISMATCH")

            observed_laterality = dicom_image.metadata.laterality
            if observed_laterality and observed_laterality.upper() != metadata.laterality:
                raise MammoMXRemoteAIMEError("DICOM_METADATA_LATERALITY_MISMATCH")
            observed_view = dicom_image.metadata.view_position
            if observed_view and observed_view.upper() != metadata.view:
                raise MammoMXRemoteAIMEError("DICOM_METADATA_VIEW_MISMATCH")

            session = RemoteMammoMXImageSession(
                asset_id=asset_id,
                patient_internal_id=metadata.patient_internal_id,
                source_file_sha256=lease.sha256,
                source_file_size_bytes=lease.byte_size,
                laterality=metadata.laterality,
                view=metadata.view,
                birads_code=metadata.birads_code,
                density_code=metadata.density_code,
                density_index=metadata.density_index,
                intake_record=intake_record,
                dicom_image=dicom_image,
                label_scope_status=str(release_summary["label_scope_status"]),
            )
            yield session
    except MammoMXRemoteError as exc:
        raise MammoMXRemoteAIMEError(exc.code) from exc
