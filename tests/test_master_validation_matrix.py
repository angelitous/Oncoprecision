import json
from pathlib import Path

import pytest

from oncoprecision.validation.matrix import (
    MVP_RELEASE_TIER_IDS,
    ValidationMatrixError,
    evaluate_master_validation_matrix,
    load_master_validation_matrix,
)


ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs" / "validation" / "master_validation_matrix.json"


def test_master_matrix_is_complete_and_conservatively_not_ready():
    matrix = load_master_validation_matrix(MATRIX)
    report = evaluate_master_validation_matrix(MATRIX, ROOT)
    assert report["module_count"] == len(matrix["modules"]) == 28
    assert report["required_module_count"] == sum(
        1 for module in matrix["modules"]
        if module["required_for_full_incan_package"]
    ) == 28
    assert any(
        module["module_id"] == "autonomous-research-training-workers"
        for module in matrix["modules"]
    )
    assert report["release_disposition"] == "NOT_READY_FOR_FULL_PLATFORM_RELEASE"
    assert report["clinical_use_authorized"] is False
    assert report["unimplemented_required_modules"]
    assert report["required_modules_not_reference_benchmarked"]
    assert report["known_limitations"]


def test_mvp_release_tiers_are_ordered_and_scope_specific():
    matrix = load_master_validation_matrix(MATRIX)
    assert tuple(tier["tier_id"] for tier in matrix["mvp_release_tiers"]) == MVP_RELEASE_TIER_IDS
    out_of_scope = {item["module_id"] for item in matrix["mvp_out_of_scope_modules"]}
    assert "dataset-recovery-connectors" in out_of_scope
    assert "dataset-recovery-connectors" not in matrix["mvp_release_tiers"][0]["required_modules"]


def test_mvp_0d_allows_malignancy_to_remain_explicitly_blocked():
    report = evaluate_master_validation_matrix(MATRIX, ROOT, target_tier="MVP-0D")
    assert report["target_tier"] == "MVP-0D"
    assert report["conditional_module_violations"] == []
    assert report["conditional_module_allowances"] == [{
        "module_id": "malignancy-intelligence",
        "required_output_status": "NOT_AVAILABLE",
        "required_reason_code": "NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE",
        "forbidden_result_semantics": ["BENIGN", "NEGATIVE"],
    }]
    assert report["release_disposition"] == "NOT_READY_FOR_EXTERNAL_VALIDATION"


def test_mvp_0a_excludes_future_remote_data_connectors():
    report = evaluate_master_validation_matrix(MATRIX, ROOT, target_tier="MVP-0A")
    assert "dataset-recovery-connectors" not in report["required_module_ids"]
    assert "detection-intelligence" not in report["required_module_ids"]
    assert "malignancy-intelligence" not in report["required_module_ids"]


def test_unknown_mvp_tier_is_rejected():
    with pytest.raises(ValidationMatrixError, match="Unknown MVP release tier"):
        evaluate_master_validation_matrix(MATRIX, ROOT, target_tier="MVP-9Z")


def test_master_matrix_rejects_duplicate_module_ids(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["modules"][1]["module_id"] = data["modules"][0]["module_id"]
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="Duplicate module ID"):
        load_master_validation_matrix(path)


def test_master_matrix_rejects_unknown_fields(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["unexpected"] = True
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="root fields"):
        load_master_validation_matrix(path)


def test_master_matrix_detects_missing_evidence_path(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["modules"][0]["evidence_paths"].append("does/not/exist.md")
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_master_validation_matrix(path, ROOT)
    assert report["missing_evidence_paths"] == [
        {"module_id": "research-operating-system", "path": "does/not/exist.md"}
    ]


def test_master_matrix_rejects_path_traversal(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["modules"][0]["evidence_paths"].append("../README.md")
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_master_validation_matrix(path, ROOT)
    assert report["missing_evidence_paths"] == [
        {"module_id": "research-operating-system", "path": "../README.md"}
    ]


def test_master_matrix_rejects_duplicate_json_keys(tmp_path):
    path = tmp_path / "matrix.json"
    path.write_text('{"matrix_id":"x","matrix_id":"y"}', encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="Duplicate JSON key"):
        load_master_validation_matrix(path)


def test_master_matrix_rejects_invalid_blocked_state(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["modules"][0]["implementation_status"] = "BLOCKED"
    data["modules"][0]["validation_level"] = "NOT_STARTED"
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="BLOCKED"):
        load_master_validation_matrix(path)


def test_master_matrix_rejects_non_object_release_tier(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["mvp_release_tiers"][0] = None
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="array of objects"):
        load_master_validation_matrix(path)


def test_master_matrix_rejects_malformed_out_of_scope_entry(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["mvp_out_of_scope_modules"][0] = {"module_id": "not-a-module"}
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="missing or unknown fields"):
        load_master_validation_matrix(path)


def test_master_matrix_rejects_non_object_conditional_policy(tmp_path):
    data = load_master_validation_matrix(MATRIX)
    data["mvp_release_tiers"][3]["conditional_modules"][0] = None
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationMatrixError, match="invalid conditional module policy"):
        load_master_validation_matrix(path)
