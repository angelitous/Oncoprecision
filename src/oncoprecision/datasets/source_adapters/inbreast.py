"""INbreast DICOM and OsiriX property-list contour adapter.

The adapter preserves the source polygons and explicitly leaves coordinate
origin/orientation unverified. It never uses the unreliable ROI Center field
as geometry and never promotes missing XML to a negative label.
"""
from __future__ import annotations

import hashlib
import json
import math
import plistlib
import re
from pathlib import Path
from typing import Any, Mapping

from oncoprecision.datasets.source_adapters.common import (
    SourceAdapterError,
    canonical_sha256,
    ensure_external_path,
    load_inbreast_patient_crosswalk,
    read_dicom_header,
    resolve_source_file,
    sha256_file,
)


SOURCE_REFERENCE = "10.1016/j.acra.2011.09.014"
SOURCE_VERSION = "UNPINNED_SOURCE_RELEASE"
_POINT_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_POINT_KEYS = {
    "roipoints",
    "pointpx",
    "contourpx",
    "contourpoints",
    "points",
    "pointspx",
    "vertices",
    "polygon",
}
_NAME_KEYS = {"name", "roiname", "findingname", "label"}
_CLASS_MAP = {
    "mass": ("MASS", "LESION", 1),
    "calcification": ("CALCIFICATION", "LESION", 2),
    "cluster": ("CALCIFICATION_CLUSTER", "LESION", 3),
    "asymmetry": ("ASYMMETRY", "LESION", 4),
    "distortion": ("ARCHITECTURAL_DISTORTION", "LESION", 5),
    "architectural distortion": ("ARCHITECTURAL_DISTORTION", "LESION", 5),
    "spiculated region": ("SPICULATED_REGION", "LESION", 6),
    "pectoral muscle": ("PECTORAL_MUSCLE", "ANATOMY", 7),
}


def _walk(value: Any):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _walk(child)


