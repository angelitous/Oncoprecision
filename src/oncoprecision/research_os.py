"""Strict P0 contracts for OncoPrecision's Research Operating System."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
from typing import Any

SCHEMA_VERSION = "1.0"
EVIDENCE_REGISTRY_ID = "ONCOPRECISION-EVIDENCE-REGISTRY"
EVIDENCE_TYPES = {"ARTICLE", "STANDARD", "DATASET", "DOCUMENTATION", "INTERNAL_IMPLEMENTATION", "MEASUREMENT"}
EVIDENCE_LEVELS = {"VERIFIED", "SUPPORTED", "HYPOTHESIS"}
PATHWAY_STATUSES = {"DRAFT", "READY_FOR_IMPLEMENTATION", "BLOCKED", "RETIRED"}
PROTOCOL_STATUSES = {"DRAFT", "READY_FOR_REVIEW", "PREREGISTERED", "FROZEN"}
DATA_SCOPES = {"SYNTHETIC_SOFTWARE_FIXTURES", "RESEARCH_COHORT", "PHANTOM_MEASUREMENTS"}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ResearchOSValidationError(ValueError):
    """Raised when a Research OS artifact cannot be parsed or validated."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ResearchOSValidationError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ResearchOSValidationError(f"Non-finite JSON value is not permitted: {value}")


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResearchOSValidationError(f"Unable to read {label}.") from exc
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (json.JSONDecodeError, ResearchOSValidationError) as exc:
        raise ResearchOSValidationError(
            f"{label} is not strict JSON ({type(exc).__name__})."
        ) from exc
    if not isinstance(value, dict):
        raise ResearchOSValidationError(f"{label} root must be an object.")
    return value


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _safe_repository_file(reference: Any, root: Path) -> bool:
    if not _is_text(reference) or "\\" in reference:
        return False
    relative = PurePosixPath(reference)
    if relative.is_absolute() or not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        return False
    candidate = root.joinpath(*relative.parts)
    try:
        candidate.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return candidate.is_file()


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _is_commit(value: Any) -> bool:
    return isinstance(value, str) and _COMMIT_RE.fullmatch(value) is not None


def _require_fields(value: Any, expected: set[str], label: str, errors: list[str]) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object.")
        return False
    missing = sorted(expected - set(value))
    unknown = sorted(set(value) - expected)
    if missing:
        errors.append(f"{label} is missing fields: {', '.join(missing)}.")
    if unknown:
        errors.append(f"{label} has unknown fields: {', '.join(unknown)}.")
    return not missing and not unknown


def _require_text(value: Any, label: str, errors: list[str]) -> None:
    if not _is_text(value):
        errors.append(f"{label} must be a non-empty string.")


def _require_string_list(value: Any, label: str, errors: list[str], *, allow_empty: bool = False) -> None:
    valid = isinstance(value, list)
    if valid:
        valid = (allow_empty or bool(value)) and all(_is_text(item) for item in value)
        if valid:
            valid = len(value) == len(set(value))
    if not valid:
        errors.append(f"{label} must be a unique array of non-empty strings.")


def _validate_repository_paths(
    values: Any, label: str, root: Path, errors: list[str]
) -> None:
    _require_string_list(values, label, errors)
    if isinstance(values, list):
        for item in values:
            if _is_text(item) and not _safe_repository_file(item, root):
                errors.append(f"{label} contains a missing or unsafe repository path.")


def _validate_evidence_registry(
    value: dict[str, Any], root: Path, errors: list[str]
) -> set[str]:
    if not _require_fields(value, {"schema_version", "registry_id", "evidence"}, "evidence_registry", errors):
        return set()
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("evidence_registry.schema_version is unsupported.")
    if value["registry_id"] != EVIDENCE_REGISTRY_ID:
        errors.append("evidence_registry.registry_id is invalid.")
    records = value["evidence"]
    if not isinstance(records, list) or not records:
        errors.append("evidence_registry.evidence must contain at least one record.")
        return set()
    fields = {
        "evidence_id", "source_type", "title", "reference", "source_version",
        "claim", "scope", "evidence_level", "reviewed_on", "reviewer_role", "limitations",
    }
    identifiers: set[str] = set()
    for index, item in enumerate(records):
        label = f"evidence_registry.evidence[{index}]"
        if not _require_fields(item, fields, label, errors):
            continue
        evidence_id = item["evidence_id"]
        if not _is_text(evidence_id) or _SLUG_RE.fullmatch(evidence_id) is None:
            errors.append(f"{label}.evidence_id must be kebab-case.")
        elif evidence_id in identifiers:
            errors.append(f"{label}.evidence_id is duplicated.")
        else:
            identifiers.add(evidence_id)
        for key in ("title", "reference", "source_version", "claim", "scope", "reviewed_on", "reviewer_role"):
            _require_text(item[key], f"{label}.{key}", errors)
        source_type = item["source_type"]
        if not isinstance(source_type, str) or source_type not in EVIDENCE_TYPES:
            errors.append(f"{label}.source_type is unsupported.")
        if not isinstance(item["evidence_level"], str) or item["evidence_level"] not in EVIDENCE_LEVELS:
            errors.append(f"{label}.evidence_level is unsupported.")
        _require_string_list(item["limitations"], f"{label}.limitations", errors)
        try:
            date.fromisoformat(item["reviewed_on"])
        except (TypeError, ValueError):
            errors.append(f"{label}.reviewed_on must use ISO YYYY-MM-DD.")
        if source_type == "INTERNAL_IMPLEMENTATION":
            if not _safe_repository_file(item["reference"], root):
                errors.append(f"{label}.reference must resolve to a safe repository file.")
            if not _is_commit(item["source_version"]):
                errors.append(f"{label}.source_version must be a full source commit SHA.")
        elif not (
            _is_text(item["reference"])
            and item["reference"].strip().lower().startswith(("https://", "http://", "doi:"))
        ):
            errors.append(f"{label}.reference must be an HTTP(S) or DOI reference.")
    return identifiers


