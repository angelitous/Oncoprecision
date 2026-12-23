import copy
import json
from pathlib import Path
import sys

from oncoprecision.cli import main as cli_main
from oncoprecision.research_os import compute_protocol_sha256, validate_research_workspace

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "research" / "registry" / "evidence_registry.json"
PATHWAY = ROOT / "docs" / "research" / "pathways" / "dataset-intake-governance" / "PATHWAY.json"
PROTOCOL = ROOT / "docs" / "research" / "pathways" / "dataset-intake-governance" / "PROTOCOL.json"
MATRIX = ROOT / "docs" / "validation" / "master_validation_matrix.json"


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _validate(tmp_path: Path, *, evidence=None, pathway=None, protocol=None):
    paths = []
    for name, source, value in (
        ("evidence.json", EVIDENCE, evidence),
        ("pathway.json", PATHWAY, pathway),
        ("protocol.json", PROTOCOL, protocol),
    ):
        target = tmp_path / name
        target.write_text(json.dumps(value if value is not None else _load(source)), encoding="utf-8")
        paths.append(target)
    return validate_research_workspace(
        paths[0], paths[1], paths[2], repository_root=ROOT, validation_matrix_path=MATRIX
    )


def test_p0_seed_workspace_passes_contract_and_traceability_checks():
    report = validate_research_workspace(
        EVIDENCE, PATHWAY, PROTOCOL, repository_root=ROOT, validation_matrix_path=MATRIX
    )
    assert report["status"] == "PASS"
    assert report["evidence_record_count"] == 23
    assert report["pathway_id"] == "dataset-intake-governance"
    assert report["protocol_data_scope"] == "SYNTHETIC_SOFTWARE_FIXTURES"
    assert report["errors"] == []


def test_research_pathway_rejects_unresolved_evidence(tmp_path):
    pathway = _load(PATHWAY)
    pathway["evidence_ids"] = ["missing-evidence-record"]
    report = _validate(tmp_path, pathway=pathway)
    assert report["status"] == "NOT_VALID"
    assert any("unresolved evidence" in item for item in report["errors"])


def test_research_pathway_rejects_source_paths_not_in_validation_matrix(tmp_path):
    pathway = _load(PATHWAY)
    pathway["source_paths"].append("src/oncoprecision/phantom/dqe.py")
    report = _validate(tmp_path, pathway=pathway)
    assert report["status"] == "NOT_VALID"
    assert any("not all declared in the validation matrix" in item for item in report["errors"])


def test_internal_evidence_rejects_path_traversal(tmp_path):
    evidence = _load(EVIDENCE)
    evidence["evidence"][0]["reference"] = "../README.md"
    report = _validate(tmp_path, evidence=evidence)
    assert report["status"] == "NOT_VALID"
    assert any("safe repository file" in item for item in report["errors"])


def test_research_cohort_protocol_requires_patient_grouped_splits(tmp_path):
    protocol = _load(PROTOCOL)
    protocol["data_scope"] = "RESEARCH_COHORT"
    protocol["patient_grouping_key"] = "IMAGE"
    protocol["split_strategy"] = "RANDOM_IMAGE_SPLIT"
    protocol["sealed_test_policy"] = "TEST_CAN_BE_TUNED"
    report = _validate(tmp_path, protocol=protocol)
    assert report["status"] == "NOT_VALID"
    assert any("does not match its data scope" in item for item in report["errors"])


def test_protocol_lock_hash_detects_post_freeze_changes(tmp_path):
    protocol = _load(PROTOCOL)
    protocol["status"] = "FROZEN"
    protocol["data_scope"] = "RESEARCH_COHORT"
    protocol["patient_grouping_key"] = "PATIENT"
    protocol["split_strategy"] = "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
    protocol["sealed_test_policy"] = "NO_TEST_ACCESS_BEFORE_FREEZE"
    protocol["freeze_record_reference"] = "https://example.org/preregistration/123"
    protocol["protocol_sha256"] = None
    protocol["protocol_sha256"] = compute_protocol_sha256(protocol)
    assert _validate(tmp_path, protocol=protocol)["status"] == "PASS"
    protocol["primary_endpoint"] = "Changed after freeze"
    report = _validate(tmp_path, protocol=protocol)
    assert report["status"] == "NOT_VALID"
    assert any("does not match its contents" in item for item in report["errors"])


