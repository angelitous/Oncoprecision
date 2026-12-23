from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from oncoprecision.training.supervisor import (
    CampaignLedger,
    LocalSupervisorError,
    _mammo_mx_source_signature,
    load_supervisor_config,
    main,
    run_supervisor_cycle,
)


def _accepted_record(dataset_id: str) -> dict:
    return {
        "dataset_id": dataset_id,
        "name": "Synthetic governance fixture",
        "source": "Synthetic test fixture; no patient data",
        "version": "1.0.0",
        "license_id": "test-license",
        "license_reference": "https://example.org/test-license",
        "modality": "MG",
        "validation_status": "VALIDATED",
        "academic_use": "ALLOWED",
        "rights_holder": "Synthetic fixture rights holder",
        "permitted_use_scope": "Synthetic software tests only",
        "redistribution_conditions": "No source data are included",
        "research_restrictions": "No patient data; software tests only",
        "consent_status": "NOT_APPLICABLE",
        "ethics_status": "NOT_APPLICABLE",
        "deidentification_status": "VERIFIED_FOR_RESEARCH",
        "authorization_date": "2026-12-14",
        "authorization_evidence_reference": "local://synthetic-test-fixture",
        "responsible_for_intake": "automated tests",
    }


def _config_fixture(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    data = tmp_path / "data"
    output = tmp_path / "runs"
    repo.mkdir()
    data.mkdir()
    output.mkdir()
    dataset_id = "mammo-mx-17740027"
    record = tmp_path / "dataset-record.json"
    record.write_text(json.dumps(_accepted_record(dataset_id)), encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({
        "schema_version": "1.0",
        "evidence_policy": "EXTERNAL_GOVERNANCE_REVIEW_REQUIRED",
        "rights_and_license_reviewed": False,
        "local_authorization_approved": False,
        "privacy_and_deidentification_reviewed": False,
        "density_label_semantics_verified": False,
        "notes": ["Fixture deliberately blocks pixel audit."],
    }), encoding="utf-8")
    config = {
        "schema_version": "1.0",
        "supervisor_id": "local-supervisor-test",
        "repository_root": str(repo),
        "state_db": str(tmp_path / "state" / "campaigns.sqlite3"),
        "poll_seconds": 300,
        "lease_seconds": 3600,
        "max_attempts": 2,
        "datasets": [{
            "dataset_id": dataset_id,
            "data_root": str(data),
            "dataset_record_path": str(record),
            "evidence_path": str(evidence),
            "identity_key_env": "ONCOPRECISION_TEST_IDENTITY_KEY",
            "tasks": [{
                "task_id": "bcqe-reader-density-agreement",
                "manifest_path": str(data / "bcqe_density_dataset_manifest.json"),
                "split_manifest_path": str(tmp_path / "state" / "density-split.json"),
                "protocol_path": str(tmp_path / "state" / "density-protocol.frozen.json"),
                "output_root": str(output),
                "auto_audit_mammo_mx": False,
                "training_parameters": {"seed": 42},
                "compatibility_registry_path": None,
                "adapter_registry_path": None,
            }],
        }],
    }
    path = tmp_path / "supervisor.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _remote_config_fixture(tmp_path: Path) -> Path:
    import oncoprecision.training.supervisor as module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["task_id"] = "bcqe-unsupervised-composition"
    task["auto_audit_mammo_mx"] = False
    task["split_manifest_path"] = None
    task["protocol_path"] = None
    task["training_parameters"] = {
        "execution_mode": "REMOTE_MAMMO_MX_STREAMED",
        "remote_execution": {},
    }

    repository = Path(payload["repository_root"])
    bundle_path = repository / "experiments" / "remote-bcqe-bundle.json"
    protocol_path = repository / "experiments" / "remote-bcqe-protocol.json"
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    bundle_path.write_text('{"synthetic_test_fixture":true}', encoding="utf-8")
    protocol_path.write_text('{"synthetic_test_fixture":true}', encoding="utf-8")

    remote_root = tmp_path / "remote-runtime"
    remote_root.mkdir()
    cache_root = remote_root / "cache"
    audit_output = remote_root / "audit"
    run_root = remote_root / "experiment-run"
    cache_root.mkdir()
    audit_output.mkdir()
    run_root.mkdir()

    files = {}
    for name in (
        "identity-key.bin",
        "remote-catalog.sqlite3",
        "remote-audit-journal.sqlite3",
        "experiment-registry.sqlite3",
        "frozen-patient-split.json",
    ):
        file_path = remote_root / name
        if name == "identity-key.bin":
            file_path.write_bytes(b"k" * 48)
        elif name == "frozen-patient-split.json":
            file_path.write_text(
                json.dumps({"schema_version": "1.0", "split_unit": "PATIENT"}),
                encoding="utf-8",
            )
        else:
            file_path.write_bytes(b"synthetic-test-only")
        files[name] = str(file_path)

    task["training_parameters"]["remote_execution"] = {
        "identity_key_file": files["identity-key.bin"],
        "identity_key_version": "remote-test-key-v1",
        "catalog_db": files["remote-catalog.sqlite3"],
        "cache_root": str(cache_root),
        "cache_max_bytes": 2 * 1024 * 1024 * 1024,
        "journal_db": files["remote-audit-journal.sqlite3"],
        "audit_output_dir": str(audit_output),
        "frozen_split_manifest": files["frozen-patient-split.json"],
        "experiment_registry_db": files["experiment-registry.sqlite3"],
        "experiment_id": "remote-bcqe-synthetic-experiment",
        "run_root": str(run_root),
        "bundle_path": str(bundle_path),
        "protocol_snapshot": str(protocol_path),
        "timeout_seconds": 45.0,
        "trust_store_path": None,
    }

    evidence = json.loads(Path(dataset["evidence_path"]).read_text(encoding="utf-8"))
    for gate in module._required_external_evidence_gates(task["task_id"]):
        evidence[gate] = True
    Path(dataset["evidence_path"]).write_text(json.dumps(evidence), encoding="utf-8")
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_supervisor_dispatches_nvce_with_frozen_manifest_split_and_output_bindings(
    tmp_path, monkeypatch
):
    import oncoprecision.training.research_analytics as analytics
    from oncoprecision.training.supervisor import _dispatch_analytics_campaign

    captured = {}

    def fake_nvce_campaign(
        input_manifest_path,
        split_manifest_path,
        protocol_snapshot_path,
        output_dir,
        repository_root,
        seed=7,
    ):
        captured.update({
            "manifest": input_manifest_path,
            "split": split_manifest_path,
            "protocol": protocol_snapshot_path,
            "output": output_dir,
            "repository": repository_root,
            "seed": seed,
        })
        return {"status": "NVCE_FEATURE_CAMPAIGN_COMPLETE", "artifacts": []}

    monkeypatch.setattr(analytics, "run_nvce_feature_campaign", fake_nvce_campaign)
    manifest = tmp_path / "nvce-manifest.json"
    split = tmp_path / "nvce-split.json"
    protocol = tmp_path / "nvce-protocol.json"
    output = tmp_path / "nvce-run"
    repository = tmp_path / "repository"
    record = tmp_path / "dataset-record.json"

    result = _dispatch_analytics_campaign(
        task_id="nvce-feature-stability",
        manifest_path=manifest,
        split_path=split,
        protocol_path=protocol,
        output_dir=output,
        repository_root=repository,
        dataset_record_path=record,
        training_parameters={"seed": 19, "ignored_unknown_parameter": "not-forwarded"},
    )

    assert result["status"] == "NVCE_FEATURE_CAMPAIGN_COMPLETE"
    assert captured == {
        "manifest": manifest,
        "split": split,
        "protocol": protocol,
        "output": output,
        "repository": repository,
        "seed": 19,
    }


def test_supervisor_dispatches_mlle_without_conflating_box_or_mask_inputs(
    tmp_path, monkeypatch
):
    import oncoprecision.training.research_analytics as analytics
    from oncoprecision.training.supervisor import _dispatch_analytics_campaign

    captured = {}

    def fake_mlle_campaign(manifest_path, split_path, protocol_path, output_dir):
        captured.update({
            "manifest": manifest_path,
            "split": split_path,
            "protocol": protocol_path,
            "output": output_dir,
        })
        return {"status": "MLLE_2D_MEASUREMENTS_COMPLETE", "units": "PIXELS_ONLY"}

    monkeypatch.setattr(analytics, "run_mlle_measurement_campaign", fake_mlle_campaign)
    manifest = tmp_path / "mlle-input-manifest.json"
    split = tmp_path / "mlle-split.json"
    protocol = tmp_path / "mlle-protocol.json"
    output = tmp_path / "mlle-run"

    result = _dispatch_analytics_campaign(
        task_id="mlle-2d-measurement",
        manifest_path=manifest,
        split_path=split,
        protocol_path=protocol,
        output_dir=output,
        repository_root=tmp_path,
        dataset_record_path=tmp_path / "dataset-record.json",
        training_parameters={},
    )

    assert result["status"] == "MLLE_2D_MEASUREMENTS_COMPLETE"
    assert result["units"] == "PIXELS_ONLY"
    assert captured == {
        "manifest": manifest,
        "split": split,
        "protocol": protocol,
        "output": output,
    }


def test_supervisor_analytics_dispatch_fails_closed_without_frozen_protocol(tmp_path):
    import pytest
    from oncoprecision.training.supervisor import (
        LocalSupervisorError,
        _dispatch_analytics_campaign,
    )

    with pytest.raises(LocalSupervisorError, match="ANALYTICS_SPLIT_AND_PROTOCOL_REQUIRED"):
        _dispatch_analytics_campaign(
            task_id="nvce-feature-stability",
            manifest_path=tmp_path / "manifest.json",
            split_path=tmp_path / "split.json",
            protocol_path=None,
            output_dir=tmp_path / "output",
            repository_root=tmp_path,
            dataset_record_path=tmp_path / "record.json",
            training_parameters={},
        )


def test_campaign_ledger_claim_idempotency_and_hash_chain(tmp_path):
    ledger = CampaignLedger(tmp_path / "campaigns.sqlite3")
    claim = ledger.claim(
        campaign_id="a" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="b" * 64,
        lease_seconds=300, max_attempts=3,
    )
    assert claim["claimed"] and claim["attempt"] == 1 and claim["lease_token"]
    concurrent = ledger.claim(
        campaign_id="a" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="b" * 64,
        lease_seconds=300, max_attempts=3,
    )
    assert not concurrent["claimed"] and concurrent["status"] == "LEASE_HELD"
    ledger.finish(
        "a" * 32, status="COMPLETED", output_directory=tmp_path / "run",
        report={"status": "COMPLETED", "model_sha256": "c" * 64},
        lease_token=claim["lease_token"],
    )
    duplicate = ledger.claim(
        campaign_id="a" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="b" * 64,
        lease_seconds=300, max_attempts=3,
    )
    assert not duplicate["claimed"] and duplicate["status"] == "ALREADY_COMPLETED"
    assert ledger.verify_event_chains()["status"] == "PASS"


def test_stale_worker_cannot_finish_after_lease_reclaim(tmp_path):
    path = tmp_path / "campaigns.sqlite3"
    ledger = CampaignLedger(path)
    first = ledger.claim(
        campaign_id="d" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="e" * 64,
        lease_seconds=300, max_attempts=3,
    )
    with sqlite3.connect(path) as db:
        db.execute("UPDATE campaigns SET lease_expires_at=0 WHERE campaign_id=?", ("d" * 32,))
    second = ledger.claim(
        campaign_id="d" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="e" * 64,
        lease_seconds=300, max_attempts=3,
    )
    assert second["claimed"] and second["attempt"] == 2
    with pytest.raises(LocalSupervisorError, match="CAMPAIGN_NOT_OWNED_BY_CURRENT_WORKER"):
        ledger.finish(
            "d" * 32, status="COMPLETED", output_directory=tmp_path / "stale",
            report={"status": "COMPLETED"}, lease_token=first["lease_token"],
        )
    ledger.finish(
        "d" * 32, status="COMPLETED", output_directory=tmp_path / "current",
        report={"status": "COMPLETED"}, lease_token=second["lease_token"],
    )
    assert ledger.verify_event_chains()["status"] == "PASS"


def test_campaign_lease_renewal_extends_owner(tmp_path):
    path = tmp_path / "campaigns.sqlite3"
    ledger = CampaignLedger(path)
    claim = ledger.claim(
        campaign_id="9" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="8" * 64,
        lease_seconds=60, max_attempts=2,
    )
    with sqlite3.connect(path) as db:
        before = db.execute("SELECT lease_expires_at FROM campaigns WHERE campaign_id=?", ("9" * 32,)).fetchone()[0]
    ledger.renew_lease("9" * 32, lease_token=claim["lease_token"], lease_seconds=600)
    with sqlite3.connect(path) as db:
        after = db.execute("SELECT lease_expires_at FROM campaigns WHERE campaign_id=?", ("9" * 32,)).fetchone()[0]
    assert after > before
    assert ledger.verify_event_chains()["status"] == "PASS"


def test_campaign_ledger_detects_event_chain_tampering(tmp_path):
    path = tmp_path / "campaigns.sqlite3"
    ledger = CampaignLedger(path)
    claim = ledger.claim(
        campaign_id="f" * 32, dataset_id="dataset-x",
        task_id="bcqe-reader-density-agreement", fingerprint="1" * 64,
        lease_seconds=300, max_attempts=2,
    )
    ledger.finish(
        "f" * 32, status="COMPLETED", output_directory=tmp_path / "run",
        report={"status": "COMPLETED"}, lease_token=claim["lease_token"],
    )
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE campaign_events SET payload_json='{}' WHERE campaign_id=? AND sequence_number=1",
            ("f" * 32,),
        )
    assert ledger.verify_event_chains()["status"] == "FAIL"