def _validate_pathway(
    value: dict[str, Any],
    evidence_ids: set[str],
    root: Path,
    module_evidence: dict[str, set[str]],
    errors: list[str],
) -> str | None:
    fields = {
        "schema_version", "pathway_id", "title", "status", "research_question", "problem",
        "population_image_domain", "intended_use", "mechanism", "observable_data", "method",
        "expected_outputs", "downstream_consumers", "dependencies", "failure_modes",
        "acceptance_criteria", "evidence_ids", "validation_matrix_module_id",
        "source_paths", "test_paths", "limitations",
    }
    if not _require_fields(value, fields, "pathway", errors):
        return None
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("pathway.schema_version is unsupported.")
    identifier = value["pathway_id"]
    if not _is_text(identifier) or _SLUG_RE.fullmatch(identifier) is None:
        errors.append("pathway.pathway_id must be kebab-case.")
        identifier = None
    for key in ("title", "research_question", "problem", "population_image_domain", "mechanism", "method", "validation_matrix_module_id"):
        _require_text(value[key], f"pathway.{key}", errors)
    if value["intended_use"] != "RETROSPECTIVE_RESEARCH_ONLY":
        errors.append("pathway.intended_use must remain RETROSPECTIVE_RESEARCH_ONLY.")
    if not isinstance(value["status"], str) or value["status"] not in PATHWAY_STATUSES:
        errors.append("pathway.status is unsupported.")
    for key in ("observable_data", "expected_outputs", "downstream_consumers", "failure_modes", "acceptance_criteria", "evidence_ids", "limitations"):
        _require_string_list(value[key], f"pathway.{key}", errors)
    _require_string_list(value["dependencies"], "pathway.dependencies", errors, allow_empty=True)
    refs = value["evidence_ids"]
    if isinstance(refs, list) and all(isinstance(ref, str) for ref in refs):
        if set(refs) - evidence_ids:
            errors.append("pathway.evidence_ids contains unresolved evidence references.")
    module_id = value["validation_matrix_module_id"]
    if _is_text(module_id) and module_id not in module_evidence:
        errors.append("pathway.validation_matrix_module_id is absent from the master matrix.")
    _validate_repository_paths(value["source_paths"], "pathway.source_paths", root, errors)
    _validate_repository_paths(value["test_paths"], "pathway.test_paths", root, errors)
    if _is_text(module_id) and module_id in module_evidence:
        paths = value["source_paths"] if isinstance(value["source_paths"], list) else []
        tests = value["test_paths"] if isinstance(value["test_paths"], list) else []
        if all(isinstance(path, str) for path in paths + tests):
            if not set(paths + tests).issubset(module_evidence[module_id]):
                errors.append("pathway source/test paths are not all declared in the validation matrix.")
    return identifier if isinstance(identifier, str) else None


