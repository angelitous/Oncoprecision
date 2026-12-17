"""Reproducible first-pass PyTorch baseline for Mammo-MX BI-RADS density.

This is an ordinal-label, four-class research baseline. It does not perform diagnosis,
malignancy prediction, ROI segmentation, or clinical decision support.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Mapping

import numpy as np

from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.datasets.splits import _canonical_sha256
from oncoprecision import __version__
from oncoprecision.research_os import compute_protocol_sha256
from oncoprecision.training.metrics import (
    classification_metrics,
    patient_cluster_bootstrap,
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
    payload["receipt_sha256"] = _canonical_sha256(payload)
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
    remote_mode = (
        payload.get("source_mode") == "ZENODO_ZIP_MEMBER_RANGE"
        or payload.get("locator_storage") == "AES-256-GCM_ENCRYPTED_MEMBER_PATH_AND_SOURCE_PATIENT_TOKEN"
    )
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise DensityTrainingError("DATASET_ENTRY_INVALID")
        identifier = item.get("asset_id") if remote_mode else item.get("image_sha256")
        patient = item.get("patient_internal_id")
        if not isinstance(patient, str) or not patient.startswith("p_") or len(patient) != 34:
            raise DensityTrainingError("PATIENT_PSEUDONYM_INVALID")
        if remote_mode:
            valid_identifier = (
                isinstance(identifier, str) and len(identifier) == 66
                and identifier.startswith("a_")
                and all(char in "0123456789abcdef" for char in identifier[2:])
            )
        else:
            valid_identifier = (
                isinstance(identifier, str) and len(identifier) == 64
                and all(char in "0123456789abcdef" for char in identifier)
            )
        if not valid_identifier or identifier in seen:
            raise DensityTrainingError("IMAGE_OR_ASSET_IDENTIFIER_INVALID_OR_DUPLICATE")
        label = item.get("density_index")
        if not isinstance(label, int) or isinstance(label, bool) or label not in range(4):
            raise DensityTrainingError("DENSITY_LABEL_INVALID")
        seen.add(identifier)
    payload["source_mode"] = "ZENODO_ZIP_MEMBER_RANGE" if remote_mode else "LOCAL_AIME_DICOM_TREE"
    return payload, entries


def _validated_splits(
    path: Path,
    dataset_manifest: dict[str, Any],
    entries: list[dict[str, Any]],
    *,
    verified_split_sha256: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    payload = _read_json(path)
    declared = payload.pop("split_manifest_sha256", None)
    if declared is not None and declared != _canonical_sha256(payload):
        raise DensityTrainingError("SPLIT_MANIFEST_HASH_MISMATCH")
    if verified_split_sha256 is not None:
        if not isinstance(verified_split_sha256, str) or len(verified_split_sha256) != 64:
            raise DensityTrainingError("VERIFIED_SPLIT_SHA256_INVALID")
        resolved_split_sha = verified_split_sha256
    else:
        resolved_split_sha = declared
    if not isinstance(resolved_split_sha, str) or len(resolved_split_sha) != 64:
        raise DensityTrainingError("SPLIT_MANIFEST_HASH_REQUIRED")
    payload["split_manifest_sha256"] = resolved_split_sha
    if payload.get("dataset_manifest_sha256") != dataset_manifest["manifest_sha256"]:
        raise DensityTrainingError("SPLIT_DATASET_HASH_MISMATCH")
    if payload.get("split_unit") != "PATIENT":
        raise DensityTrainingError("SPLIT_UNIT_MUST_BE_PATIENT")
    split_sets = payload.get("splits")
    if split_sets is None and isinstance(payload.get("groups"), list):
        patient_by_group_hash = {
            hashlib.sha256(patient.encode("utf-8")).hexdigest(): patient
            for patient in {item["patient_internal_id"] for item in entries}
        }
        partition_names = {"TRAIN": "train", "VALIDATION": "validation", "TEST": "test"}
        split_sets = {"train": [], "validation": [], "test": []}
        for group in payload["groups"]:
            if (
                not isinstance(group, dict)
                or set(group) != {"group_sha256", "partition"}
                or group.get("partition") not in partition_names
            ):
                raise DensityTrainingError("SPLIT_GROUP_INVALID")
            patient = patient_by_group_hash.get(group.get("group_sha256"))
            if patient is None or any(patient in values for values in split_sets.values()):
                raise DensityTrainingError("SPLIT_GROUP_UNKNOWN_OR_DUPLICATE")
            split_sets[partition_names[group["partition"]]].append(patient)
    if not isinstance(split_sets, dict):
        raise DensityTrainingError("SPLIT_ASSIGNMENTS_MISSING")
    if set(split_sets) != {"train", "validation", "test"}:
        raise DensityTrainingError("SPLIT_NAMES_MUST_BE_EXACTLY_TRAIN_VALIDATION_TEST")
    if payload.get("split_unit") != "PATIENT":
        raise DensityTrainingError("SPLIT_UNIT_MUST_BE_PATIENT")
    allowed_test_policies = {
        "NO_TEST_ACCESS_BEFORE_FREEZE",
        "TEST_PATIENTS_ARE_NOT_USED_FOR_CHECKPOINT_SELECTION",
    }
    if payload.get("sealed_test_policy") not in allowed_test_policies:
        raise DensityTrainingError("SEALED_TEST_POLICY_INVALID")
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
    payload["splits"] = split_sets
    payload["patient_counts_by_split"] = {
        name: len(values) for name, values in split_sets.items()
    }
    payload["image_counts_by_split"] = {
        name: sum(1 for item in entries if item["patient_internal_id"] in set(values))
        for name, values in split_sets.items()
    }
    return payload, patient_to_split


def _resolve_images(
    data_root: Path,
    entries: list[dict[str, Any]],
    *,
    selected_patient_ids: set[str],
    identity_key: bytes,
) -> dict[str, Path]:
    """Resolve/hash only selected local patient groups; sealed TEST is never pre-hashed."""
    from oncoprecision.datasets.mammo_mx import _parse_image_id
    from oncoprecision.intake.engine import patient_pseudonym_from_source_token

    if not selected_patient_ids:
        raise DensityTrainingError("SOURCE_IMAGE_PATIENT_SELECTION_EMPTY")
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise DensityTrainingError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    dicom_root = data_root / "dicom"
    if not dicom_root.is_dir() or dicom_root.is_symlink():
        raise DensityTrainingError("DICOM_ROOT_INVALID")

    expected_by_patient: dict[str, set[str]] = {}
    for item in entries:
        expected_by_patient.setdefault(item["patient_internal_id"], set()).add(item["image_sha256"])
    expected = set().union(*(
        expected_by_patient.get(patient, set()) for patient in selected_patient_ids
    ))
    if not expected:
        raise DensityTrainingError("SOURCE_IMAGE_EXPECTED_HASHES_EMPTY")

    resolved: dict[str, Path] = {}
    for path in dicom_root.rglob("*"):
        if path.is_symlink():
            raise DensityTrainingError("DICOM_TREE_SYMLINK_REJECTED")
        if not path.is_file() or path.suffix.lower() not in {".dcm", ".dicom", ".ima"}:
            continue
        try:
            parsed = _parse_image_id(path.stem)
        except ValueError:
            # Non-Mammo-MX filenames cannot be assigned to a patient group safely.
            continue
        patient_id = patient_pseudonym_from_source_token(
            identity_key,
            dataset_id="mammo-mx-17740027",
            source_token=parsed["patient"],
        )
        if patient_id not in selected_patient_ids:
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


def build_bcqe_density_configuration(
    *,
    image_size: int,
    batch_size: int,
    max_epochs: int,
    patience: int,
    learning_rate: float,
    weight_decay: float,
    label_smoothing: float,
    seed: int,
    bootstrap_draws: int,
) -> dict[str, Any]:
    """Return the exact frozen D1-D4 CNN model/training configuration."""
    if (
        image_size < 128 or image_size > 2048 or image_size % 32
        or batch_size < 1 or max_epochs < 1 or patience < 1 or seed < 0
        or bootstrap_draws < 100
        or not 0 < learning_rate <= 0.1
        or not 0 <= weight_decay <= 1
        or not 0 <= label_smoothing < 1
    ):
        raise DensityTrainingError("DENSITY_CONFIGURATION_INVALID")
    return {
        "schema_version": "1.0",
        "architecture": "BCQECNN-4stage-global-average-v1",
        "task": "FOUR_CLASS_ORDINAL_BREAST_DENSITY_CLASSIFICATION",
        "classes": {"0": "D1", "1": "D2", "2": "D3", "3": "D4"},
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
        "selection_metric": "VALIDATION_CROSS_ENTROPY_LOSS",
        "selection_direction": "MINIMIZE",
        "seed": seed,
        "bootstrap_draws": bootstrap_draws,
        "augmentation": "NONE",
        "validation_policy": "FIXED_PATIENT_GROUPED_VALIDATION",
        "test_policy": "ONE_FINAL_EVALUATION_AFTER_CHECKPOINT_AND_CONFIGURATION_FREEZE",
    }


def train_density_model(
    *,
    data_root: str | Path,
    dataset_manifest_path: str | Path,
    split_manifest_path: str | Path,
    output_dir: str | Path,
    repository_root: str | Path,
    dataset_record_path: str | Path,
    evidence: Mapping[str, Any],
    image_size: int = 512,
    batch_size: int = 8,
    max_epochs: int = 30,
    patience: int = 7,
    learning_rate: float = 0.001,
    weight_decay: float = 0.0001,
    label_smoothing: float = 0.03,
    seed: int = 20261213,
    bootstrap_draws: int = 1000,
    remote_source: Any | None = None,
    protocol_snapshot_path: str | Path | None = None,
    verified_split_manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Fit a governed full-field density baseline; evaluate the sealed test only once."""
    from oncoprecision.training.orchestrator import (
        TrainingOrchestrationError,
        build_training_plan,
    )

    try:
        preflight = build_training_plan(
            task_id="bcqe-reader-density-agreement",
            dataset_id="mammo-mx-17740027",
            repository_root=repository_root,
            dataset_record_path=dataset_record_path,
            evidence=evidence,
        )
    except (TrainingOrchestrationError, OSError, ValueError, TypeError) as exc:
        raise DensityTrainingError("DENSITY_SOURCE_PREFLIGHT_INVALID") from exc
    if not preflight.get("can_execute"):
        raise DensityTrainingError(
            "DENSITY_SOURCE_PREFLIGHT_BLOCKED:" + str(preflight.get("status", "UNKNOWN"))
        )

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

    dataset_path = Path(dataset_manifest_path).expanduser().resolve(strict=True)
    split_path = Path(split_manifest_path).expanduser().resolve(strict=True)
    dataset_manifest, entries = _validated_manifest(dataset_path)
    split_manifest, patient_to_split = _validated_splits(
        split_path, dataset_manifest, entries,
        verified_split_sha256=verified_split_manifest_sha256,
    )
    remote_mode = dataset_manifest.get("source_mode") == "ZENODO_ZIP_MEMBER_RANGE"
    if remote_mode != (remote_source is not None):
        raise DensityTrainingError("REMOTE_SOURCE_MODE_AND_MANIFEST_MISMATCH")
    sealed_test_receipt_path = data / "analysis-control" / "sealed-test-access.json"
    if sealed_test_receipt_path.exists():
        raise DensityTrainingError("SEALED_TEST_ALREADY_ACCESSED_FOR_THIS_DATASET")
    git_commit, git_tree = _git_provenance(repository)
    if remote_mode:
        summary = remote_source.catalog.index_summary()
        if (
            summary.get("manifest_sha256") != dataset_manifest.get("manifest_sha256")
            or summary.get("asset_count") != len(entries)
        ):
            raise DensityTrainingError("REMOTE_LOCATOR_INDEX_MANIFEST_MISMATCH")
        paths: dict[str, Path] = {}
    else:
        identity_secret = os.environ.get("ONCOPRECISION_IDENTITY_KEY")
        if identity_secret is None or len(identity_secret.encode("utf-8")) < 32:
            raise DensityTrainingError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
        train_validation_patients = {
            patient for patient, split_name in patient_to_split.items()
            if split_name in {"train", "validation"}
        }
        paths = _resolve_images(
            data, entries,
            selected_patient_ids=train_validation_patients,
            identity_key=identity_secret.encode("utf-8"),
        )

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
        def __init__(
            self,
            selected_entries: list[dict[str, Any]],
            *,
            purpose: str,
        ) -> None:
            self.items = selected_entries
            self.purpose = purpose
            self.verified_pixel_hashes: set[str] = set()

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, index: int) -> tuple[Any, Any, str]:
            item = self.items[index]
            if remote_mode:
                asset_id = item.get("asset_id")
                if not isinstance(asset_id, str):
                    raise DensityTrainingError("REMOTE_ASSET_ID_MISSING")
                with remote_source.open_asset(asset_id, purpose=self.purpose) as source:
                    image = read_dicom(source.path)
                    if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
                        raise DensityTrainingError("UNSUPPORTED_DICOM_ACQUISITION_DURING_TRAINING")
                    remote_source.verify_decoded_image(asset_id, image, path=source.path)
                    tensor = _normalise_and_resize(
                        image.pixels,
                        image.metadata.photometric_interpretation,
                        image_size,
                        torch,
                        pixel_padding_value=image.metadata.pixel_padding_value,
                        pixel_padding_range_limit=image.metadata.pixel_padding_range_limit,
                    )
            else:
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


    selected: dict[str, list[dict[str, Any]]] = {
        name: [] for name in ("train", "validation", "test")
    }
    for item in entries:
        selected[patient_to_split[item["patient_internal_id"]]].append(item)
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
        MammoDensityDataset(selected["train"], purpose="TRAINING"),
        batch_size=batch_size,
        sampler=patient_balanced_sampler,
        num_workers=0,
        pin_memory=device.type == "cuda",
    )
    validation_loader = torch.utils.data.DataLoader(
        MammoDensityDataset(selected["validation"], purpose="VALIDATION"),
        batch_size=batch_size,
        shuffle=False,
        num_workers=0,
        pin_memory=device.type == "cuda",
    )

    config = build_bcqe_density_configuration(
        image_size=image_size,
        batch_size=batch_size,
        max_epochs=max_epochs,
        patience=patience,
        learning_rate=learning_rate,
        weight_decay=weight_decay,
        label_smoothing=label_smoothing,
        seed=seed,
        bootstrap_draws=bootstrap_draws,
    )
    config_sha = _canonical_sha256(config)
    protocol = None
    protocol_file_sha256 = None
    protocol_sha256 = None
    if protocol_snapshot_path is not None:
        protocol_path = Path(protocol_snapshot_path).expanduser().resolve(strict=True)
        try:
            protocol_path.relative_to(repository)
        except ValueError as exc:
            raise DensityTrainingError("DENSITY_PROTOCOL_MUST_BE_IN_REPOSITORY") from exc
        protocol = _read_json(protocol_path)
        if protocol.get("status") not in {"FROZEN", "PREREGISTERED"}:
            raise DensityTrainingError("DENSITY_PROTOCOL_NOT_FROZEN")
        protocol_sha256 = compute_protocol_sha256(protocol)
        protocol_file_sha256 = _sha256_file(protocol_path)
    if remote_mode and protocol_sha256 is None:
        raise DensityTrainingError("REMOTE_DENSITY_REQUIRES_FROZEN_PROTOCOL")
    if remote_mode:
        remote_source.expected_protocol_sha256 = protocol_sha256
        remote_source.expected_code_commit_sha = git_commit
        remote_source.expected_code_tree_sha = git_tree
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

    for epoch in range(1, max_epochs + 1):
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
            total_loss += float(loss.item()) * int(targets.shape[0])
            total_count += int(targets.shape[0])
        if total_count == 0:
            raise DensityTrainingError("TRAIN_SPLIT_EMPTY")
        train_loss = total_loss / total_count
        validation_loss = _evaluate_loss(model, validation_loader, criterion, torch, device)
        val_labels, val_probabilities, _ = _collect_predictions(
            model, validation_loader, torch, device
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
        if epochs_without_improvement >= patience:
            break

    if best_epoch == 0 or not checkpoint_path.is_file() or best_state_dict is None:
        raise DensityTrainingError("BEST_CHECKPOINT_NOT_CREATED")
    model.load_state_dict(best_state_dict)

    # Claim the one-time test-evaluation slot after checkpoint selection and before
    # reading a single test image. The local file is accidental-reuse protection, not WORM.
    sealed_test_payload = {
        "schema_version": "1.0",
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "protocol_sha256": protocol_sha256,
        "configuration_sha256": config_sha,
        "best_model_sha256": _sha256_file(checkpoint_path),
        "best_epoch": best_epoch,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "ONE_FINAL_SEALED_TEST_EVALUATION",
    }
    sealed_test_payload["receipt_sha256"] = _canonical_sha256(sealed_test_payload)
    test_access_receipt_sha256 = _create_sealed_test_receipt(
        sealed_test_receipt_path, sealed_test_payload
    )
    if remote_mode:
        remote_source.authorize_sealed_test(
            receipt_payload=sealed_test_payload,
            receipt_sha256=test_access_receipt_sha256,
        )
    else:
        test_patient_ids = set(split_manifest["splits"]["test"])
        paths.update(_resolve_images(
            data,
            entries,
            selected_patient_ids=test_patient_ids,
            identity_key=identity_secret.encode("utf-8"),
        ))

    # The sealed test partition is instantiated and evaluated only after checkpoint freeze.
    test_loader = torch.utils.data.DataLoader(
        MammoDensityDataset(selected["test"], purpose="SEALED_TEST"),
        batch_size=batch_size,
        shuffle=False,
        num_workers=0,
        pin_memory=device.type == "cuda",
    )
    test_labels, test_probabilities, test_patients = _collect_predictions(
        model, test_loader, torch, device
    )
    test_metrics = classification_metrics(test_labels, test_probabilities)
    bootstrap = patient_cluster_bootstrap(
        test_labels,
        test_probabilities,
        test_patients,
        draws=bootstrap_draws,
        seed=seed + 1,
    )

    _write_json(output / "training_history.json", {"epochs": history})
    result = {
        "schema_version": "1.0",
        "status": "TRAINED_RESEARCH_BASELINE",
        "use": "RETROSPECTIVE_RESEARCH_ONLY",
        "task": "FOUR_CLASS_ORDINAL_BREAST_DENSITY_CLASSIFICATION",
        "class_mapping": {"0": "A (D1)", "1": "B (D2)", "2": "C (D3)", "3": "D (D4)"},
        "selection_metric": "validation_cross_entropy_loss",
        "test_evaluated_once_after_checkpoint_freeze": True,
        "sealed_test_access_receipt_sha256": test_access_receipt_sha256,
        "best_epoch": best_epoch,
        "epochs_completed": len(history),
        "best_validation_loss": best_validation_loss,
        "split_patient_counts": split_manifest["patient_counts_by_split"],
        "split_image_counts": split_manifest["image_counts_by_split"],
        "train_class_image_counts": {
            f"D{index + 1}": int(train_counts[index]) for index in range(4)
        },
        "test_metrics_image_level": test_metrics,
        "test_metrics_patient_cluster_bootstrap": bootstrap,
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
        "evaluation.json": _sha256_file(output / "evaluation.json"),
    }
    source_task_receipt = None
    if remote_mode:
        if protocol_sha256 is None:
            raise DensityTrainingError("REMOTE_DENSITY_REQUIRES_FROZEN_PROTOCOL")
        source_task_receipt = remote_source.finalize_task_receipt(
            output / "source_task_receipt.json",
            task_id="bcqe-reader-density-agreement",
            dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
            protocol_sha256=protocol_sha256,
            configuration_sha256=config_sha,
        )
        artifacts["source_task_receipt.json"] = _sha256_file(
            output / "source_task_receipt.json"
        )
    finished = datetime.now(timezone.utc).isoformat()
    artifact_inventory = [
        {
            "path": name,
            "sha256": digest,
            "byte_size": (output / name).stat().st_size,
        }
        for name, digest in sorted(artifacts.items())
    ]
    runtime = {
        "python_version": sys.version.split()[0],
        "platform": f"{sys.platform}-{platform.machine().lower()}",
        "oncoprecision_version": __version__,
    }
    run_manifest = {
        "schema_version": "1.0",
        "run_id": f"bcqe-density-{created.replace(':', '').replace('-', '')}",
        "created_utc": created,
        "finished_utc": finished,
        "task": "FOUR_CLASS_ORDINAL_BREAST_DENSITY_CLASSIFICATION",
        "dataset_id": dataset_manifest["dataset_id"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "source_mode": "ZENODO_ZIP_MEMBER_RANGE" if remote_mode else "LOCAL_AIME_DICOM_TREE",
        "source_task_receipt_sha256": (
            source_task_receipt["receipt_sha256"] if source_task_receipt is not None else None
        ),
        "split_manifest_sha256": split_manifest["split_manifest_sha256"],
        "protocol_sha256": protocol_sha256,
        "protocol_file_sha256": protocol_file_sha256,
        "protocol_id": protocol.get("protocol_id") if protocol is not None else None,
        "configuration": config,
        "configuration_sha256": config_sha,
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "runtime": runtime,
        "environment": {
            **runtime,
            "numpy_version": np.__version__,
            "pydicom_version": pydicom.__version__,
            "torch_version": torch_version,
            "cuda_available": bool(torch.cuda.is_available()),
            "cuda_version": torch.version.cuda,
        },
        "random_seeds": {"python": seed, "numpy": seed, "torch": seed, "bootstrap": seed + 1},
        "sample_unit": "IMAGE_WITH_PATIENT_GROUPING",
        "split_unit": "PATIENT",
        "test_evaluation_policy": "ONE_FINAL_EVALUATION_AFTER_VALIDATION_CHECKPOINT_FREEZE",
        "sealed_test_access_receipt_sha256": test_access_receipt_sha256,
        "metrics": {
            "test_macro_f1": test_metrics["macro_f1"],
            "test_balanced_accuracy": test_metrics["balanced_accuracy"],
            "test_qwk": test_metrics["quadratic_weighted_kappa"],
        },
        "sample_sizes": {
            "test_images": int(len(test_labels)),
            "test_patients": int(len(set(test_patients.tolist()))),
            "train_images": int(len(selected["train"])),
            "validation_images": int(len(selected["validation"])),
        },
        "artifacts": artifact_inventory,
        "external_artifacts": {
            "analysis-control/sealed-test-access.json": test_access_receipt_sha256,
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
        "test_macro_f1": test_metrics["macro_f1"],
        "test_balanced_accuracy": test_metrics["balanced_accuracy"],
        "test_qwk": test_metrics["quadratic_weighted_kappa"],
        "model_sha256": artifacts["best_model.pt"],
        "source_task_receipt_sha256": (
            source_task_receipt["receipt_sha256"] if source_task_receipt is not None else None
        ),
        "device": device.type,
    }
