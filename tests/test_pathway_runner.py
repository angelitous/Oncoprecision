from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace

import pytest

from oncoprecision.experiments.pathway_runner import (
    PathwayExecutionError,
    ensure_run_root_available,
    execute_pathway_runner,
    prepare_pathway_runner,
    validate_cli_output_path,
    validate_new_run_root_path,
)
from oncoprecision.experiments.registry import ExperimentRegistry
from tests.test_experiment_bundle import _make_bundle_fixture



def _test_cli_provenance_args(tmp_path):
    from oncoprecision.experiments.provenance import (
        generate_executor_keypair,
        trust_executor_key,
    )

    key_root = tmp_path / "external-key-material"
    private_key = key_root / "executor-private.pem"
    public_key = key_root / "executor-public.pem"
    trust_store = tmp_path / "external-trust-store" / "trust.json"
    generate_executor_keypair(
        private_key_path=private_key,
        public_key_path=public_key,
    )
    trust_executor_key(
        public_key_path=public_key,
        trust_store_path=trust_store,
        executor_id="pytest-executor",
        allowed_runner_ids=["synthetic-contract-assertions-v1"],
    )
    return [
        "--executor-id", "pytest-executor",
        "--signing-key", str(private_key),
        "--trust-store", str(trust_store),
    ]


