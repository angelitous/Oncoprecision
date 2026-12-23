from __future__ import annotations

import hashlib

import pytest

from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    ExperimentRegistryError,
    _REQUIRED_BUNDLE_ARTIFACT_ROLES,
)


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _manifest() -> ExperimentManifest:
    payload = {
        "schema_version": "1.0",
        "experiment_id": "test-remote-bcqe-001",
        "pathway_id": "bcqe-composition",
        "protocol_id": "bcqe-fcm-exploratory-protocol-v1",
        "protocol_status": "FROZEN",
        "protocol_sha256": _sha("protocol"),
        "dataset_id": "mammo-mx-17740027",
        "dataset_version": "1.0.0",
        "dataset_manifest_sha256": _sha("dataset"),
        "split_manifest_sha256": _sha("split"),
        "split_audit_sha256": _sha("split-audit"),
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "preprocessing_sha256": _sha("preprocessing"),
        "config_sha256": _sha("config"),
        "code_commit_sha": "a" * 40,
        "code_tree_sha": "b" * 40,
        "environment": {
            "python_version": "3.12.16",
            "platform": "Linux-test",
            "oncoprecision_version": "0.1.0",
        },
        "random_seeds": {"fcm": 20261214, "b1": 20262214},
        "endpoint_ids": ["bcqe-b0-train-stability"],
        "primary_endpoint_id": "bcqe-b0-train-stability",
        "reference_standard_id": "NONE_UNSUPERVISED_EXPLORATORY",
        "statistical_analysis_plan_sha256": _sha("statistical-plan"),
        "data_scope": "RESEARCH_COHORT",
        "created_utc": "2026-12-23T00:00:00+00:00",
    }
    return ExperimentManifest.from_dict(payload)


def _validation(manifest: ExperimentManifest, *, report_version: str = "same"):
    roles = sorted(_REQUIRED_BUNDLE_ARTIFACT_ROLES)
    artifact_records = [
        {
            "artifact_id": role,
            "artifact_sha256": _sha("artifact-" + role),
            "media_type": "application/json",
            "byte_size": 128 + index,
            "role": role,
        }
        for index, role in enumerate(roles)
    ]
    return {
        "status": "PASS",
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": _sha("bundle"),
        "validation_report_sha256": _sha("validation-" + report_version),
        "dataset_manifest_sha256": manifest.payload["dataset_manifest_sha256"],
        "intake_report_sha256": _sha("intake"),
        "run_integrity_manifest_sha256": _sha("receipt"),
        "split_manifest_sha256": manifest.payload["split_manifest_sha256"],
        "split_audit_sha256": manifest.payload["split_audit_sha256"],
        "artifact_records": artifact_records,
        "remote_source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "whole_archive_downloaded": False,
        "test_pixels_accessed": False,
        "clinical_use_authorized": False,
    }


def test_remote_registry_preserves_canonical_bundle_and_run_event_chain(tmp_path, monkeypatch):
    import oncoprecision.experiments.remote_bundle as remote_bundle

    manifest = _manifest()
    current = {"value": _validation(manifest)}
    monkeypatch.setattr(
        remote_bundle,
        "validate_remote_fcm_experiment",
        lambda **_kwargs: current["value"],
    )
    registry = ExperimentRegistry(tmp_path / "state" / "experiments.sqlite3")
    common = {
        "manifest_path": tmp_path / "experiment-manifest.json",
        "bundle_path": tmp_path / "experiment.bundle.json",
        "dataset_record_path": tmp_path / "dataset-record.json",
        "audit_output_dir": tmp_path / "remote-audit",
        "split_manifest_path": tmp_path / "patient-split.json",
        "repository_root": tmp_path,
    }

    registered = registry.register_remote_verified(manifest, **common)
    assert registered["status"] == "REGISTERED"
    assert registered["manifest_sha256"] == manifest.sha256
    assert registry.verify(manifest.experiment_id)["experiments"][0]["status"] == "PASS"

    # Re-registering the exact same remote evidence is idempotent.
    again = registry.register_remote_verified(manifest, **common)
    assert again["status"] == "ALREADY_REGISTERED"

    started = registry.start_remote_verified_run(
        manifest,
        **common,
        run_id="remote-bcqe-run-001",
        runner="oncoprecision-remote-bcqe",
        host_class="local-operator",
    )
    assert started["event_type"] == "RUN_STARTED"
    context = registry.get_active_run_context(manifest.experiment_id)
    assert context["start_receipt"]["run_id"] == "remote-bcqe-run-001"
    assert context["manifest_sha256"] == manifest.sha256
    assert registry.verify(manifest.experiment_id)["experiments"][0]["status"] == "PASS"


def test_remote_registry_rejects_source_receipt_drift_between_registration_and_start(
    tmp_path, monkeypatch
):
    import oncoprecision.experiments.remote_bundle as remote_bundle

    manifest = _manifest()
    current = {"value": _validation(manifest)}
    monkeypatch.setattr(
        remote_bundle,
        "validate_remote_fcm_experiment",
        lambda **_kwargs: current["value"],
    )
    registry = ExperimentRegistry(tmp_path / "state" / "experiments.sqlite3")
    common = {
        "manifest_path": tmp_path / "experiment-manifest.json",
        "bundle_path": tmp_path / "experiment.bundle.json",
        "dataset_record_path": tmp_path / "dataset-record.json",
        "audit_output_dir": tmp_path / "remote-audit",
        "split_manifest_path": tmp_path / "patient-split.json",
        "repository_root": tmp_path,
    }
    registry.register_remote_verified(manifest, **common)
    current["value"] = _validation(manifest, report_version="changed")

    with pytest.raises(ExperimentRegistryError, match="changed after registration"):
        registry.start_remote_verified_run(
            manifest,
            **common,
            run_id="remote-bcqe-run-002",
        )


def test_remote_registry_rejects_manifest_with_local_image_split_unit(tmp_path, monkeypatch):
    import oncoprecision.experiments.remote_bundle as remote_bundle

    payload = _manifest().payload.copy()
    payload["split_unit"] = "IMAGE"
    with pytest.raises(ExperimentRegistryError, match="split_unit"):
        ExperimentManifest.from_dict(payload)