def compute_protocol_sha256(value: dict[str, Any]) -> str:
    """Hash protocol content independently of its hash and linked freeze receipt."""
    payload = {
        key: item
        for key, item in value.items()
        if key not in {"protocol_sha256", "freeze_record_sha256"}
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _validate_detection_protocol_extension(
    value: dict[str, Any],
    errors: list[str],
) -> None:
    """Validate the detector-only model/training/evaluation extension."""
    dataset_id = value.get("dataset_id")
    if not _is_text(dataset_id) or _SLUG_RE.fullmatch(dataset_id) is None:
        errors.append("detection protocol.dataset_id must be a kebab-case identifier.")
    freeze_hash = value.get("freeze_record_sha256")
    if freeze_hash is not None and not _is_sha256(freeze_hash):
        errors.append("detection protocol.freeze_record_sha256 must be SHA-256 or null.")
    if value.get("status") == "DRAFT" and (
        value.get("freeze_record_reference") is not None or freeze_hash is not None
    ):
        errors.append("A DRAFT detection protocol cannot include freeze-record references or hashes.")
    if value.get("status") in {"PREREGISTERED", "FROZEN"} and (
        not _is_sha256(freeze_hash)
        or not _is_text(value.get("freeze_record_reference"))
    ):
        errors.append("A preregistered/frozen detection protocol requires a hash-linked freeze record.")

    model = value.get("model")
    required_model = {
        "family", "pretrained_weights", "min_size", "max_size",
        "max_detections_per_image", "input_channels", "input_representation",
        "intensity_normalization", "roi_policy", "box_score_thresh", "box_nms_thresh", "rpn_nms_thresh",
    }
    if not isinstance(model, dict) or set(model) != required_model:
        errors.append("detection protocol.model has invalid fields.")
    else:
        if model.get("family") != "FASTER_RCNN_MOBILENET_V3_LARGE_FPN":
            errors.append("detection protocol.model.family is unsupported.")
        if model.get("pretrained_weights") is not None:
            errors.append("detection protocol must not load unpinned pretrained weights.")
        integer_model_values: dict[str, int] = {}
        for key, minimum in (("min_size", 256), ("max_size", 256), ("max_detections_per_image", 1)):
            item = model.get(key)
            if not isinstance(item, int) or isinstance(item, bool) or item < minimum:
                errors.append(f"detection protocol.model.{key} is invalid.")
            else:
                integer_model_values[key] = item
        if (
            "max_size" in integer_model_values
            and "min_size" in integer_model_values
            and integer_model_values["max_size"] < integer_model_values["min_size"]
        ):
            errors.append("detection protocol.model.max_size is below min_size.")
        if model.get("input_channels") != 3 or model.get("roi_policy") != "FULL_FIELD_NO_ROI_SUPPRESSION":
            errors.append("detection protocol model input/ROI policy is unsupported.")
        for key in ("box_score_thresh", "box_nms_thresh", "rpn_nms_thresh"):
            item = model.get(key)
            if not isinstance(item, (int, float)) or isinstance(item, bool) or not 0 < item < 1:
                errors.append(f"detection protocol.model.{key} must be between zero and one.")
        if model.get("input_representation") != "MONOCHROME_NORMALIZED_TO_RGB_CHANNELS":
            errors.append("detection protocol.model.input_representation is unsupported.")
        if model.get("intensity_normalization") != (
            "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
        ):
            errors.append("detection protocol.model.intensity_normalization is unsupported.")

    training = value.get("training")
    required_training = {
        "max_epochs", "patience", "batch_size", "seed", "learning_rate",
        "momentum", "weight_decay", "gradient_clip_norm", "optimizer",
        "scheduler", "num_workers",
    }
    if not isinstance(training, dict) or set(training) != required_training:
        errors.append("detection protocol.training has invalid fields.")
    else:
        for key in ("max_epochs", "patience", "batch_size"):
            item = training.get(key)
            if not isinstance(item, int) or isinstance(item, bool) or item < 1:
                errors.append(f"detection protocol.training.{key} must be a positive integer.")
        seed = training.get("seed")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
            errors.append("detection protocol.training.seed must be a non-negative integer.")
        for key in ("learning_rate", "momentum", "weight_decay", "gradient_clip_norm"):
            item = training.get(key)
            if not isinstance(item, (int, float)) or isinstance(item, bool) or not math.isfinite(item):
                errors.append(f"detection protocol.training.{key} must be finite.")
        if training.get("optimizer") != "SGD" or training.get("scheduler") != "NONE" or training.get("num_workers") != 0:
            errors.append("detection protocol optimizer/loader policy is unsupported.")

    evaluation = value.get("evaluation")
    required_evaluation = {
        "score_thresholds", "iou_thresholds", "primary_iou_threshold",
        "fp_per_image_targets", "patient_cluster_bootstrap_draws",
        "checkpoint_selection", "threshold_selection",
    }
    if not isinstance(evaluation, dict) or set(evaluation) != required_evaluation:
        errors.append("detection protocol.evaluation has invalid fields.")
    else:
        numeric_lists: dict[str, list[float]] = {}
        for key in ("score_thresholds", "iou_thresholds", "fp_per_image_targets"):
            items = evaluation.get(key)
            if not isinstance(items, list) or not items:
                errors.append(f"detection protocol.evaluation.{key} must be a non-empty array.")
                continue
            if any(
                not isinstance(item, (int, float))
                or isinstance(item, bool)
                or not math.isfinite(item)
                for item in items
            ):
                errors.append(f"detection protocol.evaluation.{key} must contain finite numbers.")
                continue
            numeric_lists[key] = [float(item) for item in items]
        scores = numeric_lists.get("score_thresholds")
        if scores is not None and (
            scores != sorted(set(scores)) or any(not 0 <= item <= 1 for item in scores)
        ):
            errors.append("detection protocol score thresholds must be sorted unique values in [0, 1].")
        ious = numeric_lists.get("iou_thresholds")
        if ious is not None and (
            ious != sorted(set(ious)) or any(not 0 < item <= 1 for item in ious)
        ):
            errors.append("detection protocol IoU thresholds must be sorted unique values in (0, 1].")
        fp_targets = numeric_lists.get("fp_per_image_targets")
        if fp_targets is not None and (
            fp_targets != sorted(set(fp_targets)) or any(item <= 0 for item in fp_targets)
        ):
            errors.append("detection protocol FP/image targets must be sorted unique positive values.")
        primary_iou = evaluation.get("primary_iou_threshold")
        if (
            not isinstance(primary_iou, (int, float))
            or isinstance(primary_iou, bool)
            or not math.isfinite(primary_iou)
            or ious is None
            or float(primary_iou) not in ious
        ):
            errors.append("detection protocol primary IoU is not a declared threshold.")
        draws = evaluation.get("patient_cluster_bootstrap_draws")
        if not isinstance(draws, int) or isinstance(draws, bool) or draws < 100:
            errors.append("detection protocol patient-cluster bootstrap requires at least 100 draws.")
        if evaluation.get("checkpoint_selection") != "MACRO_MEAN_SENSITIVITY_AT_PREDECLARED_FP_PER_IMAGE_TARGETS":
            errors.append("detection protocol checkpoint-selection policy is unsupported.")
        if evaluation.get("threshold_selection") != "VALIDATION_ONLY":
            errors.append("detection protocol threshold-selection policy must use validation only.")


def _validate_mask_protocol_extension(
    value: dict[str, Any],
    errors: list[str],
) -> None:
    """Validate a task-specific U-Net protocol without mixing mask target families."""
    expected = {
        "roi-anatomy-segmentation": {
            "pathway": "roi-anatomy",
            "family": "ANATOMICAL_MASKS",
            "targets": {"whole_breast", "pectoral_muscle"},
            "class_maps": {
                "whole_breast": {"BREAST": 1},
                "pectoral_muscle": {"PECTORAL": 1},
            },
        },
        "bcqe-supervised-tissue-segmentation": {
            "pathway": "bcqe-composition",
            "family": "TISSUE_COMPONENTS",
            "targets": {"tissue_components"},
            "class_maps": {
                "tissue_components": {
                    "ADIPOSE": 1,
                    "FIBROGLANDULAR": 2,
                    "OTHER": 3,
                    "UNCERTAIN": 4,
                },
            },
        },
        "lesion-segmentation": {
            "pathway": "full-field-detection",
            "family": "LESION_CONTOURS",
            "targets": {"lesion_contours"},
            "class_maps": {"lesion_contours": {"LESION": 1}},
        },
    }
    task_id = value.get("target_task_id")
    spec = expected.get(task_id) if isinstance(task_id, str) else None
    if spec is None:
        errors.append("mask protocol target_task_id is unsupported.")
        return
    dataset_id = value.get("dataset_id")
    if not _is_text(dataset_id) or _SLUG_RE.fullmatch(dataset_id) is None:
        errors.append("mask protocol.dataset_id must be a kebab-case identifier.")
    if value.get("pathway_id") != spec["pathway"] or value.get("target_family") != spec["family"]:
        errors.append("mask protocol pathway/target family does not match the task.")
    target_id = value.get("target_id")
    if not isinstance(target_id, str) or target_id not in spec["targets"]:
        errors.append("mask protocol.target_id does not match the task-specific target catalogue.")
    class_map = value.get("class_map")
    if (
        not isinstance(class_map, dict)
        or not class_map
        or any(not isinstance(name, str) or not name.strip() for name in class_map)
        or any(
            not isinstance(class_id, int)
            or isinstance(class_id, bool)
            or class_id < 1
            for class_id in class_map.values()
        )
        or sorted(class_map.values()) != list(range(1, len(class_map) + 1))
    ):
        errors.append("mask protocol.class_map must define contiguous positive class IDs.")
    elif isinstance(target_id, str) and target_id in spec["class_maps"]:
        if class_map != spec["class_maps"][target_id]:
            errors.append("mask protocol.class_map does not match the target ontology.")
    freeze_hash = value.get("freeze_record_sha256")
    if freeze_hash is not None and not _is_sha256(freeze_hash):
        errors.append("mask protocol.freeze_record_sha256 must be SHA-256 or null.")
    if value.get("status") == "DRAFT" and (
        value.get("freeze_record_reference") is not None or freeze_hash is not None
    ):
        errors.append("A DRAFT mask protocol cannot include freeze-record references or hashes.")
    if value.get("status") in {"PREREGISTERED", "FROZEN"} and (
        not _is_sha256(freeze_hash)
        or not _is_text(value.get("freeze_record_reference"))
    ):
        errors.append("A preregistered/frozen mask protocol requires a hash-linked freeze record.")

    model = value.get("model")
    model_fields = {
        "family", "pretrained_weights", "input_channels", "base_channels",
        "depth", "patch_size", "tile_policy", "intensity_normalization", "ignore_index",
    }
    if not isinstance(model, dict) or set(model) != model_fields:
        errors.append("mask protocol.model has invalid fields.")
    else:
        if model.get("family") != "UNET_2D_BASELINE" or model.get("pretrained_weights") is not None:
            errors.append("mask protocol requires a non-pretrained UNET_2D_BASELINE.")
        if model.get("input_channels") != 1 or model.get("ignore_index") != 255:
            errors.append("mask protocol input channels or ignore index is unsupported.")
        base = model.get("base_channels")
        depth = model.get("depth")
        patch = model.get("patch_size")
        if not isinstance(base, int) or isinstance(base, bool) or base < 4 or base > 64:
            errors.append("mask protocol.model.base_channels is invalid.")
        if not isinstance(depth, int) or isinstance(depth, bool) or not 2 <= depth <= 5:
            errors.append("mask protocol.model.depth is invalid.")
        if not isinstance(patch, int) or isinstance(patch, bool) or patch < 128:
            errors.append("mask protocol.model.patch_size is invalid.")
        elif isinstance(depth, int) and not isinstance(depth, bool) and 2 <= depth <= 5:
            if patch % (2 ** depth):
                errors.append("mask protocol.patch_size must be divisible by 2**depth.")
        if model.get("tile_policy") != "NON_OVERLAPPING_SOURCE_GRID":
            errors.append("mask protocol tile policy is unsupported.")
        if model.get("intensity_normalization") != (
            "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
        ):
            errors.append("mask protocol intensity normalization is unsupported.")

    training = value.get("training")
    training_fields = {
        "max_epochs", "patience", "batch_size", "seed", "learning_rate",
        "weight_decay", "optimizer", "scheduler", "num_workers",
        "tiles_per_image_per_epoch", "loss", "gradient_clip_norm",
    }
    if not isinstance(training, dict) or set(training) != training_fields:
        errors.append("mask protocol.training has invalid fields.")
    else:
        for key in ("max_epochs", "patience", "batch_size"):
            item = training.get(key)
            if not isinstance(item, int) or isinstance(item, bool) or item < 1:
                errors.append(f"mask protocol.training.{key} must be a positive integer.")
        seed = training.get("seed")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
            errors.append("mask protocol.training.seed must be a non-negative integer.")
        for key in ("learning_rate", "weight_decay", "gradient_clip_norm"):
            item = training.get(key)
            if not isinstance(item, (int, float)) or isinstance(item, bool) or not math.isfinite(item) or item <= 0:
                errors.append(f"mask protocol.training.{key} must be finite and positive.")
        for key in ("tiles_per_image_per_epoch", "num_workers"):
            item = training.get(key)
            if not isinstance(item, int) or isinstance(item, bool) or item < 0:
                errors.append(f"mask protocol.training.{key} must be a non-negative integer.")
        if training.get("optimizer") != "ADAMW" or training.get("scheduler") != "NONE":
            errors.append("mask protocol optimizer/scheduler policy is unsupported.")
        if training.get("num_workers") != 0:
            errors.append("mask protocol num_workers must be zero for deterministic local loading.")
        if training.get("loss") != "CROSS_ENTROPY_PLUS_SOFT_DICE":
            errors.append("mask protocol loss is unsupported.")

    evaluation = value.get("evaluation")
    evaluation_fields = {
        "checkpoint_selection", "metrics", "patient_cluster_bootstrap_draws",
        "test_access_policy",
    }
    if not isinstance(evaluation, dict) or set(evaluation) != evaluation_fields:
        errors.append("mask protocol.evaluation has invalid fields.")
    else:
        expected_metrics = {
            "DICE_PER_CLASS",
            "IOU_PER_CLASS",
            "SENSITIVITY_PER_CLASS",
            "PATIENT_CLUSTER_BOOTSTRAP",
        }
        metrics = evaluation.get("metrics")
        if (
            not isinstance(metrics, list)
            or any(not isinstance(item, str) for item in metrics)
            or set(metrics) != expected_metrics
            or len(metrics) != len(expected_metrics)
        ):
            errors.append("mask protocol evaluation metrics are incomplete or unsupported.")
        if evaluation.get("checkpoint_selection") != "MACRO_MEAN_PATIENT_DICE_FOREGROUND_CLASSES":
            errors.append("mask protocol checkpoint-selection policy is unsupported.")
        draws = evaluation.get("patient_cluster_bootstrap_draws")
        if not isinstance(draws, int) or isinstance(draws, bool) or draws < 100:
            errors.append("mask protocol requires at least 100 patient-cluster bootstrap draws.")
        if evaluation.get("test_access_policy") != "ONE_TIME_AFTER_CHECKPOINT_FREEZE":
            errors.append("mask protocol must use a one-time sealed test policy.")


def _validate_protocol(value: dict[str, Any], pathway_id: str | None, errors: list[str]) -> str | None:
    fields = {
        "schema_version", "protocol_id", "pathway_id", "version", "status", "data_scope",
        "hypothesis", "population", "inclusion_criteria", "exclusion_criteria",
        "dataset_reference", "reference_standard", "primary_endpoint", "secondary_endpoints",
        "patient_grouping_key", "split_strategy", "statistical_analysis_plan", "stop_conditions",
        "sealed_test_policy", "protocol_sha256", "freeze_record_reference", "limitations",
    }
    mask_task_pathways = {
        "roi-anatomy-segmentation": ("roi-anatomy", "ANATOMICAL_MASKS"),
        "bcqe-supervised-tissue-segmentation": ("bcqe-composition", "TISSUE_COMPONENTS"),
        "lesion-segmentation": ("full-field-detection", "LESION_CONTOURS"),
    }
    mask_task_id = value.get("target_task_id")
    mask_extension_active = isinstance(mask_task_id, str) and mask_task_id in mask_task_pathways
    detection_extension_active = (
        value.get("pathway_id") == "full-field-detection"
        and not mask_extension_active
    )
    detection_extension = {
        "dataset_id", "freeze_record_sha256", "model", "training", "evaluation",
    } if detection_extension_active else set()
    analytics_task_pathways = {
        "nvce-feature-stability": "nvce",
        "mlle-2d-measurement": "mlle",
    }
    analytics_task_id = value.get("task_id")
    analytics_extension_active = (
        isinstance(analytics_task_id, str)
        and analytics_task_id in analytics_task_pathways
    )
    analytics_extension = {"task_id"} if analytics_extension_active else set()
    if analytics_extension_active and value.get("pathway_id") != analytics_task_pathways[analytics_task_id]:
        errors.append("analytics protocol task_id does not match its pathway.")
    if analytics_task_id is not None and not analytics_extension_active:
        errors.append("protocol.task_id is only supported for registered NVCE/MLLE tasks.")
    mask_extension = {
        "dataset_id", "target_task_id", "target_id", "target_family", "class_map",
        "freeze_record_sha256", "model", "training", "evaluation",
    } if mask_extension_active else set()
    if not isinstance(value, dict):
        errors.append("protocol must be an object.")
        return None
    if mask_extension_active:
        expected_pathway, expected_family = mask_task_pathways[mask_task_id]
        if value.get("pathway_id") != expected_pathway or value.get("target_family") != expected_family:
            errors.append("mask protocol target task, pathway and target family are inconsistent.")
    extension_fields = detection_extension | mask_extension | analytics_extension
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields - extension_fields)
    if missing:
        errors.append(f"protocol is missing fields: {', '.join(missing)}.")
    if unknown:
        errors.append(f"protocol has unknown fields: {', '.join(unknown)}.")
    if missing or unknown:
        return None
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("protocol.schema_version is unsupported.")
    identifier = value["protocol_id"]
    if not _is_text(identifier) or _SLUG_RE.fullmatch(identifier) is None:
        errors.append("protocol.protocol_id must be kebab-case.")
        identifier = None
    for key in ("pathway_id", "version", "hypothesis", "population", "dataset_reference", "reference_standard", "primary_endpoint", "patient_grouping_key", "split_strategy", "statistical_analysis_plan", "sealed_test_policy"):
        _require_text(value[key], f"protocol.{key}", errors)
    status = value["status"]
    scope = value["data_scope"]
    if not isinstance(status, str) or status not in PROTOCOL_STATUSES:
        errors.append("protocol.status is unsupported.")
    if not isinstance(scope, str) or scope not in DATA_SCOPES:
        errors.append("protocol.data_scope is unsupported.")
    for key in ("inclusion_criteria", "exclusion_criteria", "secondary_endpoints", "stop_conditions", "limitations"):
        _require_string_list(value[key], f"protocol.{key}", errors)

    grouping = {
        "SYNTHETIC_SOFTWARE_FIXTURES": {
            ("NOT_APPLICABLE", "NO_SPLIT_SOFTWARE_CONTRACT_TEST", "NO_CLINICAL_TEST_SET"),
        },
        "RESEARCH_COHORT": {
            ("PATIENT", "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "NO_TEST_ACCESS_BEFORE_FREEZE"),
            ("PATIENT", "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "ONE_TIME_AFTER_CHECKPOINT_FREEZE"),
        },
        "PHANTOM_MEASUREMENTS": {
            ("INDEPENDENT_ACQUISITION_BLOCK", "BLOCK_GROUPED", "NO_UNBLINDED_CONFIRMATORY_REUSE"),
        },
    }
    if isinstance(scope, str) and scope in grouping:
        actual = (value["patient_grouping_key"], value["split_strategy"], value["sealed_test_policy"])
        if actual not in grouping[scope]:
            errors.append("protocol grouping/split/test policy does not match its data scope.")

    if detection_extension_active:
        _validate_detection_protocol_extension(value, errors)
    elif mask_extension_active:
        _validate_mask_protocol_extension(value, errors)
    digest = value["protocol_sha256"]
    if digest is not None and (not _is_sha256(digest) or digest != compute_protocol_sha256(value)):
        errors.append("protocol.protocol_sha256 is invalid or does not match its contents.")
    if isinstance(status, str) and status in {"PREREGISTERED", "FROZEN"}:
        if not _is_sha256(digest):
            errors.append("A preregistered/frozen protocol requires a valid protocol_sha256.")
        if not _is_text(value["freeze_record_reference"]):
            errors.append("A preregistered/frozen protocol requires a freeze_record_reference.")
    if status == "DRAFT" and digest is not None:
        errors.append("A DRAFT protocol cannot carry a lock hash.")
    if pathway_id is not None and value["pathway_id"] != pathway_id:
        errors.append("protocol.pathway_id does not match the selected pathway.")
    return identifier if isinstance(identifier, str) else None


def validate_research_workspace(
    evidence_registry_path: str | Path,
    pathway_path: str | Path,
    protocol_path: str | Path,
    *,
    repository_root: str | Path,
    validation_matrix_path: str | Path,
) -> dict[str, Any]:
    """Validate evidence, pathway, protocol and their repository traceability."""
    root = Path(repository_root).resolve()
    try:
        evidence = _read_json(Path(evidence_registry_path), "evidence registry")
        pathway = _read_json(Path(pathway_path), "pathway")
        protocol = _read_json(Path(protocol_path), "protocol")
        matrix = _read_json(Path(validation_matrix_path), "master validation matrix")
    except ResearchOSValidationError as exc:
        return {"schema_version": SCHEMA_VERSION, "status": "NOT_VALID", "errors": [str(exc)],
                "limitations": ["Document-contract validation does not establish scientific, legal, physical or clinical validity."]}

    errors: list[str] = []
    module_evidence: dict[str, set[str]] = {}
    modules = matrix.get("modules")
    if not isinstance(modules, list):
        errors.append("master validation matrix has no valid modules array.")
    else:
        for module in modules:
            if isinstance(module, dict) and _is_text(module.get("module_id")):
                paths = module.get("evidence_paths")
                path_set = {item for item in paths if isinstance(item, str)} if isinstance(paths, list) else set()
                module_evidence[module["module_id"]] = path_set

    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    pathway_id = _validate_pathway(pathway, evidence_ids, root, module_evidence, errors)
    protocol_id = _validate_protocol(protocol, pathway_id, errors)
    records = evidence.get("evidence")
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "PASS" if not errors else "NOT_VALID",
        "evidence_record_count": len(records) if isinstance(records, list) else 0,
        "pathway_id": pathway_id,
        "validation_matrix_module_id": pathway.get("validation_matrix_module_id"),
        "protocol_id": protocol_id,
        "protocol_status": protocol.get("status"),
        "protocol_data_scope": protocol.get("data_scope"),
        "errors": errors,
        "limitations": [
            "VERIFIED means that the cited source/provenance was inspected; it is not independent proof that a scientific or clinical claim is true.",
            "Repository-internal evidence verifies software implementation/tests only, not external rights-document authenticity or institutional approval.",
            "Synthetic software fixtures do not establish clinical efficacy, physical metrology accuracy, external generalization or clinical validity.",
            "This validator checks JSON contracts and repository traceability; it does not fetch or authenticate external sources.",
        ],
    }


def _canonical_record_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "record_sha256"}
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def validate_research_catalog(
    evidence_registry_path: str | Path,
    source_audit_registry_path: str | Path,
    pathways_root: str | Path,
    *,
    repository_root: str | Path,
    validation_matrix_path: str | Path,
) -> dict[str, Any]:
    """Validate all pathway/protocol pairs, their source audits and matrix linkages."""
    root = Path(repository_root).resolve()
    errors: list[str] = []

    def workspace_path(value: str | Path) -> Path:
        candidate = Path(value)
        return candidate if candidate.is_absolute() else root / candidate

    try:
        evidence = _read_json(workspace_path(evidence_registry_path), "evidence registry")
        source_audit = _read_json(workspace_path(source_audit_registry_path), "source audit registry")
        matrix = _read_json(workspace_path(validation_matrix_path), "master validation matrix")
    except ResearchOSValidationError as exc:
        return {"schema_version": SCHEMA_VERSION, "status": "NOT_VALID", "errors": [str(exc)]}

    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    from oncoprecision.research_sources import validate_source_audit_registry
    evidence_items = evidence.get("evidence")
    if not isinstance(evidence_items, list):
        evidence_items = []
    evidence_records = {
        item["evidence_id"]: item
        for item in evidence_items
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
    }
    errors.extend(
        validate_source_audit_registry(
            source_audit,
            evidence_ids,
            evidence_records=evidence_records,
        )
    )

    module_evidence: dict[str, set[str]] = {}
    modules = matrix.get("modules")
    if not isinstance(modules, list):
        errors.append("master validation matrix has no valid modules array.")
    else:
        for module in modules:
            if isinstance(module, dict) and _is_text(module.get("module_id")):
                paths = module.get("evidence_paths")
                module_evidence[module["module_id"]] = (
                    {path for path in paths if isinstance(path, str)}
                    if isinstance(paths, list) else set()
                )

    pathways_dir = workspace_path(pathways_root)
    try:
        directories = sorted(
            item for item in pathways_dir.iterdir()
            if item.is_dir() and (item / "PATHWAY.json").is_file()
        )
    except OSError:
        directories = []
        errors.append("pathways_root is missing or unreadable.")

    pathway_ids: set[str] = set()
    protocol_ids: set[str] = set()
    validated_pairs: list[dict[str, Any]] = []
    for directory in directories:
        label = directory.name
        try:
            pathway = _read_json(directory / "PATHWAY.json", f"{label} pathway")
            protocol = _read_json(directory / "PROTOCOL.json", f"{label} protocol")
        except ResearchOSValidationError as exc:
            errors.append(f"{label}: {exc}")
            continue
        before = len(errors)
        pathway_id = _validate_pathway(
            pathway, evidence_ids, root, module_evidence, errors
        )
        protocol_id = _validate_protocol(protocol, pathway_id, errors)
        if pathway_id in pathway_ids:
            errors.append(f"Duplicate pathway_id: {pathway_id}.")
        elif pathway_id:
            pathway_ids.add(pathway_id)
        if protocol_id in protocol_ids:
            errors.append(f"Duplicate protocol_id: {protocol_id}.")
        elif protocol_id:
            protocol_ids.add(protocol_id)

        if isinstance(protocol.get("status"), str) and protocol.get("status") in {"PREREGISTERED", "FROZEN"}:
            reference = protocol.get("freeze_record_reference")
            if not _safe_repository_file(reference, root):
                errors.append(f"{label}: frozen protocol record reference is missing or unsafe.")
            else:
                try:
                    record = _read_json(root / str(reference), f"{label} freeze record")
                    if record.get("protocol_sha256") != protocol.get("protocol_sha256"):
                        errors.append(f"{label}: freeze record does not bind to the protocol hash.")
                    if record.get("record_sha256") != _canonical_record_hash(record):
                        errors.append(f"{label}: freeze record integrity check failed.")
                    if (
                        "freeze_record_sha256" in protocol
                        and protocol.get("freeze_record_sha256") != record.get("record_sha256")
                    ):
                        errors.append(f"{label}: protocol does not bind the exact freeze receipt hash.")
                except ResearchOSValidationError as exc:
                    errors.append(f"{label}: {exc}")
        validated_pairs.append({
            "pathway_id": pathway_id,
            "protocol_id": protocol_id,
            "status": "PASS" if len(errors) == before else "NOT_VALID",
        })

    # Six core pathways remain mandatory. NVCE and MLLE are explicitly
    # registered research extensions with their own DRAFT protocols; they are
    # admitted only as those exact additional pathway IDs. This does not promote
    # their scientific validation status or authorize execution on real data.
    required_core = {
        "dataset-intake-governance", "roi-anatomy", "bcqe-composition",
        "full-field-detection", "histopathology-malignancy", "physics-equipment-qa",
    }
    registered_extensions = {"nvce", "mlle"}
    allowed_pathways = required_core | registered_extensions
    missing_pathways = sorted(required_core - pathway_ids)
    unexpected_pathways = sorted(pathway_ids - allowed_pathways)
    if missing_pathways:
        errors.append(
            "Research catalog is missing required core pathways: "
            + ", ".join(missing_pathways)
        )
    if unexpected_pathways:
        errors.append(
            "Research catalog contains unregistered pathway extensions: "
            + ", ".join(unexpected_pathways)
        )
    if len(pathway_ids) != len(directories):
        errors.append("Research catalog contains duplicate or invalid pathway identities.")

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "PASS" if not errors else "NOT_VALID",
        "evidence_record_count": len(evidence_ids),
        "source_audit_record_count": len(source_audit.get("source_records", []))
        if isinstance(source_audit.get("source_records"), list) else 0,
        "pathway_count": len(pathway_ids),
        "protocol_count": len(protocol_ids),
        "pathways": validated_pairs,
        "errors": errors,
        "limitations": [
            "Catalog validation checks declared sources, metadata, schemas and repository traceability; it does not independently reproduce literature results.",
            "Browser-reviewed seed sources have no raw-response SHA-256 because the source bytes were not downloaded by this retrieval tool.",
            "A source license or dataset publication does not establish patient-level rights, ethics approval, de-identification, or local institutional authorization.",
        ],
    }


