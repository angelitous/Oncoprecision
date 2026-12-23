import json
from pathlib import Path

import pytest

from oncoprecision.research_os import (
    ResearchOSValidationError,
    _validate_detection_protocol_extension,
    _validate_mask_protocol_extension,
    freeze_protocol,
    validate_research_catalog,
    validate_research_workspace,
)
from oncoprecision.training.detection import _validate_protocol


ROOT = Path(__file__).resolve().parents[1]


def _catalog():
    return validate_research_catalog(
        ROOT / "docs/research/registry/evidence_registry.json",
        ROOT / "docs/research/registry/source_audit_registry.json",
        ROOT / "docs/research/pathways",
        repository_root=ROOT,
        validation_matrix_path=ROOT / "docs/validation/master_validation_matrix.json",
    )


def test_full_research_catalog_resolves_all_registered_pathways():
    report = _catalog()
    assert report["status"] == "PASS"
    assert report["pathway_count"] == 8
    assert report["protocol_count"] == 8
    assert report["errors"] == []


def test_catalog_rejects_missing_required_pathway(tmp_path):
    source = ROOT / "docs/research/pathways"
    target = tmp_path / "pathways"
    target.mkdir()
    for directory in source.iterdir():
        if directory.name != "histopathology-malignancy":
            (target / directory.name).mkdir()
            (target / directory.name / "PATHWAY.json").write_bytes((directory / "PATHWAY.json").read_bytes())
            (target / directory.name / "PROTOCOL.json").write_bytes((directory / "PROTOCOL.json").read_bytes())
    report = validate_research_catalog(
        ROOT / "docs/research/registry/evidence_registry.json",
        ROOT / "docs/research/registry/source_audit_registry.json",
        target,
        repository_root=ROOT,
        validation_matrix_path=ROOT / "docs/validation/master_validation_matrix.json",
    )
    assert report["status"] == "NOT_VALID"
    assert any("histopathology-malignancy" in item for item in report["errors"])


def test_freeze_creates_new_snapshot_and_does_not_modify_draft(tmp_path):
    source = ROOT / "docs/research/pathways/dataset-intake-governance/PROTOCOL.json"
    frozen = freeze_protocol(
        source,
        repository_root=tmp_path,
        source_commit="a" * 40,
        rationale="Freeze the synthetic software regression endpoint before controlled execution.",
        approver_role="Principal investigator",
        status="FROZEN",
    )
    protocol_path = tmp_path / frozen["protocol_path"]
    receipt_path = tmp_path / frozen["freeze_record_path"]
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    source_protocol = json.loads(source.read_text(encoding="utf-8"))
    assert protocol["status"] == "FROZEN"
    assert source_protocol["status"] == "DRAFT"
    assert protocol["protocol_sha256"] == receipt["protocol_sha256"]
    assert frozen["signature_status"] == "UNSIGNED"
    with pytest.raises(FileExistsError):
        freeze_protocol(
            source,
            repository_root=tmp_path,
            source_commit="a" * 40,
            rationale="Attempt to overwrite a frozen version.",
            approver_role="Principal investigator",
        )


def test_preregistered_freeze_requires_external_registration_reference(tmp_path):
    source = ROOT / "docs/research/pathways/dataset-intake-governance/PROTOCOL.json"
    with pytest.raises(ResearchOSValidationError, match="registration reference"):
        freeze_protocol(
            source,
            repository_root=tmp_path,
            source_commit="a" * 40,
            rationale="Freeze.",
            approver_role="Principal investigator",
            status="PREREGISTERED",
        )


def test_research_catalog_cli_writes_complete_validation_report(tmp_path, monkeypatch, capsys):
    import sys
    from oncoprecision.cli import main as cli_main

    output = tmp_path / "catalog-report.json"
    monkeypatch.setattr(sys, "argv", [
        "oncoprecision", "research", "validate-catalog",
        "--repo-root", str(ROOT),
        "--output-json", str(output),
    ])
    assert cli_main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    assert report["pathway_count"] == 8
    assert json.loads(capsys.readouterr().out)["source_audit_record_count"] == 20


