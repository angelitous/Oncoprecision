"""Deterministic directory intake with file hashing and keyed identity pseudonyms."""
from dataclasses import asdict, dataclass
from enum import StrEnum
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any, Mapping
import pydicom
from pydicom.dataset import Dataset
from oncoprecision.contracts import QCStatus
from oncoprecision.dicom.reader import AcquisitionSupport, _classify
from oncoprecision.governance.contracts import DatasetRecord


class IntakeStatus(StrEnum):
    VALID = "VALID"
    INCOMPLETE = "INCOMPLETE"
    INVALID = "INVALID"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class PatientReference:
    internal_id: str


@dataclass(frozen=True)
class StudyReference:
    internal_id: str
    patient_internal_id: str | None


@dataclass(frozen=True)
class SeriesReference:
    internal_id: str
    study_internal_id: str | None


@dataclass(frozen=True)
class InstanceReference:
    internal_id: str
    series_internal_id: str | None
    sop_class_uid: str | None


@dataclass(frozen=True)
class FrameReference:
    instance_internal_id: str
    frame_index: int


@dataclass(frozen=True)
class ImageReference:
    image_internal_id: str
    instance_internal_id: str
    frame_index: int = 0
    representation_id: str = "stored_pixel_values_decoded"


@dataclass(frozen=True)
class ProvenanceRecord:
    source_file_sha256: str
    source_instance_internal_id: str
    source_pixel_sha256: str | None
    representation_id: str
    transform_name: str
    algorithm_version: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class IntakeRecord:
    dataset_id: str
    file_sha256: str
    file_size_bytes: int
    status: IntakeStatus
    reason_codes: tuple[str, ...]
    acquisition_support: str
    sop_class_uid: str | None = None
    transfer_syntax_uid: str | None = None
    modality: str | None = None
    frame_count: int = 1
    patient_internal_id: str | None = None
    study_internal_id: str | None = None
    series_internal_id: str | None = None
    instance_internal_id: str | None = None
    duplicate_count: int = 1
    private_tags_present: bool = False
    burned_in_annotation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["status"] = self.status.value
        return result


@dataclass(frozen=True)
class DatasetManifest:
    schema_version: str
    dataset_id: str
    created_utc: str
    file_count: int
    unique_content_count: int
    entries: tuple[IntakeRecord, ...]
    source_content_sha256: str
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "dataset_id": self.dataset_id,
            "created_utc": self.created_utc,
            "file_count": self.file_count,
            "unique_content_count": self.unique_content_count,
            "entries": [entry.to_dict() for entry in self.entries],
            "source_content_sha256": self.source_content_sha256,
            "manifest_sha256": self.manifest_sha256,
        }


@dataclass(frozen=True)
class GovernanceReport:
    status: QCStatus
    patient_identifiers_pseudonymized: bool
    study_series_instance_uids_pseudonymized: bool
    phi_tag_presence_counts: dict[str, int]
    private_tag_files: int
    burned_in_annotation_yes: int
    burned_in_annotation_unknown: int
    deidentification_verified: bool
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status.value,
                "patient_identifiers_pseudonymized": self.patient_identifiers_pseudonymized,
                "study_series_instance_uids_pseudonymized": self.study_series_instance_uids_pseudonymized,
                "phi_tag_presence_counts": dict(self.phi_tag_presence_counts),
                "private_tag_files": self.private_tag_files,
                "burned_in_annotation_yes": self.burned_in_annotation_yes,
                "burned_in_annotation_unknown": self.burned_in_annotation_unknown,
                "deidentification_verified": self.deidentification_verified,
                "limitations": list(self.limitations)}


@dataclass(frozen=True)
class DatasetValidationReport:
    status: QCStatus
    file_count: int
    unique_content_count: int
    valid_2d_count: int
    incomplete_count: int
    invalid_count: int
    unsupported_count: int
    duplicate_file_count: int
    license_gate: str
    admission_status: str
    commercial_use: str
    academic_use: str
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "status": self.status.value}


@dataclass(frozen=True)
class DatasetIntakeResult:
    manifest: DatasetManifest
    governance: GovernanceReport
    validation: DatasetValidationReport
    # Runtime-only locations. Never serialize these paths into manifests or logs.
    paths_by_sha256: dict[str, Path]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _internal_id(key: bytes, namespace: str, raw_value: str | None) -> str | None:
    if raw_value is None or not raw_value.strip():
        return None
    message = f"{namespace}\x00{raw_value.strip()}".encode("utf-8")
    return f"{namespace[:1]}_{hmac.new(key, message, hashlib.sha256).hexdigest()[:32]}"


