import hashlib
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    ExperimentRegistryError,
    canonical_sha256,
)


def _registered_run(tmp_path, monkeypatch):
    from tests.test_experiment_bundle import _make_bundle_fixture

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    registry = ExperimentRegistry(tmp_path / "registry" / "experiments.sqlite3")
    registered = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    started = registry.start_verified_run(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
        run_id="synthetic-run-001",
        runner="pytest-synthetic-contract",
        host_class="github-actions-linux",
    )
    return (
        registry, manifest, registered, started, root, source,
        intake_run, manifest_path, bundle_path,
    )


def _write_result_report(tmp_path, manifest, registered, started, **overrides):
    run_root = tmp_path / "run-output"
    artifact_path = run_root / "artifacts" / "assertions.json"
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_bytes = b'{"bundle_integrity":true,"group_coverage":true}\n'
    artifact_path.write_bytes(artifact_bytes)
    started_at = datetime.fromisoformat(started["payload"]["started_utc"])
    finished_at = (started_at + timedelta(seconds=15)).isoformat()
    endpoints = [
        {
            "endpoint_id": endpoint_id,
            "status": "ESTIMATED",
            "value": True,
            "unit": "boolean",
            "sample_size": 1,
            "method": "synthetic-software-contract-assertions",
            "reference_standard_id": manifest.payload["reference_standard_id"],
            "uncertainty": None,
            "limitations": [],
        }
        for endpoint_id in manifest.payload["endpoint_ids"]
    ]
    report = {
        "schema_version": "1.0",
        "experiment_id": manifest.experiment_id,
        "run_id": started["payload"]["run_id"],
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": registered["bundle_sha256"],
        "execution_context_sha256": started["payload"]["execution_context_sha256"],
        "data_scope": manifest.payload["data_scope"],
        "protocol_sha256": manifest.payload["protocol_sha256"],
        "dataset_manifest_sha256": manifest.payload["dataset_manifest_sha256"],
        "split_manifest_sha256": manifest.payload["split_manifest_sha256"],
        "split_audit_sha256": manifest.payload["split_audit_sha256"],
        "preprocessing_sha256": manifest.payload["preprocessing_sha256"],
        "config_sha256": manifest.payload["config_sha256"],
        "statistical_analysis_plan_sha256": manifest.payload["statistical_analysis_plan_sha256"],
        "code_commit_sha": manifest.payload["code_commit_sha"],
        "code_tree_sha": manifest.payload["code_tree_sha"],
        "runtime": manifest.payload["environment"],
        "random_seeds": manifest.payload["random_seeds"],
        "started_utc": started["payload"]["started_utc"],
        "finished_utc": finished_at,
        "result_status": "COMPLETE",
        "endpoint_results": endpoints,
        "artifacts": [
            {
                "artifact_id": "assertions-output",
                "role": "software-test-output",
                "path": "artifacts/assertions.json",
                "media_type": "application/json",
                "sha256": hashlib.sha256(artifact_bytes).hexdigest(),
                "byte_size": len(artifact_bytes),
            }
        ],
        "limitations": [],
    }
    report.update(overrides)
    report_path = run_root / "result-report.json"
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return report_path, run_root, report


def test_verified_result_report_records_artifacts_and_completes_run(tmp_path, monkeypatch):
    (
        registry, manifest, registered, started, *_,
    ) = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, _ = _write_result_report(
        tmp_path, manifest, registered, started
    )

    recorded = registry.record_verified_results(
        manifest.experiment_id,
        report_path=report_path,
        run_root=run_root,
    )
    verification = registry.verify(manifest.experiment_id)

    assert recorded["status"] == "RECORDED"
    assert recorded["artifact_count"] == 1
    assert recorded["result_status"] == "COMPLETE"
    assert verification["status"] == "PASS"
    experiment = verification["experiments"][0]
    assert experiment["results_recorded"] is True
    assert experiment["result_status"] == "COMPLETE"
    assert experiment["last_event_type"] == "RUN_COMPLETED"
    assert experiment["event_count"] == 5

    evidence_check = registry.verify_result_evidence(
        manifest.experiment_id,
        report_path=report_path,
        run_root=run_root,
    )
    assert evidence_check["status"] == "PASS"
    assert evidence_check["evidence_files_reverified"] is True


