from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.training.orchestrator import (
    build_training_plan,
    list_training_adapters,
    validate_adapter_registry,
)
from oncoprecision.training.compatibility import load_compatibility_registry

ROOT = Path(__file__).resolve().parents[1]
COMPATIBILITY_REGISTRY = ROOT / "docs/research/registry/task_dataset_compatibility.json"
ADAPTER_REGISTRY = ROOT / "docs/research/registry/training_adapter_registry.json"


def _accepted_record(dataset_id: str) -> DatasetRecord:
    return DatasetRecord(
        dataset_id=dataset_id,
        name="Synthetic governance fixture",
        source="Synthetic test fixture; no patient data",
        version="1.0.0",
        license_id="test-license",
        license_reference="https://example.org/test-license",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic fixture rights holder",
        permitted_use_scope="Synthetic software tests only",
        redistribution_conditions="No source data are included",
        research_restrictions="No patient data; software tests only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-test-fixture",
        responsible_for_intake="automated tests",
    )


def _write_record(tmp_path: Path, dataset_id: str) -> Path:
    path = tmp_path / f"{dataset_id}.record.json"
    path.write_text(
        json.dumps(_accepted_record(dataset_id).to_dict()),
        encoding="utf-8",
    )
    return path


def _fcm_evidence() -> dict[str, bool]:
    return {
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "patient_grouped_partition_verified": True,
    }


def test_adapter_registry_covers_all_research_tasks():
    compatibility = load_compatibility_registry(COMPATIBILITY_REGISTRY)
    payload = json.loads(ADAPTER_REGISTRY.read_text(encoding="utf-8"))
    task_ids = {task["task_id"] for task in compatibility["tasks"]}
    assert validate_adapter_registry(
        payload,
        task_ids=task_ids,
        repository_root=ROOT,
    ) == []
    assert len(payload["adapters"]) == len(task_ids)


def test_catalog_reports_only_declared_adapter_states():
    result = list_training_adapters(
        compatibility_registry_path=COMPATIBILITY_REGISTRY,
        adapter_registry_path=ADAPTER_REGISTRY,
        repository_root=ROOT,
    )
    states = {item["implementation_state"] for item in result["adapters"]}
    assert result["task_count"] == 11
    assert "IMPLEMENTED_EXPLORATORY" in states
    assert "IMPLEMENTED_RESEARCH_BASELINE" in states
    assert "PARTIAL" in states
    assert "NOT_IMPLEMENTED" in states


