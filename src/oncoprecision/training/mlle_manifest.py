"""Build a privacy-preserving MLLE input manifest from canonical masks or boxes.

Preparation reads only annotation/source manifests and patient split JSON. It never
opens source DICOM, mask NPY arrays or TEST geometry. TRAIN/VALIDATION arrays are
verified by the MLLE campaign runner when it measures them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from oncoprecision.datasets.masks import (
    MaskDatasetError,
    load_mask_manifest,
    validate_mask_split,
)
from oncoprecision.datasets.spatial import (
    SpatialDatasetError,
    load_spatial_manifest,
    validate_detection_split,
)
from oncoprecision.training.analytics_manifest import (
    AnalyticsManifestError,
    _canonical_bytes,
    _is_sha256,
    _safe_relative_path,
)


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise MLLEManifestError("MLLE_SOURCE_FILE_READ_FAILED") from exc
    return digest.hexdigest()

_SPLITS = ("train", "validation", "test")
_PATIENT_PREFIX = "p_"


class MLLEManifestError(ValueError):
    """Reason-coded MLLE manifest preparation failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _read_json(path: Path, code: str) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise MLLEManifestError("MLLE_JSON_DUPLICATE_KEY")
            result[key] = value
        return result
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(
                MLLEManifestError("MLLE_JSON_NONFINITE_VALUE")
            ),
        )
    except MLLEManifestError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MLLEManifestError(code) from exc
    if not isinstance(value, dict):
        raise MLLEManifestError(code)
    return value