def patient_internal_id_from_source_override(
    key: bytes,
    dataset_id: str,
    source_patient_token: str,
) -> str:
    """Return the canonical AIME patient pseudonym for a source-adapter override.

    The source adapter must independently verify any retained DICOM PatientID
    against its source cross-reference before using this override.
    """
    if not isinstance(key, bytes) or not key:
        raise ValueError("identity key must be non-empty bytes")
    if not isinstance(dataset_id, str) or not dataset_id.strip():
        raise ValueError("dataset_id must be a non-empty string")
    if not isinstance(source_patient_token, str) or not source_patient_token.strip():
        raise ValueError("source_patient_token must be a non-empty string")
    patient_id = f"{dataset_id}\x00{source_patient_token}"
    raw_value = f"source-override\x00source-override\x00{patient_id}"
    result = _internal_id(key, "patient", raw_value)
    if result is None:
        raise ValueError("source override did not produce a patient pseudonym")
    return result


def _dataset_uid(ds: Dataset, name: str) -> str | None:
    value = getattr(ds, name, None)
    result = "" if value is None else str(value).strip()
    return result or None


def _inspect_one(
    path: Path,
    dataset_id: str,
    key: bytes,
    digest: str,
    patient_identity_override: str | None = None,
    expected_source_patient_id: str | None = None,
) -> tuple[IntakeRecord, dict[str, bool]]:
    try:
        ds = pydicom.dcmread(str(path), force=False, defer_size="1 MB")
    except Exception as exc:
        record = IntakeRecord(
            dataset_id, digest, path.stat().st_size, IntakeStatus.INVALID,
            (f"DICOM_PARSE_FAILED:{type(exc).__name__}",),
            AcquisitionSupport.UNSUPPORTED_SOP_CLASS.value,
        )
        return record, {}

    file_meta = getattr(ds, "file_meta", None)
    sop_class = _dataset_uid(ds, "SOPClassUID")
    sop_instance = _dataset_uid(ds, "SOPInstanceUID")
    transfer = None if file_meta is None else _dataset_uid(file_meta, "TransferSyntaxUID")
    media_sop = None if file_meta is None else _dataset_uid(file_meta, "MediaStorageSOPClassUID")
    media_instance = None if file_meta is None else _dataset_uid(file_meta, "MediaStorageSOPInstanceUID")
    modality = _dataset_uid(ds, "Modality")
    raw_frame_count = getattr(ds, "NumberOfFrames", None)
    frame_count_invalid = False
    if raw_frame_count is None:
        frame_count = 1
    else:
        try:
            frame_count = int(raw_frame_count)
            frame_count_invalid = frame_count < 1
        except (TypeError, ValueError, OverflowError):
            frame_count = 1
            frame_count_invalid = True
    image_type = tuple(str(v) for v in getattr(ds, "ImageType", ()))
    support = _classify(sop_class or "", modality, frame_count, image_type)
    reasons: list[str] = []
    if frame_count_invalid:
        reasons.append("NUMBER_OF_FRAMES_INVALID")
    if not all((sop_class, sop_instance, transfer, media_sop, media_instance)):
        reasons.append("DICOM_HEADER_INCOMPLETE")
    if (
        (media_sop and sop_class and media_sop != sop_class)
        or (media_instance and sop_instance and media_instance != sop_instance)
    ):
        reasons.append("DICOM_UID_MISMATCH")
    dicom_patient_id = _dataset_uid(ds, "PatientID")
    if expected_source_patient_id is not None:
        if (
            not isinstance(expected_source_patient_id, str)
            or not expected_source_patient_id.strip()
        ):
            raise ValueError("expected_source_patient_id must be a non-empty string when supplied")
        if dicom_patient_id and dicom_patient_id != expected_source_patient_id:
            reasons.append("SOURCE_PATIENT_ID_MISMATCH")
    if not dicom_patient_id and not (
        isinstance(patient_identity_override, str) and patient_identity_override.strip()
    ):
        reasons.append("PATIENT_REFERENCE_MISSING")
    for name in ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"):
        if not _dataset_uid(ds, name):
            reasons.append(f"{name.upper()}_MISSING")
    if support is not AcquisitionSupport.MAMMOGRAPHY_2D:
        reasons.append(support.value)
    if support is AcquisitionSupport.MAMMOGRAPHY_2D and "PixelData" not in ds:
        reasons.append("PIXEL_DATA_MISSING")

    if any(code in reasons for code in (
        "DICOM_HEADER_INCOMPLETE",
        "DICOM_UID_MISMATCH",
        "NUMBER_OF_FRAMES_INVALID",
        "SOURCE_PATIENT_ID_MISMATCH",
    )):
        status = IntakeStatus.INCOMPLETE
    elif support is not AcquisitionSupport.MAMMOGRAPHY_2D:
        status = IntakeStatus.UNSUPPORTED
    elif any(code.endswith("_MISSING") for code in reasons):
        status = IntakeStatus.INCOMPLETE
    elif "PIXEL_DATA_MISSING" in reasons:
        status = IntakeStatus.INCOMPLETE
    else:
        status = IntakeStatus.VALID

    # An explicit source adapter override takes precedence when supplied. This keeps
    # one study-level pseudonym stable if a source inconsistently removes PatientID
    # from only some instances, provided the adapter independently verifies any
    # retained PatientID against its source cross-reference before using the override.
    if patient_identity_override:
        patient_internal = patient_internal_id_from_source_override(
            key,
            dataset_id,
            patient_identity_override,
        )
    else:
        patient_id = dicom_patient_id
        issuer = _dataset_uid(ds, "IssuerOfPatientID") or ""
        patient_internal = (
            _internal_id(key, "patient", f"dicom-patient\x00{issuer}\x00{patient_id}")
            if patient_id else None
        )
    study_internal = _internal_id(key, "study", _dataset_uid(ds, "StudyInstanceUID"))
    series_internal = _internal_id(key, "series", _dataset_uid(ds, "SeriesInstanceUID"))
    instance_internal = _internal_id(key, "instance", _dataset_uid(ds, "SOPInstanceUID"))
    private_tags = any(tag.is_private for tag in ds.keys())
    burned = _dataset_uid(ds, "BurnedInAnnotation")
    phi_names = (
        "PatientName", "PatientID", "IssuerOfPatientID", "PatientBirthDate",
        "PatientAddress", "AccessionNumber", "StudyDate", "StudyTime",
        "ReferringPhysicianName", "PerformingPhysicianName",
    )
    phi = {name: hasattr(ds, name) for name in phi_names}
    if "StudyInstanceUID" in ds:
        phi["StudyInstanceUID"] = True
    if "SeriesInstanceUID" in ds:
        phi["SeriesInstanceUID"] = True
    if "SOPInstanceUID" in ds:
        phi["SOPInstanceUID"] = True

    record = IntakeRecord(
        dataset_id=dataset_id, file_sha256=digest, file_size_bytes=path.stat().st_size,
        status=status, reason_codes=tuple(sorted(set(reasons))),
        acquisition_support=support.value, sop_class_uid=sop_class,
        transfer_syntax_uid=transfer, modality=modality, frame_count=frame_count,
        patient_internal_id=patient_internal, study_internal_id=study_internal,
        series_internal_id=series_internal, instance_internal_id=instance_internal,
        private_tags_present=private_tags, burned_in_annotation=burned,
    )
    return record, phi


