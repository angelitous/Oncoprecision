"""Conservative VinDr-Mammo spatial-annotation audit adapter.

This adapter audits reader boxes and train/test source metadata. It is not a
detector trainer and it does not claim patient-level grouping: the public
annotation schema exposes study/exam identifiers, not a verified longitudinal
patient identifier. Unannotated BI-RADS 2 cases remain UNKNOWN.
"""
from __future__ import annotations

import csv
from datetime import date
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any

import pydicom

from oncoprecision.governance.contracts import DatasetRecord

DATASET_ID = "vindr-mammo"
DATASET_VERSION = "1.0.0"
DATASET_DOI = "10.13026/br2v-7517"
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
BIRADS_RE = re.compile(r"(?:BI[\s-]*RADS[\s-]*)?([1-5])", re.IGNORECASE)
REQUIRED_BREAST_COLUMNS = {
    "image_id",
    "study_id",
    "series_id",
    "laterality",
    "view_position",
    "height",
    "width",
    "breast_birads",
    "breast_density",
    "split",
}
REQUIRED_FINDING_COLUMNS = {
    "image_id",
    "study_id",
    "series_id",
    "laterality",
    "height",
    "width",
    "breast_birads",
    "breast_density",
    "finding_categories",
    "finding_birads",
    "xmin",
    "ymin",
    "xmax",
    "ymax",
    "split",
}
ATTESTATION_FIELDS = {
    "schema_version",
    "dataset_id",
    "dataset_version",
    "access_verified",
    "dua_version",
    "dua_evidence_reference",
    "credential_evidence_reference",
    "verified_on",
    "verified_by_role",
}


