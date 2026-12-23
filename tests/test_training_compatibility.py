from __future__ import annotations

import json
from pathlib import Path

import pytest

from oncoprecision.training.compatibility import (
    TrainingCompatibilityError,
    evaluate_task_dataset_eligibility,
    load_compatibility_registry,
    validate_compatibility_registry,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = (
    REPOSITORY_ROOT
    / "docs"
    / "research"
    / "registry"
    / "task_dataset_compatibility.json"
)


def test_registry_contains_independent_task_families_and_sources():
    registry = load_compatibility_registry(REGISTRY_PATH)
    task_ids = {item["task_id"] for item in registry["tasks"]}
    dataset_ids = {item["dataset_id"] for item in registry["datasets"]}
    assert {
        "roi-anatomy-segmentation",
        "bcqe-unsupervised-composition",
        "bcqe-supervised-tissue-segmentation",
        "bcqe-reader-density-agreement",
        "nvce-feature-stability",
        "mlle-2d-measurement",
        "detection-lesion-localization",
        "malignancy-pathology-linked",
        "physics-equipment-qa",
        "uncertainty-calibration-ood",
    }.issubset(task_ids)
    assert {
        "mammo-mx-17740027",
        "vindr-mammo",
        "cbis-ddsm",
        "inbreast",
        "local-expert-mask-cohort",
        "mammography-phantom-repeat-blocks",
    }.issubset(dataset_ids)


def test_registry_is_structurally_valid():
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    assert validate_compatibility_registry(registry) == []


def test_mammo_mx_can_be_density_agreement_candidate_after_all_gates():
    registry = load_compatibility_registry(REGISTRY_PATH)
    gates = {
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "density_label_semantics_verified": True,
        "patient_grouped_partition_verified": True,
    }
    result = evaluate_task_dataset_eligibility(
        registry,
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        evidence=gates,
    )
    assert result["decision"] == "READY_FOR_TASK_ADAPTER"
    assert not result["missing_gates"]


def test_mammo_mx_unsupervised_fcm_requires_all_data_and_governance_gates():
    registry = load_compatibility_registry(REGISTRY_PATH)
    required = next(
        item for item in registry["compatibility"]
        if item["task_id"] == "bcqe-unsupervised-composition"
        and item["dataset_id"] == "mammo-mx-17740027"
    )["required_gates"]
    blocked = evaluate_task_dataset_eligibility(
        registry,
        task_id="bcqe-unsupervised-composition",
        dataset_id="mammo-mx-17740027",
        evidence={},
    )
    assert blocked["decision"] == "NEEDS_EVIDENCE"
    assert set(blocked["missing_gates"]) == set(required)

    eligible = evaluate_task_dataset_eligibility(
        registry,
        task_id="bcqe-unsupervised-composition",
        dataset_id="mammo-mx-17740027",
        evidence={gate: True for gate in required},
    )
    assert eligible["decision"] == "EXPLORATORY_ONLY"
    assert eligible["missing_gates"] == []
    assert "not" in " ".join(eligible["notes"]).lower() or eligible["suitability"] == "EXPLORATORY_ONLY"


def test_mammo_mx_is_blocked_for_tissue_segmentation_without_masks():
    registry = load_compatibility_registry(REGISTRY_PATH)
    result = evaluate_task_dataset_eligibility(
        registry,
        task_id="bcqe-supervised-tissue-segmentation",
        dataset_id="mammo-mx-17740027",
        evidence={gate: True for gate in (
            "source_integrity_verified",
            "rights_and_license_reviewed",
            "local_authorization_approved",
        )},
    )
    assert result["decision"] == "BLOCKED"
    assert result["suitability"] == "BLOCKED_NO_PIXEL_TISSUE_MASKS"


def test_missing_vindr_negative_semantics_keeps_detection_gated():
    registry = load_compatibility_registry(REGISTRY_PATH)
    gates = {
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "patient_grouped_partition_verified": True,
        # known_negative_policy_verified intentionally absent
    }
    result = evaluate_task_dataset_eligibility(
        registry,
        task_id="detection-lesion-localization",
        dataset_id="vindr-mammo",
        evidence=gates,
    )
    assert result["decision"] == "NEEDS_EVIDENCE"
    assert result["missing_gates"] == ["known_negative_policy_verified"]


def test_truthy_non_boolean_evidence_does_not_open_gate():
    registry = load_compatibility_registry(REGISTRY_PATH)
    required = next(
        item for item in registry["compatibility"]
        if item["task_id"] == "bcqe-reader-density-agreement"
        and item["dataset_id"] == "mammo-mx-17740027"
    )["required_gates"]
    result = evaluate_task_dataset_eligibility(
        registry,
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        evidence={gate: "approved" for gate in required},
    )
    assert result["decision"] == "NEEDS_EVIDENCE"
    assert set(result["missing_gates"]) == set(required)


def test_pathology_classifier_remains_blocked_on_reader_only_dataset():
    registry = load_compatibility_registry(REGISTRY_PATH)
    result = evaluate_task_dataset_eligibility(
        registry,
        task_id="malignancy-pathology-linked",
        dataset_id="vindr-mammo",
        evidence={},
    )
    assert result["decision"] == "BLOCKED"
    assert result["suitability"] == "BLOCKED_NO_PATHOLOGY_REFERENCE"


def test_unknown_task_dataset_pair_is_rejected():
    registry = load_compatibility_registry(REGISTRY_PATH)
    with pytest.raises(
        TrainingCompatibilityError,
        match="TASK_DATASET_PAIR_NOT_REGISTERED",
    ):
        evaluate_task_dataset_eligibility(
            registry,
            task_id="physics-equipment-qa",
            dataset_id="mammo-mx-17740027",
            evidence={},
        )


def test_registry_rejects_duplicate_task_dataset_pair():
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    registry["compatibility"].append(dict(registry["compatibility"][0]))
    assert "COMPATIBILITY_" in ";".join(validate_compatibility_registry(registry))


def test_registry_rejects_unknown_task_reference():
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    registry["compatibility"][0]["task_id"] = "made-up-task"
    assert "UNKNOWN_TASK_OR_DATASET" in ";".join(
        validate_compatibility_registry(registry)
    )


def test_registry_loader_rejects_duplicate_json_keys(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text(
        '{"schema_version":"1.0","schema_version":"1.0"}',
        encoding="utf-8",
    )
    with pytest.raises(TrainingCompatibilityError, match="DUPLICATE_JSON_KEY"):
        load_compatibility_registry(path)


def test_nvce_pair_requires_its_specific_feature_semantics_gates():
    registry = load_compatibility_registry(REGISTRY_PATH)
    evidence = {
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "patient_grouped_partition_verified": True,
        "roi_mask_semantics_verified": True,
    }
    pending = evaluate_task_dataset_eligibility(
        registry,
        task_id="nvce-feature-stability",
        dataset_id="mammo-mx-17740027",
        evidence=evidence,
    )
    assert pending["decision"] == "NEEDS_EVIDENCE"
    assert pending["missing_gates"] == ["feature_panel_frozen"]

    evidence["feature_panel_frozen"] = True
    ready = evaluate_task_dataset_eligibility(
        registry,
        task_id="nvce-feature-stability",
        dataset_id="mammo-mx-17740027",
        evidence=evidence,
    )
    assert ready["decision"] == "EXPLORATORY_ONLY"
    assert not ready["missing_gates"]


def test_mlle_pair_requires_source_mask_and_coordinate_semantics():
    registry = load_compatibility_registry(REGISTRY_PATH)
    required = next(
        item for item in registry["compatibility"]
        if item["task_id"] == "mlle-2d-measurement"
        and item["dataset_id"] == "mammo-mx-17740027"
    )["required_gates"]
    evidence = {gate: True for gate in required}
    ready = evaluate_task_dataset_eligibility(
        registry,
        task_id="mlle-2d-measurement",
        dataset_id="mammo-mx-17740027",
        evidence=evidence,
    )
    assert ready["decision"] == "READY_FOR_TASK_ADAPTER"
    assert not ready["missing_gates"]