def test_fcm_plan_requires_governance_and_then_is_exploratory_ready(tmp_path):
    evidence = _fcm_evidence()
    missing_record = build_training_plan(
        task_id="bcqe-unsupervised-composition",
        dataset_id="mammo-mx-17740027",
        repository_root=ROOT,
        evidence=evidence,
    )
    assert missing_record["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert missing_record["can_execute"] is False
    assert missing_record["governance_status"] == "NOT_PROVIDED"
    assert missing_record["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"

    record_path = _write_record(tmp_path, "mammo-mx-17740027")
    ready = build_training_plan(
        task_id="bcqe-unsupervised-composition",
        dataset_id="mammo-mx-17740027",
        repository_root=ROOT,
        dataset_record_path=record_path,
        evidence=evidence,
    )
    assert ready["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert ready["can_execute"] is False
    assert ready["governance_status"] == "ACCEPTED"
    assert ready["compatibility"]["decision"] == "EXPLORATORY_ONLY"
    assert ready["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert ready["adapter"]["entrypoint"] == "scripts/bcqe_fcm.py"


def test_density_baseline_plan_resolves_to_its_own_cnn_adapter(tmp_path):
    evidence = {
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "density_label_semantics_verified": True,
        "patient_grouped_partition_verified": True,
    }
    record_path = _write_record(tmp_path, "mammo-mx-17740027")
    plan = build_training_plan(
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        repository_root=ROOT,
        dataset_record_path=record_path,
        evidence=evidence,
    )
    assert plan["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert plan["can_execute"] is False
    assert plan["governance_status"] == "ACCEPTED"
    assert plan["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert plan["adapter"]["entrypoint"] == "scripts/bcqe_density.py"
    assert plan["adapter"]["adapter_id"] != "bcqe-fcm-b0-b1-v1"


def test_mammo_mx_tissue_segmentation_never_routes_to_density_or_fcm(tmp_path):
    plan = build_training_plan(
        task_id="bcqe-supervised-tissue-segmentation",
        dataset_id="mammo-mx-17740027",
        repository_root=ROOT,
        dataset_record_path=_write_record(tmp_path, "mammo-mx-17740027"),
        evidence={},
    )
    assert plan["status"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    assert plan["can_execute"] is False


def test_vindr_detection_is_not_executable_even_when_compatibility_gates_pass(tmp_path):
    evidence = {
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "known_negative_policy_verified": True,
        "patient_grouped_partition_verified": True,
    }
    plan = build_training_plan(
        task_id="detection-lesion-localization",
        dataset_id="vindr-mammo",
        repository_root=ROOT,
        dataset_record_path=_write_record(tmp_path, "vindr-mammo"),
        evidence=evidence,
    )
    assert plan["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert plan["can_execute"] is False
    assert plan["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert plan["adapter"]["execution_mode"] == "CANONICAL_SPATIAL_MANIFEST_FASTER_RCNN_TRAINER_WITH_SOURCE_ADAPTER_GAPS"


def test_reader_only_dataset_remains_blocked_for_pathology():
    plan = build_training_plan(
        task_id="malignancy-pathology-linked",
        dataset_id="vindr-mammo",
        repository_root=ROOT,
        evidence={},
    )
    assert plan["status"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    assert plan["can_execute"] is False
    assert plan["compatibility"]["suitability"] == "BLOCKED_NO_PATHOLOGY_REFERENCE"


def test_adapter_registry_rejects_missing_task_adapter():
    compatibility = load_compatibility_registry(COMPATIBILITY_REGISTRY)
    payload = json.loads(ADAPTER_REGISTRY.read_text(encoding="utf-8"))
    payload["adapters"] = payload["adapters"][:-1]
    task_ids = {task["task_id"] for task in compatibility["tasks"]}
    errors = validate_adapter_registry(
        payload,
        task_ids=task_ids,
        repository_root=ROOT,
    )
    assert "ADAPTER_REGISTRY_TASK_COVERAGE_MISMATCH" in errors



def test_orchestrator_run_dispatches_only_after_preflight_and_fails_closed(tmp_path):
    record_path = _write_record(tmp_path, "mammo-mx-17740027")
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(_fcm_evidence()), encoding="utf-8")
    output = tmp_path / "run-output"

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "training_orchestrator.py"),
            "run",
            "--task", "bcqe-unsupervised-composition",
            "--dataset", "mammo-mx-17740027",
            "--repo-root", str(ROOT),
            "--data-root", str(tmp_path / "missing-data-root"),
            "--dataset-manifest", str(tmp_path / "missing-manifest.json"),
            "--dataset-record", str(record_path),
            "--output-dir", str(output),
            "--evidence", str(evidence_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    assert completed.returncode == 2
    assert payload["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert payload["can_execute"] is False
    assert payload["preflight"]["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert not output.exists()


def test_orchestrator_run_does_not_dispatch_tissue_unet_without_masks(tmp_path):
    record_path = _write_record(tmp_path, "mammo-mx-17740027")
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text("{}", encoding="utf-8")

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "training_orchestrator.py"),
            "run",
            "--task", "bcqe-supervised-tissue-segmentation",
            "--dataset", "mammo-mx-17740027",
            "--repo-root", str(ROOT),
            "--data-root", str(tmp_path / "missing-data-root"),
            "--dataset-manifest", str(tmp_path / "missing-manifest.json"),
            "--dataset-record", str(record_path),
            "--output-dir", str(tmp_path / "unreachable-output"),
            "--evidence", str(evidence_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    assert completed.returncode == 2
    assert payload["status"] == "BLOCKED_REFERENCE_INCOMPATIBLE"
    assert payload["can_execute"] is False
    assert not (tmp_path / "unreachable-output").exists()



def test_vindr_spatial_audit_does_not_unlock_detector_training(tmp_path):
    evidence = {
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "known_negative_policy_verified": True,
        "patient_grouped_partition_verified": True,
    }
    record_path = _write_record(tmp_path, "vindr-mammo")
    plan = build_training_plan(
        task_id="detection-lesion-localization",
        dataset_id="vindr-mammo",
        repository_root=ROOT,
        dataset_record_path=record_path,
        evidence=evidence,
    )
    assert plan["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert plan["can_execute"] is False
    assert plan["source_eligibility_decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert plan["adapter"]["entrypoint"] == "scripts/detection_train.py"
    assert "vinDR-training-split-box-audit-only" in plan["adapter"]["capabilities"]
    limitations = " ".join(plan["adapter"]["limitations"]).lower()
    assert "longitudinal patient identity" in limitations
    assert "no real detector model has been trained" in limitations



def test_detector_dispatch_is_blocked_before_torch_or_dicom_when_vindr_is_partial(tmp_path):
    record_path = _write_record(tmp_path, "vindr-mammo")
    evidence_path = tmp_path / "vindr-evidence.json"
    evidence_path.write_text(json.dumps({
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "known_negative_policy_verified": True,
        "patient_grouped_partition_verified": True,
    }), encoding="utf-8")
    output_path = tmp_path / "detector-output"

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "training_orchestrator.py"),
            "run",
            "--task", "detection-lesion-localization",
            "--dataset", "vindr-mammo",
            "--repo-root", str(ROOT),
            "--data-root", str(tmp_path / "missing-data"),
            "--dataset-manifest", str(tmp_path / "missing-spatial-manifest.json"),
            "--dataset-record", str(record_path),
            "--output-dir", str(output_path),
            "--evidence", str(evidence_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    assert completed.returncode == 2
    assert payload["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert payload["can_execute"] is False
    assert payload["preflight"]["adapter"]["entrypoint"] == "scripts/detection_train.py"
    assert not output_path.exists()



def test_mask_unet_dispatch_is_blocked_until_adjudicated_expert_mask_evidence_passes(tmp_path):
    record_path = _write_record(tmp_path, "local-expert-mask-cohort")
    evidence_path = tmp_path / "mask-evidence.json"
    evidence_path.write_text("{}", encoding="utf-8")
    output_path = tmp_path / "mask-unet-output"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "training_orchestrator.py"),
            "run",
            "--task", "roi-anatomy-segmentation",
            "--dataset", "local-expert-mask-cohort",
            "--repo-root", str(ROOT),
            "--data-root", str(tmp_path / "missing-mask-data"),
            "--dataset-manifest", str(tmp_path / "missing-mask-manifest.json"),
            "--dataset-record", str(record_path),
            "--output-dir", str(output_path),
            "--evidence", str(evidence_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    assert completed.returncode == 2
    assert payload["status"] == "NEEDS_EVIDENCE"
    assert payload["can_execute"] is False
    assert payload["preflight"]["adapter"]["entrypoint"] == "scripts/mask_train.py"
    assert not output_path.exists()


def test_standalone_detection_cli_cannot_bypass_vindr_source_adapter_gate(tmp_path):
    record_path = _write_record(tmp_path, "vindr-mammo")
    evidence_path = tmp_path / "vindr-evidence.json"
    evidence_path.write_text(json.dumps({
        "source_access_verified": True,
        "source_integrity_verified": True,
        "registered_user_and_signed_dua_verified": True,
        "local_authorization_approved": True,
        "privacy_reviewed": True,
        "patient_linkage_verified": True,
        "spatial_annotation_semantics_verified": True,
        "known_negative_policy_verified": True,
        "patient_grouped_partition_verified": True,
    }), encoding="utf-8")
    spatial_manifest = tmp_path / "spatial-manifest.json"
    spatial_manifest.write_text(json.dumps({
        "dataset_id": "vindr-mammo",
    }), encoding="utf-8")

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "detection_train.py"),
            "--data-root", str(tmp_path / "missing-source"),
            "--spatial-manifest", str(spatial_manifest),
            "--split-manifest", str(tmp_path / "missing-split.json"),
            "--dataset", "vindr-mammo",
            "--dataset-record", str(record_path),
            "--evidence", str(evidence_path),
            "--protocol", str(ROOT / "docs/research/pathways/full-field-detection/protocol.json"),
            "--output-dir", str(tmp_path / "detector-output"),
            "--repo-root", str(ROOT),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    payload = json.loads(completed.stderr)
    assert completed.returncode == 2
    assert payload["status"] == "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    assert payload["can_execute"] is False
    assert not (tmp_path / "detector-output").exists()


def test_standalone_mask_cli_cannot_bypass_task_evidence_gate(tmp_path):
    record_path = _write_record(tmp_path, "local-expert-mask-cohort")
    evidence_path = tmp_path / "mask-evidence.json"
    evidence_path.write_text("{}", encoding="utf-8")
    manifest_path = tmp_path / "mask-manifest.json"
    manifest_path.write_text(json.dumps({
        "dataset_id": "local-expert-mask-cohort",
        "target_task_id": "roi-anatomy-segmentation",
    }), encoding="utf-8")

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "mask_train.py"),
            "--data-root", str(tmp_path / "missing-mask-data"),
            "--mask-manifest", str(manifest_path),
            "--split-manifest", str(tmp_path / "missing-mask-split.json"),
            "--dataset", "local-expert-mask-cohort",
            "--task", "roi-anatomy-segmentation",
            "--dataset-record", str(record_path),
            "--evidence", str(evidence_path),
            "--protocol", str(ROOT / "docs/research/pathways/roi-anatomy/protocol.json"),
            "--output-dir", str(tmp_path / "mask-output"),
            "--repo-root", str(ROOT),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    payload = json.loads(completed.stderr)
    assert completed.returncode == 2
    assert payload["status"] == "NEEDS_EVIDENCE"
    assert payload["can_execute"] is False
    assert not (tmp_path / "mask-output").exists()


def test_mask_train_cli_help_does_not_import_optional_torch():
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "mask_train.py"), "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0
    assert "--mask-manifest" in completed.stdout
    assert "--protocol" in completed.stdout