def test_duplicate_json_keys_are_rejected_without_exposing_file_path(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema_version":"1.0","schema_version":"1.0"}', encoding="utf-8")
    report = validate_research_workspace(
        bad, PATHWAY, PROTOCOL, repository_root=ROOT, validation_matrix_path=MATRIX
    )
    assert report["status"] == "NOT_VALID"
    assert "strict JSON" in report["errors"][0]
    assert str(tmp_path) not in json.dumps(report)


def test_research_cli_validates_workspace_and_writes_machine_report(tmp_path, monkeypatch, capsys):
    output = tmp_path / "research-os-report.json"
    monkeypatch.setattr(sys, "argv", [
        "oncoprecision", "research", "validate-workspace",
        "--evidence-registry", str(EVIDENCE),
        "--pathway", str(PATHWAY),
        "--protocol", str(PROTOCOL),
        "--matrix", str(MATRIX),
        "--repo-root", str(ROOT),
        "--output-json", str(output),
    ])
    assert cli_main() == 0
    stdout = capsys.readouterr().out
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    assert "VERIFIED means" in report["limitations"][0]
    assert json.loads(stdout)["pathway_id"] == "dataset-intake-governance"


def test_unknown_protocol_schema_fields_are_rejected(tmp_path):
    protocol = _load(PROTOCOL)
    protocol["unexpected"] = True
    report = _validate(tmp_path, protocol=protocol)
    assert report["status"] == "NOT_VALID"
    assert any("unknown fields" in item for item in report["errors"])


def test_nvce_and_mlle_draft_pathways_validate_with_task_bound_protocols():
    for pathway_id, task_id in (
        ("nvce", "nvce-feature-stability"),
        ("mlle", "mlle-2d-measurement"),
    ):
        pathway = ROOT / "docs" / "research" / "pathways" / pathway_id
        report = validate_research_workspace(
            EVIDENCE,
            pathway / "PATHWAY.json",
            pathway / "PROTOCOL.json",
            repository_root=ROOT,
            validation_matrix_path=MATRIX,
        )
        assert report["status"] == "PASS", report["errors"]
        assert report["pathway_id"] == pathway_id
        assert report["protocol_status"] == "DRAFT"
        assert report["errors"] == []


def test_analytics_protocol_task_id_must_match_pathway(tmp_path):
    pathway = _load(ROOT / "docs" / "research" / "pathways" / "nvce" / "PATHWAY.json")
    protocol = _load(ROOT / "docs" / "research" / "pathways" / "nvce" / "PROTOCOL.json")
    protocol["task_id"] = "mlle-2d-measurement"
    report = _validate(tmp_path, pathway=pathway, protocol=protocol)
    assert report["status"] == "NOT_VALID"
    assert any("task_id does not match its pathway" in item for item in report["errors"])


def test_analytics_protocol_task_id_is_not_allowed_for_unregistered_pathways(tmp_path):
    protocol = _load(PROTOCOL)
    protocol["task_id"] = "malignancy-pathology-linked"
    report = _validate(tmp_path, protocol=protocol)
    assert report["status"] == "NOT_VALID"
    assert any("only supported for registered NVCE/MLLE tasks" in item for item in report["errors"])


def test_protocol_hash_helper_is_deterministic():
    protocol = _load(PROTOCOL)
    assert compute_protocol_sha256(protocol) == compute_protocol_sha256(copy.deepcopy(protocol))
