from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from oncoprecision.datasets.catalog import load_data_catalog
import oncoprecision.training.campaign as campaign_module
from oncoprecision.training.campaign import (
    DatasetCampaignError,
    build_dataset_campaign_plan,
    execute_dataset_campaign,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)

ROOT = Path(__file__).resolve().parents[1]


def _accepted_record(dataset_id: str, path: Path, version: str = "1.0.0") -> Path:
    record = DatasetRecord(
        dataset_id=dataset_id,
        name="Synthetic governance test",
        source="Synthetic unit-test fixture",
        version=version,
        license_id="test-license",
        license_reference="https://example.org/test-license",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic test holder",
        permitted_use_scope="Synthetic software tests only",
        redistribution_conditions="No source data included",
        research_restrictions="No patient data",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-16",
        authorization_evidence_reference="local://synthetic-test",
        responsible_for_intake="automated tests",
    )
    path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    return path


def _full_mammo_evidence(path: Path) -> Path:
    evidence = {
        "source_access_verified": True,
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "density_label_semantics_verified": True,
        "patient_grouped_partition_verified": True,
    }
    path.write_text(json.dumps(evidence), encoding="utf-8")
    return path


def _empty_dataset_config(dataset_id: str) -> dict:
    return {
        "dataset_id": dataset_id,
        "dataset_record_path": None,
        "evidence_path": None,
        "data_root": None,
        "dataset_manifest_path": None,
        "tasks": {},
    }