def test_result_report_must_bind_the_primary_endpoint_to_the_frozen_reference(
    tmp_path, monkeypatch
):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    report["endpoint_results"][0]["reference_standard_id"] = "unregistered-reference"
    report_path.write_text(json.dumps(report), encoding="utf-8")

    with pytest.raises(ExperimentRegistryError, match="RESULT_REFERENCE_STANDARD_MISMATCH"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )
    assert registry.verify(manifest.experiment_id)["experiments"][0]["last_event_type"] == "RUN_STARTED"


def test_result_report_requires_primary_endpoint_to_be_evaluated(tmp_path, monkeypatch):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    report["endpoint_results"][0].update({
        "status": "NOT_EVALUABLE",
        "value": None,
        "sample_size": 0,
        "limitations": ["No endpoint output was produced."],
    })
    report["result_status"] = "COMPLETE_WITH_LIMITATIONS"
    report["limitations"] = ["Primary endpoint not evaluable."]
    report_path.write_text(json.dumps(report), encoding="utf-8")

    with pytest.raises(ExperimentRegistryError, match="PRIMARY_ENDPOINT_NOT_EVALUATED"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )


def test_result_report_rejects_missing_or_duplicate_endpoints(tmp_path, monkeypatch):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    report["endpoint_results"].pop()
    report_path.write_text(json.dumps(report), encoding="utf-8")

    with pytest.raises(ExperimentRegistryError, match="RESULT_ENDPOINT_INVENTORY_MISMATCH"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )


def test_result_artifact_hash_mismatch_never_closes_run(tmp_path, monkeypatch):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, _ = _write_result_report(
        tmp_path, manifest, registered, started
    )
    (run_root / "artifacts" / "assertions.json").write_text(
        '{"bundle_integrity":false}\n', encoding="utf-8"
    )

    with pytest.raises(ExperimentRegistryError, match="RESULT_ARTIFACT_HASH_MISMATCH"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )
    experiment = registry.verify(manifest.experiment_id)["experiments"][0]
    assert experiment["last_event_type"] == "RUN_STARTED"
    assert experiment["results_recorded"] is False


def test_result_artifact_path_traversal_and_sensitive_fields_are_rejected(
    tmp_path, monkeypatch
):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    report["artifacts"][0]["path"] = "../outside.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ExperimentRegistryError, match="RESULT_ARTIFACT_PATH_INVALID"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )

    report["artifacts"][0]["path"] = "artifacts/assertions.json"
    report["patient_id"] = "must-not-be-recorded"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ExperimentRegistryError, match="RESULT_SCHEMA_INVALID|RESULT_SENSITIVE_METADATA_FORBIDDEN"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )


def test_result_report_must_match_run_id_manifest_and_random_seeds(tmp_path, monkeypatch):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    report["random_seeds"] = {"python": 999}
    report_path.write_text(json.dumps(report), encoding="utf-8")

    with pytest.raises(ExperimentRegistryError, match="RESULT_CONTEXT_MISMATCH"):
        registry.record_verified_results(
            manifest.experiment_id, report_path=report_path, run_root=run_root
        )


