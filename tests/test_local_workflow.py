from __future__ import annotations

import json
from pathlib import Path

import pytest

from oncoprecision.local_workflow import (
    LocalWorkflowError,
    prepare_local_workflow,
    run_local_workflow,
)


def _record_payload(accepted: bool = True) -> dict:
    payload = {
        "dataset_id": "local-test-dataset",
        "name": "Local test dataset",
        "source": "local-fixture",
        "version": "1",
    }
    if accepted:
        payload.update({
            "license_id": "CC-BY-4.0",
            "license_reference": "https://example.org/license",
            "validation_status": "VALIDATED",
            "academic_use": "ALLOWED",
            "rights_holder": "Research institution",
            "permitted_use_scope": "Retrospective research only",
            "redistribution_conditions": "No redistribution of source images",
            "research_restrictions": "Approved institutional research",
            "consent_status": "NOT_APPLICABLE",
            "ethics_status": "APPROVED",
            "deidentification_status": "VERIFIED_FOR_RESEARCH",
            "authorization_date": "2026-12-22",
            "authorization_evidence_reference": "ethics-approval-2026-001",
            "responsible_for_intake": "data-steward",
        })
    return payload


def _workspace(tmp_path: Path, *, accepted: bool = True) -> dict:
    repo = tmp_path / "repo"
    source = tmp_path / "source"
    results = tmp_path / "results"
    repo.mkdir()
    source.mkdir()
    results.mkdir()
    (source / "fixture.dcm").write_bytes(b"not-decoded-in-preflight")
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(json.dumps(_record_payload(accepted)), encoding="utf-8")
    return {
        "input_dir": source,
        "dataset_record_path": record_path,
        "registry_path": repo / ".oncoprecision" / "datasets.sqlite3",
        "output_dir": results / "run-001",
        "repo_root": repo,
        "identity_key_env": "ONCOPRECISION_TEST_IDENTITY_KEY",
    }


def _successful_command_runner(record_payload: dict):
    from oncoprecision.governance.contracts import DatasetRecord

    record = DatasetRecord.from_dict(record_payload)

    def run(arguments: list[str]) -> int:
        if arguments[:2] == ["intake", "verify-run"]:
            output_path = Path(arguments[arguments.index("--output-json") + 1])
            output_path.write_text(json.dumps({
                "verification_status": "VERIFIED",
                "check_counts": {"passed": 12, "warnings": 0, "failed": 0},
            }), encoding="utf-8")
            return 0

        assert arguments[0] == "intake"
        output_dir = Path(arguments[arguments.index("--output-dir") + 1])
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "intake_report.json").write_text(json.dumps({
            "dataset_id": record.dataset_id,
            "admission_status": record.admission_status.value,
            "research_use_gate": record.academic_research_use_gate,
            "run_status": "COMPLETED",
            "file_count": 1,
            "unique_content_count": 1,
            "aime_decoded_image_count": 1 if record.academic_research_use_gate == "PASS" else 0,
            "file_processing_status_counts": {"PROCESSED": 1}
                if record.academic_research_use_gate == "PASS"
                else {"NOT_ATTEMPTED": 1},
            "qc": {"status": "PASS" if record.academic_research_use_gate == "PASS" else "ABSTAIN"},
        }), encoding="utf-8")
        return 0

    return run


def test_preflight_is_read_only_and_reports_governance_gate(tmp_path, monkeypatch):
    values = _workspace(tmp_path, accepted=False)
    monkeypatch.setenv(values["identity_key_env"], "x" * 40)

    report = run_local_workflow(
        **values,
        preflight_only=True,
        command_runner=lambda _arguments: pytest.fail("preflight must not run commands"),
    )

    assert report["workflow_status"] == "PREFLIGHT_PASS"
    assert report["research_use_gate"] == "REVIEW_REQUIRED"
    assert report["pixel_data_decoded"] is False
    assert report["write_performed"] is False
    assert not values["output_dir"].exists()
    assert not values["output_dir"].with_name("run-001.workflow.json").exists()


def test_local_run_calls_intake_then_independent_verifier_and_writes_summary(
    tmp_path, monkeypatch
):
    values = _workspace(tmp_path, accepted=True)
    monkeypatch.setenv(values["identity_key_env"], "k" * 40)
    calls = []
    runner = _successful_command_runner(_record_payload(accepted=True))

    def tracked(arguments):
        calls.append(list(arguments))
        return runner(arguments)

    report = run_local_workflow(**values, command_runner=tracked)

    assert report["workflow_status"] == "VERIFIED"
    assert report["exit_code"] == 0
    assert report["verification_status"] == "VERIFIED"
    assert [call[:2] for call in calls] == [["intake", "--input-dir"], ["intake", "verify-run"]]
    assert report["execution_mode"] == "LOCAL_ONLY"
    assert report["network_access"] == "NOT_USED"
    assert report["clinical_interpretation"] is False
    assert report["aime_decoded_image_count"] == 1

    report_path = values["output_dir"].with_name("run-001.workflow.json")
    persisted = json.loads(report_path.read_text(encoding="utf-8"))
    assert persisted["workflow_status"] == "VERIFIED"
    assert "k" * 40 not in report_path.read_text(encoding="utf-8")
    assert str(values["input_dir"]) not in report_path.read_text(encoding="utf-8")


