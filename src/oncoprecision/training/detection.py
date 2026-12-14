"""Research-only detector trainer for canonical spatial mammography datasets.

The trainer consumes only a validated spatial manifest and patient-level split.
It selects checkpoints on validation FROC and claims the sealed test partition
once, after a frozen protocol and checkpoint exist. Unknown images never enter
supervised loss or reference-based evaluation.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import random
import subprocess
import tempfile
from typing import Any, Mapping

import numpy as np

from oncoprecision.datasets.spatial import (
    canonical_sha256,
    load_spatial_manifest,
    sha256_file,
    validate_detection_split,
    validate_spatial_image_file,
)
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.dicom.representations import derive_modality_representation
from oncoprecision.evaluation.detection import Box, box_iou, froc_curve, match_detections
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.research_os import validate_research_workspace


SUPPORTED_DETECTOR_FAMILIES = {
    "FASTER_RCNN_MOBILENET_V3_LARGE_FPN",
    "FASTER_RCNN_RESNET50_FPN_V2",
    "RETINANET_RESNET50_FPN_V2",
}


class DetectionTrainingError(RuntimeError):
    """Raised when detection protocol, source, split or training evidence is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DetectionTrainingError("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                DetectionTrainingError("JSON_NONFINITE_VALUE")
            ),
        )
    except DetectionTrainingError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DetectionTrainingError(code) from exc
    if not isinstance(value, dict):
        raise DetectionTrainingError(code)
    return value


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DetectionTrainingError("OUTPUT_PATH_SYMLINK_REJECTED")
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


def _validate_protocol(
    path: Path,
    dataset_id: str,
    repository_root: Path,
) -> tuple[dict[str, Any], str, Path]:
    protocol = _read_json(path, "DETECTION_PROTOCOL_UNREADABLE_OR_INVALID")
    declared = protocol.get("protocol_sha256")
    payload = {
        key: value
        for key, value in protocol.items()
        if key not in {"protocol_sha256", "freeze_record_sha256"}
    }
    if not isinstance(declared, str) or canonical_sha256(payload) != declared:
        raise DetectionTrainingError("DETECTION_PROTOCOL_HASH_MISMATCH")
    if (
        protocol.get("schema_version") != "1.0"
        or protocol.get("pathway_id") != "full-field-detection"
        or protocol.get("dataset_id") != dataset_id
        or protocol.get("status") != "FROZEN"
        or protocol.get("patient_grouping_key") != "PATIENT"
        or protocol.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or protocol.get("sealed_test_policy") != "ONE_TIME_AFTER_CHECKPOINT_FREEZE"
    ):
        raise DetectionTrainingError("DETECTION_PROTOCOL_NOT_FROZEN_OR_SCOPE_MISMATCH")
    freeze_reference = protocol.get("freeze_record_reference")
    freeze_hash = protocol.get("freeze_record_sha256")
    if (
        not isinstance(freeze_reference, str)
        or not freeze_reference.strip()
        or "\\" in freeze_reference
        or PurePosixPath(freeze_reference).is_absolute()
        or PureWindowsPath(freeze_reference).is_absolute()
        or PureWindowsPath(freeze_reference).drive
        or any(part in {"", ".", ".."} for part in PurePosixPath(freeze_reference).parts)
        or not isinstance(freeze_hash, str)
        or len(freeze_hash) != 64
        or any(char not in "0123456789abcdef" for char in freeze_hash)
    ):
        raise DetectionTrainingError("DETECTION_PROTOCOL_FREEZE_EVIDENCE_MISSING")
    freeze_path = repository_root.joinpath(*PurePosixPath(freeze_reference).parts)
    if freeze_path.is_symlink() or any(parent.is_symlink() for parent in freeze_path.parents):
        raise DetectionTrainingError("DETECTION_PROTOCOL_FREEZE_RECORD_SYMLINK_REJECTED")
    if not freeze_path.is_file():
        raise DetectionTrainingError("DETECTION_PROTOCOL_FREEZE_RECORD_MISSING")
    freeze_record = _read_json(freeze_path, "DETECTION_PROTOCOL_FREEZE_RECORD_INVALID")
    record_payload = {
        key: value for key, value in freeze_record.items() if key != "record_sha256"
    }
    try:
        calculated_record_hash = canonical_sha256(record_payload)
    except (TypeError, ValueError):
        calculated_record_hash = None
    if (
        not isinstance(calculated_record_hash, str)
        or freeze_record.get("record_sha256") != calculated_record_hash
        or calculated_record_hash != freeze_hash
    ):
        raise DetectionTrainingError("DETECTION_PROTOCOL_FREEZE_RECORD_HASH_MISMATCH")
    if (
        freeze_record.get("schema_version") != "1.0"
        or freeze_record.get("protocol_id") != protocol.get("protocol_id")
        or freeze_record.get("protocol_version") != protocol.get("version")
        or freeze_record.get("protocol_sha256") != declared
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
        raise DetectionTrainingError("DETECTION_PROTOCOL_FREEZE_RECORD_INVALID")
    model = protocol.get("model")
    training = protocol.get("training")
    evaluation = protocol.get("evaluation")
    if not isinstance(model, dict) or not isinstance(training, dict) or not isinstance(evaluation, dict):
        raise DetectionTrainingError("DETECTION_PROTOCOL_CONFIGURATION_INVALID")
    if (
        model.get("family") not in SUPPORTED_DETECTOR_FAMILIES
        or model.get("pretrained_weights") is not None
        or not isinstance(model.get("min_size"), int)
        or not isinstance(model.get("max_size"), int)
        or model["min_size"] < 256
        or model["max_size"] < model["min_size"]
        or not isinstance(model.get("max_detections_per_image"), int)
        or isinstance(model.get("max_detections_per_image"), bool)
        or model["max_detections_per_image"] < 1
    ):
        raise DetectionTrainingError("DETECTION_MODEL_CONFIGURATION_INVALID")
    for key in ("box_nms_thresh", "box_score_thresh", "rpn_nms_thresh"):
        value = model.get(key)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or not 0 < value < 1
        ):
            raise DetectionTrainingError(f"DETECTION_MODEL_{key.upper()}_INVALID")
    if (
        model.get("input_channels") != 3
        or model.get("roi_policy") != "FULL_FIELD_NO_ROI_SUPPRESSION"
        or model.get("input_representation") != "MONOCHROME_NORMALIZED_TO_RGB_CHANNELS"
        or model.get("intensity_normalization")
        != "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
    ):
        raise DetectionTrainingError("DETECTION_MODEL_INPUT_POLICY_INVALID")
    for key, lower_bound in (("max_epochs", 1), ("patience", 1), ("batch_size", 1)):
        value = training.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < lower_bound:
            raise DetectionTrainingError(f"DETECTION_TRAINING_{key.upper()}_INVALID")
    if training.get("optimizer") != "SGD" or training.get("scheduler") != "NONE" or training.get("num_workers") != 0:
        raise DetectionTrainingError("DETECTION_OPTIMIZER_OR_LOADER_POLICY_UNSUPPORTED")
    for key in ("learning_rate", "weight_decay", "momentum", "gradient_clip_norm"):
        value = training.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise DetectionTrainingError(f"DETECTION_TRAINING_{key.upper()}_INVALID")
    seed = training.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise DetectionTrainingError("DETECTION_TRAINING_SEED_INVALID")
    if (
        not 0 < training["learning_rate"] <= 0.1
        or not 0 <= training["weight_decay"] <= 1
        or not 0 < training["momentum"] <= 1
        or not 0 < training["gradient_clip_norm"] <= 100
    ):
        raise DetectionTrainingError("DETECTION_TRAINING_OPTIMIZER_CONFIGURATION_INVALID")
    thresholds = evaluation.get("score_thresholds")
    iou_thresholds = evaluation.get("iou_thresholds")
    fp_targets = evaluation.get("fp_per_image_targets")
    if (
        not isinstance(thresholds, list)
        or len(thresholds) < 3
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or not 0 <= value <= 1
            for value in thresholds
        )
        or thresholds != sorted(set(thresholds))
        or not isinstance(iou_thresholds, list)
        or not iou_thresholds
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not 0 < value <= 1
            for value in iou_thresholds
        )
        or not isinstance(fp_targets, list)
        or not fp_targets
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value <= 0
            for value in fp_targets
        )
        or fp_targets != sorted(set(fp_targets))
    ):
        raise DetectionTrainingError("DETECTION_EVALUATION_CONFIGURATION_INVALID")
    if iou_thresholds != sorted(set(iou_thresholds)):
        raise DetectionTrainingError("DETECTION_IOU_THRESHOLDS_MUST_BE_SORTED_UNIQUE")
    draws = evaluation.get("patient_cluster_bootstrap_draws")
    if not isinstance(draws, int) or isinstance(draws, bool) or draws < 100:
        raise DetectionTrainingError("DETECTION_PATIENT_BOOTSTRAP_DRAWS_INVALID")
    primary_iou = evaluation.get("primary_iou_threshold")
    if (
        not isinstance(primary_iou, (int, float))
        or isinstance(primary_iou, bool)
        or primary_iou not in iou_thresholds
    ):
        raise DetectionTrainingError("DETECTION_PRIMARY_IOU_NOT_IN_PREDECLARED_THRESHOLDS")
    return protocol, declared, freeze_path


