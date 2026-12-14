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
from pathlib import Path, PurePosixPath
import platform
import random
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np

from oncoprecision.datasets.masks import (
    MaskDatasetError,
    canonical_sha256,
    create_patient_grouped_mask_splits,
    load_mask_manifest,
    validate_mask_artifact_file,
    validate_mask_manifest_dict,
    validate_mask_split,
)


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
    """Bootstrap patient groups, never individual pixels or image tiles."""
    if not patient_confusions:
        raise ValueError("At least one patient confusion matrix is required.")
    if (
        not isinstance(draws, int) or isinstance(draws, bool) or draws < 100
        or not isinstance(seed, int) or isinstance(seed, bool) or seed < 0
    ):
        raise ValueError("Bootstrap draws/seed configuration is invalid.")
    patients = sorted(patient_confusions)
    matrices = []
    for patient in patients:
        matrix = np.asarray(patient_confusions[patient], dtype=np.int64)
        if matrix.shape != (num_classes, num_classes) or np.any(matrix < 0):
            raise ValueError("Patient confusion matrix dimensions/counts are invalid.")
        matrices.append(matrix)
    rng = np.random.default_rng(seed)
    scores: list[float] = []
    per_class: dict[str, list[float]] = {
        str(class_id): [] for class_id in range(1, num_classes)
    }
    for _ in range(draws):
        indices = rng.integers(0, len(matrices), size=len(matrices))
        aggregate = np.sum([matrices[index] for index in indices], axis=0)
        metrics = metrics_from_confusion_matrix(aggregate)
        macro = metrics["macro_foreground_dice"]
        if macro is not None:
            scores.append(macro)
        for class_id, values in metrics["class_metrics"].items():
            if values["dice"] is not None:
                per_class[class_id].append(values["dice"])
    def interval(values: list[float]) -> dict[str, float] | None:
        if not values:
            return None
        lower, upper = np.percentile(values, [2.5, 97.5])
        return {"lower_95": float(lower), "upper_95": float(upper)}
    return {
        "unit": "PATIENT",
        "patient_count": len(patients),
        "draws": draws,
        "seed": seed,
        "macro_foreground_dice_ci_95": interval(scores),
        "class_dice_ci_95": {
            class_id: interval(values) for class_id, values in per_class.items()
        },
        "limitations": [
            "Bootstrap intervals quantify patient-sampling variability in this cohort only.",
            "They do not establish external generalization or clinical utility.",
        ],
    }