class VinDrMammoAuditError(ValueError):
    """Raised when source access, annotation, DICOM or linkage semantics fail."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _strict_json(path: Path, code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise VinDrMammoAuditError("JSON_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                VinDrMammoAuditError("JSON_NONFINITE_VALUE")
            ),
        )
    except VinDrMammoAuditError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise VinDrMammoAuditError(code) from exc
    if not isinstance(value, dict):
        raise VinDrMammoAuditError(code)
    return value


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise VinDrMammoAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _safe_identifier(value: Any, field: str) -> str:
    text = str(value or "").strip().lower()
    if not IMAGE_ID_RE.fullmatch(text):
        raise VinDrMammoAuditError(f"{field.upper()}_INVALID")
    return text


def _number(value: Any, field: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise VinDrMammoAuditError(f"{field.upper()}_INVALID") from exc
    if not math.isfinite(result):
        raise VinDrMammoAuditError(f"{field.upper()}_NONFINITE")
    return result


def _integer(value: Any, field: str) -> int:
    numeric = _number(value, field)
    if not numeric.is_integer():
        raise VinDrMammoAuditError(f"{field.upper()}_NOT_INTEGER")
    return int(numeric)


def _birads(value: Any) -> str:
    match = BIRADS_RE.search(str(value or "").strip())
    if not match:
        return "UNKNOWN"
    return match.group(1)


def _load_training_csv(
    path: Path,
    required: set[str],
    label: str,
) -> tuple[list[dict[str, str]], int]:
    """Retain training rows only; test fields are not interpreted or persisted."""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)):
                raise VinDrMammoAuditError(f"{label.upper()}_DUPLICATE_COLUMNS")
            if "view_position" in required and "view_position" not in fields:
                if "view_positition" in fields:
                    reader.fieldnames = [
                        "view_position" if name == "view_positition" else name
                        for name in fields
                    ]
                    fields = reader.fieldnames
            if not required.issubset(set(fields)):
                missing = sorted(required - set(fields))
                raise VinDrMammoAuditError(
                    f"{label.upper()}_MISSING_COLUMNS:{','.join(missing)}"
                )
            if "split" not in fields:
                raise VinDrMammoAuditError(f"{label.upper()}_SPLIT_COLUMN_MISSING")
            training_rows: list[dict[str, str]] = []
            test_row_count = 0
            for raw in reader:
                # Decide release state first. Do not copy/inspect the remaining
                # test annotation fields while the confirmatory protocol is DRAFT.
                split = str(raw.get("split") or "").strip().lower()
                if split == "test":
                    test_row_count += 1
                    continue
                if split != "training":
                    raise VinDrMammoAuditError(f"{label.upper()}_SPLIT_VALUE_INVALID")
                if None in raw:
                    raise VinDrMammoAuditError(f"{label.upper()}_ROW_HAS_EXTRA_FIELDS")
                training_rows.append({
                    str(key): str(value or "").strip()
                    for key, value in raw.items()
                })
            return training_rows, test_row_count
    except VinDrMammoAuditError:
        raise
    except OSError as exc:
        raise VinDrMammoAuditError(f"{label.upper()}_UNREADABLE") from exc


def _validate_dua_attestation(path: Path) -> dict[str, Any]:
    payload = _strict_json(path, "DUA_ATTESTATION_UNREADABLE_OR_INVALID")
    if set(payload) != ATTESTATION_FIELDS:
        raise VinDrMammoAuditError("DUA_ATTESTATION_SCHEMA_INVALID")
    if (
        payload.get("schema_version") != "1.0"
        or payload.get("dataset_id") != DATASET_ID
        or payload.get("dataset_version") != DATASET_VERSION
        or payload.get("access_verified") is not True
        or payload.get("dua_version") != "1.5.0"
    ):
        raise VinDrMammoAuditError("CREDENTIALLED_ACCESS_OR_DUA_NOT_VERIFIED")
    for key in (
        "dua_evidence_reference",
        "credential_evidence_reference",
        "verified_by_role",
    ):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise VinDrMammoAuditError("DUA_ATTESTATION_EVIDENCE_MISSING")
    try:
        date.fromisoformat(payload["verified_on"])
    except (TypeError, ValueError) as exc:
        raise VinDrMammoAuditError("DUA_ATTESTATION_DATE_INVALID") from exc
    return payload


def _validate_dataset_record(path: Path) -> DatasetRecord:
    try:
        record = DatasetRecord.from_dict(_strict_json(path, "DATASET_RECORD_INVALID"))
    except VinDrMammoAuditError:
        raise
    except (TypeError, ValueError) as exc:
        raise VinDrMammoAuditError("DATASET_RECORD_INVALID") from exc
    if record.dataset_id != DATASET_ID:
        raise VinDrMammoAuditError("DATASET_RECORD_ID_MISMATCH")
    if record.version != DATASET_VERSION:
        raise VinDrMammoAuditError("DATASET_RECORD_VERSION_MISMATCH")
    if record.admission_status.value != "ACCEPTED":
        raise VinDrMammoAuditError("AIME_DATASET_ADMISSION_NOT_ACCEPTED")
    return record


def _study_hmac(identity_key: bytes, study_id: str) -> str:
    message = f"study\x00{study_id}".encode("utf-8")
    return hmac.new(identity_key, message, hashlib.sha256).hexdigest()


def _parse_categories(raw: str) -> list[str]:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VinDrMammoAuditError("FINDING_CATEGORIES_NOT_JSON") from exc
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() for item in value)
    ):
        raise VinDrMammoAuditError("FINDING_CATEGORIES_INVALID")
    return sorted({item.strip() for item in value})


def _header_audit(
    image_path: Path,
    *,
    expected_width: int,
    expected_height: int,
    expected_laterality: str,
    expected_view: str,
) -> dict[str, Any]:
    if not image_path.is_file() or image_path.is_symlink():
        raise VinDrMammoAuditError("TRAINING_DICOM_MISSING_OR_SYMLINK")
    try:
        dataset = pydicom.dcmread(str(image_path), stop_before_pixels=True, force=False)
    except Exception as exc:
        raise VinDrMammoAuditError("TRAINING_DICOM_HEADER_INVALID") from exc
    sop_class = str(getattr(dataset, "SOPClassUID", "") or "").strip()
    modality = str(getattr(dataset, "Modality", "") or "").strip()
    if modality != "MG" or not sop_class.startswith("1.2.840.10008.5.1.4.1.1.1.2"):
        raise VinDrMammoAuditError("TRAINING_DICOM_NOT_SUPPORTED_2D_MAMMOGRAPHY")
    if _integer(getattr(dataset, "Rows", 0) or 0, "dicom_rows") != expected_height:
        raise VinDrMammoAuditError("TRAINING_DICOM_HEIGHT_MISMATCH")
    if _integer(getattr(dataset, "Columns", 0) or 0, "dicom_columns") != expected_width:
        raise VinDrMammoAuditError("TRAINING_DICOM_WIDTH_MISMATCH")
    laterality = str(
        getattr(dataset, "ImageLaterality", None)
        or getattr(dataset, "Laterality", "")
        or ""
    ).strip().upper()
    view = str(getattr(dataset, "ViewPosition", "") or "").strip().upper()
    if laterality and laterality != expected_laterality:
        raise VinDrMammoAuditError("TRAINING_DICOM_LATERALITY_MISMATCH")
    if view and view != expected_view:
        raise VinDrMammoAuditError("TRAINING_DICOM_VIEW_MISMATCH")
    if _integer(getattr(dataset, "NumberOfFrames", 1) or 1, "dicom_frames") != 1:
        raise VinDrMammoAuditError("TRAINING_DICOM_MULTIFRAME_UNSUPPORTED")
    if str(getattr(dataset, "BurnedInAnnotation", "UNKNOWN") or "UNKNOWN").upper() == "YES":
        raise VinDrMammoAuditError("TRAINING_DICOM_BURNED_IN_ANNOTATION_REQUIRES_REVIEW")
    return {
        "sop_class_uid": sop_class,
        "modality": modality,
        "rows": expected_height,
        "columns": expected_width,
        "photometric_interpretation": str(
            getattr(dataset, "PhotometricInterpretation", "UNKNOWN") or "UNKNOWN"
        ).strip().upper(),
        "burned_in_annotation": str(
            getattr(dataset, "BurnedInAnnotation", "UNKNOWN") or "UNKNOWN"
        ).strip().upper(),
        "manufacturer": str(getattr(dataset, "Manufacturer", "UNKNOWN") or "UNKNOWN").strip(),
        "manufacturer_model": str(
            getattr(dataset, "ManufacturerModelName", "UNKNOWN") or "UNKNOWN"
        ).strip(),
    }


def audit_vindr_mammo(
    *,
    data_root: str | Path,
    dataset_record_path: str | Path,
    dua_attestation_path: str | Path,
    output_dir: str | Path,
    identity_key: bytes,
) -> dict[str, Any]:
    """Audit training split boxes and preserve source split without inventing patient IDs.

    Only training-split DICOM headers are read and hashed. Test rows are counted
    but their coordinates/categories are not parsed and their DICOM files are
    never opened. The source schema has study/exam IDs, not a verified patient
    identity; therefore this adapter deliberately cannot unlock detector training.
    """
    root = Path(data_root).expanduser().resolve(strict=True)
    output = Path(output_dir).expanduser().absolute()
    project_root = Path(__file__).resolve().parents[3]
    for path in (root, Path(dataset_record_path), Path(dua_attestation_path)):
        try:
            path.expanduser().resolve(strict=True).relative_to(project_root)
        except ValueError:
            pass
        else:
            raise VinDrMammoAuditError("RESEARCH_DATA_AND_GOVERNANCE_FILES_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(project_root)
    except ValueError:
        pass
    else:
        raise VinDrMammoAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(root)
    except ValueError:
        pass
    else:
        raise VinDrMammoAuditError("AUDIT_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise VinDrMammoAuditError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise VinDrMammoAuditError("OUTPUT_PATH_SYMLINK_REJECTED")
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise VinDrMammoAuditError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")

    record = _validate_dataset_record(Path(dataset_record_path).expanduser().resolve(strict=True))
    dua = _validate_dua_attestation(Path(dua_attestation_path).expanduser().resolve(strict=True))
    breast_path = root / "breast-level_annotations.csv"
    finding_path = root / "finding_annotations.csv"
    image_root = root / "images"
    if not image_root.is_dir() or image_root.is_symlink():
        raise VinDrMammoAuditError("IMAGE_ROOT_INVALID")
    training_breast_rows, test_image_count = _load_training_csv(
        breast_path,
        REQUIRED_BREAST_COLUMNS,
        "BREAST_LEVEL",
    )
    finding_rows, test_finding_rows = _load_training_csv(
        finding_path,
        REQUIRED_FINDING_COLUMNS,
        "FINDING",
    )
    breast_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    training_rows: list[dict[str, Any]] = []

    for row in training_breast_rows:
        study_id = _safe_identifier(row["study_id"], "study_id")
        image_id = _safe_identifier(row["image_id"], "image_id")
        key = (study_id, image_id)
        if key in breast_by_key:
            raise VinDrMammoAuditError("BREAST_LEVEL_DUPLICATE_IMAGE")
        laterality = row["laterality"].strip().upper()
        view = row["view_position"].strip().upper()
        if laterality not in {"L", "R"} or view not in {"CC", "MLO"}:
            raise VinDrMammoAuditError("BREAST_LEVEL_VIEW_OR_LATERALITY_INVALID")
        height = _integer(row["height"], "height")
        width = _integer(row["width"], "width")
        if height < 1 or width < 1:
            raise VinDrMammoAuditError("BREAST_LEVEL_DIMENSIONS_INVALID")
        birads = _birads(row["breast_birads"])
        if birads == "UNKNOWN":
            raise VinDrMammoAuditError("BREAST_LEVEL_BIRADS_UNKNOWN")
        image = {
            "study_id": study_id,
            "image_id": image_id,
            "series_id": _safe_identifier(row["series_id"], "series_id"),
            "laterality": laterality,
            "view_position": view,
            "height": height,
            "width": width,
            "breast_birads": birads,
            "split": "training",
        }
        breast_by_key[key] = image
        training_rows.append(image)

    findings_by_image: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in finding_rows:
        study_id = _safe_identifier(row["study_id"], "finding_study_id")
        image_id = _safe_identifier(row["image_id"], "finding_image_id")
        key = (study_id, image_id)
        image = breast_by_key.get(key)
        if image is None:
            raise VinDrMammoAuditError("FINDING_WITHOUT_TRAINING_BREAST_LEVEL_IMAGE")
        if row["split"].strip().lower() != image["split"]:
            raise VinDrMammoAuditError("FINDING_BREAST_SPLIT_MISMATCH")
        if _safe_identifier(row["series_id"], "finding_series_id") != image["series_id"]:
            raise VinDrMammoAuditError("FINDING_SERIES_MISMATCH")
        if row["laterality"].strip().upper() != image["laterality"]:
            raise VinDrMammoAuditError("FINDING_LATERALITY_MISMATCH")
        view_position = (
            row.get("view_position")
            or row.get("view_positition")
            or ""
        ).strip().upper()
        if view_position and view_position != image["view_position"]:
            raise VinDrMammoAuditError("FINDING_VIEW_MISMATCH")
        if _integer(row["height"], "finding_height") != image["height"]:
            raise VinDrMammoAuditError("FINDING_HEIGHT_MISMATCH")
        if _integer(row["width"], "finding_width") != image["width"]:
            raise VinDrMammoAuditError("FINDING_WIDTH_MISMATCH")
        finding_birads = _birads(row["finding_birads"])
        if finding_birads not in {"3", "4", "5"}:
            raise VinDrMammoAuditError("FINDING_BIRADS_OUTSIDE_PUBLISHED_BOX_SCOPE")
        categories = _parse_categories(row["finding_categories"])
        x_min = _number(row["xmin"], "xmin")
        y_min = _number(row["ymin"], "ymin")
        x_max = _number(row["xmax"], "xmax")
        y_max = _number(row["ymax"], "ymax")
        if not (
            0 <= x_min < x_max <= image["width"]
            and 0 <= y_min < y_max <= image["height"]
        ):
            raise VinDrMammoAuditError("FINDING_BOX_OUT_OF_IMAGE_BOUNDS")
        findings_by_image.setdefault(key, []).append({
            "categories": categories,
            "finding_birads": finding_birads,
            "box_xyxy": [x_min, y_min, x_max, y_max],
            "coordinate_semantics": "SOURCE_COORDINATE_CONVENTION_PRESERVED_UNVERIFIED",
        })

    image_records: list[dict[str, Any]] = []
    known_negative_count = 0
    unknown_no_box_count = 0
    positive_count = 0
    class_counts: dict[str, int] = {}
    study_groups: set[str] = set()
    image_ids_seen: set[str] = set()
    for item in sorted(training_rows, key=lambda entry: (entry["study_id"], entry["image_id"])):
        key = (item["study_id"], item["image_id"])
        boxes = findings_by_image.get(key, [])
        if boxes:
            annotation_status = "POSITIVE_READER_SPATIAL_ANNOTATION"
            positive_count += 1
            for box in boxes:
                for category in box["categories"]:
                    class_counts[category] = class_counts.get(category, 0) + 1
        elif item["breast_birads"] == "1":
            annotation_status = "KNOWN_NEGATIVE_BY_EXPLICIT_BREAST_BIRADS_1"
            known_negative_count += 1
        else:
            annotation_status = "UNKNOWN_NO_SPATIAL_BOX"
            unknown_no_box_count += 1

        dicom_path = image_root / item["study_id"] / f"{item['image_id']}.dicom"
        dicom_meta = _header_audit(
            dicom_path,
            expected_width=item["width"],
            expected_height=item["height"],
            expected_laterality=item["laterality"],
            expected_view=item["view_position"],
        )
        digest = _sha256(dicom_path)
        study_hmac = _study_hmac(identity_key, item["study_id"])
        study_groups.add(study_hmac)
        if digest in image_ids_seen:
            raise VinDrMammoAuditError("TRAINING_DICOM_EXACT_DUPLICATE_CONTENT")
        image_ids_seen.add(digest)
        image_records.append({
            "image_sha256": digest,
            "study_group_hmac_sha256": study_hmac,
            "image_id_sha256": hashlib.sha256(item["image_id"].encode("ascii")).hexdigest(),
            "source_split": "training",
            "laterality": item["laterality"],
            "view_position": item["view_position"],
            "height": item["height"],
            "width": item["width"],
            "breast_birads": item["breast_birads"],
            "annotation_status": annotation_status,
            "findings": boxes,
            "dicom_header": dicom_meta,
        })

    source_counts = {
        "training": len(training_breast_rows),
        "test": test_image_count,
    }
    payload = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "dataset_doi": DATASET_DOI,
        "dua_version": dua["dua_version"],
        "dua_evidence_reference": dua["dua_evidence_reference"],
        "credential_evidence_reference": dua["credential_evidence_reference"],
        "dataset_record_sha256": _sha256(Path(dataset_record_path).expanduser().resolve(strict=True)),
        "dua_attestation_sha256": _sha256(Path(dua_attestation_path).expanduser().resolve(strict=True)),
        "breast_annotations_sha256": _sha256(breast_path),
        "finding_annotations_sha256": _sha256(finding_path),
        "aime_admission_status": record.admission_status.value,
        "source_image_counts_by_split": source_counts,
        "test_findings_rows_counted_not_parsed": test_finding_rows,
        "test_dicom_files_accessed": 0,
        "training_dicom_header_count": len(image_records),
        "training_dicom_hash_count": len(image_records),
        "training_image_count": len(image_records),
        "training_study_exam_count": len(study_groups),
        "patient_identity_status": "NOT_AVAILABLE_IN_PUBLIC_ANNOTATION_SCHEMA",
        "grouping_unit": "STUDY_EXAM_NOT_VERIFIED_PATIENT",
        "patient_grouped_training_eligible": False,
        "detector_training_eligible": False,
        "execution_status": "BLOCKED_PATIENT_LEVEL_PARTITION_NOT_VERIFIABLE",
        "known_negative_count": known_negative_count,
        "unknown_no_box_count": unknown_no_box_count,
        "annotated_positive_image_count": positive_count,
        "finding_category_counts": class_counts,
        "images": image_records,
        "limitations": [
            "VinDr-Mammo's published annotation schema provides study/exam identifiers but no verified stable longitudinal patient identifier.",
            "Study/exam grouping cannot prove patient-level leakage isolation; detector training remains blocked until an authorized patient linkage is available.",
            "Only training-split DICOM headers are read and hashed. Test annotations are counted by source split but not parsed, and test DICOM files are never opened.",
            "BI-RADS 2 findings were not marked in the published dataset. An unannotated BI-RADS 2 image is UNKNOWN, never a known negative.",
            "Only the source's explicitly assessed BI-RADS 1/no-box state is treated as a known negative candidate; its use still requires protocol review.",
            "Reader-adjudicated boxes are localization references, not histopathology or lesion-level specimen linkage.",
            "Coordinate values are preserved as supplied; the box origin/inclusivity convention has not been independently verified.",
            "This adapter performs source/annotation audit only; it does not train a detector or report FROC performance.",
        ],
    }
    payload["audit_manifest_sha256"] = _canonical_sha256(payload)
    _write_json_atomic(output / "vindr_mammo_spatial_audit.json", payload)
    return {
        "status": "SPATIAL_ANNOTATION_AUDIT_COMPLETE",
        "dataset_id": DATASET_ID,
        "audit_manifest_sha256": payload["audit_manifest_sha256"],
        "training_image_count": len(image_records),
        "training_study_exam_count": len(study_groups),
        "source_test_image_count": source_counts.get("test", 0),
        "test_dicom_files_accessed": 0,
        "annotated_positive_image_count": positive_count,
        "known_negative_count": known_negative_count,
        "unknown_no_box_count": unknown_no_box_count,
        "patient_identity_status": payload["patient_identity_status"],
        "detector_training_eligible": False,
        "execution_status": payload["execution_status"],
        "output_file": "vindr_mammo_spatial_audit.json",
        "limitations": payload["limitations"],
    }
