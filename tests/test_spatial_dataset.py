from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from oncoprecision.datasets.spatial import (
    SpatialDatasetError,
    canonical_sha256,
    create_patient_grouped_detection_splits,
    load_spatial_manifest,
    validate_detection_split,
    validate_spatial_image_file,
    validate_spatial_manifest_dict,
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _manifest(patient_count: int = 20) -> dict[str, object]:
    images = []
    for patient_index in range(patient_count):
        patient = _sha(f"patient-{patient_index}")
        for view_index, state in enumerate(("POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN")):
            image_uid = _sha(f"image-{patient_index}-{view_index}")
            image = {
                "image_uid": image_uid,
                "patient_group_hmac_sha256": patient,
                "relative_path": f"images/{image_uid}.dcm",
                "image_sha256": _sha(f"file-{patient_index}-{view_index}"),
                "pixel_sha256": _sha(f"pixels-{patient_index}-{view_index}"),
                "width": 100,
                "height": 80,
                "annotation_state": state,
                "boxes": (
                    [{
                        "category_id": 1,
                        "bbox_xyxy": [10.5, 12.0, 30.0, 40.0],
                        "annotation_type": "READER_ADJUDICATED_BOX",
                        "annotation_source": "reader-consensus-v1",
                        "reader_count": 2,
                    }]
                    if state == "POSITIVE"
                    else []
                ),
                "negative_evidence": (
                    {
                        "evidence_type": "EXPLICIT_SOURCE_NEGATIVE",
                        "evidence_sha256": _sha(f"negative-{patient_index}"),
                        "policy_id": "known-negative-v1",
                    }
                    if state == "KNOWN_NEGATIVE"
                    else None
                ),
            }
            images.append(image)
    manifest = {
        "schema_version": "1.0",
        "dataset_id": "synthetic-detection-v1",
        "dataset_version": "1.0.0",
        "source_domain": "SYNTHETIC_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": _sha("aime-record"),
        "rights_evidence_sha256": _sha("rights-evidence"),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": _sha("patient-linkage-evidence"),
        "coordinate_system": "SOURCE_PIXEL_XYXY",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": _sha("coordinate-evidence"),
        "negative_policy_verified": True,
        "negative_policy_evidence_sha256": _sha("negative-policy-evidence"),
        "source_manifest_sha256": _sha("source-manifest"),
        "annotation_manifest_sha256": _sha("annotation-manifest"),
        "label_map": {"Mass": 1},
        "images": images,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    return manifest


def test_spatial_manifest_accepts_only_explicit_positive_negative_and_unknown_states():
    manifest = _manifest()
    assert validate_spatial_manifest_dict(manifest) == []

def test_spatial_manifest_allows_unknown_reader_count_without_inventing_one():
    manifest = _manifest()
    manifest["images"][0]["boxes"][0]["reader_count"] = None
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    assert validate_spatial_manifest_dict(manifest) == []


def test_spatial_manifest_rejects_unknown_image_converted_to_negative():
    manifest = _manifest()
    item = manifest["images"][2]
    item["annotation_state"] = "KNOWN_NEGATIVE"
    item["negative_evidence"] = None
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_spatial_manifest_dict(manifest)
    assert any("KNOWN_NEGATIVE_EVIDENCE_INVALID" in error for error in errors)


def test_spatial_manifest_rejects_study_level_identity_and_unverified_coordinates():
    manifest = _manifest()
    manifest["patient_identity_status"] = "STUDY_ONLY"
    manifest["coordinate_semantics_verified"] = False
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_spatial_manifest_dict(manifest)
    assert "VERIFIED_PATIENT_IDENTITY_REQUIRED" in errors
    assert "COORDINATE_SEMANTICS_NOT_VERIFIED" in errors


@pytest.mark.parametrize(
    "bbox",
    [
        [0, 0, 0, 1],
        [-1, 0, 10, 10],
        [0, 0, 101, 10],
        [0, 0, 10],
    ],
)
def test_spatial_manifest_rejects_invalid_or_out_of_bounds_boxes(bbox):
    manifest = _manifest()
    manifest["images"][0]["boxes"][0]["bbox_xyxy"] = bbox
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_spatial_manifest_dict(manifest)
    assert any("BOX_COORDINATES_INVALID" in error or "BOX_OUT_OF_IMAGE_BOUNDS" in error for error in errors)


@pytest.mark.parametrize("relative_path", ["../escape.dcm", "/absolute.dcm", "C:/absolute.dcm", "images/../../escape.dcm"])
def test_spatial_manifest_rejects_unsafe_image_paths(relative_path):
    manifest = _manifest()
    manifest["images"][0]["relative_path"] = relative_path
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_spatial_manifest_dict(manifest)
    assert any("RELATIVE_PATH_UNSAFE" in error for error in errors)


def test_spatial_manifest_rejects_duplicate_image_content():
    manifest = _manifest()
    manifest["images"][1]["image_sha256"] = manifest["images"][0]["image_sha256"]
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_spatial_manifest_dict(manifest)
    assert any("DUPLICATE_IMAGE_CONTENT" in error for error in errors)


def test_patient_split_is_deterministic_disjoint_and_label_blind():
    manifest = _manifest()
    first = create_patient_grouped_detection_splits(manifest, seed=42)
    second = create_patient_grouped_detection_splits(manifest, seed=42)
    assert first == second
    assert first["split_unit"] == "PATIENT"
    assert first["label_fields_used_for_partitioning"] == []
    assert first["unknown_images_excluded_from_loss_and_metrics"] == 20
    assert validate_detection_split(first, manifest) == []
    train = set(first["splits"]["train"])
    validation = set(first["splits"]["validation"])
    test = set(first["splits"]["test"])
    assert not train & validation
    assert not train & test
    assert not validation & test


def test_patient_split_rejects_incomplete_reference_coverage_or_low_patient_count():
    manifest = _manifest(patient_count=2)
    with pytest.raises(SpatialDatasetError, match="INSUFFICIENT_VERIFIED_PATIENTS"):
        create_patient_grouped_detection_splits(manifest, minimum_patients=20)


def test_split_validator_rejects_patient_overlap():
    manifest = _manifest()
    split = create_patient_grouped_detection_splits(manifest, seed=3)
    mutated = copy.deepcopy(split)
    mutated["splits"]["validation"].append(mutated["splits"]["train"][0])
    payload = {key: value for key, value in mutated.items() if key != "split_manifest_sha256"}
    mutated["split_manifest_sha256"] = canonical_sha256(payload)
    assert validate_detection_split(mutated, manifest) == ["DETECTION_PATIENT_LEAKAGE"]


def test_split_validator_rejects_a_split_bound_to_another_dataset_manifest():
    manifest = _manifest()
    split = create_patient_grouped_detection_splits(manifest)
    other = copy.deepcopy(manifest)
    other["dataset_id"] = "different-dataset"
    other["manifest_sha256"] = canonical_sha256({
        key: value for key, value in other.items() if key != "manifest_sha256"
    })
    assert validate_detection_split(split, other) == ["DETECTION_SPLIT_DATASET_OR_UNIT_MISMATCH"]


def test_spatial_manifest_loader_checks_hash_and_file_resolver_checks_bytes(tmp_path):
    manifest = _manifest()
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest, allow_nan=False), encoding="utf-8")
    loaded = load_spatial_manifest(path)
    image = loaded["images"][0]
    image_path = tmp_path / image["relative_path"]
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"synthetic DICOM bytes")
    image["image_sha256"] = hashlib.sha256(image_path.read_bytes()).hexdigest()
    image["pixel_sha256"] = _sha("synthetic pixel bytes")
    image["image_uid"] = _sha("image-reidentified")
    image["relative_path"] = "images/reidentified.dcm"
    image_path = tmp_path / image["relative_path"]
    image_path.write_bytes(b"synthetic DICOM bytes")
    with pytest.raises(SpatialDatasetError, match="IMAGE_SOURCE_HASH_MISMATCH"):
        validate_spatial_image_file(
            {**image, "image_sha256": _sha("not the file")},
            data_root=tmp_path,
        )
    assert validate_spatial_image_file(image, data_root=tmp_path) == image_path



