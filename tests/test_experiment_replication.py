"""Contract and adversarial tests for multi-run replication campaigns."""
from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from oncoprecision.experiments.provenance import (
    generate_executor_keypair,
    trust_executor_key,
)

from oncoprecision.experiments.replication import (
    ReplicationCampaign,
    ReplicationCampaignError,
)
from oncoprecision.experiments.registry import ExperimentRegistry
from tests.test_experiment_registry import register_verified_fixture
from tests.test_experiment_bundle import _make_bundle_fixture


def _campaign(tmp_path, monkeypatch, *, max_replicates=2, max_attempts=2):
    base_registry = ExperimentRegistry(tmp_path / "base-registry.sqlite3")
    _, _, _, _, manifest, _ = register_verified_fixture(
        base_registry, tmp_path, monkeypatch
    )
    campaign = ReplicationCampaign.create(
        tmp_path / "campaign",
        manifest=manifest,
        bundle_registry=base_registry,
        max_replicates=max_replicates,
        max_attempts_per_replicate=max_attempts,
    )
    return campaign, manifest, base_registry


def _sha(character: str) -> str:
    return character * 64


def test_campaign_plan_is_bound_to_verified_synthetic_manifest_and_bundle(
    tmp_path, monkeypatch
):
    campaign, manifest, _ = _campaign(tmp_path, monkeypatch)
    report = campaign.verify()
    assert report["status"] == "IN_PROGRESS"
    assert report["campaign_id"].startswith(manifest.experiment_id)
    assert report["replicate_count_required"] == 2
    assert report["attempt_count"] == 0


def test_campaign_repeats_and_requires_explicit_retry_authorization(
    tmp_path, monkeypatch
):
    campaign, _, _ = _campaign(tmp_path, monkeypatch)

    first = campaign.reserve_attempt(replicate_index=1, run_id="synthetic-rep-1-attempt-1")
    assert first["status"] == "RESERVED"
    assert first["attempt_number"] == 1
    assert len(first["idempotency_key"]) == 64

    replay = campaign.reserve_attempt(
        replicate_index=1, run_id="synthetic-rep-1-attempt-1"
    )
    assert replay["status"] == "ALREADY_RESERVED"
    with pytest.raises(
        ReplicationCampaignError,
        match="RUN_ID_ALREADY_BOUND_TO_ANOTHER_REPLICATE",
    ):
        campaign.reserve_attempt(replicate_index=2, run_id="synthetic-rep-1-attempt-1")
    with pytest.raises(ReplicationCampaignError, match="PREVIOUS_ATTEMPT_NOT_FAILED"):
        campaign.reserve_attempt(replicate_index=1, run_id="synthetic-rep-1-attempt-duplicate")

    campaign.record_failed(
        attempt_id=first["attempt_id"],
        run_id=first["run_id"],
        failure_code="INPUT_SNAPSHOT_CAPTURE_FAILED",
        terminal_event_sha256=None,
    )
    with pytest.raises(ReplicationCampaignError, match="RETRY_NOT_EXPLICITLY_AUTHORIZED"):
        campaign.reserve_attempt(replicate_index=1, run_id="synthetic-rep-1-attempt-2")

    campaign.authorize_retry(
        replicate_index=1,
        reason_code="TRANSIENT_RESOURCE_FAILURE",
        authorized_by_role="research-lead",
    )
    repeated_authorization = campaign.authorize_retry(
        replicate_index=1,
        reason_code="TRANSIENT_RESOURCE_FAILURE",
        authorized_by_role="research-lead",
    )
    assert repeated_authorization["status"] == "ALREADY_AUTHORIZED"
    second = campaign.reserve_attempt(
        replicate_index=1, run_id="synthetic-rep-1-attempt-2"
    )
    assert second["attempt_number"] == 2

    campaign.record_failed(
        attempt_id=second["attempt_id"],
        run_id=second["run_id"],
        failure_code="RUNNER_START_FAILED",
        terminal_event_sha256=None,
    )
    with pytest.raises(ReplicationCampaignError, match="MAX_ATTEMPTS_EXHAUSTED"):
        campaign.authorize_retry(
            replicate_index=1,
            reason_code="REPEATED_TRANSIENT_FAILURE",
            authorized_by_role="research-lead",
        )


