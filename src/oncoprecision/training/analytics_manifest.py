"""Prepare a hash-bound NVCE manifest from canonical Mammo-MX and AIME outputs.

This adapter joins image-source hashes, AIME modality representations and frozen
patient splits. It reads metadata JSON only; it deliberately does not open any NPY
array, including TEST arrays. The downstream NVCE runner opens TRAIN/VALIDATION
arrays only and verifies each array-content digest before extraction.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Mapping

_SHA256_HEX = frozenset("0123456789abcdef")
_SPLITS = ("train", "validation", "test")


class AnalyticsManifestError(ValueError):
    """Raised when AIME, source dataset, pixel artifact and split records disagree."""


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
        raise AnalyticsManifestError("ANALYTICS_MANIFEST_JSON_INVALID") from exc


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise AnalyticsManifestError("ANALYTICS_MANIFEST_FILE_UNREADABLE") from exc
    return digest.hexdigest()


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in _SHA256_HEX for character in value)
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise AnalyticsManifestError("ANALYTICS_MANIFEST_DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_json(path: Path, reason: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                AnalyticsManifestError("ANALYTICS_MANIFEST_NONFINITE_JSON")
            ),
        )
    except AnalyticsManifestError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AnalyticsManifestError(reason) from exc
    if not isinstance(value, dict):
        raise AnalyticsManifestError(reason)
    return value


def _validate_canonical_manifest(payload: Mapping[str, Any], digest_field: str, reason: str) -> str:
    unsigned = dict(payload)
    declared = unsigned.pop(digest_field, None)
    if not _is_sha256(declared) or _canonical_sha256(unsigned) != declared:
        raise AnalyticsManifestError(reason)
    return declared


def _safe_relative_path(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or "\x00" in value
        or ":" in value.split("/", 1)[0]
    ):
        raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_PATH_INVALID")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_PATH_INVALID")
    return relative.as_posix()


def _validate_external_paths(data_root: Path, repository_root: Path, output_path: Path) -> tuple[Path, Path]:
    root_candidate = data_root.expanduser()
    if root_candidate.is_symlink() or any(parent.is_symlink() for parent in root_candidate.absolute().parents):
        raise AnalyticsManifestError("AIME_DATA_ROOT_SYMLINK_REJECTED")
    root = root_candidate.resolve(strict=True)
    if not root.is_dir():
        raise AnalyticsManifestError("AIME_DATA_ROOT_INVALID")
    repository = repository_root.expanduser().resolve(strict=True)
    output_candidate = output_path.expanduser().absolute()
    if output_candidate.is_symlink() or any(parent.is_symlink() for parent in output_candidate.parents):
        raise AnalyticsManifestError("NVCE_MANIFEST_OUTPUT_SYMLINK_REJECTED")
    try:
        output_candidate.resolve(strict=False).relative_to(repository)
    except ValueError:
        pass
    else:
        raise AnalyticsManifestError("NVCE_MANIFEST_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    if output_candidate.exists():
        raise AnalyticsManifestError("NVCE_MANIFEST_OUTPUT_ALREADY_EXISTS")
    return root, output_candidate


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


def prepare_nvce_manifest_from_aime(
    *,
    dataset_manifest_path: str | Path,
    split_manifest_path: str | Path,
    aime_output_path: str | Path,
    pixel_artifact_manifest_path: str | Path,
    data_root: str | Path,
    output_path: str | Path,
    repository_root: str | Path,
    representation_name: str = "modality_values",
) -> dict[str, Any]:
    """Join existing AIME modality artifacts to the accepted patient split.

    No source DICOM is fetched. No NPY file is read here. TRAIN/VALIDATION
    integrity is checked later by the NVCE runner; TEST paths are never opened.
    """
    root, output = _validate_external_paths(
        Path(data_root),
        Path(repository_root),
        Path(output_path),
    )
    dataset_file = Path(dataset_manifest_path).expanduser().resolve(strict=True)
    split_file = Path(split_manifest_path).expanduser().resolve(strict=True)
    aime_file = Path(aime_output_path).expanduser().resolve(strict=True)
    pixels_file = Path(pixel_artifact_manifest_path).expanduser().resolve(strict=True)

    dataset = _read_json(dataset_file, "SOURCE_DATASET_MANIFEST_INVALID")
    dataset_sha = _validate_canonical_manifest(
        dataset,
        "manifest_sha256",
        "SOURCE_DATASET_MANIFEST_SHA256_MISMATCH",
    )
    if dataset.get("admission_status") != "ACCEPTED" or dataset.get("full_cohort_archive_coverage") is not True:
        raise AnalyticsManifestError("SOURCE_DATASET_NOT_ADMITTED_FOR_PATIENT_SPLITS")
    dataset_id = dataset.get("dataset_id")
    dataset_version = dataset.get("source_version")
    source_entries = dataset.get("entries")
    if (
        not isinstance(dataset_id, str)
        or not dataset_id.strip()
        or not isinstance(dataset_version, str)
        or not dataset_version.strip()
        or not isinstance(source_entries, list)
        or not source_entries
    ):
        raise AnalyticsManifestError("SOURCE_DATASET_MANIFEST_FIELDS_INVALID")

    source_by_hash: dict[str, dict[str, Any]] = {}
    for item in source_entries:
        if not isinstance(item, dict):
            raise AnalyticsManifestError("SOURCE_DATASET_ENTRY_INVALID")
        source_hash = item.get("image_sha256")
        patient_id = item.get("patient_internal_id")
        if (
            not _is_sha256(source_hash)
            or source_hash in source_by_hash
            or not isinstance(patient_id, str)
            or len(patient_id) != 34
            or not patient_id.startswith("p_")
            or any(character not in _SHA256_HEX for character in patient_id[2:])
        ):
            raise AnalyticsManifestError("SOURCE_DATASET_IMAGE_OR_PATIENT_ID_INVALID")
        source_by_hash[source_hash] = item

    split = _read_json(split_file, "PATIENT_SPLIT_MANIFEST_INVALID")
    split_sha = _validate_canonical_manifest(
        split,
        "split_manifest_sha256",
        "PATIENT_SPLIT_MANIFEST_SHA256_MISMATCH",
    )
    if (
        split.get("dataset_id") != dataset_id
        or split.get("dataset_manifest_sha256") != dataset_sha
        or split.get("split_unit") != "PATIENT"
    ):
        raise AnalyticsManifestError("PATIENT_SPLIT_SOURCE_BINDING_MISMATCH")
    split_groups = split.get("splits")
    if not isinstance(split_groups, dict) or set(split_groups) != set(_SPLITS):
        raise AnalyticsManifestError("PATIENT_SPLIT_GROUPS_INVALID")
    patient_to_split: dict[str, str] = {}
    for split_name in _SPLITS:
        patients = split_groups[split_name]
        if (
            not isinstance(patients, list)
            or not patients
            or any(not isinstance(patient, str) or not patient for patient in patients)
            or len(patients) != len(set(patients))
        ):
            raise AnalyticsManifestError("PATIENT_SPLIT_GROUPS_INVALID")
        for patient in patients:
            if patient in patient_to_split:
                raise AnalyticsManifestError("PATIENT_SPLIT_LEAKAGE")
            patient_to_split[patient] = split_name.upper()
    source_patient_ids = {item["patient_internal_id"] for item in source_entries}
    if set(patient_to_split) - source_patient_ids:
        raise AnalyticsManifestError("PATIENT_SPLIT_REFERENCES_UNKNOWN_SOURCE_PATIENT")
    if source_patient_ids - set(patient_to_split):
        raise AnalyticsManifestError("SOURCE_PATIENT_MISSING_FROM_FROZEN_SPLIT")

    aime = _read_json(aime_file, "AIME_RESEARCH_OUTPUT_INVALID")
    intake_report = aime.get("intake_report")
    aime_manifest = aime.get("manifest")
    images = aime.get("images")
    if (
        not isinstance(intake_report, dict)
        or not isinstance(aime_manifest, dict)
        or not isinstance(images, list)
        or intake_report.get("dataset_id") != dataset_id
        or intake_report.get("admission_status") != "ACCEPTED"
        or intake_report.get("research_use_gate") != "PASS"
        or intake_report.get("source_manifest_sha256") != dataset.get("intake_manifest_sha256")
        or aime_manifest.get("manifest_sha256") != dataset.get("intake_manifest_sha256")
    ):
        raise AnalyticsManifestError("AIME_OUTPUT_SOURCE_MANIFEST_MISMATCH")

    pixel_manifest = _read_json(pixels_file, "AIME_PIXEL_ARTIFACT_MANIFEST_INVALID")
    pixel_records = pixel_manifest.get("artifacts")
    if pixel_manifest.get("schema_version") != "1.0" or not isinstance(pixel_records, list):
        raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_MANIFEST_INVALID")
    pixel_by_source_representation: dict[tuple[str, str], dict[str, Any]] = {}
    for artifact in pixel_records:
        if not isinstance(artifact, dict):
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_RECORD_INVALID")
        source_hash = artifact.get("source_file_sha256")
        representation_id = artifact.get("representation_id")
        pixel_hash = artifact.get("pixel_sha256")
        artifact_path = _safe_relative_path(artifact.get("artifact_relative_path"))
        if (
            not _is_sha256(source_hash)
            or not isinstance(representation_id, str)
            or not representation_id
            or not _is_sha256(pixel_hash)
        ):
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_RECORD_INVALID")
        key = (source_hash, representation_id)
        if key in pixel_by_source_representation:
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_DUPLICATE_REPRESENTATION")
        pixel_by_source_representation[key] = {
            **artifact,
            "artifact_relative_path": artifact_path,
        }

    entries: list[dict[str, Any]] = []
    seen_assets: set[str] = set()
    represented_sources: set[str] = set()
    for image in images:
        if not isinstance(image, dict):
            raise AnalyticsManifestError("AIME_IMAGE_RECORD_INVALID")
        source_hash = image.get("source_file_sha256")
        patient_id = image.get("patient_internal_id")
        if not _is_sha256(source_hash) or not isinstance(patient_id, str):
            raise AnalyticsManifestError("AIME_IMAGE_SOURCE_BINDING_INVALID")
        source_entry = source_by_hash.get(source_hash)
        if source_entry is None or source_entry.get("patient_internal_id") != patient_id:
            raise AnalyticsManifestError("AIME_IMAGE_DOES_NOT_MATCH_SOURCE_DATASET")
        split_name = patient_to_split.get(patient_id)
        if split_name is None:
            raise AnalyticsManifestError("AIME_PATIENT_NOT_IN_FROZEN_SPLIT")

        dicom_metadata = image.get("dicom_metadata")
        if not isinstance(dicom_metadata, dict):
            raise AnalyticsManifestError("AIME_DICOM_METADATA_MISSING")
        photometric = dicom_metadata.get("photometric_interpretation")
        if photometric not in {"MONOCHROME1", "MONOCHROME2"}:
            raise AnalyticsManifestError("AIME_PHOTOMETRIC_INTERPRETATION_UNSUPPORTED")
        representations = image.get("representations")
        if not isinstance(representations, list):
            raise AnalyticsManifestError("AIME_PIXEL_REPRESENTATIONS_MISSING")
        matching = [
            item for item in representations
            if isinstance(item, dict) and item.get("name") == representation_name
        ]
        if len(matching) != 1:
            raise AnalyticsManifestError("AIME_MODALITY_REPRESENTATION_NOT_UNIQUE")
        representation = matching[0]
        representation_id = representation.get("representation_id")
        pixel_hash = representation.get("pixel_sha256")
        path_value = _safe_relative_path(representation.get("artifact_relative_path"))
        if not isinstance(representation_id, str) or not _is_sha256(pixel_hash):
            raise AnalyticsManifestError("AIME_MODALITY_REPRESENTATION_INVALID")
        artifact = pixel_by_source_representation.get((source_hash, representation_id))
        if (
            artifact is None
            or artifact.get("name") != representation_name
            or artifact.get("pixel_sha256") != pixel_hash
            or artifact.get("artifact_relative_path") != path_value
        ):
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_BINDING_MISMATCH")

        # Validate path containment and symlinks without stat/open/read. This is
        # crucial for TEST: merely preparing the manifest must not touch its pixels.
        candidate = root.joinpath(*PurePosixPath(path_value).parts)
        if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_SYMLINK_REJECTED")
        try:
            candidate.resolve(strict=False).relative_to(root)
        except ValueError as exc:
            raise AnalyticsManifestError("AIME_PIXEL_ARTIFACT_OUTSIDE_DATA_ROOT") from exc

        asset_material = f"{dataset_id}\x00{source_hash}\x00{representation_id}".encode("utf-8")
        asset_id = hashlib.sha256(asset_material).hexdigest()
        if asset_id in seen_assets:
            raise AnalyticsManifestError("NVCE_ASSET_ID_COLLISION")
        seen_assets.add(asset_id)
        entry = {
            "asset_id": asset_id,
            "patient_internal_id": patient_id,
            "source_split": split_name,
            "signal_path": path_value,
            "signal_sha256": pixel_hash,
            "signal_hash_kind": "NUMPY_ARRAY_CONTENT_SHA256",
            "photometric_interpretation": photometric,
        }
        for source_key, target_key in (
            ("pixel_padding_value", "pixel_padding_value"),
            ("pixel_padding_range_limit", "pixel_padding_range_limit"),
            ("rescale_slope", "rescale_slope"),
            ("rescale_intercept", "rescale_intercept"),
        ):
            value = dicom_metadata.get(source_key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                entry[target_key] = value
        modality_lut_present = dicom_metadata.get("modality_lut_present", False)
        if not isinstance(modality_lut_present, bool):
            raise AnalyticsManifestError("AIME_MODALITY_LUT_METADATA_INVALID")
        entry["modality_lut_present"] = modality_lut_present
        entries.append(entry)
        represented_sources.add(source_hash)

    if not entries:
        raise AnalyticsManifestError("AIME_HAS_NO_MODALITY_IMAGES_FOR_NVCE")
    entries.sort(key=lambda item: item["asset_id"])
    excluded_without_aime = len(set(source_by_hash) - represented_sources)
    if excluded_without_aime:
        raise AnalyticsManifestError("NVCE_AIME_SOURCE_COHORT_COVERAGE_INCOMPLETE")

    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "manifest_id": "mammo-mx-nvce-aime-modality-v1",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "admission_status": "ACCEPTED",
        "analysis_kind": "NVCE_FEATURE_EXTRACTION",
        "source_manifest_sha256": dataset_sha,
        "split_manifest_sha256": _sha256_file(split_file),
        "entries": entries,
    }
    manifest["manifest_sha256"] = _canonical_sha256(manifest)
    _write_atomic(output, _canonical_bytes(manifest) + b"\n")
    return {
        "status": "NVCE_INPUT_MANIFEST_PREPARED",
        "manifest_path": str(output),
        "manifest_sha256": manifest["manifest_sha256"],
        "source_dataset_images": len(source_entries),
        "aime_images_included": len(entries),
        "source_images_without_aime_representation": excluded_without_aime,
        "train_assets": sum(item["source_split"] == "TRAIN" for item in entries),
        "validation_assets": sum(item["source_split"] == "VALIDATION" for item in entries),
        "test_assets_listed_without_pixel_io": sum(item["source_split"] == "TEST" for item in entries),
        "test_pixel_access": "NOT_ACCESSED",
        "arrays_copied": False,
        "clinical_deployment": "BLOCKED",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare a hash-bound NVCE manifest from existing AIME modality artifacts."
    )
    parser.add_argument("--dataset-manifest", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--aime-output", type=Path, required=True)
    parser.add_argument("--pixel-artifact-manifest", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--representation-name", default="modality_values")
    args = parser.parse_args(argv)
    try:
        report = prepare_nvce_manifest_from_aime(
            dataset_manifest_path=args.dataset_manifest,
            split_manifest_path=args.split_manifest,
            aime_output_path=args.aime_output,
            pixel_artifact_manifest_path=args.pixel_artifact_manifest,
            data_root=args.data_root,
            output_path=args.output,
            repository_root=args.repository_root,
            representation_name=args.representation_name,
        )
    except (AnalyticsManifestError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc) if str(exc).isupper() else type(exc).__name__.upper(),
            "clinical_deployment": "BLOCKED",
            "test_pixel_access": "NOT_ACCESSED",
        }, indent=2))
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
