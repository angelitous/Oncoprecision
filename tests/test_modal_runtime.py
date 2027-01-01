from __future__ import annotations

import json

import pytest

from oncoprecision.training import modal_runtime


def _manifest(**overrides):
    value = {
        "schema_version": "1.0",
        "dataset_id": "synthetic-density-cycle-v1",
        "dataset_version": "1",
        "approval_status": "APPROVED",
        "data_classification": "SYNTHETIC_ONLY",
        "contains_phi": False,
        "dataset_manifest_sha256": "a" * 64,
        "source_license": "INTERNAL_SYNTHETIC",
        "authorization_reference": "SYNTHETIC_SOFTWARE_VALIDATION",
        "privacy_review_reference": "NOT_APPLICABLE",
    }
    value.update(overrides)
    return value


def _disabled_policy(**overrides):
    value = {
        "schema_version": "1.0",
        "provider": "modal",
        "execution_enabled": False,
        "data_classification": "SYNTHETIC_ONLY",
        "contains_phi": False,
        "grant_type": "",
        "grant_reference": "",
        "credits_awarded_usd": 0,
        "credits_remaining_usd": 0,
        "spend_limit_usd": 0,
        "gpu_hourly_cost_ceiling_usd": 0,
        "max_cost_per_job_usd": 0,
        "max_gpu_seconds_per_job": 0,
        "max_jobs_per_event": 0,
        "max_concurrent_workers": 1,
        "spend_controls_verified": False,
        "operator_approval_reference": "",
    }
    value.update(overrides)
    return value


def _enabled_policy(**overrides):
    value = _disabled_policy(
        execution_enabled=True,
        grant_type="MODAL_FOR_BUILDERS",
        grant_reference="modal-grant-2027-001",
        credits_awarded_usd=1000.0,
        credits_remaining_usd=1000.0,
        spend_limit_usd=100.0,
        gpu_hourly_cost_ceiling_usd=1.0,
        max_cost_per_job_usd=2.0,
        max_gpu_seconds_per_job=3600,
        max_jobs_per_event=2,
        spend_controls_verified=True,
        operator_approval_reference="operator-approval-2027-001",
    )
    value.update(overrides)
    return value


def _config(tmp_path):
    path = tmp_path / "supervisor.json"
    path.write_text('{"schema_version":"1.0"}\n', encoding="utf-8")
    return path


def test_default_modal_policy_is_disabled_without_credits():
    policy = modal_runtime.validate_modal_execution_policy(_disabled_policy())
    assert policy["execution_enabled"] is False

    result = modal_runtime.decide_modal_cycle(
        policy,
        _manifest(),
        {},
        config_path=_config_path_for_disabled_test(),
        source_root=_source_root_for_disabled_test(),
    )
    assert result["action"] == "BLOCKED"
    assert result["reason_code"] == "MODAL_GPU_EXECUTION_DISABLED_NO_APPROVED_CREDITS"


def _config_path_for_disabled_test():
    from pathlib import Path
    return Path(__file__).resolve()


def _source_root_for_disabled_test():
    from pathlib import Path
    return Path(__file__).resolve().parents[1]


def test_modal_policy_rejects_phi_data_and_unverified_spend_controls():
    with pytest.raises(modal_runtime.ModalRuntimeError, match="MODAL_PHI_DATA_PROHIBITED"):
        modal_runtime.validate_modal_execution_policy(
            _enabled_policy(contains_phi=True)
        )
    with pytest.raises(
        modal_runtime.ModalRuntimeError,
        match="MODAL_HARD_SPEND_CONTROLS_NOT_VERIFIED",
    ):
        modal_runtime.validate_modal_execution_policy(
            _enabled_policy(spend_controls_verified=False)
        )


def test_modal_policy_rejects_cost_cap_that_is_below_projected_maximum():
    with pytest.raises(
        modal_runtime.ModalRuntimeError,
        match="MODAL_PROJECTED_JOB_COST_EXCEEDS_JOB_CAP",
    ):
        modal_runtime.validate_modal_execution_policy(
            _enabled_policy(max_cost_per_job_usd=0.10)
        )


def test_modal_policy_rejects_public_deidentified_data_without_review():
    with pytest.raises(
        modal_runtime.ModalRuntimeError,
        match="MODAL_PUBLIC_DATA_PRIVACY_REVIEW_REQUIRED",
    ):
        modal_runtime.validate_research_input_manifest(
            _manifest(
                data_classification="PUBLIC_DEIDENTIFIED",
                privacy_review_reference="",
            )
        )


def test_modal_policy_rejects_unapproved_or_phi_manifest():
    with pytest.raises(modal_runtime.ModalRuntimeError, match="MODAL_INPUTS_NOT_APPROVED"):
        modal_runtime.validate_research_input_manifest(
            _manifest(approval_status="PENDING")
        )
    with pytest.raises(modal_runtime.ModalRuntimeError, match="MODAL_PHI_DATA_PROHIBITED"):
        modal_runtime.validate_research_input_manifest(_manifest(contains_phi=True))


