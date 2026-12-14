"""INbreast OsiriX plist/XML annotation metadata audit.

This is a metadata-only adapter. It validates plist/XML structure and polygon
point arrays without rasterizing masks or opening DICOM files. It never treats
the public availability of INbreast as a licence grant.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import plistlib
import re
import tempfile
from typing import Any, Mapping

from oncoprecision.governance.contracts import DatasetRecord

DATASET_ID = "inbreast"
EXPECTED_VERSION = "INBREAST_2012"
SOURCE_DOI = "10.1016/j.acra.2011.09.014"
MAX_XML_BYTES = 32 * 1024 * 1024
KNOWN_FINDING_TYPES = {
    "mass": "MASS",
    "calcification": "CALCIFICATION",
    "calcifications": "CALCIFICATION",
    "cluster": "CLUSTER",
    "asymmetry": "ASYMMETRY",
    "distortion": "ARCHITECTURAL_DISTORTION",
    "architectural distortion": "ARCHITECTURAL_DISTORTION",
    "spiculated region": "SPICULATED_REGION",
    "pectoral muscle": "PECTORAL_MUSCLE",
}
_POINT_RE = re.compile(
    r"^\s*[\(\[]?\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
    r"\s*,\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
    r"\s*[\)\]]?\s*$"
)
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class INbreastAuditError(ValueError):
    """Raised when INbreast XML annotation metadata is malformed or unsafe."""


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return _sha256_bytes(payload)


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise INbreastAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                value,
                stream,
                indent=2,
                sort_keys=True,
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


def _external_path(path: str | Path, *, directory: bool, label: str) -> Path:
    original = Path(path).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise INbreastAuditError(f"{label.upper()}_PATH_SYMLINK_REJECTED")
    try:
        resolved = original.resolve(strict=True)
    except OSError as exc:
        raise INbreastAuditError(f"{label.upper()}_PATH_MISSING") from exc
    try:
        resolved.relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise INbreastAuditError("RESEARCH_DATA_AND_REPORTS_MUST_REMAIN_OUTSIDE_GIT")
    if directory and not resolved.is_dir():
        raise INbreastAuditError(f"{label.upper()}_PATH_NOT_DIRECTORY")
    if not directory and not resolved.is_file():
        raise INbreastAuditError(f"{label.upper()}_PATH_NOT_FILE")
    return resolved


def _validate_dataset_record(path: Path) -> DatasetRecord:
    try:
        record = DatasetRecord.from_dict(
            json.loads(path.read_text(encoding="utf-8"))
        )
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise INbreastAuditError("AIME_DATASET_RECORD_INVALID") from exc
    if record.dataset_id != DATASET_ID:
        raise INbreastAuditError("AIME_DATASET_ID_MISMATCH")
    if record.version not in {EXPECTED_VERSION, "UNKNOWN", "UNPINNED_SOURCE_RELEASE"}:
        raise INbreastAuditError("AIME_SOURCE_VERSION_MISMATCH")
    return record


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return float("-inf") < float(value) < float("inf")
    except (TypeError, ValueError, OverflowError):
        return False


def _point_pair(value: Any) -> tuple[float, float]:
    if isinstance(value, str):
        match = _POINT_RE.fullmatch(value)
        if match is None:
            raise INbreastAuditError("XML_ROI_POINT_FORMAT_INVALID")
        first, second = float(match.group(1)), float(match.group(2))
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        first, second = value
        if not _finite_number(first) or not _finite_number(second):
            raise INbreastAuditError("XML_ROI_POINT_NONFINITE")
        first, second = float(first), float(second)
    else:
        raise INbreastAuditError("XML_ROI_POINT_FORMAT_INVALID")
    if not _finite_number(first) or not _finite_number(second):
        raise INbreastAuditError("XML_ROI_POINT_NONFINITE")
    return first, second


def _normalize_finding(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise INbreastAuditError("XML_ROI_FINDING_NAME_MISSING")
    normalized = " ".join(value.strip().casefold().replace("_", " ").split())
    finding = KNOWN_FINDING_TYPES.get(normalized)
    if finding is None:
        raise INbreastAuditError("XML_ROI_FINDING_TYPE_UNKNOWN")
    return finding


def _load_plist(path: Path) -> dict[str, Any]:
    try:
        stat = path.stat()
        if stat.st_size < 1 or stat.st_size > MAX_XML_BYTES:
            raise INbreastAuditError("XML_FILE_SIZE_OUT_OF_RANGE")
        raw = path.read_bytes()
    except INbreastAuditError:
        raise
    except OSError as exc:
        raise INbreastAuditError("XML_FILE_READ_FAILED") from exc
    if b"<!ENTITY" in raw.upper():
        raise INbreastAuditError("XML_ENTITY_DECLARATION_REJECTED")
    try:
        value = plistlib.loads(raw, fmt=plistlib.FMT_XML)
    except (plistlib.InvalidFileException, ValueError, TypeError) as exc:
        raise INbreastAuditError("OSIRIX_PLIST_XML_INVALID") from exc
    if not isinstance(value, dict):
        raise INbreastAuditError("OSIRIX_PLIST_ROOT_INVALID")
    return value


def _image_records(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = document.get("Images")
    if not isinstance(records, list) or not records:
        raise INbreastAuditError("OSIRIX_IMAGES_ARRAY_MISSING")
    if any(not isinstance(item, dict) for item in records):
        raise INbreastAuditError("OSIRIX_IMAGE_RECORD_INVALID")
    return records


def _audit_image_record(image: Mapping[str, Any]) -> dict[str, Any]:
    declared_count = image.get("NumberOfROIs")
    rois = image.get("ROIs")
    if (
        not isinstance(declared_count, int)
        or isinstance(declared_count, bool)
        or declared_count < 0
    ):
        raise INbreastAuditError("OSIRIX_NUMBER_OF_ROIS_INVALID")
    if not isinstance(rois, list) or declared_count != len(rois):
        raise INbreastAuditError("OSIRIX_ROI_COUNT_MISMATCH")

    counts: Counter[str] = Counter()
    total_points = 0
    roi_records: list[dict[str, Any]] = []
    sop_uid = image.get("SOPInstanceUID")
    if sop_uid is not None and (
        not isinstance(sop_uid, str) or not sop_uid.strip()
    ):
        raise INbreastAuditError("OSIRIX_SOP_INSTANCE_UID_INVALID")

    for roi_index, roi in enumerate(rois):
        if not isinstance(roi, dict):
            raise INbreastAuditError("OSIRIX_ROI_RECORD_INVALID")
        finding = _normalize_finding(roi.get("Name"))
        points = roi.get("Point_px")
        declared_points = roi.get("NumberOfPoints")
        if (
            not isinstance(points, list)
            or not isinstance(declared_points, int)
            or isinstance(declared_points, bool)
            or declared_points != len(points)
        ):
            raise INbreastAuditError("OSIRIX_ROI_POINT_COUNT_MISMATCH")
        parsed = [_point_pair(point) for point in points]
        if len(parsed) < 3:
            raise INbreastAuditError("OSIRIX_ROI_POLYGON_HAS_FEWER_THAN_THREE_POINTS")
        area = roi.get("Area")
        if area is not None and (
            not _finite_number(area) or float(area) < 0
        ):
            raise INbreastAuditError("OSIRIX_ROI_AREA_INVALID")

        # The published format describes coordinates as Point_px, but the
        # source orientation/order must be checked against DICOM Image
        # Orientation/Pixel Spacing before any rasterization. Do not use Center:
        # published parsers report it can be zero-filled.
        counts[finding] += 1
        total_points += len(parsed)
        roi_records.append({
            "roi_index": roi.get("ROIID", roi_index + 1),
            "finding_type": finding,
            "point_count": len(parsed),
            "point_array_sha256": _canonical_sha256(parsed),
            "area_candidate": (
                float(area) if area is not None and _finite_number(area) else None
            ),
            "center_used": False,
            "mask_rasterized": False,
        })

    return {
        "image_sop_instance_uid_sha256": (
            _sha256_bytes(sop_uid.strip().encode("utf-8"))
            if isinstance(sop_uid, str)
            else None
        ),
        "number_of_rois": declared_count,
        "roi_counts_by_type": dict(sorted(counts.items())),
        "total_contour_points": total_points,
        "rois": roi_records,
    }


def audit_inbreast_xml_metadata(
    *,
    data_root: str | Path,
    xml_directory: str | Path,
    dataset_record_path: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    """Audit OsiriX XML/Plist annotation structure without opening DICOM or rasterizing masks."""
    root = _external_path(data_root, directory=True, label="DATA_ROOT")
    xml_root = _external_path(xml_directory, directory=True, label="XML_DIRECTORY")
    record_path = _external_path(dataset_record_path, directory=False, label="AIME_RECORD")
    output = Path(output_dir).expanduser().absolute()
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise INbreastAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    try:
        output.resolve().relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        raise INbreastAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(root)
    except ValueError:
        pass
    else:
        raise INbreastAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_SOURCE_DATA")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise INbreastAuditError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")
    try:
        xml_root.relative_to(root)
    except ValueError as exc:
        raise INbreastAuditError("XML_DIRECTORY_MUST_BE_INSIDE_DATA_ROOT") from exc

    record = _validate_dataset_record(record_path)
    xml_files = sorted(
        path for path in xml_root.iterdir()
        if path.is_file() and path.suffix.casefold() == ".xml"
    )
    if not xml_files:
        raise INbreastAuditError("NO_OSIRIX_XML_FILES_FOUND")

    file_reports: list[dict[str, Any]] = []
    all_roi_counts: Counter[str] = Counter()
    total_images = 0
    total_rois = 0
    total_points = 0
    sop_uid_hashes: set[str] = set()
    duplicate_sop_uid_count = 0
    for path in xml_files:
        if path.is_symlink():
            raise INbreastAuditError("XML_FILE_SYMLINK_REJECTED")
        document = _load_plist(path)
        image_records = _image_records(document)
        per_file_images = []
        for image_record in image_records:
            report = _audit_image_record(image_record)
            total_images += 1
            total_rois += report["number_of_rois"]
            total_points += report["total_contour_points"]
            all_roi_counts.update(report["roi_counts_by_type"])
            sop_hash = report["image_sop_instance_uid_sha256"]
            if sop_hash is not None:
                if sop_hash in sop_uid_hashes:
                    duplicate_sop_uid_count += 1
                sop_uid_hashes.add(sop_hash)
            per_file_images.append(report)

        file_reports.append({
            "xml_filename_sha256": _sha256_bytes(path.name.encode("utf-8")),
            "xml_filename_stem_sha256": _sha256_bytes(path.stem.encode("utf-8")),
            "xml_sha256": _sha256_file(path),
            "image_record_count": len(image_records),
            "images": per_file_images,
        })

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_version": record.version,
        "source_identifier": SOURCE_DOI,
        "source_reference": "https://pubmed.ncbi.nlm.nih.gov/22078258/",
        "source_domain": "NATIVE_2D_FFDM",
        "status": "OSIRIX_XML_METADATA_AUDIT_COMPLETE",
        "adapter_status": "IMPLEMENTED_METADATA_AUDIT_ONLY",
        "aime_admission_status": record.admission_status.value,
        "academic_research_use_gate": record.academic_research_use_gate,
        "license_id": record.license_id,
        "license_reference_present": bool(record.license_reference),
        "training_eligible": False,
        "xml_file_count": len(file_reports),
        "image_record_count": total_images,
        "roi_count": total_rois,
        "roi_counts_by_type": dict(sorted(all_roi_counts.items())),
        "contour_point_count": total_points,
        "xml_sop_instance_uid_present_count": len(sop_uid_hashes),
        "duplicate_sop_instance_uid_hash_count": duplicate_sop_uid_count,
        "source_patient_linkage_status": "NOT_VERIFIED",
        "xml_to_dicom_mapping_status": "NOT_VERIFIED",
        "coordinate_semantics_status": "NOT_VERIFIED",
        "mask_rasterization_status": "NOT_PERFORMED",
        "dicom_bytes_opened": False,
        "mask_bytes_written": False,
        "raw_patient_or_dicom_identifiers_persisted": False,
        "center_field_used": False,
        "files": file_reports,
        "blockers": [
            "No dataset-specific written licence or reuse/redistribution terms have been evidenced; public availability is not treated as permission.",
            "AIME dataset admission is not ACCEPTED unless the local rights, authorization, privacy and permitted-use evidence passes.",
            "XML-to-DICOM SOPInstanceUID/file mapping has not been cross-checked against source DICOM headers.",
            "Patient-level longitudinal/follow-up grouping has not been verified; image IDs and SOPInstanceUIDs are not patient IDs.",
            "Point_px coordinate ordering, axis direction, origin, orientation, edge convention and pixel grid are not verified against DICOM geometry.",
            "XML Center is not used as a geometry reference; source literature and parsers document it can be zero-filled.",
            "No ROI has been rasterized, and source negatives/unknowns are not established by an absent XML polygon.",
            "Pathology linkage from the source literature is not promoted to per-lesion histopathology ground truth without exact image-lesion-specimen correspondence.",
        ],
        "limitations": [
            "This adapter parses XML/Plist metadata only; it does not open DICOM or write a mask.",
            "Metadata counts are not a cohort-admission decision or a task performance result.",
            "The source contains multiple ROI finding types, including pectoral muscle only in MLO; each target needs its own mask protocol and view scope.",
            "Mass/calcification/cluster/spiculated/asymmetry/distortion/pectoral polygons must not be pooled into one semantic mask class.",
        ],
        "created_utc": datetime.now(timezone.utc).isoformat(),
    }
    report["audit_sha256"] = _canonical_sha256(report)
    output.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(output / "inbreast_xml_metadata_audit.json", report)
    return report
