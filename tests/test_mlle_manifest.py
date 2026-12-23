from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema

from oncoprecision.training.mlle_manifest import (
    prepare_mlle_manifest_from_boxes,
    prepare_mlle_manifest_from_masks,
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_split(patient_ids: list[str]) -> dict:
    assert len(patient_ids) >= 3
    return {
        "schema_version": "1.0",
        "split_unit": "PATIENT",
        "splits": {
            "train": patient_ids[:-2],
            "validation": [patient_ids[-2]],
            "test": [patient_ids[-1]],
        },
    }


def _setup(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname='oncoprecision'\n", encoding="utf-8")
    schema_dir = repo / "docs" / "schemas"
    schema_dir.mkdir(parents=True)
    canonical_schema = (
        Path(__file__).resolve().parents[1]
        / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    )
    (schema_dir / canonical_schema.name).write_bytes(canonical_schema.read_bytes())
    external = tmp_path / "external"
    external.mkdir()
    source = external / "source-manifest.json"
    split = external / "source-split.json"
    source.write_text("{}", encoding="utf-8")
    return repo, source, split, external


def _validate_output(repository: Path, manifest_path: Path):
    schema = json.loads(
        (repository / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json").read_text(encoding="utf-8")
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(payload)
    unsigned = dict(payload)
    declared = unsigned.pop("manifest_sha256")
    actual = hashlib.sha256(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()
    assert declared == actual
    return payload


def test_prepare_mlle_manifest_from_reader_adjudicated_lesion_masks(
    tmp_path, monkeypatch
):
    import oncoprecision.training.mlle_manifest as module

    repo, source_path, split_path, external = _setup(tmp_path)
    patient_ids = [_sha(f"patient-{index}") for index in range(3)]
    source_split = _source_split(patient_ids)
    split_path.write_text(json.dumps(source_split), encoding="utf-8")

    source_manifest = {
        "manifest_sha256": _sha("mask-manifest"),
        "dataset_id": "dataset-test",
        "dataset_version": "1.0.0",
        "target_task_id": "lesion-segmentation",
        "targets": [{
            "target_id": "lesion_contours",
            "mask_protocol_status": "FROZEN",
            "class_map": {"lesion": 1},
        }],
        "images": [],
    }
    for index, patient in enumerate(patient_ids):
        source_manifest["images"].append({
            "image_sha256": _sha(f"source-image-{index}"),
            "patient_group_hmac_sha256": patient,
            "width": 32,
            "height": 24,
            "target_annotations": [{
                "target_id": "lesion_contours",
                "annotation_state": "ANNOTATED",
                "mask_artifact": {
                    "relative_path": f"masks/lesion-{index}.npy",
                    "sha256": _sha(f"mask-{index}"),
                    "adjudicated": True,
                    "reader_count": 2,
                    "adjudication_evidence_sha256": _sha(f"adjudication-{index}"),
                },
            }],
        })
    monkeypatch.setattr(module, "load_mask_manifest", lambda _path: source_manifest)
    monkeypatch.setattr(module, "validate_mask_split", lambda *_args: [])

    output_manifest = external / "mlle-mask-input.json"
    output_split = external / "mlle-mask-split.json"
    report = prepare_mlle_manifest_from_masks(
        mask_manifest_path=source_path,
        mask_split_manifest_path=split_path,
        output_manifest_path=output_manifest,
        output_split_manifest_path=output_split,
        repository_root=repo,
    )

    payload = _validate_output(repo, output_manifest)
    token_split = json.loads(output_split.read_text(encoding="utf-8"))
    assert report["status"] == "MLLE_INPUT_MANIFEST_PREPARED"
    assert report["mask_arrays_opened"] is False
    assert report["source_dicom_opened"] is False
    assert report["test_pixel_access"] == "NOT_ACCESSED"
    assert len(payload["entries"]) == 3
    assert payload["analysis_kind"] == "MLLE_2D_MEASUREMENT"
    assert {entry["measurement_source_type"] for entry in payload["entries"]} == {
        "READER_ADJUDICATED_MASK:lesion_contours"
    }
    assert all(entry["source_split"] in {"TRAIN", "VALIDATION", "TEST"} for entry in payload["entries"])
    assert all(entry["patient_internal_id"].startswith("p_") for entry in payload["entries"])
    assert payload["split_manifest_sha256"] == hashlib.sha256(output_split.read_bytes()).hexdigest()
    assert token_split["split_unit"] == "PATIENT"
    assert set(token_split["splits"]) == {"train", "validation", "test"}
    assert not any((external / entry["mask_path"]).exists() for entry in payload["entries"])


def test_prepare_mlle_manifest_from_spatial_boxes_keeps_box_semantics_separate(
    tmp_path, monkeypatch
):
    import oncoprecision.training.mlle_manifest as module

    repo, source_path, split_path, external = _setup(tmp_path)
    patient_ids = [_sha(f"box-patient-{index}") for index in range(3)]
    split_path.write_text(json.dumps(_source_split(patient_ids)), encoding="utf-8")
    source_manifest = {
        "manifest_sha256": _sha("spatial-manifest"),
        "dataset_id": "dataset-test",
        "dataset_version": "1.0.0",
        "label_map": {"lesion": 1},
        "images": [],
    }
    for index, patient in enumerate(patient_ids):
        source_manifest["images"].append({
            "image_sha256": _sha(f"box-source-image-{index}"),
            "patient_group_hmac_sha256": patient,
            "width": 100,
            "height": 80,
            "annotation_state": "POSITIVE",
            "boxes": [{
                "category_id": 1,
                "bbox_xyxy": [10.0, 12.0, 42.0, 58.0],
            }],
        })
    monkeypatch.setattr(module, "load_spatial_manifest", lambda _path: source_manifest)
    monkeypatch.setattr(module, "validate_detection_split", lambda *_args: [])

    output_manifest = external / "mlle-box-input.json"
    output_split = external / "mlle-box-split.json"
    report = prepare_mlle_manifest_from_boxes(
        spatial_manifest_path=source_path,
        spatial_split_manifest_path=split_path,
        output_manifest_path=output_manifest,
        output_split_manifest_path=output_split,
        repository_root=repo,
    )

    payload = _validate_output(repo, output_manifest)
    assert report["status"] == "MLLE_INPUT_MANIFEST_PREPARED"
    assert len(payload["entries"]) == 3
    assert all("mask_path" not in entry for entry in payload["entries"])
    assert all(entry["box_xyxy"] == [10.0, 12.0, 42.0, 58.0] for entry in payload["entries"])
    assert all(entry["image_shape"] == [80, 100] for entry in payload["entries"])
    assert all(entry["measurement_source_type"] == "READER_ADJUDICATED_BOX:lesion" for entry in payload["entries"])
    assert report["physical_units_enabled"] is False


def test_prepare_mlle_manifest_rejects_mixed_or_multiclass_lesion_mask_targets(
    tmp_path, monkeypatch
):
    import oncoprecision.training.mlle_manifest as module

    repo, source_path, split_path, external = _setup(tmp_path)
    patient_ids = [_sha(f"patient-{index}") for index in range(3)]
    split_path.write_text(json.dumps(_source_split(patient_ids)), encoding="utf-8")
    source_manifest = {
        "manifest_sha256": _sha("mask-manifest"),
        "dataset_id": "dataset-test",
        "dataset_version": "1.0.0",
        "target_task_id": "lesion-segmentation",
        "targets": [{
            "target_id": "lesion_contours",
            "mask_protocol_status": "FROZEN",
            "class_map": {"lesion": 1, "necrosis": 2},
        }],
        "images": [],
    }
    monkeypatch.setattr(module, "load_mask_manifest", lambda _path: source_manifest)
    monkeypatch.setattr(module, "validate_mask_split", lambda *_args: [])
    try:
        prepare_mlle_manifest_from_masks(
            mask_manifest_path=source_path,
            mask_split_manifest_path=split_path,
            output_manifest_path=external / "reject.json",
            output_split_manifest_path=external / "reject-split.json",
            repository_root=repo,
        )
    except module.MLLEManifestError as exc:
        assert str(exc) == "MLLE_MASK_CLASS_MAP_MUST_BE_BINARY_0_1"
    else:
        raise AssertionError("Multiclass masks must not silently enter binary MLLE.")
