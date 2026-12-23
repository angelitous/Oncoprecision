"""Connect on-demand DICOM retrieval to AIME, BCQE/FCM and experiment artifacts.

The single-image processor is an engineering/exploratory pathway. It fits per-image
FCM partitions; it is not cohort training and it does not assign anatomical tissue labels.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator, Mapping, Protocol, Sequence

import numpy as np
from scipy import ndimage

from oncoprecision.anatomy.fcm import fuzzy_c_means, fuzzy_memberships_for_centers
from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom
from oncoprecision.dicom.representations import derive_modality_representation
from oncoprecision.datasets.streaming_assets import (
    ImageAsset,
    ProcessedAsset,
    StreamingAssetEngine,
)
from oncoprecision.experiments.bundle import resolve_bundle_component_path
from oncoprecision.experiments.registry import (
    ExperimentRegistry,
    canonical_sha256,
)
from oncoprecision.experiments.training_result import record_training_result


PROCESSOR_VERSION = "streamed-bcqe-fcm-0.1.0"
_ASSET_ID_RE = re.compile(
    r"^(?:asset-sha256|mammo-mx-asset-hmac-sha256):([0-9a-f]{64})$"
)
_STAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class StreamedBCQEError(RuntimeError):
    """A streamed AIME/BCQE operation failed a processing or evidence invariant."""


class StreamedArtifactAssetRef(Protocol):
    """Minimum non-identifying source reference required by ExperimentArtifactWriter."""

    asset_id: str
    dataset_id: str
    dataset_version: str
    source_split: str
    source_sha256: str | None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise StreamedBCQEError("ARTIFACT_PATH_SYMLINK_REJECTED")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        return json.dumps(
            dict(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8") + b"\n"
    except (TypeError, ValueError) as exc:
        raise StreamedBCQEError("RESULT_NOT_CANONICAL_JSON") from exc


def _normalise_modality_pixels(image: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Use the same quantitative-domain baseline as the existing BCQE B0/B1 pathway."""
    stored = np.asarray(image.pixels)
    valid = np.isfinite(stored)
    padding = image.metadata.pixel_padding_value
    if padding is not None:
        limit = image.metadata.pixel_padding_range_limit
        low = padding if limit is None else min(padding, limit)
        high = padding if limit is None else max(padding, limit)
        valid &= ~((stored >= low) & (stored <= high))
    if not valid.any():
        raise StreamedBCQEError("NO_VALID_NON_PADDING_PIXELS")

    modality = np.asarray(
        derive_modality_representation(image).pixels,
        dtype=np.float32,
    )
    valid &= np.isfinite(modality)
    if not valid.any():
        raise StreamedBCQEError("NO_VALID_MODALITY_PIXELS")

    low, high = np.percentile(modality[valid], [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise StreamedBCQEError("MODALITY_INTENSITY_RANGE_INVALID")
    intensity = np.zeros(modality.shape, dtype=np.float32)
    intensity[valid] = np.clip(
        (modality[valid] - low) / (high - low),
        0.0,
        1.0,
    )
    if image.metadata.photometric_interpretation == "MONOCHROME1":
        intensity[valid] = 1.0 - intensity[valid]
    elif image.metadata.photometric_interpretation != "MONOCHROME2":
        raise StreamedBCQEError("PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")

    local_mean = ndimage.uniform_filter(intensity, size=31, mode="nearest").astype(
        np.float32,
        copy=False,
    )
    second_moment = ndimage.uniform_filter(
        np.square(intensity),
        size=31,
        mode="nearest",
    )
    local_std = np.sqrt(
        np.maximum(second_moment - np.square(local_mean), 0.0)
    ).astype(np.float32, copy=False)
    return intensity, local_mean, local_std, valid


def _feature_block(
    method: str,
    intensity: np.ndarray,
    local_mean: np.ndarray,
    local_std: np.ndarray,
    flat_indices: np.ndarray,
) -> np.ndarray:
    values = intensity.ravel()[flat_indices, None]
    if method == "B0":
        return values.astype(np.float64, copy=False)
    if method == "B1":
        return np.column_stack((
            values[:, 0],
            local_mean.ravel()[flat_indices],
            local_std.ravel()[flat_indices],
        )).astype(np.float64, copy=False)
    raise StreamedBCQEError("UNKNOWN_BCQE_FEATURE_PROFILE")


@dataclass(frozen=True)
class StreamedBCQEConfig:
    samples_per_image: int = 4096
    max_iterations: int = 150
    inference_batch_pixels: int = 200_000
    preview_side: int = 64
    seed: int = 20261215
    uncertainty_threshold: float = 0.80
    require_burned_in_annotation_no: bool = True
    reject_private_tags: bool = True

    def validate(self) -> None:
        if (
            self.samples_per_image < 2
            or self.max_iterations < 2
            or self.inference_batch_pixels < 1
            or self.preview_side < 8
            or self.seed < 0
            or not 0.5 < self.uncertainty_threshold < 1.0
        ):
            raise StreamedBCQEError("STREAMED_BCQE_CONFIGURATION_INVALID")


class StreamedBCQEImageProcessor:
    """AIME decode + per-image exploratory BCQE B0/B1 fuzzy composition."""

    def __init__(self, config: StreamedBCQEConfig | None = None) -> None:
        self.config = config or StreamedBCQEConfig()
        self.config.validate()

    def _fit_profile(
        self,
        method: str,
        feature_maps: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
        *,
        asset_seed: int,
    ) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
        intensity, local_mean, local_std, valid = feature_maps
        flat_valid = np.flatnonzero(valid)
        if flat_valid.size < 2:
            raise StreamedBCQEError("INSUFFICIENT_VALID_PIXELS_FOR_FCM")
        rng = np.random.default_rng(asset_seed)
        sample_count = min(self.config.samples_per_image, flat_valid.size)
        selected = rng.choice(flat_valid, size=sample_count, replace=False)
        samples = _feature_block(method, intensity, local_mean, local_std, selected)
        center = samples.mean(axis=0)
        scale = samples.std(axis=0)
        scale[scale <= np.finfo(np.float64).eps] = 1.0
        transformed = (samples - center) / scale
        fitted = fuzzy_c_means(
            transformed,
            n_clusters=2,
            fuzzifier=2.0,
            max_iter=self.config.max_iterations,
            tolerance=1e-5,
            seed=asset_seed,
        )
        order = np.argsort(fitted.centers[:, 0], kind="stable")
        centers = fitted.centers[order]
        names = ["normalized_intensity"] if method == "B0" else [
            "normalized_intensity",
            "local_mean_31px",
            "local_standard_deviation_31px",
        ]

        cluster_counts = np.zeros(2, dtype=np.int64)
        uncertain_count = 0
        entropy_sum = 0.0
        for start in range(0, flat_valid.size, self.config.inference_batch_pixels):
            indices = flat_valid[start:start + self.config.inference_batch_pixels]
            block = _feature_block(method, intensity, local_mean, local_std, indices)
            block = (block - center) / scale
            memberships = fuzzy_memberships_for_centers(block, centers, fuzzifier=2.0)
            cluster_counts += np.bincount(memberships.argmax(axis=1), minlength=2)
            uncertain_count += int(np.count_nonzero(
                memberships.max(axis=1) < self.config.uncertainty_threshold
            ))
            entropy = -np.sum(
                memberships * np.log(np.clip(memberships, 1e-12, 1.0)),
                axis=1,
            ) / np.log(2.0)
            entropy_sum += float(entropy.sum())

        height, width = intensity.shape
        row_count = min(self.config.preview_side, height)
        column_count = min(self.config.preview_side, width)
        rows = np.linspace(0, height - 1, row_count).round().astype(np.int64)
        columns = np.linspace(0, width - 1, column_count).round().astype(np.int64)
        grid_rows, grid_columns = np.meshgrid(rows, columns, indexing="ij")
        grid_valid = valid[np.ix_(rows, columns)]
        preview = np.zeros((row_count, column_count, 2), dtype=np.float32)
        if grid_valid.any():
            grid_flat = (grid_rows * width + grid_columns)[grid_valid]
            block = _feature_block(method, intensity, local_mean, local_std, grid_flat)
            block = (block - center) / scale
            memberships = fuzzy_memberships_for_centers(block, centers, fuzzifier=2.0)
            preview[grid_valid] = memberships.astype(np.float32, copy=False)

        count = int(flat_valid.size)
        summary = {
            "method": method,
            "feature_names": names,
            "cluster_count": 2,
            "fuzzifier": 2.0,
            "seed": int(asset_seed),
            "fit_sample_count": int(sample_count),
            "valid_pixel_count": count,
            "iterations": int(fitted.iterations),
            "converged": bool(fitted.converged),
            "objective_final": float(fitted.objective_history[-1]),
            "centers_standardized": centers.tolist(),
            "cluster_0_fraction": float(cluster_counts[0] / count),
            "cluster_1_fraction": float(cluster_counts[1] / count),
            "uncertain_pixel_fraction": float(uncertain_count / count),
            "mean_normalized_membership_entropy": float(entropy_sum / count),
            "uncertainty_threshold": self.config.uncertainty_threshold,
            "membership_semantics": (
                "Fuzzy memberships are algorithmic assignments, not calibrated probabilities."
            ),
            "cluster_semantics": (
                "Clusters are ordered by normalized intensity only; no anatomical tissue label is assigned."
            ),
        }
        return summary, preview, samples.astype(np.float32, copy=False)

    def __call__(self, dicom_path: Path, asset: ImageAsset) -> Mapping[str, Any]:
        try:
            image = read_dicom(dicom_path)
        except (OSError, ValueError, RuntimeError) as exc:
            raise StreamedBCQEError("AIME_DICOM_READ_FAILED") from exc
        if image.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D:
            raise StreamedBCQEError("AIME_ACQUISITION_NOT_SUPPORTED")
        if (
            asset.source_sha256 is not None
            and image.source_file_sha256 != asset.source_sha256
        ):
            raise StreamedBCQEError("AIME_SOURCE_HASH_DIFFERS_FROM_ASSET_CATALOG")
        metadata = image.metadata
        if (
            self.config.require_burned_in_annotation_no
            and metadata.burned_in_annotation != "NO"
        ):
            raise StreamedBCQEError("DICOM_BURNED_IN_ANNOTATION_NOT_EXPLICITLY_NO")
        if self.config.reject_private_tags and metadata.private_tags_present:
            raise StreamedBCQEError("DICOM_PRIVATE_TAG_REVIEW_REQUIRED")

        features = _normalise_modality_pixels(image)
        asset_digest_match = _ASSET_ID_RE.fullmatch(asset.asset_id)
        seed_material = (
            asset_digest_match.group(1)
            if asset_digest_match is not None
            else asset.asset_id
        )
        asset_seed = int(hashlib.sha256(
            f"{self.config.seed}:{seed_material}".encode("utf-8")
        ).hexdigest()[:8], 16)

        b0, b0_preview, b0_samples = self._fit_profile(
            "B0", features, asset_seed=asset_seed
        )
        b1, b1_preview, b1_samples = self._fit_profile(
            "B1", features, asset_seed=(asset_seed + 1009) % (2**32)
        )
        pixel_hash = hashlib.sha256(
            np.ascontiguousarray(image.pixels).tobytes(order="C")
        ).hexdigest()
        result = {
            "schema_version": "1.0",
            "processor": PROCESSOR_VERSION,
            "status": "SINGLE_IMAGE_EXPLORATORY_FCM_COMPLETE",
            "asset_key": asset.asset_id,
            "source_sha256": image.source_file_sha256,
            "decoded_pixel_sha256": pixel_hash,
            "aime": {
                "status": "DICOM_2D_DECODED",
                "rows": metadata.rows,
                "columns": metadata.columns,
                "view_position": metadata.view_position,
                "laterality": metadata.laterality,
                "photometric_interpretation": metadata.photometric_interpretation,
                "transfer_syntax_uid": metadata.transfer_syntax_uid,
                "pixel_spacing_mm": (
                    list(metadata.pixel_spacing_mm)
                    if metadata.pixel_spacing_mm is not None else None
                ),
                "burned_in_annotation": metadata.burned_in_annotation,
                "private_tags_present": metadata.private_tags_present,
                "modality_representation": "Modality LUT/Rescale; VOI not applied",
            },
            "bcqe_fcm": {
                "execution_scope": "ONE_IMAGE_EXPLORATORY_FIT_NOT_COHORT_TRAINING",
                "B0": b0,
                "B1": b1,
                "roi_status": "NOT_APPLIED",
            },
            "_array_artifacts": {
                "B0_membership_preview": b0_preview.tolist(),
                "B1_membership_preview": b1_preview.tolist(),
            },
            "_batch_features": {
                "B0": b0_samples.tolist(),
                "B1": b1_samples.tolist(),
            },
            "limitations": [
                "This operation fits image-specific FCM partitions; it is not cohort model training.",
                "No breast ROI was applied; pixel fractions may include background.",
                "Cluster indices are intensity-ordered partitions, not adipose or fibroglandular labels.",
                "Fuzzy memberships are not calibrated probabilities.",
                "No density, lesion, pathology or diagnostic endpoint is estimated.",
                "The output is not clinically validated and is not for clinical use.",
            ],
        }
        return result


@dataclass(frozen=True)
class StreamedBCQEBatch:
    asset_ids: tuple[str, ...]
    b0_features: np.ndarray
    b1_features: np.ndarray


class ExperimentArtifactWriter:
    """Durably writes streamed outputs into an already active Experiment Registry run."""

    def __init__(
        self,
        *,
        registry: ExperimentRegistry,
        experiment_id: str,
        run_root: str | Path,
    ) -> None:
        self.registry = registry
        self.experiment_id = experiment_id
        self.run_root = Path(run_root).expanduser()
        if self.run_root.is_symlink() or any(parent.is_symlink() for parent in self.run_root.parents):
            raise StreamedBCQEError("EXPERIMENT_RUN_ROOT_SYMLINK_REJECTED")
        self.run_root = self.run_root.resolve(strict=True)
        if not self.run_root.is_dir():
            raise StreamedBCQEError("EXPERIMENT_RUN_ROOT_INVALID")
        self.context = registry.get_active_run_context(experiment_id)
        self.run_id = self.context["start_receipt"].get("run_id")
        if not isinstance(self.run_id, str) or not self.run_id:
            raise StreamedBCQEError("EXPERIMENT_ACTIVE_RUN_ID_MISSING")
        self.manifest_path = self.run_root / "streamed_assets" / "manifest.json"
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        self._manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "run_id": self.run_id,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "assets": [],
        }
        if self.manifest_path.exists():
            self._manifest = self._load_manifest()

    def _load_manifest(self) -> dict[str, Any]:
        try:
            value = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StreamedBCQEError("STREAMED_ASSET_MANIFEST_INVALID") from exc
        if (
            not isinstance(value, dict)
            or value.get("schema_version") != "1.0"
            or value.get("experiment_id") != self.experiment_id
            or value.get("run_id") != self.run_id
            or not isinstance(value.get("assets"), list)
        ):
            raise StreamedBCQEError("STREAMED_ASSET_MANIFEST_CONTEXT_MISMATCH")
        return value

    def persist_result(
        self,
        asset: StreamedArtifactAssetRef,
        run_id: str,
        stage: str,
        model_version: str,
        result: Mapping[str, Any],
    ) -> str:
        if run_id != self.run_id:
            raise StreamedBCQEError("STREAMED_RESULT_RUN_ID_MISMATCH")
        if not isinstance(stage, str) or not _STAGE_RE.fullmatch(stage):
            raise StreamedBCQEError("STREAMED_RESULT_STAGE_INVALID")
        if not isinstance(model_version, str) or not model_version.strip():
            raise StreamedBCQEError("STREAMED_RESULT_MODEL_VERSION_REQUIRED")
        match = _ASSET_ID_RE.fullmatch(asset.asset_id)
        if match is None:
            raise StreamedBCQEError("STREAMED_ASSET_KEY_INVALID")
        key = match.group(1)
        relative_dir = Path("streamed_assets") / key[:24] / stage.lower()
        output_dir = self.run_root / relative_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        if output_dir.is_symlink():
            raise StreamedBCQEError("STREAMED_RESULT_DIRECTORY_SYMLINK_REJECTED")

        artifacts: list[dict[str, Any]] = []

        def persist_array(name: str, raw: Any, role: str) -> None:
            if not _STAGE_RE.fullmatch(name):
                raise StreamedBCQEError("STREAMED_ARRAY_ARTIFACT_NAME_INVALID")
            array = np.asarray(raw, dtype=np.float32)
            if not array.size or not np.isfinite(array).all():
                raise StreamedBCQEError("STREAMED_ARRAY_ARTIFACT_INVALID")
            relative = (relative_dir / f"{name}.npy").as_posix()
            target = self.run_root / relative
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    np.save(stream, array, allow_pickle=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
            artifacts.append({
                "path": relative,
                "sha256": _sha256_file(target),
                "byte_size": target.stat().st_size,
                "role": role,
            })

        for name, raw in dict(result.get("_array_artifacts", {})).items():
            persist_array(name, raw, "bcqe-membership-preview")
        for name, raw in dict(result.get("_batch_features", {})).items():
            persist_array(f"{name}_batch_features", raw, "bcqe-training-feature-batch")

        summary = {
            key_name: value
            for key_name, value in result.items()
            if key_name not in {"_array_artifacts", "_batch_features"}
        }
        summary["derived_artifacts"] = artifacts
        summary["experiment_id"] = self.experiment_id
        summary["run_id"] = self.run_id
        summary["processing_stage"] = stage
        summary["processor_version"] = model_version
        result_relative = (relative_dir / "result.json").as_posix()
        result_path = self.run_root / result_relative
        _atomic_write(result_path, _canonical_json_bytes(summary))
        artifacts.append({
            "path": result_relative,
            "sha256": _sha256_file(result_path),
            "byte_size": result_path.stat().st_size,
            "role": "bcqe-streamed-image-result",
        })
        record = {
            "asset_key": asset.asset_id,
            "dataset_id": asset.dataset_id,
            "dataset_version": asset.dataset_version,
            "source_split": asset.source_split,
            "input_sha256": result.get("source_sha256"),
            "stage": stage,
            "model_version": model_version,
            "result_reference": result_relative,
            "artifacts": artifacts,
        }
        existing = [
            item for item in self._manifest["assets"]
            if item.get("asset_key") == asset.asset_id and item.get("stage") == stage
        ]
        if existing:
            if existing[0] != record:
                raise StreamedBCQEError("STREAMED_ASSET_RESULT_IMMUTABLE_CONFLICT")
            return result_relative
        self._manifest["assets"].append(record)
        self._manifest["assets"].sort(
            key=lambda item: (str(item.get("asset_key")), str(item.get("stage")))
        )
        self._manifest["updated_utc"] = datetime.now(timezone.utc).isoformat()
        _atomic_write(self.manifest_path, _canonical_json_bytes(self._manifest))
        return result_relative

    def load_result(
        self,
        asset: StreamedArtifactAssetRef,
        stage: str,
        model_version: str,
    ) -> dict[str, Any] | None:
        """Rehydrate a committed result only after verifying every referenced byte."""
        if not isinstance(stage, str) or not _STAGE_RE.fullmatch(stage):
            raise StreamedBCQEError("STREAMED_RESULT_STAGE_INVALID")
        if not isinstance(model_version, str) or not model_version.strip():
            raise StreamedBCQEError("STREAMED_RESULT_MODEL_VERSION_REQUIRED")
        if not isinstance(asset.asset_id, str) or _ASSET_ID_RE.fullmatch(asset.asset_id) is None:
            raise StreamedBCQEError("STREAMED_ASSET_KEY_INVALID")

        manifest = self._load_manifest()
        records = [
            item for item in manifest["assets"]
            if isinstance(item, dict)
            and item.get("asset_key") == asset.asset_id
            and item.get("stage") == stage
        ]
        if not records:
            return None
        if len(records) != 1:
            raise StreamedBCQEError("STREAMED_ASSET_RESULT_DUPLICATE")
        record = records[0]
        if (
            record.get("dataset_id") != asset.dataset_id
            or record.get("dataset_version") != asset.dataset_version
            or record.get("source_split") != asset.source_split
            or record.get("input_sha256") != asset.source_sha256
            or record.get("model_version") != model_version
            or not isinstance(record.get("artifacts"), list)
        ):
            raise StreamedBCQEError("STREAMED_ASSET_RESULT_CONTEXT_MISMATCH")

        verified: dict[str, Path] = {}
        for artifact in record["artifacts"]:
            if not isinstance(artifact, dict):
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_RECORD_INVALID")
            relative_value = artifact.get("path")
            digest = artifact.get("sha256")
            byte_size = artifact.get("byte_size")
            role = artifact.get("role")
            if (
                not isinstance(relative_value, str)
                or not relative_value
                or "\\\\" in relative_value
                or not isinstance(digest, str)
                or not _SHA256_RE.fullmatch(digest)
                or isinstance(byte_size, bool)
                or not isinstance(byte_size, int)
                or byte_size < 1
                or not isinstance(role, str)
            ):
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_RECORD_INVALID")
            relative = Path(relative_value)
            if relative.is_absolute() or ".." in relative.parts:
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_PATH_INVALID")
            target = self.run_root / relative
            cursor = target
            while cursor != self.run_root.parent:
                if cursor.is_symlink():
                    raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_SYMLINK_REJECTED")
                if cursor == self.run_root:
                    break
                cursor = cursor.parent
            try:
                resolved = target.resolve(strict=True)
                resolved.relative_to(self.run_root)
            except (OSError, ValueError) as exc:
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_PATH_INVALID") from exc
            if (
                not resolved.is_file()
                or resolved.stat().st_size != byte_size
                or _sha256_file(resolved) != digest
            ):
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_INTEGRITY_MISMATCH")
            if relative_value in verified:
                raise StreamedBCQEError("STREAMED_ASSET_ARTIFACT_DUPLICATE_PATH")
            verified[relative_value] = resolved

        reference = record.get("result_reference")
        result_item = next(
            (
                item for item in record["artifacts"]
                if item.get("path") == reference
                and item.get("role") == "bcqe-streamed-image-result"
            ),
            None,
        )
        if not isinstance(reference, str) or result_item is None:
            raise StreamedBCQEError("STREAMED_ASSET_RESULT_ARTIFACT_MISSING")
        try:
            summary = json.loads(verified[reference].read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StreamedBCQEError("STREAMED_ASSET_RESULT_JSON_INVALID") from exc
        if (
            not isinstance(summary, dict)
            or summary.get("experiment_id") != self.experiment_id
            or summary.get("run_id") != self.run_id
            or summary.get("processing_stage") != stage
            or summary.get("processor_version") != model_version
            or summary.get("source_sha256") != asset.source_sha256
        ):
            raise StreamedBCQEError("STREAMED_ASSET_RESULT_CONTENT_MISMATCH")

        arrays: dict[str, np.ndarray] = {}
        for artifact in record["artifacts"]:
            if artifact["role"] != "bcqe-training-feature-batch":
                continue
            try:
                array = np.load(verified[artifact["path"]], allow_pickle=False)
            except (OSError, ValueError) as exc:
                raise StreamedBCQEError("STREAMED_ASSET_FEATURE_ARRAY_INVALID") from exc
            if (
                not isinstance(array, np.ndarray)
                or array.ndim != 2
                or not array.size
                or not np.isfinite(array).all()
            ):
                raise StreamedBCQEError("STREAMED_ASSET_FEATURE_ARRAY_INVALID")
            name = Path(artifact["path"]).stem.removesuffix("_batch_features")
            if name not in {"B0", "B1"} or name in arrays:
                raise StreamedBCQEError("STREAMED_ASSET_FEATURE_ARRAY_NAME_INVALID")
            arrays[name] = np.asarray(array, dtype=np.float32)
        if arrays and set(arrays) != {"B0", "B1"}:
            raise StreamedBCQEError("STREAMED_ASSET_FEATURE_COVERAGE_MISMATCH")
        return {"summary": summary, "arrays": arrays}

    def finalize_run_manifest(
        self,
        *,
        bundle_path: str | Path,
        repository_root: str | Path,
        run_manifest_path: str = "run_manifest.json",
    ) -> dict[str, Any]:
        """Merge streamed files into the preregistered result artifact inventory."""
        current = self.registry.get_active_run_context(self.experiment_id)
        if current["start_receipt"].get("run_id") != self.run_id:
            raise StreamedBCQEError("EXPERIMENT_RUN_CONTEXT_CHANGED")
        repository = Path(repository_root).expanduser().resolve(strict=True)
        bundle = Path(bundle_path).expanduser()
        if bundle.is_absolute():
            try:
                bundle = bundle.relative_to(repository)
            except ValueError as exc:
                raise StreamedBCQEError("EXPERIMENT_BUNDLE_OUTSIDE_REPOSITORY") from exc
        config_path = resolve_bundle_component_path(bundle, repository, "config_path")
        from oncoprecision.experiments.bundle import sha256_file as bundle_sha256_file

        if bundle_sha256_file(config_path) != current["manifest"].get("config_sha256"):
            raise StreamedBCQEError("EXPERIMENT_CONFIG_HASH_MISMATCH")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        adapter = config.get("parameters", {}).get("training_result_adapter")
        if not isinstance(adapter, dict):
            raise StreamedBCQEError("TRAINING_RESULT_ADAPTER_NOT_PREREGISTERED")
        artifact_path = adapter.get("artifact_manifest_path")
        if (
            not isinstance(artifact_path, list)
            or not artifact_path
            or any(not isinstance(part, str) or not part for part in artifact_path)
        ):
            raise StreamedBCQEError("TRAINING_RESULT_ARTIFACT_MANIFEST_BINDING_INVALID")

        target = self.run_root / Path(run_manifest_path)
        if target.is_symlink() or not target.is_file():
            raise StreamedBCQEError("TASK_RUN_MANIFEST_NOT_FOUND")
        try:
            run_manifest = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise StreamedBCQEError("TASK_RUN_MANIFEST_INVALID") from exc
        current_value: Any = run_manifest
        for part in artifact_path[:-1]:
            if not isinstance(current_value, dict) or part not in current_value:
                raise StreamedBCQEError("TASK_ARTIFACT_MANIFEST_PATH_NOT_FOUND")
            current_value = current_value[part]
        if not isinstance(current_value, dict) or not isinstance(
            current_value.get(artifact_path[-1]), list
        ):
            raise StreamedBCQEError("TASK_ARTIFACT_MANIFEST_NOT_LIST")

        manifest = self._load_manifest()
        inventory = current_value[artifact_path[-1]]
        additions: list[dict[str, Any]] = []
        for asset_record in manifest["assets"]:
            for artifact in asset_record["artifacts"]:
                additions.append({
                    "path": artifact["path"],
                    "sha256": artifact["sha256"],
                    "byte_size": artifact["byte_size"],
                })
        sidecar_relative = self.manifest_path.relative_to(self.run_root).as_posix()
        additions.append({
            "path": sidecar_relative,
            "sha256": _sha256_file(self.manifest_path),
            "byte_size": self.manifest_path.stat().st_size,
        })
        existing_by_path = {
            item.get("path"): item for item in inventory if isinstance(item, dict)
        }
        for item in additions:
            previous = existing_by_path.get(item["path"])
            if previous is not None:
                if (
                    previous.get("sha256") != item["sha256"]
                    or previous.get("byte_size") != item["byte_size"]
                ):
                    raise StreamedBCQEError("TASK_ARTIFACT_MANIFEST_IMMUTABLE_CONFLICT")
                continue
            inventory.append(item)
        run_manifest.pop("run_manifest_sha256", None)
        run_manifest["run_manifest_sha256"] = canonical_sha256(run_manifest)
        _atomic_write(
            target,
            json.dumps(
                run_manifest,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8") + b"\n",
        )
        return {
            "status": "STREAMED_ARTIFACTS_BOUND",
            "run_id": self.run_id,
            "asset_count": len(manifest["assets"]),
            "artifact_count_added": len(additions),
            "run_manifest_sha256": run_manifest["run_manifest_sha256"],
        }

    def record_completed_run(
        self,
        *,
        bundle_path: str | Path,
        repository_root: str | Path,
        trust_store_path: str | Path | None = None,
    ) -> dict[str, Any]:
        self.finalize_run_manifest(
            bundle_path=bundle_path,
            repository_root=repository_root,
        )
        return record_training_result(
            registry=self.registry,
            experiment_id=self.experiment_id,
            bundle_path=bundle_path,
            repository_root=repository_root,
            run_root=self.run_root,
            trust_store_path=trust_store_path,
        )


class StreamingBCQEDataLoader:
    """Fetch and transform DICOM assets lazily, yielding bounded per-image mini-batches.

    VinDr-Mammo is explicitly blocked for patient-level training until an authorized,
    verified longitudinal patient key is supplied by a source governance adapter.
    The current loader therefore supports exploratory feature batches only for VinDr.
    """

    def __init__(
        self,
        *,
        engine: StreamingAssetEngine,
        processor: StreamedBCQEImageProcessor,
        artifact_writer: ExperimentArtifactWriter,
        asset_ids: Sequence[str],
        experiment_run_id: str,
        batch_size: int = 2,
        stage: str = "BCQE_FCM",
        model_version: str = PROCESSOR_VERSION,
        evict_after_use: bool = True,
        training: bool = False,
    ) -> None:
        if batch_size < 1:
            raise StreamedBCQEError("DATALOADER_BATCH_SIZE_INVALID")
        if training:
            raise StreamedBCQEError(
                "VINDr_PATIENT_LEVEL_TRAINING_BLOCKED_UNVERIFIED_LONGITUDINAL_GROUPING"
            )
        self.engine = engine
        self.processor = processor
        self.artifact_writer = artifact_writer
        self.asset_ids = tuple(asset_ids)
        self.experiment_run_id = experiment_run_id
        self.batch_size = batch_size
        self.stage = stage
        self.model_version = model_version
        self.evict_after_use = evict_after_use

    def __iter__(self) -> Iterator[StreamedBCQEBatch]:
        pending_ids: list[str] = []
        pending_b0: list[np.ndarray] = []
        pending_b1: list[np.ndarray] = []
        for asset_id in self.asset_ids:
            processed: ProcessedAsset = self.engine.process_asset(
                asset_id=asset_id,
                experiment_run_id=self.experiment_run_id,
                stage=self.stage,
                model_version=self.model_version,
                processor=self.processor,
                persist_result=self.artifact_writer.persist_result,
                evict_after_use=self.evict_after_use,
            )
            result = processed.result
            batches = result.get("_batch_features")
            if not isinstance(batches, Mapping) or not {"B0", "B1"}.issubset(batches):
                raise StreamedBCQEError("DATALOADER_FEATURE_BATCHES_MISSING")
            b0 = np.asarray(batches["B0"], dtype=np.float32)
            b1 = np.asarray(batches["B1"], dtype=np.float32)
            if b0.ndim != 2 or b1.ndim != 2 or b0.shape[0] != b1.shape[0]:
                raise StreamedBCQEError("DATALOADER_FEATURE_BATCH_SHAPE_INVALID")
            pending_ids.append(asset_id)
            pending_b0.append(b0)
            pending_b1.append(b1)
            if len(pending_ids) >= self.batch_size:
                yield StreamedBCQEBatch(
                    asset_ids=tuple(pending_ids),
                    b0_features=np.concatenate(pending_b0, axis=0),
                    b1_features=np.concatenate(pending_b1, axis=0),
                )
                pending_ids, pending_b0, pending_b1 = [], [], []
        if pending_ids:
            yield StreamedBCQEBatch(
                asset_ids=tuple(pending_ids),
                b0_features=np.concatenate(pending_b0, axis=0),
                b1_features=np.concatenate(pending_b1, axis=0),
            )