def test_supervisor_loads_strict_local_configuration(tmp_path):
    path = _config_fixture(tmp_path)
    config = load_supervisor_config(path)
    assert config["schema_version"] == "1.0"
    assert config["datasets"][0]["dataset_id"] == "mammo-mx-17740027"


def test_supervisor_blocks_before_pixel_audit_when_external_governance_is_missing(
    tmp_path, monkeypatch
):
    import oncoprecision.training.supervisor as module
    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["datasets"][0]["tasks"][0]["auto_audit_mammo_mx"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    config = load_supervisor_config(path)
    monkeypatch.setattr(
        module, "_prepare_mammo_mx_manifest",
        lambda **_kwargs: pytest.fail("pixel audit started before external governance"),
    )
    report = run_supervisor_cycle(config)
    campaign = report["campaigns"][0]
    assert campaign["status"] == "BLOCKED"
    assert campaign["reason_code"] == "EXTERNAL_GOVERNANCE_EVIDENCE_MISSING"
    assert campaign["pixel_audit_started"] is False
    assert set(campaign["missing_evidence_gates"]) == {
        "rights_and_license_reviewed", "local_authorization_approved",
        "privacy_and_deidentification_reviewed", "density_label_semantics_verified",
    }
    assert report["ledger"]["campaign_counts"] == {}


def test_supervisor_rejects_unknown_configuration_fields(tmp_path):
    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["enable_clinical_deployment"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(LocalSupervisorError, match="SUPERVISOR_CONFIG_FIELDS_INVALID"):
        load_supervisor_config(path)


def test_remote_bcqe_campaign_uses_configured_attempt_budget_for_same_run_resume(
    tmp_path, monkeypatch
):
    import subprocess
    from types import SimpleNamespace

    import oncoprecision.training.remote_bcqe_cli as remote_cli
    import oncoprecision.training.supervisor as module

    config_path = _remote_config_fixture(tmp_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    evidence_path = Path(dataset["evidence_path"])
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    captured = {}

    class CapturingLedger:
        def claim(self, **kwargs):
            captured.update(kwargs)
            return {
                "claimed": False,
                "status": "FAILED_MAX_ATTEMPTS",
                "attempt": kwargs["max_attempts"],
            }

    monkeypatch.setattr(
        module,
        "build_training_plan",
        lambda **_kwargs: {
            "can_execute": True,
            "status": "READY_FOR_EXPLORATORY_EXECUTION",
        },
    )
    monkeypatch.setattr(module, "_remote_bcqe_namespace", lambda _remote, **_kwargs: object())
    monkeypatch.setattr(
        remote_cli,
        "prepare_remote_bcqe_operator_context",
        lambda _args: {
            "identity_key": b"k" * 48,
            "active_run_id": "remote-bcqe-synthetic-experiment-run",
        },
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **_kwargs: SimpleNamespace(
            stdout=(
                "a" * 40 if "HEAD^{tree}" not in command else "b" * 40
            ) + "\n"
        ),
    )

    report = module._run_remote_bcqe_task(
        ledger=CapturingLedger(),
        repository_root=Path(payload["repository_root"]),
        dataset=dataset,
        task=task,
        config={"lease_seconds": 3600, "max_attempts": 3},
        record_path=Path(dataset["dataset_record_path"]),
        evidence_path=evidence_path,
        evidence=evidence,
        output_root=tmp_path / "campaign-output",
    )

    assert report["status"] == "FAILED_MAX_ATTEMPTS"
    assert captured["max_attempts"] == 3
    assert captured["task_id"] == "bcqe-unsupervised-composition"
    assert captured["fingerprint"]
    assert captured["dataset_id"] == dataset["dataset_id"]


def test_remote_bcqe_preflight_validates_local_bundle_without_network_or_pixels(
    tmp_path, monkeypatch
):
    import oncoprecision.training.remote_bcqe_cli as remote_cli
    import oncoprecision.training.supervisor as module

    path = _remote_config_fixture(tmp_path)
    monkeypatch.setattr(
        module,
        "build_training_plan",
        lambda **_kwargs: {
            "can_execute": True,
            "status": "READY_FOR_EXPLORATORY_EXECUTION",
            "compatibility": {"decision": "EXPLORATORY_ONLY"},
            "adapter": {
                "implementation_state": "IMPLEMENTED_EXPLORATORY",
                "entrypoint": "scripts/bcqe_fcm.py",
            },
        },
    )
    monkeypatch.setattr(
        remote_cli,
        "prepare_remote_bcqe_operator_context",
        lambda _args: {"identity_key": b"k" * 48},
    )

    report = module.preflight_supervisor(load_supervisor_config(path))
    task_report = report["datasets"][0]["tasks"][0]

    assert report["status"] == "PREFLIGHT_PASS"
    assert task_report["status"] == "PREFLIGHT_PASS"
    assert task_report["next_stage"] == (
        "REMOTE_RANGE_PREFLIGHT_AND_STREAMED_BCQE_EXECUTION_READY"
    )
    assert task_report["checks"]["remote_bcqe_preregistration"]["status"] == "PREFLIGHT_PASS"
    assert task_report["checks"]["remote_bcqe_preregistration"]["remote_range_requests_made"] == 0
    assert task_report["checks"]["remote_bcqe_preregistration"]["dicom_pixels_accessed"] is False
    assert report["training_started"] is False
    assert report["campaign_ledger_created"] is False


def test_supervisor_routes_remote_fcm_to_integrated_campaign_runner(tmp_path, monkeypatch):
    import oncoprecision.training.supervisor as module

    path = _remote_config_fixture(tmp_path)
    captured = {}

    def fake_remote_runner(**kwargs):
        captured.update(kwargs)
        return {
            "status": "REMOTE_CAMPAIGN_DISPATCHED",
            "task_id": kwargs["task"]["task_id"],
            "clinical_deployment": "BLOCKED",
        }

    monkeypatch.setattr(module, "_run_remote_bcqe_task", fake_remote_runner)
    report = run_supervisor_cycle(load_supervisor_config(path))

    assert report["campaigns"][0]["status"] == "REMOTE_CAMPAIGN_DISPATCHED"
    assert report["campaigns"][0]["task_id"] == "bcqe-unsupervised-composition"
    assert captured["task"]["training_parameters"]["execution_mode"] == "REMOTE_MAMMO_MX_STREAMED"
    assert report["network_access"] == "NOT_USED"


def test_source_signature_detects_changed_dicom_file(tmp_path):
    source = tmp_path / "source"
    dicom = source / "dicom"
    dicom.mkdir(parents=True)
    (source / "Metadata.csv").write_text("ImageID,Density\n1,D1\n", encoding="utf-8")
    (source / "mammo_mx_acquisition_manifest.json").write_text(
        '{"scope":["B0","B1","B2","B3","B4","B5","B6"]}', encoding="utf-8"
    )
    image = dicom / "synthetic-image.dcm"
    image.write_bytes(b"synthetic-dicom-one")
    first, count1 = _mammo_mx_source_signature(source)
    image.write_bytes(b"synthetic-dicom-two-with-different-size")
    second, count2 = _mammo_mx_source_signature(source)
    assert first != second
    assert count1 == count2 == 3


def test_partial_mammo_mx_archives_block_before_aime_pixel_audit(tmp_path, monkeypatch):
    import oncoprecision.datasets.mammo_mx as mammo_mx_module
    import oncoprecision.training.supervisor as supervisor_module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["auto_audit_mammo_mx"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")

    data_root = Path(dataset["data_root"])
    (data_root / "dicom").mkdir()
    (data_root / "Metadata.csv").write_text("ImageID\n", encoding="utf-8")
    (data_root / "mammo_mx_acquisition_manifest.json").write_text(
        '{"scope":["B0.zip"]}', encoding="utf-8"
    )
    Path(dataset["evidence_path"]).write_text(json.dumps({
        "schema_version": "1.0",
        "evidence_policy": "EXTERNAL_GOVERNANCE_REVIEW_REQUIRED",
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "density_label_semantics_verified": True,
        "notes": ["Synthetic test only."],
    }), encoding="utf-8")

    monkeypatch.setattr(
        mammo_mx_module,
        "_verify_acquisition_manifest",
        lambda _root: {"scope": ["B0.zip"]},
    )
    monkeypatch.setattr(
        supervisor_module,
        "_prepare_mammo_mx_manifest",
        lambda **_kwargs: pytest.fail(
            "partial source acquisition must be blocked before AIME pixel decoding"
        ),
    )

    report = run_supervisor_cycle(load_supervisor_config(path))
    campaign = report["campaigns"][0]
    assert campaign["status"] == "BLOCKED"
    assert campaign["reason_code"].startswith("MAMMO_MX_FULL_COHORT_ARCHIVES_MISSING")
    assert report["ledger"]["campaign_counts"] == {}


def test_read_only_preflight_passes_without_creating_ledger_or_running_aime(
    tmp_path, monkeypatch, capsys
):
    import oncoprecision.datasets.mammo_mx as mammo_mx_module
    import oncoprecision.training.supervisor as supervisor_module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["auto_audit_mammo_mx"] = True

    data_root = Path(dataset["data_root"])
    dicom_root = data_root / "dicom"
    dicom_root.mkdir()
    (dicom_root / "synthetic-image.dcm").write_bytes(b"not-decoded-by-preflight")
    (data_root / "Metadata.csv").write_text("ImageID,Density\nsynthetic,D1\n", encoding="utf-8")
    (data_root / "mammo_mx_acquisition_manifest.json").write_text(
        '{"synthetic_preflight_fixture":true}', encoding="utf-8"
    )

    evidence = json.loads(Path(dataset["evidence_path"]).read_text(encoding="utf-8"))
    for gate in (
        "rights_and_license_reviewed",
        "local_authorization_approved",
        "privacy_and_deidentification_reviewed",
        "density_label_semantics_verified",
    ):
        evidence[gate] = True
    Path(dataset["evidence_path"]).write_text(json.dumps(evidence), encoding="utf-8")
    monkeypatch.setenv("ONCOPRECISION_TEST_IDENTITY_KEY", "k" * 48)

    protocol = {
        "schema_version": "1.0",
        "protocol_id": "bcqe-density-reader-agreement-v1",
        "task_id": "bcqe-reader-density-agreement",
        "status": "FROZEN",
        "synthetic_only": False,
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "approved_by": "Institutional protocol reviewer",
        "freeze_record_reference": "institution://protocol/approved-001",
        "freeze_timestamp_utc": "2026-12-22T00:00:00+00:00",
        "calibration": {
            "method": "SCALAR_TEMPERATURE_SCALING",
            "fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
            "model_selection_partition": "PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET",
            "sealed_test_access": "PROHIBITED_DURING_FIT",
            "refit_on_test": False,
        },
    }
    protocol["freeze_copy_sha256"] = supervisor_module._sha256(protocol)
    protocol_path = Path(task["protocol_path"])
    protocol_path.parent.mkdir(parents=True, exist_ok=True)
    protocol_path.write_text(json.dumps(protocol), encoding="utf-8")
    path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(
        supervisor_module,
        "_mammo_mx_source_signature",
        lambda _root: ("a" * 64, 3),
    )
    monkeypatch.setattr(
        supervisor_module,
        "_preflight_mammo_mx_acquisition",
        lambda _root: {
            "scope": sorted(mammo_mx_module.COHORT_ARCHIVES),
            "version": "1.0.0",
        },
    )
    monkeypatch.setattr(
        supervisor_module,
        "_prepare_mammo_mx_manifest",
        lambda **_kwargs: pytest.fail("read-only preflight must not start AIME"),
    )

    exit_code = main(["preflight", "--config", str(path)])
    report = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert report["status"] == "PREFLIGHT_PASS"
    assert report["execution_mode"] == "LOCAL_READ_ONLY_PREFLIGHT"
    assert report["aime_invoked"] is False
    assert report["pixel_data_decoded"] is False
    assert report["campaign_ledger_created"] is False
    assert report["training_started"] is False
    task_report = report["datasets"][0]["tasks"][0]
    assert task_report["status"] == "PREFLIGHT_PASS"
    assert task_report["next_stage"] == "CANONICAL_AIME_SOURCE_AUDIT_REQUIRED"
    assert task_report["checks"]["acquisition"]["full_b0_b6_coverage"] is True
    assert task_report["checks"]["frozen_protocol"]["freeze_receipt_verified"] is True

    config = json.loads(path.read_text(encoding="utf-8"))
    assert not Path(config["state_db"]).exists()
    assert not Path(task["manifest_path"]).exists()
    assert not Path(task["split_manifest_path"]).exists()
    assert list(Path(task["output_root"]).iterdir()) == []


def test_read_only_preflight_checks_registered_fcm_adapter_without_mutating_state(
    tmp_path, monkeypatch
):
    import oncoprecision.training.supervisor as module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["task_id"] = "bcqe-unsupervised-composition"
    task["auto_audit_mammo_mx"] = False
    task["split_manifest_path"] = None

    evidence = json.loads(Path(dataset["evidence_path"]).read_text(encoding="utf-8"))
    for gate in module._required_external_evidence_gates(task["task_id"]):
        evidence[gate] = True
    Path(dataset["evidence_path"]).write_text(json.dumps(evidence), encoding="utf-8")

    manifest = {
        "schema_version": "1.0",
        "dataset_id": dataset["dataset_id"],
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": False,
        "entries": [],
    }
    manifest["manifest_sha256"] = module._sha256(manifest)
    manifest_path = Path(task["manifest_path"])
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    protocol = {
        "schema_version": "1.0",
        "protocol_id": "bcqe-fcm-exploratory-v1",
        "task_id": task["task_id"],
        "status": "FROZEN",
        "split_unit": "PATIENT",
        "freeze_receipt_reference": "institution://synthetic-test-only",
    }
    protocol_path = Path(task["protocol_path"])
    protocol_path.parent.mkdir(parents=True, exist_ok=True)
    protocol_path.write_text(json.dumps(protocol), encoding="utf-8")
    path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(
        module,
        "build_training_plan",
        lambda **_kwargs: {
            "can_execute": True,
            "status": "READY_FOR_EXPLORATORY_EXECUTION",
            "compatibility": {"decision": "EXPLORATORY_ONLY"},
            "adapter": {
                "implementation_state": "IMPLEMENTED_EXPLORATORY",
                "entrypoint": "scripts/bcqe_fcm.py",
            },
        },
    )
    report = module.preflight_supervisor(load_supervisor_config(path))
    task_report = report["datasets"][0]["tasks"][0]

    assert report["status"] == "PREFLIGHT_PASS"
    assert task_report["status"] == "PREFLIGHT_PASS"
    assert task_report["checks"]["task_adapter"]["entrypoint"] == "scripts/bcqe_fcm.py"
    assert task_report["checks"]["patient_split"]["status"] == "NOT_REQUIRED_BY_LOCAL_FCM_ADAPTER"
    assert report["training_started"] is False
    assert report["campaign_ledger_created"] is False
    assert not Path(payload["state_db"]).exists()


def test_supervisor_enforces_spatial_annotation_gates_before_detector_dispatch(
    tmp_path, monkeypatch
):
    import oncoprecision.training.supervisor as module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["task_id"] = "detection-lesion-localization"
    task["auto_audit_mammo_mx"] = False
    task["split_manifest_path"] = str(tmp_path / "state" / "detection-split.json")

    evidence = json.loads(Path(dataset["evidence_path"]).read_text(encoding="utf-8"))
    for gate in module._COMMON_RESEARCH_EVIDENCE_GATES:
        evidence[gate] = True
    Path(dataset["evidence_path"]).write_text(json.dumps(evidence), encoding="utf-8")

    manifest = {
        "schema_version": "1.0",
        "dataset_id": dataset["dataset_id"],
        "admission_status": "ACCEPTED",
        "entries": [],
    }
    manifest["manifest_sha256"] = module._sha256(manifest)
    manifest_path = Path(task["manifest_path"])
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    split_path = Path(task["split_manifest_path"])
    split_path.parent.mkdir(parents=True, exist_ok=True)
    split_path.write_text(json.dumps({"split_unit": "PATIENT"}), encoding="utf-8")
    path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(
        module,
        "_dispatch_task",
        lambda **_kwargs: pytest.fail("detector dispatch must wait for spatial evidence"),
    )
    report = run_supervisor_cycle(load_supervisor_config(path))
    campaign = report["campaigns"][0]

    assert campaign["status"] == "BLOCKED"
    assert campaign["reason_code"] == "EXTERNAL_GOVERNANCE_EVIDENCE_MISSING"
    assert set(campaign["missing_evidence_gates"]) == {
        "spatial_annotation_adjudication_verified",
        "coordinate_semantics_verified",
        "known_negative_policy_verified",
        "patient_grouped_partition_verified",
    }
    assert report["ledger"]["campaign_counts"] == {}
    assert report["ledger_integrity"]["status"] == "PASS"


def test_read_only_preflight_reports_governance_blockers_without_source_audit(
    tmp_path, monkeypatch, capsys
):
    import oncoprecision.training.supervisor as supervisor_module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["datasets"][0]["tasks"][0]["auto_audit_mammo_mx"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.delenv("ONCOPRECISION_TEST_IDENTITY_KEY", raising=False)
    monkeypatch.setattr(
        supervisor_module,
        "_mammo_mx_source_signature",
        lambda _root: pytest.fail("source inventory must wait for governance and identity gates"),
    )
    monkeypatch.setattr(
        supervisor_module,
        "_preflight_mammo_mx_acquisition",
        lambda _root: pytest.fail("archive verification must wait for governance and identity gates"),
    )

    exit_code = main(["preflight", "--config", str(path)])
    report = json.loads(capsys.readouterr().out)
    task_report = report["datasets"][0]["tasks"][0]

    assert exit_code == 2
    assert report["status"] == "BLOCKED"
    assert report["aime_invoked"] is False
    assert report["pixel_data_decoded"] is False
    assert report["campaign_ledger_created"] is False
    assert "IDENTITY_KEY_MISSING_OR_TOO_SHORT" in task_report["blockers"]
    assert any(
        blocker.startswith("EXTERNAL_GOVERNANCE_GATE_MISSING:")
        for blocker in task_report["blockers"]
    )
    assert not Path(payload["state_db"]).exists()



@pytest.mark.parametrize(
    ("task_id", "expected_entrypoint"),
    [
        ("nvce-feature-stability", "nvce"),
        ("mlle-2d-measurement", "mlle"),
    ],
)
def test_supervisor_dispatches_implemented_analytics_tasks(
    tmp_path, monkeypatch, task_id, expected_entrypoint
):
    import oncoprecision.training.research_analytics as analytics
    import oncoprecision.training.supervisor as supervisor

    repository = tmp_path / "repo"
    data_root = tmp_path / "source"
    repository.mkdir()
    data_root.mkdir()
    output = tmp_path / "run-output"
    protocol = tmp_path / "protocol.frozen.json"
    protocol.write_text(
        json.dumps({"schema_version": "1.0", "status": "FROZEN"}),
        encoding="utf-8",
    )
    manifest = tmp_path / "analytics-manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    split = tmp_path / "patient-split.json"
    split.write_text('{"split_unit":"PATIENT"}', encoding="utf-8")
    record = tmp_path / "dataset-record.json"
    record.write_text("{}", encoding="utf-8")
    captured = {}

    def fake_runner(**kwargs):
        captured.update(kwargs)
        return {"status": "SYNTHETIC_ANALYTICS_DISPATCHED"}

    monkeypatch.setattr(
        analytics,
        (
            "run_nvce_feature_campaign"
            if expected_entrypoint == "nvce"
            else "run_mlle_measurement_campaign"
        ),
        fake_runner,
    )
    params = (
        {"grid_rows": 4, "grid_columns": 5, "histogram_bins": 32}
        if expected_entrypoint == "nvce"
        else {"min_area_px": 5}
    )
    result = supervisor._dispatch_task(
        task_id=task_id,
        dataset_id="mammo-mx-17740027",
        data_root=data_root,
        dataset_record_path=record,
        manifest_path=manifest,
        split_path=split,
        protocol_path=protocol,
        output_dir=output,
        repository_root=repository,
        training_parameters=params,
        protocol_sha256="a" * 64,
        evidence={"pixel_spacing_geometry_evidence_sha256": "b" * 64},
    )
    assert result["status"] == "SYNTHETIC_ANALYTICS_DISPATCHED"
    assert captured["dataset_id"] == "mammo-mx-17740027"
    assert captured["protocol_sha256"] == "a" * 64
    if expected_entrypoint == "nvce":
        assert captured["grid"] == (4, 5)
        assert captured["histogram_bins"] == 32
    else:
        assert captured["min_area_px"] == 5
        assert captured["geometry_evidence_sha256"] is None
        assert captured["allow_validated_spacing"] is False


@pytest.mark.parametrize(
    ("task_id", "analysis_kind"),
    [
        ("nvce-feature-stability", "NVCE_FEATURE_EXTRACTION"),
        ("mlle-2d-measurement", "MLLE_2D_MEASUREMENT"),
    ],
)
def test_read_only_preflight_validates_analytics_manifest_without_opening_pixel_arrays(
    tmp_path, monkeypatch, task_id, analysis_kind
):
    import oncoprecision.training.supervisor as module

    path = _config_fixture(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    dataset = payload["datasets"][0]
    task = dataset["tasks"][0]
    task["task_id"] = task_id
    task["auto_audit_mammo_mx"] = False
    task["manifest_path"] = str(tmp_path / "analytics-manifest.json")
    task["split_manifest_path"] = str(tmp_path / "analytics-split.json")
    task["protocol_path"] = str(tmp_path / "analytics-protocol.frozen.json")

    evidence = json.loads(Path(dataset["evidence_path"]).read_text(encoding="utf-8"))
    for gate in module._required_external_evidence_gates(task_id):
        evidence[gate] = True
    Path(dataset["evidence_path"]).write_text(json.dumps(evidence), encoding="utf-8")

    patients = ["p_" + f"{index:032x}" for index in range(1, 4)]
    split = {
        "schema_version": "1.0",
        "split_unit": "PATIENT",
        "splits": {
            "train": [patients[0]],
            "validation": [patients[1]],
            "test": [patients[2]],
        },
    }
    split_path = Path(task["split_manifest_path"])
    split_path.write_text(json.dumps(split), encoding="utf-8")

    entries = []
    for index, split_name in enumerate(("TRAIN", "VALIDATION", "TEST"), start=1):
        entry = {
            "asset_id": module._sha256(f"analytics-asset-{index}"),
            "patient_internal_id": patients[index - 1],
            "source_split": split_name,
        }
        if analysis_kind == "NVCE_FEATURE_EXTRACTION":
            entry.update({
                "signal_path": f"missing-test-or-training/{index}.npy",
                "signal_sha256": "a" * 64,
                "photometric_interpretation": "MONOCHROME2",
            })
        else:
            entry.update({
                "mask_path": f"missing-test-or-training/{index}.npy",
                "mask_sha256": "b" * 64,
            })
        entries.append(entry)

    manifest = {
        "schema_version": "1.0",
        "manifest_id": f"{task_id}-preflight-test",
        "dataset_id": dataset["dataset_id"],
        "dataset_version": "1.0.0",
        "admission_status": "ACCEPTED",
        "analysis_kind": analysis_kind,
        "source_manifest_sha256": "c" * 64,
        "split_manifest_sha256": module._sha256(json.loads(split_path.read_text(encoding="utf-8"))),
        "entries": entries,
    }
    manifest["manifest_sha256"] = module._sha256(manifest)
    Path(task["manifest_path"]).write_text(json.dumps(manifest), encoding="utf-8")
    protocol = {
        "schema_version": "1.0",
        "protocol_id": f"{task_id}-frozen-v1",
        "task_id": task_id,
        "status": "FROZEN",
    }
    Path(task["protocol_path"]).write_text(json.dumps(protocol), encoding="utf-8")
    schema_path = (
        Path(payload["repository_root"])
        / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    )
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    canonical_schema = (
        Path(__file__).resolve().parents[1]
        / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    )
    schema_path.write_bytes(canonical_schema.read_bytes())
    path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(
        module,
        "build_training_plan",
        lambda **_kwargs: {
            "can_execute": True,
            "status": (
                "READY_FOR_EXPLORATORY_EXECUTION"
                if task_id == "nvce-feature-stability"
                else "READY_FOR_EXECUTION"
            ),
            "implementation_state": (
                "IMPLEMENTED_EXPLORATORY"
                if task_id == "nvce-feature-stability"
                else "IMPLEMENTED_RESEARCH_BASELINE"
            ),
            "compatibility": {
                "decision": (
                    "EXPLORATORY_ONLY"
                    if task_id == "nvce-feature-stability"
                    else "READY_FOR_TASK_ADAPTER"
                )
            },
            "adapter": {"entrypoint": "src/oncoprecision/training/research_analytics.py"},
        },
    )

    report = module.preflight_supervisor(load_supervisor_config(path))
    task_report = report["datasets"][0]["tasks"][0]

    assert report["status"] == "PREFLIGHT_PASS"
    assert task_report["status"] == "PREFLIGHT_PASS"
    assert task_report["checks"]["task_manifest"]["status"] == "PASS"
    assert task_report["checks"]["task_manifest"]["pixel_arrays_opened"] is False
    assert task_report["checks"]["patient_split"]["status"] == "PASS"
    assert task_report["checks"]["patient_split"]["test_pixel_access"] == "NOT_ACCESSED"
    assert task_report["checks"]["task_adapter"]["status"] == "PASS"
    assert report["training_started"] is False
    assert report["campaign_ledger_created"] is False