def test_spatial_manifest_loader_rejects_nonfinite_json_values(tmp_path):
    manifest = _manifest()
    manifest["images"][0]["boxes"][0]["bbox_xyxy"] = [0, 0, float("nan"), 10]
    path = tmp_path / "nonfinite.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SpatialDatasetError, match="JSON_NONFINITE_VALUE"):
        load_spatial_manifest(path)


def test_spatial_manifest_rejects_nonfinite_box_value_without_crashing():
    manifest = _manifest()
    manifest["images"][0]["boxes"][0]["bbox_xyxy"] = [0, 0, float("nan"), 10]
    errors = validate_spatial_manifest_dict(manifest)
    assert any("BOX_COORDINATES_INVALID" in error for error in errors)
    assert "SPATIAL_MANIFEST_HASH_MISMATCH" in errors


def test_spatial_manifest_rejects_annotation_state_with_wrong_json_type():
    manifest = _manifest()
    manifest["images"][0]["annotation_state"] = {"unknown": True}
    errors = validate_spatial_manifest_dict(manifest)
    assert any("ANNOTATION_STATE_INVALID" in error for error in errors)


def test_spatial_cli_validates_manifest_and_creates_patient_split(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    repository_root = Path(__file__).resolve().parents[1]
    manifest_path = tmp_path / "spatial-manifest.json"
    manifest_path.write_text(json.dumps(_manifest()), encoding="utf-8")
    split_path = tmp_path / "analysis" / "detection-split.json"

    validate = subprocess.run(
        [
            sys.executable,
            str(repository_root / "scripts" / "spatial_detection.py"),
            "validate",
            "--manifest", str(manifest_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert validate.returncode == 0
    assert json.loads(validate.stdout)["status"] == "SPATIAL_MANIFEST_VALID"

    create = subprocess.run(
        [
            sys.executable,
            str(repository_root / "scripts" / "spatial_detection.py"),
            "make-splits",
            "--manifest", str(manifest_path),
            "--output", str(split_path),
            "--seed", "19",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert create.returncode == 0, create.stderr
    assert json.loads(create.stdout)["status"] == "PATIENT_GROUPED_DETECTION_SPLIT_CREATED"
    assert split_path.is_file()

    check = subprocess.run(
        [
            sys.executable,
            str(repository_root / "scripts" / "spatial_detection.py"),
            "validate-split",
            "--manifest", str(manifest_path),
            "--split-manifest", str(split_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
    assert json.loads(check.stdout)["status"] == "PATIENT_GROUPED_DETECTION_SPLIT_VALID"



def test_json_schema_root_and_nested_fields_match_python_spatial_contract():
    repository_root = Path(__file__).resolve().parents[1]
    schema = json.loads(
        (
            repository_root
            / "docs"
            / "schemas"
            / "canonical-spatial-manifest.schema.json"
        ).read_text(encoding="utf-8")
    )
    manifest = _manifest()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert set(schema["required"]) == set(manifest)
    assert schema["properties"]["images"]["items"]["$ref"] == "#/$defs/image"
    image_definition = schema["$defs"]["image"]
    assert set(image_definition["required"]) == set(manifest["images"][0])
    box_definition = schema["$defs"]["box"]
    assert set(box_definition["required"]) == set(manifest["images"][0]["boxes"][0])
    assert validate_spatial_manifest_dict(manifest) == []
