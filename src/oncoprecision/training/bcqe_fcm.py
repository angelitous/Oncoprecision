"""Exploratory BCQE fuzzy-composition pipeline.

This adapter fits B0 intensity FCM and B1 normalized multi-feature FCM on
patient-grouped training patients only. It never reads density labels as targets
and never names clusters as tissue classes. Outputs are exploratory memberships,
not tissue masks, calibrated probabilities, pathology or clinical evidence.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
from contextlib import AbstractContextManager
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
import pydicom
import scipy

from oncoprecision import __version__
from oncoprecision.research_os import compute_protocol_sha256

from oncoprecision.anatomy.fcm import (
    FCMResult,
    fuzzy_c_means,
    fuzzy_memberships_for_centers,
)
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.dicom.representations import derive_modality_representation
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.research_os import validate_research_workspace
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.training.cohort_loader import (
    MammoMXCohortFeatureDataLoader,
    cached_dicom_path,
)
from oncoprecision.training.compatibility import load_compatibility_registry
from oncoprecision.training.orchestrator import (
    TrainingOrchestrationError,
    build_training_plan,
)

TASK_ID = "bcqe-unsupervised-composition"
DATASET_ID = "mammo-mx-17740027"
DEFAULT_SAMPLES_PER_PATIENT = 64
DEFAULT_INFERENCE_BATCH_PIXELS = 200_000
DEFAULT_MAP_SIDE = 512
UNCERTAIN_MEMBERSHIP_THRESHOLD = 0.80
_FCM_FEATURE_NAMES = {
    "B0": ["modality_intensity_normalized"],
    "B1": [
        "modality_intensity_normalized",
        "local_mean_31px",
        "local_standard_deviation_31px",
    ],
}


def _require_mammo_mx_fcm_source_ready(
    *,
    repository_root: str | Path,
    dataset_record_path: str | Path,
    evidence: dict[str, bool],
    compatibility_registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Apply the canonical source/AIME/task gate for direct FCM calls as well."""
    try:
        plan = build_training_plan(
            task_id=TASK_ID,
            dataset_id=DATASET_ID,
            repository_root=repository_root,
            compatibility_registry_path=compatibility_registry_path,
            dataset_record_path=dataset_record_path,
            evidence=evidence,
        )
    except TrainingOrchestrationError as exc:
        raise BCQEFuzzyTrainingError("FCM_SOURCE_PREFLIGHT_INVALID") from exc
    if (
        plan.get("status") != "READY_FOR_EXPLORATORY_EXECUTION"
        or plan.get("can_execute") is not True
    ):
        raise BCQEFuzzyTrainingError(
            "FCM_SOURCE_PREFLIGHT_BLOCKED:" + str(plan.get("status", "UNKNOWN"))
        )
    return plan


class BCQEFuzzyTrainingError(RuntimeError):
    """Raised when source, governance, split or FCM execution evidence is invalid."""


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return _sha256_bytes(raw)


