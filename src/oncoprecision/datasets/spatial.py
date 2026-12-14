"""Canonical, fail-closed spatial detection dataset and patient-split contracts.

Source adapters translate source-specific reader boxes into this format. This
module never infers negatives from missing boxes and never treats study IDs as
patient IDs. It does not load images or train a detector.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import random
import re
from typing import Any, Mapping

SCHEMA_VERSION = "1.0"
MANIFEST_FIELDS = {
    "schema_version",
    "dataset_id",
    "dataset_version",
    "source_domain",
    "intended_use",
    "aime_admission_status",
    "rights_status",
    "aime_record_sha256",
    "cohort_import_manifest_sha256",
    "aime_intake_manifest_sha256",
    "rights_evidence_sha256",
    "deidentification_evidence_sha256",
    "source_coverage_evidence_sha256",
    "source_integrity_status",
    "full_cohort_archive_coverage",
    "patient_identity_status",
    "patient_linkage_evidence_sha256",
    "coordinate_system",
    "coordinate_semantics_verified",
    "coordinate_semantics_evidence_sha256",
    "negative_policy_verified",
    "negative_policy_evidence_sha256",
    "source_manifest_sha256",
    "annotation_manifest_sha256",
    "label_map",
    "images",
    "manifest_sha256",
}
IMAGE_FIELDS = {
    "image_uid",
    "patient_group_hmac_sha256",
    "relative_path",
    "image_sha256",
    "pixel_sha256",
    "width",
    "height",
    "annotation_state",
    "boxes",
    "negative_evidence",
}
BOX_FIELDS = {
    "category_id",
    "bbox_xyxy",
    "annotation_type",
    "annotation_source",
    "reader_count",
}
NEGATIVE_EVIDENCE_FIELDS = {
    "evidence_type",
    "evidence_sha256",
    "policy_id",
}
ANNOTATION_STATES = {"POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"}
_DATASET_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")


class SpatialDatasetError(ValueError):
    """Raised when spatial references, grouping, paths or split contracts fail."""


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SpatialDatasetError("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path: Path, error_code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                SpatialDatasetError("JSON_NONFINITE_VALUE")
            ),
        )
    except SpatialDatasetError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SpatialDatasetError(error_code) from exc
    if not isinstance(value, dict):
        raise SpatialDatasetError(error_code)
    return value


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _safe_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    return not (
        "\x00" in value
        or posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not posix.parts
        or any(part in {"", ".", ".."} for part in posix.parts)
    )


def _validate_label_map(value: Any) -> list[str]:
    if not isinstance(value, dict) or not value:
        return ["LABEL_MAP_INVALID"]
    categories: set[str] = set()
    ids: list[int] = []
    for category, category_id in value.items():
        if not isinstance(category, str) or not category.strip() or category.strip() != category:
            return ["LABEL_MAP_CATEGORY_INVALID"]
        if (
            not isinstance(category_id, int)
            or isinstance(category_id, bool)
            or category_id < 1
        ):
            return ["LABEL_MAP_CATEGORY_ID_INVALID"]
        categories.add(category)
        ids.append(category_id)
    if len(categories) != len(value) or sorted(ids) != list(range(1, len(ids) + 1)):
        return ["LABEL_MAP_IDS_MUST_BE_UNIQUE_AND_CONTIGUOUS_FROM_ONE"]
    return []


def _validate_box(
    box: Any,
    *,
    width: int,
    height: int,
    label_ids: set[int],
) -> list[str]:
    if not isinstance(box, dict) or set(box) != BOX_FIELDS:
        return ["BOX_FIELDS_INVALID"]
    category_id = box.get("category_id")
    if (
        not isinstance(category_id, int)
        or isinstance(category_id, bool)
        or category_id not in label_ids
    ):
        return ["BOX_CATEGORY_ID_UNKNOWN"]
    coords = box.get("bbox_xyxy")
    if (
        not isinstance(coords, list)
        or len(coords) != 4
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for value in coords
        )
    ):
        return ["BOX_COORDINATES_INVALID"]
    x_min, y_min, x_max, y_max = (float(value) for value in coords)
    if not (0 <= x_min < x_max <= width and 0 <= y_min < y_max <= height):
        return ["BOX_OUT_OF_IMAGE_BOUNDS"]
    annotation_type = box.get("annotation_type")
    if annotation_type not in {"READER_ADJUDICATED_BOX", "SOURCE_CURATED_BOX"}:
        return ["BOX_ANNOTATION_TYPE_UNSUPPORTED"]
    if (
        not isinstance(box.get("annotation_source"), str)
        or not box["annotation_source"].strip()
    ):
        return ["BOX_ANNOTATION_SOURCE_MISSING"]
    if annotation_type == "READER_ADJUDICATED_BOX" and not _is_positive_int(
        box.get("reader_count")
    ):
        return ["BOX_READER_COUNT_INVALID"]
    if annotation_type == "SOURCE_CURATED_BOX" and box.get("reader_count") is not None:
        return ["SOURCE_CURATED_BOX_READER_COUNT_MUST_BE_NULL"]
    return []


def validate_spatial_manifest_dict(value: Any) -> list[str]:
    """Validate all source, privacy, reference and annotation-state invariants."""
    if not isinstance(value, dict) or set(value) != MANIFEST_FIELDS:
        return ["SPATIAL_MANIFEST_FIELDS_INVALID"]
    errors: list[str] = []
    if value.get("schema_version") != SCHEMA_VERSION:
        errors.append("SPATIAL_SCHEMA_VERSION_UNSUPPORTED")
    for key in ("dataset_id", "dataset_version", "source_domain"):
        if not isinstance(value.get(key), str) or not value[key].strip():
            errors.append(f"{key.upper()}_INVALID")
    dataset_id = value.get("dataset_id")
    dataset_version = value.get("dataset_version")
    if isinstance(dataset_id, str) and not _DATASET_TOKEN_RE.fullmatch(dataset_id):
        errors.append("DATASET_ID_UNSAFE")
    if isinstance(dataset_version, str) and not _DATASET_TOKEN_RE.fullmatch(dataset_version):
        errors.append("DATASET_VERSION_UNSAFE")
    if value.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        errors.append("INTENDED_USE_INVALID")
    for key in ("aime_admission_status", "rights_status"):
        if value.get(key) != "ACCEPTED":
            errors.append(f"{key.upper()}_NOT_ACCEPTED")
    if not _is_sha256(value.get("aime_record_sha256")):
        errors.append("AIME_RECORD_HASH_INVALID")
    if not _is_sha256(value.get("rights_evidence_sha256")):
        errors.append("RIGHTS_EVIDENCE_HASH_INVALID")
    if value.get("source_integrity_status") != "VERIFIED":
        errors.append("SOURCE_INTEGRITY_NOT_VERIFIED")
    if value.get("full_cohort_archive_coverage") is not True:
        errors.append("FULL_COHORT_ARCHIVE_COVERAGE_REQUIRED")
    if value.get("patient_identity_status") != "VERIFIED":
        errors.append("VERIFIED_PATIENT_IDENTITY_REQUIRED")
    if not _is_sha256(value.get("patient_linkage_evidence_sha256")):
        errors.append("PATIENT_LINKAGE_EVIDENCE_HASH_INVALID")
    if value.get("coordinate_system") != "SOURCE_PIXEL_XYXY":
        errors.append("COORDINATE_SYSTEM_UNSUPPORTED")
    if value.get("coordinate_semantics_verified") is not True:
        errors.append("COORDINATE_SEMANTICS_NOT_VERIFIED")
    if not _is_sha256(value.get("coordinate_semantics_evidence_sha256")):
        errors.append("COORDINATE_SEMANTICS_EVIDENCE_HASH_INVALID")
    if value.get("negative_policy_verified") is not True:
        errors.append("NEGATIVE_POLICY_NOT_VERIFIED")
    if not _is_sha256(value.get("negative_policy_evidence_sha256")):
        errors.append("NEGATIVE_POLICY_EVIDENCE_HASH_INVALID")
    if not _is_sha256(value.get("source_manifest_sha256")):
        errors.append("SOURCE_MANIFEST_HASH_INVALID")
    if not _is_sha256(value.get("annotation_manifest_sha256")):
        errors.append("ANNOTATION_MANIFEST_HASH_INVALID")
    errors.extend(_validate_label_map(value.get("label_map")))
    images = value.get("images")
    if not isinstance(images, list) or not images:
        errors.append("SPATIAL_IMAGE_LIST_MISSING")
    if errors:
        return errors
    label_ids = set(value["label_map"].values())
    seen_uids: set[str] = set()
    seen_content: set[str] = set()
    for index, image in enumerate(images):
        prefix = f"IMAGE_{index}"
        if not isinstance(image, dict) or set(image) != IMAGE_FIELDS:
            errors.append(f"{prefix}_FIELDS_INVALID")
            continue
        for key in ("image_uid", "image_sha256", "pixel_sha256", "patient_group_hmac_sha256"):
            if not _is_sha256(image.get(key)):
                errors.append(f"{prefix}_{key.upper()}_INVALID")
        if image.get("image_uid") in seen_uids:
            errors.append(f"{prefix}_DUPLICATE_IMAGE_UID")
        seen_uids.add(image.get("image_uid"))
        if image.get("image_sha256") in seen_content:
            errors.append(f"{prefix}_DUPLICATE_IMAGE_CONTENT")
        seen_content.add(image.get("image_sha256"))
        if not _safe_relative_path(image.get("relative_path")):
            errors.append(f"{prefix}_RELATIVE_PATH_UNSAFE")
        width, height = image.get("width"), image.get("height")
        if not _is_positive_int(width) or not _is_positive_int(height):
            errors.append(f"{prefix}_DIMENSIONS_INVALID")
            continue
        state = image.get("annotation_state")
        boxes = image.get("boxes")
        negative = image.get("negative_evidence")
        if not isinstance(state, str) or state not in ANNOTATION_STATES or not isinstance(boxes, list):
            errors.append(f"{prefix}_ANNOTATION_STATE_INVALID")
            continue
        for box in boxes:
            box_errors = _validate_box(
                box,
                width=width,
                height=height,
                label_ids=label_ids,
            )
            errors.extend(f"{prefix}_{error}" for error in box_errors)
        if state == "POSITIVE":
            if not boxes or negative is not None:
                errors.append(f"{prefix}_POSITIVE_REQUIRES_BOXES_AND_NO_NEGATIVE_EVIDENCE")
        elif state == "KNOWN_NEGATIVE":
            if boxes or not isinstance(negative, dict) or set(negative) != NEGATIVE_EVIDENCE_FIELDS:
                errors.append(f"{prefix}_KNOWN_NEGATIVE_EVIDENCE_INVALID")
            elif (
                not isinstance(negative.get("evidence_type"), str)
                or not negative["evidence_type"].strip()
                or not _is_sha256(negative.get("evidence_sha256"))
                or not isinstance(negative.get("policy_id"), str)
                or not negative["policy_id"].strip()
            ):
                errors.append(f"{prefix}_KNOWN_NEGATIVE_EVIDENCE_INVALID")
        elif state == "UNKNOWN":
            if boxes or negative is not None:
                errors.append(f"{prefix}_UNKNOWN_MUST_NOT_HAVE_REFERENCE_OR_NEGATIVE_EVIDENCE")
    declared_hash = value.get("manifest_sha256")
    payload = {key: item for key, item in value.items() if key != "manifest_sha256"}
    try:
        calculated_hash = canonical_sha256(payload)
    except (TypeError, ValueError):
        calculated_hash = None
    if not _is_sha256(declared_hash) or calculated_hash != declared_hash:
        errors.append("SPATIAL_MANIFEST_HASH_MISMATCH")
    return errors


def load_spatial_manifest(path: str | Path) -> dict[str, Any]:
    """Load and validate a canonical spatial manifest without opening any images."""
    value = _read_json(Path(path).expanduser().resolve(strict=True), "SPATIAL_MANIFEST_UNREADABLE")
    errors = validate_spatial_manifest_dict(value)
    if errors:
        raise SpatialDatasetError(";".join(errors))
    return value


def validate_spatial_image_file(
    image: Mapping[str, Any],
    *,
    data_root: str | Path,
    verify_hash: bool = True,
) -> Path:
    """Resolve a single selected image inside its data root and optionally verify bytes."""
    if not _safe_relative_path(image.get("relative_path")):
        raise SpatialDatasetError("IMAGE_RELATIVE_PATH_UNSAFE")
    root = Path(data_root).expanduser().resolve(strict=True)
    candidate = root.joinpath(*PurePosixPath(str(image["relative_path"])).parts)
    current = root
    for part in PurePosixPath(str(image["relative_path"])).parts:
        current = current / part
        if current.is_symlink():
            raise SpatialDatasetError("IMAGE_PATH_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise SpatialDatasetError("IMAGE_PATH_OUTSIDE_ROOT_OR_MISSING") from exc
    if not resolved.is_file():
        raise SpatialDatasetError("IMAGE_PATH_NOT_FILE")
    if verify_hash and sha256_file(resolved) != image["image_sha256"]:
        raise SpatialDatasetError("IMAGE_SOURCE_HASH_MISMATCH")
    return resolved


def create_patient_grouped_detection_splits(
    manifest: Mapping[str, Any],
    *,
    seed: int = 20261214,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    test_fraction: float = 0.15,
    minimum_patients: int = 20,
) -> dict[str, Any]:
    """Create a deterministic split over verified patient HMACs without label stratification."""
    errors = validate_spatial_manifest_dict(dict(manifest))
    if errors:
        raise SpatialDatasetError(";".join(errors))
    fractions = (train_fraction, validation_fraction, test_fraction)
    if (
        not isinstance(seed, int)
        or isinstance(seed, bool)
        or seed < 0
        or any(not math.isfinite(x) or not 0 < x < 1 for x in fractions)
        or not math.isclose(sum(fractions), 1.0, rel_tol=0.0, abs_tol=1e-9)
        or not _is_positive_int(minimum_patients)
    ):
        raise SpatialDatasetError("DETECTION_SPLIT_CONFIGURATION_INVALID")
    patients = sorted({image["patient_group_hmac_sha256"] for image in manifest["images"]})
    if len(patients) < minimum_patients:
        raise SpatialDatasetError("INSUFFICIENT_VERIFIED_PATIENTS_FOR_DETECTION_SPLIT")
    shuffled = list(patients)
    random.Random(seed).shuffle(shuffled)
    count = len(shuffled)
    train_count = max(1, int(round(count * train_fraction)))
    validation_count = max(1, int(round(count * validation_fraction)))
    if train_count + validation_count >= count:
        validation_count = max(1, count - train_count - 1)
    test_count = count - train_count - validation_count
    if min(train_count, validation_count, test_count) < 1:
        raise SpatialDatasetError("DETECTION_SPLIT_HAS_EMPTY_PARTITION")
    splits = {
        "train": sorted(shuffled[:train_count]),
        "validation": sorted(shuffled[train_count:train_count + validation_count]),
        "test": sorted(shuffled[train_count + validation_count:]),
    }
    patient_to_split = {
        patient: split
        for split, patients_in_split in splits.items()
        for patient in patients_in_split
    }
    image_counts = {split: 0 for split in splits}
    annotation_counts = {
        split: {state: 0 for state in ANNOTATION_STATES}
        for split in splits
    }
    usable_counts = {split: 0 for split in splits}
    class_box_counts = {
        split: {category: 0 for category in manifest["label_map"]}
        for split in splits
    }
    category_by_id = {
        category_id: category
        for category, category_id in manifest["label_map"].items()
    }
    for image in manifest["images"]:
        split = patient_to_split[image["patient_group_hmac_sha256"]]
        image_counts[split] += 1
        annotation_counts[split][image["annotation_state"]] += 1
        if image["annotation_state"] in {"POSITIVE", "KNOWN_NEGATIVE"}:
            usable_counts[split] += 1
        for box in image["boxes"]:
            category_box = category_by_id[box["category_id"]]
            class_box_counts[split][category_box] += 1
    if usable_counts["train"] < 2 or usable_counts["validation"] < 1:
        raise SpatialDatasetError("INSUFFICIENT_TRAIN_OR_VALIDATION_REFERENCE_IMAGES")
    for split, states in annotation_counts.items():
        if states["POSITIVE"] < 1:
            raise SpatialDatasetError(f"DETECTION_SPLIT_MISSING_POSITIVE_REFERENCE:{split}")
        if states["KNOWN_NEGATIVE"] < 1:
            raise SpatialDatasetError(f"DETECTION_SPLIT_MISSING_EXPLICIT_NEGATIVE_REFERENCE:{split}")
        for category, count_for_class in class_box_counts[split].items():
            if count_for_class < 1:
                raise SpatialDatasetError(
                    f"DETECTION_SPLIT_MISSING_CLASS_REFERENCE:{split}:{category}"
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
        "patient_counts_by_split": {
            split: len(items) for split, items in splits.items()
        },
        "image_counts_by_split": image_counts,
        "annotation_state_counts_by_split": annotation_counts,
        "usable_reference_image_counts_by_split": usable_counts,
        "positive_box_counts_by_class_and_split": class_box_counts,
        "unknown_images_excluded_from_loss_and_metrics": sum(
            values["UNKNOWN"] for values in annotation_counts.values()
        ),
        "splits": splits,
        "label_fields_used_for_partitioning": [],
        "limitations": [
            "The split groups by the manifest's verified patient HMAC; study/exam identifiers are not accepted as patient grouping.",
            "Images with UNKNOWN annotation state are excluded from training loss and reference-based evaluation, never treated as negative.",
            "Split generation is not detector training and does not establish reference quality.",
        ],
    }
    payload["split_manifest_sha256"] = canonical_sha256(payload)
    return payload


def validate_detection_split(
    split_manifest: Mapping[str, Any],
    spatial_manifest: Mapping[str, Any],
) -> list[str]:
    """Validate the exact patient partition and full image/patient coverage."""
    errors = validate_spatial_manifest_dict(dict(spatial_manifest))
    if errors:
        return errors
    payload = dict(split_manifest)
    declared = payload.pop("split_manifest_sha256", None)
    try:
        calculated_hash = canonical_sha256(payload)
    except (TypeError, ValueError):
        calculated_hash = None
    if not _is_sha256(declared) or calculated_hash != declared:
        return ["DETECTION_SPLIT_MANIFEST_HASH_MISMATCH"]
    if (
        payload.get("schema_version") != SCHEMA_VERSION
        or payload.get("dataset_id") != spatial_manifest["dataset_id"]
        or payload.get("dataset_manifest_sha256") != spatial_manifest["manifest_sha256"]
        or payload.get("split_unit") != "PATIENT"
        or payload.get("strategy") != "DETERMINISTIC_RANDOM_PATIENT_GROUPED_NO_LABEL_STRATIFICATION_V1"
        or payload.get("label_fields_used_for_partitioning") != []
    ):
        return ["DETECTION_SPLIT_DATASET_OR_UNIT_MISMATCH"]
    if (
        not isinstance(payload.get("seed"), int)
        or isinstance(payload.get("seed"), bool)
        or payload["seed"] < 0
    ):
        return ["DETECTION_SPLIT_SEED_INVALID"]
    ratios = payload.get("ratios")
    if (
        not isinstance(ratios, dict)
        or set(ratios) != {"train", "validation", "test"}
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or not 0 < value < 1
            for value in ratios.values()
        )
        or not math.isclose(sum(ratios.values()), 1.0, rel_tol=0.0, abs_tol=1e-9)
    ):
        return ["DETECTION_SPLIT_RATIOS_INVALID"]
    splits = payload.get("splits")
    if not isinstance(splits, dict) or set(splits) != {"train", "validation", "test"}:
        return ["DETECTION_SPLIT_ASSIGNMENTS_INVALID"]
    sets: dict[str, set[str]] = {}
    for name, values in splits.items():
        if (
            not isinstance(values, list)
            or not values
            or any(not _is_sha256(item) for item in values)
            or len(values) != len(set(values))
        ):
            return ["DETECTION_SPLIT_PATIENT_LIST_INVALID"]
        sets[name] = set(values)
    if (
        sets["train"] & sets["validation"]
        or sets["train"] & sets["test"]
        or sets["validation"] & sets["test"]
    ):
        return ["DETECTION_PATIENT_LEAKAGE"]
    expected = {image["patient_group_hmac_sha256"] for image in spatial_manifest["images"]}
    actual = set().union(*sets.values())
    if actual != expected:
        return ["DETECTION_SPLIT_PATIENT_COVERAGE_MISMATCH"]
    declared_counts = payload.get("patient_counts_by_split")
    if declared_counts != {name: len(values) for name, values in sets.items()}:
        return ["DETECTION_SPLIT_PATIENT_COUNTS_MISMATCH"]
    patient_to_split = {
        patient: split_name
        for split_name, patient_ids in sets.items()
        for patient in patient_ids
    }
    image_counts = {name: 0 for name in sets}
    annotation_counts = {
        name: {state: 0 for state in ANNOTATION_STATES}
        for name in sets
    }
    usable_counts = {name: 0 for name in sets}
    class_box_counts = {
        name: {category: 0 for category in spatial_manifest["label_map"]}
        for name in sets
    }
    category_by_id = {
        category_id: category
        for category, category_id in spatial_manifest["label_map"].items()
    }
    for image in spatial_manifest["images"]:
        split_name = patient_to_split[image["patient_group_hmac_sha256"]]
        image_counts[split_name] += 1
        annotation_state = image["annotation_state"]
        annotation_counts[split_name][annotation_state] += 1
        if annotation_state in {"POSITIVE", "KNOWN_NEGATIVE"}:
            usable_counts[split_name] += 1
        for box in image["boxes"]:
            category_box = category_by_id[box["category_id"]]
            class_box_counts[split_name][category_box] += 1
    if payload.get("image_counts_by_split") != image_counts:
        return ["DETECTION_SPLIT_IMAGE_COUNTS_MISMATCH"]
    if payload.get("annotation_state_counts_by_split") != annotation_counts:
        return ["DETECTION_SPLIT_ANNOTATION_COUNTS_MISMATCH"]
    if payload.get("usable_reference_image_counts_by_split") != usable_counts:
        return ["DETECTION_SPLIT_USABLE_REFERENCE_COUNTS_MISMATCH"]
    if payload.get("positive_box_counts_by_class_and_split") != class_box_counts:
        return ["DETECTION_SPLIT_CLASS_BOX_COUNTS_MISMATCH"]
    for split_name, class_counts in class_box_counts.items():
        if any(count < 1 for count in class_counts.values()):
            return [f"DETECTION_SPLIT_CLASS_REFERENCE_INVALID:{split_name}"]
    unknown_count = sum(
        counts["UNKNOWN"] for counts in annotation_counts.values()
    )
    if payload.get("unknown_images_excluded_from_loss_and_metrics") != unknown_count:
        return ["DETECTION_SPLIT_UNKNOWN_IMAGE_COUNT_MISMATCH"]
    for split_name, counts in annotation_counts.items():
        if counts["POSITIVE"] < 1 or counts["KNOWN_NEGATIVE"] < 1:
            return [f"DETECTION_SPLIT_REFERENCE_COVERAGE_INVALID:{split_name}"]
    return []