def test_modal_event_fingerprint_changes_when_code_or_dataset_changes(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "worker.py").write_text("print('v1')\n", encoding="utf-8")
    config = _config(tmp_path)
    manifest = _manifest()

    first = modal_runtime.build_research_event_fingerprint(
        manifest,
        config_path=config,
        source_root=source,
    )
    (source / "worker.py").write_text("print('v2')\n", encoding="utf-8")
    second = modal_runtime.build_research_event_fingerprint(
        manifest,
        config_path=config,
        source_root=source,
    )
    third = modal_runtime.build_research_event_fingerprint(
        _manifest(dataset_manifest_sha256="b" * 64),
        config_path=config,
        source_root=source,
    )
    assert first != second
    assert second != third


def test_modal_scheduler_runs_new_event_then_becomes_noop(tmp_path):
    policy = _enabled_policy()
    manifest = _manifest()
    config = _config(tmp_path)
    source = tmp_path / "source"
    source.mkdir()
    (source / "worker.py").write_text("print('stable')\n", encoding="utf-8")

    initial = modal_runtime.decide_modal_cycle(
        policy, manifest, {}, config_path=config, source_root=source
    )
    assert initial["action"] == "RUN_NEW"

    terminal_state = {
        "event_sha256": initial["event_sha256"],
        "last_status": "COMPLETED",
        "attempts_for_event": 1,
        "estimated_spend_usd": initial["projected_job_cost_usd"],
    }
    unchanged = modal_runtime.decide_modal_cycle(
        policy, manifest, terminal_state, config_path=config, source_root=source
    )
    assert unchanged["action"] == "NOOP"


def test_modal_scheduler_only_retries_recoverable_events_within_limit(tmp_path):
    policy = _enabled_policy(max_jobs_per_event=2)
    manifest = _manifest()
    config = _config(tmp_path)
    source = tmp_path / "source"
    source.mkdir()
    (source / "worker.py").write_text("print('stable')\n", encoding="utf-8")

    first = modal_runtime.build_research_event_fingerprint(
        manifest, config_path=config, source_root=source
    )
    retry = modal_runtime.decide_modal_cycle(
        policy,
        manifest,
        {
            "event_sha256": first,
            "last_status": "RECOVERABLE",
            "attempts_for_event": 1,
            "estimated_spend_usd": 0.5,
        },
        config_path=config,
        source_root=source,
    )
    blocked = modal_runtime.decide_modal_cycle(
        policy,
        manifest,
        {
            "event_sha256": first,
            "last_status": "RECOVERABLE",
            "attempts_for_event": 2,
            "estimated_spend_usd": 0.5,
        },
        config_path=config,
        source_root=source,
    )
    assert retry["action"] == "RETRY_RECOVERABLE"
    assert blocked["action"] == "BLOCKED"
    assert blocked["reason_code"] == "MODAL_MAX_JOBS_PER_EVENT_REACHED"


def test_modal_scheduler_never_retries_governance_blocked_state(tmp_path):
    policy = _enabled_policy()
    manifest = _manifest()
    config = _config(tmp_path)
    source = tmp_path / "source"
    source.mkdir()
    (source / "worker.py").write_text("print('stable')\n", encoding="utf-8")
    event = modal_runtime.build_research_event_fingerprint(
        manifest, config_path=config, source_root=source
    )
    decision = modal_runtime.decide_modal_cycle(
        policy,
        manifest,
        {
            "event_sha256": event,
            "last_status": "BLOCKED",
            "attempts_for_event": 1,
            "estimated_spend_usd": 0.5,
        },
        config_path=config,
        source_root=source,
    )
    assert decision["action"] == "NOOP"


def test_modal_scheduler_blocks_when_projected_budget_is_exhausted(tmp_path):
    policy = _enabled_policy()
    decision = modal_runtime.decide_modal_cycle(
        policy,
        _manifest(),
        {"estimated_spend_usd": 99.5},
        config_path=_config(tmp_path),
        source_root=_source_root_for_disabled_test(),
    )
    assert decision["action"] == "BLOCKED"
    assert decision["reason_code"] == "MODAL_REMAINING_BUDGET_BELOW_PROJECTED_JOB_COST"



def test_modal_source_fingerprint_excludes_local_secret_and_environment_files(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    worker = source / "worker.py"
    worker.write_text("print('stable')\\n", encoding="utf-8")
    first = modal_runtime.hash_source_tree(source)

    secret_dir = source / ".oncoprecision"
    secret_dir.mkdir()
    (secret_dir / "credentials.json").write_text('{"token":"never-hash"}', encoding="utf-8")
    (source / ".env").write_text("API_KEY=never-hash", encoding="utf-8")
    (source / "secrets").mkdir()
    (source / "secrets" / "identity.pem").write_text("private-key", encoding="utf-8")

    second = modal_runtime.hash_source_tree(source)
    assert first == second


def test_modal_atomic_state_writer_round_trips(tmp_path):
    path = tmp_path / "state" / "modal-state.json"
    modal_runtime.write_json_atomic(path, {"last_status": "COMPLETED", "attempts": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "last_status": "COMPLETED",
        "attempts": 1,
    }
