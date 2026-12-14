from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

import pytest

from oncoprecision.experiments.bundle import validate_experiment_bundle
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    ExperimentRegistryError,
)
from oncoprecision.experiments.training_result import (
    TrainingResultAdapterError,
    build_training_result_report,
    record_training_result,
    validate_training_result_preflight,
)
from tests.test_experiment_bundle import _make_bundle_fixture


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prepare_training_result_fixture(tmp_path, monkeypatch):
    root, source, intake_run, bundle_path, original_manifest = _make_bundle_fixture(
        tmp_path,
        monkeypatch,
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    config_path = root / bundle["config_path"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    endpoint_contract_path = root / bundle["endpoint_contract_path"]
    endpoint_contract = json.loads(endpoint_contract_path.read_text(encoding="utf-8"))

    config["parameters"]["model"] = {
        "family": "SYNTHETIC_METRIC_FIXTURE",
        "class_count": 2,
    }
    config["parameters"]["training"] = {
        "seed": 7,
        "max_epochs": 1,
    }
    config["parameters"]["training_result_adapter"] = {
        "schema_version": "1.0",
        "finished_utc_path": ["finished_utc"],
        "limitations_path": ["limitations"],
        "provenance_bindings": {
            "protocol_sha256": ["protocol_sha256"],
            "dataset_manifest_sha256": ["dataset_manifest_sha256"],
            "split_manifest_sha256": ["split_manifest_sha256"],
            "code_commit_sha": ["code_commit_sha"],
            "code_tree_sha": ["code_tree_sha"],
        },
        "runtime_bindings": {
            "python_version": ["runtime", "python_version"],
            "platform": ["runtime", "platform"],
            "oncoprecision_version": ["runtime", "oncoprecision_version"],
        },
        "random_seed_bindings": {
            "python": ["random_seeds", "python"],
            "numpy": ["random_seeds", "numpy"],
        },
        "configuration_bindings": [
            {
                "config_path": ["parameters", "model"],
                "run_manifest_path": ["model"],
            },
            {
                "config_path": ["parameters", "training"],
                "run_manifest_path": ["training"],
            },
        ],
        "endpoint_bindings": [
            {
                "endpoint_id": item["endpoint_id"],
                "protocol_statement": item["protocol_statement"],
                "metric_path": [
                    "metrics",
                    "primary_score" if item["role"] == "PRIMARY" else "secondary_score",
                ],
                "sample_size_path": ["metrics", "sample_size"],
                "unit": "dimensionless",
                "method": "synthetic predeclared software-contract metric",
                "uncertainty": None,
                "not_evaluable_limitations": [],
            }
            for item in endpoint_contract["endpoints"]
        ],
        "artifact_manifest_path": ["artifacts"],
        "artifact_roles": {"model.json": "model-checkpoint"},
        "auxiliary_artifacts": [
            {
                "artifact_id": "test-metrics",
                "role": "evaluation-report",
                "path": "test_metrics.json",
                "media_type": "application/json",
            }
        ],
        "limitations": [
            "Synthetic software-contract fixture only; no mammography model or scientific endpoint is evaluated."
        ],
    }
    _write_json(config_path, config)

    manifest_payload = dict(original_manifest.payload)
    manifest_payload["config_sha256"] = _sha256_file(config_path)
    manifest = ExperimentManifest.from_dict(manifest_payload)
    _write_json(manifest_path, manifest.payload)
    bundle["manifest_sha256"] = manifest.sha256
    _write_json(bundle_path, bundle)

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
        run_id="synthetic-training-run-001",
        runner="pytest-training-result-adapter",
        host_class="github-actions-linux",
    )

    run_root = tmp_path / "training-run-output"
    run_root.mkdir()
    model_path = run_root / "model.json"
    metrics_path = run_root / "test_metrics.json"
    model_bytes = b'{"synthetic_model":"no weights"}\n'
    model_path.write_bytes(model_bytes)
    metrics = {
        "primary_score": 0.95,
        "secondary_score": 0.85,
        "sample_size": 2,
    }
    _write_json(metrics_path, metrics)

    finished = (
        datetime.fromisoformat(started["payload"]["started_utc"])
        + timedelta(seconds=30)
    ).isoformat()
    run_manifest = {
        "schema_version": "1.0",
        "run_id": "fixture-task-training-run",
        "status": "SYNTHETIC_TRAINING_COMPLETE",
        "created_utc": finished,
        "finished_utc": finished,
        "protocol_sha256": manifest.payload["protocol_sha256"],
        "dataset_manifest_sha256": manifest.payload["dataset_manifest_sha256"],
        "split_manifest_sha256": manifest.payload["split_manifest_sha256"],
        "code_commit_sha": manifest.payload["code_commit_sha"],
        "code_tree_sha": manifest.payload["code_tree_sha"],
        "runtime": manifest.payload["environment"],
        "random_seeds": config["random_seeds"],
        "model": config["parameters"]["model"],
        "training": config["parameters"]["training"],
        "metrics": metrics,
        "limitations": [
            "Synthetic software-contract fixture only; no scientific performance is claimed."
        ],
        "artifacts": [{
            "path": "model.json",
            "sha256": hashlib.sha256(model_bytes).hexdigest(),
            "byte_size": len(model_bytes),
        }],
    }
    from oncoprecision.experiments.registry import canonical_sha256

    run_manifest["run_manifest_sha256"] = canonical_sha256(run_manifest)
    run_manifest_path = run_root / "run_manifest.json"
    _write_json(run_manifest_path, run_manifest)
    return {
        "repository_root": root,
        "source_dir": source,
        "intake_run_dir": intake_run,
        "bundle_path": bundle_path,
        "manifest_path": manifest_path,
        "manifest": manifest,
        "registered": registered,
        "started": started,
        "registry": registry,
        "run_root": run_root,
        "run_manifest_path": run_manifest_path,
    }


def test_training_result_adapter_records_and_reverifies_a_frozen_endpoint_run(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)

    result = record_training_result(
        registry=fixture["registry"],
        experiment_id=fixture["manifest"].experiment_id,
        bundle_path=fixture["bundle_path"],
        repository_root=fixture["repository_root"],
        run_root=fixture["run_root"],
    )

    verification = fixture["registry"].verify(fixture["manifest"].experiment_id)
    assert result["status"] == "REGISTERED_AND_VERIFIED"
    assert result["result_receipt"]["status"] == "RECORDED"
    assert result["result_evidence"]["status"] == "PASS"
    assert verification["status"] == "PASS"
    experiment = verification["experiments"][0]
    assert experiment["results_recorded"] is True
    assert experiment["result_status"] == "COMPLETE_WITH_LIMITATIONS"
    assert experiment["last_event_type"] == "RUN_COMPLETED"


def test_training_result_adapter_rejects_changed_checkpoint_before_registry_write(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    context = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    report_path = build_training_result_report(
        run_context=context,
        bundle_path=fixture["bundle_path"],
        repository_root=fixture["repository_root"],
        run_root=fixture["run_root"],
    )
    (fixture["run_root"] / "model.json").write_text(
        '{"tampered":true}\n',
        encoding="utf-8",
    )

    with pytest.raises(ExperimentRegistryError, match="RESULT_ARTIFACT_HASH_MISMATCH"):
        fixture["registry"].record_verified_results(
            fixture["manifest"].experiment_id,
            report_path=report_path,
            run_root=fixture["run_root"],
        )
    assert fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_type"] == "RUN_STARTED"


def test_training_result_adapter_rejects_configuration_changed_after_bundle_freeze(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    config_path = fixture["repository_root"] / bundle["config_path"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["parameters"]["training"]["seed"] = 999
    _write_json(config_path, config)

    context = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_CONFIG_HASH_MISMATCH",
    ):
        build_training_result_report(
            run_context=context,
            bundle_path=fixture["bundle_path"],
            repository_root=fixture["repository_root"],
            run_root=fixture["run_root"],
        )


def test_training_result_adapter_rejects_run_configuration_that_differs_from_frozen_config(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    run_manifest_path = fixture["run_manifest_path"]
    run_manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
    run_manifest["training"]["seed"] = 999
    from oncoprecision.experiments.registry import canonical_sha256

    run_manifest["run_manifest_sha256"] = canonical_sha256({
        key: value for key, value in run_manifest.items() if key != "run_manifest_sha256"
    })
    _write_json(run_manifest_path, run_manifest)

    context = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_EXECUTED_CONFIGURATION_MISMATCH",
    ):
        build_training_result_report(
            run_context=context,
            bundle_path=fixture["bundle_path"],
            repository_root=fixture["repository_root"],
            run_root=fixture["run_root"],
        )



def test_training_result_adapter_rejects_bundle_mutation_after_verified_start(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    bundle["schema_version"] = "1.0"
    bundle["changed_after_verification"] = True
    _write_json(fixture["bundle_path"], bundle)

    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_BUNDLE_RECEIPT_HASH_MISMATCH",
    ):
        record_training_result(
            registry=fixture["registry"],
            experiment_id=fixture["manifest"].experiment_id,
            bundle_path=fixture["bundle_path"],
            repository_root=fixture["repository_root"],
            run_root=fixture["run_root"],
        )
    assert fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_type"] == "RUN_STARTED"


def test_training_result_adapter_rejects_run_created_before_registry_start(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    run_manifest = json.loads(fixture["run_manifest_path"].read_text(encoding="utf-8"))
    run_manifest["created_utc"] = "2020-01-01T00:00:00+00:00"
    from oncoprecision.experiments.registry import canonical_sha256

    run_manifest["run_manifest_sha256"] = canonical_sha256({
        key: value for key, value in run_manifest.items() if key != "run_manifest_sha256"
    })
    _write_json(fixture["run_manifest_path"], run_manifest)

    context = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_RUN_PREDATES_REGISTRY_START",
    ):
        build_training_result_report(
            run_context=context,
            bundle_path=fixture["bundle_path"],
            repository_root=fixture["repository_root"],
            run_root=fixture["run_root"],
        )


def test_training_result_adapter_rejects_finish_time_before_registry_start(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    run_manifest = json.loads(fixture["run_manifest_path"].read_text(encoding="utf-8"))
    run_manifest["finished_utc"] = "2020-01-01T00:00:00+00:00"
    from oncoprecision.experiments.registry import canonical_sha256

    run_manifest["run_manifest_sha256"] = canonical_sha256({
        key: value for key, value in run_manifest.items() if key != "run_manifest_sha256"
    })
    _write_json(fixture["run_manifest_path"], run_manifest)

    context = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_FINISH_PREDATES_REGISTRY_START",
    ):
        build_training_result_report(
            run_context=context,
            bundle_path=fixture["bundle_path"],
            repository_root=fixture["repository_root"],
            run_root=fixture["run_root"],
        )



def test_training_result_adapter_json_schema_matches_runtime_contract(tmp_path, monkeypatch):
    from oncoprecision.experiments import training_result

    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    schema_path = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "schemas"
        / "training-result-adapter.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    config_path = fixture["repository_root"] / bundle["config_path"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    adapter = config["parameters"]["training_result_adapter"]

    assert set(schema["required"]) == training_result._ADAPTER_FIELDS
    assert set(schema["properties"]) == training_result._ADAPTER_FIELDS
    assert set(schema["$defs"]["endpointBinding"]["required"]) == (
        training_result._ENDPOINT_BINDING_FIELDS
    )
    assert set(adapter) == training_result._ADAPTER_FIELDS
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"



def test_bundle_preflight_rejects_unregistered_result_endpoint_before_new_registration(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    config_path = fixture["repository_root"] / bundle["config_path"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["parameters"]["training_result_adapter"]["endpoint_bindings"][0][
        "endpoint_id"
    ] = "invented-endpoint"
    _write_json(config_path, config)

    manifest_path = fixture["manifest_path"]
    manifest_payload = dict(fixture["manifest"].payload)
    manifest_payload["config_sha256"] = _sha256_file(config_path)
    changed_manifest = ExperimentManifest.from_dict(manifest_payload)
    _write_json(manifest_path, changed_manifest.payload)
    bundle["manifest_sha256"] = changed_manifest.sha256
    _write_json(fixture["bundle_path"], bundle)

    validation = validate_experiment_bundle(
        manifest_path=manifest_path,
        bundle_path=fixture["bundle_path"],
        intake_run_dir=fixture["intake_run_dir"],
        source_dir=fixture["source_dir"],
        repository_root=fixture["repository_root"],
    )
    assert validation["status"] == "NOT_VALID"
    assert "TRAINING_RESULT_ADAPTER_NOT_VALID" in validation["reason_codes"]



def _training_result_preflight_arguments(fixture):
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    config_path = fixture["repository_root"] / bundle["config_path"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest = fixture["manifest"].payload
    return {
        "registry": fixture["registry"],
        "experiment_id": fixture["manifest"].experiment_id,
        "bundle_path": fixture["bundle_path"],
        "repository_root": fixture["repository_root"],
        "expected_provenance": {
            key: manifest[key]
            for key in (
                "protocol_sha256",
                "dataset_manifest_sha256",
                "split_manifest_sha256",
                "code_commit_sha",
                "code_tree_sha",
            )
        },
        "expected_runtime": manifest["environment"],
        "expected_random_seeds": manifest["random_seeds"],
        "expected_configuration": {
            key: config["parameters"][key]
            for key in ("model", "training")
        },
        "expected_identity": {
            key: manifest[key]
            for key in ("pathway_id", "protocol_id", "dataset_id", "dataset_version")
        },
    }


def test_training_result_preflight_accepts_exact_active_registry_context(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    result = validate_training_result_preflight(
        **_training_result_preflight_arguments(fixture)
    )
    assert result["status"] == "PREFLIGHT_PASS"
    assert result["experiment_id"] == fixture["manifest"].experiment_id
    assert result["run_id"] == fixture["started"]["payload"]["run_id"]
    assert result["endpoint_count"] == len(fixture["manifest"].payload["endpoint_ids"])
    assert result["bundle_sha256"] == fixture["registered"]["bundle_sha256"]


def test_training_result_preflight_rejects_wrong_protocol_dataset_or_split_hash(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    arguments = _training_result_preflight_arguments(fixture)
    arguments["expected_provenance"] = dict(arguments["expected_provenance"])
    arguments["expected_provenance"]["split_manifest_sha256"] = "0" * 64
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_PREFLIGHT_PROVENANCE_MISMATCH:split_manifest_sha256",
    ):
        validate_training_result_preflight(**arguments)


def test_training_result_preflight_rejects_configuration_different_from_frozen_bundle(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    arguments = _training_result_preflight_arguments(fixture)
    arguments["expected_configuration"] = dict(arguments["expected_configuration"])
    arguments["expected_configuration"]["training"] = {
        **arguments["expected_configuration"]["training"],
        "seed": 88,
    }
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_PREFLIGHT_CONFIGURATION_MISMATCH",
    ):
        validate_training_result_preflight(**arguments)


def test_training_result_preflight_rejects_bundle_bytes_changed_after_verification(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    bundle = json.loads(fixture["bundle_path"].read_text(encoding="utf-8"))
    bundle["mutation_after_start"] = True
    _write_json(fixture["bundle_path"], bundle)
    with pytest.raises(
        TrainingResultAdapterError,
        match="TRAINING_RESULT_BUNDLE_RECEIPT_HASH_MISMATCH",
    ):
        validate_training_result_preflight(
            **_training_result_preflight_arguments(fixture)
        )