def _prepare_registered_plan(tmp_path, monkeypatch):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    registry = ExperimentRegistry(tmp_path / "registry" / "experiments.sqlite3")
    registered = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    plan = prepare_pathway_runner(
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    started = registry.start_verified_run(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
        run_id="synthetic-intake-run-001",
        runner=plan.runner_id,
        host_class="pytest-linux",
    )
    return (
        registry, plan, started["payload"], root, source, intake_run,
        manifest_path, bundle_path, registered,
    )


def test_synthetic_pathway_adapter_executes_and_registers_verified_results(
    tmp_path, monkeypatch
):
    (
        registry, plan, start_receipt, *_,
    ) = _prepare_registered_plan(tmp_path, monkeypatch)

    execution = execute_pathway_runner(
        plan,
        start_receipt=start_receipt,
        run_root=tmp_path / "runs" / "synthetic-intake-run-001",
    )
    recorded = registry.record_verified_results(
        plan.manifest.experiment_id,
        report_path=execution["report_path"],
        run_root=execution["run_root"],
    )
    result_verification = registry.verify_result_evidence(
        plan.manifest.experiment_id,
        report_path=execution["report_path"],
        run_root=execution["run_root"],
    )
    state = registry.verify(plan.manifest.experiment_id)["experiments"][0]

    assert execution["status"] == "RUNNER_COMPLETED"
    assert execution["runner_id"] == "synthetic-contract-assertions-v1"
    assert execution["outcome"] == "ALL_ASSERTIONS_PASS"
    assert execution["assertion_count"] == 5
    assert execution["assertion_pass_count"] == 5
    assert recorded["status"] == "RECORDED"
    assert recorded["result_status"] == "COMPLETE_WITH_LIMITATIONS"
    assert [item["value"] for item in execution["endpoint_results"]] == [1.0, 1.0]
    assert result_verification["status"] == "PASS"
    assert result_verification["evidence_files_reverified"] is True
    assert state["last_event_type"] == "RUN_COMPLETED"
    assert state["results_recorded"] is True


def test_synthetic_runner_summary_is_byte_deterministic_for_identical_inputs(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)

    first = execute_pathway_runner(
        plan,
        start_receipt=start_receipt,
        run_root=tmp_path / "runs" / "determinism-a",
    )
    second = execute_pathway_runner(
        plan,
        start_receipt=start_receipt,
        run_root=tmp_path / "runs" / "determinism-b",
    )

    first_bytes = (first["run_root"] / "runner-summary.json").read_bytes()
    second_bytes = (second["run_root"] / "runner-summary.json").read_bytes()
    assert first_bytes == second_bytes
    assert hashlib.sha256(first_bytes).hexdigest() == hashlib.sha256(second_bytes).hexdigest()
    assert first["endpoint_results"] == second["endpoint_results"]


def test_synthetic_runner_requires_its_exact_verified_start_receipt(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    altered = dict(start_receipt)
    altered["execution_context_sha256"] = "f" * 64

    with pytest.raises(PathwayExecutionError, match="RUNNER_START_RECEIPT_MISMATCH"):
        execute_pathway_runner(
            plan,
            start_receipt=altered,
            run_root=tmp_path / "runs" / "invalid-start",
        )


def test_synthetic_runner_revalidates_bundle_again_after_run_start(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    split_audit = plan.repository_root / "experiments" / "split-audit.json"
    audit = json.loads(split_audit.read_text(encoding="utf-8"))
    audit["leakage_count"] = 1
    split_audit.write_text(json.dumps(audit), encoding="utf-8")

    with pytest.raises(PathwayExecutionError, match="RUNNER_BUNDLE_NOT_VALID|RUNNER_BUNDLE_CHANGED_AFTER_START"):
        execute_pathway_runner(
            plan,
            start_receipt=start_receipt,
            run_root=tmp_path / "runs" / "bundle-drift",
        )


def test_synthetic_runner_rejects_a_nonallowlisted_runner_id(tmp_path, monkeypatch):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    altered = replace(plan, runner_id="arbitrary-model-runner")

    with pytest.raises(PathwayExecutionError, match="RUNNER_START_RECEIPT_MISMATCH"):
        execute_pathway_runner(
            altered,
            start_receipt=start_receipt,
            run_root=tmp_path / "runs" / "unknown-runner",
        )


def test_synthetic_runner_does_not_overwrite_an_existing_run_directory(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    run_root = tmp_path / "runs" / "existing"
    run_root.mkdir(parents=True)
    sentinel = run_root / "sentinel.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    with pytest.raises(PathwayExecutionError, match="RUN_ROOT_ALREADY_EXISTS"):
        execute_pathway_runner(
            plan,
            start_receipt=start_receipt,
            run_root=run_root,
        )
    assert sentinel.read_text(encoding="utf-8") == "preserve"


def test_run_root_creation_rejects_symlinked_parent(tmp_path):
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    symlink_parent = tmp_path / "linked-parent"
    try:
        symlink_parent.symlink_to(real_parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory symlinks are not available on this platform.")

    with pytest.raises(PathwayExecutionError, match="RUN_ROOT_PARENT_SYMLINK_FORBIDDEN"):
        ensure_run_root_available(symlink_parent / "run-001")
    assert not (real_parent / "run-001").exists()


def test_runner_configuration_cannot_be_changed_after_bundle_preparation(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    plan.config_path.write_text(
        json.dumps({
            "schema_version": "1.0",
            "random_seeds": plan.manifest.payload["random_seeds"],
            "parameters": {
                "mode": "synthetic-contract-only",
                "runner": {
                    "runner_id": "synthetic-contract-assertions-v1",
                    "runner_version": "1.0",
                    "assertions": [],
                },
            },
        }),
        encoding="utf-8",
    )

    with pytest.raises(PathwayExecutionError, match="RUNNER_CONFIG_CHANGED_AFTER_START"):
        execute_pathway_runner(
            plan,
            start_receipt=start_receipt,
            run_root=tmp_path / "runs" / "config-drift",
        )



def test_run_pathway_cli_executes_registers_and_reverifies_in_one_command(
    tmp_path, monkeypatch, capsys
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    registry_path = tmp_path / "registry" / "cli-experiments.sqlite3"
    run_root = tmp_path / "runs" / "cli-run-001"
    output_path = tmp_path / "cli-output.json"
    provenance_args = _test_cli_provenance_args(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(root),
            "--run-id", "cli-run-001",
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(registry_path),
            "--output-json", str(output_path),
        ] + provenance_args,
    )

    from oncoprecision.cli import main

    exit_code = main()
    cli_report = json.loads(output_path.read_text(encoding="utf-8"))
    registry = ExperimentRegistry(registry_path)
    verification = registry.verify(manifest.experiment_id)
    printed = capsys.readouterr().out

    assert exit_code == 0
    assert cli_report["status"] == "RECORDED"
    assert cli_report["bundle_registration"] == "REGISTERED"
    assert cli_report["assertion_outcome"] == "ALL_ASSERTIONS_PASS"
    assert cli_report["assertion_count"] == 5
    assert cli_report["assertion_pass_count"] == 5
    assert cli_report["evidence_reverification"] == "PASS"
    assert verification["status"] == "PASS"
    assert verification["experiments"][0]["last_event_type"] == "RUN_COMPLETED"
    assert (run_root / "runner-summary.json").is_file()
    assert (run_root / "result-report.json").is_file()
    assert str(source) not in printed
    assert str(intake_run) not in printed



def test_failed_synthetic_assertion_is_recorded_but_cli_returns_nonzero(
    tmp_path, monkeypatch
):
    import oncoprecision.experiments.pathway_runner as runner_module

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    registry_path = tmp_path / "registry" / "failed-assertion.sqlite3"
    run_root = tmp_path / "runs" / "failed-assertion"
    output_path = tmp_path / "failed-assertion-output.json"
    provenance_args = _test_cli_provenance_args(tmp_path)
    original_check = runner_module._evaluate_check

    def one_failed_check(plan, check_id):
        if check_id == "CONFIG_SEED_BINDING":
            return False, {"config_sha256": "drift"}, {"config_sha256": "frozen"}
        return original_check(plan, check_id)

    monkeypatch.setattr(runner_module, "_evaluate_check", one_failed_check)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(root),
            "--run-id", "failed-assertion-run",
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(registry_path),
            "--output-json", str(output_path),
        ] + provenance_args,
    )

    from oncoprecision.cli import main

    exit_code = main()
    cli_report = json.loads(output_path.read_text(encoding="utf-8"))
    registry = ExperimentRegistry(registry_path)
    state = registry.verify(manifest.experiment_id)["experiments"][0]

    assert exit_code == 1
    assert cli_report["status"] == "RECORDED"
    assert cli_report["bundle_registration"] == "REGISTERED"
    assert cli_report["assertion_outcome"] == "ASSERTION_FAILURES"
    assert cli_report["assertion_pass_count"] == 4
    assert cli_report["evidence_reverification"] == "PASS"
    assert state["last_event_type"] == "RUN_COMPLETED"
    assert state["result_status"] == "COMPLETE_WITH_LIMITATIONS"
    summary = json.loads((run_root / "runner-summary.json").read_text(encoding="utf-8"))
    failed = [item for item in summary["assertion_results"] if item["status"] == "FAIL"]
    assert len(failed) == 1
    assert failed[0]["check_id"] == "CONFIG_SEED_BINDING"



def test_run_root_cannot_be_created_inside_source_or_intake_inputs(
    tmp_path, monkeypatch
):
    _, plan, _, *_ = _prepare_registered_plan(tmp_path, monkeypatch)

    with pytest.raises(PathwayExecutionError, match="RUN_ROOT_OVERLAPS_PROTECTED_INPUT"):
        validate_new_run_root_path(
            plan.source_dir / "generated-run",
            protected_roots=(plan.source_dir, plan.intake_run_dir),
        )
    with pytest.raises(PathwayExecutionError, match="RUN_ROOT_OVERLAPS_PROTECTED_INPUT"):
        validate_new_run_root_path(
            plan.intake_run_dir / "generated-run",
            protected_roots=(plan.source_dir, plan.intake_run_dir),
        )


def test_cli_summary_path_cannot_overwrite_verified_run_artifacts(tmp_path):
    run_root = tmp_path / "run-001"
    output_path = run_root / "result-report.json"

    with pytest.raises(PathwayExecutionError, match="CLI_OUTPUT_PATH_INSIDE_RUN_ROOT"):
        validate_cli_output_path(output_path, run_root)


def test_cli_summary_path_refuses_existing_or_symlinked_destination(tmp_path):
    run_root = tmp_path / "run-001"
    output_path = tmp_path / "summary.json"
    output_path.write_text("preserve", encoding="utf-8")

    with pytest.raises(PathwayExecutionError, match="CLI_OUTPUT_PATH_ALREADY_EXISTS"):
        validate_cli_output_path(output_path, run_root)



def test_mutated_in_memory_runner_plan_cannot_change_frozen_assertions(
    tmp_path, monkeypatch
):
    _, plan, start_receipt, *_ = _prepare_registered_plan(tmp_path, monkeypatch)
    plan.assertions[0]["check_id"] = "INTAKE_RUN_VERIFIED"

    with pytest.raises(PathwayExecutionError, match="RUNNER_PLAN_CHANGED_AFTER_PREPARATION"):
        execute_pathway_runner(
            plan,
            start_receipt=start_receipt,
            run_root=tmp_path / "runs" / "mutated-plan",
        )



def test_runner_exception_after_start_records_sanitized_failed_terminal_event(
    tmp_path, monkeypatch, capsys
):
    import oncoprecision.experiments.pathway_runner as runner_module

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    registry_path = tmp_path / "registry" / "runner-failure.sqlite3"
    run_root = tmp_path / "runs" / "runner-failure"
    provenance_args = _test_cli_provenance_args(tmp_path)
    original_check = runner_module._evaluate_check

    def interrupted_check(plan, check_id):
        if check_id == "CONFIG_SEED_BINDING":
            raise PathwayExecutionError("RUNNER_CONFIG_CHANGED_AFTER_START")
        return original_check(plan, check_id)

    monkeypatch.setattr(runner_module, "_evaluate_check", interrupted_check)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(root),
            "--run-id", "runner-failure-run",
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(registry_path),
        ] + provenance_args,
    )

    from oncoprecision.cli import main

    with pytest.raises(SystemExit) as error:
        main()

    registry = ExperimentRegistry(registry_path)
    verification = registry.verify(manifest.experiment_id)
    state = verification["experiments"][0]
    with registry._connect() as connection:
        payload = json.loads(connection.execute(
            "SELECT payload_json FROM run_events WHERE experiment_id=? "
            "ORDER BY sequence_number DESC LIMIT 1",
            (manifest.experiment_id,),
        ).fetchone()[0])
    captured = capsys.readouterr()

    assert error.value.code == 2
    assert verification["status"] == "PASS"
    assert state["last_event_type"] == "RUN_FAILED"
    assert payload["failure_code"] == "RUNNER_CONFIG_CHANGED_AFTER_START"
    assert payload["runner_id"] == "synthetic-contract-assertions-v1"
    assert str(source) not in captured.out + captured.err
    assert str(intake_run) not in captured.out + captured.err
    assert not (run_root / "result-report.json").exists()
