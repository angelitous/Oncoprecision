"""Canonical reference-mask manifest and patient-level split contracts.

This layer deliberately separates breast anatomy, tissue composition and lesion
segmentation. It validates adjudicated mask provenance before a model can read
mask arrays. It does not train a segmentation model.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import random
import re
from typing import Any, Mapping

import numpy as np

SCHEMA_VERSION = "1.0"
MASK_TASKS = {
    "roi-anatomy-segmentation",
    "bcqe-supervised-tissue-segmentation",
    "lesion-segmentation",
}
MASK_STATES = {"ANNOTATED", "KNOWN_NEGATIVE", "UNKNOWN", "NOT_APPLICABLE"}
MASK_ENCODING = "NPY_UINT8_CLASS_INDEX"
TASK_FAMILIES = {
    "roi-anatomy-segmentation": "ANATOMICAL_MASKS",
    "bcqe-supervised-tissue-segmentation": "TISSUE_COMPONENTS",
    "lesion-segmentation": "LESION_CONTOURS",
}
_MASK_DATASET_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
MASK_MANIFEST_FIELDS = {
    "schema_version",
    "dataset_id",
    "dataset_version",
    "target_task_id",
    "target_family",
    "source_domain",
    "intended_use",
    "aime_admission_status",
    "rights_status",
    "aime_record_sha256",
    "rights_evidence_sha256",
    "source_integrity_status",
    "full_cohort_archive_coverage",
    "patient_identity_status",
    "patient_linkage_evidence_sha256",
    "reader_adjudication_status",
    "reader_adjudication_evidence_sha256",
    "coordinate_system",
    "coordinate_semantics_verified",
    "coordinate_semantics_evidence_sha256",
    "source_manifest_sha256",
    "annotation_manifest_sha256",
    "targets",
    "images",
    "manifest_sha256",
}
TARGET_FIELDS = {
    "target_id",
    "mask_protocol_id",
    "mask_protocol_status",
    "mask_protocol_sha256",
    "class_map",
    "applicable_views",
    "not_applicable_views",
    "minimum_reader_count",
    "adjudication_required",
    "mutually_exclusive_classes",
}
IMAGE_FIELDS = {
    "image_uid",
    "patient_group_hmac_sha256",
    "relative_path",
    "image_sha256",
    "pixel_sha256",
    "width",
    "height",
    "view_position",
    "laterality",
    "target_annotations",
}
ANNOTATION_FIELDS = {
    "target_id",
    "annotation_state",
    "mask_artifact",
    "negative_evidence",
}
MASK_ARTIFACT_FIELDS = {
    "relative_path",
    "sha256",
    "encoding",
    "class_values_present",
    "pixel_count_by_class",
    "reader_count",
    "reader_inputs",
    "adjudicated",
    "adjudication_evidence_sha256",
    "adjudication_record",
}
READER_INPUT_FIELDS = {
    "reader_id_hmac_sha256",
    "relative_path",
    "sha256",
    "encoding",
}
ADJUDICATION_RECORD_FIELDS = {
    "adjudicator_id_hmac_sha256",
    "method",
    "outcome",
    "evidence_sha256",
}
NEGATIVE_EVIDENCE_FIELDS = {"evidence_type", "evidence_sha256", "policy_id"}


class MaskDatasetError(ValueError):
    """Raised when mask provenance, annotation semantics or split contracts fail."""


def _sha256(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return _sha256(raw)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise MaskDatasetError("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path: Path, error_code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                MaskDatasetError("JSON_NONFINITE_VALUE")
            ),
        )
    except MaskDatasetError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MaskDatasetError(error_code) from exc
    if not isinstance(value, dict):
        raise MaskDatasetError(error_code)
    return value


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _safe_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return False
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    return not (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not posix.parts
        or any(part in {"", ".", ".."} for part in posix.parts)
    )


def _validate_class_map(value: Any) -> list[str]:
    if not isinstance(value, dict) or not value:
        return ["MASK_TARGET_CLASS_MAP_INVALID"]
    class_ids: list[int] = []
    for class_name, class_id in value.items():
        if not isinstance(class_name, str) or not class_name.strip() or class_name.strip() != class_name:
            return ["MASK_TARGET_CLASS_NAME_INVALID"]
        if not isinstance(class_id, int) or isinstance(class_id, bool) or class_id < 1:
            return ["MASK_TARGET_CLASS_ID_INVALID"]
        class_ids.append(class_id)
    if sorted(class_ids) != list(range(1, len(class_ids) + 1)):
        return ["MASK_TARGET_CLASS_IDS_NOT_CONTIGUOUS"]
    return []


def validate_mask_manifest_dict(value: Any) -> list[str]:
    """Validate target-specific mask provenance and cross-image annotation invariants."""
    if not isinstance(value, dict) or set(value) != MASK_MANIFEST_FIELDS:
        return ["MASK_MANIFEST_FIELDS_INVALID"]
    errors: list[str] = []
    if value.get("schema_version") != SCHEMA_VERSION:
        errors.append("MASK_SCHEMA_VERSION_UNSUPPORTED")
    dataset_id = value.get("dataset_id")
    version = value.get("dataset_version")
    if not isinstance(dataset_id, str) or not _MASK_DATASET_TOKEN_RE.fullmatch(dataset_id):
        errors.append("MASK_DATASET_ID_INVALID")
    if not isinstance(version, str) or not _MASK_DATASET_TOKEN_RE.fullmatch(version):
        errors.append("MASK_DATASET_VERSION_INVALID")
    task_id = value.get("target_task_id")
    if not isinstance(task_id, str) or task_id not in MASK_TASKS:
        errors.append("MASK_TARGET_TASK_UNSUPPORTED")
        task_id = None
    expected_family = TASK_FAMILIES.get(task_id)
    if value.get("target_family") != expected_family:
        errors.append("MASK_TARGET_FAMILY_TASK_MISMATCH")
    if not isinstance(value.get("source_domain"), str) or not value["source_domain"].strip():
        errors.append("MASK_SOURCE_DOMAIN_INVALID")
    if value.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        errors.append("MASK_INTENDED_USE_INVALID")
    if value.get("aime_admission_status") != "ACCEPTED":
        errors.append("MASK_AIME_NOT_ACCEPTED")
    if value.get("rights_status") != "ACCEPTED":
        errors.append("MASK_RIGHTS_NOT_ACCEPTED")
    for key in (
        "aime_record_sha256",
        "rights_evidence_sha256",
        "patient_linkage_evidence_sha256",
        "reader_adjudication_evidence_sha256",
        "coordinate_semantics_evidence_sha256",
        "source_manifest_sha256",
        "annotation_manifest_sha256",
    ):
        if not _is_sha256(value.get(key)):
            errors.append(f"MASK_{key.upper()}_INVALID")
    if value.get("source_integrity_status") != "VERIFIED":
        errors.append("MASK_SOURCE_INTEGRITY_NOT_VERIFIED")
    if value.get("full_cohort_archive_coverage") is not True:
        errors.append("MASK_FULL_COHORT_COVERAGE_REQUIRED")
    if value.get("patient_identity_status") != "VERIFIED":
        errors.append("MASK_VERIFIED_PATIENT_IDENTITY_REQUIRED")
    if value.get("reader_adjudication_status") != "ADJUDICATED":
        errors.append("MASK_READER_ADJUDICATION_NOT_COMPLETE")
    if value.get("coordinate_system") != "SOURCE_PIXEL_GRID":
        errors.append("MASK_COORDINATE_SYSTEM_UNSUPPORTED")
    if value.get("coordinate_semantics_verified") is not True:
        errors.append("MASK_COORDINATE_SEMANTICS_NOT_VERIFIED")

    targets = value.get("targets")
    if not isinstance(targets, list) or not targets:
        errors.append("MASK_TARGETS_MISSING")
    target_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(targets, list):
        for index, target in enumerate(targets):
            prefix = f"MASK_TARGET_{index}"
            if not isinstance(target, dict) or set(target) != TARGET_FIELDS:
                errors.append(f"{prefix}_FIELDS_INVALID")
                continue
            target_id = target.get("target_id")
            if not isinstance(target_id, str) or not target_id.strip() or target_id in target_by_id:
                errors.append(f"{prefix}_ID_INVALID_OR_DUPLICATE")
                continue
            target_by_id[target_id] = target
            protocol_id = target.get("mask_protocol_id")
            if not isinstance(protocol_id, str) or not protocol_id.strip():
                errors.append(f"{prefix}_PROTOCOL_ID_INVALID")
            protocol_status = target.get("mask_protocol_status")
            if (
                not isinstance(protocol_status, str)
                or protocol_status not in {"FROZEN", "APPROVED"}
            ):
                errors.append(f"{prefix}_PROTOCOL_NOT_FROZEN_OR_APPROVED")
            if not _is_sha256(target.get("mask_protocol_sha256")):
                errors.append(f"{prefix}_PROTOCOL_HASH_INVALID")
            errors.extend(_validate_class_map(target.get("class_map")))
            applicable = target.get("applicable_views")
            not_applicable = target.get("not_applicable_views")
            if (
                not isinstance(applicable, list)
                or not applicable
                or any(not isinstance(view, str) or view not in {"CC", "MLO"} for view in applicable)
                or len(applicable) != len(set(applicable))
                or not isinstance(not_applicable, list)
                or any(not isinstance(view, str) or view not in {"CC", "MLO"} for view in not_applicable)
                or len(not_applicable) != len(set(not_applicable))
                or set(applicable) & set(not_applicable)
            ):
                errors.append(f"{prefix}_VIEW_SCOPE_INVALID")
            if (
                not _positive_int(target.get("minimum_reader_count"))
                or target.get("minimum_reader_count", 0) < 2
            ):
                errors.append(f"{prefix}_MINIMUM_READER_COUNT_INVALID")
            if target.get("adjudication_required") is not True:
                errors.append(f"{prefix}_ADJUDICATION_REQUIRED")
            if target.get("mutually_exclusive_classes") is not True:
                errors.append(f"{prefix}_CLASSES_MUST_BE_MUTUALLY_EXCLUSIVE")

    if task_id == "roi-anatomy-segmentation":
        required_specs = {
            "whole_breast": ({"BREAST": 1}, {"CC", "MLO"}, set()),
            "pectoral_muscle": ({"PECTORAL": 1}, {"MLO"}, {"CC"}),
        }
        if set(target_by_id) != set(required_specs):
            errors.append("ROI_MASK_TARGETS_MUST_KEEP_BREAST_AND_PECTORAL_SEPARATE")
        for target_id, (class_map, applicable, not_applicable) in required_specs.items():
            target = target_by_id.get(target_id)
            if target is not None and (
                target.get("class_map") != class_map
                or set(target.get("applicable_views", [])) != applicable
                or set(target.get("not_applicable_views", [])) != not_applicable
            ):
                errors.append(f"ROI_MASK_TARGET_SPEC_INVALID:{target_id}")
    elif task_id == "bcqe-supervised-tissue-segmentation":
        expected_classes = {
            "ADIPOSE": 1,
            "FIBROGLANDULAR": 2,
            "OTHER": 3,
            "UNCERTAIN": 4,
        }
        if set(target_by_id) != {"tissue_components"}:
            errors.append("BCQE_TISSUE_MASK_TARGET_MUST_BE_SEPARATE_FROM_ANATOMY")
        tissue_target = target_by_id.get("tissue_components")
        if tissue_target is not None and (
            tissue_target.get("class_map") != expected_classes
            or set(tissue_target.get("applicable_views", [])) != {"CC", "MLO"}
            or tissue_target.get("not_applicable_views") != []
        ):
            errors.append("BCQE_TISSUE_COMPONENT_CLASS_OR_VIEW_SPEC_INVALID")
    elif task_id == "lesion-segmentation":
        if set(target_by_id) != {"lesion_contours"}:
            errors.append("LESION_MASK_TARGET_ID_INVALID")
        lesion_target = target_by_id.get("lesion_contours")
        if lesion_target is not None and (
            set(lesion_target.get("applicable_views", [])) != {"CC", "MLO"}
            or lesion_target.get("not_applicable_views") != []
        ):
            errors.append("LESION_MASK_VIEW_SCOPE_INVALID")

    images = value.get("images")
    if not isinstance(images, list) or not images:
        errors.append("MASK_IMAGE_LIST_MISSING")
    if errors:
        return errors

    seen_image_uids: set[str] = set()
    seen_image_hashes: set[str] = set()
    for index, image in enumerate(images):
        prefix = f"MASK_IMAGE_{index}"
        if not isinstance(image, dict) or set(image) != IMAGE_FIELDS:
            errors.append(f"{prefix}_FIELDS_INVALID")
            continue
        for key in ("image_uid", "patient_group_hmac_sha256", "image_sha256", "pixel_sha256"):
            if not _is_sha256(image.get(key)):
                errors.append(f"{prefix}_{key.upper()}_INVALID")
        image_uid = image.get("image_uid")
        image_sha = image.get("image_sha256")
        if _is_sha256(image_uid):
            if image_uid in seen_image_uids:
                errors.append(f"{prefix}_DUPLICATE_IMAGE_UID")
            seen_image_uids.add(image_uid)
        if _is_sha256(image_sha):
            if image_sha in seen_image_hashes:
                errors.append(f"{prefix}_DUPLICATE_IMAGE_CONTENT")
            seen_image_hashes.add(image_sha)
        if not _safe_relative_path(image.get("relative_path")):
            errors.append(f"{prefix}_SOURCE_PATH_UNSAFE")
        if not _positive_int(image.get("width")) or not _positive_int(image.get("height")):
            errors.append(f"{prefix}_DIMENSIONS_INVALID")
        view_position = image.get("view_position")
        if not isinstance(view_position, str) or view_position not in {"CC", "MLO"}:
            errors.append(f"{prefix}_VIEW_INVALID")
            view_position = None
        laterality = image.get("laterality")
        if not isinstance(laterality, str) or laterality not in {"L", "R"}:
            errors.append(f"{prefix}_LATERALITY_INVALID")
        annotations = image.get("target_annotations")
        if not isinstance(annotations, list):
            errors.append(f"{prefix}_TARGET_ANNOTATIONS_INVALID")
            continue
        annotation_by_target: dict[str, dict[str, Any]] = {}
        for annotation_index, annotation in enumerate(annotations):
            annotation_prefix = f"{prefix}_ANNOTATION_{annotation_index}"
            if not isinstance(annotation, dict) or set(annotation) != ANNOTATION_FIELDS:
                errors.append(f"{annotation_prefix}_FIELDS_INVALID")
                continue
            target_id = annotation.get("target_id")
            if not isinstance(target_id, str):
                errors.append(f"{annotation_prefix}_TARGET_UNKNOWN_OR_DUPLICATE")
                continue
            target = target_by_id.get(target_id)
            if target is None or target_id in annotation_by_target:
                errors.append(f"{annotation_prefix}_TARGET_UNKNOWN_OR_DUPLICATE")
                continue
            annotation_by_target[target_id] = annotation
            state = annotation.get("annotation_state")
            artifact = annotation.get("mask_artifact")
            negative = annotation.get("negative_evidence")
            if not isinstance(state, str) or state not in MASK_STATES:
                errors.append(f"{annotation_prefix}_STATE_INVALID")
                continue
            if view_position is None:
                continue
            if view_position in target["not_applicable_views"]:
                if state != "NOT_APPLICABLE" or artifact is not None or negative is not None:
                    errors.append(f"{annotation_prefix}_VIEW_MUST_BE_NOT_APPLICABLE")
                continue
            if view_position not in target["applicable_views"]:
                errors.append(f"{annotation_prefix}_VIEW_OUTSIDE_TARGET_SCOPE")
                continue
            if state == "ANNOTATED":
                if not isinstance(artifact, dict) or set(artifact) != MASK_ARTIFACT_FIELDS or negative is not None:
                    errors.append(f"{annotation_prefix}_MASK_ARTIFACT_INVALID")
                    continue
                errors.extend(
                    f"{annotation_prefix}_{item}"
                    for item in _validate_mask_artifact(
                        artifact,
                        target,
                        prefix=annotation_prefix,
                    )
                )
            elif state == "KNOWN_NEGATIVE":
                # Whole-breast anatomy and tissue composition require an actual
                # adjudicated pixel map; absence cannot represent their target.
                if target_id in {"whole_breast", "tissue_components"}:
                    errors.append(f"{annotation_prefix}_KNOWN_NEGATIVE_NOT_VALID_FOR_TARGET")
                if artifact is not None or not isinstance(negative, dict) or set(negative) != NEGATIVE_EVIDENCE_FIELDS:
                    errors.append(f"{annotation_prefix}_NEGATIVE_EVIDENCE_INVALID")
                elif (
                    not isinstance(negative.get("evidence_type"), str)
                    or not negative["evidence_type"].strip()
                    or not _is_sha256(negative.get("evidence_sha256"))
                    or not isinstance(negative.get("policy_id"), str)
                    or not negative["policy_id"].strip()
                ):
                    errors.append(f"{annotation_prefix}_NEGATIVE_EVIDENCE_INVALID")
            elif state == "UNKNOWN":
                if artifact is not None or negative is not None:
                    errors.append(f"{annotation_prefix}_UNKNOWN_OR_NA_HAS_ARTIFACT")
            elif state == "NOT_APPLICABLE":
                errors.append(f"{annotation_prefix}_NOT_APPLICABLE_OUTSIDE_DECLARED_VIEW_SCOPE")

        if set(annotation_by_target) != set(target_by_id):
            errors.append(f"{prefix}_TARGET_COVERAGE_MISMATCH")

    payload = {key: item for key, item in value.items() if key != "manifest_sha256"}
    try:
        calculated = canonical_sha256(payload)
    except (TypeError, ValueError):
        calculated = None
    if not _is_sha256(value.get("manifest_sha256")) or calculated != value.get("manifest_sha256"):
        errors.append("MASK_MANIFEST_HASH_MISMATCH")
    return errors


def _validate_mask_artifact(
    artifact: Mapping[str, Any],
    target: Mapping[str, Any],
    *,
    prefix: str,
) -> list[str]:
    errors: list[str] = []
    if not _safe_relative_path(artifact.get("relative_path")):
        errors.append("MASK_PATH_UNSAFE")
    if not _is_sha256(artifact.get("sha256")):
        errors.append("MASK_FILE_SHA256_INVALID")
    if artifact.get("encoding") != MASK_ENCODING:
        errors.append("MASK_ENCODING_UNSUPPORTED")
    class_map = target["class_map"]
    present = artifact.get("class_values_present")
    counts = artifact.get("pixel_count_by_class")
    present_valid = (
        isinstance(present, list)
        and bool(present)
        and all(
            isinstance(item, int)
            and not isinstance(item, bool)
            and item in set(class_map.values())
            for item in present
        )
        and present == sorted(set(present))
    )
    if not present_valid:
        errors.append("MASK_CLASS_VALUES_INVALID")
    if not isinstance(counts, dict):
        errors.append("MASK_PIXEL_COUNTS_INVALID")
    else:
        expected_names = (
            {name for name, class_id in class_map.items() if class_id in set(present)}
            if present_valid
            else set()
        )
        if set(counts) != expected_names:
            errors.append("MASK_PIXEL_COUNTS_CLASS_MISMATCH")
        for name, count in counts.items():
            if not _positive_int(count):
                errors.append("MASK_PIXEL_COUNT_NONPOSITIVE")
    reader_inputs = artifact.get("reader_inputs")
    reader_ids: list[str] = []
    if (
        not isinstance(reader_inputs, list)
        or len(reader_inputs) < target["minimum_reader_count"]
        or any(not isinstance(item, dict) or set(item) != READER_INPUT_FIELDS for item in reader_inputs)
    ):
        errors.append("MASK_INDEPENDENT_READER_INPUTS_INCOMPLETE")
    else:
        for reader in reader_inputs:
            reader_id = reader.get("reader_id_hmac_sha256")
            if not _is_sha256(reader_id):
                errors.append("MASK_READER_ID_HMAC_INVALID")
            else:
                reader_ids.append(reader_id)
            if not _safe_relative_path(reader.get("relative_path")):
                errors.append("MASK_READER_INPUT_PATH_UNSAFE")
            if not _is_sha256(reader.get("sha256")):
                errors.append("MASK_READER_INPUT_SHA256_INVALID")
            if reader.get("encoding") != MASK_ENCODING:
                errors.append("MASK_READER_INPUT_ENCODING_UNSUPPORTED")
        if len(reader_ids) != len(set(reader_ids)):
            errors.append("MASK_READER_IDENTITIES_NOT_DISTINCT")
    if (
        not _positive_int(artifact.get("reader_count"))
        or not isinstance(reader_inputs, list)
        or artifact.get("reader_count") != len(reader_inputs)
        or artifact.get("reader_count", 0) < target["minimum_reader_count"]
    ):
        errors.append("MASK_READER_COUNT_BELOW_PROTOCOL_MINIMUM")
    if artifact.get("adjudicated") is not True:
        errors.append("MASK_NOT_ADJUDICATED")
    evidence_hash = artifact.get("adjudication_evidence_sha256")
    if not _is_sha256(evidence_hash):
        errors.append("MASK_ADJUDICATION_EVIDENCE_HASH_INVALID")
    record = artifact.get("adjudication_record")
    if not isinstance(record, dict) or set(record) != ADJUDICATION_RECORD_FIELDS:
        errors.append("MASK_ADJUDICATION_RECORD_INVALID")
    else:
        if not _is_sha256(record.get("adjudicator_id_hmac_sha256")):
            errors.append("MASK_ADJUDICATOR_ID_HMAC_INVALID")
        method = record.get("method")
        if not isinstance(method, str) or method not in {
            "BLINDED_INDEPENDENT_REVIEW_AND_CONSENSUS",
            "THIRD_READER_ADJUDICATION",
            "MULTIDISCIPLINARY_PANEL_ADJUDICATION",
        }:
            errors.append("MASK_ADJUDICATION_METHOD_UNSUPPORTED")
        outcome = record.get("outcome")
        if not isinstance(outcome, str) or outcome not in {
            "CONSENSUS",
            "THIRD_READER_RESOLUTION",
            "PANEL_RESOLUTION",
        }:
            errors.append("MASK_ADJUDICATION_OUTCOME_UNSUPPORTED")
        if (
            not _is_sha256(record.get("evidence_sha256"))
            or record.get("evidence_sha256") != evidence_hash
        ):
            errors.append("MASK_ADJUDICATION_RECORD_EVIDENCE_HASH_MISMATCH")
    return errors


def load_mask_manifest(path: str | Path) -> dict[str, Any]:
    value = _read_json(
        Path(path).expanduser().resolve(strict=True),
        "MASK_MANIFEST_UNREADABLE",
    )
    errors = validate_mask_manifest_dict(value)
    if errors:
        raise MaskDatasetError(";".join(errors))
    return value


def load_independent_reader_masks(
    artifact: Mapping[str, Any],
    *,
    data_root: str | Path,
    expected_shape: tuple[int, int],
    class_map: Mapping[str, int],
) -> list[np.ndarray]:
    """Load and verify every original reader mask bound to one adjudicated artifact."""
    root = Path(data_root).expanduser().resolve(strict=True)
    reader_inputs = artifact.get("reader_inputs")
    if (
        not isinstance(reader_inputs, list)
        or len(reader_inputs) < 2
        or not _positive_int(artifact.get("reader_count"))
        or len(reader_inputs) != artifact.get("reader_count")
    ):
        raise MaskDatasetError("MASK_INDEPENDENT_READER_INPUTS_INCOMPLETE")
    reader_ids: set[str] = set()
    allowed_values = {0, *class_map.values()}
    arrays: list[np.ndarray] = []
    for reader in reader_inputs:
        if not isinstance(reader, dict) or set(reader) != READER_INPUT_FIELDS:
            raise MaskDatasetError("MASK_READER_INPUT_FIELDS_INVALID")
        reader_id = reader.get("reader_id_hmac_sha256")
        if not _is_sha256(reader_id) or reader_id in reader_ids:
            raise MaskDatasetError("MASK_READER_IDENTITIES_NOT_DISTINCT")
        reader_ids.add(reader_id)
        if not _safe_relative_path(reader.get("relative_path")):
            raise MaskDatasetError("MASK_READER_INPUT_PATH_UNSAFE")
        reader_path = root.joinpath(*PurePosixPath(reader["relative_path"]).parts)
        current = root
        for part in PurePosixPath(reader["relative_path"]).parts:
            current = current / part
            if current.is_symlink():
                raise MaskDatasetError("MASK_READER_INPUT_SYMLINK_REJECTED")
        try:
            resolved_reader = reader_path.resolve(strict=True)
            resolved_reader.relative_to(root)
        except (OSError, ValueError) as exc:
            raise MaskDatasetError("MASK_READER_INPUT_MISSING_OR_OUTSIDE_ROOT") from exc
        if not resolved_reader.is_file():
            raise MaskDatasetError("MASK_READER_INPUT_NOT_FILE")
        if hashlib.sha256(resolved_reader.read_bytes()).hexdigest() != reader.get("sha256"):
            raise MaskDatasetError("MASK_READER_INPUT_SHA256_MISMATCH")
        if reader.get("encoding") != MASK_ENCODING:
            raise MaskDatasetError("MASK_READER_INPUT_ENCODING_UNSUPPORTED")
        try:
            reader_mask = np.load(resolved_reader, allow_pickle=False)
        except (OSError, ValueError) as exc:
            raise MaskDatasetError("MASK_READER_INPUT_ARRAY_UNREADABLE") from exc
        if (
            not isinstance(reader_mask, np.ndarray)
            or reader_mask.dtype != np.uint8
            or reader_mask.ndim != 2
            or reader_mask.shape != expected_shape
        ):
            raise MaskDatasetError("MASK_READER_INPUT_ARRAY_SHAPE_OR_DTYPE_INVALID")
        if not set(int(item) for item in np.unique(reader_mask)) <= allowed_values:
            raise MaskDatasetError("MASK_READER_INPUT_HAS_UNKNOWN_CLASS_VALUE")
        arrays.append(reader_mask)
    if len(reader_ids) != artifact.get("reader_count"):
        raise MaskDatasetError("MASK_READER_INPUT_COUNT_DOES_NOT_MATCH_READER_COUNT")
    return arrays


def _load_mask_artifact_bundle_file(
    artifact: Mapping[str, Any],
    *,
    data_root: str | Path,
    expected_shape: tuple[int, int],
    class_map: Mapping[str, int],
) -> tuple[np.ndarray, list[np.ndarray]]:
    """Load an adjudicated mask and its independently stored reader masks."""

    if not _safe_relative_path(artifact.get("relative_path")):
        raise MaskDatasetError("MASK_PATH_UNSAFE")
    root = Path(data_root).expanduser().resolve(strict=True)
    candidate = root.joinpath(*PurePosixPath(str(artifact["relative_path"])).parts)
    current = root
    for part in PurePosixPath(str(artifact["relative_path"])).parts:
        current = current / part
        if current.is_symlink():
            raise MaskDatasetError("MASK_PATH_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise MaskDatasetError("MASK_PATH_MISSING_OR_OUTSIDE_ROOT") from exc
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
    if digest != artifact["sha256"]:
        raise MaskDatasetError("MASK_FILE_SHA256_MISMATCH")
    try:
        loaded = np.load(resolved, allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise MaskDatasetError("MASK_ARRAY_UNREADABLE") from exc
    if not isinstance(loaded, np.ndarray):
        raise MaskDatasetError("MASK_ARRAY_MUST_BE_SINGLE_NPY_ARRAY")
    mask = loaded
    if mask.dtype != np.uint8 or mask.shape != expected_shape or mask.ndim != 2:
        raise MaskDatasetError("MASK_ARRAY_SHAPE_OR_DTYPE_INVALID")
    values = set(int(item) for item in np.unique(mask))
    allowed = {0, *class_map.values()}
    if not values <= allowed:
        raise MaskDatasetError("MASK_ARRAY_HAS_UNKNOWN_CLASS_VALUE")
    counts = {
        class_name: int(np.count_nonzero(mask == class_id))
        for class_name, class_id in class_map.items()
        if int(np.count_nonzero(mask == class_id)) > 0
    }
    if (
        sorted(values - {0}) != artifact["class_values_present"]
        or counts != artifact["pixel_count_by_class"]
    ):
        raise MaskDatasetError("MASK_ARRAY_SEMANTICS_DO_NOT_MATCH_MANIFEST")

    reader_masks = load_independent_reader_masks(
        artifact,
        data_root=root,
        expected_shape=expected_shape,
        class_map=class_map,
    )
    return mask, reader_masks



def validate_mask_artifact_file(
    artifact: Mapping[str, Any],
    *,
    data_root: str | Path,
    expected_shape: tuple[int, int],
    class_map: Mapping[str, int],
) -> np.ndarray:
    """Validate and load the adjudicated mask, including all reader provenance."""
    mask, _ = _load_mask_artifact_bundle_file(
        artifact,
        data_root=data_root,
        expected_shape=expected_shape,
        class_map=class_map,
    )
    return mask


def validate_mask_artifact_bundle_file(
    artifact: Mapping[str, Any],
    *,
    data_root: str | Path,
    expected_shape: tuple[int, int],
    class_map: Mapping[str, int],
) -> tuple[np.ndarray, list[np.ndarray]]:
    """Return an adjudicated mask and the independently verified reader masks."""
    return _load_mask_artifact_bundle_file(
        artifact,
        data_root=data_root,
        expected_shape=expected_shape,
        class_map=class_map,
    )


def pairwise_mask_reader_agreement(
    reader_masks: list[np.ndarray],
    *,
    class_map: Mapping[str, int],
    valid_pixel_mask: np.ndarray | None = None,
) -> dict[str, Any]:
    """Summarize pairwise reader agreement without exposing reader identifiers."""
    if len(reader_masks) < 2:
        raise MaskDatasetError("MASK_READER_AGREEMENT_REQUIRES_TWO_READERS")
    arrays = [np.asarray(mask) for mask in reader_masks]
    reference_shape = arrays[0].shape
    allowed = {0, *class_map.values()}
    for mask in arrays:
        if mask.ndim != 2 or mask.shape != reference_shape or mask.dtype != np.uint8:
            raise MaskDatasetError("MASK_READER_AGREEMENT_SHAPE_OR_DTYPE_INVALID")
        if not set(int(value) for value in np.unique(mask)) <= allowed:
            raise MaskDatasetError("MASK_READER_AGREEMENT_UNKNOWN_CLASS")
    valid = (
        np.ones(reference_shape, dtype=bool)
        if valid_pixel_mask is None
        else np.asarray(valid_pixel_mask)
    )
    if valid.dtype != np.bool_ or valid.shape != reference_shape or not valid.any():
        raise MaskDatasetError("MASK_READER_AGREEMENT_VALID_PIXEL_MASK_INVALID")
    arrays = [mask[valid] for mask in arrays]
    pair_results = []
    for first_index in range(len(arrays)):
        for second_index in range(first_index + 1, len(arrays)):
            first = arrays[first_index]
            second = arrays[second_index]
            class_metrics: dict[str, dict[str, float | None]] = {}
            for class_name, class_id in class_map.items():
                first_binary = first == class_id
                second_binary = second == class_id
                first_count = int(np.count_nonzero(first_binary))
                second_count = int(np.count_nonzero(second_binary))
                intersection = int(np.count_nonzero(first_binary & second_binary))
                denominator = first_count + second_count
                union = first_count + second_count - intersection
                class_metrics[class_name] = {
                    "dice": (
                        float(2 * intersection / denominator)
                        if denominator else None
                    ),
                    "iou": (
                        float(intersection / union)
                        if union else None
                    ),
                    "reader_1_pixel_count": first_count,
                    "reader_2_pixel_count": second_count,
                }
            pair_results.append({
                "reader_pair_indices": [first_index + 1, second_index + 1],
                "exact_pixel_agreement": float(np.mean(first == second)),
                "class_metrics": class_metrics,
            })
    return {
        "reader_count": len(arrays),
        "pair_count": len(pair_results),
        "unit": "PIXEL_MASK",
        "pairs": pair_results,
        "limitations": [
            "Pairwise mask agreement is descriptive and does not establish annotation validity.",
            "Class-wise Dice/IoU can be undefined when both readers mark no pixels for a class.",
            "Consensus masks still require a frozen adjudication method and provenance record.",
        ],
    }


def adjudicated_mask_reader_agreement(
    adjudicated_mask: np.ndarray,
    reader_masks: list[np.ndarray],
    *,
    class_map: Mapping[str, int],
    valid_pixel_mask: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compare each independent reader mask with the final adjudicated mask."""
    consensus = np.asarray(adjudicated_mask)
    if consensus.ndim != 2 or consensus.dtype != np.uint8:
        raise MaskDatasetError("MASK_ADJUDICATED_AGREEMENT_CONSENSUS_INVALID")
    allowed = {0, *class_map.values()}
    if not set(int(value) for value in np.unique(consensus)) <= allowed:
        raise MaskDatasetError("MASK_ADJUDICATED_AGREEMENT_UNKNOWN_CONSENSUS_CLASS")
    if len(reader_masks) < 2:
        raise MaskDatasetError("MASK_READER_AGREEMENT_REQUIRES_TWO_READERS")
    valid = (
        np.ones(consensus.shape, dtype=bool)
        if valid_pixel_mask is None
        else np.asarray(valid_pixel_mask)
    )
    if valid.dtype != np.bool_ or valid.shape != consensus.shape or not valid.any():
        raise MaskDatasetError("MASK_ADJUDICATED_AGREEMENT_VALID_PIXEL_MASK_INVALID")
    reports = []
    for reader_index, reader_value in enumerate(reader_masks, start=1):
        reader = np.asarray(reader_value)
        if reader.ndim != 2 or reader.dtype != np.uint8 or reader.shape != consensus.shape:
            raise MaskDatasetError("MASK_ADJUDICATED_AGREEMENT_READER_SHAPE_INVALID")
        if not set(int(value) for value in np.unique(reader)) <= allowed:
            raise MaskDatasetError("MASK_ADJUDICATED_AGREEMENT_UNKNOWN_READER_CLASS")
        class_metrics: dict[str, dict[str, float | int | None]] = {}
        for class_name, class_id in class_map.items():
            reference = (consensus == class_id) & valid
            observed = (reader == class_id) & valid
            reference_count = int(np.count_nonzero(reference))
            reader_count = int(np.count_nonzero(observed))
            intersection = int(np.count_nonzero(reference & observed))
            denominator = reference_count + reader_count
            union = reference_count + reader_count - intersection
            class_metrics[class_name] = {
                "dice": float(2 * intersection / denominator) if denominator else None,
                "iou": float(intersection / union) if union else None,
                "adjudicated_pixel_count": reference_count,
                "reader_pixel_count": reader_count,
            }
        reports.append({
            "reader_index": reader_index,
            "exact_pixel_agreement": float(np.mean(consensus[valid] == reader[valid])),
            "class_metrics": class_metrics,
        })
    return {
        "reader_count": len(reader_masks),
        "unit": "PIXEL_MASK",
        "comparison_reference": "FINAL_ADJUDICATED_MASK",
        "reader_comparisons": reports,
        "limitations": [
            "Agreement with the adjudicated mask is descriptive and does not establish annotation validity.",
            "The adjudicated mask is the protocol-defined consensus output, not an independent gold standard.",
        ],
    }


