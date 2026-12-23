from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema
import numpy as np
import pytest

from oncoprecision.training.analytics_manifest import (
    AnalyticsManifestError,
    prepare_nvce_manifest_from_aime,
)


def _canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _array_sha(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(tuple(int(x) for x in contiguous.shape)).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_canonical(value) + b"\n")


def _fixture(tmp_path: Path):
    root = tmp_path / "aime-artifacts"
    root.mkdir()
    repository = tmp_path / "repo"
    (repository / "docs" / "schemas").mkdir(parents=True)
    source_entries = []
    patient_ids = ["p_" + f"{i:032x}" for i in (1, 2, 3)]
    source_hashes = [_sha(f"dicom-{i}".encode()) for i in (1, 2, 3)]
    images = []
    pixel_records = []
    for index, split in enumerate(("train", "validation", "test")):
        source_hash = source_hashes[index]
        patient_id = patient_ids[index]
        source_entries.append({
            "image_sha256": source_hash,
            "patient_internal_id": patient_id,
            "density_index": index,
        })
        representation_id = f"modality:{index + 1:016x}"
        array = np.full((8, 10), 0.1 + index * 0.2, dtype=np.float32)
        if split != "test":
            relative = f"pixel_representations/{source_hash}.npy"
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            np.save(target, array, allow_pickle=False)
        else:
            relative = f"pixel_representations/test-{source_hash}.npy"
            assert not (root / relative).exists()
        pixel_hash = _array_sha(array)
        images.append({
            "source_file_sha256": source_hash,
            "patient_internal_id": patient_id,
            "dicom_metadata": {
                "photometric_interpretation": (
                    "MONOCHROME1" if index == 1 else "MONOCHROME2"
                ),
            },
            "representations": [{
                "name": "modality_values",
                "representation_id": representation_id,
                "pixel_sha256": pixel_hash,
                "artifact_relative_path": relative,
            }],
        })
        pixel_records.append({
            "source_file_sha256": source_hash,
            "representation_id": representation_id,
            "name": "modality_values",
            "pixel_sha256": pixel_hash,
            "artifact_relative_path": relative,
        })

    source_manifest = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "source_version": "1.0.0",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "intake_manifest_sha256": _sha(b"intake-manifest"),
        "entries": source_entries,
    }
    source_manifest["manifest_sha256"] = _sha(_canonical(source_manifest))
    source_path = tmp_path / "source-dataset-manifest.json"
    _write(source_path, source_manifest)

    split = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "dataset_manifest_sha256": source_manifest["manifest_sha256"],
        "split_unit": "PATIENT",
        "splits": {
            "train": [patient_ids[0]],
            "validation": [patient_ids[1]],
            "test": [patient_ids[2]],
        },
    }
    split["split_manifest_sha256"] = _sha(_canonical(split))
    split_path = tmp_path / "patient-split.json"
    _write(split_path, split)

    aime = {
        "manifest": {"manifest_sha256": source_manifest["intake_manifest_sha256"]},
        "intake_report": {
            "dataset_id": "mammo-mx-17740027",
            "admission_status": "ACCEPTED",
            "research_use_gate": "PASS",
            "source_manifest_sha256": source_manifest["intake_manifest_sha256"],
        },
        "images": images,
    }
    aime_path = tmp_path / "aime-output.json"
    _write(aime_path, aime)

    pixel_manifest_path = tmp_path / "pixel-artifact-manifest.json"
    _write(pixel_manifest_path, {
        "schema_version": "1.0",
        "artifacts": pixel_records,
    })
    schema_path = repository / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    return {
        "root": root,
        "repository": repository,
        "source": source_path,
        "split": split_path,
        "aime": aime_path,
        "pixel_manifest": pixel_manifest_path,
        "schema": schema_path,
        "patient_ids": patient_ids,
    }