def ingest_single_file(
    source_file: str | Path,
    dataset: DatasetRecord,
    identity_key: bytes,
    *,
    patient_identity_override: str | None = None,
    expected_source_patient_id: str | None = None,
) -> IntakeRecord:
    """Run the canonical AIME header/privacy intake on one leased DICOM file.

    The source path is runtime-only. No file path, raw PatientID or source override
    is serialized in the returned IntakeRecord. The caller owns the cache lease
    and must keep it active until all file-backed consumers finish.
    """
    dataset.validate()
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise ValueError("identity_key must contain at least 32 bytes; use a protected secret.")

    candidate = Path(source_file).expanduser()
    if candidate.is_symlink():
        raise ValueError("AIME single-file intake rejects symlink source paths.")
    try:
        if any(parent.is_symlink() for parent in candidate.absolute().parents):
            raise ValueError("AIME single-file intake rejects symlink parent paths.")
        source = candidate.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError("AIME single-file source cannot be resolved.") from exc
    if not source.is_file():
        raise ValueError("AIME single-file source must be a regular file.")

    digest = _sha256_file(source)
    record, _ = _inspect_one(
        source,
        dataset.dataset_id,
        identity_key,
        digest,
        patient_identity_override=patient_identity_override,
        expected_source_patient_id=expected_source_patient_id,
    )
    return record