def test_unverified_legacy_run_cannot_register_results(tmp_path, monkeypatch):
    from tests.test_experiment_bundle import _make_bundle_fixture

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    registry = ExperimentRegistry(tmp_path / "legacy.sqlite3")
    registry.register_verified(
        manifest,
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    registry.record_event(manifest.experiment_id, "RUN_STARTED", {"runner": "legacy"})
    with pytest.raises(ExperimentRegistryError, match="start_verified_run"):
        registry.record_verified_results(
            manifest.experiment_id,
            report_path=tmp_path / "no-report.json",
            run_root=tmp_path,
        )


def test_generic_event_api_cannot_forge_results_or_completion(tmp_path):
    from tests.test_experiment_registry import make_manifest

    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict(make_manifest())
    registry.register(manifest)
    with pytest.raises(ExperimentRegistryError, match="record_verified_results"):
        registry.record_event(manifest.experiment_id, "RESULTS_RECORDED", {})
    with pytest.raises(ExperimentRegistryError, match="record_verified_results"):
        registry.record_event(manifest.experiment_id, "RUN_COMPLETED", {})



def test_independent_result_verification_detects_post_registration_artifact_drift(
    tmp_path, monkeypatch
):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, _ = _write_result_report(
        tmp_path, manifest, registered, started
    )
    registry.record_verified_results(
        manifest.experiment_id, report_path=report_path, run_root=run_root
    )
    (run_root / "artifacts" / "assertions.json").write_text(
        '{"bundle_integrity":false}\n', encoding="utf-8"
    )

    with pytest.raises(ExperimentRegistryError, match="RESULT_ARTIFACT_HASH_MISMATCH"):
        registry.verify_result_evidence(
            manifest.experiment_id,
            report_path=report_path,
            run_root=run_root,
        )



def test_non_evaluable_secondary_endpoint_requires_explicit_limited_completion(
    tmp_path, monkeypatch
):
    registry, manifest, registered, started, *_ = _registered_run(tmp_path, monkeypatch)
    report_path, run_root, report = _write_result_report(
        tmp_path, manifest, registered, started
    )
    secondary = next(
        item for item in report["endpoint_results"]
        if item["endpoint_id"] != manifest.payload["primary_endpoint_id"]
    )
    secondary.update({
        "status": "NOT_EVALUABLE",
        "value": None,
        "sample_size": 0,
        "limitations": ["Synthetic secondary assertion was intentionally omitted."],
    })
    report["result_status"] = "COMPLETE_WITH_LIMITATIONS"
    report["limitations"] = ["Secondary endpoint is not evaluated in this run."]
    report_path.write_text(json.dumps(report), encoding="utf-8")

    result = registry.record_verified_results(
        manifest.experiment_id, report_path=report_path, run_root=run_root
    )

    assert result["status"] == "RECORDED"
    assert result["result_status"] == "COMPLETE_WITH_LIMITATIONS"
    assert registry.verify_result_evidence(
        manifest.experiment_id, report_path=report_path, run_root=run_root
    )["status"] == "PASS"


def test_start_verified_run_rejects_uncontrolled_runner_metadata(tmp_path, monkeypatch):
    from tests.test_experiment_bundle import _make_bundle_fixture

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    with pytest.raises(ExperimentRegistryError, match="RUNNER_INVALID"):
        registry.start_verified_run(
            manifest,
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run,
            source_dir=source,
            repository_root=root,
            run_id="synthetic-run-001",
            runner="runner with local path",
            host_class="linux-x86-64",
        )

    assert registry.verify(manifest.experiment_id)["experiments"][0]["event_count"] == 1



def test_generic_event_api_cannot_forge_verified_run_start(tmp_path, monkeypatch):
    from tests.test_experiment_bundle import _make_bundle_fixture

    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    registry.register_verified(
        manifest,
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    payload = {
        "run_id": "forged-run-001",
        "runner": "local-research-runner",
        "host_class": "linux-x86-64",
        "bundle_sha256": "a" * 64,
        "manifest_sha256": manifest.sha256,
        "execution_context_sha256": "b" * 64,
        "runtime": manifest.payload["environment"],
        "random_seeds": manifest.payload["random_seeds"],
        "started_utc": "2026-12-13T15:00:00+00:00",
    }

    with pytest.raises(ExperimentRegistryError, match="start_verified_run"):
        registry.record_event(manifest.experiment_id, "RUN_STARTED", payload)
    assert registry.verify(manifest.experiment_id)["experiments"][0]["event_count"] == 1


def test_registry_recomputes_verified_run_execution_context_hash(tmp_path, monkeypatch):
    registry, manifest, _, started, *_ = _registered_run(tmp_path, monkeypatch)
    database_path = registry.path
    with sqlite3.connect(database_path) as connection:
        connection.execute("DROP TRIGGER run_events_no_update")
        payload_row = connection.execute(
            "SELECT payload_json,created_utc,previous_event_sha256 FROM run_events "
            "WHERE experiment_id=? AND sequence_number=2",
            (manifest.experiment_id,),
        ).fetchone()
        payload = json.loads(payload_row[0])
        payload["execution_context_sha256"] = "f" * 64
        event_body = {
            "experiment_id": manifest.experiment_id,
            "sequence_number": 2,
            "event_type": "RUN_STARTED",
            "payload": payload,
            "created_utc": payload_row[1],
            "previous_event_sha256": payload_row[2],
        }
        connection.execute(
            "UPDATE run_events SET payload_json=?,event_sha256=? "
            "WHERE experiment_id=? AND sequence_number=2",
            (
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
                canonical_sha256(event_body),
                manifest.experiment_id,
            ),
        )

    report = registry.verify(manifest.experiment_id)
    assert report["status"] == "NOT_VALID"
    assert "Registry verification failed (ExperimentRegistryError)" in report["experiments"][0]["errors"][0]
