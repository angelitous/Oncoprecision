from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from oncoprecision.training import lightning_runtime as runtime


_SUBMITTER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "lightning" / "submit_synthetic_job.py"
_SUBMITTER_SPEC = importlib.util.spec_from_file_location(
    "_oncoprecision_lightning_submitter_test", _SUBMITTER_PATH
)
assert _SUBMITTER_SPEC is not None and _SUBMITTER_SPEC.loader is not None
_SUBMITTER = importlib.util.module_from_spec(_SUBMITTER_SPEC)
_SUBMITTER_SPEC.loader.exec_module(_SUBMITTER)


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


def _policy(**overrides):
    value = {
        "schema_version": "1.0",
        "provider": "lightning",
        "execution_enabled": True,
        "billing_mode": "NO_PAYMENT_METHOD",
        "data_classification": "SYNTHETIC_ONLY",
        "contains_phi": False,
        "verified_free_credits_usd": 5.0,
        "t4_hourly_cost_ceiling_usd": 0.55,
        "max_job_seconds": 1800,
        "max_cost_per_job_usd": 0.5,
        "max_jobs_per_event": 1,
        "max_concurrent_jobs": 1,
        "interruptible": True,
        "max_run_attempts": 1,
        "no_payment_method_confirmed": True,
        "operator_approval_reference": "operator-reviewed-free-credit-balance",
    }
    value.update(overrides)
    return value


def _config(tmp_path):
    path = tmp_path / "supervisor.json"
    path.write_text('{"schema_version":"1.0"}\n', encoding="utf-8")
    return path


def _source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "worker.py").write_text("print('v1')\n", encoding="utf-8")
    return root


def test_lightning_policy_accepts_single_interruptible_t4_job_without_payment_method():
    policy = runtime.validate_lightning_policy(_policy())
    assert policy["execution_enabled"] is True
    assert policy["max_run_attempts"] == 1
    assert policy["interruptible"] is True


def test_lightning_policy_rejects_card_or_pay_as_you_go_billing_mode():
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_NO_CASH_BILLING_MODE_REQUIRED",
    ):
        runtime.validate_lightning_policy(_policy(billing_mode="PAY_AS_YOU_GO"))


def test_lightning_policy_requires_explicit_no_payment_method_attestation():
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_PAYMENT_METHOD_MUST_NOT_BE_ON_FILE",
    ):
        runtime.validate_lightning_policy(_policy(no_payment_method_confirmed=False))


def test_lightning_policy_rejects_provider_retries_and_concurrent_jobs():
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_PROVIDER_RETRIES_MUST_BE_DISABLED",
    ):
        runtime.validate_lightning_policy(_policy(max_run_attempts=2))
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_SINGLE_CONCURRENT_JOB_REQUIRED",
    ):
        runtime.validate_lightning_policy(_policy(max_concurrent_jobs=2))


def test_lightning_policy_rejects_projected_cost_above_free_credit_balance():
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_PROJECTED_COST_EXCEEDS_FREE_CREDITS",
    ):
        runtime.validate_lightning_policy(_policy(
            max_job_seconds=4 * 60 * 60,
            max_cost_per_job_usd=4.0,
            verified_free_credits_usd=0.25,
        ))


def test_lightning_policy_rejects_phi_and_public_manifest_without_privacy_review():
    with pytest.raises(runtime.LightningRuntimeError, match="LIGHTNING_PHI_DATA_PROHIBITED"):
        runtime.validate_input_manifest(_manifest(contains_phi=True))
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_PUBLIC_DATA_PRIVACY_REVIEW_REQUIRED",
    ):
        runtime.validate_input_manifest(_manifest(
            data_classification="PUBLIC_DEIDENTIFIED",
            privacy_review_reference="",
        ))


def test_lightning_policy_requires_approved_authorized_dataset():
    with pytest.raises(runtime.LightningRuntimeError, match="LIGHTNING_INPUTS_NOT_APPROVED"):
        runtime.validate_input_manifest(_manifest(approval_status="PENDING"))
    with pytest.raises(runtime.LightningRuntimeError, match="LIGHTNING_DATASET_MANIFEST_SHA256_INVALID"):
        runtime.validate_input_manifest(_manifest(dataset_manifest_sha256="not-a-sha"))


def test_lightning_event_fingerprint_changes_on_source_or_dataset_version(tmp_path):
    config = _config(tmp_path)
    source = _source(tmp_path)
    manifest = _manifest()
    first = runtime.build_event_fingerprint(manifest, config_path=config, source_root=source)
    (source / "worker.py").write_text("print('v2')\n", encoding="utf-8")
    second = runtime.build_event_fingerprint(manifest, config_path=config, source_root=source)
    third = runtime.build_event_fingerprint(
        _manifest(dataset_version="2"),
        config_path=config,
        source_root=source,
    )
    assert first != second
    assert second != third



def test_lightning_policy_and_manifest_classifications_must_match(tmp_path):
    policy = _policy(data_classification="SYNTHETIC_ONLY")
    manifest = _manifest(
        data_classification="PUBLIC_DEIDENTIFIED",
        privacy_review_reference="privacy-review-2027-01",
    )
    with pytest.raises(
        runtime.LightningRuntimeError,
        match="LIGHTNING_POLICY_DATA_CLASSIFICATION_MISMATCH",
    ):
        runtime.plan_job(
            policy,
            manifest,
            {},
            config_path=_config(tmp_path),
            source_root=_source(tmp_path),
        )