def ingest_directory(
    input_dir: str | Path,
    dataset: DatasetRecord,
    identity_key: bytes,
    *,
    patient_identity_overrides_by_sha256: Mapping[str, str] | None = None,
) -> DatasetIntakeResult:
    """Scan a dataset tree without persisting paths or raw patient/DICOM identifiers.

    ``patient_identity_overrides_by_sha256`` maps a source-file SHA-256 to an opaque
    source-specific patient token. The caller must validate it against the source schema
    and any retained DICOM PatientID. The value is HMACed in memory and is never written
    to the intake manifest.
    """
    dataset.validate()
    if not identity_key or len(identity_key) < 32:
        raise ValueError("identity_key must contain at least 32 bytes; use a protected secret.")
    root = Path(input_dir).resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    files = sorted(
        (path for path in root.rglob("*") if path.is_file() and not path.is_symlink()),
        key=lambda item: item.relative_to(root).as_posix().casefold(),
    )
    if not files:
        raise ValueError("No regular files were found under the dataset directory.")

    grouped: dict[str, list[Path]] = {}
    for path in files:
        grouped.setdefault(_sha256_file(path), []).append(path)

    overrides = dict(patient_identity_overrides_by_sha256 or {})
    if any(
        not isinstance(digest, str) or len(digest) != 64
        or any(ch not in "0123456789abcdef" for ch in digest)
        or not isinstance(identifier, str) or not identifier.strip()
        for digest, identifier in overrides.items()
    ):
        raise ValueError("Patient identity overrides require SHA-256 keys and non-empty strings.")
    if set(overrides) - set(grouped):
        raise ValueError("Patient identity override references an unknown source file hash.")

    records: list[IntakeRecord] = []
    phi_counts: dict[str, int] = {}
    private_count = 0
    burned_yes = 0
    burned_unknown = 0
    paths_by_sha: dict[str, Path] = {}
    source_digest = hashlib.sha256()

    for digest, occurrences in sorted(grouped.items()):
        path = occurrences[0]
        record, phi = _inspect_one(
            path,
            dataset.dataset_id,
            identity_key,
            digest,
            patient_identity_override=overrides.get(digest),
        )
        record = IntakeRecord(**{
            **asdict(record),
            "status": record.status,
            "duplicate_count": len(occurrences),
        })
        records.append(record)
        paths_by_sha[digest] = path
        source_digest.update(digest.encode("ascii"))
        source_digest.update(str(path.stat().st_size).encode("ascii"))
        for name, present in phi.items():
            if present:
                phi_counts[name] = phi_counts.get(name, 0) + 1
        private_count += int(record.private_tags_present)
        if record.burned_in_annotation == "YES":
            burned_yes += 1
        if record.burned_in_annotation not in ("YES", "NO"):
            burned_unknown += 1

    import datetime
    created = datetime.datetime.now(datetime.timezone.utc).isoformat()
    canonical_entries = [record.to_dict() for record in records]
    hash_payload = {
        "schema_version": "1.0", "dataset_id": dataset.dataset_id,
        "file_count": len(files), "unique_content_count": len(records),
        "entries": canonical_entries, "source_content_sha256": source_digest.hexdigest(),
    }
    manifest_hash = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    manifest = DatasetManifest(
        schema_version="1.0", dataset_id=dataset.dataset_id, created_utc=created,
        file_count=len(files), unique_content_count=len(records),
        entries=tuple(records), source_content_sha256=source_digest.hexdigest(),
        manifest_sha256=manifest_hash,
    )

    valid_count = sum(item.status is IntakeStatus.VALID for item in records)
    incomplete_count = sum(item.status is IntakeStatus.INCOMPLETE for item in records)
    invalid_count = sum(item.status is IntakeStatus.INVALID for item in records)
    unsupported_count = sum(item.status is IntakeStatus.UNSUPPORTED for item in records)
    duplicate_count = sum(max(item.duplicate_count - 1, 0) for item in records)

    license_gate = dataset.academic_research_use_gate
    has_failures = incomplete_count > 0 or invalid_count > 0 or unsupported_count > 0
    if license_gate == "BLOCKED":
        validation_status = QCStatus.ABSTAIN
    elif has_failures or license_gate != "PASS":
        validation_status = QCStatus.REVIEW_REQUIRED
    else:
        validation_status = QCStatus.PASS
    validation = DatasetValidationReport(
        status=validation_status, file_count=len(files), unique_content_count=len(records),
        valid_2d_count=valid_count, incomplete_count=incomplete_count,
        invalid_count=invalid_count, unsupported_count=unsupported_count,
        duplicate_file_count=duplicate_count, license_gate=license_gate,
        admission_status=dataset.admission_status.value,
        commercial_use=dataset.commercial_use.value, academic_use=dataset.academic_use.value,
        manifest_sha256=manifest.manifest_sha256,
    )
    governance = GovernanceReport(
        status=QCStatus.REVIEW_REQUIRED,
        patient_identifiers_pseudonymized=True,
        study_series_instance_uids_pseudonymized=True,
        phi_tag_presence_counts=phi_counts, private_tag_files=private_count,
        burned_in_annotation_yes=burned_yes, burned_in_annotation_unknown=burned_unknown,
        deidentification_verified=False,
        limitations=(
            "Original paths and original patient/DICOM identifiers are not written to the manifest.",
            "Keyed HMAC pseudonyms support linkage but do not establish anonymity.",
            "Private tags are detected but not recursively de-identified.",
            "Burned-in text, overlays, presentation objects and external documents require separate review.",
            "DICOM tag inspection cannot certify pixel-level de-identification.",
            "Dataset license and use restrictions must be verified before research or commercial use.",
        ),
    )
    return DatasetIntakeResult(manifest, governance, validation, paths_by_sha)