def create_patient_grouped_mask_splits(
    manifest: Mapping[str, Any],
    *,
    seed: int = 20261214,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    test_fraction: float = 0.15,
    minimum_patients: int = 20,
) -> dict[str, Any]:
    """Create deterministic patient splits before any crop, patch or augmentation."""
    errors = validate_mask_manifest_dict(dict(manifest))
    if errors:
        raise MaskDatasetError(";".join(errors))
    fractions = (train_fraction, validation_fraction, test_fraction)
    if (
        not isinstance(seed, int)
        or isinstance(seed, bool)
        or seed < 0
        or any(
            not isinstance(item, (int, float))
            or isinstance(item, bool)
            or not math.isfinite(item)
            or not 0 < item < 1
            for item in fractions
        )
        or (
            all(
                isinstance(item, (int, float))
                and not isinstance(item, bool)
                and math.isfinite(item)
                for item in fractions
            )
            and not math.isclose(sum(fractions), 1.0, rel_tol=0.0, abs_tol=1e-9)
        )
        or not _positive_int(minimum_patients)
    ):
        raise MaskDatasetError("MASK_SPLIT_CONFIGURATION_INVALID")
    patients = sorted({item["patient_group_hmac_sha256"] for item in manifest["images"]})
    if len(patients) < minimum_patients:
        raise MaskDatasetError("INSUFFICIENT_VERIFIED_PATIENTS_FOR_MASK_SPLIT")
    shuffled = list(patients)
    random.Random(seed).shuffle(shuffled)
    count = len(shuffled)
    train_count = max(1, int(round(count * train_fraction)))
    validation_count = max(1, int(round(count * validation_fraction)))
    if train_count + validation_count >= count:
        validation_count = max(1, count - train_count - 1)
    if min(train_count, validation_count, count - train_count - validation_count) < 1:
        raise MaskDatasetError("MASK_SPLIT_HAS_EMPTY_PARTITION")
    splits = {
        "train": sorted(shuffled[:train_count]),
        "validation": sorted(shuffled[train_count:train_count + validation_count]),
        "test": sorted(shuffled[train_count + validation_count:]),
    }
    patient_to_split = {
        patient: name for name, group in splits.items() for patient in group
    }
    target_counts = {
        name: {
            split: {
                "ANNOTATED": 0,
                "KNOWN_NEGATIVE": 0,
                "UNKNOWN": 0,
                "NOT_APPLICABLE": 0,
            }
            for split in splits
        }
        for name in (target["target_id"] for target in manifest["targets"])
    }
    class_counts = {
        name: {
            split: {class_name: 0 for class_name in target["class_map"]}
            for split in splits
        }
        for name, target in (
            (item["target_id"], item) for item in manifest["targets"]
        )
    }
    image_counts = {name: 0 for name in splits}
    for image in manifest["images"]:
        split = patient_to_split[image["patient_group_hmac_sha256"]]
        image_counts[split] += 1
        for annotation in image["target_annotations"]:
            target_id = annotation["target_id"]
            target_counts[target_id][split][annotation["annotation_state"]] += 1
            artifact = annotation["mask_artifact"]
            if annotation["annotation_state"] == "ANNOTATED" and artifact is not None:
                for class_name, count_for_class in artifact["pixel_count_by_class"].items():
                    class_counts[target_id][split][class_name] += count_for_class

    for target_id in target_counts:
        target_spec = next(item for item in manifest["targets"] if item["target_id"] == target_id)
        for split in splits:
            if target_counts[target_id][split]["ANNOTATED"] < 1:
                raise MaskDatasetError(f"MASK_SPLIT_MISSING_ANNOTATED_REFERENCE:{target_id}:{split}")
            for class_name in target_spec["class_map"]:
                if class_counts[target_id][split][class_name] < 1:
                    raise MaskDatasetError(
                        f"MASK_SPLIT_MISSING_CLASS_REFERENCE:{target_id}:{class_name}:{split}"
                    )

    payload = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": manifest["dataset_id"],
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "split_unit": "PATIENT",
        "strategy": "DETERMINISTIC_RANDOM_PATIENT_GROUPED_NO_LABEL_STRATIFICATION_V1",
        "seed": seed,
        "ratios": {
            "train": train_fraction,
            "validation": validation_fraction,
            "test": test_fraction,
        },
        "patient_counts_by_split": {name: len(items) for name, items in splits.items()},
        "image_counts_by_split": image_counts,
        "target_annotation_state_counts": target_counts,
        "target_class_pixel_counts": class_counts,
        "splits": splits,
        "label_fields_used_for_partitioning": [],
        "limitations": [
            "Patient groups are frozen before any patch, crop or augmentation generation.",
            "Unknown and not-applicable target states are not converted to background.",
            "This manifest and split do not establish clinical or external validity.",
        ],
    }
    payload["split_manifest_sha256"] = canonical_sha256(payload)
    return payload


