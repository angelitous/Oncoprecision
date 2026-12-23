"""Mammo-MX source audit for the BCQE breast-density pathway.

This adapter composes existing dataset governance, keyed AIME patient pseudonyms,
and the strict 2D DICOM reader. It does not replace those subsystems.
"""
from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import os

import numpy as np
import pydicom

from oncoprecision.dicom.reader import AcquisitionSupport, DicomReadError, read_dicom
from oncoprecision.governance.contracts import DatasetRecord, UsagePermission
from oncoprecision.intake.engine import IntakeStatus, ingest_directory

RECORD_ID = 17740027
RECORD_DOI = "10.5281/zenodo.17740027"
EXPECTED_VERSION = "1.0.0"
EXPECTED_LICENSE = "cc-by-4.0"
EXPECTED_SOURCE_MD5 = {
    "B0.zip": "ab939d1fd5151d5962f933d61046a9ab",
    "B1.zip": "5c2ae315be42821d7eb0dd3bd35afa6b",
    "B2_Part_I_of_VII.zip": "eaca14492caea6ec6018918bce3f839a",
    "B2_Part_II_of_VII.zip": "df93d75854d37b2ff3842bca54023a70",
    "B2_Part_III_of_VII.zip": "1b67340453578960fb7ba4a8b4b98384",
    "B2_Part_IV_of_VII.zip": "dfeb8cd302b7fb5d7ecf032a914b73e8",
    "B2_Part_V_of_VII.zip": "78d86860acf7b49f228736d43e7c8b13",
    "B2_Part_VI_of_VII.zip": "d8fe085de134e54e4a71044cc59c8851",
    "B2_Part_VII_of_VII.zip": "54b47dd2dcfdda358609f4ae61d9a5f7",
    "B3.zip": "38bf96c5e77ef58dced7fa8a5656d234",
    "B4.zip": "aa6815f7af9b3bd7363fe3afc890a5e8",
    "B5.zip": "42f60e1dbced3f6228b0bc853c2aaf32",
    "B6.zip": "2a86030c08556fecb0bbae721803a3a8",
    "Metadata.csv": "aad9a12b988a684df831ec1338ed616f",
}
DATASET_ID = "mammo-mx-17740027"
DENSITY_LABELS = {"D1": "A", "D2": "B", "D3": "C", "D4": "D"}
DENSITY_INDEX = {code: index for index, code in enumerate(("D1", "D2", "D3", "D4"))}
COHORT_ARCHIVES = {
    "B0.zip", "B1.zip",
    "B2_Part_I_of_VII.zip", "B2_Part_II_of_VII.zip",
    "B2_Part_III_of_VII.zip", "B2_Part_IV_of_VII.zip",
    "B2_Part_V_of_VII.zip", "B2_Part_VI_of_VII.zip",
    "B2_Part_VII_of_VII.zip", "B3.zip", "B4.zip", "B5.zip", "B6.zip",
}
REQUIRED_COLUMNS = {
    "ImageID", "Laterality", "View", "BIRADS", "Breast Density",
    "Patient Age", "Rows", "Columns",
}
_IMAGE_ID_RE = re.compile(
    r"^(?P<patient>\d{6})_(?P<laterality>[RL])_(?P<view>CC|MLO)_"
    r"(?P<birads>B[0-6])_(?P<density>D[1-4])$"
)


class MammoMXAuditError(ValueError):
    """Raised when source identity, row linkage, DICOM or labels are invalid."""


_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _require_external_path(path: Path) -> None:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(_PROJECT_ROOT)
    except ValueError:
        return
    raise MammoMXAuditError("RESEARCH_DATA_AND_MANIFESTS_MUST_REMAIN_OUTSIDE_GIT")