def freeze_protocol(
    protocol_path: str | Path,
    *,
    repository_root: str | Path,
    source_commit: str,
    rationale: str,
    approver_role: str,
    status: str = "FROZEN",
    preregistration_reference: str | None = None,
) -> dict[str, Any]:
    """Create a new immutable protocol snapshot and linked freeze receipt without overwriting."""
    import os
    import tempfile
    from datetime import datetime, timezone

    root = Path(repository_root).resolve()
    source = Path(protocol_path)
    if not source.is_absolute():
        source = root / source
    protocol = _read_json(source, "protocol")
    protocol_id = protocol.get("protocol_id")
    version = protocol.get("version")
    if not isinstance(protocol_id, str) or _SLUG_RE.fullmatch(protocol_id) is None:
        raise ResearchOSValidationError("Protocol ID must be a kebab-case identifier before freezing.")
    if (
        not isinstance(version, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version) is None
        or ".." in version
    ):
        raise ResearchOSValidationError("Protocol version is not a safe path component.")

    protocol_status = protocol.get("status")
    if not isinstance(protocol_status, str) or protocol_status not in {"DRAFT", "READY_FOR_REVIEW"}:
        raise ResearchOSValidationError("Only DRAFT or READY_FOR_REVIEW protocols can be frozen.")
    if not isinstance(status, str) or status not in {"FROZEN", "PREREGISTERED"}:
        raise ResearchOSValidationError("Freeze status must be FROZEN or PREREGISTERED.")
    protocol_errors: list[str] = []
    pathway_id = protocol.get("pathway_id")
    _validate_protocol(
        protocol,
        pathway_id if isinstance(pathway_id, str) else None,
        protocol_errors,
    )
    if protocol_errors:
        raise ResearchOSValidationError("Protocol does not satisfy its strict schema and scope policy.")
    if not _is_commit(source_commit):
        raise ResearchOSValidationError("source_commit must be a full Git commit SHA.")
    if not _is_text(rationale) or not _is_text(approver_role):
        raise ResearchOSValidationError("Freeze rationale and approver role are required.")
    if status == "PREREGISTERED" and not (
        isinstance(preregistration_reference, str)
        and preregistration_reference.strip().lower().startswith(("https://", "doi:"))
    ):
        raise ResearchOSValidationError("PREREGISTERED status requires a public HTTPS/DOI registration reference.")

    protocol_id = protocol.get("protocol_id")
    version = protocol.get("version")
    if not isinstance(protocol_id, str) or _SLUG_RE.fullmatch(protocol_id) is None:
        raise ResearchOSValidationError("Protocol ID must be a kebab-case identifier before freezing.")
    if (
        not isinstance(version, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version) is None
        or ".." in version
    ):
        raise ResearchOSValidationError("Protocol version is not a safe path component.")
    relative_dir = Path("docs/research/protocol-freezes") / protocol_id / version
    destination = (root / relative_dir).resolve()
    try:
        destination.relative_to(root)
    except ValueError as exc:
        raise ResearchOSValidationError("Protocol freeze destination escaped repository root.") from exc
    if destination.exists():
        raise FileExistsError("An immutable freeze already exists for this protocol ID/version.")

    frozen = dict(protocol)
    frozen["status"] = status
    frozen["protocol_sha256"] = None
    frozen["freeze_record_reference"] = (
        relative_dir / "freeze_record.json"
    ).as_posix()
    frozen["protocol_sha256"] = compute_protocol_sha256(frozen)
    frozen_at = datetime.now(timezone.utc).isoformat()
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "protocol_id": protocol_id,
        "protocol_version": version,
        "protocol_sha256": frozen["protocol_sha256"],
        "status": status,
        "source_commit": source_commit,
        "freeze_rationale": rationale,
        "approver_role": approver_role,
        "preregistration_reference": preregistration_reference,
        "frozen_utc": frozen_at,
        "signature_status": "UNSIGNED",
    }
    record["record_sha256"] = _canonical_record_hash(record)
    # Detector protocols bind the receipt hash explicitly. Other pathways keep
    # the established generic protocol schema and link their receipt by reference.
    if pathway_id == "full-field-detection" or "target_task_id" in frozen:
        frozen["freeze_record_sha256"] = record["record_sha256"]
    frozen_errors: list[str] = []
    _validate_protocol(frozen, pathway_id if isinstance(pathway_id, str) else None, frozen_errors)
    if frozen_errors:
        raise ResearchOSValidationError("Frozen protocol failed its post-freeze schema validation.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = destination.parent.resolve()
    try:
        resolved_parent.relative_to(root)
    except ValueError as exc:
        raise ResearchOSValidationError("Protocol freeze parent resolves outside repository root.") from exc
    stage = Path(tempfile.mkdtemp(prefix=".protocol-freeze-", dir=resolved_parent))
    try:
        (stage / "protocol.json").write_text(
            json.dumps(frozen, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        (stage / "freeze_record.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        if destination.exists():
            raise FileExistsError("An immutable freeze already exists for this protocol ID/version.")
        os.replace(stage, destination)
    except Exception:
        import shutil
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {
        "status": status,
        "protocol_id": protocol_id,
        "protocol_sha256": frozen["protocol_sha256"],
        "protocol_path": (relative_dir / "protocol.json").as_posix(),
        "freeze_record_path": frozen["freeze_record_reference"],
        "freeze_record_sha256": record["record_sha256"],
        "signature_status": "UNSIGNED",
        "limitations": [
            "The frozen snapshot is a new immutable file set; the DRAFT source protocol is not modified.",
            "The hash detects content changes but is not a digital signature or independent time-stamp authority.",
            "PREREGISTERED status records a supplied external registration reference; it does not register the protocol on a service.",
        ],
    }