def test_campaign_records_started_and_completed_attempt_without_mutating_plan(
    tmp_path, monkeypatch
):
    campaign, _, _ = _campaign(tmp_path, monkeypatch)
    attempt = campaign.reserve_attempt(
        replicate_index=2, run_id="synthetic-rep-2-attempt-1"
    )
    original_plan, _ = campaign._load()
    campaign.record_started(
        attempt_id=attempt["attempt_id"],
        run_id=attempt["run_id"],
        start_event_sha256=_sha("a"),
        executor_id="research-executor-01",
        executor_key_id=_sha("b"),
        trust_store_sha256=_sha("c"),
        input_snapshot_sha256=_sha("d"),
    )
    campaign.record_completed(
        attempt_id=attempt["attempt_id"],
        run_id=attempt["run_id"],
        result_report_sha256=_sha("e"),
        completion_event_sha256=_sha("f"),
        result_status="COMPLETE_WITH_LIMITATIONS",
    )
    current_plan, events = campaign._load()
    assert current_plan == original_plan
    assert [event["event_type"] for event in events] == [
        "CAMPAIGN_CREATED",
        "ATTEMPT_RESERVED",
        "ATTEMPT_STARTED",
        "ATTEMPT_COMPLETED",
    ]
    attempts, errors = campaign._derive_state(current_plan, events)
    assert not errors
    assert attempts[attempt["attempt_id"]]["status"] == "COMPLETED"


def test_campaign_rejects_out_of_range_and_invalid_retry_metadata(
    tmp_path, monkeypatch
):
    campaign, manifest, base_registry = _campaign(tmp_path, monkeypatch, max_replicates=1, max_attempts=1)
    with pytest.raises(ReplicationCampaignError, match="REPLICATE_INDEX_OUT_OF_RANGE"):
        campaign.reserve_attempt(replicate_index=2, run_id="out-of-range")
    first = campaign.reserve_attempt(replicate_index=1, run_id="single-replicate-run")
    campaign.record_failed(
        attempt_id=first["attempt_id"],
        run_id=first["run_id"],
        failure_code="PRE_START_ABORTED",
        terminal_event_sha256=None,
    )
    with pytest.raises(ReplicationCampaignError, match="MAX_ATTEMPTS_EXHAUSTED"):
        campaign.authorize_retry(
            replicate_index=1,
            reason_code="NEEDS_RETRY",
            authorized_by_role="research-lead",
        )
    with pytest.raises(ReplicationCampaignError, match="CAMPAIGN_DIRECTORY_MUST_BE_EMPTY"):
        ReplicationCampaign.create(
            tmp_path / "campaign",
            manifest=manifest,
            bundle_registry=base_registry,
        )


