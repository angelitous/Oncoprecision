import json
from pathlib import Path

import pytest

from oncoprecision.validation.matrix import (
    ValidationMatrixError,
    evaluate_master_validation_matrix,
    load_master_validation_matrix,
)


ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs" / "validation" / "master_validation_matrix.json"


def test_master_matrix_is_complete_and_conservatively_not_ready():
    report = evaluate_master_validation_matrix(MATRIX, ROOT)
    assert report["module_count"] == 25
    assert report["required_module_count"] == 25
    assert report["missing_evidence_paths"] == []
    assert report["release_disposition"] == "NOT_READY_FOR_INCAN_VALIDATION"
    assert report["clinical_use_authorized"] is False
    assert report["unimplemented_required_modules"]
    assert report["required_modules_not_reference_benchmarked"]
    assert report["required_modules_with_open_gaps"]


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


def test_cli_validate_master_matrix_writes_report(tmp_path, monkeypatch, capsys):
    import sys

    from oncoprecision.cli import main

    output = tmp_path / "matrix-report.json"
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "validate-master-validation-matrix",
            "--matrix",
            str(MATRIX),
            "--output-json",
            str(output),
        ],
    )

    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert report["release_disposition"] == "NOT_READY_FOR_INCAN_VALIDATION"
    assert saved == report
    assert report["missing_evidence_paths"] == []
