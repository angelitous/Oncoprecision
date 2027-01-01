"""Reproducible first-pass PyTorch baseline for Mammo-MX BI-RADS density.

This is an ordinal-label, four-class research baseline. It does not perform diagnosis,
malignancy prediction, ROI segmentation, or clinical decision support.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

import numpy as np

from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.datasets.splits import _canonical_sha256
from oncoprecision.training.metrics import (
    classification_metrics,
    patient_cluster_bootstrap,
)
from oncoprecision.training.calibration import (
    ProbabilityCalibrationError,
    apply_temperature_scaling,
    fit_temperature_scaling,
    validate_calibration_report,
)
from oncoprecision.validation.splits import validate_patient_splits


class DensityTrainingError(RuntimeError):
    """Raised when source evidence, split integrity or training configuration is invalid."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pixel_sha256(pixels: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(pixels)
    digest = hashlib.sha256()
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DensityTrainingError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (OSError, json.JSONDecodeError) as exc:
        raise DensityTrainingError("JSON_DOCUMENT_INVALID") from exc
    if not isinstance(value, dict):
        raise DensityTrainingError("JSON_ROOT_NOT_OBJECT")
    return value


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DensityTrainingError("OUTPUT_PATH_SYMLINK_REJECTED")
    temporary = path.with_name(path.name + ".part")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)