def _strict_json(path: Path, error_code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise BCQEFuzzyTrainingError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except BCQEFuzzyTrainingError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BCQEFuzzyTrainingError(error_code) from exc
    if not isinstance(value, dict):
        raise BCQEFuzzyTrainingError(error_code)
    return value


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise BCQEFuzzyTrainingError("OUTPUT_PATH_SYMLINK_REJECTED")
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


def _write_npy_atomic(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise BCQEFuzzyTrainingError("MAP_PATH_SYMLINK_REJECTED")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".npy.tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            np.save(stream, np.asarray(array), allow_pickle=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _validate_fcm_protocol(
    repository_root: Path,
    protocol_snapshot_path: str | Path | None = None,
) -> tuple[dict[str, Any], Path, str]:
    """Validate the dedicated FCM protocol and bind its raw bytes into the run."""
    protocol_path = (
        Path(protocol_snapshot_path).expanduser().resolve(strict=True)
        if protocol_snapshot_path is not None
        else (
            repository_root
            / "docs"
            / "research"
            / "pathways"
            / "bcqe-composition"
            / "FCM_PROTOCOL.json"
        )
    )
    try:
        protocol_path.relative_to(repository_root.resolve(strict=True))
    except ValueError as exc:
        raise BCQEFuzzyTrainingError("FCM_PROTOCOL_PATH_OUTSIDE_REPOSITORY") from exc
    pathway_path = (
        repository_root
        / "docs"
        / "research"
        / "pathways"
        / "bcqe-composition"
        / "PATHWAY.json"
    )
    evidence_path = (
        repository_root
        / "docs"
        / "research"
        / "registry"
        / "evidence_registry.json"
    )
    matrix_path = (
        repository_root
        / "docs"
        / "validation"
        / "master_validation_matrix.json"
    )
    if not all(path.is_file() and not path.is_symlink() for path in (
        protocol_path, pathway_path, evidence_path, matrix_path
    )):
        raise BCQEFuzzyTrainingError("FCM_RESEARCH_PROTOCOL_INPUT_MISSING")
    report = validate_research_workspace(
        evidence_path,
        pathway_path,
        protocol_path,
        repository_root=repository_root,
        validation_matrix_path=matrix_path,
    )
    if report.get("status") != "PASS":
        raise BCQEFuzzyTrainingError("FCM_RESEARCH_PROTOCOL_NOT_VALID")
    protocol = _strict_json(protocol_path, "FCM_RESEARCH_PROTOCOL_INVALID")
    if (
        protocol.get("protocol_id") != "bcqe-fcm-exploratory-protocol-v1"
        or protocol.get("pathway_id") != "bcqe-composition"
        or protocol.get("data_scope") != "RESEARCH_COHORT"
        or protocol.get("patient_grouping_key") != "PATIENT"
        or protocol.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or protocol.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
    ):
        raise BCQEFuzzyTrainingError("FCM_RESEARCH_PROTOCOL_SCOPE_MISMATCH")
    return protocol, protocol_path, _sha256_file(protocol_path)


def _load_source_manifest(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = _strict_json(path, "DATASET_MANIFEST_INVALID")
    declared = payload.pop("manifest_sha256", None)
    if not isinstance(declared, str) or declared != _canonical_sha256(payload):
        raise BCQEFuzzyTrainingError("DATASET_MANIFEST_HASH_MISMATCH")
    payload["manifest_sha256"] = declared
    if payload.get("dataset_id") != DATASET_ID:
        raise BCQEFuzzyTrainingError("DATASET_ID_MISMATCH")
    if payload.get("admission_status") != "ACCEPTED":
        raise BCQEFuzzyTrainingError("DATASET_ADMISSION_NOT_ACCEPTED")
    if payload.get("full_cohort_archive_coverage") is not True:
        raise BCQEFuzzyTrainingError("FULL_COHORT_ARCHIVE_COVERAGE_REQUIRED")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise BCQEFuzzyTrainingError("DATASET_ENTRIES_MISSING")
    remote_mode = payload.get("source_mode") == "ZENODO_ZIP_MEMBER_RANGE" or payload.get(
        "locator_storage"
    ) == "AES-256-GCM_ENCRYPTED_MEMBER_PATH_AND_SOURCE_PATIENT_TOKEN"
    seen_images: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise BCQEFuzzyTrainingError("DATASET_ENTRY_INVALID")
        patient = item.get("patient_internal_id")
        if not isinstance(patient, str) or not patient.startswith("p_") or len(patient) != 34:
            raise BCQEFuzzyTrainingError("PATIENT_PSEUDONYM_INVALID")
        if remote_mode:
            asset_id = item.get("asset_id")
            if (
                not isinstance(asset_id, str) or len(asset_id) != 66
                or not asset_id.startswith("a_")
                or any(char not in "0123456789abcdef" for char in asset_id[2:])
                or asset_id in seen_images
            ):
                raise BCQEFuzzyTrainingError("REMOTE_ASSET_ID_INVALID_OR_DUPLICATE")
            seen_images.add(asset_id)
        else:
            image_digest = item.get("image_sha256")
            pixel_digest = item.get("pixel_sha256")
            if (
                not isinstance(image_digest, str)
                or len(image_digest) != 64
                or any(char not in "0123456789abcdef" for char in image_digest)
                or image_digest in seen_images
            ):
                raise BCQEFuzzyTrainingError("IMAGE_SHA256_INVALID_OR_DUPLICATE")
            if (
                not isinstance(pixel_digest, str)
                or len(pixel_digest) != 64
                or any(char not in "0123456789abcdef" for char in pixel_digest)
            ):
                raise BCQEFuzzyTrainingError("PIXEL_SHA256_INVALID")
            seen_images.add(image_digest)
        # Deliberately do not inspect density_code, density_index or BI-RADS fields.

    if payload.get("decoded_image_count") not in (None, len(entries)):
        raise BCQEFuzzyTrainingError("DATASET_IMAGE_COUNT_MISMATCH")
    return payload, entries


def _load_governance_record(path: Path) -> DatasetRecord:
    payload = _strict_json(path, "DATASET_GOVERNANCE_RECORD_INVALID")
    try:
        record = DatasetRecord.from_dict(payload)
    except (TypeError, ValueError) as exc:
        raise BCQEFuzzyTrainingError("DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if record.dataset_id != DATASET_ID:
        raise BCQEFuzzyTrainingError("GOVERNANCE_DATASET_ID_MISMATCH")
    if record.admission_status.value != "ACCEPTED":
        raise BCQEFuzzyTrainingError("DATASET_GOVERNANCE_NOT_ACCEPTED")
    return record


def _verify_audit_report(data_root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Require an integrity-complete source audit, not all four density classes.

    The FCM experiment is unsupervised and does not use D1-D4 as targets or
    stratification variables. CLASS_COVERAGE_INCOMPLETE is therefore acceptable
    when the complete source cohort and every image have passed the source audit.
    """
    path = data_root / "bcqe_density_audit_report.json"
    report = _strict_json(path, "DATASET_AUDIT_REPORT_MISSING_OR_INVALID")
    expected_images = len(manifest.get("entries", []))
    if (
        report.get("dataset_id") != DATASET_ID
        or report.get("status") not in {"AUDITED", "CLASS_COVERAGE_INCOMPLETE"}
        or report.get("full_cohort_archive_coverage") is not True
        or report.get("manifest_sha256") != manifest["manifest_sha256"]
        or report.get("admission_status") != "ACCEPTED"
        or report.get("matched_image_count") != expected_images
        or report.get("decoded_image_count") != expected_images
        or not isinstance(report.get("patient_count"), int)
        or report.get("patient_count", 0) < 1
    ):
        raise BCQEFuzzyTrainingError("DATASET_AUDIT_REPORT_NOT_ELIGIBLE_FOR_FCM")
    return report


def _verify_source_metadata_inputs(
    data_root: Path,
    manifest: dict[str, Any],
) -> dict[str, str]:
    """Recheck the acquisition manifest and Metadata.csv bytes used at audit time."""
    acquisition_path = data_root / "mammo_mx_acquisition_manifest.json"
    metadata_path = data_root / "Metadata.csv"
    if (
        not acquisition_path.is_file()
        or acquisition_path.is_symlink()
        or not metadata_path.is_file()
        or metadata_path.is_symlink()
    ):
        raise BCQEFuzzyTrainingError("SOURCE_METADATA_OR_ACQUISITION_MANIFEST_MISSING")
    acquisition_sha256 = _sha256_file(acquisition_path)
    metadata_sha256 = _sha256_file(metadata_path)
    if acquisition_sha256 != manifest.get("acquisition_manifest_sha256"):
        raise BCQEFuzzyTrainingError("ACQUISITION_MANIFEST_HASH_CHANGED_AFTER_AUDIT")
    if metadata_sha256 != manifest.get("metadata_sha256"):
        raise BCQEFuzzyTrainingError("METADATA_CSV_HASH_CHANGED_AFTER_AUDIT")
    acquisition = _strict_json(
        acquisition_path,
        "ACQUISITION_MANIFEST_INVALID",
    )
    if (
        acquisition.get("record_id") != 17740027
        or acquisition.get("doi") != "10.5281/zenodo.17740027"
        or acquisition.get("version") != manifest.get("source_version")
        or acquisition.get("license") != manifest.get("license_id")
        or acquisition.get("data_stored_in_git") is not False
        or not isinstance(acquisition.get("files"), list)
        or not acquisition["files"]
    ):
        raise BCQEFuzzyTrainingError("ACQUISITION_MANIFEST_SOURCE_IDENTITY_MISMATCH")
    return {
        "acquisition_manifest_sha256": acquisition_sha256,
        "metadata_sha256": metadata_sha256,
    }


def _patient_pseudonym_from_image_id(image_id: str, identity_key: bytes) -> str:
    """Recreate AIME's patient HMAC from the non-identifying ImageID schema token."""
    parts = image_id.split("_")
    if (
        len(parts) != 5
        or len(parts[0]) != 6
        or not parts[0].isdigit()
        or parts[1] not in {"L", "R"}
        or parts[2] not in {"CC", "MLO"}
        or parts[3] not in {f"B{index}" for index in range(7)}
        or parts[4] not in {f"D{index}" for index in range(1, 5)}
    ):
        raise BCQEFuzzyTrainingError("DICOM_FILENAME_IMAGE_ID_SCHEMA_INVALID")
    from oncoprecision.intake.engine import patient_pseudonym_from_source_token

    return patient_pseudonym_from_source_token(
        identity_key,
        dataset_id=DATASET_ID,
        source_token=parts[0],
    )


def _resolve_source_images(
    data_root: Path,
    entries: list[dict[str, Any]],
    *,
    selected_patient_ids: set[str],
    identity_key: bytes,
) -> dict[str, Path]:
    """Resolve/hash only selected patient files; sealed-test pixel files remain untouched."""
    if not identity_key or len(identity_key) < 32:
        raise BCQEFuzzyTrainingError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    if not selected_patient_ids:
        raise BCQEFuzzyTrainingError("SOURCE_IMAGE_PATIENT_SELECTION_EMPTY")
    dicom_root = data_root / "dicom"
    if not dicom_root.is_dir() or dicom_root.is_symlink():
        raise BCQEFuzzyTrainingError("DICOM_ROOT_INVALID")
    expected_by_patient: dict[str, set[str]] = defaultdict(set)
    for item in entries:
        patient = item.get("patient_internal_id")
        digest = item.get("image_sha256")
        if patient in selected_patient_ids:
            expected_by_patient[patient].add(digest)
    expected = set().union(*expected_by_patient.values()) if expected_by_patient else set()
    if not expected:
        raise BCQEFuzzyTrainingError("SOURCE_IMAGE_EXPECTED_HASHES_EMPTY")

    resolved: dict[str, Path] = {}
    for path in sorted(dicom_root.rglob("*")):
        if path.is_symlink():
            raise BCQEFuzzyTrainingError("DICOM_TREE_SYMLINK_REJECTED")
        if not path.is_file():
            continue
        patient = _patient_pseudonym_from_image_id(path.stem, identity_key)
        if patient not in selected_patient_ids:
            continue
        digest = _sha256_file(path)
        if digest not in expected_by_patient.get(patient, set()):
            raise BCQEFuzzyTrainingError("UNREGISTERED_IMAGE_FOR_SELECTED_PATIENT")
        if digest in resolved:
            raise BCQEFuzzyTrainingError("DUPLICATE_SOURCE_IMAGE_HASH")
        resolved[digest] = path
    if set(resolved) != expected:
        raise BCQEFuzzyTrainingError("SOURCE_IMAGE_HASH_RECONCILIATION_FAILED")
    return resolved


def create_unsupervised_patient_splits(
    patient_ids: list[str] | tuple[str, ...],
    *,
    seed: int = 20261214,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    test_fraction: float = 0.15,
    minimum_patients: int = 20,
) -> dict[str, Any]:
    """Create patient-only partitions without consulting any label or density field."""
    if (
        not isinstance(seed, int)
        or isinstance(seed, bool)
        or seed < 0
        or any(not np.isfinite(value) or not 0 < value < 1 for value in (
            train_fraction, validation_fraction, test_fraction
        ))
        or not math.isclose(
            train_fraction + validation_fraction + test_fraction,
            1.0,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
    ):
        raise ValueError("Unsupervised split configuration is invalid.")
    patients = list(patient_ids)
    if any(not isinstance(item, str) or not item for item in patients):
        raise ValueError("Patient pseudonyms must be non-empty strings.")
    if len(patients) != len(set(patients)):
        raise ValueError("Patient pseudonyms must be unique before partitioning.")
    if len(patients) < minimum_patients:
        raise ValueError("INSUFFICIENT_PATIENTS_FOR_UNSUPERVISED_THREE_WAY_SPLIT")

    rng = random.Random(seed)
    shuffled = sorted(patients)
    rng.shuffle(shuffled)
    count = len(shuffled)
    train_count = max(1, int(round(count * train_fraction)))
    validation_count = max(1, int(round(count * validation_fraction)))
    if train_count + validation_count >= count:
        validation_count = max(1, count - train_count - 1)
    test_count = count - train_count - validation_count
    if min(train_count, validation_count, test_count) < 1:
        raise ValueError("UNSUPERVISED_SPLIT_HAS_EMPTY_PARTITION")

    splits = {
        "train": sorted(shuffled[:train_count]),
        "validation": sorted(shuffled[train_count:train_count + validation_count]),
        "test": sorted(shuffled[train_count + validation_count:]),
    }
    flat = [patient for values in splits.values() for patient in values]
    if len(flat) != len(set(flat)) or set(flat) != set(patients):
        raise ValueError("UNSUPERVISED_SPLIT_PATIENT_COVERAGE_OR_LEAKAGE_FAILURE")
    return splits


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
        raise BCQEFuzzyTrainingError("GIT_PROVENANCE_UNAVAILABLE") from exc
    if len(commit) not in (40, 64) or len(tree) not in (40, 64):
        raise BCQEFuzzyTrainingError("GIT_PROVENANCE_HASH_INVALID")
    if dirty:
        raise BCQEFuzzyTrainingError("GIT_WORKTREE_DIRTY")
    return commit, tree


def _normalise_dicom_features(
    path: Path,
    expected: dict[str, Any],
    *,
    remote_source: Any | None = None,
) -> tuple[np.ndarray, ...]:
    try:
        image = read_dicom(path)
    except (OSError, ValueError, RuntimeError) as exc:
        raise BCQEFuzzyTrainingError("DICOM_READ_FAILED") from exc
    if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
        raise BCQEFuzzyTrainingError("DICOM_ACQUISITION_UNSUPPORTED")
    if remote_source is not None:
        asset_id = expected.get("asset_id")
        if not isinstance(asset_id, str):
            raise BCQEFuzzyTrainingError("REMOTE_ASSET_ID_MISSING")
        remote_source.verify_decoded_image(asset_id, image, path=path)
        expected_source_sha = expected.get("source_sha256")
        if expected_source_sha is not None and image.source_file_sha256 != expected_source_sha:
            raise BCQEFuzzyTrainingError("REMOTE_SOURCE_IMAGE_HASH_MISMATCH")
    else:
        if image.source_file_sha256 != expected["image_sha256"]:
            raise BCQEFuzzyTrainingError("SOURCE_IMAGE_CHANGED_AFTER_AUDIT")
        if _sha256_bytes(np.ascontiguousarray(image.pixels).tobytes(order="C")) != expected["pixel_sha256"]:
            raise BCQEFuzzyTrainingError("SOURCE_PIXEL_ARRAY_CHANGED_AFTER_AUDIT")

    stored = np.asarray(image.pixels)
    valid = np.isfinite(stored)
    padding = image.metadata.pixel_padding_value
    if padding is not None:
        padding_limit = image.metadata.pixel_padding_range_limit
        lower = padding if padding_limit is None else min(padding, padding_limit)
        upper = padding if padding_limit is None else max(padding, padding_limit)
        valid &= ~((stored >= lower) & (stored <= upper))
    if not valid.any():
        raise BCQEFuzzyTrainingError("NO_VALID_NON_PADDING_PIXELS")

    # Modality LUT/Rescale maps stored values to the modality domain. VOI is
    # deliberately not applied: it is a print/display transform, not the
    # intended quantitative feature representation for this exploratory task.
    modality = np.asarray(derive_modality_representation(image).pixels, dtype=np.float32)
    modality_valid = modality[valid]
    low, high = np.percentile(modality_valid, [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise BCQEFuzzyTrainingError("MODALITY_INTENSITY_RANGE_INVALID")
    intensity = np.zeros(modality.shape, dtype=np.float32)
    intensity[valid] = np.clip((modality[valid] - low) / (high - low), 0.0, 1.0)
    if image.metadata.photometric_interpretation == "MONOCHROME1":
        intensity[valid] = 1.0 - intensity[valid]
    elif image.metadata.photometric_interpretation != "MONOCHROME2":
        raise BCQEFuzzyTrainingError("PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")

    local_mean = scipy.ndimage.uniform_filter(intensity, size=31, mode="nearest")
    local_second_moment = scipy.ndimage.uniform_filter(
        np.square(intensity), size=31, mode="nearest"
    )
    local_std = np.sqrt(np.maximum(local_second_moment - np.square(local_mean), 0.0))
    return (
        intensity,
        local_mean.astype(np.float32, copy=False),
        local_std.astype(np.float32, copy=False),
        valid,
    )


def _patient_training_samples(
    entries_by_patient: dict[str, list[dict[str, Any]]],
    train_patients: list[str],
    source_paths: dict[str, Path],
    *,
    samples_per_patient: int,
    seed: int,
    dataset_version: str,
    image_batch_size: int,
    asset_cache: BoundedAssetCache | None,
    cache_retention_policy: str,
    source_context_factory: Callable[[Mapping[str, Any], bool], AbstractContextManager[Any]] | None = None,
    remote_source: Any | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Sample balanced TRAIN features through the cache-backed patient DataLoader."""
    if remote_source is None:
        feature_extractor = _normalise_dicom_features
    else:
        def feature_extractor(path: Path, item: dict[str, Any]) -> tuple[np.ndarray, ...]:
            return _normalise_dicom_features(
                path, dict(item), remote_source=remote_source
            )
    loader = MammoMXCohortFeatureDataLoader(
        entries_by_patient=entries_by_patient,
        train_patient_ids=train_patients,
        source_paths=source_paths,
        dataset_id=DATASET_ID,
        dataset_version=dataset_version,
        samples_per_patient=samples_per_patient,
        seed=seed,
        image_batch_size=image_batch_size,
        cache=asset_cache,
        feature_extractor=feature_extractor,
        cache_retention_policy=cache_retention_policy,
        source_context_factory=source_context_factory,
    )
    b0_samples: list[np.ndarray] = []
    b1_samples: list[np.ndarray] = []
    for batch in loader:
        b0_samples.append(batch.b0_features)
        b1_samples.append(batch.b1_features)
    if not b0_samples:
        raise BCQEFuzzyTrainingError("NO_TRAINING_PIXELS_EXTRACTED")
    b0 = np.concatenate(b0_samples, axis=0).astype(np.float64, copy=False)
    b1 = np.concatenate(b1_samples, axis=0).astype(np.float64, copy=False)
    if b0.shape[0] < 100 or b1.shape[0] != b0.shape[0]:
        raise BCQEFuzzyTrainingError("INSUFFICIENT_OR_MISALIGNED_TRAINING_PIXELS")
    return b0, b1


def _feature_scaler(features: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    center = np.mean(features, axis=0)
    scale = np.std(features, axis=0)
    scale = np.where(scale > 1e-8, scale, 1.0)
    transformed = (features - center) / scale
    if not np.isfinite(transformed).all():
        raise BCQEFuzzyTrainingError("FEATURE_STANDARDIZATION_NONFINITE")
    return transformed, center, scale


def _adjusted_rand_index(first: np.ndarray, second: np.ndarray) -> float:
    """Adjusted Rand index for two partitions, computed without scikit-learn."""
    a = np.asarray(first, dtype=np.int64).ravel()
    b = np.asarray(second, dtype=np.int64).ravel()
    if a.shape != b.shape or a.size < 2:
        raise ValueError("ARI partitions must have equal length >= 2.")
    unique_a, inverse_a = np.unique(a, return_inverse=True)
    unique_b, inverse_b = np.unique(b, return_inverse=True)
    contingency = np.zeros((unique_a.size, unique_b.size), dtype=np.int64)
    np.add.at(contingency, (inverse_a, inverse_b), 1)

    def choose_two(values: np.ndarray) -> float:
        values = np.asarray(values, dtype=np.float64)
        return float(np.sum(values * (values - 1.0) / 2.0))

    total_pairs = a.size * (a.size - 1) / 2.0
    sum_cells = choose_two(contingency)
    sum_rows = choose_two(contingency.sum(axis=1))
    sum_cols = choose_two(contingency.sum(axis=0))
    expected = sum_rows * sum_cols / total_pairs
    maximum = 0.5 * (sum_rows + sum_cols)
    denominator = maximum - expected
    if abs(denominator) <= 1e-12:
        return 1.0 if np.array_equal(a, b) else 0.0
    return float((sum_cells - expected) / denominator)


def _fit_variant(
    name: str,
    features: np.ndarray,
    *,
    seed: int,
    max_iter: int,
    stability_repeats: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    transformed, center, scale = _feature_scaler(features)
    fits: list[FCMResult] = []
    predictions: list[np.ndarray] = []
    for repeat in range(stability_repeats):
        result = fuzzy_c_means(
            transformed,
            n_clusters=2,
            fuzzifier=2.0,
            max_iter=max_iter,
            tolerance=1e-5,
            seed=seed + repeat,
        )
        order = np.argsort(result.centers[:, 0], kind="stable")
        ordered_centers = result.centers[order]
        ordered_memberships = result.memberships[:, order]
        fits.append(FCMResult(
            centers=ordered_centers,
            memberships=ordered_memberships,
            objective_history=result.objective_history,
            iterations=result.iterations,
            converged=result.converged,
        ))
        predictions.append(ordered_memberships.argmax(axis=1))

    baseline_prediction = predictions[0]
    stability = [
        _adjusted_rand_index(baseline_prediction, prediction)
        for prediction in predictions[1:]
    ]
    primary = fits[0]
    model = {
        "schema_version": "1.0",
        "method": name,
        "cluster_count": 2,
        "fuzzifier": 2.0,
        "feature_names": list(_FCM_FEATURE_NAMES[name]),
        "feature_center": center.tolist(),
        "feature_scale": scale.tolist(),
        "centers_standardized_and_ordered_by_intensity": primary.centers.tolist(),
        "seed": seed,
        "stability_repeats": stability_repeats,
        "stability_ari_vs_primary_mean": (
            float(np.mean(stability)) if stability else None
        ),
        "stability_ari_vs_primary_min": (
            float(np.min(stability)) if stability else None
        ),
        "training_sample_count": int(features.shape[0]),
        "objective_history": list(primary.objective_history),
        "iterations": primary.iterations,
        "converged": primary.converged,
        "label_semantics": (
            "Cluster indices are ordered by normalized intensity only. "
            "They are not adipose/fibroglandular labels."
        ),
        "limitations": [
            "Stability across random initializations is not agreement with tissue histology or expert masks.",
            "A two-cluster FCM output may separate background, adipose-like or other intensity domains; cluster identity is not inferred.",
        ],
    }
    runtime = {
        "centers": primary.centers,
        "feature_center": center,
        "feature_scale": scale,
        "fuzzifier": 2.0,
    }
    return model, runtime


def _feature_block(
    name: str,
    intensity: np.ndarray,
    local_mean: np.ndarray,
    local_std: np.ndarray,
    flat_indices: np.ndarray,
) -> np.ndarray:
    if name == "B0":
        return intensity.ravel()[flat_indices, None].astype(np.float64, copy=False)
    if name == "B1":
        return np.column_stack((
            intensity.ravel()[flat_indices],
            local_mean.ravel()[flat_indices],
            local_std.ravel()[flat_indices],
        )).astype(np.float64, copy=False)
    raise ValueError("Unknown BCQE FCM method.")


def _infer_image(
    name: str,
    runtime: dict[str, Any],
    feature_maps: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    *,
    image_sha256: str,
    split_name: str,
    batch_pixels: int,
    uncertain_threshold: float,
    selected_for_map: bool,
    map_side: int,
    output_root: Path,
) -> dict[str, Any]:
    intensity, local_mean, local_std, valid = feature_maps
    flat_valid = np.flatnonzero(valid)
    if not flat_valid.size:
        raise BCQEFuzzyTrainingError("IMAGE_HAS_NO_VALID_PIXELS")
    cluster_counts = np.zeros(2, dtype=np.int64)
    uncertain_count = 0
    entropy_sum = 0.0
    for start in range(0, flat_valid.size, batch_pixels):
        indices = flat_valid[start:start + batch_pixels]
        block = _feature_block(name, intensity, local_mean, local_std, indices)
        transformed = (
            block - runtime["feature_center"]
        ) / runtime["feature_scale"]
        memberships = fuzzy_memberships_for_centers(
            transformed,
            runtime["centers"],
            runtime["fuzzifier"],
        )
        cluster_counts += np.bincount(memberships.argmax(axis=1), minlength=2)
        maximum = memberships.max(axis=1)
        uncertain_count += int(np.count_nonzero(maximum < uncertain_threshold))
        entropy = -np.sum(
            memberships * np.log(np.clip(memberships, 1e-12, 1.0)),
            axis=1,
        ) / math.log(2.0)
        entropy_sum += float(entropy.sum())

    pixel_count = int(flat_valid.size)
    result: dict[str, Any] = {
        "image_sha256": image_sha256,
        "split": split_name,
        "valid_pixel_count": pixel_count,
        "cluster_0_fraction": float(cluster_counts[0] / pixel_count),
        "cluster_1_fraction": float(cluster_counts[1] / pixel_count),
        "uncertain_pixel_fraction": float(uncertain_count / pixel_count),
        "mean_normalized_membership_entropy": float(entropy_sum / pixel_count),
    }

    if selected_for_map:
        height, width = intensity.shape
        row_count = min(map_side, height)
        column_count = min(map_side, width)
        rows = np.linspace(0, height - 1, row_count).round().astype(np.int64)
        columns = np.linspace(0, width - 1, column_count).round().astype(np.int64)
        grid_rows, grid_columns = np.meshgrid(rows, columns, indexing="ij")
        grid_valid = valid[np.ix_(rows, columns)]
        map_memberships = np.zeros((row_count, column_count, 2), dtype=np.float16)
        if grid_valid.any():
            grid_flat = (grid_rows * width + grid_columns)[grid_valid]
            block = _feature_block(name, intensity, local_mean, local_std, grid_flat)
            transformed = (
                block - runtime["feature_center"]
            ) / runtime["feature_scale"]
            mapped = fuzzy_memberships_for_centers(
                transformed,
                runtime["centers"],
                runtime["fuzzifier"],
            ).astype(np.float16)
            map_memberships[grid_valid] = mapped
        map_dir = output_root / name / "membership_maps"
        map_path = map_dir / f"{image_sha256}.npy"
        valid_path = map_dir / f"{image_sha256}.valid.npy"
        _write_npy_atomic(map_path, map_memberships)
        _write_npy_atomic(valid_path, grid_valid.astype(np.uint8))
        result["membership_preview"] = {
            "path": map_path.relative_to(output_root).as_posix(),
            "sha256": _sha256_file(map_path),
            "valid_mask_path": valid_path.relative_to(output_root).as_posix(),
            "valid_mask_sha256": _sha256_file(valid_path),
            "shape": [row_count, column_count, 2],
            "sampling": "DETERMINISTIC_UNIFORM_GRID_NEAREST_SAMPLE",
        }
    else:
        result["membership_preview"] = None
    return result


def _aggregate_summaries(
    summaries: list[dict[str, Any]],
) -> dict[str, Any]:
    pixel_count = sum(item["valid_pixel_count"] for item in summaries)
    if pixel_count == 0:
        return {"image_count": len(summaries), "valid_pixel_count": 0}
    cluster_0 = sum(
        item["cluster_0_fraction"] * item["valid_pixel_count"] for item in summaries
    )
    cluster_1 = sum(
        item["cluster_1_fraction"] * item["valid_pixel_count"] for item in summaries
    )
    uncertain = sum(
        item["uncertain_pixel_fraction"] * item["valid_pixel_count"] for item in summaries
    )
    entropy = sum(
        item["mean_normalized_membership_entropy"] * item["valid_pixel_count"]
        for item in summaries
    )
    return {
        "image_count": len(summaries),
        "valid_pixel_count": pixel_count,
        "cluster_0_fraction": float(cluster_0 / pixel_count),
        "cluster_1_fraction": float(cluster_1 / pixel_count),
        "uncertain_pixel_fraction": float(uncertain / pixel_count),
        "mean_normalized_membership_entropy": float(entropy / pixel_count),
    }


def build_bcqe_fcm_configuration(
    *,
    seed: int = 20261214,
    samples_per_patient: int = DEFAULT_SAMPLES_PER_PATIENT,
    max_iterations: int = 150,
    stability_repeats: int = 3,
    inference_batch_pixels: int = DEFAULT_INFERENCE_BATCH_PIXELS,
    uncertain_threshold: float = UNCERTAIN_MEMBERSHIP_THRESHOLD,
    map_images_per_split: int = 4,
    map_side: int = DEFAULT_MAP_SIDE,
    minimum_patients: int = 20,
    frozen_split: bool = False,
    image_batch_size: int = 4,
    cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
    remote_source: Any | None = None,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the exact parameter payload frozen by Experiment Bundle configuration."""
    return {
        "methods": ["B0", "B1"],
        "cluster_count": 2,
        "fuzzifier": 2.0,
        "samples_per_patient": samples_per_patient,
        "max_iterations": max_iterations,
        "stability_repeats": stability_repeats,
        "inference_batch_pixels": inference_batch_pixels,
        "uncertain_membership_threshold": uncertain_threshold,
        "local_window_pixels": 31,
        "seed": seed,
        "split_seed": None if frozen_split else seed,
        "map_images_per_split": map_images_per_split,
        "map_side": map_side,
        "minimum_patients": minimum_patients,
        "image_batch_size": image_batch_size,
        "cache_retention_policy": cache_retention_policy,
        "preprocessing": (
            "DICOM stored pixels -> Modality LUT/Rescale -> per-image robust 0.5/99.5 percentile "
            "normalization -> MONOCHROME1 polarity normalization -> B1 local mean/std"
        ),
        "validation_and_test_policy": (
            "VALIDATION_FIXED_CENTER_INFERENCE; TEST_NOT_ACCESSED_BY_THIS_RUNNER"
        ),
    }


def run_bcqe_fcm(
    *,
    data_root: str | Path,
    dataset_manifest_path: str | Path,
    dataset_record_path: str | Path,
    output_dir: str | Path,
    repository_root: str | Path,
    registry_path: str | Path | None = None,
    seed: int = 20261214,
    samples_per_patient: int = DEFAULT_SAMPLES_PER_PATIENT,
    max_iterations: int = 150,
    stability_repeats: int = 3,
    inference_batch_pixels: int = DEFAULT_INFERENCE_BATCH_PIXELS,
    uncertain_threshold: float = UNCERTAIN_MEMBERSHIP_THRESHOLD,
    map_images_per_split: int = 4,
    map_side: int = DEFAULT_MAP_SIDE,
    minimum_patients: int = 20,
    split_manifest_path: str | Path | None = None,
    split_audit_path: str | Path | None = None,
    protocol_snapshot_path: str | Path | None = None,
    asset_cache: BoundedAssetCache | None = None,
    image_batch_size: int = 4,
    cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
    remote_source: Any | None = None,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run B0 and B1 FCM on a governed Mammo-MX cohort using patient-only splits.

    When split_manifest_path is supplied, it must be the exact patient split from
    the verified Experiment Bundle. The runner maps its SHA-256 group keys back
    to the AIME patient pseudonyms and never re-randomizes the partitions.
    """
    if (
        seed < 0
        or samples_per_patient < 8
        or max_iterations < 2
        or stability_repeats < 2
        or inference_batch_pixels < 1
        or not 0.5 < uncertain_threshold < 1.0
        or map_images_per_split < 0
        or map_side < 32
        or minimum_patients < 3
        or image_batch_size < 1
        or cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}
    ):
        raise BCQEFuzzyTrainingError("FCM_CONFIGURATION_INVALID")

    data = Path(data_root).expanduser().resolve(strict=True)
    repository = Path(repository_root).expanduser().resolve(strict=True)
    protocol, protocol_path, protocol_file_sha256 = _validate_fcm_protocol(
        repository, protocol_snapshot_path=protocol_snapshot_path
    )
    manifest_path = Path(dataset_manifest_path).expanduser().resolve(strict=True)
    record_path = Path(dataset_record_path).expanduser().resolve(strict=True)
    output = Path(output_dir).expanduser().absolute()
    for source in (data, manifest_path, record_path):
        if source.is_symlink():
            raise BCQEFuzzyTrainingError("INPUT_PATH_SYMLINK_REJECTED")
        try:
            source.resolve(strict=True).relative_to(repository)
        except ValueError:
            pass
        else:
            raise BCQEFuzzyTrainingError("RESEARCH_DATA_AND_MANIFESTS_MUST_REMAIN_OUTSIDE_GIT")
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise BCQEFuzzyTrainingError("OUTPUT_PATH_SYMLINK_REJECTED")
    try:
        output.resolve().relative_to(repository)
    except ValueError:
        pass
    else:
        raise BCQEFuzzyTrainingError("TRAINING_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    try:
        output.resolve().relative_to(data)
    except ValueError:
        pass
    else:
        raise BCQEFuzzyTrainingError("TRAINING_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise BCQEFuzzyTrainingError("OUTPUT_DIRECTORY_MUST_BE_NEW_OR_EMPTY")

    dataset_manifest, entries = _load_source_manifest(manifest_path)
    governance = _load_governance_record(record_path)
    if governance.version != str(dataset_manifest.get("source_version")):
        raise BCQEFuzzyTrainingError("DATASET_VERSION_GOVERNANCE_MISMATCH")
    remote_mode = dataset_manifest.get("source_mode") == "ZENODO_ZIP_MEMBER_RANGE"
    if remote_mode != (remote_source is not None):
        raise BCQEFuzzyTrainingError("REMOTE_SOURCE_MODE_AND_MANIFEST_MISMATCH")
    if remote_mode:
        summary = remote_source.catalog.index_summary()
        if (
            summary.get("manifest_sha256") != dataset_manifest.get("manifest_sha256")
            or summary.get("locator_index_sha256") != dataset_manifest.get("locator_index_sha256")
            or summary.get("asset_count") != len(entries)
            or dataset_manifest.get("full_cohort_archive_coverage") is not True
        ):
            raise BCQEFuzzyTrainingError("REMOTE_LOCATOR_INDEX_MANIFEST_MISMATCH")
        audit_report = {
            "status": "REMOTE_MEMBER_AUDIT_LAZY",
            "dataset_id": DATASET_ID,
            "manifest_sha256": dataset_manifest["manifest_sha256"],
            "matched_image_count": len(entries),
            "decoded_image_count": 0,
            "test_access_status": "NOT_ACCESSED",
        }
        source_metadata_hashes = {
            "metadata_sha256": str(dataset_manifest["metadata_sha256"]),
            "locator_index_sha256": str(dataset_manifest["locator_index_sha256"]),
        }
    else:
        audit_report = _verify_audit_report(data, dataset_manifest)
        source_metadata_hashes = _verify_source_metadata_inputs(data, dataset_manifest)
    git_commit, git_tree = _git_provenance(repository)

    patients_to_entries: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in entries:
        patients_to_entries[item["patient_internal_id"]].append(item)
    patients = sorted(patients_to_entries)
    frozen_split_sha256: str | None = None
    if split_manifest_path is None:
        splits = create_unsupervised_patient_splits(
            patients,
            seed=seed,
            minimum_patients=minimum_patients,
        )
        split_strategy = "DETERMINISTIC_RANDOM_PATIENT_SPLIT_NO_LABELS_V1"
    else:
        frozen_split_file = Path(split_manifest_path).expanduser().resolve(strict=True)
        frozen_split = _strict_json(
            frozen_split_file,
            "FROZEN_EXPERIMENT_SPLIT_MANIFEST_INVALID",
        )
        required_split_fields = {
            "schema_version", "split_id", "dataset_manifest_sha256", "data_scope",
            "split_unit", "split_strategy", "sealed_test_policy", "groups",
        }
        if (
            set(frozen_split) != required_split_fields
            or frozen_split.get("schema_version") != "1.0"
            or frozen_split.get("dataset_manifest_sha256") != dataset_manifest["manifest_sha256"]
            or frozen_split.get("data_scope") != "RESEARCH_COHORT"
            or frozen_split.get("split_unit") != "PATIENT"
            or frozen_split.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
            or frozen_split.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
        ):
            raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_CONTEXT_MISMATCH")
        patient_digest_to_id = {
            hashlib.sha256(patient.encode("utf-8")).hexdigest(): patient
            for patient in patients
        }
        if len(patient_digest_to_id) != len(patients):
            raise BCQEFuzzyTrainingError("PATIENT_GROUP_HASH_COLLISION")
        partitions: dict[str, list[str]] = {
            "train": [], "validation": [], "test": [],
        }
        seen_groups: set[str] = set()
        group_to_split = {
            "TRAIN": "train",
            "VALIDATION": "validation",
            "TEST": "test",
        }
        groups = frozen_split.get("groups")
        if not isinstance(groups, list) or not groups:
            raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_GROUPS_INVALID")
        for group in groups:
            if (
                not isinstance(group, dict)
                or set(group) != {"group_sha256", "partition"}
                or not isinstance(group.get("group_sha256"), str)
                or group["group_sha256"] in seen_groups
                or group.get("partition") not in group_to_split
            ):
                raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_GROUP_INVALID")
            patient = patient_digest_to_id.get(group["group_sha256"])
            if patient is None:
                raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_UNKNOWN_PATIENT")
            partitions[group_to_split[group["partition"]]].append(patient)
            seen_groups.add(group["group_sha256"])
        expected_groups = set(patient_digest_to_id)
        if seen_groups != expected_groups:
            raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_PATIENT_COVERAGE_MISMATCH")
        if any(not partitions[name] for name in ("train", "validation", "test")):
            raise BCQEFuzzyTrainingError("FROZEN_EXPERIMENT_SPLIT_HAS_EMPTY_PARTITION")
        if len(patients) < minimum_patients:
            raise BCQEFuzzyTrainingError("INSUFFICIENT_PATIENTS_FOR_FROZEN_SPLIT")
        splits = {
            name: sorted(patient_ids)
            for name, patient_ids in partitions.items()
        }
        frozen_split_sha256 = _sha256_file(frozen_split_file)
        split_strategy = frozen_split["split_strategy"]

    patient_to_split = {
        patient: split_name
        for split_name, patient_list in splits.items()
        for patient in patient_list
    }
    # This cohort runner never opens test-patient DICOM pixels. It fits on TRAIN
    # and performs fixed-center inference on VALIDATION only; sealed-test release
    # remains a separate, explicitly governed workflow.
    inference_patients = set(splits["train"]) | set(splits["validation"])
    inference_entries = [
        item for item in entries
        if item["patient_internal_id"] in inference_patients
    ]
    provided_evidence = dict(evidence or {})
    selected_gates = {
        "source_access_verified": provided_evidence.get("source_access_verified") is True,
        "source_integrity_verified": provided_evidence.get("source_integrity_verified") is True,
        "rights_and_license_reviewed": governance.academic_research_use_gate == "PASS",
        "local_authorization_approved": governance.admission_status.value == "ACCEPTED",
        "privacy_and_deidentification_reviewed": (
            provided_evidence.get("privacy_and_deidentification_reviewed") is True
        ),
        "patient_linkage_verified": provided_evidence.get("patient_linkage_verified") is True,
        "patient_grouped_partition_verified": True,
    }
    actual_registry = Path(registry_path) if registry_path is not None else (
        repository / "docs" / "research" / "registry" / "task_dataset_compatibility.json"
    )
    source_plan = _require_mammo_mx_fcm_source_ready(
        repository_root=repository,
        dataset_record_path=record_path,
        evidence=selected_gates,
        compatibility_registry_path=actual_registry,
    )
    if remote_mode:
        identity_key = remote_source.catalog.identity_key
        source_paths: dict[str, Path] = {}
    else:
        identity_secret = os.environ.get("ONCOPRECISION_IDENTITY_KEY")
        if identity_secret is None or len(identity_secret.encode("utf-8")) < 32:
            raise BCQEFuzzyTrainingError("IDENTITY_KEY_MISSING_OR_TOO_SHORT")
        identity_key = identity_secret.encode("utf-8")
        source_paths = _resolve_source_images(
            data,
            inference_entries,
            selected_patient_ids=inference_patients,
            identity_key=identity_key,
        )
    source_context_factory = None
    if remote_mode:
        def source_context_factory(
            item: Mapping[str, Any],
            evict_after_use: bool,
        ) -> AbstractContextManager[Any]:
            asset_id = item.get("asset_id")
            patient_id = item.get("patient_internal_id")
            if not isinstance(asset_id, str) or patient_id not in patient_to_split:
                raise BCQEFuzzyTrainingError("REMOTE_ASSET_OR_PATIENT_REFERENCE_INVALID")
            split_name = patient_to_split[patient_id]
            purpose = "TRAINING" if split_name == "train" else "VALIDATION"
            return remote_source.open_asset(
                asset_id,
                purpose=purpose,
                evict_after_use=evict_after_use,
            )

    image_counts = {
        name: sum(
            len(patients_to_entries[patient])
            for patient in patient_list
        )
        for name, patient_list in splits.items()
    }
    split_payload = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "protocol_id": protocol["protocol_id"],
        "protocol_file_sha256": protocol_file_sha256,
        "split_unit": "PATIENT",
        "strategy": split_strategy,
        "source_split_manifest_sha256": frozen_split_sha256,
        "seed": seed,
        "ratios": (
            {"train": 0.70, "validation": 0.15, "test": 0.15}
            if frozen_split_sha256 is None else None
        ),
        "patient_counts_by_split": {
            name: len(patient_list) for name, patient_list in splits.items()
        },
        "image_counts_by_split": image_counts,
        "splits": splits,
        "label_fields_used": [],
        "test_access_policy": "NO_TEST_PIXEL_ACCESS_DURING_THIS_COHORT_RUN",
        "test_status": "PARTITIONED_NOT_ACCESSED",
        "limitations": [
            "Patient groups are assigned without using Breast Density, BI-RADS, pathology or any pixel annotation.",
            "B0/B1 centers are fitted on training patients only; validation patients receive fixed-center inference only.",
            "The test partition is held without hashing, decoding, inference or visualization; this runner does not implement sealed-test release.",
            "This is one internal source split and is not external validation.",
        ],
    }
    split_payload["split_manifest_sha256"] = _canonical_sha256(split_payload)
    split_audit_sha256 = (
        _sha256_file(Path(split_audit_path).expanduser().resolve(strict=True))
        if split_audit_path is not None
        else None
    )

    train_patients = splits["train"]
    train_b0, train_b1 = _patient_training_samples(
        dict(patients_to_entries),
        train_patients,
        source_paths,
        samples_per_patient=samples_per_patient,
        seed=seed,
        dataset_version=str(dataset_manifest["source_version"]),
        image_batch_size=image_batch_size,
        asset_cache=asset_cache,
        cache_retention_policy=cache_retention_policy,
        source_context_factory=source_context_factory,
        remote_source=remote_source,
    )
    b0_model, b0_runtime = _fit_variant(
        "B0",
        train_b0,
        seed=seed,
        max_iter=max_iterations,
        stability_repeats=stability_repeats,
    )
    b1_model, b1_runtime = _fit_variant(
        "B1",
        train_b1,
        seed=seed + 1000,
        max_iter=max_iterations,
        stability_repeats=stability_repeats,
    )

    # The registry is fail-closed; persist only after the compatibility and
    # governance gates have passed and a clean source checkout has been confirmed.
    output.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(output / "split_manifest.json", split_payload)
    _write_json_atomic(output / "B0_model.json", b0_model)
    _write_json_atomic(output / "B1_model.json", b1_model)

    reporting_splits = ("train", "validation")
    map_candidates: dict[str, set[str]] = {}
    def source_key(item: Mapping[str, Any]) -> str:
        return str(item.get("asset_id") or item.get("image_sha256") or "")
    for split_name in reporting_splits:
        patient_list = splits[split_name]
        split_entries = sorted(
            [
                item
                for patient in patient_list
                for item in patients_to_entries[patient]
            ],
            key=source_key,
        )
        map_candidates[split_name] = {
            source_key(item) for item in split_entries[:map_images_per_split]
        }

    image_summaries: list[dict[str, Any]] = []
    per_method_split: dict[str, dict[str, list[dict[str, Any]]]] = {
        method: {name: [] for name in reporting_splits}
        for method in ("B0", "B1")
    }
    for item in sorted(inference_entries, key=source_key):
        item_key = source_key(item)
        split_name = patient_to_split[item["patient_internal_id"]]
        if remote_mode:
            with source_context_factory(
                item, cache_retention_policy == "EVICT_AFTER_USE"
            ) as remote_cached:
                features = _normalise_dicom_features(
                    remote_cached.path, dict(item, source_sha256=remote_cached.sha256),
                    remote_source=remote_source,
                )
                source_sha256 = remote_cached.sha256
        else:
            with cached_dicom_path(
                cache=asset_cache,
                source_path=source_paths[item["image_sha256"]],
                dataset_id=DATASET_ID,
                dataset_version=str(dataset_manifest["source_version"]),
                expected_sha256=item["image_sha256"],
                evict_after_use=cache_retention_policy == "EVICT_AFTER_USE",
            ) as cached_path:
                features = _normalise_dicom_features(cached_path, item)
            source_sha256 = item["image_sha256"]
        per_image: dict[str, Any] = {
            "asset_id": item_key if remote_mode else None,
            "image_sha256": None if remote_mode else source_sha256,
            "source_sha256": source_sha256,
            "split": split_name,
        }
        for method, runtime in (("B0", b0_runtime), ("B1", b1_runtime)):
            summary = _infer_image(
                method,
                runtime,
                features,
                image_sha256=item_key,
                split_name=split_name,
                batch_pixels=inference_batch_pixels,
                uncertain_threshold=uncertain_threshold,
                selected_for_map=item_key in map_candidates[split_name],
                map_side=map_side,
                output_root=output,
            )
            per_method_split[method][split_name].append(summary)
            per_image[method] = {
                "cluster_0_fraction": summary["cluster_0_fraction"],
                "cluster_1_fraction": summary["cluster_1_fraction"],
                "uncertain_pixel_fraction": summary["uncertain_pixel_fraction"],
                "mean_normalized_membership_entropy": summary[
                    "mean_normalized_membership_entropy"
                ],
                "membership_preview": summary["membership_preview"],
            }
        image_summaries.append(per_image)

    aggregate = {
        method: {
            split_name: _aggregate_summaries(per_method_split[method][split_name])
            for split_name in reporting_splits
        }
        for method in ("B0", "B1")
    }
    evaluation = {
        "schema_version": "1.0",
        "status": "EXPLORATORY_CLUSTERING_COMPLETE",
        "task_id": TASK_ID,
        "dataset_id": DATASET_ID,
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": compute_protocol_sha256(protocol),
        "protocol_file_sha256": protocol_file_sha256,
        "freeze_record_sha256": protocol.get("freeze_record_sha256"),
        "reference_standard": "NONE_UNSUPERVISED_EXPLORATORY",
        "split_manifest_sha256": (
            frozen_split_sha256
            if frozen_split_sha256 is not None
            else split_payload["split_manifest_sha256"]
        ),
        "split_execution_manifest_sha256": split_payload["split_manifest_sha256"],
        "test_split": {
            "status": "NOT_ACCESSED",
            "patient_count": len(splits["test"]),
            "image_count": image_counts["test"],
            "reason": "The cohort FCM runner performs TRAIN fitting and VALIDATION fixed-center inference only; sealed-test evaluation is a separate governed operation.",
        },
        "methods": ["B0", "B1"],
        "aggregate_by_method_and_patient_split": aggregate,
        "model_stability": {
            "B0_ari_vs_primary_mean": b0_model["stability_ari_vs_primary_mean"],
            "B1_ari_vs_primary_mean": b1_model["stability_ari_vs_primary_mean"],
        },
        "uncertainty_definition": {
            "name": "FUZZY_MEMBERSHIP_AMBIGUITY",
            "uncertain_when_max_membership_below": uncertain_threshold,
            "interpretation": "Algorithmic membership ambiguity only; not epistemic, diagnostic or calibrated probability uncertainty.",
        },
        "spatial_method": {
            "B2_status": "DEFERRED",
            "reason": "B2 spatial regularization requires B1 review against independent expert masks and prespecified artifact/peripheral-coverage criteria.",
        },
        "image_summary_count": len(image_summaries),
        "map_preview_policy": {
            "images_per_split_per_method": map_images_per_split,
            "map_side": map_side,
            "sampling": "DETERMINISTIC_UNIFORM_GRID_NEAREST_SAMPLE",
            "purpose": "Visualization preview only; all aggregate values use original valid pixels.",
        },
        "limitations": [
            "Density categories and BI-RADS fields were not used as fitting targets, split strata or evaluation references.",
            "Test patients were partitioned but no test DICOM pixels were hashed, decoded, inferred or visualized by this runner; sealed-test access is a separate governed operation.",
            "Cluster indices are ordered by normalized intensity and are not assigned to adipose or fibroglandular tissue.",
            "No pixel tissue masks, whole-breast masks, histology or pathology reference is available in Mammo-MX.",
            "Fuzzy memberships are not calibrated probabilities and this output is not clinically validated.",
            "A two-cluster intensity model can separate background, anatomy, acquisition or tissue-related contrast; these factors are not identifiable without independent references.",
            "B0/B1 stability across seeds is software/model stability, not biological validity or reader agreement.",
            "The first feature profile uses a fixed 31-pixel local window; physical scale and vendor-domain effects require separate analysis.",
            "Modality LUT/Rescale is applied; VOI display transforms are not applied in this analytical feature profile.",
        ],
    }
    _write_json_atomic(output / "evaluation.json", evaluation)
    _write_json_atomic(
        output / "image_summaries.json",
        {
            "schema_version": "1.0",
            "image_summaries": image_summaries,
        },
    )

    artifact_paths = [
        output / "split_manifest.json",
        output / "B0_model.json",
        output / "B1_model.json",
        output / "evaluation.json",
        output / "image_summaries.json",
    ]
    for method in ("B0", "B1"):
        for path in sorted((output / method / "membership_maps").glob("*.npy")):
            artifact_paths.append(path)
    artifacts = [
        {
            "path": path.relative_to(output).as_posix(),
            "sha256": _sha256_file(path),
            "byte_size": path.stat().st_size,
        }
        for path in artifact_paths
    ]
    created_utc = datetime.now(timezone.utc).isoformat()
    configuration = build_bcqe_fcm_configuration(
        seed=seed,
        samples_per_patient=samples_per_patient,
        max_iterations=max_iterations,
        stability_repeats=stability_repeats,
        inference_batch_pixels=inference_batch_pixels,
        uncertain_threshold=uncertain_threshold,
        map_images_per_split=map_images_per_split,
        map_side=map_side,
        minimum_patients=minimum_patients,
        frozen_split=frozen_split_sha256 is not None,
        image_batch_size=image_batch_size,
        cache_retention_policy=cache_retention_policy,
    )
    source_task_receipt = None
    if remote_mode:
        source_task_receipt = remote_source.finalize_task_receipt(
            output / "source_task_receipt.json",
            task_id=TASK_ID,
            dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
            protocol_sha256=compute_protocol_sha256(protocol),
            configuration_sha256=_canonical_sha256(configuration),
        )
        receipt_path = output / "source_task_receipt.json"
        artifacts.append({
            "path": receipt_path.relative_to(output).as_posix(),
            "sha256": _sha256_file(receipt_path),
            "byte_size": receipt_path.stat().st_size,
        })
    run_manifest = {
        "schema_version": "1.0",
        "run_id": f"bcqe-fcm-{created_utc.replace(':', '').replace('-', '')}",
        "created_utc": created_utc,
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "status": "EXPLORATORY_CLUSTERING_COMPLETE",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "task_id": TASK_ID,
        "dataset_id": DATASET_ID,
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": compute_protocol_sha256(protocol),
        "protocol_file_sha256": protocol_file_sha256,
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "source_mode": "ZENODO_ZIP_MEMBER_RANGE" if remote_mode else "LOCAL_AIME_DICOM_TREE",
        "source_task_receipt_sha256": (
            source_task_receipt["receipt_sha256"] if source_task_receipt is not None else None
        ),
        "split_audit_sha256": split_audit_sha256,
        "dataset_audit_manifest_sha256": audit_report["manifest_sha256"],
        "dataset_record_admission": governance.admission_status.value,
        "dataset_record_sha256": _sha256_file(record_path),
        "dataset_audit_report_sha256": (
            _canonical_sha256(audit_report)
            if remote_mode else _sha256_file(data / "bcqe_density_audit_report.json")
        ),
        "source_metadata_artifacts": source_metadata_hashes,
        "compatibility_decision": source_plan["compatibility"]["decision"],
        "compatibility_policy_version": load_compatibility_registry(actual_registry)["policy_version"],
        "split_manifest_sha256": (
            frozen_split_sha256
            if frozen_split_sha256 is not None
            else split_payload["split_manifest_sha256"]
        ),
        "split_execution_manifest_sha256": split_payload["split_manifest_sha256"],
        "test_access_policy": split_payload["test_access_policy"],
        "test_access_status": "NOT_ACCESSED",
        "configuration": configuration,
        "configuration_sha256": _canonical_sha256(configuration),
        "data_loading": {
            "loader": "MammoMXCohortFeatureDataLoader",
            "image_batch_size": image_batch_size,
            "cache_mode": (
                "ZENODO_RANGE_TO_BOUNDED_SHA256_CACHE"
                if remote_mode else (
                    "BOUNDED_SHA256_CONTENT_ADDRESSED"
                    if asset_cache is not None else "DIRECT_LOCAL_SOURCE"
                )
            ),
            "cache_max_bytes": (
                remote_source.cache.max_bytes if remote_mode
                else asset_cache.max_bytes if asset_cache is not None else None
            ),
            "cache_retention_policy": cache_retention_policy,
            "eviction_policy": (
                "LRU_UNLEASED_ONLY_WHEN_CAPACITY_REQUIRED"
                if asset_cache is not None and cache_retention_policy == "RETAIN_UNTIL_PRESSURE"
                else (
                    "EVICT_LOCAL_CACHE_COPY_AFTER_EACH_IMAGE"
                    if asset_cache is not None else "NO_TEMPORARY_CACHE_COPY"
                )
            ),
        },
        "code_commit_sha": git_commit,
        "code_tree_sha": git_tree,
        "environment": {
            "python_version": platform.python_version(),
            "platform": f"{sys.platform}-{platform.machine().lower()}",
            "oncoprecision_version": __version__,
        },
        "environment_details": {
            "numpy_version": np.__version__,
            "scipy_version": scipy.__version__,
            "pydicom_version": pydicom.__version__,
            "platform_detail": platform.platform(),
        },
        "random_seeds": (
            {"fcm": seed, "split": seed, "b1": seed + 1000}
            if frozen_split_sha256 is None
            else {"fcm": seed, "b1": seed + 1000}
        ),
        "patient_counts_by_split": split_payload["patient_counts_by_split"],
        "image_counts_by_split": image_counts,
        "sample_sizes": {
            "training_patients": len(splits["train"]),
            "validation_patients": len(splits["validation"]),
            "training_images": image_counts["train"],
            "validation_images": image_counts["validation"],
        },
        "metrics": {
            "B0_train_stability_ari_mean": b0_model["stability_ari_vs_primary_mean"],
            "B0_train_stability_ari_min": b0_model["stability_ari_vs_primary_min"],
            "B1_train_stability_ari_mean": b1_model["stability_ari_vs_primary_mean"],
            "B1_train_stability_ari_min": b1_model["stability_ari_vs_primary_min"],
            "B0_validation_uncertain_pixel_fraction": aggregate["B0"]["validation"]["uncertain_pixel_fraction"],
            "B1_validation_uncertain_pixel_fraction": aggregate["B1"]["validation"]["uncertain_pixel_fraction"],
            "B0_validation_mean_membership_entropy": aggregate["B0"]["validation"]["mean_normalized_membership_entropy"],
            "B1_validation_mean_membership_entropy": aggregate["B1"]["validation"]["mean_normalized_membership_entropy"],
        },
        "artifacts": artifacts,
        "limitations": [
            "Hash-linked exploratory run manifest; no external WORM or remote transparency anchor.",
            "No density labels, pixel tissue masks, reader findings or pathology labels were used as targets.",
            "This run is not diagnostic accuracy, clinical performance or tissue-composition validation.",
        ],
    }
    if _sha256_file(protocol_path) != protocol_file_sha256:
        raise BCQEFuzzyTrainingError("FCM_RESEARCH_PROTOCOL_CHANGED_DURING_RUN")
    run_manifest["run_manifest_sha256"] = _canonical_sha256(run_manifest)
    _write_json_atomic(output / "run_manifest.json", run_manifest)
    return {
        "status": "EXPLORATORY_CLUSTERING_COMPLETE",
        "task_id": TASK_ID,
        "dataset_id": DATASET_ID,
        "run_manifest_sha256": run_manifest["run_manifest_sha256"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "protocol_id": protocol["protocol_id"],
        "protocol_file_sha256": protocol_file_sha256,
        "split_manifest_sha256": (
            frozen_split_sha256
            if frozen_split_sha256 is not None
            else split_payload["split_manifest_sha256"]
        ),
        "split_execution_manifest_sha256": split_payload["split_manifest_sha256"],
        "cohort_image_count": len(entries),
        "processed_image_count": len(image_summaries),
        "test_image_count": image_counts["test"],
        "test_access_status": "NOT_ACCESSED",
        "patient_count": len(patients),
        "patient_counts_by_split": split_payload["patient_counts_by_split"],
        "image_counts_by_split": image_counts,
        "B0_train_stability_ari": b0_model["stability_ari_vs_primary_mean"],
        "B1_train_stability_ari": b1_model["stability_ari_vs_primary_mean"],
        "B0_validation_uncertain_pixel_fraction": aggregate["B0"]["validation"]["uncertain_pixel_fraction"],
        "B1_validation_uncertain_pixel_fraction": aggregate["B1"]["validation"]["uncertain_pixel_fraction"],
        "map_preview_count_per_method": {
            method: sum(
                1 for item in image_summaries
                if item[method]["membership_preview"] is not None
            )
            for method in ("B0", "B1")
        },
        "output_artifact_count": len(artifacts),
        "limitations": evaluation["limitations"],
    }