def _parse_point(value: Any) -> tuple[float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            x, y = float(value[0]), float(value[1])
        except (TypeError, ValueError, OverflowError):
            return None
    elif isinstance(value, str):
        numbers = _POINT_NUMBER_RE.findall(value)
        if len(numbers) < 2:
            return None
        try:
            x, y = float(numbers[0]), float(numbers[1])
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    if not math.isfinite(x) or not math.isfinite(y):
        return None
    return x, y


def _parse_point_list(value: Any) -> list[list[float]] | None:
    if not isinstance(value, (list, tuple)):
        return None
    points = [_parse_point(item) for item in value]
    if len(points) < 3 or any(point is None for point in points):
        return None
    return [[float(point[0]), float(point[1])] for point in points if point is not None]


def _roi_name(item: Mapping[str, Any]) -> str | None:
    for key, value in item.items():
        if re.sub(r"[^a-z]", "", str(key).lower()) in _NAME_KEYS:
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _roi_points(item: Mapping[str, Any]) -> list[list[float]] | None:
    for key, value in item.items():
        normalized_key = re.sub(r"[^a-z]", "", str(key).lower())
        if normalized_key in _POINT_KEYS:
            parsed = _parse_point_list(value)
            if parsed is not None:
                return parsed
    # Some OsiriX exports store the point array directly in a nested list
    # rather than under a stable key. Accept it only when all children parse
    # as points and at least three vertices are present.
    for value in item.values():
        if isinstance(value, (list, tuple)):
            direct = _parse_point_list(value)
            if direct is not None:
                return direct
    return None


def _classify_name(name: str) -> tuple[str, str, int]:
    normalized = re.sub(r"\s+", " ", name.strip().lower())
    return _CLASS_MAP.get(normalized, ("UNMAPPED", "UNMAPPED", 0))


def parse_inbreast_osirix_xml(
    xml_path: str | Path,
    *,
    image_width: int,
    image_height: int,
) -> dict[str, Any]:
    """Parse source-native OsiriX plist ROIs without normalizing coordinates."""
    source = Path(xml_path)
    try:
        payload = plistlib.loads(source.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        raise SourceAdapterError("INBREAST_OSIRIX_XML_UNREADABLE") from exc

    if not isinstance(payload, dict):
        raise SourceAdapterError("INBREAST_OSIRIX_PLIST_ROOT_INVALID")
    images = payload.get("Images")
    if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
        raise SourceAdapterError("INBREAST_OSIRIX_IMAGE_CONTAINER_INVALID")
    image_container = images[0]
    try:
        declared_count = int(image_container["NumberOfROIs"])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise SourceAdapterError("INBREAST_DECLARED_ROI_COUNT_INVALID") from None
    source_rois = image_container.get("ROIs")
    if not isinstance(source_rois, list) or declared_count < 0:
        raise SourceAdapterError("INBREAST_OSIRIX_ROI_LIST_INVALID")

    rois: list[dict[str, Any]] = []
    seen_records: set[str] = set()
    for node in source_rois:
        if not isinstance(node, dict):
            raise SourceAdapterError("INBREAST_OSIRIX_ROI_RECORD_INVALID")
        name = _roi_name(node)
        if name is None:
            raise SourceAdapterError("INBREAST_OSIRIX_ROI_NAME_MISSING")
        points = _roi_points(node)
        if points is None:
            continue
        declared_points = None
        for key, value in node.items():
            if re.sub(r"[^a-z]", "", str(key).lower()) == "numberofpoints":
                try:
                    declared_points = int(value)
                except (TypeError, ValueError, OverflowError):
                    raise SourceAdapterError("INBREAST_DECLARED_POINT_COUNT_INVALID") from None
                break
        if declared_points is not None and declared_points != len(points):
            raise SourceAdapterError("INBREAST_DECLARED_AND_PARSED_POINT_COUNTS_DIFFER")
        if len(points) < 3:
            raise SourceAdapterError("INBREAST_POLYGON_HAS_FEWER_THAN_THREE_POINTS")
        if any(
            x < 0 or y < 0 or x >= image_width or y >= image_height
            for x, y in points
        ):
            raise SourceAdapterError("INBREAST_POLYGON_OUTSIDE_DICOM_PIXEL_BOUNDS")
        finding_class, target_family, category_id = _classify_name(name)
        polygon_hash = canonical_sha256({"name": name, "points": points})
        if polygon_hash in seen_records:
            raise SourceAdapterError("INBREAST_DUPLICATE_SOURCE_POLYGON")
        seen_records.add(polygon_hash)
        rois.append({
            "source_finding_name": name,
            "finding_class": finding_class,
            "target_family": target_family,
            "source_category_id": category_id,
            "points_xy_unmodified": points,
            "vertex_count": len(points),
            "polygon_closed_in_source": points[0] == points[-1],
            "source_coordinate_frame": "OSIRIX_XML_PIXEL_COORDINATES_UNVERIFIED",
            "coordinate_origin": "UNVERIFIED",
            "axis_orientation": "UNVERIFIED",
            "bbox_xyxy_unverified": [
                min(point[0] for point in points),
                min(point[1] for point in points),
                max(point[0] for point in points),
                max(point[1] for point in points),
            ],
            "canonical_spatial_box_eligible": False,
            "canonical_adjudicated_mask_eligible": False,
        })

    if declared_count != len(rois):
        raise SourceAdapterError("INBREAST_DECLARED_AND_PARSED_ROI_COUNTS_DIFFER")
    return {
        "declared_roi_count": declared_count,
        "parsed_roi_count": len(rois),
        "rois": rois,
        "center_field_used_for_geometry": False,
    }


def import_inbreast(
    *,
    dicom_dir: str | Path,
    xml_dir: str | Path,
    patient_crosswalk_csv: str | Path,
) -> dict[str, Any]:
    """Index exact DICOM/XML stem pairs with verified operator-provided HMAC grouping."""
    dicom_root = ensure_external_path(dicom_dir)
    xml_root = ensure_external_path(xml_dir)
    if not dicom_root.is_dir() or not xml_root.is_dir():
        raise SourceAdapterError("INBREAST_INPUT_ROOT_NOT_A_DIRECTORY")
    crosswalk = load_inbreast_patient_crosswalk(patient_crosswalk_csv)

    dicom_files = sorted(
        item for item in dicom_root.rglob("*")
        if item.is_file() and item.suffix.lower() == ".dcm"
    )
    xml_files = sorted(
        item for item in xml_root.rglob("*")
        if item.is_file() and item.suffix.lower() == ".xml"
    )
    if not dicom_files:
        raise SourceAdapterError("INBREAST_NO_DICOM_FILES_FOUND")
    dicom_by_stem: dict[str, Path] = {}
    xml_by_stem: dict[str, Path] = {}
    for path in dicom_files:
        if path.is_symlink() or path.stem in dicom_by_stem:
            raise SourceAdapterError("INBREAST_DICOM_STEM_DUPLICATE_OR_SYMLINK")
        dicom_by_stem[path.stem] = path
    for path in xml_files:
        if path.is_symlink() or path.stem in xml_by_stem:
            raise SourceAdapterError("INBREAST_XML_STEM_DUPLICATE_OR_SYMLINK")
        xml_by_stem[path.stem] = path
    xml_by_dicom_stem: dict[str, Path] = {}
    for xml_stem, xml_path in xml_by_stem.items():
        candidates = [
            dicom_stem for dicom_stem in dicom_by_stem
            if dicom_stem == xml_stem
            or dicom_stem.startswith(xml_stem + "_")
            or dicom_stem.startswith(xml_stem + "-")
        ]
        if len(candidates) != 1:
            raise SourceAdapterError(
                "INBREAST_XML_TO_DICOM_MAPPING_MISSING_OR_AMBIGUOUS"
            )
        dicom_stem = candidates[0]
        if dicom_stem in xml_by_dicom_stem:
            raise SourceAdapterError("INBREAST_MULTIPLE_XML_FILES_MAP_TO_ONE_DICOM")
        xml_by_dicom_stem[dicom_stem] = xml_path

    image_records = []
    crosswalk_ids_used: set[str] = set()
    contour_count = 0
    unknown_count = 0
    for stem, dicom_path in sorted(dicom_by_stem.items()):
        resolved_dicom = resolve_source_file(dicom_root, dicom_path.relative_to(dicom_root).as_posix())
        header = read_dicom_header(resolved_dicom)
        patient_hash = crosswalk.get(header["patient_id"])
        if patient_hash is None:
            raise SourceAdapterError("INBREAST_PATIENT_CROSSWALK_DOES_NOT_COVER_DICOM")
        crosswalk_ids_used.add(header["patient_id"])
        xml_path = xml_by_dicom_stem.get(stem)
        source_xml = None
        rois: list[dict[str, Any]] = []
        if xml_path is not None:
            resolved_xml = resolve_source_file(xml_root, xml_path.relative_to(xml_root).as_posix())
            source_xml = {
                "source_relative_path_sha256": hashlib.sha256(
                    resolved_xml.relative_to(xml_root).as_posix().encode("utf-8")
                ).hexdigest(),
                "file_sha256": sha256_file(resolved_xml),
            }
            parsed = parse_inbreast_osirix_xml(
                resolved_xml,
                image_width=header["columns"],
                image_height=header["rows"],
            )
            rois = parsed["rois"]
            if parsed["declared_roi_count"] == 0 and rois:
                raise SourceAdapterError("INBREAST_ZERO_DECLARED_ROIS_WITH_POLYGONS")
        if not rois:
            unknown_count += 1
        else:
            contour_count += len(rois)

        image_uid = hashlib.sha256(
            f"inbreast|{header['sop_instance_uid']}".encode("utf-8")
        ).hexdigest()
        image_records.append({
            "image_uid": image_uid,
            "patient_group_hmac_sha256": patient_hash,
            "dicom_source_relative_path_sha256": hashlib.sha256(
                resolved_dicom.relative_to(dicom_root).as_posix().encode("utf-8")
            ).hexdigest(),
            "dicom_file_sha256": sha256_file(resolved_dicom),
            "width": header["columns"],
            "height": header["rows"],
            "view_position_source_value": header["view_position"],
            "laterality_source_value": header["laterality"],
            "xml_annotation_file": source_xml,
            "annotation_state": "HAS_SOURCE_CONTOURS" if rois else "UNKNOWN",
            "contours": rois,
            "negative_label_created": False,
        })

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "manifest_type": "INBREAST_SOURCE_CONTOUR_INDEX",
        "dataset_id": "inbreast",
        "source_reference": SOURCE_REFERENCE,
        "dataset_version": SOURCE_VERSION,
        "source_domain": "NATIVE_2D_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "dicom_image_count": len(image_records),
        "xml_file_count": len(xml_files),
        "xml_to_dicom_mapping_policy": "EXACT_OR_UNIQUE_BASE_STEM_WITH_SUFFIX",
        "patient_crosswalk_ids_applied": len(crosswalk_ids_used),
        "source_contour_count": contour_count,
        "images_without_source_contours_retained_as_unknown": unknown_count,
        "image_records": sorted(image_records, key=lambda item: item["image_uid"]),
        "coordinate_semantics_verified": False,
        "canonical_spatial_manifest_generated": False,
        "canonical_adjudicated_mask_manifest_generated": False,
        "training_admission_status": "BLOCKED_PENDING_RELEASE_RIGHTS_AND_COORDINATE_REVIEW",
        "blocking_reasons": [
            "The source release is not pinned by a locally verified acquisition manifest.",
            "Written rights and institutional authorization must be admitted through AIME.",
            "The coordinate origin and axis orientation must be reconciled against source DICOM samples.",
            "Patient-level grouping is only as reliable as the supplied custodian-reviewed crosswalk.",
            "Missing XML or zero parsed contours remain UNKNOWN, not known negative.",
            "Source XML contours are not represented as dual-reader adjudicated masks by this importer.",
            "Pathology-supervised training requires lesion-to-specimen linkage independent of BI-RADS.",
        ],
    }
    payload["manifest_sha256"] = canonical_sha256(payload)
    return payload


def write_inbreast_import_index(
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
