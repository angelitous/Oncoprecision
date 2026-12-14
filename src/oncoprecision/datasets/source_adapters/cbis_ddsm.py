"""CBIS-DDSM source-native CSV/DICOM/ROI adapter.

This adapter preserves ROI-mask coordinates on their original image grid. It
never rescales or projects cropped ROI coordinates onto a full mammogram.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pydicom

from oncoprecision.datasets.source_adapters.common import (
    SourceAdapterError,
    canonical_sha256,
    ensure_external_path,
    load_cbis_patient_crosswalk,
    read_csv_table,
    read_dicom_header,
    require_columns,
    resolve_source_file,
    sha256_file,
)


SOURCE_VERSION = "TCIA_COLLECTION_V1_2017-09-14"
CSV_ROLES = ("mass_train", "mass_test", "calc_train", "calc_test")
_REQUIRED_COLUMNS = {
    "source_patient_id": ("patientid",),
    "laterality": ("leftorrightbreast", "laterality"),
    "view": ("imageview", "view"),
    "abnormality_id": ("abnormalityid",),
    "abnormality_type": ("abnormalitytype",),
    "assessment": ("assessment",),
    "pathology": ("pathology",),
    "image_file_path": ("imagefilepath",),
    "cropped_image_file_path": ("croppedimagefilepath",),
    "roi_mask_file_path": ("roimaskfilepath",),
}


def _geometry_matches(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
    for key in ("rows", "columns"):
        if first.get(key) != second.get(key):
            return False
    for key in ("pixel_spacing", "image_position_patient", "image_orientation_patient"):
        left, right = first.get(key), second.get(key)
        if left is None or right is None or len(left) != len(right):
            return False
        if any(abs(float(a) - float(b)) > 1e-6 for a, b in zip(left, right)):
            return False
    return True


def _read_pixel_array(path: Path, *, error_code: str) -> np.ndarray:
    try:
        dataset = pydicom.dcmread(str(path), force=False)
        pixels = np.asarray(dataset.pixel_array)
    except Exception as exc:
        raise SourceAdapterError(error_code) from exc
    if pixels.ndim != 2:
        raise SourceAdapterError("CBIS_PIXEL_ARRAY_NOT_TWO_DIMENSIONAL")
    return pixels


def _is_binary_mask_candidate(path: Path) -> bool:
    pixels = _read_pixel_array(path, error_code="CBIS_CROP_OR_MASK_PIXEL_DATA_UNREADABLE")
    unique_values = np.unique(pixels)
    return bool(unique_values.size == 2 and unique_values[0] == 0)


def _read_roi_mask(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    header = read_dicom_header(path)
    pixels = _read_pixel_array(path, error_code="CBIS_ROI_MASK_PIXEL_DATA_UNREADABLE")
    if pixels.shape != (header["rows"], header["columns"]):
        raise SourceAdapterError("CBIS_ROI_MASK_GRID_INVALID")
    unique_values = np.unique(pixels)
    if unique_values.size != 2 or unique_values[0] != 0:
        raise SourceAdapterError("CBIS_ROI_MASK_NOT_BINARY_OR_SOURCE_ROLES_MISLABELED")
    foreground = pixels != 0
    count = int(np.count_nonzero(foreground))
    if count < 1 or count == pixels.size:
        raise SourceAdapterError("CBIS_ROI_MASK_EMPTY_OR_FULL_GRID")
    ys, xs = np.nonzero(foreground)
    details = {
        "rows": int(pixels.shape[0]),
        "columns": int(pixels.shape[1]),
        "foreground_pixel_count": count,
        "unique_value_count": int(unique_values.size),
        "unique_values_sample": [int(value) for value in unique_values[:8]],
        "binary_value_map": True,
        "bbox_xyxy": [
            float(xs.min()),
            float(ys.min()),
            float(xs.max() + 1),
            float(ys.max() + 1),
        ],
        "coordinate_frame": "ROI_MASK_DICOM_PIXEL_GRID",
        "bbox_is_full_mammogram_coordinate": False,
    }
    return header, details


def _source_type(value: str) -> str:
    normalized = value.strip().upper().replace(" ", "_")
    aliases = {
        "MASS": "MASS",
        "CALCIFICATION": "CALCIFICATION",
        "CALCIFICATIONS": "CALCIFICATION",
    }
    try:
        return aliases[normalized]
    except KeyError as exc:
        raise SourceAdapterError("CBIS_ABNORMALITY_TYPE_UNSUPPORTED") from exc


def _path_value(value: str) -> str:
    if not value:
        raise SourceAdapterError("CBIS_REQUIRED_SOURCE_PATH_MISSING")
    return value


def import_cbis_ddsm(
    *,
    data_root: str | Path,
    description_csvs: Mapping[str, str | Path],
    patient_crosswalk_csv: str | Path,
) -> dict[str, Any]:
    """Create a privacy-minimized, source-native CBIS-DDSM import/audit index.

    The crosswalk must map (source_patient_id, DICOM PatientID) to an
    externally generated, verified patient-group HMAC. Its raw identifiers
    remain local and are never copied into the returned manifest.
    """
    root = ensure_external_path(data_root)
    if not root.is_dir():
        raise SourceAdapterError("CBIS_DATA_ROOT_NOT_A_DIRECTORY")
    if set(description_csvs) != set(CSV_ROLES):
        raise SourceAdapterError("CBIS_REQUIRES_EXACT_FOUR_DESCRIPTION_CSV_ROLES")
    crosswalk = load_cbis_patient_crosswalk(patient_crosswalk_csv)

    source_csv_hashes: dict[str, str] = {}
    images: dict[str, dict[str, Any]] = {}
    findings: list[dict[str, Any]] = []
    crosswalk_pairs_used: set[tuple[str, str]] = set()
    seen_finding_ids: set[str] = set()
    row_count = 0

    for role in CSV_ROLES:
        csv_path = ensure_external_path(description_csvs[role])
        headers, rows = read_csv_table(csv_path)
        columns = require_columns(headers, _REQUIRED_COLUMNS)
        source_csv_hashes[role] = sha256_file(csv_path)

        for row in rows:
            row_count += 1
            source_patient_id = row[columns["source_patient_id"]]
            laterality = row[columns["laterality"]].strip().upper()
            view = row[columns["view"]].strip().upper()
            abnormality_id = row[columns["abnormality_id"]].strip()
            if not source_patient_id or not abnormality_id:
                raise SourceAdapterError("CBIS_SOURCE_PATIENT_OR_ABNORMALITY_ID_MISSING")
            if laterality not in {"LEFT", "RIGHT"} or view not in {"CC", "MLO"}:
                raise SourceAdapterError("CBIS_LATERALITY_OR_VIEW_INVALID")

            full_rel = _path_value(row[columns["image_file_path"]])
            crop_rel = _path_value(row[columns["cropped_image_file_path"]])
            mask_rel = _path_value(row[columns["roi_mask_file_path"]])
            full_path = resolve_source_file(root, full_rel)
            crop_path = resolve_source_file(root, crop_rel)
            mask_path = resolve_source_file(root, mask_rel)

            full_header = read_dicom_header(full_path)
            crop_header = read_dicom_header(crop_path)
            crop_is_mask = _is_binary_mask_candidate(crop_path)
            mask_column_is_mask = _is_binary_mask_candidate(mask_path)
            if crop_is_mask == mask_column_is_mask:
                raise SourceAdapterError("CBIS_CROP_MASK_ROLE_AMBIGUOUS")
            role_reconciliation = "CSV_COLUMNS_MATCH_PIXEL_CONTENT"
            if crop_is_mask and not mask_column_is_mask:
                crop_path, mask_path = mask_path, crop_path
                crop_header = read_dicom_header(crop_path)
                role_reconciliation = "CROP_AND_MASK_COLUMNS_SWAPPED_BY_BINARY_PIXEL_EVIDENCE"
            mask_header, roi = _read_roi_mask(mask_path)
            crop_pixels = _read_pixel_array(
                crop_path, error_code="CBIS_CROPPED_IMAGE_PIXEL_DATA_UNREADABLE"
            )
            if crop_pixels.shape != (crop_header["rows"], crop_header["columns"]):
                raise SourceAdapterError("CBIS_CROPPED_IMAGE_GRID_INVALID")
            pair_hashes = []
            for header in (full_header, crop_header, mask_header):
                key = (source_patient_id, header["patient_id"])
                patient_hash = crosswalk.get(key)
                if patient_hash is None:
                    raise SourceAdapterError("CBIS_PATIENT_CROSSWALK_DOES_NOT_COVER_REFERENCED_DICOM")
                pair_hashes.append(patient_hash)
                crosswalk_pairs_used.add(key)
            if len(set(pair_hashes)) != 1:
                raise SourceAdapterError("CBIS_FULL_CROP_MASK_PATIENT_LINKAGE_CONFLICT")

            if full_header["laterality"] and full_header["laterality"] not in {laterality[0], laterality}:
                raise SourceAdapterError("CBIS_FULL_IMAGE_LATERALITY_MISMATCH")
            if full_header["view_position"] and full_header["view_position"] != view:
                raise SourceAdapterError("CBIS_FULL_IMAGE_VIEW_MISMATCH")
            if crop_header["rows"] != roi["rows"] or crop_header["columns"] != roi["columns"]:
                raise SourceAdapterError("CBIS_CROP_AND_ROI_MASK_GRID_MISMATCH")

            geometry_match = _geometry_matches(full_header, mask_header)
            crop_mask_geometry_match = _geometry_matches(crop_header, mask_header)
            image_key = full_path.relative_to(root).as_posix()
            image_uid = hashlib.sha256(
                f"cbis-ddsm|{full_header['sop_instance_uid']}".encode("utf-8")
            ).hexdigest()
            current_image = images.get(image_key)
            image_record = {
                "image_uid": image_uid,
                "patient_group_hmac_sha256": pair_hashes[0],
                "source_relative_path_sha256": hashlib.sha256(
                    image_key.encode("utf-8")
                ).hexdigest(),
                "image_sha256": sha256_file(full_path),
                "width": full_header["columns"],
                "height": full_header["rows"],
                "view_position": full_header["view_position"] or view,
                "laterality": full_header["laterality"] or laterality[0],
                "source_dicom_patient_crosswalk_applied": True,
            }
            if current_image is not None and current_image != image_record:
                raise SourceAdapterError("CBIS_DUPLICATE_IMAGE_METADATA_CONFLICT")
            images[image_key] = image_record

            finding_uid = canonical_sha256({
                "dataset": "cbis-ddsm",
                "csv_sha256": source_csv_hashes[role],
                "source_role": role,
                "source_row_number": int(row["_source_row_number"]),
                "full_image_sha256": image_record["image_sha256"],
                "abnormality_id": abnormality_id,
            })
            if finding_uid in seen_finding_ids:
                raise SourceAdapterError("CBIS_DUPLICATE_FINDING_RECORD")
            seen_finding_ids.add(finding_uid)

            pathology = row[columns["pathology"]].strip().upper()
            if pathology and pathology not in {
                "BENIGN",
                "BENIGN_WITHOUT_CALLBACK",
                "MALIGNANT",
            }:
                raise SourceAdapterError("CBIS_PATHOLOGY_VALUE_UNSUPPORTED")
            try:
                assessment = int(row[columns["assessment"]])
            except (TypeError, ValueError):
                raise SourceAdapterError("CBIS_ASSESSMENT_VALUE_INVALID") from None
            if not 0 <= assessment <= 6:
                raise SourceAdapterError("CBIS_ASSESSMENT_VALUE_INVALID")

            findings.append({
                "finding_uid": finding_uid,
                "image_uid": image_uid,
                "patient_group_hmac_sha256": pair_hashes[0],
                "source_table_role": role,
                "source_csv_sha256": source_csv_hashes[role],
                "source_row_number": int(row["_source_row_number"]),
                "abnormality_id": abnormality_id,
                "finding_type": _source_type(row[columns["abnormality_type"]]),
                "source_pathology_label": pathology or "UNKNOWN",
                "source_assessment": assessment,
                "crop": {
                    "source_relative_path_sha256": hashlib.sha256(
                        crop_path.relative_to(root).as_posix().encode("utf-8")
                    ).hexdigest(),
                    "file_sha256": sha256_file(crop_path),
                    "width": crop_header["columns"],
                    "height": crop_header["rows"],
                },
                "source_role_reconciliation": role_reconciliation,
                "roi_mask": {
                    "source_relative_path_sha256": hashlib.sha256(
                        mask_path.relative_to(root).as_posix().encode("utf-8")
                    ).hexdigest(),
                    "file_sha256": sha256_file(mask_path),
                    **roi,
                    "geometry_relation_to_full_mammogram": (
                        "MATCHED_DICOM_GEOMETRY" if geometry_match else "NOT_MATCHED_OR_NOT_PROVABLE"
                    ),
                },
                "annotation_semantics": (
                    "SOURCE_ROI_MASK_ON_FULL_IMAGE_GEOMETRY"
                    if geometry_match
                    else (
                        "SOURCE_ROI_MASK_ON_CROP_GEOMETRY"
                        if crop_mask_geometry_match
                        else "SOURCE_ROI_MASK_GRID_UNRECONCILED"
                    )
                ),
                "canonical_detection_box_eligible": False,
                "canonical_adjudicated_mask_eligible": False,
                "limitations": [
                    "TCIA describes original ROI annotations as general lesion locations, not uniformly precise contours.",
                    "A crop-grid ROI box is not a full-mammogram source-coordinate box.",
                    "Pathology remains a source case-table label pending lesion/specimen linkage audit.",
                ],
            })

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "manifest_type": "CBIS_DDSM_SOURCE_IMPORT_INDEX",
        "dataset_id": "cbis-ddsm",
        "dataset_version": SOURCE_VERSION,
        "source_domain": "DIGITIZED_FILM_MAMMOGRAPHY",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "source_csv_sha256_by_role": source_csv_hashes,
        "description_row_count": row_count,
        "unique_full_mammogram_count": len(images),
        "finding_record_count": len(findings),
        "patient_crosswalk_pairs_applied": len(crosswalk_pairs_used),
        "patient_identity_status": "CROSSWALK_APPLIED_EXTERNAL_REVIEW_REQUIRED",
        "image_records": sorted(images.values(), key=lambda item: item["image_uid"]),
        "finding_records": sorted(findings, key=lambda item: item["finding_uid"]),
        "canonical_spatial_manifest_generated": False,
        "canonical_mask_manifest_generated": False,
        "training_admission_status": "BLOCKED_PENDING_AIME_AND_SOURCE_REFERENCE_AUDIT",
        "blocking_reasons": [
            "AIME DatasetRecord admission and local rights/authorization evidence are not supplied to this importer.",
            "Participant crosswalk must be independently reconciled against the complete TCIA release.",
            "Source ROI and crop geometry must not be promoted to full-image coordinates without verified transforms.",
            "Source ROI annotations do not establish dual-reader adjudicated masks.",
            "Pathology must be reconciled at lesion, image and specimen level before pathology-supervised use.",
        ],
    }
    payload["manifest_sha256"] = canonical_sha256(payload)
    return payload


def write_cbis_ddsm_import_index(
    manifest: Mapping[str, Any],
    output_path: str | Path,
) -> Path:
    destination = ensure_external_path(output_path, must_exist=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(
        dict(manifest),
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"
    destination.write_text(content, encoding="utf-8")
    return destination