def _external_file(value: str | Path, repository: Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise MLLEManifestError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise MLLEManifestError(code + "_NOT_FOUND") from exc
    try:
        resolved.relative_to(repository)
    except ValueError:
        pass
    else:
        raise MLLEManifestError(code + "_MUST_BE_OUTSIDE_REPOSITORY")
    if not resolved.is_file():
        raise MLLEManifestError(code + "_NOT_REGULAR_FILE")
    return resolved


def _repository_root(value: str | Path) -> Path:
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except OSError as exc:
        raise MLLEManifestError("MLLE_REPOSITORY_ROOT_INVALID") from exc
    if not (root / "pyproject.toml").is_file():
        raise MLLEManifestError("MLLE_REPOSITORY_ROOT_INVALID")
    return root


def _patient_token(source_patient_hmac: str) -> str:
    if not _is_sha256(source_patient_hmac):
        raise MLLEManifestError("MLLE_SOURCE_PATIENT_HMAC_INVALID")
    token = _PATIENT_PREFIX + hashlib.sha256(
        source_patient_hmac.encode("ascii")
    ).hexdigest()[:32]
    return token


def _split_assignments(
    source_split: Mapping[str, Any],
    *,
    expected_dataset_id: str,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    splits = source_split.get("splits")
    if source_split.get("split_unit") != "PATIENT" or not isinstance(splits, dict) or set(splits) != set(_SPLITS):
        raise MLLEManifestError("MLLE_PATIENT_SPLIT_INVALID")
    patient_to_split: dict[str, str] = {}
    token_splits: dict[str, list[str]] = {name: [] for name in _SPLITS}
    seen_tokens: dict[str, str] = {}
    for split_name in _SPLITS:
        values = splits[split_name]
        if (
            not isinstance(values, list) or not values
            or any(not _is_sha256(value) for value in values)
            or len(values) != len(set(values))
        ):
            raise MLLEManifestError("MLLE_PATIENT_SPLIT_INVALID")
        for source_patient in values:
            if source_patient in patient_to_split:
                raise MLLEManifestError("MLLE_PATIENT_SPLIT_LEAKAGE")
            token = _patient_token(source_patient)
            previous = seen_tokens.get(token)
            if previous is not None and previous != source_patient:
                raise MLLEManifestError("MLLE_PATIENT_TOKEN_COLLISION")
            seen_tokens[token] = source_patient
            patient_to_split[source_patient] = split_name.upper()
            token_splits[split_name].append(token)
    for name in _SPLITS:
        token_splits[name].sort()
    return patient_to_split, token_splits


def _write_new_json(path: Path, value: Mapping[str, Any]) -> str:
    if path.exists() or path.is_symlink():
        raise MLLEManifestError("MLLE_OUTPUT_ALREADY_EXISTS")
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise MLLEManifestError("MLLE_OUTPUT_PARENT_INVALID")
    raw = (json.dumps(dict(value), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise MLLEManifestError("MLLE_OUTPUT_ALREADY_EXISTS") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def _base_manifest(
    *,
    dataset_id: str,
    dataset_version: str,
    source_manifest_sha256: str,
    split_manifest_sha256: str,
    entries: list[dict[str, Any]],
    manifest_id: str,
) -> dict[str, Any]:
    if not entries:
        raise MLLEManifestError("MLLE_NO_ELIGIBLE_GEOMETRY_ENTRIES")
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "manifest_id": manifest_id,
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "admission_status": "ACCEPTED",
        "analysis_kind": "MLLE_2D_MEASUREMENT",
        "source_manifest_sha256": source_manifest_sha256,
        "split_manifest_sha256": split_manifest_sha256,
        "entries": sorted(entries, key=lambda item: item["asset_id"]),
    }
    manifest["manifest_sha256"] = _sha256_bytes(_canonical_bytes(manifest))
    return manifest


def _build_tokenized_split(
    *,
    source_split: Mapping[str, Any],
    dataset_id: str,
    dataset_manifest_sha256: str,
    token_splits: Mapping[str, list[str]],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": dataset_id,
        "dataset_manifest_sha256": dataset_manifest_sha256,
        "split_unit": "PATIENT",
        "split_policy": "SOURCE_CANONICAL_PATIENT_SPLIT_TOKENIZED_FOR_ANALYTICS",
        "source_split_manifest_sha256": source_split.get("split_manifest_sha256"),
        "splits": {name: list(token_splits[name]) for name in _SPLITS},
        "label_fields_used_for_partitioning": [],
        "test_pixel_access": "NOT_ACCESSED",
    }
    payload["split_manifest_sha256"] = _sha256_bytes(_canonical_bytes(payload))
    return payload


def prepare_mlle_manifest_from_masks(
    *,
    mask_manifest_path: str | Path,
    mask_split_manifest_path: str | Path,
    output_manifest_path: str | Path,
    output_split_manifest_path: str | Path,
    repository_root: str | Path = ".",
) -> dict[str, Any]:
    """Prepare MLLE entries from reader-adjudicated lesion contour masks only."""
    repository = _repository_root(repository_root)
    mask_file = _external_file(mask_manifest_path, repository, "MLLE_MASK_MANIFEST")
    split_file = _external_file(mask_split_manifest_path, repository, "MLLE_MASK_SPLIT")
    manifest = load_mask_manifest(mask_file)
    source_split = _read_json(split_file, "MLLE_MASK_SPLIT_INVALID")
    errors = validate_mask_split(source_split, manifest)
    if errors:
        raise MLLEManifestError("MLLE_MASK_SPLIT_NOT_VALID:" + ";".join(errors))
    if manifest.get("target_task_id") != "lesion-segmentation":
        raise MLLEManifestError("MLLE_MASK_SOURCE_MUST_BE_LESION_SEGMENTATION")
    targets = manifest.get("targets", [])
    if len(targets) != 1 or targets[0].get("target_id") != "lesion_contours":
        raise MLLEManifestError("MLLE_MASK_TARGET_MUST_BE_LESION_CONTOURS")
    target = targets[0]
    if target.get("mask_protocol_status") not in {"FROZEN", "APPROVED"}:
        raise MLLEManifestError("MLLE_MASK_PROTOCOL_NOT_FROZEN")
    if len(target.get("class_map", {})) != 1 or set(target.get("class_map", {}).values()) != {1}:
        raise MLLEManifestError("MLLE_MASK_CLASS_MAP_MUST_BE_BINARY_0_1")
    patient_to_split, token_splits = _split_assignments(
        source_split, expected_dataset_id=manifest["dataset_id"]
    )
    entries: list[dict[str, Any]] = []
    seen_assets: set[str] = set()
    excluded: dict[str, int] = {"KNOWN_NEGATIVE": 0, "UNKNOWN": 0, "NOT_APPLICABLE": 0}
    for image in manifest["images"]:
        patient_source = image["patient_group_hmac_sha256"]
        split_name = patient_to_split.get(patient_source)
        if split_name is None:
            raise MLLEManifestError("MLLE_MASK_PATIENT_MISSING_FROM_SPLIT")
        annotation = next(
            item for item in image["target_annotations"]
            if item["target_id"] == "lesion_contours"
        )
        if annotation["annotation_state"] != "ANNOTATED":
            excluded[annotation["annotation_state"]] = excluded.get(annotation["annotation_state"], 0) + 1
            continue
        artifact = annotation["mask_artifact"]
        relative = artifact["relative_path"]
        if not _safe_relative_path(relative) or not _is_sha256(artifact.get("sha256")):
            raise MLLEManifestError("MLLE_MASK_ARTIFACT_REFERENCE_INVALID")
        asset_material = {
            "dataset_id": manifest["dataset_id"],
            "image_sha256": image["image_sha256"],
            "target_id": "lesion_contours",
            "mask_sha256": artifact["sha256"],
        }
        asset_id = _sha256_bytes(_canonical_bytes(asset_material))
        if asset_id in seen_assets:
            raise MLLEManifestError("MLLE_ASSET_ID_COLLISION")
        seen_assets.add(asset_id)
        entries.append({
            "asset_id": asset_id,
            "patient_internal_id": _patient_token(patient_source),
            "source_split": split_name,
            "mask_path": relative,
            "mask_sha256": artifact["sha256"],
            "image_shape": [image["height"], image["width"]],
            "measurement_source_type": "READER_ADJUDICATED_MASK:lesion_contours",
            "source_image_sha256": image["image_sha256"],
        })
    tokenized_split = _build_tokenized_split(
        source_split=source_split,
        dataset_id=manifest["dataset_id"],
        dataset_manifest_sha256=manifest["manifest_sha256"],
        token_splits=token_splits,
    )
    base = _base_manifest(
        dataset_id=manifest["dataset_id"],
        dataset_version=manifest["dataset_version"],
        source_manifest_sha256=manifest["manifest_sha256"],
        split_manifest_sha256=_sha256_bytes(_canonical_bytes(tokenized_split)),
        entries=entries,
        manifest_id="mlle-lesion-mask-" + manifest["manifest_sha256"][:16],
    )
    output_manifest = Path(output_manifest_path).expanduser().absolute()
    output_split = Path(output_split_manifest_path).expanduser().absolute()
    for path in (output_manifest, output_split):
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            raise MLLEManifestError("MLLE_OUTPUT_PATH_SYMLINK_REJECTED")
        try:
            path.relative_to(repository)
        except ValueError:
            pass
        else:
            raise MLLEManifestError("MLLE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
        if path.exists():
            raise MLLEManifestError("MLLE_OUTPUT_ALREADY_EXISTS")
    split_sha = _write_new_json(output_split, tokenized_split)
    try:
        base["split_manifest_sha256"] = split_sha
        base.pop("manifest_sha256", None)
        base["manifest_sha256"] = _sha256_bytes(_canonical_bytes(base))
        manifest_sha = _write_new_json(output_manifest, base)
    except Exception:
        output_split.unlink(missing_ok=True)
        raise
    return {
        "status": "MLLE_INPUT_MANIFEST_PREPARED",
        "source_kind": "READER_ADJUDICATED_LESION_MASK",
        "manifest_path": str(output_manifest),
        "manifest_sha256": manifest_sha,
        "split_manifest_path": str(output_split),
        "split_manifest_sha256": split_sha,
        "source_manifest_sha256": manifest["manifest_sha256"],
        "source_images": len(manifest["images"]),
        "measurement_entries": len(entries),
        "excluded_annotation_states": excluded,
        "train_entries": sum(item["source_split"] == "TRAIN" for item in entries),
        "validation_entries": sum(item["source_split"] == "VALIDATION" for item in entries),
        "test_entries_listed_without_pixel_io": sum(item["source_split"] == "TEST" for item in entries),
        "mask_arrays_opened": False,
        "source_dicom_opened": False,
        "test_pixel_access": "NOT_ACCESSED",
        "physical_units_enabled": False,
        "clinical_deployment": "BLOCKED",
    }


def prepare_mlle_manifest_from_boxes(
    *,
    spatial_manifest_path: str | Path,
    spatial_split_manifest_path: str | Path,
    output_manifest_path: str | Path,
    output_split_manifest_path: str | Path,
    repository_root: str | Path = ".",
) -> dict[str, Any]:
    """Prepare separate bounding-box geometry measurements from a spatial manifest."""
    repository = _repository_root(repository_root)
    source_file = _external_file(spatial_manifest_path, repository, "MLLE_SPATIAL_MANIFEST")
    split_file = _external_file(spatial_split_manifest_path, repository, "MLLE_SPATIAL_SPLIT")
    manifest = load_spatial_manifest(source_file)
    source_split = _read_json(split_file, "MLLE_SPATIAL_SPLIT_INVALID")
    errors = validate_detection_split(source_split, manifest)
    if errors:
        raise MLLEManifestError("MLLE_SPATIAL_SPLIT_NOT_VALID:" + ";".join(errors))
    patient_to_split, token_splits = _split_assignments(
        source_split, expected_dataset_id=manifest["dataset_id"]
    )
    entries: list[dict[str, Any]] = []
    seen_assets: set[str] = set()
    excluded_states: dict[str, int] = {"KNOWN_NEGATIVE": 0, "UNKNOWN": 0}
    category_by_id = {
        value: name for name, value in manifest["label_map"].items()
    }
    for image in manifest["images"]:
        patient_source = image["patient_group_hmac_sha256"]
        split_name = patient_to_split.get(patient_source)
        if split_name is None:
            raise MLLEManifestError("MLLE_SPATIAL_PATIENT_MISSING_FROM_SPLIT")
        if image["annotation_state"] != "POSITIVE":
            excluded_states[image["annotation_state"]] = excluded_states.get(image["annotation_state"], 0) + 1
            continue
        for box_index, box in enumerate(image["boxes"]):
            category = category_by_id[box["category_id"]]
            coordinates = [float(value) for value in box["bbox_xyxy"]]
            asset_material = {
                "dataset_id": manifest["dataset_id"],
                "image_sha256": image["image_sha256"],
                "box_index": box_index,
                "category": category,
                "bbox_xyxy": coordinates,
            }
            asset_id = _sha256_bytes(_canonical_bytes(asset_material))
            if asset_id in seen_assets:
                raise MLLEManifestError("MLLE_ASSET_ID_COLLISION")
            seen_assets.add(asset_id)
            entries.append({
                "asset_id": asset_id,
                "patient_internal_id": _patient_token(patient_source),
                "source_split": split_name,
                "box_xyxy": coordinates,
                "image_shape": [image["height"], image["width"]],
                "measurement_source_type": "READER_ADJUDICATED_BOX:" + category,
                "source_image_sha256": image["image_sha256"],
            })
    tokenized_split = _build_tokenized_split(
        source_split=source_split,
        dataset_id=manifest["dataset_id"],
        dataset_manifest_sha256=manifest["manifest_sha256"],
        token_splits=token_splits,
    )
    base = _base_manifest(
        dataset_id=manifest["dataset_id"],
        dataset_version=manifest["dataset_version"],
        source_manifest_sha256=manifest["manifest_sha256"],
        split_manifest_sha256=_sha256_bytes(_canonical_bytes(tokenized_split)),
        entries=entries,
        manifest_id="mlle-spatial-box-" + manifest["manifest_sha256"][:16],
    )
    output_manifest = Path(output_manifest_path).expanduser().absolute()
    output_split = Path(output_split_manifest_path).expanduser().absolute()
    for path in (output_manifest, output_split):
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            raise MLLEManifestError("MLLE_OUTPUT_PATH_SYMLINK_REJECTED")
        try:
            path.relative_to(repository)
        except ValueError:
            pass
        else:
            raise MLLEManifestError("MLLE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
        if path.exists():
            raise MLLEManifestError("MLLE_OUTPUT_ALREADY_EXISTS")
    split_sha = _write_new_json(output_split, tokenized_split)
    try:
        base["split_manifest_sha256"] = split_sha
        base.pop("manifest_sha256", None)
        base["manifest_sha256"] = _sha256_bytes(_canonical_bytes(base))
        manifest_sha = _write_new_json(output_manifest, base)
    except Exception:
        output_split.unlink(missing_ok=True)
        raise
    return {
        "status": "MLLE_INPUT_MANIFEST_PREPARED",
        "source_kind": "READER_ADJUDICATED_SPATIAL_BOX",
        "manifest_path": str(output_manifest),
        "manifest_sha256": manifest_sha,
        "split_manifest_path": str(output_split),
        "split_manifest_sha256": split_sha,
        "source_manifest_sha256": manifest["manifest_sha256"],
        "source_images": len(manifest["images"]),
        "measurement_entries": len(entries),
        "excluded_annotation_states": excluded_states,
        "train_entries": sum(item["source_split"] == "TRAIN" for item in entries),
        "validation_entries": sum(item["source_split"] == "VALIDATION" for item in entries),
        "test_entries_listed_without_pixel_io": sum(item["source_split"] == "TEST" for item in entries),
        "mask_arrays_opened": False,
        "source_dicom_opened": False,
        "test_pixel_access": "NOT_ACCESSED",
        "physical_units_enabled": False,
        "clinical_deployment": "BLOCKED",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare an MLLE 2D measurement manifest from adjudicated masks or spatial boxes."
    )
    parser.add_argument("--source-kind", choices=("lesion-mask", "spatial-box"), required=True)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--source-split", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    parser.add_argument("--output-split", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        function = (
            prepare_mlle_manifest_from_masks
            if args.source_kind == "lesion-mask"
            else prepare_mlle_manifest_from_boxes
        )
        report = function(
            mask_manifest_path=args.source_manifest,
            mask_split_manifest_path=args.source_split,
            output_manifest_path=args.output_manifest,
            output_split_manifest_path=args.output_split,
            repository_root=args.repository_root,
        ) if args.source_kind == "lesion-mask" else function(
            spatial_manifest_path=args.source_manifest,
            spatial_split_manifest_path=args.source_split,
            output_manifest_path=args.output_manifest,
            output_split_manifest_path=args.output_split,
            repository_root=args.repository_root,
        )
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
        return 0
    except (
        MLLEManifestError, MaskDatasetError, SpatialDatasetError,
        AnalyticsManifestError, OSError, ValueError, TypeError,
    ) as exc:
        reason = getattr(exc, "code", None)
        print(json.dumps({
            "schema_version": "1.0",
            "status": "BLOCKED",
            "reason_code": reason if isinstance(reason, str) else str(exc)[:120] or type(exc).__name__.upper(),
            "mask_arrays_opened": False,
            "source_dicom_opened": False,
            "test_pixel_access": "NOT_ACCESSED",
            "clinical_deployment": "BLOCKED",
        }, indent=2, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