def test_campaign_event_chain_and_append_only_triggers_detect_tampering(
    tmp_path, monkeypatch
):
    campaign, _, _ = _campaign(tmp_path, monkeypatch)
    attempt = campaign.reserve_attempt(
        replicate_index=1, run_id="tamper-evidence-attempt"
    )
    campaign.record_failed(
        attempt_id=attempt["attempt_id"],
        run_id=attempt["run_id"],
        failure_code="PRE_START_ABORTED",
        terminal_event_sha256=None,
    )
    with sqlite3.connect(campaign.db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM events")
        connection.execute("DROP TRIGGER events_no_update")
        connection.execute(
            "UPDATE events SET payload_json=? WHERE sequence_number=2",
            (json.dumps({"tampered": True}),),
        )
    assert campaign.verify()["status"] == "NOT_VALID"


def test_recovery_requires_operator_confirmation_and_never_resumes_in_place(
    tmp_path, monkeypatch
):
    base_registry = ExperimentRegistry(tmp_path / "base.sqlite3")
    root, source, intake, bundle, manifest, _ = register_verified_fixture(
        base_registry, tmp_path, monkeypatch
    )
    campaign = ReplicationCampaign.create(
        tmp_path / "recovery-campaign",
        manifest=manifest,
        bundle_registry=base_registry,
        max_replicates=1,
        max_attempts_per_replicate=2,
    )
    attempt = campaign.reserve_attempt(
        replicate_index=1, run_id="recovery-uncertain-run"
    )
    attempt_registry = ExperimentRegistry(
        campaign.root / attempt["registry_relpath"]
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    attempt_registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle,
        intake_run_dir=intake,
        source_dir=source,
        repository_root=root,
    )
    started = attempt_registry.start_verified_run(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle,
        intake_run_dir=intake,
        source_dir=source,
        repository_root=root,
        run_id=attempt["run_id"],
        runner="synthetic-contract-assertions-v1",
        host_class="pytest-linux",
        input_snapshot_sha256=_sha("a"),
        executor_id="research-executor-01",
        executor_key_id=_sha("b"),
        trust_store_sha256=_sha("c"),
        provenance_nonce="d" * 64,
    )

    pending = campaign.recover_attempt(attempt_id=attempt["attempt_id"])
    assert pending["status"] == "RECOVERY_REQUIRES_OPERATOR_CONFIRMATION"
    assert campaign.verify()["status"] == "IN_PROGRESS"
    state = campaign._derive_state(*campaign._load())
    assert not state[1]
    assert state[0][attempt["attempt_id"]]["status"] == "STARTED"

    recovered = campaign.recover_attempt(
        attempt_id=attempt["attempt_id"],
        close_uncertain=True,
        failure_code="OPERATOR_CONFIRMED_PROCESS_STOPPED",
    )
    assert recovered["status"] == "FAILED_AFTER_START"
    failed_state, errors = campaign._derive_state(*campaign._load())
    assert not errors
    assert failed_state[attempt["attempt_id"]]["status"] == "FAILED"
    assert failed_state[attempt["attempt_id"]]["start_event_sha256"] == started["event_sha256"]
    assert campaign.verify()["status"] == "RECOVERY_REQUIRED"
    assert campaign.verify()["status"] == "RECOVERY_REQUIRED"

    campaign.authorize_retry(
        replicate_index=1,
        reason_code="RECOVERY_AFTER_PROCESS_INTERRUPTION",
        authorized_by_role="research-lead",
    )
    retried = campaign.reserve_attempt(
        replicate_index=1, run_id="recovery-uncertain-run-attempt-2"
    )
    assert retried["attempt_number"] == 2
    assert retried["run_id"] != attempt["run_id"]


def test_signed_cli_runs_two_independent_replicates_under_one_manifest(
    tmp_path, monkeypatch, capsys
):
    repository, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = repository / "experiments" / "synthetic-intake-bundle.manifest.json"
    base_registry = ExperimentRegistry(tmp_path / "base-registry.sqlite3")
    base_registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=repository,
    )
    campaign = ReplicationCampaign.create(
        tmp_path / "signed-campaign",
        manifest=manifest,
        bundle_registry=base_registry,
        max_replicates=2,
        max_attempts_per_replicate=2,
    )
    campaign_report = campaign.creation_report
    key_dir = tmp_path / "external-keys"
    private_key = key_dir / "executor-private.pem"
    public_key = key_dir / "executor-public.pem"
    trust_store = tmp_path / "external-trust" / "trust-store.json"
    generated = generate_executor_keypair(
        private_key_path=private_key,
        public_key_path=public_key,
    )
    enrollment = trust_executor_key(
        public_key_path=public_key,
        trust_store_path=trust_store,
        executor_id="replication-executor-01",
        allowed_runner_ids=["synthetic-contract-assertions-v1"],
    )
    assert enrollment["key_id"] == generated["key_id"]

    from oncoprecision.cli import main

    for index in (1, 2):
        run_id = f"campaign-replicate-{index}-attempt-1"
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
                "--repo-root", str(repository),
                "--run-id", run_id,
                "--host-class", "pytest-linux",
                "--campaign-dir", campaign_report["campaign_dir"],
                "--replicate-index", str(index),
                "--executor-id", "replication-executor-01",
                "--signing-key", str(private_key),
                "--trust-store", str(trust_store),
            ],
        )
        capsys.readouterr()
        assert main() == 0
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "RECORDED"
        assert output["campaign_id"] == campaign_report["campaign_id"]
        assert output["replicate_id"] == f"replicate-{index:03d}"
        assert output["campaign_attempt_status"] == "COMPLETED"

    campaign = ReplicationCampaign(campaign_report["campaign_dir"])
    without_trust_store = campaign.verify()
    assert without_trust_store["status"] == "EVIDENCE_VERIFICATION_REQUIRED"
    assert len(without_trust_store["verification_required"]) == 2

    verified = campaign.verify(trust_store_path=trust_store)
    assert verified["status"] == "PASS", verified.get("errors")
    assert verified["replicate_count_completed"] == 2
    assert verified["attempt_count"] == 2
    assert verified["evidence_files_reverified"] is True
    assert len({
        item["run_id"] for item in verified["attempts"]
    }) == 2

    from oncoprecision.experiments.replication_analysis import (
        analyze_replication_campaign,
    )

    descriptive = analyze_replication_campaign(
        campaign_dir=campaign_report["campaign_dir"],
        manifest_path=manifest_path,
        trust_store_path=trust_store,
    )
    assert descriptive["status"] == "DESCRIPTIVE_ONLY"
    assert descriptive["inferential_status"] == "BLOCKED_SYNTHETIC_SOFTWARE_REPETITIONS"
    assert descriptive["campaign_verification_status"] == "PASS"
    assert descriptive["replicate_count_completed"] == 2
    assert descriptive["replicate_count_required"] == 2
    assert descriptive["missing_replicate_slots"] == 0
    assert descriptive["retry_attempt_count"] == 0
    assert descriptive["attempt_status_counts"] == {"COMPLETED": 2}
    assert all(
        item["interpretation"] == "DESCRIPTIVE_EXECUTION_REPEATABILITY_ONLY"
        for item in descriptive["endpoint_consistency"]
    )

    analysis_cli_cwd = tmp_path / "analysis-cli-working-directory"
    analysis_cli_cwd.mkdir()
    monkeypatch.chdir(analysis_cli_cwd)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "analyze-replication-campaign",
            "--campaign-dir", campaign_report["campaign_dir"],
            "--manifest", str(manifest_path),
            "--trust-store", str(trust_store),
        ],
    )
    assert main() == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["status"] == "DESCRIPTIVE_ONLY"
    assert not (analysis_cli_cwd / ".oncoprecision").exists()



def test_campaign_database_symlink_is_rejected(tmp_path, monkeypatch):
    campaign, _, _ = _campaign(tmp_path, monkeypatch)
    database = campaign.root / "replication.sqlite3"
    external_database = tmp_path / "external-replication.sqlite3"
    database.replace(external_database)
    try:
        database.symlink_to(external_database)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this platform.")
    report = campaign.verify()
    assert report["status"] == "NOT_VALID"
    assert not external_database.is_symlink()


def test_attempt_registry_symlink_is_rejected(tmp_path, monkeypatch):
    campaign, _, _ = _campaign(tmp_path, monkeypatch)
    attempt = campaign.reserve_attempt(
        replicate_index=1, run_id="symlinked-registry-attempt"
    )
    registry_path = campaign.root / attempt["registry_relpath"]
    external_registry = tmp_path / "external-attempt.sqlite3"
    ExperimentRegistry(external_registry)
    try:
        registry_path.symlink_to(external_registry)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this platform.")
    report = campaign.verify()
    assert report["status"] == "NOT_VALID"