@dataclass(frozen=True)
class MammoMXAudit:
    schema_version: str
    dataset_id: str
    record_id: int
    doi: str
    source_version: str
    license_id: str
    admission_status: str
    status: str
    training_eligible: bool
    pilot_only: bool
    full_cohort_archive_coverage: bool
    acquired_image_count: int
    matched_image_count: int
    decoded_image_count: int
    patient_count: int
    class_image_counts: dict[str, int]
    class_patient_counts: dict[str, int]
    birads_image_counts: dict[str, int]
    view_counts: dict[str, int]
    laterality_counts: dict[str, int]
    transfer_syntax_counts: dict[str, int]
    manufacturer_counts: dict[str, int]
    manifest_sha256: str
    created_utc: str
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _strict_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise MammoMXAuditError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (OSError, json.JSONDecodeError) as exc:
        raise MammoMXAuditError("JSON_DOCUMENT_INVALID") from exc
    if not isinstance(value, dict):
        raise MammoMXAuditError("JSON_ROOT_NOT_OBJECT")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _md5(path: Path) -> str:
    # Legacy MD5 is used only to compare Zenodo's published checksum; local integrity
    # is additionally verified using SHA-256.
    digest = hashlib.md5(usedforsecurity=False)  # nosec B324
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    _require_external_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise MammoMXAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    temporary = path.with_name(path.name + ".part")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def mammo_mx_dataset_record_template() -> DatasetRecord:
    """A source-backed record which stays REQUIRES_REVIEW until local evidence is supplied."""
    return DatasetRecord(
        dataset_id=DATASET_ID,
        name="Mammo-MX",
        source="Zenodo record 17740027",
        version="UNKNOWN",
        license_id=EXPECTED_LICENSE,
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="2D digital mammography (DICOM MG)",
        cohort_description=(
            "Dataset paper describes 3,368 patients and 13,659 mammography examinations; "
            "cohort composition must be rechecked against the acquired version."
        ),
        annotation_schema="Radiologist BI-RADS B0-B6 and density categories D1-D4 (A-D)",
        documentation_reference="https://zenodo.org/records/17740027",
        academic_use=UsagePermission.ALLOWED,
        commercial_use=UsagePermission.UNKNOWN,
        rights_holder="UNKNOWN",
        permitted_use_scope="UNKNOWN",
        redistribution_conditions="UNKNOWN",
        research_restrictions="UNKNOWN",
        notes=(
            "The source paper reports its own ethics registration and informed-consent waiver. "
            "That approval does not automatically authorize a separate local research project. "
            "This template deliberately leaves validation, local authorization, ethics and "
            "de-identification evidence unresolved."
        ),
    )


def write_dataset_record_template(path: str | Path) -> Path:
    target = Path(path).expanduser().absolute()
    _atomic_json(target, mammo_mx_dataset_record_template().to_dict())
    return target


def load_dataset_record(path: str | Path) -> DatasetRecord:
    record = DatasetRecord.from_dict(_strict_json(Path(path)))
    if record.dataset_id != DATASET_ID:
        raise MammoMXAuditError("DATASET_RECORD_ID_MISMATCH")
    return record


def _parse_image_id(value: Any) -> dict[str, str]:
    image_id = str(value or "").strip()
    if len(image_id) > 180 or "/" in image_id or "\\" in image_id:
        raise MammoMXAuditError("IMAGE_ID_INVALID")
    if Path(image_id).suffix.lower() in {".dcm", ".dicom", ".ima"}:
        image_id = Path(image_id).stem
    match = _IMAGE_ID_RE.fullmatch(image_id)
    if not match:
        raise MammoMXAuditError("IMAGE_ID_FORMAT_UNRECOGNIZED")
    return match.groupdict()