def _create_sealed_test_receipt(path: Path, payload: dict[str, Any]) -> str:
    """Atomically claim the one-time sealed-test evaluation slot for this dataset."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DensityTrainingError("TEST_ACCESS_CONTROL_SYMLINK_REJECTED")
    raw = (
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise DensityTrainingError("SEALED_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def _validated_manifest(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = _read_json(path)
    declared = payload.pop("manifest_sha256", None)
    calculated = _canonical_sha256(payload)
    if declared != calculated:
        raise DensityTrainingError("DATASET_MANIFEST_HASH_MISMATCH")
    payload["manifest_sha256"] = declared
    if payload.get("admission_status") != "ACCEPTED":
        raise DensityTrainingError("DATASET_ADMISSION_NOT_ACCEPTED")
    if payload.get("full_cohort_archive_coverage") is not True:
        raise DensityTrainingError("FULL_COHORT_REQUIRED")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise DensityTrainingError("DATASET_ENTRIES_MISSING")
    return payload, entries


def _validated_splits(
    path: Path,
    dataset_manifest: dict[str, Any],
    entries: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, str]]:
    payload = _read_json(path)
    declared = payload.pop("split_manifest_sha256", None)
    if declared != _canonical_sha256(payload):
        raise DensityTrainingError("SPLIT_MANIFEST_HASH_MISMATCH")
    payload["split_manifest_sha256"] = declared
    if payload.get("dataset_manifest_sha256") != dataset_manifest["manifest_sha256"]:
        raise DensityTrainingError("SPLIT_DATASET_HASH_MISMATCH")
    if payload.get("split_unit") != "PATIENT":
        raise DensityTrainingError("SPLIT_UNIT_MUST_BE_PATIENT")
    split_sets = payload.get("splits")
    if not isinstance(split_sets, dict):
        raise DensityTrainingError("SPLIT_ASSIGNMENTS_MISSING")
    if set(split_sets) != {"train", "validation", "test"}:
        raise DensityTrainingError("SPLIT_NAMES_MUST_BE_EXACTLY_TRAIN_VALIDATION_TEST")
    validate_patient_splits(split_sets)
    patient_to_split = {
        patient: split_name
        for split_name, identifiers in split_sets.items()
        for patient in identifiers
    }
    expected_patients = {item["patient_internal_id"] for item in entries}
    if set(patient_to_split) != expected_patients:
        raise DensityTrainingError("SPLIT_PATIENT_COVERAGE_MISMATCH")
    for split_name in ("train", "validation", "test"):
        assigned = set(split_sets[split_name])
        if not assigned:
            raise DensityTrainingError("EMPTY_REQUIRED_SPLIT")
        classes = {
            item["density_index"] for item in entries
            if item["patient_internal_id"] in assigned
        }
        if classes != {0, 1, 2, 3}:
            raise DensityTrainingError("SPLIT_DOES_NOT_COVER_ALL_DENSITY_CLASSES")
    return payload, patient_to_split


def _resolve_images(data_root: Path, entries: list[dict[str, Any]]) -> dict[str, Path]:
    dicom_root = data_root / "dicom"
    if not dicom_root.is_dir() or dicom_root.is_symlink():
        raise DensityTrainingError("DICOM_ROOT_INVALID")
    expected = {item["image_sha256"] for item in entries}
    resolved: dict[str, Path] = {}
    for path in dicom_root.rglob("*"):
        if path.is_symlink():
            raise DensityTrainingError("DICOM_TREE_SYMLINK_REJECTED")
        if not path.is_file():
            continue
        digest = _sha256_file(path)
        if digest in expected:
            if digest in resolved:
                raise DensityTrainingError("DUPLICATE_SOURCE_IMAGE_HASH")
            resolved[digest] = path
    if set(resolved) != expected:
        raise DensityTrainingError("SOURCE_IMAGE_HASH_RECONCILIATION_FAILED")
    return resolved


def _normalise_and_resize(
    pixels: np.ndarray,
    photometric: str | None,
    image_size: int,
    torch: Any,
    pixel_padding_value: int | None = None,
    pixel_padding_range_limit: int | None = None,
) -> Any:
    """Percentile-normalize valid pixels, exclude declared padding and letterbox without cropping."""
    array = np.asarray(pixels)
    if array.ndim != 2 or array.size == 0:
        raise DensityTrainingError("INVALID_PIXEL_ARRAY")
    values = array.astype(np.float32, copy=False)
    valid_mask = np.isfinite(values)
    if pixel_padding_value is not None:
        padding_low = pixel_padding_value
        padding_high = (
            pixel_padding_value
            if pixel_padding_range_limit is None
            else pixel_padding_range_limit
        )
        padding_low, padding_high = min(padding_low, padding_high), max(padding_low, padding_high)
        valid_mask &= ~((values >= padding_low) & (values <= padding_high))
    if not valid_mask.any():
        raise DensityTrainingError("NO_VALID_NON_PADDING_PIXELS")
    lower, upper = np.percentile(values[valid_mask], [0.5, 99.5])
    normalized = np.zeros(values.shape, dtype=np.float32)
    if not np.isfinite(lower) or not np.isfinite(upper) or upper <= lower:
        raise DensityTrainingError("CONSTANT_NON_PADDING_IMAGE")
    normalized[valid_mask] = np.clip(
        (values[valid_mask] - lower) / (upper - lower), 0.0, 1.0
    )
    if photometric == "MONOCHROME1":
        normalized[valid_mask] = 1.0 - normalized[valid_mask]
    elif photometric != "MONOCHROME2":
        raise DensityTrainingError("UNSUPPORTED_PHOTOMETRIC_INTERPRETATION")

    height, width = normalized.shape
    scale = min(image_size / height, image_size / width)
    target_h = max(1, min(image_size, int(round(height * scale))))
    target_w = max(1, min(image_size, int(round(width * scale))))
    tensor = torch.from_numpy(np.ascontiguousarray(normalized))[None, None, :, :]
    resized = torch.nn.functional.interpolate(
        tensor,
        size=(target_h, target_w),
        mode="bilinear",
        align_corners=False,
    )
    canvas = torch.zeros((1, 1, image_size, image_size), dtype=torch.float32)
    top = (image_size - target_h) // 2
    left = (image_size - target_w) // 2
    canvas[:, :, top:top + target_h, left:left + target_w] = resized
    return canvas[0]


def _build_model(torch: Any) -> Any:
    nn = torch.nn

    class BCQECNN(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            layers = []
            channels = (1, 32, 64, 128, 192)
            for input_channels, output_channels in zip(channels[:-1], channels[1:], strict=True):
                layers.extend((
                    nn.Conv2d(
                        input_channels, output_channels, kernel_size=3,
                        stride=2, padding=1, bias=False,
                    ),
                    nn.BatchNorm2d(output_channels),
                    nn.GELU(),
                    nn.Conv2d(
                        output_channels, output_channels, kernel_size=3,
                        stride=1, padding=1, bias=False,
                    ),
                    nn.BatchNorm2d(output_channels),
                    nn.GELU(),
                ))
            self.features = nn.Sequential(*layers)
            self.pool = nn.AdaptiveAvgPool2d(1)
            self.classifier = nn.Sequential(
                nn.Flatten(),
                nn.Dropout(p=0.30),
                nn.Linear(192, 4),
            )

        def forward(self, inputs: Any) -> Any:
            return self.classifier(self.pool(self.features(inputs)))

    return BCQECNN()


def _collect_predictions(model: Any, loader: Any, torch: Any, device: Any) -> tuple[np.ndarray, ...]:
    model.eval()
    labels: list[np.ndarray] = []
    probabilities: list[np.ndarray] = []
    patients: list[str] = []
    with torch.no_grad():
        for images, targets, patient_ids in loader:
            logits = model(images.to(device, non_blocking=True))
            probs = torch.softmax(logits, dim=1).cpu().numpy()
            labels.append(targets.numpy())
            probabilities.append(probs)
            patients.extend(list(patient_ids))
    return (
        np.concatenate(labels),
        np.concatenate(probabilities),
        np.asarray(patients, dtype=str),
    )


def _evaluate_loss(model: Any, loader: Any, criterion: Any, torch: Any, device: Any) -> float:
    model.eval()
    total_loss = 0.0
    total_count = 0
    with torch.no_grad():
        for images, targets, _ in loader:
            targets = targets.to(device)
            logits = model(images.to(device, non_blocking=True))
            loss = criterion(logits, targets)
            total_loss += float(loss.item()) * int(targets.shape[0])
            total_count += int(targets.shape[0])
    if total_count == 0:
        raise DensityTrainingError("EMPTY_EVALUATION_SPLIT")
    return total_loss / total_count


def _git_provenance(repository_root: Path) -> tuple[str, str]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repository_root,
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=repository_root,
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repository_root,
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise DensityTrainingError("GIT_PROVENANCE_UNAVAILABLE") from exc
    if len(commit) not in (40, 64) or len(tree) not in (40, 64):
        raise DensityTrainingError("GIT_COMMIT_OR_TREE_HASH_INVALID")
    if dirty:
        raise DensityTrainingError("GIT_WORKTREE_DIRTY")
    return commit, tree



def _load_density_protocol(
    *,
    repository_root: Path,
    protocol_path: str | Path | None,
    synthetic_only: bool,
) -> tuple[dict[str, Any], str]:
    candidate = (
        Path(protocol_path).expanduser()
        if protocol_path is not None
        else repository_root / "docs/research/pathways/bcqe-composition/DENSITY_AGREEMENT_PROTOCOL.json"
    )
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise DensityTrainingError("DENSITY_PROTOCOL_SYMLINK_REJECTED")
    try:
        payload = _read_json(candidate.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise DensityTrainingError("DENSITY_PROTOCOL_INVALID_OR_MISSING") from exc
    digest = _canonical_sha256(payload)
    calibration_contract = payload.get("calibration")
    if (
        payload.get("task_id") != "bcqe-reader-density-agreement"
        or payload.get("split_unit") != "PATIENT"
        or payload.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or not isinstance(calibration_contract, dict)
        or calibration_contract.get("method") != "SCALAR_TEMPERATURE_SCALING"
        or calibration_contract.get("fit_partition") != "VALIDATION_CALIBRATION_HOLDOUT"
        or calibration_contract.get("model_selection_partition")
            != "PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET"
        or calibration_contract.get("sealed_test_access") != "PROHIBITED_DURING_FIT"
        or calibration_contract.get("refit_on_test") is not False
    ):
        raise DensityTrainingError("DENSITY_PROTOCOL_CALIBRATION_OR_SPLIT_CONTRACT_INVALID")
    if synthetic_only:
        if (
            payload.get("status") != "SYNTHETIC_VALIDATION_ONLY"
            or payload.get("synthetic_only") is not True
        ):
            raise DensityTrainingError("SYNTHETIC_RUN_REQUIRES_SYNTHETIC_PROTOCOL")
    else:
        freeze_digest = payload.get("freeze_copy_sha256")
        freeze_material = {
            key: value for key, value in payload.items()
            if key != "freeze_copy_sha256"
        }
        if (
            payload.get("status") != "FROZEN"
            or not str(payload.get("approved_by", "")).strip()
            or not str(payload.get("freeze_record_reference", "")).strip()
            or not isinstance(freeze_digest, str)
            or freeze_digest != _canonical_sha256(freeze_material)
            or payload.get("synthetic_only") is True
        ):
            raise DensityTrainingError("DENSITY_PROTOCOL_FREEZE_RECEIPT_INVALID")
    return payload, digest


def _split_validation_calibration_patients(
    entries: list[dict[str, Any]],
    patient_to_split: dict[str, str],
    *,
    seed: int,
    minimum_calibration_patients: int = 10,
    minimum_selection_patients: int = 5,
) -> tuple[set[str], set[str]]:
    """Deterministically carve patient-disjoint model-selection and calibration cohorts."""
    classes_by_patient: dict[str, set[int]] = {}
    for item in entries:
        patient = item["patient_internal_id"]
        if patient_to_split.get(patient) == "validation":
            classes_by_patient.setdefault(patient, set()).add(int(item["density_index"]))
    patients = sorted(
        classes_by_patient,
        key=lambda patient: hashlib.sha256(
            f"density-calibration-holdout-v1:{seed}:{patient}".encode("utf-8")
        ).hexdigest(),
    )
    if len(patients) < minimum_calibration_patients + minimum_selection_patients:
        raise DensityTrainingError("VALIDATION_TOO_SMALL_FOR_DISJOINT_CALIBRATION_HOLDOUT")
    support = {
        index: sum(index in classes_by_patient[patient] for patient in patients)
        for index in range(4)
    }
    if any(value < 2 for value in support.values()):
        raise DensityTrainingError("CALIBRATION_HOLDOUT_CLASS_SUPPORT_INSUFFICIENT")
    target = min(
        len(patients) - minimum_selection_patients,
        max(minimum_calibration_patients, int(np.ceil(len(patients) * 0.40))),
    )
    calibration: set[str] = set()
    remaining = set(patients)
    while any(
        not any(index in classes_by_patient[patient] for patient in calibration)
        for index in range(4)
    ):
        missing = [
            index for index in range(4)
            if not any(index in classes_by_patient[patient] for patient in calibration)
        ]
        candidates = [
            patient for patient in patients
            if patient in remaining
            and any(index in classes_by_patient[patient] for index in missing)
            and all(support[index] > 1 for index in classes_by_patient[patient])
        ]
        if not candidates:
            raise DensityTrainingError("CALIBRATION_HOLDOUT_STRATIFICATION_INFEASIBLE")
        chosen = candidates[0]
        calibration.add(chosen)
        remaining.remove(chosen)
        for index in classes_by_patient[chosen]:
            support[index] -= 1
    for patient in patients:
        if len(calibration) >= target:
            break
        if patient not in remaining:
            continue
        classes = classes_by_patient[patient]
        if any(support[index] <= 1 for index in classes):
            continue
        calibration.add(patient)
        remaining.remove(patient)
        for index in classes:
            support[index] -= 1
    selection = set(patients) - calibration
    if len(calibration) < minimum_calibration_patients:
        raise DensityTrainingError("CALIBRATION_HOLDOUT_TOO_SMALL")
    if len(selection) < minimum_selection_patients:
        raise DensityTrainingError("MODEL_SELECTION_VALIDATION_TOO_SMALL")
    for index in range(4):
        if (
            not any(index in classes_by_patient[patient] for patient in calibration)
            or not any(index in classes_by_patient[patient] for patient in selection)
        ):
            raise DensityTrainingError("CALIBRATION_AND_SELECTION_CLASS_COVERAGE_INVALID")
    if calibration & selection or calibration | selection != set(patients):
        raise DensityTrainingError("CALIBRATION_HOLDOUT_PATIENT_LEAKAGE")
    return selection, calibration


def _read_sealed_test_receipt(
    path: Path,
    *,
    expected_dataset_manifest_sha256: str,
    expected_split_manifest_sha256: str,
) -> tuple[dict[str, Any], str]:
    """Validate prior test-access control without decoding any sealed-test image."""
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DensityTrainingError("TEST_ACCESS_CONTROL_SYMLINK_REJECTED")
    payload = _read_json(path)
    declared = payload.pop("receipt_sha256", None)
    if not isinstance(declared, str) or declared != _canonical_sha256(payload):
        raise DensityTrainingError("SEALED_TEST_RECEIPT_HASH_MISMATCH")
    if (
        payload.get("dataset_manifest_sha256") != expected_dataset_manifest_sha256
        or payload.get("split_manifest_sha256") != expected_split_manifest_sha256
        or payload.get("purpose") != "ONE_FINAL_SEALED_TEST_EVALUATION"
    ):
        raise DensityTrainingError("SEALED_TEST_RECEIPT_SCOPE_MISMATCH")
    payload["receipt_sha256"] = declared
    return payload, _sha256_file(path)


def train_density_model(
    *,
    data_root: str | Path,
    dataset_manifest_path: str | Path,
    split_manifest_path: str | Path,
    output_dir: str | Path,
    repository_root: str | Path,
    protocol_path: str | Path | None = None,
    resume_checkpoint_path: str | Path | None = None,
    image_size: int = 512,
    batch_size: int = 8,
    max_epochs: int = 30,
    patience: int = 7,
    learning_rate: float = 0.001,
    weight_decay: float = 0.0001,
    label_smoothing: float = 0.03,
    seed: int = 20261213,
    bootstrap_draws: int = 1000,
) -> dict[str, Any]:
    """Fit a full-field density baseline; only the frozen test partition is evaluated once."""
    try:
        import torch
    except ImportError as exc:
        raise DensityTrainingError(
            'PyTorch is missing. Install the optional extra with: pip install -e ".[training]"'
        ) from exc

    if image_size < 128 or image_size > 2048 or image_size % 32:
        raise DensityTrainingError("IMAGE_SIZE_MUST_BE_A_MULTIPLE_OF_32_BETWEEN_128_AND_2048")
    if batch_size < 1 or max_epochs < 1 or patience < 1 or seed < 0:
        raise DensityTrainingError("TRAINING_CONFIGURATION_INVALID")
    if not 0 < learning_rate <= 0.1 or not 0 <= weight_decay <= 1 or not 0 <= label_smoothing < 1:
        raise DensityTrainingError("OPTIMIZER_CONFIGURATION_INVALID")

    data = Path(data_root).expanduser().resolve(strict=True)
    repository = Path(repository_root).expanduser().resolve(strict=True)
    output = Path(output_dir).expanduser().absolute()
    for source_path in (
        data,
        Path(dataset_manifest_path).expanduser().resolve(strict=True),
        Path(split_manifest_path).expanduser().resolve(strict=True),
    ):
        try:
            source_path.relative_to(repository)
        except ValueError:
            pass
        else:
            raise DensityTrainingError("RESEARCH_DATA_AND_MANIFESTS_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(repository)
    except ValueError:
        pass
    else:
        raise DensityTrainingError("TRAINING_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    if output.exists() and (
        not output.is_dir() or any(output.iterdir())
    ):
        raise DensityTrainingError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")
    if output.is_symlink():
        raise DensityTrainingError("OUTPUT_DIRECTORY_SYMLINK_REJECTED")
    resume_path = (
        Path(resume_checkpoint_path).expanduser().absolute()
        if resume_checkpoint_path is not None else None
    )
    if resume_path is not None:
        if resume_path.is_symlink() or any(parent.is_symlink() for parent in resume_path.parents):
            raise DensityTrainingError("RESUME_CHECKPOINT_PATH_SYMLINK_REJECTED")
        for protected_root in (repository, data):
            try:
                resume_path.resolve(strict=False).relative_to(protected_root)
            except ValueError:
                continue
            raise DensityTrainingError("RESUME_CHECKPOINT_MUST_REMAIN_OUTSIDE_REPOSITORY_AND_SOURCE")

    dataset_path = Path(dataset_manifest_path).expanduser().resolve(strict=True)
    split_path = Path(split_manifest_path).expanduser().resolve(strict=True)
    dataset_manifest, entries = _validated_manifest(dataset_path)
    synthetic_only = dataset_manifest.get("synthetic_only", False)
    if not isinstance(synthetic_only, bool):
        raise DensityTrainingError("SYNTHETIC_DATASET_FLAG_INVALID")
    data_scope = dataset_manifest.get("data_scope", "RESEARCH_COHORT")
    if synthetic_only:
        if (
            data_scope != "SYNTHETIC_SOFTWARE_VALIDATION_ONLY"
            or not str(dataset_manifest.get("dataset_id", "")).startswith("synthetic-")
        ):
            raise DensityTrainingError("SYNTHETIC_DATASET_SCOPE_OR_ID_INVALID")
    elif data_scope == "SYNTHETIC_SOFTWARE_VALIDATION_ONLY":
        raise DensityTrainingError("SYNTHETIC_DATASET_FLAG_REQUIRED")
    density_protocol, protocol_sha256 = _load_density_protocol(
        repository_root=repository,
        protocol_path=protocol_path,
        synthetic_only=synthetic_only,
    )
    split_manifest, patient_to_split = _validated_splits(split_path, dataset_manifest, entries)
    sealed_test_receipt_path = (
        data / "analysis-control"
        / f"sealed-test-access-{dataset_manifest['manifest_sha256'][:16]}.json"
    )
    prior_test_receipt = None
    if sealed_test_receipt_path.exists():
        prior_test_receipt, _ = _read_sealed_test_receipt(
            sealed_test_receipt_path,
            expected_dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
            expected_split_manifest_sha256=split_manifest["split_manifest_sha256"],
        )
    git_commit, git_tree = _git_provenance(repository)
    paths = _resolve_images(data, entries)

    import pydicom
    torch.manual_seed(seed)
    random.seed(seed)
    np.random.seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.use_deterministic_algorithms(True, warn_only=True)
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True

    class MammoDensityDataset(torch.utils.data.Dataset):
        def __init__(self, selected_entries: list[dict[str, Any]]) -> None:
            self.items = selected_entries
            self.verified_pixel_hashes: set[str] = set()

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, index: int) -> tuple[Any, Any, str]:
            item = self.items[index]
            source = paths[item["image_sha256"]]
            image = read_dicom(source)
            if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
                raise DensityTrainingError("UNSUPPORTED_DICOM_ACQUISITION_DURING_TRAINING")
            if image.source_file_sha256 != item["image_sha256"]:
                raise DensityTrainingError("SOURCE_FILE_CHANGED_DURING_TRAINING")
            if item["image_sha256"] not in self.verified_pixel_hashes:
                if _pixel_sha256(image.pixels) != item["pixel_sha256"]:
                    raise DensityTrainingError("PIXEL_HASH_CHANGED_SINCE_DATASET_AUDIT")
                self.verified_pixel_hashes.add(item["image_sha256"])
            tensor = _normalise_and_resize(
                image.pixels,
                image.metadata.photometric_interpretation,
                image_size,
                torch,
                pixel_padding_value=image.metadata.pixel_padding_value,
                pixel_padding_range_limit=image.metadata.pixel_padding_range_limit,
            )
            return (
                tensor,
                torch.tensor(item["density_index"], dtype=torch.long),
                item["patient_internal_id"],
            )

    validation_selection_patients, calibration_holdout_patients = (
        _split_validation_calibration_patients(
            entries, patient_to_split, seed=seed,
            minimum_calibration_patients=10,
            minimum_selection_patients=5,
        )
    )
    selected: dict[str, list[dict[str, Any]]] = {
        name: [] for name in ("train", "validation_selection", "calibration_holdout", "test")
    }
    for item in entries:
        patient = item["patient_internal_id"]
        original_split = patient_to_split[patient]
        if original_split == "validation":
            original_split = (
                "calibration_holdout"
                if patient in calibration_holdout_patients
                else "validation_selection"
            )
        selected[original_split].append(item)
    for split_name, split_items in selected.items():
        if not split_items:
            raise DensityTrainingError(f"EMPTY_{split_name.upper()}_SPLIT")

    train_counts = np.bincount(
        [item["density_index"] for item in selected["train"]], minlength=4
    )
    if np.any(train_counts == 0):
        raise DensityTrainingError("TRAIN_SPLIT_MISSING_A_DENSITY_CLASS")
    class_weights = np.sqrt(train_counts.sum() / (4.0 * train_counts))
    class_weights = class_weights / class_weights.mean()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    generator = torch.Generator()
    generator.manual_seed(seed)
    train_patient_image_counts: dict[str, int] = {}
    for item in selected["train"]:
        patient = item["patient_internal_id"]
        train_patient_image_counts[patient] = train_patient_image_counts.get(patient, 0) + 1
    patient_balanced_weights = [
        1.0 / train_patient_image_counts[item["patient_internal_id"]]
        for item in selected["train"]
    ]
    patient_balanced_sampler = torch.utils.data.WeightedRandomSampler(
        weights=torch.as_tensor(patient_balanced_weights, dtype=torch.double),
        num_samples=len(selected["train"]),
        replacement=True,
        generator=generator,
    )
    train_loader = torch.utils.data.DataLoader(
        MammoDensityDataset(selected["train"]),
        batch_size=batch_size,
        sampler=patient_balanced_sampler,
        num_workers=0,
        pin_memory=device.type == "cuda",
    )
    validation_selection_loader = torch.utils.data.DataLoader(
        MammoDensityDataset(selected["validation_selection"]),
        batch_size=batch_size, shuffle=False, num_workers=0,
        pin_memory=device.type == "cuda",
    )
    calibration_loader = torch.utils.data.DataLoader(
        MammoDensityDataset(selected["calibration_holdout"]),
        batch_size=batch_size, shuffle=False, num_workers=0,
        pin_memory=device.type == "cuda",
    )

    config = {
        "architecture": "BCQECNN-4stage-global-average-v1",
        "image_size": image_size,
        "resize": "ASPECT_PRESERVING_LETTERBOX_BILINEAR",
        "normalization": "PER_IMAGE_PERCENTILE_0.5_99.5_EXCLUDING_DECLARED_PIXEL_PADDING",
        "monochrome1_policy": "INVERT_TO_MONOCHROME2",
        "batch_size": batch_size,
        "max_epochs": max_epochs,
        "patience": patience,
        "optimizer": "AdamW",
        "learning_rate": learning_rate,
        "weight_decay": weight_decay,
        "loss": "CLASS_WEIGHTED_CROSS_ENTROPY_LABEL_SMOOTHING",
        "label_smoothing": label_smoothing,
        "class_weight_rule": "SQRT_INVERSE_TRAIN_CLASS_FREQUENCY",
        "patient_sampling_rule": "WEIGHTED_RANDOM_SAMPLER_INVERSE_IMAGES_PER_PATIENT",
        "selection_metric": "VALIDATION_MODEL_SELECTION_SUBSET_CROSS_ENTROPY_LOSS",
        "density_protocol_sha256": protocol_sha256,
        "calibration_method": "SCALAR_TEMPERATURE_SCALING",
        "calibration_fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
        "calibration_holdout_policy": "PATIENT_DISJOINT_FROM_MODEL_SELECTION_VALIDATION",
        "seed": seed,
        "bootstrap_draws": bootstrap_draws,
        "device_type": device.type,
        "deterministic_algorithms_warn_only": True,
        "augmentation": "NONE",
    }
    config_sha = _canonical_sha256(config)
    resume_identity = {
        "contract": "oncoprecision-density-training-v1",
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "protocol_sha256": protocol_sha256,
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "training_configuration": {
            key: value for key, value in config.items() if key != "device_type"
        },
    }
    from oncoprecision.training.training_checkpoint import (
        restore_training_checkpoint,
        save_training_checkpoint,
    )
    model = _build_model(torch).to(device)
    criterion = torch.nn.CrossEntropyLoss(
        weight=torch.tensor(class_weights, dtype=torch.float32, device=device),
        label_smoothing=label_smoothing,
    )
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=learning_rate, weight_decay=weight_decay
    )
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=3,
    )

    output.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output / "best_model.pt"
    history: list[dict[str, Any]] = []
    best_validation_loss = float("inf")
    best_epoch = 0
    best_state_dict: dict[str, Any] | None = None
    epochs_without_improvement = 0
    start_epoch = 0
    global_step = 0
    if resume_path is not None and resume_path.is_file():
        resumed = restore_training_checkpoint(
            resume_path,
            torch=torch,
            expected_identity=resume_identity,
            model=model,
            optimizer=optimizer,
            scheduler=scheduler,
            sampler_generator=generator,
        )
        start_epoch = resumed["completed_epoch"]
        global_step = resumed["global_step"]
        best_validation_loss = resumed["best_metric"]
        best_epoch = resumed["best_epoch"]
        epochs_without_improvement = resumed["stale_epochs"]
        history = resumed["history"]
        best_state_dict = resumed["best_model_state_dict"]
        if best_state_dict is not None:
            torch.save({
                "model_state_dict": best_state_dict,
                "epoch": best_epoch,
                "validation_loss": best_validation_loss,
                "model_architecture": "BCQECNN-4stage-global-average-v1",
            }, checkpoint_path)

    for epoch in range(start_epoch + 1, max_epochs + 1):
        model.train()
        total_loss = 0.0
        total_count = 0
        for images, targets, _ in train_loader:
            images = images.to(device, non_blocking=True)
            targets = targets.to(device)
            optimizer.zero_grad(set_to_none=True)
            logits = model(images)
            loss = criterion(logits, targets)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
            global_step += 1
            total_loss += float(loss.item()) * int(targets.shape[0])
            total_count += int(targets.shape[0])
        if total_count == 0:
            raise DensityTrainingError("TRAIN_SPLIT_EMPTY")
        train_loss = total_loss / total_count
        validation_loss = _evaluate_loss(model, validation_selection_loader, criterion, torch, device)
        val_labels, val_probabilities, _ = _collect_predictions(
            model, validation_selection_loader, torch, device
        )
        val_metrics = classification_metrics(val_labels, val_probabilities)
        scheduler.step(validation_loss)
        current_lr = float(optimizer.param_groups[0]["lr"])
        history.append({
            "epoch": epoch,
            "train_loss": train_loss,
            "validation_loss": validation_loss,
            "validation_macro_f1": val_metrics["macro_f1"],
            "validation_balanced_accuracy": val_metrics["balanced_accuracy"],
            "validation_qwk": val_metrics["quadratic_weighted_kappa"],
            "learning_rate": current_lr,
        })

        if validation_loss < best_validation_loss - 1e-6:
            best_validation_loss = validation_loss
            best_epoch = epoch
            epochs_without_improvement = 0
            best_state_dict = {
                name: tensor.detach().cpu().clone()
                for name, tensor in model.state_dict().items()
            }
            torch.save({
                "model_state_dict": best_state_dict,
                "epoch": epoch,
                "validation_loss": validation_loss,
                "model_architecture": "BCQECNN-4stage-global-average-v1",
            }, checkpoint_path)
        else:
            epochs_without_improvement += 1
        if resume_path is not None:
            save_training_checkpoint(
                resume_path,
                torch=torch,
                identity=resume_identity,
                model=model,
                optimizer=optimizer,
                scheduler=scheduler,
                completed_epoch=epoch,
                global_step=global_step,
                best_metric=best_validation_loss,
                best_epoch=best_epoch,
                stale_epochs=epochs_without_improvement,
                history=history,
                best_model_state=best_state_dict,
                sampler_generator=generator,
            )
        if epochs_without_improvement >= patience:
            break

    if best_epoch == 0 or not checkpoint_path.is_file() or best_state_dict is None:
        raise DensityTrainingError("BEST_CHECKPOINT_NOT_CREATED")
    model.load_state_dict(best_state_dict)

    calibration_labels, calibration_probabilities, calibration_patients = _collect_predictions(
        model, calibration_loader, torch, device
    )
    model_sha256 = _sha256_file(checkpoint_path)
    try:
        calibration = fit_temperature_scaling(
            calibration_probabilities,
            calibration_labels,
            calibration_patients,
            partition="VALIDATION_CALIBRATION_HOLDOUT",
            dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
            split_manifest_sha256=split_manifest["split_manifest_sha256"],
            model_sha256=model_sha256,
            protocol_sha256=protocol_sha256,
            min_validation_patients=10,
            min_validation_samples=20,
            class_names=("D1", "D2", "D3", "D4"),
        )
    except ProbabilityCalibrationError as exc:
        raise DensityTrainingError(str(exc)) from exc
    calibration_errors = validate_calibration_report(calibration.report)
    if calibration_errors:
        raise DensityTrainingError("CALIBRATION_REPORT_INVALID:" + ";".join(calibration_errors))
    _write_json(output / "calibration.json", calibration.report)

    test_evaluated_in_this_run = prior_test_receipt is None
    if test_evaluated_in_this_run:
        sealed_test_payload = {
            "schema_version": "1.0",
            "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
            "split_manifest_sha256": split_manifest["split_manifest_sha256"],
            "code_commit_sha": git_commit,
            "code_tree_sha": git_tree,
            "configuration_sha256": config_sha,
            "best_model_sha256": _sha256_file(checkpoint_path),
            "best_epoch": best_epoch,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "purpose": "ONE_FINAL_SEALED_TEST_EVALUATION",
        }
        sealed_test_payload["receipt_sha256"] = _canonical_sha256(sealed_test_payload)
        try:
            test_access_receipt_sha256 = _create_sealed_test_receipt(
                sealed_test_receipt_path, sealed_test_payload
            )
        except DensityTrainingError as exc:
            if str(exc) != "SEALED_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET":
                raise
            prior_test_receipt, test_access_receipt_sha256 = _read_sealed_test_receipt(
                sealed_test_receipt_path,
                expected_dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
                expected_split_manifest_sha256=split_manifest["split_manifest_sha256"],
            )
            test_evaluated_in_this_run = False
    else:
        test_access_receipt_sha256 = _sha256_file(sealed_test_receipt_path)

    if test_evaluated_in_this_run:
        test_loader = torch.utils.data.DataLoader(
            MammoDensityDataset(selected["test"]),
            batch_size=batch_size, shuffle=False, num_workers=0,
            pin_memory=device.type == "cuda",
        )
        test_labels, test_probabilities_uncalibrated, test_patients = _collect_predictions(
            model, test_loader, torch, device
        )
        test_metrics_uncalibrated = classification_metrics(
            test_labels, test_probabilities_uncalibrated
        )
        test_probabilities = apply_temperature_scaling(
            test_probabilities_uncalibrated, calibration.temperature
        )
        test_metrics = classification_metrics(test_labels, test_probabilities)
        bootstrap = patient_cluster_bootstrap(
            test_labels, test_probabilities, test_patients,
            draws=bootstrap_draws, seed=seed + 1,
        )
        test_evaluation_status = "TEST_EVALUATED_ONCE_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE"
    else:
        test_metrics_uncalibrated = None
        test_metrics = None
        bootstrap = None
        test_evaluation_status = "TEST_PREVIOUSLY_CONSUMED_NOT_REOPENED"

    _write_json(output / "training_history.json", {"epochs": history})
    result = {
        "schema_version": "1.0",
        "status": "SYNTHETIC_TRAINING_CYCLE_COMPLETED" if synthetic_only else "TRAINED_RESEARCH_BASELINE",
        "use": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY" if synthetic_only else "RETROSPECTIVE_RESEARCH_ONLY",
        "clinical_validation": False,
        "synthetic_only": synthetic_only,
        "data_scope": data_scope,
        "protocol_sha256": protocol_sha256,
        "calibration_status": calibration.status,
        "calibration_temperature": calibration.temperature,
        "calibration_fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
        "task": "FOUR_CLASS_ORDINAL_BREAST_DENSITY_CLASSIFICATION",
        "class_mapping": {"0": "A (D1)", "1": "B (D2)", "2": "C (D3)", "3": "D (D4)"},
        "selection_metric": "validation_cross_entropy_loss",
        "test_evaluated_once_after_checkpoint_and_calibrator_freeze": test_evaluated_in_this_run,
        "test_evaluated_in_this_run": test_evaluated_in_this_run,
        "test_evaluation_status": test_evaluation_status,
        "sealed_test_access_receipt_sha256": test_access_receipt_sha256,
        "best_epoch": best_epoch,
        "epochs_completed": len(history),
        "best_validation_loss": best_validation_loss,
        "split_patient_counts": split_manifest["patient_counts_by_split"],
        "split_image_counts": split_manifest["image_counts_by_split"],
        "train_class_image_counts": {
            f"D{index + 1}": int(train_counts[index]) for index in range(4)
        },
        "test_metrics_image_level_uncalibrated": test_metrics_uncalibrated,
        "test_metrics_image_level": test_metrics,
        "test_metrics_patient_cluster_bootstrap": bootstrap,
        "validation_calibration_metrics_before": calibration.report["validation_metrics_before"],
        "validation_calibration_metrics_after": calibration.report["validation_metrics_after"],
        "limitations": [
            "BI-RADS density is an ordinal reader category, not a pixel tissue mask or pathology label.",
            "Images are clustered within patients; confidence intervals resample patients, not images.",
            "One source dataset and one internal patient split do not establish external validity.",
            "The initial CNN is a non-pretrained baseline; no model-selection sweep or external test was run.",
            "Percentile scaling uses decoded stored pixels and excludes declared pixel padding; modality/VOI transforms are not applied in this baseline.",
            "No explicit pixel-level de-identification certification is produced by this training run.",
            "Not a medical device; no clinical use, diagnostic claim or patient-level recommendation.",
        ],
    }
    _write_json(output / "evaluation.json", result)
    torch_version = str(torch.__version__)
    created = datetime.now(timezone.utc).isoformat()
    artifacts = {
        "best_model.pt": _sha256_file(checkpoint_path),
        "training_history.json": _sha256_file(output / "training_history.json"),
        "calibration.json": _sha256_file(output / "calibration.json"),
        "evaluation.json": _sha256_file(output / "evaluation.json"),
    }
    run_manifest = {
        "schema_version": "1.0",
        "run_id": f"bcqe-density-{created.replace(':', '').replace('-', '')}",
        "created_utc": created,
        "task": "FOUR_CLASS_ORDINAL_BREAST_DENSITY_CLASSIFICATION",
        "dataset_id": dataset_manifest["dataset_id"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "data_scope": data_scope,
        "synthetic_only": synthetic_only,
        "protocol_id": density_protocol["protocol_id"],
        "protocol_sha256": protocol_sha256,
        "calibration_status": calibration.status,
        "calibration_temperature": calibration.temperature,
        "calibration_fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
        "validation_model_selection_patient_count": len(validation_selection_patients),
        "validation_calibration_holdout_patient_count": len(calibration_holdout_patients),
        "calibration_report_sha256": artifacts["calibration.json"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "configuration": config,
        "configuration_sha256": config_sha,
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "environment": {
            "python_version": sys.version.split()[0],
            "platform": sys.platform,
            "numpy_version": np.__version__,
            "pydicom_version": pydicom.__version__,
            "torch_version": torch_version,
            "cuda_available": bool(torch.cuda.is_available()),
            "cuda_version": torch.version.cuda,
        },
        "random_seeds": {"python": seed, "numpy": seed, "torch": seed, "bootstrap": seed + 1},
        "sample_unit": "IMAGE_WITH_PATIENT_GROUPING",
        "split_unit": "PATIENT",
        "test_evaluation_policy": "ONE_FINAL_EVALUATION_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE",
        "test_evaluation_status": test_evaluation_status,
        "test_evaluated_in_this_run": test_evaluated_in_this_run,
        "sealed_test_access_receipt_sha256": test_access_receipt_sha256,
        "artifacts": artifacts,
        "external_artifacts": {
            sealed_test_receipt_path.relative_to(data).as_posix(): test_access_receipt_sha256,
        },
        "limitations": [
            "Hash-linked local run record; it is not an Ed25519 institutional execution attestation.",
            "Raw image files remain external to Git and are not copied into the run directory.",
        ],
    }
    run_manifest["run_manifest_sha256"] = _canonical_sha256(run_manifest)
    _write_json(output / "run_manifest.json", run_manifest)
    return {
        "output_dir": str(output),
        "run_manifest_sha256": run_manifest["run_manifest_sha256"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "best_epoch": best_epoch,
        "epochs_completed": len(history),
        "test_macro_f1": test_metrics["macro_f1"] if test_metrics is not None else None,
        "test_balanced_accuracy": test_metrics["balanced_accuracy"] if test_metrics is not None else None,
        "test_qwk": test_metrics["quadratic_weighted_kappa"] if test_metrics is not None else None,
        "test_qwk_uncalibrated": (
            test_metrics_uncalibrated["quadratic_weighted_kappa"]
            if test_metrics_uncalibrated is not None else None
        ),
        "test_evaluation_status": test_evaluation_status,
        "test_evaluated_in_this_run": test_evaluated_in_this_run,
        "calibration_status": calibration.status,
        "calibration_temperature": calibration.temperature,
        "synthetic_only": synthetic_only,
        "model_sha256": artifacts["best_model.pt"],
        "device": device.type,
    }
