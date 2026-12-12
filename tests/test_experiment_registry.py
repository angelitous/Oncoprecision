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


def test_manifest_requires_frozen_protocol_and_valid_patient_split():
    assert ExperimentManifest.from_dict(make_manifest()).experiment_id == "detection-baseline-v1"
    with pytest.raises(ExperimentRegistryError, match="frozen or preregistered"):
        ExperimentManifest.from_dict(make_manifest(protocol_status="DRAFT"))
    with pytest.raises(ExperimentRegistryError, match="split_unit"):
        ExperimentManifest.from_dict(make_manifest(split_unit="IMAGE"))


def test_registry_registers_idempotently_and_rejects_manifest_redefinition(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    assert registry.register(manifest)["status"] == "REGISTERED"
    assert registry.register(manifest)["status"] == "ALREADY_REGISTERED"
    changed = dict(manifest.payload)
    changed["config_sha256"] = "9" * 64
    with pytest.raises(ExperimentRegistryError, match="different immutable manifest"):
        registry.register(ExperimentManifest.from_dict(changed))


def test_registry_records_hash_chained_run_and_terminal_state(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    registry.register(ExperimentManifest.from_dict(make_manifest()))
    started = registry.record_event("detection-baseline-v1", "RUN_STARTED", {"runner": "pytest"})
    assert started["sequence_number"] == 1
    registry.record_event("detection-baseline-v1", "ARTIFACT_RECORDED", {
        "artifact_id": "test-report",
        "artifact_sha256": "4" * 64,
        "media_type": "application/json",
        "byte_size": 200,
        "role": "evaluation-report",
    })
    registry.record_event("detection-baseline-v1", "RUN_COMPLETED", {"result_report_sha256": "5" * 64})
    report = registry.verify("detection-baseline-v1")
    assert report["status"] == "PASS"
    assert report["experiments"][0]["event_count"] == 3
    with pytest.raises(ExperimentRegistryError, match="terminal"):
        registry.record_event("detection-baseline-v1", "ARTIFACT_RECORDED", {})


def test_protocol_deviation_must_keep_frozen_protocol_and_endpoint(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    registry.register(ExperimentManifest.from_dict(make_manifest()))
    registry.record_event("detection-baseline-v1", "RUN_STARTED")
    payload = {
        "deviation_id": "temporary-memory-batch-reduction",
        "deviation_type": "EXECUTION",
        "description": "Reduce batch size after out-of-memory termination.",
        "justification": "Keep model, endpoint and input pipeline unchanged.",
        "severity": "MINOR",
        "affected_endpoint_id": "lesion-froc",
        "recorded_by_role": "Research engineer",
        "reviewed_by_role": "Principal investigator",
        "approved": True,
        "protocol_sha256": "a" * 64,
        "changes_primary_endpoint": False,
    }
    assert registry.record_event("detection-baseline-v1", "PROTOCOL_DEVIATION", payload)["sequence_number"] == 2
    payload["changes_primary_endpoint"] = True
    with pytest.raises(ExperimentRegistryError, match="new protocol"):
        registry.record_event("detection-baseline-v1", "PROTOCOL_DEVIATION", payload)


def test_database_blocks_update_and_delete_and_verify_detects_privileged_tampering(tmp_path):
    db_path = tmp_path / "registry.sqlite3"
    registry = ExperimentRegistry(db_path)
    registry.register(ExperimentManifest.from_dict(make_manifest()))
    registry.record_event("detection-baseline-v1", "RUN_STARTED", {"runner": "pytest"})
    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE experiments SET manifest_json='{}'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM run_events")
        connection.execute("DROP TRIGGER run_events_no_update")
        connection.execute(
            "UPDATE run_events SET payload_json='{}' WHERE experiment_id=?",
            ("detection-baseline-v1",),
        )
    report = registry.verify("detection-baseline-v1")
    assert report["status"] == "NOT_VALID"
    assert "hash-chain" in report["experiments"][0]["errors"][0]


def test_verify_revalidates_event_payload_contract_after_database_rewrite(tmp_path):
    db_path = tmp_path / "registry.sqlite3"
    registry = ExperimentRegistry(db_path)
    registry.register(ExperimentManifest.from_dict(make_manifest()))
    registry.record_event("detection-baseline-v1", "RUN_STARTED")
    registry.record_event("detection-baseline-v1", "RUN_COMPLETED", {"result_report_sha256": "5" * 64})
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TRIGGER run_events_no_update")
        connection.execute(
            "UPDATE run_events SET event_type=?,payload_json=? WHERE experiment_id=? AND sequence_number=2",
            ("PROTOCOL_DEVIATION", json.dumps({"unexpected": "payload"}), "detection-baseline-v1"),
        )
        # Rebuild the chain hash to simulate an administrator who can rewrite SQLite.
        from oncoprecision.experiments.registry import canonical_sha256
        row = connection.execute(
            "SELECT created_utc,previous_event_sha256 FROM run_events WHERE experiment_id=? AND sequence_number=2",
            ("detection-baseline-v1",),
        ).fetchone()
        event_body = {
            "experiment_id": "detection-baseline-v1",
            "sequence_number": 2,
            "event_type": "PROTOCOL_DEVIATION",
            "payload": {"unexpected": "payload"},
            "created_utc": row[0],
            "previous_event_sha256": row[1],
        }
        connection.execute(
            "UPDATE run_events SET event_sha256=? WHERE experiment_id=? AND sequence_number=2",
            (canonical_sha256(event_body), "detection-baseline-v1"),
        )
    report = registry.verify("detection-baseline-v1")
    assert report["status"] == "NOT_VALID"
    assert "ExperimentRegistryError" in report["experiments"][0]["errors"][0]