def test_freeze_rejects_protocol_identifier_that_could_escape_repository(tmp_path):
    source = ROOT / "docs/research/pathways/dataset-intake-governance/PROTOCOL.json"
    copied = tmp_path / "unsafe-protocol.json"
    payload = json.loads(source.read_text(encoding="utf-8"))
    payload["protocol_id"] = "../outside"
    copied.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ResearchOSValidationError, match="kebab-case"):
        freeze_protocol(
            copied,
            repository_root=tmp_path,
            source_commit="a" * 40,
            rationale="Reject path traversal before creating a freeze directory.",
            approver_role="Principal investigator",
        )
    assert not (tmp_path.parent / "outside").exists()



def test_bcqe_fcm_has_separate_validated_draft_protocol():
    report = validate_research_workspace(
        ROOT / "docs/research/registry/evidence_registry.json",
        ROOT / "docs/research/pathways/bcqe-composition/PATHWAY.json",
        ROOT / "docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json",
        repository_root=ROOT,
        validation_matrix_path=ROOT / "docs/validation/master_validation_matrix.json",
    )
    assert report["status"] == "PASS"
    assert report["pathway_id"] == "bcqe-composition"
    assert report["protocol_id"] == "bcqe-fcm-exploratory-protocol-v1"
    assert report["protocol_status"] == "DRAFT"
    assert report["protocol_data_scope"] == "RESEARCH_COHORT"



def test_detection_protocol_extension_is_validated_as_a_versioned_task_contract():
    protocol_path = ROOT / "docs/research/pathways/full-field-detection/PROTOCOL.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    _validate_detection_protocol_extension(protocol, errors)
    assert errors == []


def test_detection_protocol_extension_rejects_nonfinite_operating_thresholds():
    protocol_path = ROOT / "docs/research/pathways/full-field-detection/PROTOCOL.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    protocol["evaluation"]["score_thresholds"][0] = float("nan")
    errors: list[str] = []
    _validate_detection_protocol_extension(protocol, errors)
    assert any("must contain finite numbers" in error for error in errors)


def test_detection_protocol_extension_rejects_inconsistent_model_sizes():
    protocol_path = ROOT / "docs/research/pathways/full-field-detection/PROTOCOL.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    protocol["model"]["min_size"] = 2048
    protocol["model"]["max_size"] = 512
    errors: list[str] = []
    _validate_detection_protocol_extension(protocol, errors)
    assert "detection protocol.model.max_size is below min_size." in errors


def test_detection_protocol_freeze_hash_is_required_after_protocol_freeze():
    protocol_path = ROOT / "docs/research/pathways/full-field-detection/PROTOCOL.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    protocol["status"] = "FROZEN"
    protocol["protocol_sha256"] = "a" * 64
    errors: list[str] = []
    _validate_detection_protocol_extension(protocol, errors)
    assert any("requires a hash-linked freeze record" in error for error in errors)



