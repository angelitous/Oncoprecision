import json
import sqlite3

import pytest

from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    ExperimentRegistryError,
)


def make_manifest(**updates):
    value = {
        "schema_version": "1.0",
        "experiment_id": "detection-baseline-v1",
        "pathway_id": "full-field-detection",
        "protocol_id": "detection-research-v1",
        "protocol_status": "FROZEN",
        "protocol_sha256": "a" * 64,
        "dataset_id": "vindr-mammo",
        "dataset_version": "2023",
        "dataset_manifest_sha256": "b" * 64,
        "split_manifest_sha256": "c" * 64,
        "split_audit_sha256": "d" * 64,
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "preprocessing_sha256": "e" * 64,
        "config_sha256": "f" * 64,
        "code_commit_sha": "1" * 40,
        "code_tree_sha": "2" * 40,
        "environment": {
            "python_version": "3.12.16",
            "platform": "linux-x86_64",
            "oncoprecision_version": "0.1.0",
        },
        "random_seeds": {"python": 42, "numpy": 42},
        "endpoint_ids": ["lesion-froc"],
        "primary_endpoint_id": "lesion-froc",
        "reference_standard_id": "radiologist-adjudicated-localization",
        "statistical_analysis_plan_sha256": "3" * 64,
        "data_scope": "RESEARCH_COHORT",
        "created_utc": "2026-12-12T12:00:00+00:00",
    }
    value.update(updates)
    return value


def register_verified_fixture(registry, tmp_path, monkeypatch):
    from tests.test_experiment_bundle import _make_bundle_fixture

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    registration = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    return root, source, intake_run, bundle_path, manifest, registration


def test_manifest_requires_frozen_protocol_and_valid_patient_split():
    assert ExperimentManifest.from_dict(make_manifest()).experiment_id == "detection-baseline-v1"
    with pytest.raises(ExperimentRegistryError, match="frozen or preregistered"):
        ExperimentManifest.from_dict(make_manifest(protocol_status="DRAFT"))
    with pytest.raises(ExperimentRegistryError, match="split_unit"):
        ExperimentManifest.from_dict(make_manifest(split_unit="IMAGE"))