def _parse_metadata_stream(stream: Any) -> list[dict[str, Any]]:
    """Parse source metadata through the canonical Mammo-MX schema checks."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    reader = csv.DictReader(stream)
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
    if missing:
        raise MammoMXAuditError("METADATA_REQUIRED_COLUMNS_MISSING")
    for row in reader:
        parts = _parse_image_id(row.get("ImageID"))
        canonical_image_id = (
            f"{parts['patient']}_{parts['laterality']}_{parts['view']}_"
            f"{parts['birads']}_{parts['density']}"
        )
        if canonical_image_id in seen:
            raise MammoMXAuditError("METADATA_DUPLICATE_IMAGE_ID")
        seen.add(canonical_image_id)
        density = str(row.get("Breast Density") or "").strip().upper()
        birads = str(row.get("BIRADS") or "").strip().upper()
        laterality = str(row.get("Laterality") or "").strip().upper()
        view = str(row.get("View") or "").strip().upper()
        if density not in DENSITY_LABELS or birads not in {f"B{i}" for i in range(7)}:
            raise MammoMXAuditError("ANNOTATION_LABEL_OUT_OF_SCHEMA")
        if laterality not in {"L", "R"} or view not in {"CC", "MLO"}:
            raise MammoMXAuditError("LATERALITY_OR_VIEW_OUT_OF_SCHEMA")
        if (parts["density"], parts["birads"], parts["laterality"], parts["view"]) != (
            density, birads, laterality, view
        ):
            raise MammoMXAuditError("FILENAME_METADATA_LABEL_MISMATCH")
        try:
            age = int(float(row["Patient Age"]))
            height, width = int(row["Rows"]), int(row["Columns"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise MammoMXAuditError("METADATA_NUMERIC_FIELD_INVALID") from exc
        if not 18 <= age <= 110 or height <= 0 or width <= 0:
            raise MammoMXAuditError("METADATA_RANGE_CHECK_FAILED")
        rows.append({
            **parts,
            "density_code": density,
            "density_label": DENSITY_LABELS[density],
            "density_index": DENSITY_INDEX[density],
            "birads": birads,
            "laterality": laterality,
            "view": view,
            "rows": height,
            "columns": width,
        })
    if not rows:
        raise MammoMXAuditError("METADATA_EMPTY")
    return rows


def _load_metadata(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return _parse_metadata_stream(stream)


def parse_mammo_mx_metadata_csv_bytes(payload: bytes) -> list[dict[str, Any]]:
    """Parse verified Metadata.csv bytes without persisting source patient tokens."""
    if not isinstance(payload, bytes) or not payload:
        raise MammoMXAuditError("METADATA_BYTES_INVALID")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MammoMXAuditError("METADATA_ENCODING_INVALID") from exc
    return _parse_metadata_stream(io.StringIO(text, newline=""))

def _verify_acquisition_manifest(root: Path) -> dict[str, Any]:
    manifest = _strict_json(root / "mammo_mx_acquisition_manifest.json")
    if (
        manifest.get("record_id") != RECORD_ID
        or manifest.get("doi") != RECORD_DOI
        or manifest.get("version") != EXPECTED_VERSION
        or manifest.get("license") != EXPECTED_LICENSE
        or manifest.get("data_stored_in_git") is not False
    ):
        raise MammoMXAuditError("ACQUISITION_MANIFEST_SOURCE_IDENTITY_INVALID")

    downloaded = manifest.get("files")
    scope = manifest.get("scope")
    if (
        not isinstance(downloaded, list)
        or not isinstance(scope, list)
        or len(scope) != len(set(scope))
    ):
        raise MammoMXAuditError("ACQUISITION_FILE_INVENTORY_INVALID")
    by_name = {
        item.get("filename"): item
        for item in downloaded
        if isinstance(item, dict) and isinstance(item.get("filename"), str)
    }
    if len(by_name) != len(downloaded) or set(scope) != set(by_name):
        raise MammoMXAuditError("ACQUISITION_SCOPE_INVENTORY_MISMATCH")
    if "Metadata.csv" not in by_name or set(by_name) - set(EXPECTED_SOURCE_MD5):
        raise MammoMXAuditError("ACQUISITION_FILE_CATALOGUE_INVALID")

    for name, item in by_name.items():
        expected_md5 = EXPECTED_SOURCE_MD5[name]
        path = root / name
        if (
            not path.is_file()
            or path.is_symlink()
            or item.get("md5") != expected_md5
            or _md5(path) != expected_md5
            or _sha256(path) != item.get("sha256")
            or path.stat().st_size != item.get("size_bytes")
        ):
            raise MammoMXAuditError("ACQUISITION_SOURCE_FILE_HASH_MISMATCH")
    return manifest


def _file_inventory(dicom_root: Path) -> dict[str, Path]:
    if not dicom_root.is_dir() or dicom_root.is_symlink():
        raise MammoMXAuditError("DICOM_ROOT_INVALID")
    result: dict[str, Path] = {}
    for path in sorted(dicom_root.rglob("*")):
        if path.is_symlink():
            raise MammoMXAuditError("DICOM_TREE_SYMLINK_REJECTED")
        if not path.is_file():
            continue
        image_id = path.stem
        if not _IMAGE_ID_RE.fullmatch(image_id) or image_id in result:
            raise MammoMXAuditError("DICOM_FILENAME_SCHEMA_OR_COLLISION")
        result[image_id] = path
    return result


def audit_mammo_mx(
    *,
    data_root: str | Path,
    dataset_record_path: str | Path,
    identity_key: bytes,
) -> dict[str, Any]:
    """Reconcile CSV, source archives, DICOM headers, decoded pixels and HMAC patient links."""
    root = Path(data_root).expanduser().resolve(strict=True)
    _require_external_path(root)
    if not identity_key or len(identity_key) < 32:
        raise MammoMXAuditError("IDENTITY_KEY_TOO_SHORT")
    record = load_dataset_record(dataset_record_path)
    acquisition = _verify_acquisition_manifest(root)
    rows = _load_metadata(root / "Metadata.csv")
    files = _file_inventory(root / "dicom")
    metadata_by_id = {f"{row['patient']}_{row['laterality']}_{row['view']}_{row['birads']}_{row['density_code']}": row for row in rows}
    acquisition_scope = set(acquisition.get("scope", []))
    full_coverage = COHORT_ARCHIVES.issubset(acquisition_scope)
    if not set(files).issubset(metadata_by_id):
        raise MammoMXAuditError("DICOM_IMAGE_WITHOUT_METADATA_ROW")
    if full_coverage and set(files) != set(metadata_by_id):
        raise MammoMXAuditError("FULL_COHORT_METADATA_DICOM_RECONCILIATION_FAILED")

    if record.admission_status.value == "ACCEPTED" and record.version != str(acquisition.get("version")):
        raise MammoMXAuditError("DATASET_RECORD_VERSION_MISMATCH")

    if record.admission_status.value != "ACCEPTED":
        report = {
            "schema_version": "1.0",
            "dataset_id": DATASET_ID,
            "admission_status": record.admission_status.value,
            "status": "ADMISSION_REQUIRES_REVIEW",
            "training_eligible": False,
            "metadata_row_count": len(rows),
            "dicom_file_count": len(files),
            "required_next_action": (
                "Complete and independently verify the dataset record's local rights, "
                "authorization, ethics/consent and pixel-level de-identification evidence."
            ),
        }
        _atomic_json(root / "bcqe_density_audit_report.json", report)
        return report

    image_identity_tokens = {
        _sha256(path): metadata_by_id[image_id]["patient"]
        for image_id, path in files.items()
    }
    intake = ingest_directory(
        root / "dicom",
        record,
        identity_key,
        patient_identity_overrides_by_sha256=image_identity_tokens,
    )
    if intake.validation.admission_status != "ACCEPTED":
        raise MammoMXAuditError("AIME_DATASET_ADMISSION_NOT_ACCEPTED")
    intake_by_sha = {item.file_sha256: item for item in intake.manifest.entries}
    if any(item.duplicate_count > 1 for item in intake.manifest.entries):
        raise MammoMXAuditError("EXACT_CONTENT_DUPLICATES_REQUIRE_ADJUDICATION")

    entries: list[dict[str, Any]] = []
    patient_sets = {code: set() for code in DENSITY_LABELS}
    class_images = {code: 0 for code in DENSITY_LABELS}
    birads_counts = {f"B{i}": 0 for i in range(7)}
    view_counts = {"CC": 0, "MLO": 0}
    laterality_counts = {"L": 0, "R": 0}
    transfer_counts: dict[str, int] = {}
    manufacturer_counts: dict[str, int] = {}
    patient_ids: set[str] = set()

    for image_id, path in files.items():
        metadata = metadata_by_id[image_id]
        digest = _sha256(path)
        intake_record = intake_by_sha.get(digest)
        if intake_record is None or intake_record.status is not IntakeStatus.VALID:
            raise MammoMXAuditError("AIME_DICOM_INTAKE_NOT_VALID")
        if not intake_record.patient_internal_id:
            raise MammoMXAuditError("PATIENT_PSEUDONYM_MISSING")
        if intake_record.burned_in_annotation == "YES":
            raise MammoMXAuditError("BURNED_IN_ANNOTATION_YES_REQUIRES_REVIEW")

        # Verify that the filename's patient token is the original DICOM PatientID;
        # the raw value exists only in memory and is never emitted.
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=False)
        source_patient_id = str(getattr(ds, "PatientID", "") or "").strip()
        if source_patient_id and source_patient_id != metadata["patient"]:
            raise MammoMXAuditError("FILENAME_DICOM_PATIENT_LINKAGE_MISMATCH")

        try:
            image = read_dicom(path)
        except (DicomReadError, OSError, ValueError, RuntimeError) as exc:
            raise MammoMXAuditError(f"PIXEL_DECODE_FAILED:{type(exc).__name__}") from exc
        pixels = image.pixels
        if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
            raise MammoMXAuditError("UNSUPPORTED_DICOM_ACQUISITION")
        if pixels.ndim != 2 or image.metadata.number_of_frames != 1 or pixels.size == 0:
            raise MammoMXAuditError("PIXEL_MATRIX_NOT_SINGLE_FRAME_2D")
        if pixels.dtype.kind not in {"u", "i", "f"} or not np.isfinite(pixels).all():
            raise MammoMXAuditError("PIXEL_MATRIX_NOT_FINITE_NUMERIC")
        if image.metadata.burned_in_annotation == "YES":
            raise MammoMXAuditError("BURNED_IN_ANNOTATION_YES_REQUIRES_REVIEW")
        if image.metadata.laterality and image.metadata.laterality.upper() != metadata["laterality"]:
            raise MammoMXAuditError("DICOM_CSV_LATERALITY_MISMATCH")
        if image.metadata.view_position and image.metadata.view_position.upper() != metadata["view"]:
            raise MammoMXAuditError("DICOM_CSV_VIEW_MISMATCH")
        if (image.metadata.rows, image.metadata.columns) != (
            metadata["rows"], metadata["columns"]
        ):
            raise MammoMXAuditError("DICOM_CSV_MATRIX_DIMENSION_MISMATCH")

        pid = intake_record.patient_internal_id
        patient_ids.add(pid)
        density = metadata["density_code"]
        class_images[density] += 1
        patient_sets[density].add(pid)
        birads_counts[metadata["birads"]] += 1
        view_counts[metadata["view"]] += 1
        laterality_counts[metadata["laterality"]] += 1
        transfer = image.metadata.transfer_syntax_uid or "UNKNOWN"
        transfer_counts[transfer] = transfer_counts.get(transfer, 0) + 1
        manufacturer = image.metadata.manufacturer or "UNKNOWN"
        manufacturer_counts[manufacturer] = manufacturer_counts.get(manufacturer, 0) + 1
        pixel_hash = hashlib.sha256(
            np.ascontiguousarray(pixels).tobytes(order="C")
        ).hexdigest()
        entries.append({
            "image_sha256": digest,
            "pixel_sha256": pixel_hash,
            "patient_internal_id": pid,
            "patient_identity_source": "IMAGE_ID_PATIENT_TOKEN_HMAC",
            "density_code": density,
            "density_label": metadata["density_label"],
            "density_index": metadata["density_index"],
            "birads_code": metadata["birads"],
            "laterality": metadata["laterality"],
            "view": metadata["view"],
            "rows": image.metadata.rows,
            "columns": image.metadata.columns,
            "pixel_dtype": str(pixels.dtype),
            "transfer_syntax_uid": transfer,
            "photometric_interpretation": image.metadata.photometric_interpretation,
            "sop_class_uid": image.metadata.sop_class_uid,
            "manufacturer": manufacturer,
            "burned_in_annotation": image.metadata.burned_in_annotation or "UNKNOWN",
        })

    entries.sort(key=lambda item: item["image_sha256"])
    selected = acquisition_scope
    class_patient_counts = {code: len(patient_sets[code]) for code in DENSITY_LABELS}
    class_complete = all(class_images[code] > 0 and class_patient_counts[code] >= 3 for code in DENSITY_LABELS)
    # Full archive coverage is mandatory before this pathway may create a research split.
    canonical = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "source_version": acquisition.get("version"),
        "license_id": EXPECTED_LICENSE,
        "acquisition_manifest_sha256": _sha256(root / "mammo_mx_acquisition_manifest.json"),
        "metadata_sha256": _sha256(root / "Metadata.csv"),
        "intake_manifest_sha256": intake.manifest.manifest_sha256,
        "admission_status": record.admission_status.value,
        "selected_cohort_archives": sorted(selected),
        "full_cohort_archive_coverage": full_coverage,
        "entries": entries,
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    canonical["manifest_sha256"] = digest
    _atomic_json(root / "bcqe_density_dataset_manifest.json", canonical)

    training_eligible = full_coverage and class_complete and record.admission_status.value == "ACCEPTED"
    report = MammoMXAudit(
        schema_version="1.0",
        dataset_id=DATASET_ID,
        record_id=RECORD_ID,
        doi=RECORD_DOI,
        source_version=str(acquisition.get("version")),
        license_id=EXPECTED_LICENSE,
        admission_status=record.admission_status.value,
        status="AUDITED" if training_eligible else (
            "PILOT_ONLY" if not full_coverage else "CLASS_COVERAGE_INCOMPLETE"
        ),
        training_eligible=training_eligible,
        pilot_only=not full_coverage,
        full_cohort_archive_coverage=full_coverage,
        acquired_image_count=len(rows),
        matched_image_count=len(entries),
        decoded_image_count=len(entries),
        patient_count=len(patient_ids),
        class_image_counts=class_images,
        class_patient_counts=class_patient_counts,
        birads_image_counts=birads_counts,
        view_counts=view_counts,
        laterality_counts=laterality_counts,
        transfer_syntax_counts=transfer_counts,
        manufacturer_counts=manufacturer_counts,
        manifest_sha256=digest,
        created_utc=datetime.now(timezone.utc).isoformat(),
        limitations=(
            "Density categories A-D are ordinal radiologist labels, not pixel-level tissue masks.",
            "A patient with bilateral images remains in one split; image count is not sample size.",
            "CC BY 4.0 does not replace local institutional, privacy or ethics review.",
            "A B0-only or partial acquisition is not eligible for a four-class training cohort.",
            "The model is research-only; no clinical use or diagnostic performance claim is permitted.",
        ),
    )
    _atomic_json(root / "bcqe_density_audit_report.json", report.to_dict())
    return report.to_dict()
