"""Governed local NVCE feature extraction and MLLE 2D measurement campaigns.

These are deterministic research-analysis adapters, not neural-network training.
They consume hash-bound NPY intermediates emitted by the canonical AIME/ROI/BCQE
pipeline, use TRAIN and VALIDATION only, and never inspect TEST pixel artifacts.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Mapping, Sequence

import numpy as np
import jsonschema

from oncoprecision.anatomy.roi_candidate import generate_roi_candidate
from oncoprecision.features.nvce import (
    catalog_payload,
    evaluate_nvce_perturbation_stability,
    extract_nvce_features,
)
from oncoprecision.measurements.mlle import (
    measure_bounding_box_2d,
    measure_mask_2d,
)

_SHA256 = frozenset("0123456789abcdef")
_PATIENT_TOKEN_PREFIX = "p_"
_SPLITS = ("train", "validation", "test")
_NVCE_KIND = "NVCE_FEATURE_EXTRACTION"
_MLLE_KIND = "MLLE_2D_MEASUREMENT"


class ResearchAnalyticsError(ValueError):
    """Fail-closed error for NVCE/MLLE input, provenance or output contracts."""


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ResearchAnalyticsError("ANALYTICS_JSON_NOT_CANONICALIZABLE") from exc


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ResearchAnalyticsError("ANALYTICS_SOURCE_FILE_UNREADABLE") from exc
    return digest.hexdigest()


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in _SHA256 for character in value)
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ResearchAnalyticsError("ANALYTICS_JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ResearchAnalyticsError("ANALYTICS_JSON_NONFINITE_VALUE")
            ),
        )
    except ResearchAnalyticsError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ResearchAnalyticsError(code) from exc
    if not isinstance(value, dict):
        raise ResearchAnalyticsError(code)
    return value


def _write_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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


def _write_json(path: Path, value: Any) -> None:
    _write_atomic(path, _canonical_bytes(value) + b"\n")


def _validate_frozen_task_protocol(
    protocol_path: Path,
    expected_sha256: str,
    expected_task_id: str,
) -> dict[str, Any]:
    if protocol_path.is_symlink() or any(parent.is_symlink() for parent in protocol_path.parents):
        raise ResearchAnalyticsError("ANALYTICS_PROTOCOL_SYMLINK_REJECTED")
    if not protocol_path.is_file() or not _is_sha256(expected_sha256):
        raise ResearchAnalyticsError("ANALYTICS_PROTOCOL_REFERENCE_INVALID")
    protocol = _read_json(protocol_path, "ANALYTICS_PROTOCOL_INVALID")
    raw_file_sha256 = _sha256_file(protocol_path)
    canonical_payload_sha256 = _sha256_bytes(_canonical_bytes(protocol))
    # The local supervisor fingerprints the canonical parsed protocol object;
    # direct runner callers may provide the raw file digest. Both are explicit
    # digests of this exact file and neither permits a different protocol.
    if expected_sha256 not in {raw_file_sha256, canonical_payload_sha256}:
        raise ResearchAnalyticsError("ANALYTICS_PROTOCOL_SHA256_MISMATCH")
    if (
        protocol.get("status") != "FROZEN"
        or protocol.get("task_id") != expected_task_id
        or not isinstance(protocol.get("protocol_id"), str)
        or not protocol["protocol_id"].strip()
    ):
        raise ResearchAnalyticsError("ANALYTICS_PROTOCOL_NOT_FROZEN_FOR_TASK")
    return protocol


def _validate_manifest(
    manifest_path: Path,
    *,
    expected_dataset_id: str,
    expected_kind: str,
    split_path: Path,
    repository_root: Path,
) -> tuple[dict[str, Any], str, str]:
    manifest = _read_json(manifest_path, "ANALYTICS_INPUT_MANIFEST_INVALID")
    schema_path = repository_root / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    try:
        schema = _read_json(schema_path, "ANALYTICS_INPUT_MANIFEST_SCHEMA_MISSING")
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        validation_error = next(validator.iter_errors(manifest), None)
    except (OSError, ValueError, TypeError, jsonschema.SchemaError) as exc:
        raise ResearchAnalyticsError("ANALYTICS_INPUT_MANIFEST_SCHEMA_INVALID") from exc
    if validation_error is not None:
        raise ResearchAnalyticsError("ANALYTICS_INPUT_MANIFEST_SCHEMA_REJECTED")
    required = {
        "schema_version",
        "manifest_id",
        "dataset_id",
        "dataset_version",
        "admission_status",
        "analysis_kind",
        "source_manifest_sha256",
        "split_manifest_sha256",
        "entries",
        "manifest_sha256",
    }
    if set(manifest) != required:
        raise ResearchAnalyticsError("ANALYTICS_INPUT_MANIFEST_FIELDS_INVALID")
    if (
        manifest["schema_version"] != "1.0"
        or not isinstance(manifest["manifest_id"], str)
        or not manifest["manifest_id"].strip()
        or manifest["dataset_id"] != expected_dataset_id
        or not isinstance(manifest["dataset_version"], str)
        or not manifest["dataset_version"].strip()
        or manifest["admission_status"] != "ACCEPTED"
        or manifest["analysis_kind"] != expected_kind
        or not _is_sha256(manifest["source_manifest_sha256"])
        or not _is_sha256(manifest["split_manifest_sha256"])
        or not isinstance(manifest["entries"], list)
        or not manifest["entries"]
        or not _is_sha256(manifest["manifest_sha256"])
    ):
        raise ResearchAnalyticsError("ANALYTICS_INPUT_MANIFEST_INVALID")

    unsigned = dict(manifest)
    declared_sha = unsigned.pop("manifest_sha256")
    actual_sha = _sha256_bytes(_canonical_bytes(unsigned))
    if actual_sha != declared_sha:
        raise ResearchAnalyticsError("ANALYTICS_INPUT_MANIFEST_SHA256_MISMATCH")

    split_payload = _read_json(split_path, "ANALYTICS_PATIENT_SPLIT_INVALID")
    if split_payload.get("split_unit") != "PATIENT":
        raise ResearchAnalyticsError("ANALYTICS_SPLIT_UNIT_MUST_BE_PATIENT")
    splits = split_payload.get("splits")
    if not isinstance(splits, dict) or set(splits) != set(_SPLITS):
        raise ResearchAnalyticsError("ANALYTICS_PATIENT_SPLIT_INVALID")
    patient_to_split: dict[str, str] = {}
    for split_name in _SPLITS:
        members = splits[split_name]
        if (
            not isinstance(members, list)
            or not members
            or any(not isinstance(member, str) or not member.strip() for member in members)
            or len(members) != len(set(members))
        ):
            raise ResearchAnalyticsError("ANALYTICS_PATIENT_SPLIT_INVALID")
        for patient in members:
            if patient in patient_to_split:
                raise ResearchAnalyticsError("ANALYTICS_PATIENT_SPLIT_LEAKAGE")
            patient_to_split[patient] = split_name.upper()

    split_sha = _sha256_file(split_path)
    if split_sha != manifest["split_manifest_sha256"]:
        raise ResearchAnalyticsError("ANALYTICS_SPLIT_MANIFEST_SHA256_MISMATCH")

    seen_asset_ids: set[str] = set()
    for entry in manifest["entries"]:
        if not isinstance(entry, dict):
            raise ResearchAnalyticsError("ANALYTICS_ENTRY_INVALID")
        asset_id = entry.get("asset_id")
        patient_id = entry.get("patient_internal_id")
        if (
            not _is_sha256(asset_id)
            or asset_id in seen_asset_ids
            or not isinstance(patient_id, str)
            or len(patient_id) != 34
            or not patient_id.startswith(_PATIENT_TOKEN_PREFIX)
            or any(character not in _SHA256 for character in patient_id[2:])
        ):
            raise ResearchAnalyticsError("ANALYTICS_ASSET_OR_PATIENT_KEY_INVALID")
        seen_asset_ids.add(asset_id)
        assigned = patient_to_split.get(patient_id)
        if assigned is None or entry.get("source_split") != assigned:
            raise ResearchAnalyticsError("ANALYTICS_ENTRY_SPLIT_DOES_NOT_MATCH_PATIENT_SPLIT")

    return manifest, declared_sha, split_sha


def _numpy_array_sha256(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(tuple(int(value) for value in contiguous.shape)).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _load_bound_npy(
    data_root: Path,
    relative_path: Any,
    expected_sha: Any,
    hash_kind: str = "FILE_BYTES_SHA256",
) -> np.ndarray:
    if (
        not isinstance(relative_path, str)
        or not relative_path
        or ":" in relative_path.split("/", 1)[0]
        or "\\" in relative_path
        or not _is_sha256(expected_sha)
    ):
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_REFERENCE_INVALID")
    relative = PurePosixPath(relative_path)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_PATH_INVALID")
    path = data_root.joinpath(*relative.parts)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_SYMLINK_REJECTED")
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(data_root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_PATH_OUTSIDE_DATA_ROOT") from exc
    if not resolved.is_file():
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_FILE_MISSING")
    if hash_kind not in {"FILE_BYTES_SHA256", "NUMPY_ARRAY_CONTENT_SHA256"}:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_HASH_KIND_UNSUPPORTED")
    if hash_kind == "FILE_BYTES_SHA256" and _sha256_file(resolved) != expected_sha:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_SHA256_MISMATCH")
    try:
        array = np.load(resolved, allow_pickle=False)
    except (OSError, ValueError, EOFError) as exc:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_DECODE_FAILED") from exc
    if not isinstance(array, np.ndarray) or array.dtype.hasobject:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_DTYPE_INVALID")
    if hash_kind == "NUMPY_ARRAY_CONTENT_SHA256" and _numpy_array_sha256(array) != expected_sha:
        raise ResearchAnalyticsError("ANALYTICS_ARRAY_SHA256_MISMATCH")
    return array


def _prepare_output(
    output_dir: Path,
    *,
    data_root: Path,
    repository_root: Path,
) -> Path:
    if output_dir.is_symlink() or any(parent.is_symlink() for parent in output_dir.parents):
        raise ResearchAnalyticsError("ANALYTICS_OUTPUT_SYMLINK_REJECTED")
    output = output_dir.expanduser().absolute()
    try:
        output.resolve(strict=False).relative_to(data_root.resolve(strict=True))
    except ValueError:
        pass
    else:
        raise ResearchAnalyticsError("ANALYTICS_OUTPUT_MUST_BE_OUTSIDE_SOURCE")
    try:
        output.resolve(strict=False).relative_to(repository_root.resolve(strict=True))
    except ValueError:
        pass
    else:
        raise ResearchAnalyticsError("ANALYTICS_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    if output.exists():
        if not output.is_dir() or any(output.iterdir()):
            raise ResearchAnalyticsError("ANALYTICS_OUTPUT_DIRECTORY_MUST_BE_EMPTY")
    else:
        output.mkdir(parents=True, exist_ok=False)
    return output.resolve(strict=True)


def _normalize_nvce_signal(
    raw_signal: np.ndarray,
    entry: Mapping[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """Apply the frozen modality-domain robust normalization and padding mask."""
    raw = np.asarray(raw_signal)
    if raw.ndim != 2 or not np.issubdtype(raw.dtype, np.number):
        raise ResearchAnalyticsError("NVCE_SIGNAL_MUST_BE_NUMERIC_2D")
    values = raw.astype(np.float32, copy=False)
    valid = np.isfinite(values)
    padding = entry.get("pixel_padding_value")
    padding_limit = entry.get("pixel_padding_range_limit")
    if padding is None and padding_limit is not None:
        raise ResearchAnalyticsError("NVCE_PIXEL_PADDING_RANGE_WITHOUT_VALUE")
    if padding is not None:
        if entry.get("modality_lut_present") is True:
            raise ResearchAnalyticsError(
                "NVCE_MODALITY_LUT_PADDING_MASK_NOT_AVAILABLE"
            )
        try:
            raw_pad_low = float(padding)
            raw_pad_high = raw_pad_low if padding_limit is None else float(padding_limit)
            slope = float(entry.get("rescale_slope", 1.0))
            intercept = float(entry.get("rescale_intercept", 0.0))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ResearchAnalyticsError("NVCE_PIXEL_PADDING_INVALID") from exc
        if (
            not np.isfinite(raw_pad_low)
            or not np.isfinite(raw_pad_high)
            or not np.isfinite(slope)
            or not np.isfinite(intercept)
            or slope == 0.0
        ):
            raise ResearchAnalyticsError("NVCE_PIXEL_PADDING_INVALID")
        pad_values = (
            raw_pad_low * slope + intercept,
            raw_pad_high * slope + intercept,
        )
        pad_low, pad_high = min(pad_values), max(pad_values)
        valid &= ~((values >= pad_low) & (values <= pad_high))
    if int(valid.sum()) < 2:
        raise ResearchAnalyticsError("NVCE_NO_VALID_MODALITY_PIXELS")
    low, high = np.percentile(values[valid], [0.5, 99.5])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise ResearchAnalyticsError("NVCE_MODALITY_INTENSITY_RANGE_INVALID")
    normalized = np.zeros(values.shape, dtype=np.float32)
    normalized[valid] = np.clip(
        (values[valid] - float(low)) / float(high - low),
        0.0,
        1.0,
    )
    photometric = entry.get("photometric_interpretation")
    if photometric == "MONOCHROME1":
        normalized[valid] = 1.0 - normalized[valid]
    elif photometric != "MONOCHROME2":
        raise ResearchAnalyticsError("NVCE_PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")
    return normalized, valid


def _eligible_entries(manifest: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
    entries = manifest["entries"]
    eligible: list[dict[str, Any]] = []
    test_count = 0
    for entry in entries:
        split = entry["source_split"]
        if split == "TEST":
            test_count += 1
        elif split in {"TRAIN", "VALIDATION"}:
            eligible.append(entry)
        else:
            raise ResearchAnalyticsError("ANALYTICS_SOURCE_SPLIT_INVALID")
    if not eligible:
        raise ResearchAnalyticsError("ANALYTICS_NO_TRAIN_OR_VALIDATION_ASSETS")
    return eligible, test_count


def _artifact_inventory(paths: Sequence[Path], root: Path) -> list[dict[str, Any]]:
    inventory = []
    for path in paths:
        inventory.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": _sha256_file(path),
                "byte_size": path.stat().st_size,
            }
        )
    return inventory


def run_nvce_feature_campaign(
    *,
    data_root: str | Path,
    manifest_path: str | Path,
    split_manifest_path: str | Path,
    protocol_path: str | Path,
    protocol_sha256: str,
    output_dir: str | Path,
    repository_root: str | Path,
    dataset_id: str,
    grid: tuple[int, int] = (6, 6),
    histogram_bins: int = 64,
    noise_levels: tuple[float, ...] = (0.001, 0.003, 0.005),
    stability_seed: int = 42,
    roi_foreground_polarity: str = "bright",
) -> dict[str, Any]:
    """Extract versioned NVCE features from TRAIN/VALIDATION AIME intermediates."""
    root = Path(data_root).expanduser().resolve(strict=True)
    repository = Path(repository_root).expanduser().resolve(strict=True)
    manifest_file = Path(manifest_path).expanduser().resolve(strict=True)
    split_file = Path(split_manifest_path).expanduser().resolve(strict=True)
    protocol_file = Path(protocol_path).expanduser().resolve(strict=True)
    _validate_frozen_task_protocol(
        protocol_file,
        protocol_sha256,
        "nvce-feature-stability",
    )
    manifest, manifest_sha, split_sha = _validate_manifest(
        manifest_file,
        expected_dataset_id=dataset_id,
        expected_kind=_NVCE_KIND,
        split_path=split_file,
        repository_root=repository,
    )
    eligible, test_count = _eligible_entries(manifest)
    output = _prepare_output(
        Path(output_dir), data_root=root, repository_root=repository
    )
    if len(grid) != 2 or any(isinstance(x, bool) or int(x) < 1 for x in grid):
        raise ResearchAnalyticsError("NVCE_GRID_INVALID")
    if isinstance(histogram_bins, bool) or histogram_bins < 2:
        raise ResearchAnalyticsError("NVCE_HISTOGRAM_BINS_INVALID")
    if roi_foreground_polarity not in {"bright", "dark"}:
        raise ResearchAnalyticsError("NVCE_ROI_FOREGROUND_POLARITY_INVALID")
    if not noise_levels or any(not np.isfinite(value) or value < 0 for value in noise_levels):
        raise ResearchAnalyticsError("NVCE_NOISE_LEVELS_INVALID")

    records: list[dict[str, Any]] = []
    cluster_profiles: set[int] = set()
    for entry in sorted(eligible, key=lambda item: item["asset_id"]):
        raw_signal = _load_bound_npy(
            root,
            entry.get("signal_path"),
            entry.get("signal_sha256"),
            str(entry.get("signal_hash_kind", "FILE_BYTES_SHA256")),
        )
        signal, valid_signal = _normalize_nvce_signal(raw_signal, entry)
        roi_path = entry.get("roi_mask_path")
        roi_sha = entry.get("roi_mask_sha256")
        if (roi_path is None) != (roi_sha is None):
            raise ResearchAnalyticsError("NVCE_ROI_MASK_REFERENCE_INCOMPLETE")
        if roi_path is not None:
            roi = _load_bound_npy(root, roi_path, roi_sha)
            if roi.ndim != 2 or np.any((roi != 0) & (roi != 1)):
                raise ResearchAnalyticsError("NVCE_ROI_MASK_MUST_BE_BINARY_2D")
            if roi.shape != signal.shape:
                raise ResearchAnalyticsError("NVCE_ROI_MASK_SHAPE_MISMATCH")
            roi_bool = roi.astype(bool, copy=False) & valid_signal
            review_status = entry.get("roi_mask_review_status", "UNREVIEWED")
            review_digest = entry.get("roi_mask_adjudication_evidence_sha256")
            review_reference = entry.get("roi_mask_review_reference")
            adjudicated = (
                review_status == "ADJUDICATED"
                and _is_sha256(review_digest)
                and isinstance(review_reference, str)
                and bool(review_reference.strip())
            )
            if review_status not in {"UNREVIEWED", "ADJUDICATED"}:
                raise ResearchAnalyticsError("NVCE_ROI_MASK_REVIEW_STATUS_INVALID")
            if review_status == "ADJUDICATED" and not adjudicated:
                raise ResearchAnalyticsError("NVCE_ROI_MASK_ADJUDICATION_EVIDENCE_MISSING")
            roi_origin = "EXTERNAL_HASH_BOUND_BINARY_MASK"
            roi_review_required = not adjudicated
            roi_mask_adjudication_evidence_sha256 = review_digest if adjudicated else None
            roi_mask_review_reference = review_reference if adjudicated else None
            roi_area_fraction = float(roi_bool.sum() / max(int(valid_signal.sum()), 1))
            roi_touches_border = None
            roi_threshold = None
        else:
            try:
                candidate = generate_roi_candidate(
                    signal,
                    roi_foreground_polarity,
                    valid_mask=valid_signal,
                )
            except (TypeError, ValueError, FloatingPointError) as exc:
                raise ResearchAnalyticsError("NVCE_ROI_CANDIDATE_GENERATION_FAILED") from exc
            roi_bool = candidate.mask.astype(bool, copy=False) & valid_signal
            if not roi_bool.any():
                raise ResearchAnalyticsError("NVCE_ROI_CANDIDATE_EMPTY")
            roi_origin = "OTSU_LARGEST_COMPONENT_HEURISTIC_CANDIDATE"
            roi_review_required = True
            roi_mask_adjudication_evidence_sha256 = None
            roi_mask_review_reference = None
            roi_area_fraction = float(roi_bool.sum() / max(int(valid_signal.sum()), 1))
            roi_touches_border = bool(candidate.touches_image_border)
            roi_threshold = float(candidate.threshold)
        if not roi_bool.any():
            raise ResearchAnalyticsError("NVCE_ROI_EMPTY_AFTER_VALID_PIXEL_INTERSECTION")
        cluster_map = None
        cluster_path = entry.get("cluster_map_path")
        cluster_sha = entry.get("cluster_map_sha256")
        if cluster_path is not None or cluster_sha is not None:
            cluster_map = _load_bound_npy(root, cluster_path, cluster_sha)
            if cluster_map.ndim != 2 or cluster_map.shape != signal.shape:
                raise ResearchAnalyticsError("NVCE_CLUSTER_MAP_SHAPE_MISMATCH")
            if not np.issubdtype(cluster_map.dtype, np.integer):
                raise ResearchAnalyticsError("NVCE_CLUSTER_MAP_MUST_BE_INTEGER")
            unique = np.unique(cluster_map[roi_bool])
            if unique.size < 2 or not np.array_equal(unique, np.arange(unique[-1] + 1)):
                raise ResearchAnalyticsError("NVCE_CLUSTER_MAP_LABELS_INVALID")
            cluster_profiles.add(int(unique.size))
        else:
            cluster_profiles.add(0)

        try:
            extracted = extract_nvce_features(
                signal,
                roi_bool,
                cluster_map=cluster_map,
                grid=grid,
                histogram_bins=histogram_bins,
            )
            stability = evaluate_nvce_perturbation_stability(
                signal,
                roi_bool,
                cluster_map=cluster_map,
                noise_levels=tuple(float(value) for value in noise_levels),
                random_state=stability_seed,
            )
        except (TypeError, ValueError, FloatingPointError) as exc:
            raise ResearchAnalyticsError("NVCE_FEATURE_EXTRACTION_FAILED") from exc
        records.append(
            {
                "asset_id": entry["asset_id"],
                "source_split": entry["source_split"],
                "source_sha256": entry["signal_sha256"],
                "normalized_signal_transform": (
                    "MODALITY_LUT_RESCALE_PER_IMAGE_ROBUST_0.5_99.5_MONOCHROME_POLARITY"
                ),
                "photometric_interpretation": entry.get("photometric_interpretation"),
                "pixel_padding_excluded": entry.get("pixel_padding_value") is not None,
                "modality_lut_present": entry.get("modality_lut_present", False),
                "rescale_slope": entry.get("rescale_slope", 1.0),
                "rescale_intercept": entry.get("rescale_intercept", 0.0),
                "roi_origin": roi_origin,
                "roi_review_required": roi_review_required,
                "roi_area_fraction": roi_area_fraction,
                "roi_touches_image_border": roi_touches_border,
                "roi_threshold_normalized": roi_threshold,
                "roi_mask_sha256": roi_sha,
                "roi_mask_adjudication_evidence_sha256": roi_mask_adjudication_evidence_sha256,
                "roi_mask_review_reference": roi_mask_review_reference,
                "cluster_map_sha256": cluster_sha,
                "feature_schema_id": extracted["feature_schema_id"],
                "catalog_sha256": extracted["catalog_sha256"],
                "features": extracted["features"],
                "feature_semantics": extracted["feature_semantics"],
                "perturbation_stability": stability,
            }
        )

    if len(cluster_profiles) > 1:
        raise ResearchAnalyticsError("NVCE_CLUSTER_PROFILE_MIXED_WITHIN_CAMPAIGN")
    cluster_count = next(iter(cluster_profiles)) if cluster_profiles else 0
    catalog = catalog_payload(
        grid,
        histogram_bins,
        cluster_count if cluster_count >= 2 else None,
    )
    catalog_path = output / "nvce_feature_catalog.json"
    records_path = output / "nvce_features.jsonl"
    _write_json(catalog_path, catalog)
    records_bytes = b"".join(_canonical_bytes(record) + b"\n" for record in records)
    _write_atomic(records_path, records_bytes)
    run_manifest = {
        "schema_version": "1.0",
        "task_id": "nvce-feature-stability",
        "dataset_id": dataset_id,
        "dataset_version": manifest["dataset_version"],
        "manifest_sha256": manifest_sha,
        "source_manifest_sha256": manifest["source_manifest_sha256"],
        "split_manifest_sha256": split_sha,
        "protocol_sha256": protocol_sha256,
        "feature_schema_id": catalog["schema_id"],
        "catalog_sha256": catalog["catalog_sha256"],
        "processed_assets": len(records),
        "train_assets": sum(item["source_split"] == "TRAIN" for item in records),
        "validation_assets": sum(item["source_split"] == "VALIDATION" for item in records),
        "sealed_test_assets_not_accessed": test_count,
        "test_pixel_access": "NOT_ACCESSED",
        "evidence_type": "DETERMINISTIC_FEATURE_EXTRACTION_AND_SINGLE_IMAGE_PERTURBATION_ONLY",
        "roi_policy": {
            "source": "EXTERNAL_HASH_BOUND_MASK_OR_OTSU_LARGEST_COMPONENT_CANDIDATE",
            "foreground_polarity": roi_foreground_polarity,
            "candidate_masks_require_review": True,
        },
        "clinical_validation": False,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "artifacts": _artifact_inventory([catalog_path, records_path], output),
        "limitations": [
            "Single-image controlled perturbation sensitivity is not population repeatability or test-retest reliability.",
            "No nested patient-grouped cross-validation or external-domain feature stability claim is produced by this adapter.",
            "Otsu/largest-component ROI candidates are heuristic and are not validated anatomical masks; inspect the per-image review flags.",
            "Pixel Padding Value/Range Limit are converted through linear RescaleSlope/Intercept before exclusion; images with Modality LUT plus pixel padding fail closed because this adapter lacks an independently verified transformed padding mask.",
            "FCM cluster occupancy is an intensity-ranked unsupervised descriptor, not a tissue label.",
            "Physical-scale texture and scanner-domain harmonization remain separate validated tasks.",
            "TEST image arrays are not opened by this campaign.",
        ],
    }
    run_path = output / "run_manifest.json"
    _write_json(run_path, run_manifest)
    return {
        "status": "COMPLETED_EXPLORATORY_FEATURE_EXTRACTION",
        "task_id": "nvce-feature-stability",
        "processed_assets": len(records),
        "train_assets": run_manifest["train_assets"],
        "validation_assets": run_manifest["validation_assets"],
        "test_assets_not_accessed": test_count,
        "run_manifest_sha256": _sha256_file(run_path),
        "output_directory": str(output),
        "clinical_deployment": "BLOCKED",
    }


def run_mlle_measurement_campaign(
    *,
    data_root: str | Path,
    manifest_path: str | Path,
    split_manifest_path: str | Path,
    protocol_path: str | Path,
    protocol_sha256: str,
    output_dir: str | Path,
    repository_root: str | Path,
    dataset_id: str,
    min_area_px: int = 3,
    allow_validated_spacing: bool = False,
    geometry_evidence_sha256: str | None = None,
) -> dict[str, Any]:
    """Measure 2D mask or box geometry with explicit pixel/physical-unit status."""
    root = Path(data_root).expanduser().resolve(strict=True)
    repository = Path(repository_root).expanduser().resolve(strict=True)
    manifest_file = Path(manifest_path).expanduser().resolve(strict=True)
    split_file = Path(split_manifest_path).expanduser().resolve(strict=True)
    protocol_file = Path(protocol_path).expanduser().resolve(strict=True)
    _validate_frozen_task_protocol(
        protocol_file,
        protocol_sha256,
        "mlle-2d-measurement",
    )
    manifest, manifest_sha, split_sha = _validate_manifest(
        manifest_file,
        expected_dataset_id=dataset_id,
        expected_kind=_MLLE_KIND,
        split_path=split_file,
        repository_root=repository,
    )
    eligible, test_count = _eligible_entries(manifest)
    output = _prepare_output(
        Path(output_dir), data_root=root, repository_root=repository
    )
    if isinstance(min_area_px, bool) or not isinstance(min_area_px, int) or min_area_px < 1:
        raise ResearchAnalyticsError("MLLE_MIN_AREA_INVALID")

    records: list[dict[str, Any]] = []
    for entry in sorted(eligible, key=lambda item: item["asset_id"]):
        mask_path = entry.get("mask_path")
        box = entry.get("box_xyxy")
        if (mask_path is None) == (box is None):
            raise ResearchAnalyticsError("MLLE_ENTRY_REQUIRES_EXACTLY_ONE_GEOMETRY")
        pixel_spacing = entry.get("pixel_spacing_mm")
        spacing_requested = entry.get("pixel_spacing_validated") is True
        geometry_sha = entry.get("geometry_evidence_sha256")
        if spacing_requested and (
            not allow_validated_spacing
            or not _is_sha256(geometry_evidence_sha256)
            or geometry_sha != geometry_evidence_sha256
            or not isinstance(entry.get("geometry_ref"), str)
            or not entry["geometry_ref"].strip()
        ):
            raise ResearchAnalyticsError("MLLE_PHYSICAL_SPACING_EVIDENCE_NOT_ADMITTED")
        if pixel_spacing is not None:
            values = np.asarray(pixel_spacing, dtype=np.float64)
            if values.size != 2 or not np.isfinite(values).all() or np.any(values <= 0):
                raise ResearchAnalyticsError("MLLE_PIXEL_SPACING_INVALID")

        try:
            if mask_path is not None:
                mask = _load_bound_npy(
                    root, mask_path, entry.get("mask_sha256")
                )
                if mask.ndim != 2 or np.any((mask != 0) & (mask != 1)):
                    raise ResearchAnalyticsError("MLLE_MASK_MUST_BE_BINARY_2D")
                measured = measure_mask_2d(
                    mask.astype(bool, copy=False),
                    pixel_spacing_mm=pixel_spacing,
                    pixel_spacing_validated=spacing_requested,
                    measurement_source_type=entry.get(
                        "measurement_source_type",
                        "UNVERIFIED_MODEL_CANDIDATE_MASK",
                    ),
                    min_area_px=min_area_px,
                    geometry_ref=entry.get("geometry_ref"),
                )
            else:
                measured = measure_bounding_box_2d(
                    box,
                    image_shape=tuple(entry["image_shape"]) if entry.get("image_shape") is not None else None,
                    pixel_spacing_mm=pixel_spacing,
                    pixel_spacing_validated=spacing_requested,
                    geometry_ref=entry.get("geometry_ref"),
                )
        except (TypeError, ValueError, IndexError) as exc:
            if isinstance(exc, ResearchAnalyticsError):
                raise
            raise ResearchAnalyticsError("MLLE_MEASUREMENT_FAILED") from exc
        records.append(
            {
                "asset_id": entry["asset_id"],
                "source_split": entry["source_split"],
                "source_image_sha256": entry.get("source_image_sha256"),
                "measurement": measured,
                "geometry_evidence_sha256": geometry_sha if spacing_requested else None,
            }
        )

    records_path = output / "mlle_measurements.jsonl"
    records_bytes = b"".join(_canonical_bytes(record) + b"\n" for record in records)
    _write_atomic(records_path, records_bytes)
    run_manifest = {
        "schema_version": "1.0",
        "task_id": "mlle-2d-measurement",
        "dataset_id": dataset_id,
        "dataset_version": manifest["dataset_version"],
        "manifest_sha256": manifest_sha,
        "source_manifest_sha256": manifest["source_manifest_sha256"],
        "split_manifest_sha256": split_sha,
        "protocol_sha256": protocol_sha256,
        "processed_assets": len(records),
        "train_assets": sum(item["source_split"] == "TRAIN" for item in records),
        "validation_assets": sum(item["source_split"] == "VALIDATION" for item in records),
        "sealed_test_assets_not_accessed": test_count,
        "physical_units_emitted": any(
            item["measurement"].get("physical_units_valid") is True
            for item in records
        ),
        "test_pixel_access": "NOT_ACCESSED",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "artifacts": _artifact_inventory([records_path], output),
        "limitations": [
            "Measurements are two-dimensional projections and do not estimate 3D tumor volume.",
            "Bounding-box measurements are not lesion contour areas.",
            "Unverified model candidate masks remain candidate geometry, not reader-adjudicated ground truth.",
            "Physical units are emitted only when the operator evidence gate and per-entry geometry evidence both pass.",
            "TEST geometry artifacts are not opened by this campaign.",
        ],
    }
    run_path = output / "run_manifest.json"
    _write_json(run_path, run_manifest)
    return {
        "status": "COMPLETED_2D_MEASUREMENT",
        "task_id": "mlle-2d-measurement",
        "processed_assets": len(records),
        "train_assets": run_manifest["train_assets"],
        "validation_assets": run_manifest["validation_assets"],
        "test_assets_not_accessed": test_count,
        "physical_units_emitted": run_manifest["physical_units_emitted"],
        "run_manifest_sha256": _sha256_file(run_path),
        "output_directory": str(output),
        "clinical_deployment": "BLOCKED",
    }
