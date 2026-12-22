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