def test_lightning_planner_runs_new_event_then_noops_on_completed_event(tmp_path):
    policy = _policy()
    manifest = _manifest()
    config = _config(tmp_path)
    source = _source(tmp_path)
    initial = runtime.plan_job(
        policy, manifest, {}, config_path=config, source_root=source
    )
    assert initial["action"] == "RUN_NEW"
    complete = runtime.plan_job(
        policy,
        manifest,
        {
            "event_sha256": initial["event_sha256"],
            "last_status": "COMPLETED",
            "attempts_for_event": 1,
        },
        config_path=config,
        source_root=source,
    )
    assert complete["action"] == "NOOP"



def test_lightning_planner_waits_on_submitting_state_to_prevent_duplicate_jobs(tmp_path):
    manifest = _manifest()
    config = _config(tmp_path)
    source = _source(tmp_path)
    event = runtime.build_event_fingerprint(
        manifest, config_path=config, source_root=source
    )
    decision = runtime.plan_job(
        _policy(),
        manifest,
        {
            "event_sha256": event,
            "last_status": "SUBMITTING",
            "attempts_for_event": 1,
        },
        config_path=config,
        source_root=source,
    )
    assert decision["action"] == "WAIT"
    assert decision["reason_code"] == "LIGHTNING_JOB_ALREADY_SUBMITTED"


def test_lightning_planner_allows_one_explicit_checkpoint_retry_then_blocks(tmp_path):
    policy = _policy(max_jobs_per_event=2)
    manifest = _manifest()
    config = _config(tmp_path)
    source = _source(tmp_path)
    event = runtime.build_event_fingerprint(
        manifest, config_path=config, source_root=source
    )
    retry = runtime.plan_job(
        policy,
        manifest,
        {
            "event_sha256": event,
            "last_status": "RECOVERABLE",
            "attempts_for_event": 1,
        },
        config_path=config,
        source_root=source,
    )
    blocked = runtime.plan_job(
        policy,
        manifest,
        {
            "event_sha256": event,
            "last_status": "RECOVERABLE",
            "attempts_for_event": 2,
        },
        config_path=config,
        source_root=source,
    )
    assert retry["action"] == "RETRY_RECOVERABLE"
    assert blocked["action"] == "BLOCKED"


def test_lightning_planner_never_repeats_governance_block_without_new_event(tmp_path):
    config = _config(tmp_path)
    source = _source(tmp_path)
    manifest = _manifest()
    event = runtime.build_event_fingerprint(
        manifest, config_path=config, source_root=source
    )
    decision = runtime.plan_job(
        _policy(),
        manifest,
        {
            "event_sha256": event,
            "last_status": "BLOCKED",
            "attempts_for_event": 1,
        },
        config_path=config,
        source_root=source,
    )
    assert decision["action"] == "NOOP"


def test_lightning_job_plan_requires_enabled_credit_gate(tmp_path):
    policy = _policy(execution_enabled=False, verified_free_credits_usd=0)
    decision = runtime.plan_job(
        policy,
        _manifest(),
        {},
        config_path=_config(tmp_path),
        source_root=_source(tmp_path),
    )
    assert decision["action"] == "BLOCKED"
    assert decision["reason_code"] == "LIGHTNING_GPU_EXECUTION_DISABLED"


def test_lightning_state_writer_is_atomic_and_round_trips(tmp_path):
    path = tmp_path / "state" / "lightning-state.json"
    runtime.write_json_atomic(path, {"last_status": "COMPLETED", "attempts_for_event": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "last_status": "COMPLETED",
        "attempts_for_event": 1,
    }


def test_lightning_job_status_normalization_is_fail_closed():
    assert _SUBMITTER._terminal_status("JobStatus.SUCCEEDED") == "COMPLETED"
    assert _SUBMITTER._terminal_status("JobStatus.RUNNING") == "SUBMITTED"
    assert _SUBMITTER._terminal_status("JobStatus.FAILED") == "BLOCKED"
    assert _SUBMITTER._terminal_status("unknown") == "BLOCKED"


def test_lightning_artifact_verifier_requires_exact_job_identity(tmp_path):
    import hashlib

    job_id = "artos-synthetic-abc123"
    (tmp_path / "LIGHTNING_JOB_REPORT.json").write_text(json.dumps({
        "schema_version": "1.0",
        "provider": "lightning",
        "job_id": job_id,
        "status": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "device": "NVIDIA Tesla T4",
        "clinical_validation": False,
        "phi_processed": False,
    }), encoding="utf-8")
    (tmp_path / "SYNTHETIC_CYCLE_REPORT.json").write_text(json.dumps({
        "status": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "clinical_validation": False,
        "model_sha256": "a" * 64,
        "run_manifest_sha256": "b" * 64,
    }), encoding="utf-8")
    report_path = tmp_path / "LIGHTNING_JOB_REPORT.json"
    (tmp_path / "LIGHTNING_JOB_REPORT_INTEGRITY.json").write_text(json.dumps({
        "schema_version": "1.0",
        "path": report_path.name,
        "sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
    }), encoding="utf-8")

    verified = _SUBMITTER._verify_downloaded_artifacts(
        tmp_path,
        expected_job_id=job_id,
    )
    assert verified["device"] == "NVIDIA Tesla T4"
    with pytest.raises(runtime.LightningRuntimeError, match="LIGHTNING_JOB_REPORT_SCOPE_INVALID"):
        _SUBMITTER._verify_downloaded_artifacts(
            tmp_path,
            expected_job_id="another-job",
        )