def _campaign_config(path: Path, datasets: list[dict]) -> Path:
    payload = {
        "schema_version": "1.0",
        "campaign_id": "sequential-test-campaign",
        "continue_on_failure": True,
        "datasets": datasets,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_campaign_enumerates_every_registered_dataset_task_pair(tmp_path: Path) -> None:
    catalog = load_data_catalog()
    datasets = [_empty_dataset_config(item["dataset_id"]) for item in catalog["datasets"]]
    campaign = _campaign_config(tmp_path / "campaign.json", datasets)

    plan = build_dataset_campaign_plan(
        campaign_path=campaign,
        repository_root=ROOT,
    )

    expected_pairs = sum(len(item["task_bindings"]) for item in catalog["datasets"])
    actual_pairs = sum(item["task_count"] for item in plan["datasets"])
    assert len(plan["datasets"]) == 6
    assert actual_pairs == expected_pairs
    assert actual_pairs == 18
    assert plan["execution_mode"] == "SEQUENTIAL_DATASET_THEN_TASK"


def test_mammo_mx_density_and_fcm_are_blocked_until_source_streaming_is_ready(tmp_path: Path) -> None:
    record = _accepted_record("mammo-mx-17740027", tmp_path / "dataset-record.json")
    evidence = _full_mammo_evidence(tmp_path / "evidence.json")
    mammo = _empty_dataset_config("mammo-mx-17740027")
    mammo["dataset_record_path"] = str(record)
    mammo["evidence_path"] = str(evidence)
    campaign = _campaign_config(tmp_path / "campaign.json", [mammo])

    plan = build_dataset_campaign_plan(
        campaign_path=campaign,
        repository_root=ROOT,
        allow_exploratory=True,
    )
    mammo_plan = next(
        dataset for dataset in plan["datasets"]
        if dataset["dataset_id"] == "mammo-mx-17740027"
    )
    tasks = {item["task_id"]: item for item in mammo_plan["tasks"]}
    assert mammo_plan["source_adapter_status"] == "IMPLEMENTED_AUDIT_ONLY"
    for task_id in (
        "bcqe-reader-density-agreement",
        "bcqe-unsupervised-composition",
    ):
        assert tasks[task_id]["disposition"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
        assert tasks[task_id]["dispatchable"] is False
    assert tasks["bcqe-unsupervised-composition"]["exploratory"] is True
    assert tasks["bcqe-supervised-tissue-segmentation"]["disposition"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    assert tasks["roi-anatomy-segmentation"]["disposition"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    assert tasks["detection-lesion-localization"]["disposition"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    density_notes = " ".join(tasks["bcqe-reader-density-agreement"]["source_gate"]["notes"])
    assert "does not retrieve individual ZIP members on demand" in density_notes


def test_exploratory_fcm_opt_in_does_not_bypass_source_storage_block(tmp_path: Path) -> None:
    record = _accepted_record("mammo-mx-17740027", tmp_path / "dataset-record.json")
    evidence = _full_mammo_evidence(tmp_path / "evidence.json")
    mammo = _empty_dataset_config("mammo-mx-17740027")
    mammo["dataset_record_path"] = str(record)
    mammo["evidence_path"] = str(evidence)
    campaign = _campaign_config(tmp_path / "campaign.json", [mammo])

    for allow_exploratory in (False, True):
        plan = build_dataset_campaign_plan(
            campaign_path=campaign,
            repository_root=ROOT,
            allow_exploratory=allow_exploratory,
        )
        mammo_plan = next(
            dataset for dataset in plan["datasets"]
            if dataset["dataset_id"] == "mammo-mx-17740027"
        )
        fcm = next(
            item for item in mammo_plan["tasks"]
            if item["task_id"] == "bcqe-unsupervised-composition"
        )
        assert fcm["exploratory"] is True
        assert fcm["disposition"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
        assert fcm["dispatchable"] is False


def test_vindr_stays_blocked_when_source_adapter_is_audit_only(tmp_path: Path) -> None:
    record = _accepted_record("vindr-mammo", tmp_path / "vindr-record.json")
    evidence_path = tmp_path / "vindr-evidence.json"
    evidence_path.write_text(json.dumps({
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "known_negative_policy_verified": True,
        "patient_grouped_partition_verified": True,
        "source_access_verified": True,
        "source_integrity_verified": True,
    }), encoding="utf-8")
    vindr = _empty_dataset_config("vindr-mammo")
    vindr["dataset_record_path"] = str(record)
    vindr["evidence_path"] = str(evidence_path)
    campaign = _campaign_config(tmp_path / "campaign.json", [vindr])

    plan = build_dataset_campaign_plan(
        campaign_path=campaign,
        repository_root=ROOT,
    )
    vindr_plan = next(
        dataset for dataset in plan["datasets"]
        if dataset["dataset_id"] == "vindr-mammo"
    )
    detection = next(
        item for item in vindr_plan["tasks"]
        if item["task_id"] == "detection-lesion-localization"
    )
    assert detection["disposition"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert detection["dispatchable"] is False


def test_run_dispatches_task_specific_jobs_sequentially(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _accepted_record("mammo-mx-17740027", tmp_path / "dataset-record.json")
    evidence = _full_mammo_evidence(tmp_path / "evidence.json")
    data_root = tmp_path / "source-data"
    data_root.mkdir()
    manifest = tmp_path / "dataset-manifest.json"
    manifest.write_text('{"schema_version":"1.0"}', encoding="utf-8")
    split = tmp_path / "split-manifest.json"
    split.write_text('{"schema_version":"1.0"}', encoding="utf-8")
    run_root = tmp_path / "experiment-run"
    run_root.mkdir()
    output_fcm = run_root / "fcm-run"
    output_density = tmp_path / "density-run"
    bundle = tmp_path / "bundle.json"
    bundle.write_text("{}", encoding="utf-8")
    registry = tmp_path / "experiments.sqlite3"
    registry.write_bytes(b"synthetic registry placeholder")

    mammo = _empty_dataset_config("mammo-mx-17740027")
    mammo.update({
        "dataset_record_path": str(record),
        "evidence_path": str(evidence),
        "data_root": str(data_root),
        "dataset_manifest_path": str(manifest),
        "tasks": {
            "bcqe-reader-density-agreement": {
                "split_manifest_path": str(split),
                "output_dir": str(output_density),
                "training_args": {"seed": 23, "max_epochs": 2},
            },
            "bcqe-unsupervised-composition": {
                "output_dir": str(output_fcm),
                "experiment": {
                    "experiment_id": "synthetic-fcm-experiment",
                    "experiment_registry": str(registry),
                    "experiment_bundle": str(bundle),
                    "experiment_run_root": str(run_root),
                },
                "training_args": {"seed": 29},
            },
        },
    })
    campaign = _campaign_config(tmp_path / "campaign.json", [mammo])
    commands: list[list[str]] = []

    def fake_runner(command, **kwargs):
        commands.append(list(command))
        return subprocess.CompletedProcess(
            args=command,
            returncode=0,
            stdout=json.dumps({
                "preflight_status": "READY_FOR_EXECUTION",
                "execution": {
                    "status": "PASS",
                    "run_manifest_sha256": "a" * 64,
                    "metrics": {"smoke": 1.0},
                },
            }),
            stderr="",
        )

    # This test isolates the sequential process dispatcher from source eligibility.
    # Eligibility remains covered by the canonical catalog/preflight tests above.
    def synthetic_dispatchable_plan(**_kwargs):
        return {
            "campaign_id": "sequential-test-campaign",
            "datasets": [{
                "dataset_id": "mammo-mx-17740027",
                "tasks": [
                    {
                        "task_id": "bcqe-reader-density-agreement",
                        "dispatchable": True,
                    },
                    {
                        "task_id": "bcqe-unsupervised-composition",
                        "dispatchable": True,
                    },
                ],
            }],
        }

    monkeypatch.setattr(
        campaign_module,
        "build_dataset_campaign_plan",
        synthetic_dispatchable_plan,
    )

    report, exit_code = execute_dataset_campaign(
        campaign_path=campaign,
        repository_root=ROOT,
        output_json=tmp_path / "campaign-report.json",
        allow_exploratory=True,
        runner=fake_runner,
    )

    assert exit_code == 0
    assert len(commands) == 2
    assert commands[0][commands[0].index("--task") + 1] == "bcqe-reader-density-agreement"
    assert commands[1][commands[1].index("--task") + 1] == "bcqe-unsupervised-composition"
    assert report["execution_summary"]["tasks_completed"] == 2
    assert report["execution_summary"]["tasks_failed"] == 0
    assert report["execution_summary"]["task_result_receipts_returned"] == 0
    assert report["execution_summary"]["tasks_completed_without_registry_receipt"] == 2
    assert (tmp_path / "campaign-report.json").is_file()


def test_runner_blocked_json_is_not_counted_as_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _accepted_record("mammo-mx-17740027", tmp_path / "dataset-record.json")
    evidence = _full_mammo_evidence(tmp_path / "evidence.json")
    data_root = tmp_path / "source-data"
    data_root.mkdir()
    manifest = tmp_path / "dataset-manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    split = tmp_path / "split-manifest.json"
    split.write_text("{}", encoding="utf-8")
    output = tmp_path / "density-run"
    mammo = _empty_dataset_config("mammo-mx-17740027")
    mammo.update({
        "dataset_record_path": str(record),
        "evidence_path": str(evidence),
        "data_root": str(data_root),
        "dataset_manifest_path": str(manifest),
        "tasks": {
            "bcqe-reader-density-agreement": {
                "split_manifest_path": str(split),
                "output_dir": str(output),
            },
        },
    })
    campaign = _campaign_config(tmp_path / "campaign.json", [mammo])
    monkeypatch.setattr(
        campaign_module,
        "build_dataset_campaign_plan",
        lambda **_kwargs: {
            "campaign_id": "blocked-runner-response",
            "datasets": [{
                "dataset_id": "mammo-mx-17740027",
                "tasks": [{
                    "task_id": "bcqe-reader-density-agreement",
                    "dispatchable": True,
                }],
            }],
        },
    )

    def blocked_runner(command, **kwargs):
        return subprocess.CompletedProcess(
            args=command,
            returncode=0,
            stdout=json.dumps({
                "preflight_status": "READY_FOR_EXECUTION",
                "execution": {"status": "BLOCKED"},
            }),
            stderr="",
        )

    report, exit_code = execute_dataset_campaign(
        campaign_path=campaign,
        repository_root=ROOT,
        output_json=tmp_path / "blocked-report.json",
        runner=blocked_runner,
    )

    task = report["datasets"][0]["tasks"][0]
    assert exit_code == 1
    assert task["execution"]["status"] == "FAILED"
    assert task["execution"]["reason_code"] == "TRAINING_RUNNER_OUTPUT_INVALID"
    assert report["execution_summary"]["tasks_completed"] == 0
    assert report["execution_summary"]["tasks_failed"] == 1


def test_campaign_config_must_live_outside_repository(tmp_path: Path) -> None:
    config_in_repo = ROOT / "campaign-test-private-config.json"
    try:
        config_in_repo.write_text(json.dumps({
            "schema_version": "1.0",
            "campaign_id": "bad-config",
            "continue_on_failure": True,
            "datasets": [],
        }), encoding="utf-8")
        with pytest.raises(DatasetCampaignError, match="CAMPAIGN_CONFIG_INSIDE_REPOSITORY"):
            build_dataset_campaign_plan(
                campaign_path=config_in_repo,
                repository_root=ROOT,
            )
    finally:
        config_in_repo.unlink(missing_ok=True)