def test_prepare_manifest_joins_aime_patient_split_and_modality_hashes_without_pixel_io(tmp_path):
    f = _fixture(tmp_path)
    result = prepare_nvce_manifest_from_aime(
        dataset_manifest_path=f["source"],
        split_manifest_path=f["split"],
        aime_output_path=f["aime"],
        pixel_artifact_manifest_path=f["pixel_manifest"],
        data_root=f["root"],
        output_path=tmp_path / "nvce-input-manifest.json",
        repository_root=f["repository"],
    )
    manifest = json.loads((tmp_path / "nvce-input-manifest.json").read_text())
    schema = json.loads(Path(
        Path(__file__).resolve().parents[1]
        / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    ).read_text())
    jsonschema.Draft202012Validator(schema).validate(manifest)
    assert result["status"] == "NVCE_INPUT_MANIFEST_PREPARED"
    assert result["arrays_copied"] is False
    assert result["test_pixel_access"] == "NOT_ACCESSED"
    assert result["train_assets"] == 1
    assert result["validation_assets"] == 1
    assert result["test_assets_listed_without_pixel_io"] == 1
    test_entry = next(item for item in manifest["entries"] if item["source_split"] == "TEST")
    assert test_entry["signal_hash_kind"] == "NUMPY_ARRAY_CONTENT_SHA256"
    assert not (f["root"] / test_entry["signal_path"]).exists()
    assert all(item["photometric_interpretation"] in {"MONOCHROME1", "MONOCHROME2"} for item in manifest["entries"])


def test_prepare_manifest_rejects_patient_linkage_disagreement(tmp_path):
    f = _fixture(tmp_path)
    aime = json.loads(f["aime"].read_text())
    aime["images"][0]["patient_internal_id"] = "p_" + "f" * 32
    _write(f["aime"], aime)
    with pytest.raises(AnalyticsManifestError, match="AIME_IMAGE_DOES_NOT_MATCH_SOURCE_DATASET"):
        prepare_nvce_manifest_from_aime(
            dataset_manifest_path=f["source"],
            split_manifest_path=f["split"],
            aime_output_path=f["aime"],
            pixel_artifact_manifest_path=f["pixel_manifest"],
            data_root=f["root"],
            output_path=tmp_path / "invalid.json",
            repository_root=f["repository"],
        )


def test_prepare_manifest_rejects_split_changed_after_freeze(tmp_path):
    f = _fixture(tmp_path)
    split = json.loads(f["split"].read_text())
    split["splits"]["validation"] = [f["patient_ids"][0]]
    _write(f["split"], split)
    with pytest.raises(AnalyticsManifestError, match="PATIENT_SPLIT_MANIFEST_SHA256_MISMATCH"):
        prepare_nvce_manifest_from_aime(
            dataset_manifest_path=f["source"],
            split_manifest_path=f["split"],
            aime_output_path=f["aime"],
            pixel_artifact_manifest_path=f["pixel_manifest"],
            data_root=f["root"],
            output_path=tmp_path / "invalid.json",
            repository_root=f["repository"],
        )


def test_prepare_manifest_rejects_artifact_path_traversal(tmp_path):
    f = _fixture(tmp_path)
    pixels = json.loads(f["pixel_manifest"].read_text())
    pixels["artifacts"][0]["artifact_relative_path"] = "../outside.npy"
    _write(f["pixel_manifest"], pixels)
    with pytest.raises(AnalyticsManifestError, match="AIME_PIXEL_ARTIFACT_PATH_INVALID"):
        prepare_nvce_manifest_from_aime(
            dataset_manifest_path=f["source"],
            split_manifest_path=f["split"],
            aime_output_path=f["aime"],
            pixel_artifact_manifest_path=f["pixel_manifest"],
            data_root=f["root"],
            output_path=tmp_path / "invalid.json",
            repository_root=f["repository"],
        )


def test_prepare_manifest_rejects_incomplete_aime_source_coverage(tmp_path):
    f = _fixture(tmp_path)
    aime = json.loads(f["aime"].read_text())
    missing_source = aime["images"].pop()
    _write(f["aime"], aime)
    pixel_manifest = json.loads(f["pixel_manifest"].read_text())
    pixel_manifest["artifacts"] = [
        item for item in pixel_manifest["artifacts"]
        if item["source_file_sha256"] != missing_source["source_file_sha256"]
    ]
    _write(f["pixel_manifest"], pixel_manifest)
    with pytest.raises(
        AnalyticsManifestError,
        match="NVCE_AIME_SOURCE_COHORT_COVERAGE_INCOMPLETE",
    ):
        prepare_nvce_manifest_from_aime(
            dataset_manifest_path=f["source"],
            split_manifest_path=f["split"],
            aime_output_path=f["aime"],
            pixel_artifact_manifest_path=f["pixel_manifest"],
            data_root=f["root"],
            output_path=tmp_path / "incomplete-nvce-input.json",
            repository_root=f["repository"],
        )
    assert not (tmp_path / "incomplete-nvce-input.json").exists()