def validate_mask_split(
    split_manifest: Mapping[str, Any],
    mask_manifest: Mapping[str, Any],
) -> list[str]:
    """Verify split hash, patient disjointness, target counts and exact manifest binding."""
    errors = validate_mask_manifest_dict(dict(mask_manifest))
    if errors:
        return errors
    payload = dict(split_manifest)
    declared = payload.pop("split_manifest_sha256", None)
    try:
        calculated = canonical_sha256(payload)
    except (TypeError, ValueError):
        calculated = None
    if not _is_sha256(declared) or calculated != declared:
        return ["MASK_SPLIT_MANIFEST_HASH_MISMATCH"]
    if (
        payload.get("schema_version") != SCHEMA_VERSION
        or payload.get("dataset_id") != mask_manifest["dataset_id"]
        or payload.get("dataset_manifest_sha256") != mask_manifest["manifest_sha256"]
        or payload.get("split_unit") != "PATIENT"
        or payload.get("strategy") != "DETERMINISTIC_RANDOM_PATIENT_GROUPED_NO_LABEL_STRATIFICATION_V1"
        or payload.get("label_fields_used_for_partitioning") != []
    ):
        return ["MASK_SPLIT_DATASET_OR_POLICY_MISMATCH"]
    seed = payload.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        return ["MASK_SPLIT_SEED_INVALID"]
    ratios = payload.get("ratios")
    if (
        not isinstance(ratios, dict)
        or set(ratios) != {"train", "validation", "test"}
        or any(
            not isinstance(item, (int, float))
            or isinstance(item, bool)
            or not math.isfinite(item)
            or not 0 < item < 1
            for item in ratios.values()
        )
        or not math.isclose(sum(ratios.values()), 1.0, rel_tol=0.0, abs_tol=1e-9)
    ):
        return ["MASK_SPLIT_RATIOS_INVALID"]
    splits = payload.get("splits")
    if not isinstance(splits, dict) or set(splits) != {"train", "validation", "test"}:
        return ["MASK_SPLIT_ASSIGNMENTS_INVALID"]
    patient_sets: dict[str, set[str]] = {}
    for name, values in splits.items():
        if (
            not isinstance(values, list)
            or not values
            or any(not _is_sha256(item) for item in values)
            or len(values) != len(set(values))
        ):
            return ["MASK_SPLIT_PATIENT_LIST_INVALID"]
        patient_sets[name] = set(values)
    if (
        patient_sets["train"] & patient_sets["validation"]
        or patient_sets["train"] & patient_sets["test"]
        or patient_sets["validation"] & patient_sets["test"]
    ):
        return ["MASK_PATIENT_LEAKAGE"]
    expected_patients = {
        item["patient_group_hmac_sha256"] for item in mask_manifest["images"]
    }
    if set().union(*patient_sets.values()) != expected_patients:
        return ["MASK_SPLIT_PATIENT_COVERAGE_MISMATCH"]
    declared_patient_counts = payload.get("patient_counts_by_split")
    if declared_patient_counts != {name: len(values) for name, values in patient_sets.items()}:
        return ["MASK_SPLIT_PATIENT_COUNTS_MISMATCH"]
    patient_to_split = {
        patient: split_name
        for split_name, patients_in_split in patient_sets.items()
        for patient in patients_in_split
    }
    image_counts = {name: 0 for name in patient_sets}
    target_state_counts = {
        target["target_id"]: {
            split_name: {state: 0 for state in MASK_STATES}
            for split_name in patient_sets
        }
        for target in mask_manifest["targets"]
    }
    target_class_counts = {
        target["target_id"]: {
            split_name: {class_name: 0 for class_name in target["class_map"]}
            for split_name in patient_sets
        }
        for target in mask_manifest["targets"]
    }
    for image in mask_manifest["images"]:
        split_name = patient_to_split[image["patient_group_hmac_sha256"]]
        image_counts[split_name] += 1
        for annotation in image["target_annotations"]:
            target_id = annotation["target_id"]
            target_state_counts[target_id][split_name][annotation["annotation_state"]] += 1
            artifact = annotation["mask_artifact"]
            if annotation["annotation_state"] == "ANNOTATED" and artifact is not None:
                for class_name, pixel_count in artifact["pixel_count_by_class"].items():
                    target_class_counts[target_id][split_name][class_name] += pixel_count
    if payload.get("image_counts_by_split") != image_counts:
        return ["MASK_SPLIT_IMAGE_COUNTS_MISMATCH"]
    if payload.get("target_annotation_state_counts") != target_state_counts:
        return ["MASK_SPLIT_TARGET_STATE_COUNTS_MISMATCH"]
    if payload.get("target_class_pixel_counts") != target_class_counts:
        return ["MASK_SPLIT_TARGET_CLASS_PIXEL_COUNTS_MISMATCH"]
    for target_id, split_counts in target_state_counts.items():
        target = next(item for item in mask_manifest["targets"] if item["target_id"] == target_id)
        for split_name, states in split_counts.items():
            if states["ANNOTATED"] < 1:
                return [f"MASK_SPLIT_MISSING_ANNOTATED_REFERENCE:{target_id}:{split_name}"]
            for class_name, pixel_count in target_class_counts[target_id][split_name].items():
                if pixel_count < 1:
                    return [
                        f"MASK_SPLIT_MISSING_CLASS_REFERENCE:{target_id}:{class_name}:{split_name}"
                    ]
    return []


