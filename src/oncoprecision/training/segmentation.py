"""U-Net mask segmentation baseline and deterministic source-grid helpers.

Model imports are optional and deferred until a fully governed, FROZEN task
protocol has passed preflight. Breast anatomy, tissue composition and lesion
segmentation are selected by distinct target_task_id/target_id protocol pairs.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import random
import subprocess
import tempfile
from typing import Any

import numpy as np

from oncoprecision import __version__
from oncoprecision.datasets.masks import (
    canonical_sha256,
    load_mask_manifest,
    adjudicated_mask_reader_agreement,
    pairwise_mask_reader_agreement,
    validate_mask_artifact_bundle_file,
    validate_mask_manifest_dict,
    validate_mask_split,
)
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.dicom.representations import derive_modality_representation
from oncoprecision.experiments.registry import ExperimentRegistry
from oncoprecision.experiments.training_result import (
    TrainingResultAdapterError,
    record_training_result,
    validate_training_result_preflight,
)
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.research_os import compute_protocol_sha256, validate_research_workspace


IGNORE_INDEX = 255
MASK_TILE_POLICY = "NON_OVERLAPPING_SOURCE_GRID"
MASK_NORMALIZATION_POLICY = (
    "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
)
MASK_PROTOCOL_TASKS = {
    "roi-anatomy-segmentation": ("roi-anatomy", "ANATOMICAL_MASKS"),
    "bcqe-supervised-tissue-segmentation": ("bcqe-composition", "TISSUE_COMPONENTS"),
    "lesion-segmentation": ("full-field-detection", "LESION_CONTOURS"),
}


class SegmentationTrainingError(RuntimeError):
    """Raised when a mask training protocol, data reference or execution gate fails."""


def validate_unet_configuration(
    model_config: Mapping[str, Any],
    training_config: Mapping[str, Any],
) -> list[str]:
    errors: list[str] = []
    if model_config.get("family") != "UNET_2D_BASELINE":
        errors.append("UNET_FAMILY_UNSUPPORTED")
    if model_config.get("pretrained_weights") is not None:
        errors.append("UNET_PRETRAINED_WEIGHTS_NOT_ALLOWED")
    if model_config.get("input_channels") != 1 or model_config.get("ignore_index") != IGNORE_INDEX:
        errors.append("UNET_INPUT_OR_IGNORE_INDEX_INVALID")
    base = model_config.get("base_channels")
    depth = model_config.get("depth")
    patch = model_config.get("patch_size")
    if not isinstance(base, int) or isinstance(base, bool) or not 4 <= base <= 64:
        errors.append("UNET_BASE_CHANNELS_INVALID")
    if not isinstance(depth, int) or isinstance(depth, bool) or not 2 <= depth <= 5:
        errors.append("UNET_DEPTH_INVALID")
    if not isinstance(patch, int) or isinstance(patch, bool) or patch < 128:
        errors.append("UNET_PATCH_SIZE_INVALID")
    elif isinstance(depth, int) and not isinstance(depth, bool) and 2 <= depth <= 5:
        if patch % (2 ** depth):
            errors.append("UNET_PATCH_SIZE_NOT_DIVISIBLE_BY_ENCODER_DEPTH")
    if model_config.get("tile_policy") != MASK_TILE_POLICY:
        errors.append("UNET_TILE_POLICY_UNSUPPORTED")
    if model_config.get("intensity_normalization") != MASK_NORMALIZATION_POLICY:
        errors.append("UNET_INTENSITY_NORMALIZATION_UNSUPPORTED")
    if training_config.get("optimizer") != "ADAMW":
        errors.append("UNET_OPTIMIZER_UNSUPPORTED")
    if training_config.get("scheduler") != "NONE":
        errors.append("UNET_SCHEDULER_UNSUPPORTED")
    if training_config.get("loss") != "CROSS_ENTROPY_PLUS_SOFT_DICE":
        errors.append("UNET_LOSS_UNSUPPORTED")
    if training_config.get("num_workers") != 0:
        errors.append("UNET_NUM_WORKERS_MUST_BE_ZERO")
    for key in ("max_epochs", "patience", "batch_size"):
        value = training_config.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            errors.append(f"UNET_TRAINING_{key.upper()}_INVALID")
    seed = training_config.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        errors.append("UNET_TRAINING_SEED_INVALID")
    for key in ("learning_rate", "weight_decay", "gradient_clip_norm"):
        value = training_config.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            errors.append(f"UNET_TRAINING_{key.upper()}_INVALID")
    tiles = training_config.get("tiles_per_image_per_epoch")
    if not isinstance(tiles, int) or isinstance(tiles, bool) or tiles < 0:
        errors.append("UNET_TILES_PER_IMAGE_INVALID")
    return errors


def build_unet_model(
    torch: Any,
    *,
    num_classes: int,
    model_config: Mapping[str, Any],
) -> Any:
    """Build a non-pretrained 2D U-Net without importing torch at module import."""
    if not isinstance(num_classes, int) or isinstance(num_classes, bool) or num_classes < 2:
        raise SegmentationTrainingError("UNET_NUM_CLASSES_INVALID")
    base = model_config.get("base_channels")
    depth = model_config.get("depth")
    patch = model_config.get("patch_size")
    if (
        not isinstance(base, int) or isinstance(base, bool) or not 4 <= base <= 64
        or not isinstance(depth, int) or isinstance(depth, bool) or not 2 <= depth <= 5
        or not isinstance(patch, int) or isinstance(patch, bool) or patch < 128
        or patch % (2 ** depth)
    ):
        raise SegmentationTrainingError("UNET_MODEL_CONFIGURATION_INVALID")
    if model_config.get("family") != "UNET_2D_BASELINE" or model_config.get("pretrained_weights") is not None:
        raise SegmentationTrainingError("UNET_MODEL_FAMILY_OR_WEIGHTS_INVALID")
    if model_config.get("input_channels") != 1:
        raise SegmentationTrainingError("UNET_INPUT_CHANNELS_UNSUPPORTED")

    nn = torch.nn

    class ConvBlock(nn.Module):
        def __init__(self, in_channels: int, out_channels: int):
            super().__init__()
            groups = min(8, out_channels)
            while out_channels % groups:
                groups -= 1
            self.layers = nn.Sequential(
                nn.Conv2d(in_channels, out_channels, kernel_size=3, padding=1, bias=False),
                nn.GroupNorm(groups, out_channels),
                nn.ReLU(inplace=True),
                nn.Conv2d(out_channels, out_channels, kernel_size=3, padding=1, bias=False),
                nn.GroupNorm(groups, out_channels),
                nn.ReLU(inplace=True),
            )

        def forward(self, value: Any) -> Any:
            return self.layers(value)

    class UNet2D(nn.Module):
        def __init__(self):
            super().__init__()
            channels = [base * (2 ** index) for index in range(depth)]
            self.pool = nn.MaxPool2d(kernel_size=2, stride=2)
            encoders = []
            incoming = 1
            for channel_count in channels:
                encoders.append(ConvBlock(incoming, channel_count))
                incoming = channel_count
            self.encoders = nn.ModuleList(encoders)
            self.bottleneck = ConvBlock(channels[-1], channels[-1] * 2)
            upsamplers = []
            decoders = []
            incoming = channels[-1] * 2
            for channel_count in reversed(channels):
                upsamplers.append(nn.ConvTranspose2d(incoming, channel_count, kernel_size=2, stride=2))
                decoders.append(ConvBlock(channel_count * 2, channel_count))
                incoming = channel_count
            self.upsamplers = nn.ModuleList(upsamplers)
            self.decoders = nn.ModuleList(decoders)
            self.classifier = nn.Conv2d(channels[0], num_classes, kernel_size=1)

        def forward(self, value: Any) -> Any:
            skips = []
            output = value
            for encoder in self.encoders:
                output = encoder(output)
                skips.append(output)
                output = self.pool(output)
            output = self.bottleneck(output)
            for upsampler, decoder, skip in zip(
                self.upsamplers,
                self.decoders,
                reversed(skips),
                strict=True,
            ):
                output = upsampler(output)
                if output.shape[-2:] != skip.shape[-2:]:
                    output = nn.functional.interpolate(
                        output,
                        size=skip.shape[-2:],
                        mode="bilinear",
                        align_corners=False,
                    )
                output = decoder(torch.cat((skip, output), dim=1))
            return self.classifier(output)

    return UNet2D()


def source_grid_tile_coordinates(
    height: int,
    width: int,
    tile_size: int,
) -> tuple[tuple[int, int, int, int], ...]:
    """Return deterministic non-overlapping (top,left,valid_h,valid_w) source tiles."""
    if (
        not isinstance(height, int) or isinstance(height, bool) or height < 1
        or not isinstance(width, int) or isinstance(width, bool) or width < 1
        or not isinstance(tile_size, int) or isinstance(tile_size, bool) or tile_size < 1
    ):
        raise ValueError("Source-grid tile dimensions must be positive integers.")
    tiles = []
    for top in range(0, height, tile_size):
        for left in range(0, width, tile_size):
            tiles.append((top, left, min(tile_size, height - top), min(tile_size, width - left)))
    return tuple(tiles)


def extract_image_tile(
    image: np.ndarray,
    *,
    top: int,
    left: int,
    tile_size: int,
) -> np.ndarray:
    values = np.asarray(image)
    if values.ndim != 2 or values.size == 0:
        raise ValueError("Image tile source must be a non-empty 2D array.")
    tile = values[top:min(top + tile_size, values.shape[0]), left:min(left + tile_size, values.shape[1])]
    return np.pad(
        tile,
        ((0, tile_size - tile.shape[0]), (0, tile_size - tile.shape[1])),
        mode="constant",
        constant_values=0,
    ).astype(np.float32, copy=False)


def extract_mask_tile(
    mask: np.ndarray,
    *,
    top: int,
    left: int,
    tile_size: int,
) -> np.ndarray:
    values = np.asarray(mask)
    if values.ndim != 2 or values.size == 0:
        raise ValueError("Mask tile source must be a non-empty 2D array.")
    tile = values[top:min(top + tile_size, values.shape[0]), left:min(left + tile_size, values.shape[1])]
    return np.pad(
        tile,
        ((0, tile_size - tile.shape[0]), (0, tile_size - tile.shape[1])),
        mode="constant",
        constant_values=IGNORE_INDEX,
    ).astype(np.uint8, copy=False)


def confusion_matrix_from_masks(
    target: np.ndarray,
    prediction: np.ndarray,
    *,
    num_classes: int,
    ignore_index: int = IGNORE_INDEX,
) -> np.ndarray:
    reference = np.asarray(target)
    predicted = np.asarray(prediction)
    if reference.shape != predicted.shape or reference.ndim != 2:
        raise ValueError("Reference and prediction masks must share a 2D shape.")
    if not isinstance(num_classes, int) or isinstance(num_classes, bool) or num_classes < 2:
        raise ValueError("num_classes must be an integer >= 2.")
    valid = reference != ignore_index
    if not valid.any():
        return np.zeros((num_classes, num_classes), dtype=np.int64)
    truth = reference[valid].astype(np.int64, copy=False)
    estimate = predicted[valid].astype(np.int64, copy=False)
    if (
        np.any(truth < 0) or np.any(truth >= num_classes)
        or np.any(estimate < 0) or np.any(estimate >= num_classes)
    ):
        raise ValueError("Reference or prediction contains an unknown class ID.")
    encoded = truth * num_classes + estimate
    return np.bincount(encoded, minlength=num_classes * num_classes).reshape(
        num_classes,
        num_classes,
    ).astype(np.int64)


def metrics_from_confusion_matrix(confusion: np.ndarray) -> dict[str, Any]:
    matrix = np.asarray(confusion, dtype=np.int64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or matrix.shape[0] < 2:
        raise ValueError("Confusion matrix must be square with at least two classes.")
    true_positive = np.diag(matrix).astype(np.float64)
    reference_count = matrix.sum(axis=1).astype(np.float64)
    predicted_count = matrix.sum(axis=0).astype(np.float64)
    dice_denominator = reference_count + predicted_count
    union = reference_count + predicted_count - true_positive
    dice = np.divide(
        2.0 * true_positive,
        dice_denominator,
        out=np.full_like(true_positive, np.nan),
        where=dice_denominator > 0,
    )
    iou = np.divide(
        true_positive,
        union,
        out=np.full_like(true_positive, np.nan),
        where=union > 0,
    )
    sensitivity = np.divide(
        true_positive,
        reference_count,
        out=np.full_like(true_positive, np.nan),
        where=reference_count > 0,
    )
    foreground = {
        str(class_id): {
            "dice": None if math.isnan(float(dice[class_id])) else float(dice[class_id]),
            "iou": None if math.isnan(float(iou[class_id])) else float(iou[class_id]),
            "sensitivity": (
                None if math.isnan(float(sensitivity[class_id]))
                else float(sensitivity[class_id])
            ),
            "reference_pixel_count": int(reference_count[class_id]),
            "predicted_pixel_count": int(predicted_count[class_id]),
        }
        for class_id in range(1, matrix.shape[0])
    }
    available_dice = [item["dice"] for item in foreground.values() if item["dice"] is not None]
    return {
        "class_metrics": foreground,
        "macro_foreground_dice": float(np.mean(available_dice)) if available_dice else None,
        "confusion_matrix": matrix.tolist(),
        "valid_pixel_count": int(matrix.sum()),
    }


def patient_cluster_bootstrap(
    patient_confusions: Mapping[str, np.ndarray],
    *,
    num_classes: int,
    draws: int = 1000,
    seed: int = 20261214,
) -> dict[str, Any]:
    """Bootstrap patients as clusters and estimate equal-patient mean metrics."""
    if not patient_confusions:
        raise ValueError("At least one patient confusion matrix is required.")
    if (
        not isinstance(draws, int) or isinstance(draws, bool) or draws < 100
        or not isinstance(seed, int) or isinstance(seed, bool) or seed < 0
    ):
        raise ValueError("Bootstrap draws/seed configuration is invalid.")
    patients = sorted(patient_confusions)
    matrices: list[np.ndarray] = []
    for patient in patients:
        matrix = np.asarray(patient_confusions[patient], dtype=np.int64)
        if matrix.shape != (num_classes, num_classes) or np.any(matrix < 0):
            raise ValueError("Patient confusion matrix dimensions/counts are invalid.")
        matrices.append(matrix)
    rng = np.random.default_rng(seed)
    macro_draws: dict[str, list[float]] = {
        "dice": [],
        "iou": [],
        "sensitivity": [],
    }
    class_draws: dict[str, dict[str, list[float]]] = {
        str(class_id): {"dice": [], "iou": [], "sensitivity": []}
        for class_id in range(1, num_classes)
    }
    for _ in range(draws):
        indices = rng.integers(0, len(matrices), size=len(matrices))
        sampled = {
            f"cluster-{position}": matrices[int(index)]
            for position, index in enumerate(indices)
        }
        metrics = _patient_metrics(sampled)
        for metric in macro_draws:
            value = metrics[f"macro_mean_patient_{metric}"]
            if value is not None:
                macro_draws[metric].append(float(value))
        for class_id, values in metrics["mean_patient_class_metrics"].items():
            for metric, value in values.items():
                class_draws[class_id][metric].append(float(value))

    def interval(values: list[float]) -> dict[str, float] | None:
        if not values:
            return None
        lower, upper = np.percentile(values, [2.5, 97.5])
        return {"lower_95": float(lower), "upper_95": float(upper)}

    return {
        "unit": "PATIENT",
        "estimand": "MEAN_PATIENT_METRICS",
        "patient_count": len(patients),
        "draws": draws,
        "seed": seed,
        "macro_mean_patient_ci_95": {
            metric: interval(values) for metric, values in macro_draws.items()
        },
        "macro_mean_patient_dice_ci_95": interval(macro_draws["dice"]),
        "mean_patient_class_metrics_ci_95": {
            class_id: {
                metric: interval(values)
                for metric, values in metric_values.items()
            }
            for class_id, metric_values in class_draws.items()
        },
        "limitations": [
            "Bootstrap intervals quantify patient-sampling variability in this cohort only.",
            "Patients, not tiles, images or pixels, are the independent resampling units.",
            "No interval establishes external generalization or clinical utility.",
        ],
    }


def _read_mask_json(path: Path, code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise SegmentationTrainingError("JSON_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                SegmentationTrainingError("JSON_NONFINITE_VALUE")
            ),
        )
    except SegmentationTrainingError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SegmentationTrainingError(code) from exc
    if not isinstance(value, dict):
        raise SegmentationTrainingError(code)
    return value


def _mask_sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_external_mask_input(
    value: str | Path,
    *,
    repository_root: Path,
    expect_directory: bool = False,
) -> Path:
    original = Path(value).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise SegmentationTrainingError("MASK_INPUT_PATH_SYMLINK_REJECTED")
    resolved = original.resolve(strict=True)
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        pass
    else:
        raise SegmentationTrainingError("MASK_DATA_AND_MANIFESTS_MUST_REMAIN_OUTSIDE_GIT")
    if expect_directory and not resolved.is_dir():
        raise SegmentationTrainingError("MASK_DATA_ROOT_MUST_BE_A_DIRECTORY")
    if not expect_directory and not resolved.is_file():
        raise SegmentationTrainingError("MASK_INPUT_PATH_MUST_BE_A_FILE")
    return resolved


def _resolve_repository_mask_protocol(
    value: str | Path,
    *,
    repository_root: Path,
) -> Path:
    original = Path(value).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise SegmentationTrainingError("MASK_PROTOCOL_PATH_SYMLINK_REJECTED")
    resolved = original.resolve(strict=True)
    try:
        resolved.relative_to(repository_root)
    except ValueError as exc:
        raise SegmentationTrainingError("MASK_PROTOCOL_MUST_BE_VERSIONED_IN_REPOSITORY") from exc
    if not resolved.is_file():
        raise SegmentationTrainingError("MASK_PROTOCOL_PATH_MUST_BE_A_FILE")
    return resolved


def _safe_mask_relative_path(value: Any) -> bool:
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


def _resolve_mask_source_file(relative_path: str, *, data_root: Path) -> Path:
    if not _safe_mask_relative_path(relative_path):
        raise SegmentationTrainingError("MASK_SOURCE_RELATIVE_PATH_UNSAFE")
    candidate = data_root.joinpath(*PurePosixPath(relative_path).parts)
    current = data_root
    for part in PurePosixPath(relative_path).parts:
        current = current / part
        if current.is_symlink():
            raise SegmentationTrainingError("MASK_SOURCE_PATH_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(data_root)
    except (OSError, ValueError) as exc:
        raise SegmentationTrainingError("MASK_SOURCE_FILE_MISSING_OR_OUTSIDE_ROOT") from exc
    if not resolved.is_file():
        raise SegmentationTrainingError("MASK_SOURCE_PATH_NOT_FILE")
    return resolved


def _validate_mask_protocol(
    protocol_path: Path,
    *,
    repository_root: Path,
    mask_manifest: Mapping[str, Any],
) -> tuple[dict[str, Any], str, str, Path]:
    """Validate a mask protocol against its manifest before any data or Torch access."""
    protocol = _read_mask_json(protocol_path, "MASK_PROTOCOL_UNREADABLE")
    canonical_protocol_paths = {
        ("roi-anatomy-segmentation", "whole_breast"):
            "docs/research/pathways/roi-anatomy/WHOLE_BREAST_MASK_PROTOCOL.json",
        ("roi-anatomy-segmentation", "pectoral_muscle"):
            "docs/research/pathways/roi-anatomy/PECTORAL_MASK_PROTOCOL.json",
        ("bcqe-supervised-tissue-segmentation", "tissue_components"):
            "docs/research/pathways/bcqe-composition/TISSUE_COMPONENTS_MASK_PROTOCOL.json",
        ("lesion-segmentation", "lesion_contours"):
            "docs/research/pathways/full-field-detection/LESION_MASK_PROTOCOL.json",
    }
    protocol_identity = (protocol.get("target_task_id"), protocol.get("target_id"))
    expected_relative = canonical_protocol_paths.get(protocol_identity)
    if (
        expected_relative is None
        or protocol_path.resolve(strict=True)
        != (repository_root / expected_relative).resolve(strict=True)
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_PATH_NOT_CANONICAL")
    task_id = mask_manifest.get("target_task_id")
    task_family = mask_manifest.get("target_family")
    dataset_id = mask_manifest.get("dataset_id")
    target_id = protocol.get("target_id")
    targets = mask_manifest.get("targets")
    target_specs = [
        item for item in targets
        if isinstance(item, dict) and item.get("target_id") == target_id
    ] if isinstance(targets, list) else []
    if (
        protocol.get("status") != "FROZEN"
        or protocol.get("dataset_id") != dataset_id
        or protocol.get("target_task_id") != task_id
        or protocol.get("target_family") != task_family
        or len(target_specs) != 1
    ):
        raise SegmentationTrainingError("SEGMENTATION_PROTOCOL_SCOPE_OR_HASH_MISMATCH")
    target_spec = target_specs[0]
    if (
        target_spec.get("mask_protocol_id") != protocol.get("protocol_id")
        or target_spec.get("mask_protocol_status") != "FROZEN"
        or target_spec.get("mask_protocol_sha256") != compute_protocol_sha256(protocol)
        or protocol.get("protocol_sha256") != compute_protocol_sha256(protocol)
    ):
        raise SegmentationTrainingError("SEGMENTATION_PROTOCOL_SCOPE_OR_HASH_MISMATCH")
    pathway = MASK_PROTOCOL_TASKS.get(task_id)
    if (
        pathway is None
        or protocol.get("pathway_id") != pathway[0]
        or task_family != pathway[1]
    ):
        raise SegmentationTrainingError("SEGMENTATION_PROTOCOL_SCOPE_OR_HASH_MISMATCH")
    protocol, protocol_digest, protocol_file_digest, freeze_path, _ = (
        _validate_mask_protocol_for_target(
            protocol_path,
            repository_root=repository_root,
            dataset_id=str(dataset_id),
            target_task_id=str(task_id),
            target_family=str(task_family),
            target_id=str(target_id),
            target_spec=target_spec,
        )
    )
    return protocol, protocol_digest, protocol_file_digest, freeze_path


def _validate_mask_class_map(
    protocol: Mapping[str, Any],
    target_spec: Mapping[str, Any],
) -> None:
    """Require the frozen protocol ontology to equal the dataset mask ontology."""
    protocol_map = protocol.get("class_map")
    manifest_map = target_spec.get("class_map")
    if (
        not isinstance(protocol_map, dict)
        or not isinstance(manifest_map, dict)
        or protocol_map != manifest_map
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_CLASS_MAP_MISMATCH")


def _validate_mask_protocol_for_target(
    protocol_path: Path,
    *,
    repository_root: Path,
    dataset_id: str,
    target_task_id: str,
    target_family: str,
    target_id: str,
    target_spec: Mapping[str, Any],
) -> tuple[dict[str, Any], str, str, Path, str]:
    protocol = _read_mask_json(protocol_path, "MASK_PROTOCOL_UNREADABLE")
    expected_pathway = MASK_PROTOCOL_TASKS.get(target_task_id)
    if expected_pathway is None:
        raise SegmentationTrainingError("MASK_PROTOCOL_TASK_UNSUPPORTED")
    if (
        protocol.get("status") != "FROZEN"
        or protocol.get("pathway_id") != expected_pathway[0]
        or protocol.get("target_task_id") != target_task_id
        or protocol.get("target_family") != target_family
        or protocol.get("target_id") != target_id
        or protocol.get("dataset_id") != dataset_id
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_FROZEN_SCOPE_OR_TARGET_MISMATCH")
    if (
        target_spec.get("mask_protocol_id") != protocol.get("protocol_id")
        or target_spec.get("mask_protocol_status") != "FROZEN"
    ):
        raise SegmentationTrainingError("MASK_TARGET_PROTOCOL_ID_OR_STATUS_MISMATCH")
    _validate_mask_class_map(protocol, target_spec)
    protocol_digest = compute_protocol_sha256(protocol)
    if (
        not isinstance(protocol.get("protocol_sha256"), str)
        or protocol.get("protocol_sha256") != protocol_digest
        or target_spec.get("mask_protocol_sha256") != protocol_digest
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_SEMANTIC_HASH_MISMATCH")

    model_config = protocol.get("model")
    training_config = protocol.get("training")
    evaluation_config = protocol.get("evaluation")
    if not isinstance(model_config, dict) or not isinstance(training_config, dict) or not isinstance(evaluation_config, dict):
        raise SegmentationTrainingError("MASK_PROTOCOL_CONFIGURATION_MISSING")
    config_errors = validate_unet_configuration(model_config, training_config)
    if config_errors:
        raise SegmentationTrainingError(";".join(config_errors))
    bootstrap_draws = evaluation_config.get("patient_cluster_bootstrap_draws")
    if (
        evaluation_config.get("checkpoint_selection") != "MACRO_MEAN_PATIENT_DICE_FOREGROUND_CLASSES"
        or evaluation_config.get("test_access_policy") != "ONE_TIME_AFTER_CHECKPOINT_FREEZE"
        or not isinstance(bootstrap_draws, int)
        or isinstance(bootstrap_draws, bool)
        or bootstrap_draws < 100
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_EVALUATION_POLICY_UNSUPPORTED")
    metrics = evaluation_config.get("metrics")
    if not isinstance(metrics, list) or set(metrics) != {
        "DICE_PER_CLASS",
        "IOU_PER_CLASS",
        "SENSITIVITY_PER_CLASS",
        "PATIENT_CLUSTER_BOOTSTRAP",
    }:
        raise SegmentationTrainingError("MASK_PROTOCOL_METRICS_INCOMPLETE")

    freeze_reference = protocol.get("freeze_record_reference")
    if not _safe_mask_relative_path(freeze_reference):
        raise SegmentationTrainingError("MASK_PROTOCOL_FREEZE_REFERENCE_UNSAFE")
    freeze_path = repository_root.joinpath(*PurePosixPath(freeze_reference).parts)
    if freeze_path.is_symlink() or any(parent.is_symlink() for parent in freeze_path.parents):
        raise SegmentationTrainingError("MASK_PROTOCOL_FREEZE_PATH_SYMLINK_REJECTED")
    if not freeze_path.is_file():
        raise SegmentationTrainingError("MASK_PROTOCOL_FREEZE_RECORD_MISSING")
    freeze_record = _read_mask_json(freeze_path, "MASK_PROTOCOL_FREEZE_RECORD_INVALID")
    receipt_payload = {
        key: value for key, value in freeze_record.items() if key != "record_sha256"
    }
    try:
        receipt_digest = canonical_sha256(receipt_payload)
    except (TypeError, ValueError):
        receipt_digest = None
    if (
        not isinstance(receipt_digest, str)
        or freeze_record.get("record_sha256") != receipt_digest
        or protocol.get("freeze_record_sha256") != receipt_digest
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_FREEZE_RECORD_HASH_MISMATCH")
    if (
        freeze_record.get("schema_version") != "1.0"
        or freeze_record.get("protocol_id") != protocol.get("protocol_id")
        or freeze_record.get("protocol_version") != protocol.get("version")
        or freeze_record.get("protocol_sha256") != protocol_digest
        or freeze_record.get("status") != "FROZEN"
        or not isinstance(freeze_record.get("source_commit"), str)
        or len(freeze_record["source_commit"]) not in (40, 64)
        or not isinstance(freeze_record.get("freeze_rationale"), str)
        or not freeze_record["freeze_rationale"].strip()
        or not isinstance(freeze_record.get("approver_role"), str)
        or not freeze_record["approver_role"].strip()
        or not isinstance(freeze_record.get("frozen_utc"), str)
        or freeze_record.get("signature_status") not in {"UNSIGNED", "SIGNED"}
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_FREEZE_RECORD_INVALID")
    return protocol, protocol_digest, _mask_sha256_file(protocol_path), freeze_path, receipt_digest


def _validate_mask_dataset_record(
    record_path: Path,
    manifest: Mapping[str, Any],
) -> DatasetRecord:
    if _mask_sha256_file(record_path) != manifest["aime_record_sha256"]:
        raise SegmentationTrainingError("MASK_AIME_DATASET_RECORD_HASH_MISMATCH")
    try:
        record = DatasetRecord.from_dict(_read_mask_json(record_path, "MASK_AIME_DATASET_RECORD_INVALID"))
    except (TypeError, ValueError) as exc:
        raise SegmentationTrainingError("MASK_AIME_DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != manifest["dataset_id"]
        or record.version != manifest["dataset_version"]
        or record.admission_status.value != "ACCEPTED"
    ):
        raise SegmentationTrainingError("MASK_AIME_DATASET_RECORD_NOT_ACCEPTED_FOR_SOURCE")
    return record


def _mask_git_provenance(repository_root: Path) -> tuple[str, str]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repository_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            cwd=repository_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repository_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SegmentationTrainingError("MASK_GIT_PROVENANCE_UNAVAILABLE") from exc
    if len(commit) not in (40, 64) or len(tree) not in (40, 64):
        raise SegmentationTrainingError("MASK_GIT_PROVENANCE_HASH_INVALID")
    if dirty:
        raise SegmentationTrainingError("MASK_GIT_WORKTREE_DIRTY")
    return commit, tree


def _git_provenance(repository_root: Path) -> tuple[str, str]:
    """Stable hook for tests and the mask runner's Git provenance check."""
    return _mask_git_provenance(repository_root)