def test_registry_registers_metadata_idempotently_and_rejects_redefinition(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    assert registry.register(manifest)["status"] == "REGISTERED"
    assert registry.register(manifest)["status"] == "ALREADY_REGISTERED"
    changed = dict(manifest.payload)
    changed["config_sha256"] = "9" * 64
    with pytest.raises(ExperimentRegistryError, match="different immutable manifest"):
        registry.register(ExperimentManifest.from_dict(changed))


def test_registry_requires_verified_bundle_before_run_and_hash_chains_terminal_state(
    tmp_path,
    monkeypatch,
):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    _, _, _, _, manifest, registration = register_verified_fixture(
        registry, tmp_path, monkeypatch
    )
    assert registration["status"] == "REGISTERED"
    assert registration["bundle_event_sha256"]

    started = registry.record_event(
        manifest.experiment_id, "RUN_STARTED", {"runner": "pytest"}
    )
    assert started["sequence_number"] == 2
    registry.record_event(manifest.experiment_id, "ARTIFACT_RECORDED", {
        "artifact_id": "test-report",
        "artifact_sha256": "4" * 64,
        "media_type": "application/json",
        "byte_size": 200,
        "role": "evaluation-report",
    })
    with pytest.raises(ExperimentRegistryError, match="record_verified_results"):
        registry.record_event(
            manifest.experiment_id, "RUN_COMPLETED", {"result_report_sha256": "5" * 64}
        )
    report = registry.verify(manifest.experiment_id)
    assert report["status"] == "PASS"
    assert report["experiments"][0]["event_count"] == 3
    assert report["experiments"][0]["bundle_verified"] is True
    with pytest.raises(ExperimentRegistryError, match="immediately preceding"):
        registry.record_event(manifest.experiment_id, "RUN_STARTED", {"runner": "second-run"})


def test_protocol_deviation_must_keep_frozen_protocol_and_endpoint(tmp_path, monkeypatch):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    _, _, _, _, manifest, _ = register_verified_fixture(registry, tmp_path, monkeypatch)
    registry.record_event(manifest.experiment_id, "RUN_STARTED")
    payload = {
        "deviation_id": "temporary-memory-batch-reduction",
        "deviation_type": "EXECUTION",
        "description": "Reduce batch size after out-of-memory termination.",
        "justification": "Keep model, endpoint and input pipeline unchanged.",
        "severity": "MINOR",
        "affected_endpoint_id": manifest.payload["primary_endpoint_id"],
        "recorded_by_role": "Research engineer",
        "reviewed_by_role": "Principal investigator",
        "approved": True,
        "protocol_sha256": manifest.payload["protocol_sha256"],
        "changes_primary_endpoint": False,
    }
    assert registry.record_event(
        manifest.experiment_id, "PROTOCOL_DEVIATION", payload
    )["sequence_number"] == 3
    payload["changes_primary_endpoint"] = True
    with pytest.raises(ExperimentRegistryError, match="new protocol"):
        registry.record_event(manifest.experiment_id, "PROTOCOL_DEVIATION", payload)


def test_database_blocks_update_delete_and_detects_privileged_tampering(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "registry.sqlite3"
    registry = ExperimentRegistry(db_path)
    _, _, _, _, manifest, _ = register_verified_fixture(registry, tmp_path, monkeypatch)
    registry.record_event(manifest.experiment_id, "RUN_STARTED", {"runner": "pytest"})
    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE experiments SET manifest_json='{}'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM run_events")
        connection.execute("DROP TRIGGER run_events_no_update")
        connection.execute(
            "UPDATE run_events SET payload_json='{}' WHERE experiment_id=?",
            (manifest.experiment_id,),
        )
    report = registry.verify(manifest.experiment_id)
    assert report["status"] == "NOT_VALID"
    assert "hash-chain" in report["experiments"][0]["errors"][0]


def test_verify_revalidates_event_payload_contract_after_database_rewrite(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "registry.sqlite3"
    registry = ExperimentRegistry(db_path)
    _, _, _, _, manifest, _ = register_verified_fixture(registry, tmp_path, monkeypatch)
    registry.record_event(manifest.experiment_id, "RUN_STARTED")
    registry.record_event(
        manifest.experiment_id,
        "ARTIFACT_RECORDED",
        {
            "artifact_id": "tamper-target",
            "artifact_sha256": "5" * 64,
            "media_type": "application/json",
            "byte_size": 20,
            "role": "test-report",
        },
    )
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TRIGGER run_events_no_update")
        connection.execute(
            "UPDATE run_events SET event_type=?,payload_json=? WHERE experiment_id=? AND sequence_number=2",
            ("PROTOCOL_DEVIATION", json.dumps({"unexpected": "payload"}), manifest.experiment_id),
        )
        from oncoprecision.experiments.registry import canonical_sha256

        row = connection.execute(
            "SELECT created_utc,previous_event_sha256 FROM run_events WHERE experiment_id=? AND sequence_number=2",
            (manifest.experiment_id,),
        ).fetchone()
        event_body = {
            "experiment_id": manifest.experiment_id,
            "sequence_number": 2,
            "event_type": "PROTOCOL_DEVIATION",
            "payload": {"unexpected": "payload"},
            "created_utc": row[0],
            "previous_event_sha256": row[1],
        }
        connection.execute(
            "UPDATE run_events SET event_sha256=? WHERE experiment_id=? AND sequence_number=2",
            (canonical_sha256(event_body), manifest.experiment_id),
        )
    report = registry.verify(manifest.experiment_id)
    assert report["status"] == "NOT_VALID"
    assert "ExperimentRegistryError" in report["experiments"][0]["errors"][0]


def test_metadata_only_registration_cannot_start_or_verify_as_a_run(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    registry.register(manifest)

    with pytest.raises(ExperimentRegistryError, match="BUNDLE_VERIFIED"):
        registry.record_event(manifest.experiment_id, "RUN_STARTED", {"runner": "pytest"})

    report = registry.verify(manifest.experiment_id)
    assert report["status"] == "NOT_VALID"
    assert report["experiments"][0]["bundle_verified"] is False


def test_generic_event_api_cannot_forge_bundle_verified_receipt(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    registry.register(manifest)

    with pytest.raises(ExperimentRegistryError, match="register_verified"):
        registry.record_event(manifest.experiment_id, "BUNDLE_VERIFIED", {})



def test_get_active_run_context_returns_only_hash_verified_bundle_and_start_receipts(
    tmp_path,
    monkeypatch,
):
    registry = ExperimentRegistry(tmp_path / "active-context.sqlite3")
    root, source, intake_run, bundle_path, manifest, registration = register_verified_fixture(
        registry,
        tmp_path,
        monkeypatch,
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    started = registry.start_verified_run(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
        run_id="synthetic-active-training-run",
        runner="pytest-training-adapter",
        host_class="github-actions-linux",
    )

    context = registry.get_active_run_context(manifest.experiment_id)

    assert context["experiment_id"] == manifest.experiment_id
    assert context["manifest_sha256"] == manifest.sha256
    assert context["bundle_receipt"]["bundle_sha256"] == registration["bundle_sha256"]
    assert context["start_receipt"]["run_id"] == started["payload"]["run_id"]
    assert context["start_event_sha256"] == started["event_sha256"]
    assert context["last_event_type"] == "RUN_STARTED"


def test_get_active_run_context_rejects_metadata_only_registration(tmp_path):
    registry = ExperimentRegistry(tmp_path / "metadata-only.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    registry.register(manifest)

    with pytest.raises(ExperimentRegistryError, match="EXPERIMENT_REGISTRY_NOT_VALID"):
        registry.get_active_run_context(manifest.experiment_id)