def build_mask_split_audit(
    split_manifest: Mapping[str, Any],
    mask_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a deterministic, privacy-minimized audit bound to one exact mask split."""
    errors = validate_mask_split(split_manifest, mask_manifest)
    if errors:
        raise MaskDatasetError(";".join(errors))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "audit_type": "CANONICAL_ADJUDICATED_MASK_SPLIT_AUDIT",
        "status": "PASS",
        "dataset_id": mask_manifest["dataset_id"],
        "dataset_manifest_sha256": mask_manifest["manifest_sha256"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "split_unit": "PATIENT",
        "split_strategy": split_manifest["strategy"],
        "seed": split_manifest["seed"],
        "ratios": split_manifest["ratios"],
        "patient_counts_by_split": split_manifest["patient_counts_by_split"],
        "image_counts_by_split": split_manifest["image_counts_by_split"],
        "target_annotation_state_counts": split_manifest["target_annotation_state_counts"],
        "target_class_pixel_counts": split_manifest["target_class_pixel_counts"],
        "checks": {
            "patient_disjointness": "PASS",
            "patient_coverage_exact": "PASS",
            "no_label_stratification": "PASS",
            "target_reference_coverage": "PASS",
            "class_pixel_coverage_each_split": "PASS",
            "unknown_not_background": "PASS",
            "not_applicable_not_background": "PASS",
            "split_bound_to_mask_manifest": "PASS",
        },
        "patient_identifiers_included": False,
        "image_identifiers_included": False,
        "label_fields_used_for_partitioning": [],
        "limitations": [
            "This audit verifies split construction and metadata consistency, not source rights or clinical validity.",
            "It contains aggregate denominators only and no patient, image, reader or source identifiers.",
            "Class coverage is derived from the adjudicated mask manifest; selected mask bytes are rehashed again at training time.",
        ],
    }
    return {
        **payload,
        "split_audit_sha256": canonical_sha256(payload),
    }


def validate_mask_split_audit(
    split_audit: Mapping[str, Any],
    split_manifest: Mapping[str, Any],
    mask_manifest: Mapping[str, Any],
) -> list[str]:
    """Validate the deterministic audit digest and every split/manifest binding."""
    try:
        expected = build_mask_split_audit(split_manifest, mask_manifest)
    except (MaskDatasetError, TypeError, ValueError):
        return ["MASK_SPLIT_AUDIT_SOURCE_INVALID"]
    if not isinstance(split_audit, Mapping):
        return ["MASK_SPLIT_AUDIT_INVALID"]
    if set(split_audit) != set(expected):
        return ["MASK_SPLIT_AUDIT_FIELDS_INVALID"]
    if split_audit.get("split_audit_sha256") != expected["split_audit_sha256"]:
        return ["MASK_SPLIT_AUDIT_HASH_MISMATCH"]
    if dict(split_audit) != expected:
        return ["MASK_SPLIT_AUDIT_CONTENT_MISMATCH"]
    if split_audit.get("patient_identifiers_included") is not False:
        return ["MASK_SPLIT_AUDIT_PRIVACY_FLAG_INVALID"]
    if split_audit.get("image_identifiers_included") is not False:
        return ["MASK_SPLIT_AUDIT_PRIVACY_FLAG_INVALID"]
    return []

