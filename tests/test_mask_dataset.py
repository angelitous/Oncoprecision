from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from oncoprecision.datasets.masks import (
    MaskDatasetError,
    adjudicated_mask_reader_agreement,
    canonical_sha256,
    create_patient_grouped_mask_splits,
    load_mask_manifest,
    pairwise_mask_reader_agreement,
    validate_mask_artifact_file,
    validate_mask_manifest_dict,
    validate_mask_split,
)


def _sha(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def _artifact(
    target: dict[str, object],
    *,
    counts: dict[str, int] | None = None,
) -> dict[str, object]:
    target_id = str(target["target_id"])
    counts = counts or {name: 16 for name in target["class_map"]}
    present = sorted(target["class_map"][name] for name in counts)
    evidence_hash = _sha(f"adjudication-{target_id}")
    reader_one_id = _sha(f"reader-one-{target_id}")
    reader_two_id = _sha(f"reader-two-{target_id}")
    annotation_token = _sha(f"{target_id}-{json.dumps(counts, sort_keys=True)}")
    return {
        "relative_path": f"masks/{_sha(target_id)}-{annotation_token}.npy",
        "sha256": _sha(f"mask-bytes-{target_id}-{counts}"),
        "encoding": "NPY_UINT8_CLASS_INDEX",
        "class_values_present": present,
        "pixel_count_by_class": counts,
        "reader_count": 2,
        "reader_inputs": [
            {
                "reader_id_hmac_sha256": reader_one_id,
                "relative_path": f"masks/readers/{reader_one_id}-{annotation_token}.npy",
                "sha256": _sha(f"reader-one-mask-{target_id}-{annotation_token}"),
                "encoding": "NPY_UINT8_CLASS_INDEX",
            },
            {
                "reader_id_hmac_sha256": reader_two_id,
                "relative_path": f"masks/readers/{reader_two_id}-{annotation_token}.npy",
                "sha256": _sha(f"reader-two-mask-{target_id}-{annotation_token}"),
                "encoding": "NPY_UINT8_CLASS_INDEX",
            },
        ],
        "adjudicated": True,
        "adjudication_evidence_sha256": evidence_hash,
        "adjudication_record": {
            "adjudicator_id_hmac_sha256": _sha(f"adjudicator-{target_id}"),
            "method": "BLINDED_INDEPENDENT_REVIEW_AND_CONSENSUS",
            "outcome": "CONSENSUS",
            "evidence_sha256": evidence_hash,
        },
    }

def _roi_manifest(patient_count: int = 20) -> dict[str, object]:
    targets = [
        {
            "target_id": "whole_breast",
            "mask_protocol_id": "roi-whole-breast-unet-v1",
            "mask_protocol_status": "FROZEN",
            "mask_protocol_sha256": _sha("whole-breast-protocol"),
            "class_map": {"BREAST": 1},
            "applicable_views": ["CC", "MLO"],
            "not_applicable_views": [],
            "minimum_reader_count": 2,
            "adjudication_required": True,
            "mutually_exclusive_classes": True,
        },
        {
            "target_id": "pectoral_muscle",
            "mask_protocol_id": "roi-pectoral-unet-v1",
            "mask_protocol_status": "FROZEN",
            "mask_protocol_sha256": _sha("pectoral-protocol"),
            "class_map": {"PECTORAL": 1},
            "applicable_views": ["MLO"],
            "not_applicable_views": ["CC"],
            "minimum_reader_count": 2,
            "adjudication_required": True,
            "mutually_exclusive_classes": True,
        },
    ]
    images = []
    for patient_index in range(patient_count):
        patient = _sha(f"mask-patient-{patient_index}")
        for view in ("CC", "MLO"):
            image_uid = _sha(f"mask-image-{patient_index}-{view}")
            annotations = [
                {
                    "target_id": "whole_breast",
                    "annotation_state": "ANNOTATED",
                    "mask_artifact": _artifact(
                        targets[0],
                        counts={"BREAST": 120 + patient_index},
                    ),
                    "negative_evidence": None,
                },
                (
                    {
                        "target_id": "pectoral_muscle",
                        "annotation_state": "NOT_APPLICABLE",
                        "mask_artifact": None,
                        "negative_evidence": None,
                    }
                    if view == "CC"
                    else {
                        "target_id": "pectoral_muscle",
                        "annotation_state": "ANNOTATED",
                        "mask_artifact": _artifact(
                            targets[1],
                            counts={"PECTORAL": 24 + patient_index},
                        ),
                        "negative_evidence": None,
                    }
                ),
            ]
            images.append({
                "image_uid": image_uid,
                "patient_group_hmac_sha256": patient,
                "relative_path": f"dicom/{image_uid}.dcm",
                "image_sha256": _sha(f"file-{patient_index}-{view}"),
                "pixel_sha256": _sha(f"pixels-{patient_index}-{view}"),
                "width": 64,
                "height": 48,
                "view_position": view,
                "laterality": "R" if patient_index % 2 == 0 else "L",
                "target_annotations": annotations,
            })
    manifest = {
        "schema_version": "1.0",
        "dataset_id": "synthetic-local-expert-masks",
        "dataset_version": "1.0.0",
        "target_task_id": "roi-anatomy-segmentation",
        "target_family": "ANATOMICAL_MASKS",
        "source_domain": "SYNTHETIC_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": _sha("aime-record"),
        "rights_evidence_sha256": _sha("rights-evidence"),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": _sha("patient-linkage"),
        "reader_adjudication_status": "ADJUDICATED",
        "reader_adjudication_evidence_sha256": _sha("reader-adjudication"),
        "coordinate_system": "SOURCE_PIXEL_GRID",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": _sha("coordinate-semantics"),
        "source_manifest_sha256": _sha("source-manifest"),
        "annotation_manifest_sha256": _sha("annotation-manifest"),
        "targets": targets,
        "images": images,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    return manifest


def _tissue_manifest(patient_count: int = 20) -> dict[str, object]:
    target = {
        "target_id": "tissue_components",
        "mask_protocol_id": "bcqe-tissue-components-unet-v1",
        "mask_protocol_status": "FROZEN",
        "mask_protocol_sha256": _sha("tissue-mask-protocol"),
        "class_map": {
            "ADIPOSE": 1,
            "FIBROGLANDULAR": 2,
            "OTHER": 3,
            "UNCERTAIN": 4,
        },
        "applicable_views": ["CC", "MLO"],
        "not_applicable_views": [],
        "minimum_reader_count": 2,
        "adjudication_required": True,
        "mutually_exclusive_classes": True,
    }
    images = []
    for index in range(patient_count):
        image_uid = _sha(f"tissue-image-{index}")
        counts = {
            "ADIPOSE": 100 + index,
            "FIBROGLANDULAR": 120 + index,
            "OTHER": 40 + index,
            "UNCERTAIN": 12 + index,
        }
        images.append({
            "image_uid": image_uid,
            "patient_group_hmac_sha256": _sha(f"tissue-patient-{index}"),
            "relative_path": f"dicom/{image_uid}.dcm",
            "image_sha256": _sha(f"tissue-file-{index}"),
            "pixel_sha256": _sha(f"tissue-pixels-{index}"),
            "width": 64,
            "height": 48,
            "view_position": "MLO" if index % 2 else "CC",
            "laterality": "R" if index % 2 else "L",
            "target_annotations": [{
                "target_id": "tissue_components",
                "annotation_state": "ANNOTATED",
                "mask_artifact": _artifact(target, counts=counts),
                "negative_evidence": None,
            }],
        })
    manifest = {
        "schema_version": "1.0",
        "dataset_id": "synthetic-tissue-mask-cohort",
        "dataset_version": "1.0.0",
        "target_task_id": "bcqe-supervised-tissue-segmentation",
        "target_family": "TISSUE_COMPONENTS",
        "source_domain": "SYNTHETIC_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": _sha("tissue-aime-record"),
        "rights_evidence_sha256": _sha("tissue-rights-evidence"),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": _sha("tissue-patient-linkage"),
        "reader_adjudication_status": "ADJUDICATED",
        "reader_adjudication_evidence_sha256": _sha("tissue-reader-adjudication"),
        "coordinate_system": "SOURCE_PIXEL_GRID",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": _sha("tissue-coordinate-semantics"),
        "source_manifest_sha256": _sha("tissue-source-manifest"),
        "annotation_manifest_sha256": _sha("tissue-annotation-manifest"),
        "targets": [target],
        "images": images,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    return manifest


def test_roi_manifest_keeps_whole_breast_and_pectoral_as_separate_targets():
    manifest = _roi_manifest()
    assert validate_mask_manifest_dict(manifest) == []
    assert [target["target_id"] for target in manifest["targets"]] == [
        "whole_breast",
        "pectoral_muscle",
    ]
    for image in manifest["images"]:
        pectoral = next(
            item for item in image["target_annotations"]
            if item["target_id"] == "pectoral_muscle"
        )
        if image["view_position"] == "CC":
            assert pectoral["annotation_state"] == "NOT_APPLICABLE"
            assert pectoral["mask_artifact"] is None


def test_tissue_component_manifest_requires_four_expert_reference_classes():
    manifest = _tissue_manifest()
    assert validate_mask_manifest_dict(manifest) == []
    target = manifest["targets"][0]
    assert target["class_map"] == {
        "ADIPOSE": 1,
        "FIBROGLANDULAR": 2,
        "OTHER": 3,
        "UNCERTAIN": 4,
    }


@pytest.mark.parametrize(
    "task_id,target_family",
    [
        ("roi-anatomy-segmentation", "TISSUE_COMPONENTS"),
        ("bcqe-supervised-tissue-segmentation", "ANATOMICAL_MASKS"),
        ("lesion-segmentation", "ANATOMICAL_MASKS"),
    ],
)
def test_mask_manifest_rejects_cross_task_target_family_substitution(task_id,target_family):
    manifest = _roi_manifest()
    manifest["target_task_id"] = task_id
    manifest["target_family"] = target_family
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert "MASK_TARGET_FAMILY_TASK_MISMATCH" in errors


def test_mask_manifest_rejects_unadjudicated_or_single_reader_masks():
    manifest = _roi_manifest()
    artifact = manifest["images"][0]["target_annotations"][0]["mask_artifact"]
    artifact["reader_count"] = 1
    artifact["adjudicated"] = False
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("READER_COUNT_BELOW_PROTOCOL_MINIMUM" in item for item in errors)
    assert any("MASK_NOT_ADJUDICATED" in item for item in errors)


def test_mask_manifest_rejects_annotated_state_without_mask_file_record():
    manifest = _roi_manifest()
    annotation = manifest["images"][0]["target_annotations"][0]
    annotation["mask_artifact"] = None
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("MASK_ARTIFACT_INVALID" in item for item in errors)


def test_mask_manifest_rejects_unknown_mask_as_background():
    manifest = _roi_manifest()
    annotation = manifest["images"][0]["target_annotations"][0]
    annotation["annotation_state"] = "UNKNOWN"
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("UNKNOWN_OR_NA_HAS_ARTIFACT" in item for item in errors)


def test_mask_patient_splits_are_deterministic_and_grouped_before_augmentation():
    manifest = _roi_manifest()
    first = create_patient_grouped_mask_splits(manifest, seed=41)
    second = create_patient_grouped_mask_splits(manifest, seed=41)
    assert first == second
    assert first["split_unit"] == "PATIENT"
    assert first["label_fields_used_for_partitioning"] == []
    assert validate_mask_split(first, manifest) == []
    groups = first["splits"]
    assert not set(groups["train"]) & set(groups["validation"])
    assert not set(groups["train"]) & set(groups["test"])
    assert not set(groups["validation"]) & set(groups["test"])


def test_mask_split_binds_the_exact_manifest_and_rejects_patient_overlap():
    manifest = _roi_manifest()
    split = create_patient_grouped_mask_splits(manifest, seed=71)
    mutated = copy.deepcopy(split)
    mutated["splits"]["validation"].append(mutated["splits"]["train"][0])
    payload = {
        key: value for key, value in mutated.items()
        if key != "split_manifest_sha256"
    }
    mutated["split_manifest_sha256"] = canonical_sha256(payload)
    assert validate_mask_split(mutated, manifest) == ["MASK_PATIENT_LEAKAGE"]


def test_mask_manifest_loader_verifies_canonical_hash(tmp_path):
    manifest = _roi_manifest()
    path = tmp_path / "mask-manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert load_mask_manifest(path)["manifest_sha256"] == manifest["manifest_sha256"]
    manifest["dataset_version"] = "tampered"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(MaskDatasetError, match="MASK_MANIFEST_HASH_MISMATCH"):
        load_mask_manifest(path)


def test_mask_artifact_loader_checks_hash_dtype_shape_and_class_counts(tmp_path):
    target = _tissue_manifest()["targets"][0]
    mask = np.zeros((48, 64), dtype=np.uint8)
    mask[:, :16] = 1
    mask[:, 16:32] = 2
    mask[:, 32:48] = 3
    mask[:, 48:] = 4
    path = tmp_path / "masks" / "tissue.npy"
    path.parent.mkdir()
    np.save(path, mask, allow_pickle=False)
    reader_inputs = []
    reader_directory = tmp_path / "masks" / "readers"
    reader_directory.mkdir(parents=True)
    for index in range(2):
        reader_mask = mask.copy()
        if index == 1:
            reader_mask[0, 0] = 2
        reader_path = reader_directory / f"reader-{index + 1}.npy"
        np.save(reader_path, reader_mask, allow_pickle=False)
        reader_inputs.append({
            "reader_id_hmac_sha256": _sha(f"reader-id-{index + 1}"),
            "relative_path": f"masks/readers/reader-{index + 1}.npy",
            "sha256": hashlib.sha256(reader_path.read_bytes()).hexdigest(),
            "encoding": "NPY_UINT8_CLASS_INDEX",
        })

    evidence_hash = _sha("mask-reader-evidence")
    artifact = {
        "relative_path": "masks/tissue.npy",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "encoding": "NPY_UINT8_CLASS_INDEX",
        "class_values_present": [1, 2, 3, 4],
        "pixel_count_by_class": {
            "ADIPOSE": 48 * 16,
            "FIBROGLANDULAR": 48 * 16,
            "OTHER": 48 * 16,
            "UNCERTAIN": 48 * 16,
        },
        "reader_count": 2,
        "reader_inputs": reader_inputs,
        "adjudicated": True,
        "adjudication_evidence_sha256": evidence_hash,
        "adjudication_record": {
            "adjudicator_id_hmac_sha256": _sha("mask-adjudicator"),
            "method": "THIRD_READER_ADJUDICATION",
            "outcome": "THIRD_READER_RESOLUTION",
            "evidence_sha256": evidence_hash,
        },
    }
    loaded = validate_mask_artifact_file(
        artifact,
        data_root=tmp_path,
        expected_shape=(48, 64),
        class_map=target["class_map"],
    )
    assert loaded.dtype == np.uint8
    assert np.array_equal(loaded, mask)

    first_reader_path = tmp_path / "masks" / "readers" / "reader-1.npy"
    np.save(first_reader_path, np.zeros_like(mask), allow_pickle=False)
    with pytest.raises(MaskDatasetError, match="MASK_READER_INPUT_SHA256_MISMATCH"):
        validate_mask_artifact_file(
            artifact,
            data_root=tmp_path,
            expected_shape=(48, 64),
            class_map=target["class_map"],
        )

    # Restore the reader bytes before checking the adjudicated-mask hash failure.
    first_reader_mask = mask.copy()
    np.save(first_reader_path, first_reader_mask, allow_pickle=False)
    reader_inputs = list(artifact["reader_inputs"])
    reader_inputs[0] = {
        **reader_inputs[0],
        "sha256": hashlib.sha256(first_reader_path.read_bytes()).hexdigest(),
    }
    artifact = {**artifact, "reader_inputs": reader_inputs}

    with pytest.raises(MaskDatasetError, match="MASK_FILE_SHA256_MISMATCH"):
        validate_mask_artifact_file(
            {**artifact, "sha256": _sha("wrong mask bytes")},
            data_root=tmp_path,
            expected_shape=(48, 64),
            class_map=target["class_map"],
        )


def test_mask_artifact_loader_rejects_unknown_class_value(tmp_path):
    target = _tissue_manifest()["targets"][0]
    mask = np.zeros((16, 16), dtype=np.uint8)
    mask[0, 0] = 9
    path = tmp_path / "mask.npy"
    np.save(path, mask, allow_pickle=False)
    artifact = {
        "relative_path": "mask.npy",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "encoding": "NPY_UINT8_CLASS_INDEX",
        "class_values_present": [9],
        "pixel_count_by_class": {"ADIPOSE": 1},
        "reader_count": 2,
        "adjudicated": True,
        "adjudication_evidence_sha256": _sha("mask-evidence"),
    }
    with pytest.raises(MaskDatasetError, match="MASK_ARRAY_HAS_UNKNOWN_CLASS_VALUE"):
        validate_mask_artifact_file(
            artifact,
            data_root=tmp_path,
            expected_shape=(16, 16),
            class_map=target["class_map"],
        )



def test_mask_known_negative_requires_explicit_target_specific_evidence():
    manifest = _roi_manifest()
    annotation = next(
        item for item in manifest["images"][1]["target_annotations"]
        if item["target_id"] == "pectoral_muscle"
    )
    annotation["annotation_state"] = "KNOWN_NEGATIVE"
    annotation["mask_artifact"] = None
    annotation["negative_evidence"] = {
        "evidence_type": "EXPERT_REVIEW_CONFIRMED_NO_TARGET",
        "evidence_sha256": _sha("no-target-evidence"),
        "policy_id": "pectoral-negative-v1",
    }
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    assert validate_mask_manifest_dict(manifest) == []


def test_mask_manifest_rejects_unverified_pectoral_not_applicable_semantics():
    manifest = _roi_manifest()
    pectoral = next(
        item for item in manifest["images"][0]["target_annotations"]
        if item["target_id"] == "pectoral_muscle"
    )
    pectoral["annotation_state"] = "UNKNOWN"
    pectoral["mask_artifact"] = None
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("VIEW_MUST_BE_NOT_APPLICABLE" in item for item in errors)


def test_mask_schema_root_target_image_and_artifact_fields_match_python_contract():
    root = Path(__file__).resolve().parents[1]
    schema = json.loads(
        (root / "docs" / "schemas" / "canonical-mask-manifest.schema.json").read_text(
            encoding="utf-8"
        )
    )
    manifest = _roi_manifest()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert set(schema["required"]) == set(manifest)
    assert schema["properties"]["images"]["items"]["$ref"] == "#/$defs/image"
    assert set(schema["$defs"]["target"]["required"]) == set(manifest["targets"][0])
    assert set(schema["$defs"]["image"]["required"]) == set(manifest["images"][0])
    annotation = manifest["images"][0]["target_annotations"][0]
    assert set(schema["$defs"]["targetAnnotation"]["required"]) == set(annotation)
    artifact = manifest["images"][1]["target_annotations"][1]["mask_artifact"]
    assert set(schema["$defs"]["maskArtifact"]["required"]) == set(artifact)
    assert set(schema["$defs"]["readerInput"]["required"]) == set(artifact["reader_inputs"][0])
    assert set(schema["$defs"]["adjudicationRecord"]["required"]) == set(artifact["adjudication_record"])
    assert validate_mask_manifest_dict(manifest) == []


def test_mask_dataset_cli_validates_manifest_and_creates_patient_splits(tmp_path):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    manifest_path = tmp_path / "mask-manifest.json"
    manifest_path.write_text(json.dumps(_roi_manifest()), encoding="utf-8")
    split_path = tmp_path / "analysis-control" / "mask-split.json"

    validate = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "mask_dataset.py"),
            "validate",
            "--manifest",
            str(manifest_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert validate.returncode == 0, validate.stderr
    assert json.loads(validate.stdout)["status"] == "ADJUDICATED_MASK_MANIFEST_VALID"

    create = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "mask_dataset.py"),
            "make-splits",
            "--manifest",
            str(manifest_path),
            "--output",
            str(split_path),
            "--seed",
            "29",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert create.returncode == 0, create.stderr
    assert json.loads(create.stdout)["status"] == "PATIENT_GROUPED_MASK_SPLIT_CREATED"

    check = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "mask_dataset.py"),
            "validate-split",
            "--manifest",
            str(manifest_path),
            "--split-manifest",
            str(split_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
    assert json.loads(check.stdout)["status"] == "PATIENT_GROUPED_MASK_SPLIT_VALID"



def test_mask_manifest_rejects_not_applicable_state_on_an_applicable_view():
    manifest = _roi_manifest()
    pectoral = next(
        item for item in manifest["images"][1]["target_annotations"]
        if item["target_id"] == "pectoral_muscle"
    )
    assert manifest["images"][1]["view_position"] == "MLO"
    pectoral["annotation_state"] = "NOT_APPLICABLE"
    pectoral["mask_artifact"] = None
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("NOT_APPLICABLE_OUTSIDE_DECLARED_VIEW_SCOPE" in item for item in errors)



@pytest.mark.parametrize("target_manifest_factory,target_id", [
    (_tissue_manifest, "tissue_components"),
    (_roi_manifest, "whole_breast"),
])
def test_mask_contract_rejects_known_negative_when_target_requires_a_pixel_reference(
    target_manifest_factory,
    target_id,
):
    manifest = target_manifest_factory()
    annotation = next(
        item
        for item in manifest["images"][0]["target_annotations"]
        if item["target_id"] == target_id
    )
    annotation["annotation_state"] = "KNOWN_NEGATIVE"
    annotation["mask_artifact"] = None
    annotation["negative_evidence"] = {
        "evidence_type": "EXPLICIT_SOURCE_NEGATIVE",
        "evidence_sha256": _sha("target-negative-evidence"),
        "policy_id": "target-negative-policy-v1",
    }
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("KNOWN_NEGATIVE_NOT_VALID_FOR_TARGET" in item for item in errors)



def test_pairwise_reader_mask_agreement_reports_per_class_dice_and_iou():
    first = np.zeros((8, 8), dtype=np.uint8)
    second = np.zeros((8, 8), dtype=np.uint8)
    first[:4, :4] = 1
    second[:4, :3] = 1
    first[4:, 4:] = 2
    second[4:, 5:] = 2
    report = pairwise_mask_reader_agreement(
        [first, second],
        class_map={"ADIPOSE": 1, "FIBROGLANDULAR": 2},
    )
    assert report["reader_count"] == 2
    assert report["pair_count"] == 1
    assert report["unit"] == "PIXEL_MASK"
    pair = report["pairs"][0]
    assert pair["reader_pair_indices"] == [1, 2]
    assert pair["exact_pixel_agreement"] < 1.0
    assert pair["class_metrics"]["ADIPOSE"]["dice"] == pytest.approx(24 / 28)
    assert pair["class_metrics"]["FIBROGLANDULAR"]["iou"] == pytest.approx(12 / 16)


def test_pairwise_reader_mask_agreement_rejects_one_reader_or_wrong_grid():
    with pytest.raises(MaskDatasetError, match="MASK_READER_AGREEMENT_REQUIRES_TWO_READERS"):
        pairwise_mask_reader_agreement(
            [np.zeros((4, 4), dtype=np.uint8)],
            class_map={"BREAST": 1},
        )
    with pytest.raises(MaskDatasetError, match="MASK_READER_AGREEMENT_SHAPE_OR_DTYPE_INVALID"):
        pairwise_mask_reader_agreement(
            [
                np.zeros((4, 4), dtype=np.uint8),
                np.zeros((5, 4), dtype=np.uint8),
            ],
            class_map={"BREAST": 1},
        )



def test_mask_dataset_cli_audits_independent_reader_files_and_writes_external_report(tmp_path):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    data_root = tmp_path / "expert-mask-data"
    data_root.mkdir()
    manifest = _roi_manifest()

    for _image_index, image in enumerate(manifest["images"]):
        for annotation in image["target_annotations"]:
            if annotation["annotation_state"] != "ANNOTATED":
                continue
            artifact = annotation["mask_artifact"]
            target = next(
                item for item in manifest["targets"]
                if item["target_id"] == annotation["target_id"]
            )
            reader_masks = []
            for reader_index, reader in enumerate(artifact["reader_inputs"]):
                reader_path = data_root / reader["relative_path"]
                reader_path.parent.mkdir(parents=True, exist_ok=True)
                reader_mask = np.zeros((int(image["height"]), int(image["width"])), dtype=np.uint8)
                offset = reader_index
                for class_name, count in artifact["pixel_count_by_class"].items():
                    class_id = target["class_map"][class_name]
                    flattened = reader_mask.reshape(-1)
                    flattened[offset:offset + count] = class_id
                    offset += count + 3
                np.save(reader_path, reader_mask, allow_pickle=False)
                reader["sha256"] = hashlib.sha256(reader_path.read_bytes()).hexdigest()
                reader_masks.append(reader_mask)

            artifact["reader_count"] = len(artifact["reader_inputs"])
            # The synthetic adjudicated output equals reader 1 for deterministic
            # consensus-vs-reader checks. Real adjudication is performed externally.
            consensus = reader_masks[0].copy()
            consensus_path = data_root / "masks" / "consensus" / (
                f"{image['image_uid']}-{target['target_id']}.npy"
            )
            consensus_path.parent.mkdir(parents=True, exist_ok=True)
            np.save(consensus_path, consensus, allow_pickle=False)
            artifact["relative_path"] = consensus_path.relative_to(data_root).as_posix()
            artifact["sha256"] = hashlib.sha256(consensus_path.read_bytes()).hexdigest()
            present = sorted(int(value) for value in np.unique(consensus) if value != 0)
            artifact["class_values_present"] = present
            artifact["pixel_count_by_class"] = {
                class_name: int(np.count_nonzero(consensus == class_id))
                for class_name, class_id in target["class_map"].items()
                if int(np.count_nonzero(consensus == class_id)) > 0
            }

    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    manifest_path = tmp_path / "mask-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report_path = tmp_path / "analysis-control" / "reader-agreement.json"

    completed = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "mask_dataset.py"),
            "audit-readers",
            "--manifest",
            str(manifest_path),
            "--data-root",
            str(data_root),
            "--output",
            str(report_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert response["status"] == "INDEPENDENT_READER_MASK_AUDIT_COMPLETE"
    expected_count = sum(
        annotation["annotation_state"] == "ANNOTATED"
        for image in manifest["images"]
        for annotation in image["target_annotations"]
    )
    assert report["annotated_image_target_count"] == expected_count
    assert all(item["pair_count"] == 1 for item in report["items"])
    assert all(
        len(item["adjudicated_vs_reader_agreement"]) == 2
        for item in report["items"]
    )
    assert all(
        item["adjudicated_vs_reader_agreement"][0]["exact_pixel_agreement"] == 1.0
        for item in report["items"]
    )
    assert "patient_group_hmac_sha256" not in json.dumps(report)


def test_mask_reader_audit_rejects_data_root_inside_repository(tmp_path):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_roi_manifest()), encoding="utf-8")
    completed = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "mask_dataset.py"),
            "audit-readers",
            "--manifest",
            str(manifest_path),
            "--data-root",
            str(root),
            "--output",
            str(tmp_path / "reader-audit.json"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 2
    assert json.loads(completed.stderr)["reason_code"] == "MASK_DATA_ROOT_MUST_REMAIN_OUTSIDE_GIT"



def test_mask_manifest_rejects_duplicate_reader_hmacs_and_adjudication_hash_mismatch():
    manifest = _roi_manifest()
    artifact = manifest["images"][0]["target_annotations"][0]["mask_artifact"]
    artifact["reader_inputs"][1]["reader_id_hmac_sha256"] = (
        artifact["reader_inputs"][0]["reader_id_hmac_sha256"]
    )
    artifact["adjudication_record"]["evidence_sha256"] = _sha("different adjudication record")
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("READER_IDENTITIES_NOT_DISTINCT" in item for item in errors)
    assert any("ADJUDICATION_RECORD_EVIDENCE_HASH_MISMATCH" in item for item in errors)



def test_adjudicated_mask_reader_agreement_compares_consensus_to_each_reader():
    consensus = np.zeros((8, 8), dtype=np.uint8)
    reader_one = consensus.copy()
    reader_two = consensus.copy()
    consensus[:4, :4] = 1
    reader_one[:4, :4] = 1
    reader_two[:4, :3] = 1
    report = adjudicated_mask_reader_agreement(
        consensus,
        [reader_one, reader_two],
        class_map={"BREAST": 1},
    )
    assert report["comparison_reference"] == "FINAL_ADJUDICATED_MASK"
    assert report["reader_count"] == 2
    assert report["reader_comparisons"][0]["exact_pixel_agreement"] == 1.0
    assert report["reader_comparisons"][1]["exact_pixel_agreement"] < 1.0
    assert report["reader_comparisons"][1]["class_metrics"]["BREAST"]["dice"] == pytest.approx(24 / 28)



@pytest.mark.parametrize("malformed_value", [[], {}, 1, None])
def test_mask_validator_returns_stable_errors_for_unhashable_adjudication_values(malformed_value):
    manifest = _roi_manifest()
    artifact = manifest["images"][0]["target_annotations"][0]["mask_artifact"]
    artifact["adjudication_record"]["method"] = malformed_value
    manifest["manifest_sha256"] = canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    errors = validate_mask_manifest_dict(manifest)
    assert any("ADJUDICATION_METHOD_UNSUPPORTED" in item for item in errors)


@pytest.mark.parametrize("fractions", [
    (None, 0.15, 0.85),
    ("0.70", 0.15, 0.15),
    (True, 0.15, 0.15),
])
def test_mask_split_rejects_non_numeric_or_boolean_fractions(fractions):
    manifest = _roi_manifest()
    with pytest.raises(MaskDatasetError, match="MASK_SPLIT_CONFIGURATION_INVALID"):
        create_patient_grouped_mask_splits(
            manifest,
            train_fraction=fractions[0],
            validation_fraction=fractions[1],
            test_fraction=fractions[2],
        )



def test_reader_agreement_excludes_dicom_padding_from_pixel_denominator():
    first = np.array([[1, 0], [0, 1]], dtype=np.uint8)
    second = np.array([[0, 0], [0, 1]], dtype=np.uint8)
    consensus = first.copy()
    valid_pixels = np.array([[False, True], [True, True]], dtype=bool)

    pairwise = pairwise_mask_reader_agreement(
        [first, second],
        class_map={"BREAST": 1},
        valid_pixel_mask=valid_pixels,
    )
    adjudicated = adjudicated_mask_reader_agreement(
        consensus,
        [first, second],
        class_map={"BREAST": 1},
        valid_pixel_mask=valid_pixels,
    )

    assert pairwise["pairs"][0]["exact_pixel_agreement"] == pytest.approx(1.0)
    assert pairwise["pairs"][0]["class_metrics"]["BREAST"]["dice"] == pytest.approx(1.0)
    assert adjudicated["reader_comparisons"][1]["exact_pixel_agreement"] == pytest.approx(1.0)
    assert adjudicated["reader_comparisons"][1]["class_metrics"]["BREAST"]["dice"] == pytest.approx(1.0)


def test_reader_agreement_rejects_valid_pixel_mask_on_another_grid():
    mask = np.zeros((8, 8), dtype=np.uint8)
    with pytest.raises(MaskDatasetError, match="MASK_READER_AGREEMENT_VALID_PIXEL_MASK_INVALID"):
        pairwise_mask_reader_agreement(
            [mask, mask],
            class_map={"BREAST": 1},
            valid_pixel_mask=np.ones((7, 8), dtype=bool),
        )