def _normalise_mask_dicom(image: Any) -> tuple[np.ndarray, np.ndarray]:
    """Normalize modality values and return the source-pixel validity mask."""
    stored = np.asarray(image.pixels)
    if stored.ndim != 2 or stored.size == 0:
        raise SegmentationTrainingError("MASK_DICOM_PIXEL_ARRAY_INVALID")
    valid = np.isfinite(stored)
    padding = image.metadata.pixel_padding_value
    if padding is not None:
        limit = image.metadata.pixel_padding_range_limit
        padding_low = padding if limit is None else min(padding, limit)
        padding_high = padding if limit is None else max(padding, limit)
        valid &= ~((stored >= padding_low) & (stored <= padding_high))
    if not valid.any():
        raise SegmentationTrainingError("MASK_IMAGE_HAS_NO_VALID_PIXELS")
    values = np.asarray(derive_modality_representation(image).pixels, dtype=np.float32)
    if values.shape != stored.shape or not np.isfinite(values[valid]).all():
        raise SegmentationTrainingError("MASK_MODALITY_REPRESENTATION_INVALID")
    low, high = np.percentile(values[valid], [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise SegmentationTrainingError("MASK_IMAGE_INTENSITY_RANGE_INVALID")
    normalized = np.zeros(values.shape, dtype=np.float32)
    normalized[valid] = np.clip((values[valid] - low) / (high - low), 0.0, 1.0)
    photometric = image.metadata.photometric_interpretation
    if photometric == "MONOCHROME1":
        normalized[valid] = 1.0 - normalized[valid]
    elif photometric != "MONOCHROME2":
        raise SegmentationTrainingError("MASK_PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")
    return np.ascontiguousarray(normalized), np.ascontiguousarray(valid)


def _normalise_dicom_file(
    path: Path,
    image_record: Mapping[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """Decode one DICOM, verify file/pixel digests and normalize modality intensities."""
    image = read_dicom(path)
    if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
        raise SegmentationTrainingError("MASK_DICOM_ACQUISITION_UNSUPPORTED")
    if image.source_file_sha256 != image_record.get("image_sha256"):
        raise SegmentationTrainingError("MASK_DICOM_SOURCE_HASH_CHANGED")
    if image.metadata.view_position != image_record.get("view_position"):
        raise SegmentationTrainingError("MASK_DICOM_VIEW_POSITION_MISMATCH")
    if image.metadata.laterality != image_record.get("laterality"):
        raise SegmentationTrainingError("MASK_DICOM_LATERALITY_MISMATCH")
    pixels = np.asarray(image.pixels)
    expected_shape = (int(image_record["height"]), int(image_record["width"]))
    if pixels.shape != expected_shape:
        raise SegmentationTrainingError("MASK_DICOM_DIMENSIONS_DO_NOT_MATCH_MANIFEST")
    pixel_digest = hashlib.sha256(
        np.ascontiguousarray(pixels).tobytes(order="C")
    ).hexdigest()
    if pixel_digest != image_record.get("pixel_sha256"):
        raise SegmentationTrainingError("MASK_DICOM_PIXEL_HASH_CHANGED")
    return _normalise_mask_dicom(image)


def _mask_soft_dice_loss(torch: Any, logits: Any, target: Any) -> Any:
    valid = target != IGNORE_INDEX
    if not bool(valid.any().item()):
        # A fully padded tile contributes a differentiable zero, never background.
        return logits.sum() * 0.0
    class_count = int(logits.shape[1])
    safe_target = target.clamp(min=0, max=class_count - 1)
    one_hot = torch.nn.functional.one_hot(safe_target, num_classes=class_count).permute(0, 3, 1, 2).float()
    valid_float = valid.unsqueeze(1).float()
    probabilities = torch.softmax(logits, dim=1) * valid_float
    one_hot = one_hot * valid_float
    dimensions = (0, 2, 3)
    intersection = (probabilities * one_hot).sum(dim=dimensions)
    denominator = probabilities.sum(dim=dimensions) + one_hot.sum(dim=dimensions)
    dice = (2.0 * intersection + 1.0) / (denominator + 1.0)
    cross_entropy = torch.nn.functional.cross_entropy(
        logits,
        target,
        ignore_index=IGNORE_INDEX,
    )
    # Dice is undefined as a foreground reference for classes absent in the
    # batch. CE still penalizes false-positive logits for those classes.
    foreground_present = one_hot.sum(dim=dimensions)[1:] > 0
    if bool(foreground_present.any().item()):
        soft_dice = 1.0 - dice[1:][foreground_present].mean()
    else:
        soft_dice = logits.sum() * 0.0
    return cross_entropy + soft_dice


def _torch_loss(torch: Any, logits: Any, targets: Any, *, num_classes: int) -> Any:
    if int(logits.shape[1]) != num_classes:
        raise SegmentationTrainingError("MASK_LOSS_CLASS_COUNT_MISMATCH")
    return _mask_soft_dice_loss(torch, logits, targets)


def _build_mask_tile_records(
    entries: Sequence[Mapping[str, Any]],
    *,
    patch_size: int,
    tiles_per_image_per_epoch: int,
    seed: int,
    shuffle_images: bool,
) -> list[dict[str, int]]:
    rng = random.Random(seed)
    image_order = list(range(len(entries)))
    if shuffle_images:
        rng.shuffle(image_order)
    records: list[dict[str, int]] = []
    for image_index in image_order:
        image = entries[image_index]
        coordinates = list(source_grid_tile_coordinates(
            int(image["height"]),
            int(image["width"]),
            patch_size,
        ))
        if tiles_per_image_per_epoch > 0 and len(coordinates) > tiles_per_image_per_epoch:
            coordinates = rng.sample(coordinates, tiles_per_image_per_epoch)
        if shuffle_images:
            rng.shuffle(coordinates)
        for top, left, valid_height, valid_width in coordinates:
            records.append({
                "image_index": image_index,
                "top": top,
                "left": left,
                "valid_height": valid_height,
                "valid_width": valid_width,
            })
    return records


def _mask_tile_collate(torch: Any, batch: list[tuple[Any, Any, str]]) -> tuple[Any, Any, list[str]]:
    images, masks, patients = zip(*batch, strict=True)
    return torch.stack(images), torch.stack(masks), list(patients)


def _patient_metrics(patient_confusions: Mapping[str, np.ndarray]) -> dict[str, Any]:
    """Aggregate per-patient metrics with equal patient weight, without persisting IDs."""
    if not patient_confusions:
        raise ValueError("At least one patient confusion matrix is required.")
    patient_results = [
        metrics_from_confusion_matrix(np.asarray(matrix, dtype=np.int64))
        for matrix in patient_confusions.values()
    ]
    macro_by_metric: dict[str, list[float]] = {
        "dice": [],
        "iou": [],
        "sensitivity": [],
    }
    class_values: dict[str, dict[str, list[float]]] = {}
    for result in patient_results:
        for metric in macro_by_metric:
            values = [
                float(class_result[metric])
                for class_result in result["class_metrics"].values()
                if class_result[metric] is not None
            ]
            if values:
                macro_by_metric[metric].append(float(np.mean(values)))
        for class_id, class_result in result["class_metrics"].items():
            for metric in macro_by_metric:
                value = class_result[metric]
                if value is not None:
                    class_values.setdefault(class_id, {}).setdefault(metric, []).append(float(value))
    return {
        "estimand": "MEAN_PATIENT_METRICS",
        "patient_count": len(patient_results),
        "macro_mean_patient_dice": (
            float(np.mean(macro_by_metric["dice"])) if macro_by_metric["dice"] else None
        ),
        "macro_mean_patient_iou": (
            float(np.mean(macro_by_metric["iou"])) if macro_by_metric["iou"] else None
        ),
        "macro_mean_patient_sensitivity": (
            float(np.mean(macro_by_metric["sensitivity"]))
            if macro_by_metric["sensitivity"] else None
        ),
        "mean_patient_class_metrics": {
            class_id: {
                metric: float(np.mean(values))
                for metric, values in metrics.items()
            }
            for class_id, metrics in class_values.items()
        },
    }


def _aggregate_mask_reader_agreement(
    image_reports: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Average reader agreement within each image, then equally across images."""
    def summarize(records_by_image: Sequence[Sequence[Mapping[str, Any]]], sample_key: str) -> dict[str, Any]:
        exact_by_image: list[float] = []
        class_metric_by_image: dict[str, dict[str, list[float]]] = {}
        record_count = 0
        image_count_by_class_metric: dict[str, dict[str, int]] = {}
        record_count_by_class_metric: dict[str, dict[str, int]] = {}
        for image_records in records_by_image:
            record_count += len(image_records)
            exact_values = [
                float(item["exact_pixel_agreement"])
                for item in image_records
                if isinstance(item.get("exact_pixel_agreement"), (int, float))
                and not isinstance(item.get("exact_pixel_agreement"), bool)
                and math.isfinite(item["exact_pixel_agreement"])
            ]
            if exact_values:
                exact_by_image.append(float(np.mean(exact_values)))
            per_class: dict[str, dict[str, list[float]]] = {}
            for item in image_records:
                classes = item.get("class_metrics")
                if not isinstance(classes, dict):
                    continue
                for class_name, metrics in classes.items():
                    if not isinstance(metrics, dict):
                        continue
                    for metric in ("dice", "iou"):
                        value = metrics.get(metric)
                        if (
                            isinstance(value, (int, float))
                            and not isinstance(value, bool)
                            and math.isfinite(value)
                        ):
                            per_class.setdefault(class_name, {}).setdefault(metric, []).append(float(value))
            for class_name, metrics in per_class.items():
                for metric, values in metrics.items():
                    class_metric_by_image.setdefault(class_name, {}).setdefault(metric, []).append(
                        float(np.mean(values))
                    )
                    image_count_by_class_metric.setdefault(class_name, {})[metric] = (
                        image_count_by_class_metric.get(class_name, {}).get(metric, 0) + 1
                    )
                    record_count_by_class_metric.setdefault(class_name, {})[metric] = (
                        record_count_by_class_metric.get(class_name, {}).get(metric, 0)
                        + len(values)
                    )
        return {
            sample_key: record_count,
            "image_count_with_defined_exact_agreement": len(exact_by_image),
            "mean_exact_pixel_agreement_equal_image_weight": (
                float(np.mean(exact_by_image)) if exact_by_image else None
            ),
            "mean_class_metrics_equal_image_weight": {
                class_name: {
                    metric: float(np.mean(values)) if values else None
                    for metric, values in metrics.items()
                }
                for class_name, metrics in class_metric_by_image.items()
            },
            "image_count_by_class_metric": image_count_by_class_metric,
            "record_count_by_class_metric": record_count_by_class_metric,
            "limitations": [
                "Agreement is first averaged within image and then equally across images.",
                "This is descriptive image-level aggregation, not patient-level inference.",
                "No reader, image or patient identifier is included in the persisted summary.",
            ],
        }

    pairwise_by_image = [
        report.get("pairwise", {}).get("pairs", [])
        for report in image_reports
    ]
    adjudicated_by_image = [
        report.get("adjudicated", {}).get("reader_comparisons", [])
        for report in image_reports
    ]
    if not image_reports:
        return {
            "status": "NOT_EVALUABLE",
            "annotated_image_count": 0,
            "pairwise": summarize([], "reader_pair_count"),
            "adjudicated_vs_reader": summarize([], "reader_comparison_count"),
            "limitations": ["No annotated mask images were loaded for this split."],
        }
    return {
        "status": "ESTIMATED_DESCRIPTIVE_AGREEMENT",
        "unit": "IMAGE_LEVEL_EQUAL_IMAGE_WEIGHT",
        "annotated_image_count": len(image_reports),
        "pairwise": summarize(pairwise_by_image, "reader_pair_count"),
        "adjudicated_vs_reader": summarize(
            adjudicated_by_image,
            "reader_comparison_count",
        ),
        "limitations": [
            "Reader concordance is descriptive reference-quality evidence, not a model-performance endpoint.",
            "Image-level agreement aggregation is not an inferential or patient-level confidence interval.",
            "The adjudicated mask is the protocol-defined consensus, not an independent gold standard.",
        ],
    }


def _mask_patient_score(patient_confusions: Mapping[str, np.ndarray]) -> dict[str, Any]:
    try:
        result = _patient_metrics(patient_confusions)
    except ValueError as exc:
        raise SegmentationTrainingError("MASK_PATIENT_CONFUSION_SET_EMPTY") from exc
    if result["macro_mean_patient_dice"] is None:
        raise SegmentationTrainingError("MASK_PATIENT_DICE_SELECTION_SCORE_EMPTY")
    return result


def _evaluate_mask_tiles(
    model: Any,
    loader: Any,
    *,
    torch: Any,
    device: Any,
    num_classes: int,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    model.eval()
    patient_confusions: dict[str, np.ndarray] = {}
    with torch.no_grad():
        for images, targets, patients in loader:
            logits = model(images.to(device, non_blocking=True))
            predictions = torch.argmax(logits, dim=1).detach().cpu().numpy()
            references = targets.detach().cpu().numpy()
            for reference, prediction, patient in zip(references, predictions, patients, strict=True):
                confusion = confusion_matrix_from_masks(
                    reference,
                    prediction,
                    num_classes=num_classes,
                )
                if patient not in patient_confusions:
                    patient_confusions[patient] = np.zeros(
                        (num_classes, num_classes),
                        dtype=np.int64,
                    )
                patient_confusions[patient] += confusion
    if not patient_confusions:
        raise SegmentationTrainingError("MASK_EVALUATION_LOADER_EMPTY")
    return patient_confusions, _mask_patient_score(patient_confusions)


def _aggregate_mask_confusions(patient_confusions: Mapping[str, np.ndarray]) -> np.ndarray:
    if not patient_confusions:
        raise SegmentationTrainingError("MASK_AGGREGATE_CONFUSIONS_EMPTY")
    return np.sum(list(patient_confusions.values()), axis=0).astype(np.int64)


def _atomic_mask_json(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise SegmentationTrainingError("MASK_OUTPUT_PATH_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise SegmentationTrainingError("MASK_OUTPUT_PATH_SYMLINK_REJECTED")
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


def _claim_mask_test_receipt(path: Path, payload: dict[str, Any]) -> str:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise SegmentationTrainingError("MASK_TEST_RECEIPT_PATH_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise SegmentationTrainingError("MASK_TEST_RECEIPT_PATH_SYMLINK_REJECTED")
    raw = (
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise SegmentationTrainingError("MASK_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET_TARGET") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def _create_sealed_test_receipt(path: Path, payload: dict[str, Any]) -> str:
    """Compatibility-stable receipt hook used by the task-specific runner."""
    return _claim_mask_test_receipt(path, payload)


def train_mask_unet(
    *,
    data_root: str | Path,
    mask_manifest_path: str | Path,
    split_manifest_path: str | Path,
    dataset_record_path: str | Path,
    protocol_path: str | Path,
    output_dir: str | Path,
    repository_root: str | Path,
    device_name: str | None = None,
    experiment_id: str | None = None,
    experiment_bundle_path: str | Path | None = None,
    experiment_registry_path: str | Path | None = None,
    experiment_trust_store_path: str | Path | None = None,
    result_report_path: str = "result-report.json",
) -> dict[str, Any]:
    """Train one task-specific U-Net; optionally bind it to an active frozen experiment."""
    repository = Path(repository_root).expanduser().resolve(strict=True)
    data = _resolve_external_mask_input(data_root, repository_root=repository, expect_directory=True)
    manifest_path = _resolve_external_mask_input(mask_manifest_path, repository_root=repository)
    split_path = _resolve_external_mask_input(split_manifest_path, repository_root=repository)
    record_path = _resolve_external_mask_input(dataset_record_path, repository_root=repository)
    protocol_file = _resolve_repository_mask_protocol(protocol_path, repository_root=repository)
    output = Path(output_dir).expanduser().absolute()
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise SegmentationTrainingError("MASK_OUTPUT_PATH_SYMLINK_REJECTED")
    try:
        output.resolve().relative_to(repository)
    except ValueError:
        pass
    else:
        raise SegmentationTrainingError("MASK_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(data)
    except ValueError:
        pass
    else:
        raise SegmentationTrainingError("MASK_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise SegmentationTrainingError("MASK_OUTPUT_MUST_BE_NEW_OR_EMPTY")

    manifest = load_mask_manifest(manifest_path)
    errors = validate_mask_manifest_dict(manifest)
    if errors:
        raise SegmentationTrainingError(";".join(errors))
    target_task_id = manifest["target_task_id"]
    target_family = manifest["target_family"]
    protocol, protocol_digest, protocol_file_digest, freeze_path = _validate_mask_protocol(
        protocol_file,
        repository_root=repository,
        mask_manifest=manifest,
    )
    target_id = str(protocol["target_id"])
    target_spec = next(
        target for target in manifest["targets"]
        if target["target_id"] == target_id
    )
    freeze_digest = str(protocol["freeze_record_sha256"])
    pathway_id = protocol["pathway_id"]
    workspace = validate_research_workspace(
        repository / "docs" / "research" / "registry" / "evidence_registry.json",
        repository / "docs" / "research" / "pathways" / pathway_id / "PATHWAY.json",
        protocol_file,
        repository_root=repository,
        validation_matrix_path=repository / "docs" / "validation" / "master_validation_matrix.json",
    )
    if workspace.get("status") != "PASS":
        raise SegmentationTrainingError("MASK_PROTOCOL_NOT_VALID_IN_RESEARCH_OS")
    _validate_mask_dataset_record(record_path, manifest)
    split = _read_mask_json(split_path, "MASK_SPLIT_MANIFEST_INVALID")
    split_errors = validate_mask_split(split, manifest)
    if split_errors:
        raise SegmentationTrainingError(";".join(split_errors))

    receipt_path = data / "analysis-control" / (
        f"sealed-mask-test-{manifest['dataset_id']}-{target_id}.json"
    )
    if receipt_path.exists() or receipt_path.is_symlink():
        raise SegmentationTrainingError("MASK_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET_TARGET")
    git_commit, git_tree = _git_provenance(repository)
    model_config = dict(protocol["model"])
    training_config = dict(protocol["training"])
    evaluation_config = dict(protocol["evaluation"])
    class_map = dict(target_spec["class_map"])
    experiment_registry: ExperimentRegistry | None = None
    experiment_preflight: dict[str, Any] | None = None
    if (experiment_id is None) != (experiment_bundle_path is None):
        raise SegmentationTrainingError("MASK_EXPERIMENT_ID_AND_BUNDLE_MUST_BE_PROVIDED_TOGETHER")
    if experiment_id is not None and experiment_bundle_path is not None:
        registry_path = (
            Path(experiment_registry_path).expanduser()
            if experiment_registry_path is not None
            else repository / ".oncoprecision" / "experiments.sqlite3"
        )
        if not registry_path.is_absolute():
            registry_path = repository / registry_path
        experiment_registry = ExperimentRegistry(registry_path)
        seed_value = int(training_config["seed"])
        try:
            experiment_preflight = validate_training_result_preflight(
                registry=experiment_registry,
                experiment_id=experiment_id,
                bundle_path=experiment_bundle_path,
                repository_root=repository,
                expected_provenance={
                    "protocol_sha256": protocol_digest,
                    "dataset_manifest_sha256": manifest["manifest_sha256"],
                    "split_manifest_sha256": split["split_manifest_sha256"],
                    "code_commit_sha": git_commit,
                    "code_tree_sha": git_tree,
                },
                expected_runtime={
                    "python_version": platform.python_version(),
                    "platform": platform.platform(),
                    "oncoprecision_version": __version__,
                },
                expected_random_seeds={
                    "python": seed_value,
                    "numpy": seed_value,
                    "torch": seed_value,
                },
                expected_configuration={
                    "model": model_config,
                    "training": training_config,
                    "class_map": class_map,
                    "target_task_id": target_task_id,
                    "target_family": target_family,
                    "target_id": target_id,
                },
                expected_identity={
                    "pathway_id": str(pathway_id),
                    "protocol_id": str(protocol["protocol_id"]),
                    "dataset_id": str(manifest["dataset_id"]),
                    "dataset_version": str(manifest["dataset_version"]),
                },
            )
        except (TrainingResultAdapterError, ValueError, OSError) as exc:
            raise SegmentationTrainingError(
                f"MASK_EXPERIMENT_REGISTRY_PREFLIGHT_FAILED:{type(exc).__name__}"
            ) from exc

    try:
        import torch
    except ImportError as exc:
        raise SegmentationTrainingError(
            'Segmentation dependencies are missing. Install with: pip install -e ".[training]"'
        ) from exc

    torch.manual_seed(int(training_config["seed"]))
    random.seed(int(training_config["seed"]))
    np.random.seed(int(training_config["seed"]))
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(int(training_config["seed"]))
    torch.use_deterministic_algorithms(True, warn_only=True)
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True
    device = torch.device(device_name or ("cuda" if torch.cuda.is_available() else "cpu"))
    if device.type == "cuda" and not torch.cuda.is_available():
        raise SegmentationTrainingError("MASK_CUDA_REQUESTED_BUT_UNAVAILABLE")

    patient_to_split = {
        patient: split_name
        for split_name, patients in split["splits"].items()
        for patient in patients
    }
    selected_entries = {
        name: [
            image
            for image in manifest["images"]
            if patient_to_split[image["patient_group_hmac_sha256"]] == name
            and next(
                annotation
                for annotation in image["target_annotations"]
                if annotation["target_id"] == target_id
            )["annotation_state"] in {"ANNOTATED", "KNOWN_NEGATIVE"}
        ]
        for name in ("train", "validation", "test")
    }
    if (
        not selected_entries["train"]
        or not selected_entries["validation"]
        or not selected_entries["test"]
    ):
        raise SegmentationTrainingError("MASK_TRAIN_VALIDATION_OR_TEST_REFERENCE_IMAGES_EMPTY")

    num_classes = len(class_map) + 1
    patch_size = int(model_config["patch_size"])
    batch_size = int(training_config["batch_size"])
    bootstrap_draws = int(evaluation_config["patient_cluster_bootstrap_draws"])

    class MaskTileDataset(torch.utils.data.Dataset):
        def __init__(
            self,
            entries: Sequence[Mapping[str, Any]],
            records: Sequence[Mapping[str, int]],
        ) -> None:
            self.entries = entries
            self.records = records
            self.cache: OrderedDict[str, tuple[np.ndarray, np.ndarray, str]] = OrderedDict()
            self.reader_agreement_reports: list[dict[str, Any]] = []

        def __len__(self) -> int:
            return len(self.records)

        def _load_image_and_mask(self, image_index: int) -> tuple[np.ndarray, np.ndarray, str]:
            item = self.entries[image_index]
            image_uid = str(item["image_uid"])
            if image_uid in self.cache:
                self.cache.move_to_end(image_uid)
                return self.cache[image_uid]
            source_path = _resolve_mask_source_file(str(item["relative_path"]), data_root=data)
            normalized, valid_pixels = _normalise_dicom_file(source_path, item)
            annotation = next(
                value
                for value in item["target_annotations"]
                if value["target_id"] == target_id
            )
            state = annotation["annotation_state"]
            if state == "ANNOTATED":
                mask, reader_masks = validate_mask_artifact_bundle_file(
                    annotation["mask_artifact"],
                    data_root=data,
                    expected_shape=(int(item["height"]), int(item["width"])),
                    class_map=class_map,
                )
                # Reader agreement is computed only on the original valid
                # source-pixel grid; DICOM padding is not treated as agreement.
                self.reader_agreement_reports.append({
                    "pairwise": pairwise_mask_reader_agreement(
                        reader_masks,
                        class_map=class_map,
                        valid_pixel_mask=valid_pixels,
                    ),
                    "adjudicated": adjudicated_mask_reader_agreement(
                        mask,
                        reader_masks,
                        class_map=class_map,
                        valid_pixel_mask=valid_pixels,
                    ),
                })
            elif state == "KNOWN_NEGATIVE":
                # Explicit target-specific negative evidence authorizes an in-memory all-background mask.
                mask = np.zeros((int(item["height"]), int(item["width"])), dtype=np.uint8)
            else:
                raise SegmentationTrainingError("MASK_SELECTED_IMAGE_IS_NOT_SUPERVISED")
            mask = np.asarray(mask).copy()
            mask[~valid_pixels] = IGNORE_INDEX
            result = (normalized, mask, str(item["patient_group_hmac_sha256"]))
            self.cache[image_uid] = result
            self.cache.move_to_end(image_uid)
            while len(self.cache) > 1:
                self.cache.popitem(last=False)
            return result

        def __getitem__(self, index: int) -> tuple[Any, Any, str]:
            record = self.records[index]
            image, mask, patient = self._load_image_and_mask(int(record["image_index"]))
            image_tile = extract_image_tile(
                image,
                top=int(record["top"]),
                left=int(record["left"]),
                tile_size=patch_size,
            )
            mask_tile = extract_mask_tile(
                mask,
                top=int(record["top"]),
                left=int(record["left"]),
                tile_size=patch_size,
            )
            return (
                torch.from_numpy(image_tile).unsqueeze(0),
                torch.from_numpy(mask_tile.astype(np.int64, copy=False)),
                patient,
            )

    def make_loader(
        entries: Sequence[Mapping[str, Any]],
        *,
        training: bool,
        epoch: int,
    ) -> Any:
        records = _build_mask_tile_records(
            entries,
            patch_size=patch_size,
            tiles_per_image_per_epoch=(
                int(training_config["tiles_per_image_per_epoch"]) if training else 0
            ),
            seed=int(training_config["seed"]) + epoch,
            shuffle_images=training,
        )
        if not records:
            raise SegmentationTrainingError("MASK_TILE_DATASET_EMPTY")
        dataset = MaskTileDataset(entries, records)
        return torch.utils.data.DataLoader(
            dataset,
            batch_size=batch_size,
            shuffle=False,
            num_workers=0,
            pin_memory=device.type == "cuda",
            collate_fn=lambda batch: _mask_tile_collate(torch, batch),
        )

    model = build_unet_model(
        torch,
        num_classes=num_classes,
        model_config=model_config,
    ).to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=float(training_config["learning_rate"]),
        weight_decay=float(training_config["weight_decay"]),
    )
    output.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output / "best_unet.pt"
    best_score = -math.inf
    best_epoch = 0
    stale_epochs = 0
    max_epochs = int(training_config["max_epochs"])
    patience = int(training_config["patience"])
    epoch_history: list[dict[str, Any]] = []
    best_validation_summary: dict[str, Any] | None = None

    for epoch in range(1, max_epochs + 1):
        model.train()
        loader = make_loader(selected_entries["train"], training=True, epoch=epoch)
        total_loss = 0.0
        batches = 0
        skipped_empty_batches = 0
        for images, masks, _ in loader:
            images_device = images.to(device, non_blocking=True)
            masks_device = masks.to(device, non_blocking=True)
            if not bool((masks_device != IGNORE_INDEX).any().item()):
                skipped_empty_batches += 1
                continue
            logits = model(images_device)
            loss = _mask_soft_dice_loss(torch, logits, masks_device)
            if not torch.isfinite(loss):
                raise SegmentationTrainingError("MASK_TRAINING_LOSS_NONFINITE")
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(
                model.parameters(),
                float(training_config["gradient_clip_norm"]),
            )
            optimizer.step()
            total_loss += float(loss.detach().cpu().item())
            batches += 1
        training_reader_agreement = _aggregate_mask_reader_agreement(
            loader.dataset.reader_agreement_reports
        )
        if batches == 0:
            raise SegmentationTrainingError("MASK_TRAINING_LOADER_EMPTY")

        validation_loader = make_loader(selected_entries["validation"], training=False, epoch=0)
        validation_confusions, validation_summary = _evaluate_mask_tiles(
            model,
            validation_loader,
            torch=torch,
            device=device,
            num_classes=num_classes,
        )
        validation_reader_agreement = _aggregate_mask_reader_agreement(
            validation_loader.dataset.reader_agreement_reports
        )
        score = float(validation_summary["macro_mean_patient_dice"])
        epoch_history.append({
            "epoch": epoch,
            "mean_training_loss": total_loss / batches,
            "skipped_all_ignore_batches": skipped_empty_batches,
            "validation_macro_mean_patient_dice": score,
            "validation_patient_count": validation_summary["patient_count"],
            "validation_mean_patient_dice_by_class": validation_summary["mean_patient_class_metrics"],
            "training_reader_agreement": training_reader_agreement,
            "validation_reader_agreement": validation_reader_agreement,
        })
        if score > best_score:
            best_score = score
            best_epoch = epoch
            stale_epochs = 0
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".best-unet.",
                suffix=".pt",
                dir=output,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                torch.save({
                    "state_dict": model.state_dict(),
                    "model_config": model_config,
                    "class_map": class_map,
                    "target_id": target_id,
                    "target_task_id": target_task_id,
                    "protocol_sha256": protocol_digest,
                    "mask_manifest_sha256": manifest["manifest_sha256"],
                    "best_epoch": best_epoch,
                    "validation_macro_mean_patient_dice": best_score,
                }, temporary)
                os.replace(temporary, checkpoint_path)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
            best_validation_summary = validation_summary
            best_reader_agreement = {
                "training": training_reader_agreement,
                "validation": validation_reader_agreement,
            }
        else:
            stale_epochs += 1
        if stale_epochs >= patience:
            break

    if best_epoch == 0 or best_validation_summary is None or not checkpoint_path.is_file():
        raise SegmentationTrainingError("MASK_VALIDATION_CHECKPOINT_NOT_SELECTED")
    checkpoint_sha256 = _mask_sha256_file(checkpoint_path)
    checkpoint = torch.load(checkpoint_path, map_location=device, weights_only=True)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    receipt_payload = {
        "schema_version": "1.0",
        "dataset_id": manifest["dataset_id"],
        "target_task_id": target_task_id,
        "target_id": target_id,
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "mask_manifest_sha256": manifest["manifest_sha256"],
        "split_manifest_sha256": split["split_manifest_sha256"],
        "protocol_sha256": protocol_digest,
        "protocol_file_sha256": protocol_file_digest,
        "freeze_record_sha256": freeze_digest,
        "checkpoint_sha256": checkpoint_sha256,
        "validation_macro_mean_patient_dice": best_score,
        "test_access_started_utc": datetime.now(timezone.utc).isoformat(),
        "policy": "ONE_TIME_AFTER_CHECKPOINT_FREEZE",
    }
    receipt_sha256 = _create_sealed_test_receipt(receipt_path, receipt_payload)

    # Test image and mask bytes are first resolved after the one-time receipt claim.
    test_loader = make_loader(selected_entries["test"], training=False, epoch=0)
    test_confusions, test_patient_summary = _evaluate_mask_tiles(
        model,
        test_loader,
        torch=torch,
        device=device,
        num_classes=num_classes,
    )
    test_reader_agreement = _aggregate_mask_reader_agreement(
        test_loader.dataset.reader_agreement_reports
    )
    aggregate_confusion = _aggregate_mask_confusions(test_confusions)
    test_metrics = metrics_from_confusion_matrix(aggregate_confusion)
    bootstrap = patient_cluster_bootstrap(
        test_confusions,
        num_classes=num_classes,
        draws=bootstrap_draws,
        seed=int(training_config["seed"]) + 20_000,
    )
    run_manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": (
            experiment_preflight["run_id"]
            if experiment_preflight is not None
            else f"mask-unet-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        ),
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "status": "MASK_SEGMENTATION_RESEARCH_BASELINE_COMPLETE",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "target_task_id": target_task_id,
        "target_family": target_family,
        "target_id": target_id,
        "dataset_id": manifest["dataset_id"],
        "dataset_version": manifest["dataset_version"],
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": protocol_digest,
        "protocol_file_sha256": protocol_file_digest,
        "freeze_record_reference": protocol["freeze_record_reference"],
        "freeze_record_sha256": freeze_digest,
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "mask_manifest_sha256": manifest["manifest_sha256"],
        "split_manifest_sha256": split["split_manifest_sha256"],
        "aime_record_sha256": _mask_sha256_file(record_path),
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "model": model_config,
        "training": training_config,
        "class_map": class_map,
        "random_seeds": {
            "python": int(training_config["seed"]),
            "numpy": int(training_config["seed"]),
            "torch": int(training_config["seed"]),
        },
        "checkpoint_sha256": checkpoint_sha256,
        "best_epoch": best_epoch,
        "validation_macro_mean_patient_dice": best_score,
        "validation_patient_selection": best_validation_summary,
        "epoch_history": epoch_history,
        "test_access_receipt_sha256": receipt_sha256,
        "test_receipt_path": str(receipt_path.relative_to(data)),
        "test_aggregate_metrics": test_metrics,
        "test_patient_level_summary": test_patient_summary,
        "test_patient_cluster_bootstrap": bootstrap,
        "reader_agreement": {
            **best_reader_agreement,
            "test": test_reader_agreement,
        },
        "artifacts": [{
            "path": checkpoint_path.name,
            "sha256": checkpoint_sha256,
            "byte_size": checkpoint_path.stat().st_size,
        }],
        "runtime": {
            "python": platform.python_version(),
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "oncoprecision_version": __version__,
            "numpy": np.__version__,
            "torch": str(torch.__version__),
            "device": str(device),
        },
        "limitations": [
            "Reader-adjudicated masks are the reference; they do not establish histopathology.",
            "Unknown and not-applicable annotations are excluded from supervised loss and reference metrics.",
            "Known negatives are represented as all-background masks only when explicit target-specific negative evidence is present.",
            "The U-Net is a non-pretrained research baseline, not a clinical system.",
            "Patient-cluster intervals quantify sampling variability within this cohort only.",
        ],
    }
    final_git_commit, final_git_tree = _git_provenance(repository)
    if (final_git_commit != git_commit or final_git_tree != git_tree):
        raise SegmentationTrainingError("MASK_RESEARCH_REPOSITORY_CHANGED_DURING_RUN")
    final_record = _read_mask_json(freeze_path, "MASK_PROTOCOL_FREEZE_RECORD_INVALID")
    final_record_payload = {
        key: value for key, value in final_record.items() if key != "record_sha256"
    }
    if (
        _mask_sha256_file(protocol_file) != protocol_file_digest
        or canonical_sha256(final_record_payload) != freeze_digest
        or final_record.get("record_sha256") != freeze_digest
    ):
        raise SegmentationTrainingError("MASK_PROTOCOL_OR_FREEZE_RECEIPT_CHANGED_DURING_RUN")
    test_metrics_path = output / "test_metrics.json"
    _atomic_mask_json(test_metrics_path, {
        "aggregate": test_metrics,
        "patient_level": test_patient_summary,
        "patient_cluster_bootstrap": bootstrap,
        "reader_agreement": test_reader_agreement,
        "test_access_receipt_sha256": receipt_sha256,
    })
    run_manifest["artifacts"].append({
        "path": test_metrics_path.name,
        "sha256": _mask_sha256_file(test_metrics_path),
        "byte_size": test_metrics_path.stat().st_size,
    })
    run_manifest["run_manifest_sha256"] = canonical_sha256(run_manifest)
    _atomic_mask_json(output / "run_manifest.json", run_manifest)
    registry_registration: dict[str, Any] | None = None
    if experiment_registry is not None and experiment_id is not None and experiment_bundle_path is not None:
        try:
            registry_registration = record_training_result(
                registry=experiment_registry,
                experiment_id=experiment_id,
                bundle_path=experiment_bundle_path,
                repository_root=repository,
                run_root=output,
                report_path=result_report_path,
                trust_store_path=experiment_trust_store_path,
            )
        except (TrainingResultAdapterError, ValueError, OSError) as exc:
            # Training and sealed-test evaluation are already complete. Preserve
            # their immutable local artifacts and report registry failure
            # separately so the test receipt is never reset or retried.
            registry_registration = {
                "status": "REGISTRATION_FAILED",
                "reason_code": (
                    str(exc)
                    if isinstance(exc, TrainingResultAdapterError)
                    else type(exc).__name__
                ),
                "message": (
                    "The completed local run remains available. Correct the frozen "
                    "bundle/registry issue and record the same run manually; do not retrain."
                ),
            }
    return {
        "status": "MASK_SEGMENTATION_RESEARCH_BASELINE_COMPLETE",
        "dataset_id": manifest["dataset_id"],
        "target_task_id": target_task_id,
        "target_id": target_id,
        "protocol_id": protocol["protocol_id"],
        "protocol_sha256": protocol_digest,
        "best_epoch": best_epoch,
        "validation_macro_mean_patient_dice": best_score,
        "checkpoint_sha256": checkpoint_sha256,
        "test_access_receipt_sha256": receipt_sha256,
        "test_patient_count": test_patient_summary["patient_count"],
        "test_macro_mean_patient_dice": test_patient_summary["macro_mean_patient_dice"],
        "test_macro_mean_patient_iou": test_patient_summary["macro_mean_patient_iou"],
        "test_macro_mean_patient_sensitivity": test_patient_summary["macro_mean_patient_sensitivity"],
        "test_metrics": test_metrics,
        "run_manifest_sha256": run_manifest["run_manifest_sha256"],
        "output_artifact_count": len(run_manifest["artifacts"]) + 1,
        "experiment_registry_preflight": experiment_preflight,
        "experiment_registry_registration": registry_registration,
        "result_report_path": (
            result_report_path
            if registry_registration is not None
            and registry_registration.get("status") == "REGISTERED_AND_VERIFIED"
            else None
        ),
        "limitations": run_manifest["limitations"],
    }