def test_local_run_keeps_governance_review_as_a_block_even_when_artifacts_verify(
    tmp_path, monkeypatch
):
    values = _workspace(tmp_path, accepted=False)
    monkeypatch.setenv(values["identity_key_env"], "s" * 40)
    runner = _successful_command_runner(_record_payload(accepted=False))

    report = run_local_workflow(**values, command_runner=runner)

    assert report["workflow_status"] == "VERIFIED_GOVERNANCE_BLOCKED"
    assert report["verification_status"] == "VERIFIED"
    assert report["aime_decoded_image_count"] == 0
    assert report["exit_code"] == 2


def test_preflight_rejects_short_key_before_creating_output(tmp_path, monkeypatch):
    values = _workspace(tmp_path)
    monkeypatch.setenv(values["identity_key_env"], "short")

    with pytest.raises(LocalWorkflowError, match="LOCAL_IDENTITY_KEY_MISSING_OR_TOO_SHORT"):
        prepare_local_workflow(**values)

    assert not values["output_dir"].exists()


def test_preflight_rejects_output_inside_source_tree(tmp_path, monkeypatch):
    values = _workspace(tmp_path)
    monkeypatch.setenv(values["identity_key_env"], "z" * 40)
    values["output_dir"] = values["input_dir"] / "run-output"

    with pytest.raises(LocalWorkflowError, match="LOCAL_OUTPUT_OVERLAPS_SOURCE"):
        prepare_local_workflow(**values)


def test_preflight_rejects_repository_output_to_avoid_raw_data_in_git(tmp_path, monkeypatch):
    values = _workspace(tmp_path)
    monkeypatch.setenv(values["identity_key_env"], "z" * 40)
    values["output_dir"] = values["repo_root"] / "research-output"

    with pytest.raises(LocalWorkflowError, match="LOCAL_OUTPUT_INSIDE_REPOSITORY"):
        prepare_local_workflow(**values)


def test_preflight_rejects_input_symlinks(tmp_path, monkeypatch):
    values = _workspace(tmp_path)
    monkeypatch.setenv(values["identity_key_env"], "z" * 40)
    link = values["input_dir"] / "alias.dcm"
    try:
        link.symlink_to(values["input_dir"] / "fixture.dcm")
    except (NotImplementedError, OSError):
        pytest.skip("Symlink creation is not available on this runner.")

    with pytest.raises(LocalWorkflowError, match="LOCAL_INPUT_SYMLINK_REJECTED"):
        prepare_local_workflow(**values)


def test_actual_local_run_executes_canonical_intake_and_verifies_real_dicom(
    tmp_path, monkeypatch, capsys
):
    from oncoprecision.cli import main
    from tests.test_intake import authorized_synthetic_record, make_dicom

    repo = tmp_path / "repo"
    source = tmp_path / "source"
    results = tmp_path / "results"
    repo.mkdir()
    source.mkdir()
    results.mkdir()
    make_dicom(source / "synthetic.dcm")
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(
        json.dumps(authorized_synthetic_record("local-e2e", "Local E2E synthetic").to_dict()),
        encoding="utf-8",
    )
    output_dir = results / "run-001"
    workflow_report = results / "run-001.workflow.json"
    registry = repo / ".oncoprecision" / "datasets.json"
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", "local-e2e-key-" + "x" * 40)

    exit_code = main([
        "local-run",
        "--input-dir", str(source),
        "--dataset-record", str(record_path),
        "--registry", str(registry),
        "--output-dir", str(output_dir),
        "--repo-root", str(repo),
    ])
    capsys.readouterr()

    report = json.loads(workflow_report.read_text(encoding="utf-8"))
    assert exit_code in (0, 2)
    assert report["workflow_status"] in {"VERIFIED", "VERIFIED_WITH_REVIEW", "VERIFIED_WITH_WARNINGS"}
    assert report["verification_status"] in {"VERIFIED", "VERIFIED_WITH_WARNINGS"}
    assert report["admission_status"] == "ACCEPTED"
    assert report["aime_decoded_image_count"] == 1
    assert (output_dir / "run_integrity_manifest.json").is_file()
    assert (output_dir / "intake_report.json").is_file()
    report_text = workflow_report.read_text(encoding="utf-8")
    assert "SENSITIVE_PATIENT_ID" not in report_text
    assert "Sensitive^Name" not in report_text
    assert "local-e2e-key-" not in report_text


def test_failed_intake_never_runs_verifier_and_records_failure(tmp_path, monkeypatch):
    values = _workspace(tmp_path)
    monkeypatch.setenv(values["identity_key_env"], "z" * 40)
    calls = []

    def runner(arguments):
        calls.append(arguments)
        return 1

    report = run_local_workflow(**values, command_runner=runner)

    assert report["workflow_status"] == "FAILED"
    assert report["failure_code"] == "LOCAL_INTAKE_FAILED_OR_FINAL_REPORT_MISSING"
    assert len(calls) == 1
    assert json.loads(
        values["output_dir"].with_name("run-001.workflow.json").read_text(encoding="utf-8")
    )["exit_code"] == 1
