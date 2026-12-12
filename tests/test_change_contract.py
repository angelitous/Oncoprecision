from scripts.ci.validate_change_contract import validate_changed_paths


def test_source_changes_require_tests_architecture_matrix_and_state():
    violations = validate_changed_paths(
        [
            "src/oncoprecision/dicom/reader.py",
            "tests/test_dicom_reader.py",
            "docs/STATE.md",
            "docs/architecture/MASTER_PIPELINE_AND_PHASES.md",
            "docs/validation/master_validation_matrix.json",
        ]
    )
    assert violations == []


def test_source_change_without_regression_test_is_rejected():
    violations = validate_changed_paths(["src/oncoprecision/dicom/reader.py"])
    assert any("test change" in item for item in violations)


def test_source_change_without_traceability_updates_is_rejected():
    violations = validate_changed_paths([
        "src/oncoprecision/dicom/reader.py",
        "tests/test_dicom_reader.py",
    ])
    assert any("docs/STATE.md" in item for item in violations)
    assert any("MASTER_PIPELINE_AND_PHASES.md" in item for item in violations)
    assert any("master_validation_matrix.json" in item for item in violations)


def test_patient_and_model_artifacts_are_rejected():
    violations = validate_changed_paths(["datasets/patient-001.dcm", "models/detector.pt"])
    assert len(violations) == 2


def test_dependency_change_requires_adr():
    assert validate_changed_paths(["pyproject.toml"])
    assert validate_changed_paths(["pyproject.toml", "docs/decisions/ADR-0018.md"]) == []