def test_detector_freeze_uses_the_canonical_research_os_receipt(tmp_path):
    source = ROOT / "docs/research/pathways/full-field-detection/PROTOCOL.json"
    staged_source = (
        tmp_path
        / "docs"
        / "research"
        / "pathways"
        / "full-field-detection"
        / "PROTOCOL.json"
    )
    staged_source.parent.mkdir(parents=True)
    staged_source.write_bytes(source.read_bytes())

    frozen = freeze_protocol(
        staged_source,
        repository_root=tmp_path,
        source_commit="a" * 40,
        rationale="Synthetic contract test for canonical detector freeze receipt.",
        approver_role="Synthetic reviewer",
        status="FROZEN",
    )
    protocol_path = tmp_path / frozen["protocol_path"]
    receipt_path = tmp_path / frozen["freeze_record_path"]
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    assert protocol["status"] == "FROZEN"
    assert protocol["protocol_sha256"] == receipt["protocol_sha256"]
    assert protocol["freeze_record_sha256"] == receipt["record_sha256"]
    assert protocol["freeze_record_sha256"] == frozen["freeze_record_sha256"]

    validated, protocol_sha256, validated_receipt_path = _validate_protocol(
        protocol_path,
        "vindr-mammo",
        tmp_path,
    )
    assert validated["protocol_id"] == protocol["protocol_id"]
    assert protocol_sha256 == protocol["protocol_sha256"]
    assert validated_receipt_path == receipt_path

    workspace_report = validate_research_workspace(
        ROOT / "docs/research/registry/evidence_registry.json",
        ROOT / "docs/research/pathways/full-field-detection/PATHWAY.json",
        protocol_path,
        repository_root=ROOT,
        validation_matrix_path=ROOT / "docs/validation/master_validation_matrix.json",
    )
    assert workspace_report["status"] == "PASS"
    assert workspace_report["protocol_status"] == "FROZEN"



def test_four_mask_protocol_extensions_pass_the_research_os_schema():
    protocol_paths = [
        ROOT / "docs/research/pathways/roi-anatomy/WHOLE_BREAST_MASK_PROTOCOL.json",
        ROOT / "docs/research/pathways/roi-anatomy/PECTORAL_MASK_PROTOCOL.json",
        ROOT / "docs/research/pathways/bcqe-composition/TISSUE_COMPONENTS_MASK_PROTOCOL.json",
        ROOT / "docs/research/pathways/full-field-detection/LESION_MASK_PROTOCOL.json",
    ]
    for path in protocol_paths:
        protocol = json.loads(path.read_text(encoding="utf-8"))
        errors: list[str] = []
        _validate_mask_protocol_extension(protocol, errors)
        assert errors == [], f"{path.name}: {errors}"


def test_mask_protocol_rejects_target_family_substitution():
    path = ROOT / "docs/research/pathways/roi-anatomy/WHOLE_BREAST_MASK_PROTOCOL.json"
    protocol = json.loads(path.read_text(encoding="utf-8"))
    protocol["target_family"] = "TISSUE_COMPONENTS"
    errors: list[str] = []
    _validate_mask_protocol_extension(protocol, errors)
    assert "mask protocol pathway/target family does not match the task." in errors


def test_mask_protocol_rejects_non_divisible_patch_size_and_missing_freeze_receipt():
    path = ROOT / "docs/research/pathways/bcqe-composition/TISSUE_COMPONENTS_MASK_PROTOCOL.json"
    protocol = json.loads(path.read_text(encoding="utf-8"))
    protocol["model"]["patch_size"] = 511
    protocol["status"] = "FROZEN"
    errors: list[str] = []
    _validate_mask_protocol_extension(protocol, errors)
    assert "mask protocol.patch_size must be divisible by 2**depth." in errors
    assert any("requires a hash-linked freeze record" in item for item in errors)



def test_mask_protocol_rejects_noncontiguous_target_class_map():
    path = ROOT / "docs/research/pathways/bcqe-composition/TISSUE_COMPONENTS_MASK_PROTOCOL.json"
    protocol = json.loads(path.read_text(encoding="utf-8"))
    protocol["class_map"]["UNCERTAIN"] = 7
    errors: list[str] = []
    _validate_mask_protocol_extension(protocol, errors)
    assert "mask protocol.class_map must define contiguous positive class IDs." in errors



def test_mask_protocol_research_os_rejects_wrong_target_specific_class_ontology():
    path = ROOT / "docs/research/pathways/roi-anatomy/WHOLE_BREAST_MASK_PROTOCOL.json"
    protocol = json.loads(path.read_text(encoding="utf-8"))
    protocol["class_map"] = {"ADIPOSE": 1, "FIBROGLANDULAR": 2}
    errors: list[str] = []
    _validate_mask_protocol_extension(protocol, errors)
    assert "mask protocol.class_map does not match the target ontology." in errors