def _validate_dataset_record(path: Path, manifest: Mapping[str, Any]) -> DatasetRecord:
    record_path = path.expanduser().resolve(strict=True)
    if sha256_file(record_path) != manifest["aime_record_sha256"]:
        raise DetectionTrainingError("AIME_DATASET_RECORD_HASH_MISMATCH")
    try:
        record = DatasetRecord.from_dict(_read_json(record_path, "AIME_DATASET_RECORD_INVALID"))
    except (TypeError, ValueError) as exc:
        raise DetectionTrainingError("AIME_DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != manifest["dataset_id"]
        or record.version != manifest["dataset_version"]
        or record.admission_status.value != "ACCEPTED"
    ):
        raise DetectionTrainingError("AIME_DATASET_RECORD_NOT_ACCEPTED_FOR_THIS_SOURCE")
    return record


def _git_provenance(repository_root: Path) -> tuple[str, str]:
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
        raise DetectionTrainingError("GIT_PROVENANCE_UNAVAILABLE") from exc
    if len(commit) not in (40, 64) or len(tree) not in (40, 64):
        raise DetectionTrainingError("GIT_PROVENANCE_HASH_INVALID")
    if dirty:
        raise DetectionTrainingError("GIT_WORKTREE_DIRTY")
    return commit, tree


def _normalise_dicom_array(image: Any) -> np.ndarray:
    """Return protocol-normalized 2D modality intensities, without Torch."""
    stored = np.asarray(image.pixels)
    if stored.ndim != 2 or stored.size == 0:
        raise DetectionTrainingError("DETECTION_DICOM_PIXEL_ARRAY_INVALID")
    valid = np.isfinite(stored)
    padding = image.metadata.pixel_padding_value
    if padding is not None:
        limit = image.metadata.pixel_padding_range_limit
        padding_low = padding if limit is None else min(padding, limit)
        padding_high = padding if limit is None else max(padding, limit)
        valid &= ~((stored >= padding_low) & (stored <= padding_high))
    if not valid.any():
        raise DetectionTrainingError("DETECTION_IMAGE_HAS_NO_VALID_PIXELS")
    values = np.asarray(
        derive_modality_representation(image).pixels,
        dtype=np.float32,
    )
    if values.shape != stored.shape or not np.isfinite(values[valid]).all():
        raise DetectionTrainingError("DETECTION_MODALITY_REPRESENTATION_INVALID")
    low, high = np.percentile(values[valid], [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise DetectionTrainingError("DETECTION_IMAGE_INTENSITY_RANGE_INVALID")
    normalized = np.zeros(values.shape, dtype=np.float32)
    normalized[valid] = np.clip((values[valid] - low) / (high - low), 0.0, 1.0)
    photometric = image.metadata.photometric_interpretation
    if photometric == "MONOCHROME1":
        normalized[valid] = 1.0 - normalized[valid]
    elif photometric != "MONOCHROME2":
        raise DetectionTrainingError("DETECTION_PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")
    return np.ascontiguousarray(normalized)


def _normalise_dicom(image: Any, torch: Any) -> Any:
    gray = torch.from_numpy(_normalise_dicom_array(image))
    return gray.unsqueeze(0).repeat(3, 1, 1)

def _resolve_source_inputs(path: str | Path, *, repository_root: Path) -> Path:
    original = Path(path).expanduser().absolute()
    if original.is_symlink() or any(parent.is_symlink() for parent in original.parents):
        raise DetectionTrainingError("INPUT_PATH_SYMLINK_REJECTED")
    resolved = original.resolve(strict=True)
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        return resolved
    raise DetectionTrainingError("RESEARCH_DATA_AND_RECORDS_MUST_REMAIN_OUTSIDE_GIT")


def _create_sealed_test_receipt(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DetectionTrainingError("SEALED_TEST_RECEIPT_PATH_SYMLINK_REJECTED")
    raw = (
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise DetectionTrainingError("SEALED_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def _model_label_offset(model_config: Mapping[str, Any]) -> int:
    """Map canonical 1-based category IDs to the model's class-index convention."""
    return 1 if model_config.get("family") == "RETINANET_RESNET50_FPN_V2" else 0


def _build_model(torchvision: Any, *, num_classes: int, protocol: Mapping[str, Any]) -> Any:
    """Build a randomly initialized detector from the frozen model-family contract."""
    model_config = protocol["model"]
    family = model_config["family"]
    common = {
        "weights": None,
        "weights_backbone": None,
        "num_classes": num_classes,
        "min_size": model_config["min_size"],
        "max_size": model_config["max_size"],
        "image_mean": (0.0, 0.0, 0.0),
        "image_std": (1.0, 1.0, 1.0),
    }
    detection = torchvision.models.detection
    if family == "FASTER_RCNN_MOBILENET_V3_LARGE_FPN":
        return detection.fasterrcnn_mobilenet_v3_large_fpn(
            **common,
            box_score_thresh=float(model_config["box_score_thresh"]),
            box_nms_thresh=float(model_config["box_nms_thresh"]),
            rpn_nms_thresh=float(model_config["rpn_nms_thresh"]),
            box_detections_per_img=model_config["max_detections_per_image"],
        )
    if family == "FASTER_RCNN_RESNET50_FPN_V2":
        return detection.fasterrcnn_resnet50_fpn_v2(
            **common,
            box_score_thresh=float(model_config["box_score_thresh"]),
            box_nms_thresh=float(model_config["box_nms_thresh"]),
            rpn_nms_thresh=float(model_config["rpn_nms_thresh"]),
            box_detections_per_img=model_config["max_detections_per_image"],
        )
    if family == "RETINANET_RESNET50_FPN_V2":
        # RetinaNet has no explicit background output. Shift labels at the data boundary.
        return detection.retinanet_resnet50_fpn_v2(
            **common,
            score_thresh=float(model_config["box_score_thresh"]),
            nms_thresh=float(model_config["box_nms_thresh"]),
            detections_per_img=model_config["max_detections_per_image"],
        )
    raise DetectionTrainingError("DETECTION_MODEL_FAMILY_UNSUPPORTED")


def _collate_detection(batch: list[tuple[Any, Any, str]]) -> tuple[list[Any], list[Any], list[str]]:
    images, targets, patient_ids = zip(*batch, strict=True)
    return list(images), list(targets), list(patient_ids)


def _make_dataset(
    entries: list[dict[str, Any]],
    *,
    data_root: Path,
    torch: Any,
    image_hashes_seen: set[str],
    resolved_paths: Mapping[str, Path],
    label_offset: int = 0,
) -> Any:
    class CanonicalSpatialDataset(torch.utils.data.Dataset):
        def __init__(self, selected: list[dict[str, Any]]) -> None:
            self.entries = selected

        def __len__(self) -> int:
            return len(self.entries)

        def __getitem__(self, index: int) -> tuple[Any, Any, str]:
            item = self.entries[index]
            path = resolved_paths[item["image_sha256"]]
            image = read_dicom(path)
            if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
                raise DetectionTrainingError("DETECTION_DICOM_ACQUISITION_UNSUPPORTED")
            if image.source_file_sha256 != item["image_sha256"]:
                raise DetectionTrainingError("DETECTION_DICOM_SOURCE_HASH_CHANGED")
            if item["image_sha256"] not in image_hashes_seen:
                pixel_hash = hashlib.sha256(
                    np.ascontiguousarray(image.pixels).tobytes(order="C")
                ).hexdigest()
                if pixel_hash != item["pixel_sha256"]:
                    raise DetectionTrainingError("DETECTION_DICOM_PIXEL_HASH_CHANGED")
                image_hashes_seen.add(item["image_sha256"])
            tensor = _normalise_dicom(image, torch)
            boxes = [box["bbox_xyxy"] for box in item["boxes"]]
            labels = [box["category_id"] - label_offset for box in item["boxes"]]
            target = {
                "boxes": torch.as_tensor(boxes, dtype=torch.float32).reshape(-1, 4),
                "labels": torch.as_tensor(labels, dtype=torch.int64),
            }
            return tensor, target, item["patient_group_hmac_sha256"]

    return CanonicalSpatialDataset(entries)


def _predict(
    model: Any,
    loader: Any,
    torch: Any,
    device: Any,
    *,
    label_offset: int = 0,
) -> list[dict[str, Any]]:
    model.eval()
    results: list[dict[str, Any]] = []
    with torch.no_grad():
        for images, _, patient_ids in loader:
            outputs = model([image.to(device, non_blocking=True) for image in images])
            for output, patient_id in zip(outputs, patient_ids, strict=True):
                results.append({
                    "patient_group_hmac_sha256": patient_id,
                    "boxes": output["boxes"].detach().cpu().numpy(),
                    "labels": output["labels"].detach().cpu().numpy() + label_offset,
                    "scores": output["scores"].detach().cpu().numpy(),
                })
    return results


def _box_lists(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    category_id: int,
    threshold: float,
) -> tuple[list[list[Box]], list[list[Box]]]:
    predicted_by_image: list[list[Box]] = []
    references_by_image: list[list[Box]] = []
    for entry, prediction in zip(entries, predictions, strict=True):
        predicted = [
            Box(
                float(box[0]),
                float(box[1]),
                float(box[2]),
                float(box[3]),
                float(score),
            )
            for box, label, score in zip(
                prediction["boxes"],
                prediction["labels"],
                prediction["scores"],
                strict=True,
            )
            if int(label) == category_id and float(score) >= threshold
        ]
        references = [
            Box(*(float(value) for value in item["bbox_xyxy"]))
            for item in entry["boxes"]
            if int(item["category_id"]) == category_id
        ]
        predicted_by_image.append(predicted)
        references_by_image.append(references)
    return predicted_by_image, references_by_image


def _froc_metrics(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    label_map: Mapping[str, int],
    score_thresholds: list[float],
    iou_thresholds: list[float],
) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for category, category_id in label_map.items():
        by_iou: dict[str, Any] = {}
        for iou in iou_thresholds:
            pred_by_image, refs_by_image = _box_lists(
                entries,
                predictions,
                category_id,
                -math.inf,
            )
            points = froc_curve(
                pred_by_image,
                refs_by_image,
                score_thresholds,
                iou_threshold=float(iou),
            )
            by_iou[str(iou)] = [
                {
                    "score_threshold": point.score_threshold,
                    "sensitivity": point.sensitivity,
                    "false_positives_per_image": point.false_positives_per_image,
                }
                for point in points
            ]
        output[category] = by_iou
    return output


def _sensitivity_at_fp(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    category_id: int,
    score_threshold: float,
    iou_threshold: float,
    fp_target: float,
) -> dict[str, float | int | None]:
    predicted_by_image, refs_by_image = _box_lists(
        entries,
        predictions,
        category_id,
        score_threshold,
    )
    tp = fp = fn = 0
    total_images = 0
    positive_images = 0
    detected_positive_images = 0
    positive_patients: set[str] = set()
    detected_positive_patients: set[str] = set()
    for entry, predicted, reference in zip(
        entries,
        predicted_by_image,
        refs_by_image,
        strict=True,
    ):
        result = match_detections(predicted, reference, iou_threshold, float("-inf"))
        tp += result.true_positives
        fp += result.false_positives
        fn += result.false_negatives
        total_images += 1
        if reference:
            positive_images += 1
            patient_id = str(entry["patient_group_hmac_sha256"])
            positive_patients.add(patient_id)
            if result.true_positives > 0:
                detected_positive_images += 1
                detected_positive_patients.add(patient_id)
    total_refs = tp + fn
    return {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "reference_count": total_refs,
        "image_count": total_images,
        "sensitivity": tp / total_refs if total_refs else None,
        "false_positives_per_image": fp / total_images if total_images else 0.0,
        "positive_image_count": positive_images,
        "detected_positive_image_count": detected_positive_images,
        "image_level_sensitivity": (
            detected_positive_images / positive_images if positive_images else None
        ),
        "positive_patient_count": len(positive_patients),
        "detected_positive_patient_count": len(detected_positive_patients),
        "patient_level_sensitivity": (
            len(detected_positive_patients) / len(positive_patients)
            if positive_patients else None
        ),
        "fp_target": fp_target,
    }


def _select_validation_thresholds(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    label_map: Mapping[str, int],
    score_thresholds: list[float],
    iou_threshold: float,
    fp_targets: list[float],
) -> tuple[dict[str, dict[str, float]], float, dict[str, Any]]:
    selected: dict[str, dict[str, float]] = {}
    summary: dict[str, Any] = {}
    scores: list[float] = []
    for category, category_id in label_map.items():
        selected[category] = {}
        summary[category] = {}
        for target in fp_targets:
            candidates: list[tuple[float, float, float]] = []
            for threshold in score_thresholds:
                metrics = _sensitivity_at_fp(
                    entries,
                    predictions,
                    category_id=category_id,
                    score_threshold=threshold,
                    iou_threshold=iou_threshold,
                    fp_target=float(target),
                )
                if (
                    metrics["false_positives_per_image"] <= target
                    and metrics["sensitivity"] is not None
                ):
                    candidates.append((
                        float(metrics["sensitivity"]),
                        float(threshold),
                        float(metrics["false_positives_per_image"]),
                    ))
            if not candidates:
                raise DetectionTrainingError("VALIDATION_NO_OPERATING_POINT_WITHIN_FP_TARGET")
            best = max(candidates, key=lambda item: (item[0], item[1]))
            selected[category][str(target)] = best[1]
            summary[category][str(target)] = {
                "sensitivity": best[0],
                "score_threshold": best[1],
                "false_positives_per_image": best[2],
            }
            scores.append(best[0])
    if not scores:
        raise DetectionTrainingError("VALIDATION_SELECTION_SCORE_EMPTY")
    return selected, float(np.mean(scores)), summary


def _evaluate_operating_points(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    label_map: Mapping[str, int],
    selected_thresholds: Mapping[str, Mapping[str, float]],
    iou_threshold: float,
    fp_targets: list[float],
) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for category, category_id in label_map.items():
        output[category] = {}
        for target in fp_targets:
            threshold = selected_thresholds[category][str(target)]
            output[category][str(target)] = _sensitivity_at_fp(
                entries,
                predictions,
                category_id=category_id,
                score_threshold=threshold,
                iou_threshold=iou_threshold,
                fp_target=float(target),
            ) | {"validation_selected_score_threshold": threshold}
    return output


def _detection_calibration_metrics(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    label_map: Mapping[str, int],
    iou_threshold: float,
    fit_temperature: bool = False,
    temperature_by_class: Mapping[str, float] | None = None,
    bins: int = 10,
) -> dict[str, Any]:
    """Assess detection confidence against one-to-one reader-box matches.

    Temperatures are fit only when explicitly requested on validation predictions.
    Test evaluation only consumes temperatures frozen from validation. Calibration
    is conditional on emitted detections and is not a malignancy probability.
    """
    if not 0 < iou_threshold <= 1 or bins < 2:
        raise DetectionTrainingError("DETECTION_CALIBRATION_CONFIGURATION_INVALID")

    def summarize(
        probabilities: np.ndarray,
        outcomes: np.ndarray,
    ) -> tuple[float | None, float | None, list[dict[str, Any]]]:
        if probabilities.size == 0:
            return None, None, []
        brier = float(np.mean(np.square(probabilities - outcomes)))
        assignments = np.minimum((probabilities * bins).astype(int), bins - 1)
        reliability: list[dict[str, Any]] = []
        ece = 0.0
        for bin_index in range(bins):
            selected = assignments == bin_index
            count = int(selected.sum())
            if count == 0:
                continue
            confidence = float(np.mean(probabilities[selected]))
            accuracy = float(np.mean(outcomes[selected]))
            ece += count / probabilities.size * abs(confidence - accuracy)
            reliability.append({
                "lower_bound": bin_index / bins,
                "upper_bound": (bin_index + 1) / bins,
                "count": count,
                "mean_confidence": confidence,
                "empirical_match_rate": accuracy,
            })
        return brier, float(ece), reliability

    output: dict[str, Any] = {}
    for category, category_id in label_map.items():
        scores: list[float] = []
        outcomes: list[float] = []
        for entry, prediction in zip(entries, predictions, strict=True):
            references = [
                Box(*(float(value) for value in item["bbox_xyxy"]))
                for item in entry["boxes"]
                if int(item["category_id"]) == category_id
            ]
            candidates = [
                (Box(
                    float(box[0]),
                    float(box[1]),
                    float(box[2]),
                    float(box[3]),
                    float(score),
                ), float(score))
                for box, label, score in zip(
                    prediction["boxes"],
                    prediction["labels"],
                    prediction["scores"],
                    strict=True,
                )
                if int(label) == category_id
            ]
            candidates.sort(key=lambda item: item[1], reverse=True)
            unmatched = set(range(len(references)))
            for predicted_box, score in candidates:
                best_iou, best_index = max(
                    (
                        (box_iou(predicted_box, references[index]), index)
                        for index in unmatched
                    ),
                    default=(0.0, -1),
                )
                matched = best_iou >= iou_threshold
                if matched:
                    unmatched.remove(best_index)
                scores.append(float(np.clip(score, 1e-6, 1.0 - 1e-6)))
                outcomes.append(1.0 if matched else 0.0)

        raw = np.asarray(scores, dtype=np.float64)
        target = np.asarray(outcomes, dtype=np.float64)
        raw_brier, raw_ece, _ = summarize(raw, target)
        temperature = 1.0
        status = "IDENTITY_INSUFFICIENT_VALIDATION_OUTCOMES"
        if fit_temperature:
            positives = int(target.sum())
            negatives = int(target.size - positives)
            if target.size >= 20 and positives >= 5 and negatives >= 5:
                logits = np.log(raw / (1.0 - raw))
                candidates = np.geomspace(0.05, 20.0, 401)
                losses = []
                for candidate in candidates:
                    calibrated = 1.0 / (
                        1.0 + np.exp(-np.clip(logits / candidate, -40, 40))
                    )
                    loss = -np.mean(
                        target * np.log(np.clip(calibrated, 1e-12, 1.0))
                        + (1.0 - target) * np.log(np.clip(1.0 - calibrated, 1e-12, 1.0))
                    )
                    losses.append(float(loss))
                temperature = float(candidates[int(np.argmin(losses))])
                status = "TEMPERATURE_FIT_ON_VALIDATION"
        elif temperature_by_class is not None:
            temperature = float(temperature_by_class.get(category, 1.0))
            if not math.isfinite(temperature) or temperature <= 0:
                raise DetectionTrainingError("DETECTION_CALIBRATION_TEMPERATURE_INVALID")
            status = "VALIDATION_TEMPERATURE_APPLIED"

        if raw.size:
            logits = np.log(raw / (1.0 - raw))
            calibrated = 1.0 / (
                1.0 + np.exp(-np.clip(logits / temperature, -40, 40))
            )
        else:
            calibrated = raw
        calibrated_brier, calibrated_ece, calibrated_bins = summarize(calibrated, target)
        output[category] = {
            "status": status,
            "temperature": temperature,
            "detection_count": int(raw.size),
            "matched_detection_count": int(target.sum()),
            "unmatched_detection_count": int(target.size - target.sum()),
            "brier_score_raw": raw_brier,
            "brier_score_calibrated": calibrated_brier,
            "expected_calibration_error_raw": raw_ece,
            "expected_calibration_error_calibrated": calibrated_ece,
            "reliability_bins_calibrated": calibrated_bins,
            "interpretation": (
                "Confidence reliability among emitted detections matched one-to-one to reader boxes "
                "at the prespecified IoU; not a malignancy probability or patient-level risk."
            ),
        }
    return output


def _cluster_bootstrap(
    entries: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    label_map: Mapping[str, int],
    selected_thresholds: Mapping[str, Mapping[str, float]],
    iou_threshold: float,
    fp_targets: list[float],
    draws: int,
    seed: int,
) -> dict[str, Any]:
    patients = sorted({item["patient_group_hmac_sha256"] for item in entries})
    if len(patients) < 2:
        raise DetectionTrainingError("TEST_CLUSTER_BOOTSTRAP_REQUIRES_TWO_PATIENTS")
    by_patient: dict[str, list[int]] = defaultdict(list)
    for index, entry in enumerate(entries):
        by_patient[entry["patient_group_hmac_sha256"]].append(index)
    rng = np.random.default_rng(seed)
    summary: dict[str, Any] = {}
    for category, category_id in label_map.items():
        summary[category] = {}
        for target in fp_targets:
            threshold = selected_thresholds[category][str(target)]
            sensitivities: list[float] = []
            image_sensitivities: list[float] = []
            patient_sensitivities: list[float] = []
            fp_rates: list[float] = []
            for _ in range(draws):
                sampled = rng.choice(patients, size=len(patients), replace=True)
                sampled_entries: list[dict[str, Any]] = []
                sampled_predictions: list[dict[str, Any]] = []
                for draw_index, patient in enumerate(sampled):
                    for index in by_patient[str(patient)]:
                        sampled_entry = dict(entries[index])
                        sampled_entry["patient_group_hmac_sha256"] = f"bootstrap-{draw_index}"
                        sampled_entries.append(sampled_entry)
                        sampled_predictions.append(predictions[index])
                metrics = _sensitivity_at_fp(
                    sampled_entries,
                    sampled_predictions,
                    category_id=category_id,
                    score_threshold=threshold,
                    iou_threshold=iou_threshold,
                    fp_target=float(target),
                )
                if metrics["sensitivity"] is not None:
                    sensitivities.append(float(metrics["sensitivity"]))
                if metrics["image_level_sensitivity"] is not None:
                    image_sensitivities.append(float(metrics["image_level_sensitivity"]))
                if metrics["patient_level_sensitivity"] is not None:
                    patient_sensitivities.append(float(metrics["patient_level_sensitivity"]))
                fp_rates.append(float(metrics["false_positives_per_image"]))
            summary[category][str(target)] = {
                "patient_cluster_bootstrap_draws": draws,
                "patient_count": len(patients),
                "sensitivity_ci_95": (
                    [float(x) for x in np.quantile(sensitivities, [0.025, 0.975])]
                    if sensitivities else None
                ),
                "image_level_sensitivity_ci_95": (
                    [float(x) for x in np.quantile(image_sensitivities, [0.025, 0.975])]
                    if image_sensitivities else None
                ),
                "patient_level_sensitivity_ci_95": (
                    [float(x) for x in np.quantile(patient_sensitivities, [0.025, 0.975])]
                    if patient_sensitivities else None
                ),
                "false_positives_per_image_ci_95": [
                    float(x) for x in np.quantile(fp_rates, [0.025, 0.975])
                ],
                "interpretation": "Patient-cluster bootstrap conditional on the frozen validation-selected score threshold.",
            }
    return summary


def _training_run_manifest(
    *,
    protocol: Mapping[str, Any],
    protocol_sha256: str,
    protocol_file_sha256: str,
    spatial_manifest: Mapping[str, Any],
    split_manifest: Mapping[str, Any],
    record_path: Path,
    git_commit: str,
    git_tree: str,
    model_config: Mapping[str, Any],
    training_config: Mapping[str, Any],
    validation_metrics: Mapping[str, Any],
    epoch_history: list[dict[str, Any]],
    selected_thresholds: Mapping[str, Mapping[str, float]],
    checkpoint_path: Path,
    test_receipt_sha256: str,
    test_metrics: Mapping[str, Any],
    test_froc: Mapping[str, Any],
    bootstrap_metrics: Mapping[str, Any],
    test_calibration_metrics: Mapping[str, Any],
    artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    created = datetime.now(timezone.utc).isoformat()
    return {
        "schema_version": "1.0",
        "run_id": f"detection-{created.replace(':', '').replace('-', '')}",
        "created_utc": created,
        "status": "DETECTION_RESEARCH_BASELINE_COMPLETE",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "task_id": "detection-lesion-localization",
        "dataset_id": spatial_manifest["dataset_id"],
        "dataset_version": spatial_manifest["dataset_version"],
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": protocol_sha256,
        "protocol_file_sha256": protocol_file_sha256,
        "freeze_record_reference": protocol["freeze_record_reference"],
        "freeze_record_sha256": protocol["freeze_record_sha256"],
        "dataset_manifest_sha256": spatial_manifest["manifest_sha256"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "aime_record_sha256": sha256_file(record_path),
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "model": dict(model_config),
        "training": dict(training_config),
        "checkpoint_sha256": sha256_file(checkpoint_path),
        "validation_checkpoint_selection": dict(validation_metrics),
        "epoch_history": epoch_history,
        "score_thresholds_selected_on_validation": {
            key: dict(value) for key, value in selected_thresholds.items()
        },
        "test_access_receipt_sha256": test_receipt_sha256,
        "test_evaluation": dict(test_metrics),
        "test_froc_curves": dict(test_froc),
        "patient_cluster_bootstrap": dict(bootstrap_metrics),
        "test_detection_confidence_calibration": dict(test_calibration_metrics),
        "artifacts": artifacts,
        "limitations": [
            "Reader-localization references are not histopathology.",
            "Unknown annotation images are excluded from supervised loss and reference metrics.",
            "The model is a non-pretrained research baseline, not a clinical system.",
            "FROC and confidence intervals are conditional on the source annotation and frozen split.",
        ],
    }


def train_spatial_detector(
    *,
    data_root: str | Path,
    spatial_manifest_path: str | Path,
    split_manifest_path: str | Path,
    dataset_record_path: str | Path,
    protocol_path: str | Path,
    output_dir: str | Path,
    repository_root: str | Path,
    device_name: str | None = None,
    evaluate_sealed_test: bool = True,
    expected_checkpoint_sha256: str | None = None,
) -> dict[str, Any]:
    """Train one frozen detector; optionally emit a validation-only candidate.

    When evaluate_sealed_test is false, this function returns after validation
    calibration and does not resolve, read, or score any test image. Final release
    may require an expected checkpoint hash, checked before the test receipt is made.
    """
    if not isinstance(evaluate_sealed_test, bool):
        raise DetectionTrainingError("DETECTION_TEST_EVALUATION_MODE_INVALID")
    if expected_checkpoint_sha256 is not None and (
        not isinstance(expected_checkpoint_sha256, str)
        or len(expected_checkpoint_sha256) != 64
        or any(char not in "0123456789abcdef" for char in expected_checkpoint_sha256)
    ):
        raise DetectionTrainingError("DETECTION_EXPECTED_CHECKPOINT_HASH_INVALID")
    repository = Path(repository_root).expanduser().resolve(strict=True)
    data = _resolve_source_inputs(data_root, repository_root=repository)
    spatial_path = _resolve_source_inputs(spatial_manifest_path, repository_root=repository)
    split_path = _resolve_source_inputs(split_manifest_path, repository_root=repository)
    record_path = _resolve_source_inputs(dataset_record_path, repository_root=repository)
    protocol_file = Path(protocol_path).expanduser().absolute()
    if protocol_file.is_symlink() or any(parent.is_symlink() for parent in protocol_file.parents):
        raise DetectionTrainingError("DETECTION_PROTOCOL_PATH_SYMLINK_REJECTED")
    protocol_file = protocol_file.resolve(strict=True)
    try:
        protocol_file.relative_to(repository)
    except ValueError as exc:
        raise DetectionTrainingError("DETECTION_PROTOCOL_MUST_BE_VERSIONED_IN_REPOSITORY") from exc
    output = Path(output_dir).expanduser().absolute()
    try:
        output.resolve().relative_to(repository)
    except ValueError:
        pass
    else:
        raise DetectionTrainingError("DETECTION_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(data)
    except ValueError:
        pass
    else:
        raise DetectionTrainingError("DETECTION_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise DetectionTrainingError("DETECTION_OUTPUT_PATH_SYMLINK_REJECTED")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise DetectionTrainingError("DETECTION_OUTPUT_MUST_BE_NEW_OR_EMPTY")

    protocol_validation = validate_research_workspace(
        repository / "docs" / "research" / "registry" / "evidence_registry.json",
        repository / "docs" / "research" / "pathways" / "full-field-detection" / "PATHWAY.json",
        protocol_file,
        repository_root=repository,
        validation_matrix_path=repository / "docs" / "validation" / "master_validation_matrix.json",
    )
    if protocol_validation.get("status") != "PASS":
        raise DetectionTrainingError("DETECTION_PROTOCOL_NOT_VALID_IN_RESEARCH_OS")
    spatial = load_spatial_manifest(spatial_path)
    _validate_dataset_record(record_path, spatial)
    protocol, protocol_sha256, freeze_record_path = _validate_protocol(
        protocol_file,
        spatial["dataset_id"],
        repository,
    )
    protocol_file_sha256 = sha256_file(protocol_file)
    split = _read_json(split_path, "DETECTION_SPLIT_MANIFEST_INVALID")
    errors = validate_detection_split(split, spatial)
    if errors:
        raise DetectionTrainingError(";".join(errors))
    model_config = dict(protocol["model"])
    training_config = dict(protocol["training"])
    evaluation_config = dict(protocol["evaluation"])
    control_receipt = data / "analysis-control" / f"sealed-test-access-{spatial['dataset_id']}.json"
    if control_receipt.exists() or control_receipt.is_symlink():
        raise DetectionTrainingError("SEALED_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET")

    git_commit, git_tree = _git_provenance(repository)

    # Do not import the optional ML stack until AIME, spatial references,
    # patient-level split, protocol freeze and clean-code provenance pass.
    try:
        import torch
        import torchvision
    except ImportError as exc:
        raise DetectionTrainingError(
            'Detection dependencies are missing. Install with: pip install -e ".[detection]"'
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
    device = torch.device(
        device_name
        or ("cuda" if torch.cuda.is_available() else "cpu")
    )
    if device.type == "cuda" and not torch.cuda.is_available():
        raise DetectionTrainingError("CUDA_DEVICE_REQUESTED_BUT_UNAVAILABLE")

    patient_to_split = {
        patient: split_name
        for split_name, patients in split["splits"].items()
        for patient in patients
    }
    selected_entries: dict[str, list[dict[str, Any]]] = {
        name: [
            item for item in spatial["images"]
            if patient_to_split[item["patient_group_hmac_sha256"]] == name
            and item["annotation_state"] in {"POSITIVE", "KNOWN_NEGATIVE"}
        ]
        for name in ("train", "validation", "test")
    }
    for split_name in ("train", "validation"):
        if not selected_entries[split_name]:
            raise DetectionTrainingError(f"DETECTION_{split_name.upper()}_REFERENCE_IMAGES_EMPTY")
    # Only train and validation paths are resolved before model selection.
    train_hashes = {item["image_sha256"] for item in selected_entries["train"]}
    validation_hashes = {item["image_sha256"] for item in selected_entries["validation"]}
    train_paths = {
        item["image_sha256"]: validate_spatial_image_file(item, data_root=data)
        for item in selected_entries["train"]
    }
    validation_paths = {
        item["image_sha256"]: validate_spatial_image_file(item, data_root=data)
        for item in selected_entries["validation"]
    }
    if train_hashes & validation_hashes:
        raise DetectionTrainingError("DETECTION_TRAIN_VALIDATION_IMAGE_OVERLAP")

    label_offset = _model_label_offset(model_config)
    model_num_classes = len(spatial["label_map"]) + (1 if label_offset == 0 else 0)
    train_pixel_hashes: set[str] = set()
    validation_pixel_hashes: set[str] = set()
    train_dataset = _make_dataset(
        selected_entries["train"],
        data_root=data,
        torch=torch,
        image_hashes_seen=train_pixel_hashes,
        resolved_paths=train_paths,
        label_offset=label_offset,
    )
    validation_dataset = _make_dataset(
        selected_entries["validation"],
        data_root=data,
        torch=torch,
        image_hashes_seen=validation_pixel_hashes,
        resolved_paths=validation_paths,
        label_offset=label_offset,
    )
    loader_arguments = {
        "batch_size": int(training_config["batch_size"]),
        "num_workers": 0,
        "collate_fn": _collate_detection,
        "pin_memory": device.type == "cuda",
    }
    train_loader = torch.utils.data.DataLoader(
        train_dataset,
        shuffle=True,
        **loader_arguments,
    )
    validation_loader = torch.utils.data.DataLoader(
        validation_dataset,
        shuffle=False,
        **loader_arguments,
    )
    model = _build_model(
        torchvision,
        num_classes=model_num_classes,
        protocol=protocol,
    ).to(device)
    optimizer = torch.optim.SGD(
        model.parameters(),
        lr=float(training_config["learning_rate"]),
        momentum=float(training_config["momentum"]),
        weight_decay=float(training_config["weight_decay"]),
    )
    score_thresholds = [float(x) for x in evaluation_config["score_thresholds"]]
    iou_thresholds = [float(x) for x in evaluation_config["iou_thresholds"]]
    fp_targets = [float(x) for x in evaluation_config["fp_per_image_targets"]]
    primary_iou = float(evaluation_config["primary_iou_threshold"])
    patience = int(training_config["patience"])
    max_epochs = int(training_config["max_epochs"])
    best_score = -math.inf
    best_epoch = 0
    stale_epochs = 0
    epoch_history: list[dict[str, Any]] = []
    output.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output / "best_detector.pt"

    for epoch in range(1, max_epochs + 1):
        model.train()
        epoch_loss = 0.0
        step_count = 0
        for images, targets, _ in train_loader:
            images_device = [image.to(device, non_blocking=True) for image in images]
            targets_device = [
                {key: value.to(device, non_blocking=True) for key, value in target.items()}
                for target in targets
            ]
            losses = model(images_device, targets_device)
            total_loss = sum(losses.values())
            if not torch.isfinite(total_loss):
                raise DetectionTrainingError("DETECTION_TRAINING_LOSS_NONFINITE")
            optimizer.zero_grad(set_to_none=True)
            total_loss.backward()
            torch.nn.utils.clip_grad_norm_(
                model.parameters(),
                float(training_config["gradient_clip_norm"]),
            )
            optimizer.step()
            epoch_loss += float(total_loss.detach().cpu().item())
            step_count += 1
        if step_count == 0:
            raise DetectionTrainingError("DETECTION_TRAIN_LOADER_EMPTY")

        validation_predictions = _predict(
            model,
            validation_loader,
            torch,
            device,
            label_offset=label_offset,
        )
        selected_thresholds, selection_score, operating_summary = _select_validation_thresholds(
            selected_entries["validation"],
            validation_predictions,
            label_map=spatial["label_map"],
            score_thresholds=score_thresholds,
            iou_threshold=primary_iou,
            fp_targets=fp_targets,
        )
        epoch_record = {
            "epoch": epoch,
            "mean_training_loss": epoch_loss / step_count,
            "validation_selection_score": selection_score,
            "validation_operating_points": operating_summary,
        }
        epoch_history.append(epoch_record)
        if selection_score > best_score:
            best_score = selection_score
            best_epoch = epoch
            stale_epochs = 0
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".best-detector.",
                suffix=".pt",
                dir=output,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                torch.save({
                    "state_dict": model.state_dict(),
                    "model_config": model_config,
                    "label_map": spatial["label_map"],
                    "protocol_sha256": protocol_sha256,
                    "best_epoch": best_epoch,
                    "validation_selection_score": best_score,
                }, temporary)
                os.replace(temporary, checkpoint_path)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
            best_validation_thresholds = selected_thresholds
            best_validation_summary = operating_summary
        else:
            stale_epochs += 1
        if stale_epochs >= patience:
            break

    if best_epoch == 0 or not checkpoint_path.is_file():
        raise DetectionTrainingError("DETECTION_CHECKPOINT_NOT_SELECTED")
    checkpoint_sha256 = sha256_file(checkpoint_path)
    if expected_checkpoint_sha256 is not None and (
        expected_checkpoint_sha256 != checkpoint_sha256
    ):
        raise DetectionTrainingError("DETECTION_CANDIDATE_CHECKPOINT_REPRODUCIBILITY_MISMATCH")
    checkpoint = torch.load(checkpoint_path, map_location=device, weights_only=True)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    best_validation_predictions = _predict(
        model,
        validation_loader,
        torch,
        device,
        label_offset=label_offset,
    )
    validation_calibration = _detection_calibration_metrics(
        selected_entries["validation"],
        best_validation_predictions,
        label_map=spatial["label_map"],
        iou_threshold=primary_iou,
        fit_temperature=True,
    )
    validation_temperatures = {
        category: result["temperature"]
        for category, result in validation_calibration.items()
    }

    if not evaluate_sealed_test:
        candidate_manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "status": "DETECTION_CANDIDATE_VALIDATION_ONLY",
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
            "dataset_id": spatial["dataset_id"],
            "dataset_version": spatial["dataset_version"],
            "dataset_manifest_sha256": spatial["manifest_sha256"],
            "split_manifest_sha256": split["split_manifest_sha256"],
            "aime_record_sha256": sha256_file(record_path),
            "protocol_id": protocol["protocol_id"],
            "protocol_sha256": protocol_sha256,
            "protocol_file_sha256": protocol_file_sha256,
            "freeze_record_sha256": protocol["freeze_record_sha256"],
            "model_family": model_config["family"],
            "model_config": model_config,
            "training_config": training_config,
            "git_commit_sha": git_commit,
            "git_tree_sha": git_tree,
            "best_epoch": best_epoch,
            "validation_selection_score": best_score,
            "validation_operating_points": best_validation_summary,
            "validation_detection_confidence_calibration": validation_calibration,
            "selected_thresholds": best_validation_thresholds,
            "checkpoint": {
                "path": checkpoint_path.name,
                "sha256": checkpoint_sha256,
                "byte_size": checkpoint_path.stat().st_size,
            },
            "sealed_test_accessed": False,
            "test_access_receipt_created": False,
        }
        candidate_manifest["candidate_manifest_sha256"] = canonical_sha256(candidate_manifest)
        candidate_manifest_path = output / "candidate_manifest.json"
        _atomic_json(candidate_manifest_path, candidate_manifest)
        return {
            "status": "DETECTION_CANDIDATE_VALIDATION_ONLY",
            "dataset_id": spatial["dataset_id"],
            "protocol_id": protocol["protocol_id"],
            "model_family": model_config["family"],
            "best_epoch": best_epoch,
            "validation_selection_score": best_score,
            "checkpoint_path": str(checkpoint_path),
            "checkpoint_sha256": checkpoint_sha256,
            "candidate_manifest_path": str(candidate_manifest_path),
            "candidate_manifest_sha256": candidate_manifest["candidate_manifest_sha256"],
            "sealed_test_accessed": False,
        }

    receipt_payload = {
        "schema_version": "1.0",
        "dataset_id": spatial["dataset_id"],
        "dataset_manifest_sha256": spatial["manifest_sha256"],
        "split_manifest_sha256": split["split_manifest_sha256"],
        "protocol_sha256": protocol_sha256,
        "protocol_file_sha256": protocol_file_sha256,
        "checkpoint_sha256": checkpoint_sha256,
        "validation_selected_thresholds_sha256": canonical_sha256(best_validation_thresholds),
        "test_access_started_utc": datetime.now(timezone.utc).isoformat(),
        "policy": "ONE_TIME_AFTER_FROZEN_PROTOCOL_AND_VALIDATION_CHECKPOINT",
    }
    receipt_sha256 = _create_sealed_test_receipt(control_receipt, receipt_payload)

    test_paths = {
        item["image_sha256"]: validate_spatial_image_file(item, data_root=data)
        for item in selected_entries["test"]
    }
    if not test_paths:
        raise DetectionTrainingError("DETECTION_TEST_REFERENCE_IMAGES_EMPTY")
    test_pixel_hashes: set[str] = set()
    test_dataset = _make_dataset(
        selected_entries["test"],
        data_root=data,
        torch=torch,
        image_hashes_seen=test_pixel_hashes,
        resolved_paths=test_paths,
        label_offset=label_offset,
    )
    test_loader = torch.utils.data.DataLoader(
        test_dataset,
        shuffle=False,
        **loader_arguments,
    )
    test_predictions = _predict(
        model,
        test_loader,
        torch,
        device,
        label_offset=label_offset,
    )
    test_metrics = _evaluate_operating_points(
        selected_entries["test"],
        test_predictions,
        label_map=spatial["label_map"],
        selected_thresholds=best_validation_thresholds,
        iou_threshold=primary_iou,
        fp_targets=fp_targets,
    )
    test_calibration = _detection_calibration_metrics(
        selected_entries["test"],
        test_predictions,
        label_map=spatial["label_map"],
        iou_threshold=primary_iou,
        temperature_by_class=validation_temperatures,
    )
    test_froc = _froc_metrics(
        selected_entries["test"],
        test_predictions,
        label_map=spatial["label_map"],
        score_thresholds=score_thresholds,
        iou_thresholds=iou_thresholds,
    )
    bootstrap_metrics = _cluster_bootstrap(
        selected_entries["test"],
        test_predictions,
        label_map=spatial["label_map"],
        selected_thresholds=best_validation_thresholds,
        iou_threshold=primary_iou,
        fp_targets=fp_targets,
        draws=int(evaluation_config["patient_cluster_bootstrap_draws"]),
        seed=int(training_config["seed"]) + 10_000,
    )
    validation_metrics = {
        "best_epoch": best_epoch,
        "macro_mean_sensitivity_at_prespecified_fp_targets": best_score,
        "primary_iou_threshold": primary_iou,
        "operating_points": best_validation_summary,
        "detection_confidence_calibration": validation_calibration,
        "checkpoint_selected_using": "VALIDATION_ONLY",
    }
    artifacts = [
        {
            "path": checkpoint_path.name,
            "sha256": checkpoint_sha256,
            "byte_size": checkpoint_path.stat().st_size,
        },
    ]
    final_freeze_record = _read_json(
        freeze_record_path,
        "DETECTION_PROTOCOL_FREEZE_RECORD_INVALID",
    )
    final_record_payload = {
        key: value
        for key, value in final_freeze_record.items()
        if key != "record_sha256"
    }
    try:
        final_record_hash = canonical_sha256(final_record_payload)
    except (TypeError, ValueError):
        final_record_hash = None
    if (
        sha256_file(protocol_file) != protocol_file_sha256
        or final_freeze_record.get("record_sha256") != protocol["freeze_record_sha256"]
        or final_record_hash != protocol["freeze_record_sha256"]
    ):
        raise DetectionTrainingError("DETECTION_PROTOCOL_OR_FREEZE_RECORD_CHANGED_DURING_RUN")
    run_manifest = _training_run_manifest(
        protocol=protocol,
        protocol_sha256=protocol_sha256,
        protocol_file_sha256=protocol_file_sha256,
        spatial_manifest=spatial,
        split_manifest=split,
        record_path=record_path,
        git_commit=git_commit,
        git_tree=git_tree,
        model_config=model_config,
        training_config=training_config,
        validation_metrics=validation_metrics,
        epoch_history=epoch_history,
        selected_thresholds=best_validation_thresholds,
        checkpoint_path=checkpoint_path,
        test_receipt_sha256=receipt_sha256,
        test_metrics=test_metrics,
        test_froc=test_froc,
        bootstrap_metrics=bootstrap_metrics,
        test_calibration_metrics=test_calibration,
        artifacts=artifacts,
    )
    run_manifest["run_manifest_sha256"] = canonical_sha256(run_manifest)
    _atomic_json(output / "run_manifest.json", run_manifest)
    return {
        "status": "DETECTION_RESEARCH_BASELINE_COMPLETE",
        "dataset_id": spatial["dataset_id"],
        "protocol_id": protocol["protocol_id"],
        "protocol_sha256": protocol_sha256,
        "best_epoch": best_epoch,
        "validation_selection_score": best_score,
        "checkpoint_sha256": checkpoint_sha256,
        "test_access_receipt_sha256": receipt_sha256,
        "test_image_count": len(selected_entries["test"]),
        "test_patient_count": len({
            item["patient_group_hmac_sha256"] for item in selected_entries["test"]
        }),
        "test_metrics": test_metrics,
        "test_detection_confidence_calibration": test_calibration,
        "run_manifest_sha256": run_manifest["run_manifest_sha256"],
        "output_artifact_count": len(artifacts) + 1,
        "limitations": run_manifest["limitations"],
    }
