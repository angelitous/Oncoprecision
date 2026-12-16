"""Sequential, fail-closed orchestration of every registered dataset/task pair.

This module coordinates the existing Data Catalog, AIME governance evaluator,
training compatibility registry, task-specific adapter registry and
training_orchestrator.py. It does not download datasets, infer labels, create
patient splits, or replace the Experiment Registry.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Mapping

from oncoprecision.datasets.catalog import (
    DataCatalogError,
    evaluate_data_eligibility,
    load_data_catalog,
)
from oncoprecision.training.orchestrator import (
    TrainingOrchestrationError,
    build_training_plan,
)

CAMPAIGN_SCHEMA_VERSION = "1.0"
CONFIG_FIELDS = {
    "schema_version", "campaign_id", "continue_on_failure", "datasets",
}
DATASET_FIELDS = {
    "dataset_id", "dataset_record_path", "evidence_path", "data_root",
    "dataset_manifest_path", "tasks",
}
TASK_FIELDS = {
    "evidence_path", "dataset_manifest_path", "split_manifest_path",
    "protocol_path", "output_dir", "device", "training_args", "experiment",
}
EXPERIMENT_FIELDS = {
    "experiment_id", "experiment_registry", "experiment_bundle",
    "experiment_run_root", "experiment_trust_store",
}
TRAINING_ARGUMENTS = {
    "seed", "image_size", "batch_size", "max_epochs", "patience",
    "learning_rate", "weight_decay", "label_smoothing", "bootstrap_draws",
    "samples_per_patient", "max_iterations", "stability_repeats",
    "map_images_per_split", "map_side", "minimum_patients",
    "inference_batch_pixels", "image_batch_size", "uncertain_threshold",
    "resource_cache_dir", "resource_cache_max_gb", "minimum_free_gb",
    "max_run_artifact_gb",
}
MASK_TASKS = {
    "roi-anatomy-segmentation",
    "bcqe-supervised-tissue-segmentation",
    "lesion-segmentation",
}
PATH_ARGUMENTS = {
    "resource_cache_dir": "--resource-cache-dir",
}
VALUE_ARGUMENTS = {
    "seed": "--seed",
    "image_size": "--image-size",
    "batch_size": "--batch-size",
    "max_epochs": "--max-epochs",
    "patience": "--patience",
    "learning_rate": "--learning-rate",
    "weight_decay": "--weight-decay",
    "label_smoothing": "--label-smoothing",
    "bootstrap_draws": "--bootstrap-draws",
    "samples_per_patient": "--samples-per-patient",
    "max_iterations": "--max-iterations",
    "stability_repeats": "--stability-repeats",
    "map_images_per_split": "--map-images-per-split",
    "map_side": "--map-side",
    "minimum_patients": "--minimum-patients",
    "inference_batch_pixels": "--inference-batch-pixels",
    "image_batch_size": "--image-batch-size",
    "uncertain_threshold": "--uncertain-threshold",
    "resource_cache_max_gb": "--resource-cache-max-gb",
    "minimum_free_gb": "--minimum-free-gb",
    "max_run_artifact_gb": "--max-run-artifact-gb",
}
READY_PLAN_STATES = {
    "READY_FOR_EXECUTION",
    "READY_FOR_EXPLORATORY_EXECUTION",
    "READY_FOR_SEPARATE_PHYSICAL_WORKFLOW",
}


class DatasetCampaignError(ValueError):
    """Raised when a campaign manifest is unsafe or structurally invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DatasetCampaignError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                DatasetCampaignError("JSON_NONFINITE_VALUE")
            ),
        )
    except DatasetCampaignError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DatasetCampaignError(code) from exc
    if not isinstance(value, dict):
        raise DatasetCampaignError(code)
    return value


def _resolve_path(value: Any, base_dir: Path, code: str) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise DatasetCampaignError(code)
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return Path(os.path.abspath(candidate))


def _assert_outside_repository(path: Path, repository_root: Path, code: str) -> None:
    root = repository_root.resolve(strict=True)
    candidate = path.resolve(strict=False)
    if candidate == root or root in candidate.parents:
        raise DatasetCampaignError(code)


def _load_evidence(path: Path | None) -> dict[str, bool]:
    if path is None:
        return {}
    payload = _read_json(path, "EVIDENCE_FILE_INVALID")
    if any(not isinstance(key, str) or type(value) is not bool
           for key, value in payload.items()):
        raise DatasetCampaignError("EVIDENCE_VALUES_MUST_BE_BOOLEAN")
    return payload


def _merge_evidence(*evidence: Mapping[str, bool]) -> dict[str, bool]:
    merged: dict[str, bool] = {}
    for item in evidence:
        for key, value in item.items():
            if key in merged and merged[key] is not value:
                raise DatasetCampaignError("EVIDENCE_GATE_CONFLICT")
            merged[key] = value
    return merged


def _validate_config(payload: Mapping[str, Any]) -> None:
    if set(payload) != CONFIG_FIELDS:
        raise DatasetCampaignError("CAMPAIGN_ROOT_FIELDS_INVALID")
    if payload.get("schema_version") != CAMPAIGN_SCHEMA_VERSION:
        raise DatasetCampaignError("CAMPAIGN_SCHEMA_UNSUPPORTED")
    campaign_id = payload.get("campaign_id")
    if (
        not isinstance(campaign_id, str)
        or not campaign_id
        or len(campaign_id) > 100
        or any(not (ch.islower() or ch.isdigit() or ch == "-") for ch in campaign_id)
    ):
        raise DatasetCampaignError("CAMPAIGN_ID_INVALID")
    if type(payload.get("continue_on_failure")) is not bool:
        raise DatasetCampaignError("CONTINUE_ON_FAILURE_MUST_BE_BOOLEAN")
    datasets = payload.get("datasets")
    if not isinstance(datasets, list):
        raise DatasetCampaignError("CAMPAIGN_DATASETS_MUST_BE_ARRAY")
    seen: set[str] = set()
    for index, dataset in enumerate(datasets):
        if not isinstance(dataset, dict) or set(dataset) != DATASET_FIELDS:
            raise DatasetCampaignError(f"DATASET_{index}_FIELDS_INVALID")
        dataset_id = dataset.get("dataset_id")
        if not isinstance(dataset_id, str) or not dataset_id or dataset_id in seen:
            raise DatasetCampaignError(f"DATASET_{index}_ID_INVALID_OR_DUPLICATE")
        seen.add(dataset_id)
        tasks = dataset.get("tasks")
        if not isinstance(tasks, dict):
            raise DatasetCampaignError(f"DATASET_{index}_TASKS_INVALID")
        for task_id, task in tasks.items():
            if not isinstance(task_id, str) or not isinstance(task, dict):
                raise DatasetCampaignError(f"DATASET_{index}_TASK_ENTRY_INVALID")
            if set(task) - TASK_FIELDS:
                raise DatasetCampaignError(f"DATASET_{index}_TASK_FIELDS_INVALID")
            if not isinstance(task.get("training_args", {}), dict):
                raise DatasetCampaignError(f"DATASET_{index}_TRAINING_ARGS_INVALID")
            training_args = task.get("training_args", {})
            if set(training_args) - TRAINING_ARGUMENTS:
                raise DatasetCampaignError(f"DATASET_{index}_TRAINING_ARGUMENTS_UNSUPPORTED")
            experiment = task.get("experiment")
            if experiment is not None:
                if not isinstance(experiment, dict) or set(experiment) - EXPERIMENT_FIELDS:
                    raise DatasetCampaignError(f"DATASET_{index}_EXPERIMENT_BINDING_INVALID")


def _runtime_configuration(
    *,
    task_id: str,
    dataset_config: Mapping[str, Any],
    task_config: Mapping[str, Any] | None,
    config_dir: Path,
    repository_root: Path,
) -> tuple[dict[str, Any], list[str]]:
    task = dict(task_config or {})
    resolved: dict[str, Any] = {}
    required_fields = {
        "dataset_record_path": dataset_config.get("dataset_record_path"),
        "evidence_path": task.get("evidence_path", dataset_config.get("evidence_path")),
        "data_root": dataset_config.get("data_root"),
        "dataset_manifest_path": task.get(
            "dataset_manifest_path", dataset_config.get("dataset_manifest_path")
        ),
        "output_dir": task.get("output_dir"),
    }
    optional_fields = {
        "split_manifest_path": task.get("split_manifest_path"),
        "protocol_path": task.get("protocol_path"),
    }
    missing: list[str] = []
    for name, raw in required_fields.items():
        path = _resolve_path(raw, config_dir, f"RUNTIME_PATH_{name.upper()}_INVALID")
        if path is None:
            missing.append(name)
            continue
        resolved[name] = path
    for name, raw in optional_fields.items():
        path = _resolve_path(raw, config_dir, f"RUNTIME_PATH_{name.upper()}_INVALID")
        if path is not None:
            resolved[name] = path

    experiment = task.get("experiment")
    if experiment is not None:
        resolved["experiment"] = experiment
    if task.get("device") is not None:
        if not isinstance(task["device"], str) or not task["device"].strip():
            raise DatasetCampaignError("DEVICE_NAME_INVALID")
        resolved["device"] = task["device"]
    training_args = dict(task.get("training_args", {}))
    for key, value in list(training_args.items()):
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise DatasetCampaignError("TRAINING_ARGUMENT_VALUE_INVALID")
        if isinstance(value, float) and (value != value or abs(value) == float("inf")):
            raise DatasetCampaignError("TRAINING_ARGUMENT_VALUE_NONFINITE")
        if key == "resource_cache_dir":
            cache_path = _resolve_path(value, config_dir, "RESOURCE_CACHE_PATH_INVALID")
            if cache_path is None:
                raise DatasetCampaignError("RESOURCE_CACHE_PATH_INVALID")
            _assert_outside_repository(
                cache_path, repository_root, "RESOURCE_CACHE_PATH_INSIDE_REPOSITORY"
            )
            training_args[key] = str(cache_path)
    resolved["training_args"] = training_args

    if (
        task_id in {"bcqe-reader-density-agreement", "detection-lesion-localization"}
        or task_id in MASK_TASKS
    ) and "split_manifest_path" not in resolved:
        missing.append("split_manifest_path")
    if (
        task_id == "detection-lesion-localization" or task_id in MASK_TASKS
    ) and "protocol_path" not in resolved:
        missing.append("protocol_path")
    if task_id == "bcqe-unsupervised-composition":
        experiment_value = resolved.get("experiment")
        if not isinstance(experiment_value, dict):
            missing.append("experiment")
        else:
            experiment_id = experiment_value.get("experiment_id")
            if experiment_id is not None and (
                not isinstance(experiment_id, str) or not experiment_id.strip()
            ):
                raise DatasetCampaignError("EXPERIMENT_ID_INVALID")
            required = {
                "experiment_id", "experiment_registry",
                "experiment_bundle", "experiment_run_root",
            }
            missing_binding = [
                key for key in sorted(required)
                if not isinstance(experiment_value.get(key), str)
                or not experiment_value[key].strip()
            ]
            if missing_binding:
                missing.append("experiment_binding:" + ",".join(missing_binding))
    if "output_dir" in resolved:
        output_dir = resolved["output_dir"]
        _assert_outside_repository(
            output_dir, repository_root, "OUTPUT_DIRECTORY_INSIDE_REPOSITORY"
        )
        if output_dir.exists() or output_dir.is_symlink():
            missing.append("output_dir_must_be_new")
    for name in (
        "dataset_record_path", "evidence_path", "data_root",
        "dataset_manifest_path",
    ):
        path = resolved.get(name)
        if path is None:
            continue
        _assert_outside_repository(
            path, repository_root, f"{name.upper()}_INSIDE_REPOSITORY"
        )
        if not path.exists():
            missing.append(name + "_not_found")
    if "data_root" in resolved and resolved["data_root"].exists():
        if not resolved["data_root"].is_dir():
            missing.append("data_root_not_directory")
    for name in (
        "dataset_manifest_path", "dataset_record_path", "evidence_path",
        "split_manifest_path", "protocol_path",
    ):
        path = resolved.get(name)
        if path is not None:
            if name != "protocol_path":
                _assert_outside_repository(
                    path, repository_root, f"{name.upper()}_INSIDE_REPOSITORY"
                )
            if not path.is_file():
                missing.append(name + "_not_file")
    if "output_dir" in resolved and "data_root" in resolved:
        data_root = resolved["data_root"].resolve(strict=False)
        output_dir = resolved["output_dir"].resolve(strict=False)
        if output_dir == data_root or data_root in output_dir.parents or output_dir in data_root.parents:
            raise DatasetCampaignError("OUTPUT_DIRECTORY_OVERLAPS_SOURCE_DATA")
    if task_id == "bcqe-unsupervised-composition" and isinstance(experiment, dict):
        bundle = _resolve_path(experiment.get("experiment_bundle"), config_dir, "EXPERIMENT_BUNDLE_PATH_INVALID")
        run_root = _resolve_path(experiment.get("experiment_run_root"), config_dir, "EXPERIMENT_RUN_ROOT_INVALID")
        registry = _resolve_path(experiment.get("experiment_registry"), config_dir, "EXPERIMENT_REGISTRY_PATH_INVALID")
        trust_store = _resolve_path(experiment.get("experiment_trust_store"), config_dir, "EXPERIMENT_TRUST_STORE_PATH_INVALID")
        for name, path in (
            ("experiment_bundle", bundle), ("experiment_run_root", run_root),
            ("experiment_registry", registry), ("experiment_trust_store", trust_store),
        ):
            if path is not None:
                if name == "experiment_bundle":
                    if not path.is_file():
                        missing.append("experiment_bundle_not_file")
                elif name == "experiment_run_root":
                    if not path.is_dir():
                        missing.append("experiment_run_root_not_directory")
                elif name == "experiment_registry":
                    if not path.exists():
                        missing.append("experiment_registry_not_found")
                elif name == "experiment_trust_store" and not path.is_file():
                    missing.append("experiment_trust_store_not_file")
        if bundle is not None and run_root is not None and "output_dir" in resolved:
            try:
                resolved["output_dir"].resolve(strict=False).relative_to(run_root.resolve(strict=True))
            except (OSError, ValueError) as exc:
                raise DatasetCampaignError(
                    "FCM_OUTPUT_MUST_BE_INSIDE_EXPERIMENT_RUN_ROOT"
                ) from exc
        if run_root is not None:
            _assert_outside_repository(
                run_root, repository_root, "EXPERIMENT_RUN_ROOT_INSIDE_REPOSITORY"
            )
        if run_root is not None and "data_root" in resolved:
            source_root = resolved["data_root"].resolve(strict=True) if resolved["data_root"].exists() else resolved["data_root"]
            run_candidate = run_root.resolve(strict=False)
            if run_candidate == source_root or source_root in run_candidate.parents or run_candidate in source_root.parents:
                raise DatasetCampaignError("EXPERIMENT_RUN_ROOT_OVERLAPS_SOURCE_DATA")
        resolved["experiment_paths"] = {
            "experiment_bundle": bundle,
            "experiment_run_root": run_root,
            "experiment_registry": registry,
            "experiment_trust_store": trust_store,
        }
    return resolved, sorted(set(missing))


def _build_runner_command(
    *,
    task_id: str,
    dataset_id: str,
    plan: Mapping[str, Any],
    runtime: Mapping[str, Any],
    repository_root: Path,
    python_executable: str,
) -> list[str]:
    command = [
        python_executable,
        str(repository_root / "scripts" / "training_orchestrator.py"),
        "run",
        "--task", task_id,
        "--dataset", dataset_id,
        "--repo-root", str(repository_root),
        "--data-root", str(runtime["data_root"]),
        "--dataset-manifest", str(runtime["dataset_manifest_path"]),
        "--dataset-record", str(runtime["dataset_record_path"]),
        "--output-dir", str(runtime["output_dir"]),
        "--evidence", str(runtime["evidence_path"]),
    ]
    if runtime.get("split_manifest_path") is not None:
        command.extend(["--split-manifest", str(runtime["split_manifest_path"])])
    if runtime.get("protocol_path") is not None:
        command.extend(["--protocol", str(runtime["protocol_path"])])
    if runtime.get("device") is not None:
        command.extend(["--device", runtime["device"]])
    for key, value in runtime.get("training_args", {}).items():
        flag = PATH_ARGUMENTS.get(key) or VALUE_ARGUMENTS.get(key)
        if flag is not None:
            command.extend([flag, str(value)])
    experiment = runtime.get("experiment")
    paths = runtime.get("experiment_paths", {})
    if isinstance(experiment, dict):
        command.extend([
            "--experiment-id", experiment["experiment_id"],
            "--experiment-bundle", str(paths["experiment_bundle"]),
            "--experiment-run-root", str(paths["experiment_run_root"]),
            "--experiment-registry", str(paths["experiment_registry"])
            if paths.get("experiment_registry") else str(repository_root / ".oncoprecision" / "experiments.sqlite3"),
        ])
        if paths.get("experiment_trust_store") is not None:
            command.extend(["--experiment-trust-store", str(paths["experiment_trust_store"])])
    return command


def _safe_summary(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(token in lowered for token in (
                "path", "directory", "data_root", "source_root", "absolute",
            )):
                continue
            result[str(key)] = _safe_summary(item)
        return result
    if isinstance(value, list):
        return [_safe_summary(item) for item in value[:500]]
    if isinstance(value, str):
        return value[:1000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return None


def build_dataset_campaign_plan(
    *,
    campaign_path: str | Path,
    repository_root: str | Path,
    allow_exploratory: bool = False,
) -> dict[str, Any]:
    root = Path(repository_root).expanduser().resolve(strict=True)
    config_path = Path(campaign_path).expanduser().resolve(strict=True)
    _assert_outside_repository(config_path, root, "CAMPAIGN_CONFIG_INSIDE_REPOSITORY")
    config = _read_json(config_path, "CAMPAIGN_CONFIG_UNREADABLE_OR_INVALID")
    _validate_config(config)
    catalog = load_data_catalog()
    profiles = {item["dataset_id"]: item for item in catalog["datasets"]}
    tasks_by_id = {item["task_id"]: item for item in catalog["tasks"]}
    configured = {item["dataset_id"]: item for item in config["datasets"]}
    unknown = set(configured) - set(profiles)
    if unknown:
        raise DatasetCampaignError("UNKNOWN_DATASET_IDS:" + ",".join(sorted(unknown)))
    compatibility_order = [
        (dataset["dataset_id"], binding["task_id"], binding)
        for dataset in catalog["datasets"]
        for binding in dataset["task_bindings"]
    ]
    registered_tasks_by_dataset: dict[str, set[str]] = {}
    for dataset_id, task_id, _binding in compatibility_order:
        registered_tasks_by_dataset.setdefault(dataset_id, set()).add(task_id)
    for dataset_id, dataset_config in configured.items():
        unknown_tasks = set(dataset_config["tasks"]) - registered_tasks_by_dataset.get(dataset_id, set())
        if unknown_tasks:
            raise DatasetCampaignError(
                "TASK_NOT_REGISTERED_FOR_DATASET:" + ",".join(sorted(unknown_tasks))
            )
    dataset_rows: list[dict[str, Any]] = []
    for dataset in catalog["datasets"]:
        dataset_id = dataset["dataset_id"]
        dataset_config = configured.get(dataset_id, {
            "dataset_id": dataset_id,
            "dataset_record_path": None,
            "evidence_path": None,
            "data_root": None,
            "dataset_manifest_path": None,
            "tasks": {},
        })
        config_dir = config_path.parent
        record_path = _resolve_path(
            dataset_config.get("dataset_record_path"), config_dir, "DATASET_RECORD_PATH_INVALID"
        )
        dataset_evidence_path = _resolve_path(
            dataset_config.get("evidence_path"), config_dir, "DATASET_EVIDENCE_PATH_INVALID"
        )
        if record_path is not None:
            _assert_outside_repository(record_path, root, "DATASET_RECORD_INSIDE_REPOSITORY")
            if not record_path.is_file():
                raise DatasetCampaignError("DATASET_RECORD_NOT_FOUND")
        if dataset_evidence_path is not None:
            _assert_outside_repository(dataset_evidence_path, root, "DATASET_EVIDENCE_INSIDE_REPOSITORY")
        dataset_evidence = _load_evidence(dataset_evidence_path)
        task_rows: list[dict[str, Any]] = []
        for pair_dataset_id, task_id, binding in compatibility_order:
            if pair_dataset_id != dataset_id:
                continue
            task_config = dataset_config["tasks"].get(task_id)
            if task_config is None:
                task_config = {}
            if not isinstance(task_config, dict):
                raise DatasetCampaignError("TASK_CONFIGURATION_INVALID")
            task_evidence_path = _resolve_path(
                task_config.get("evidence_path", dataset_config.get("evidence_path")),
                config_dir, "TASK_EVIDENCE_PATH_INVALID",
            )
            if task_evidence_path is not None:
                _assert_outside_repository(task_evidence_path, root, "TASK_EVIDENCE_INSIDE_REPOSITORY")
            task_evidence = (
                _load_evidence(task_evidence_path)
                if task_evidence_path is not None and task_evidence_path != dataset_evidence_path
                else dataset_evidence
            )
            evidence = _merge_evidence(dataset_evidence, task_evidence)
            try:
                data_gate = evaluate_data_eligibility(
                    task_id=task_id,
                    dataset_id=dataset_id,
                    evidence=evidence,
                    dataset_record_path=record_path,
                )
                training_plan = build_training_plan(
                    task_id=task_id,
                    dataset_id=dataset_id,
                    repository_root=root,
                    dataset_record_path=record_path,
                    evidence=evidence,
                )
            except (DataCatalogError, TrainingOrchestrationError) as exc:
                data_gate = {
                    "decision": "BLOCKED_PREFLIGHT_ERROR",
                    "can_execute": False,
                    "missing_evidence": [],
                    "notes": [str(exc)],
                }
                training_plan = {
                    "status": "BLOCKED_PREFLIGHT_ERROR",
                    "can_execute": False,
                    "adapter": {"implementation_state": "UNKNOWN", "entrypoint": None, "limitations": []},
                }

            exploratory = (
                binding.get("suitability") == "EXPLORATORY_ONLY"
                or data_gate.get("decision") == "EXPLORATORY_ONLY"
            )
            if data_gate.get("decision") == "BLOCKED_PREFLIGHT_ERROR":
                disposition = "BLOCKED_PREFLIGHT_ERROR"
            elif data_gate.get("decision") == "BLOCKED_TASK_DATASET_INCOMPATIBLE":
                disposition = "BLOCKED_REFERENCE_INCOMPATIBLE"
            elif data_gate.get("decision") == "BLOCKED_ADAPTER_NOT_TRAINING_READY":
                disposition = "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
            elif data_gate.get("decision") == "BLOCKED_ADAPTER_NOT_AVAILABLE":
                disposition = "BLOCKED_SOURCE_ADAPTER_NOT_AVAILABLE"
            elif data_gate.get("decision") == "BLOCKED_NON_ML_DATASET":
                disposition = "SEPARATE_PHYSICAL_WORKFLOW"
            elif data_gate.get("decision") == "BLOCKED_BY_AIME_GOVERNANCE":
                disposition = "BLOCKED_AIME_GOVERNANCE"
            elif data_gate.get("decision") == "NEEDS_GOVERNANCE_REVIEW":
                disposition = "NEEDS_GOVERNANCE_REVIEW"
            elif data_gate.get("decision") == "NEEDS_SOURCE_OR_TASK_EVIDENCE":
                disposition = "NEEDS_SOURCE_OR_TASK_EVIDENCE"
            elif exploratory and not allow_exploratory:
                disposition = "EXPLORATORY_REQUIRES_EXPLICIT_OPT_IN"
            elif not training_plan.get("can_execute"):
                disposition = training_plan.get("status", "BLOCKED_NO_EXECUTABLE_TASK_ADAPTER")
            else:
                disposition = "READY_FOR_EXECUTION"

            runtime, runtime_missing = _runtime_configuration(
                task_id=task_id,
                dataset_config=dataset_config,
                task_config=task_config,
                config_dir=config_dir,
                repository_root=root,
            )
            runtime_configured = len(runtime_missing) == 0
            dispatchable = disposition == "READY_FOR_EXECUTION" and runtime_configured
            if disposition == "READY_FOR_EXECUTION" and not runtime_configured:
                runtime_status = "RUNTIME_CONFIGURATION_INCOMPLETE"
            elif runtime_configured:
                runtime_status = "CONFIGURED"
            else:
                runtime_status = "NOT_CONFIGURED"
            task_rows.append({
                "task_id": task_id,
                "experiment_registry_binding": (
                    "EXISTING_BINDING_REQUIRED"
                    if task_id == "bcqe-unsupervised-composition"
                    else "TASK_RESULT_REGISTRATION_NOT_YET_INTEGRATED"
                ),
                "task_family": tasks_by_id[task_id]["family"],
                "target": tasks_by_id[task_id]["target"],
                "reference_standard": tasks_by_id[task_id]["reference_standard"],
                "suitability": binding["suitability"],
                "disposition": disposition,
                "exploratory": exploratory,
                "dispatchable": dispatchable,
                "runtime_configuration_status": runtime_status,
                "missing_runtime_bindings": runtime_missing,
                "source_gate": {
                    "decision": data_gate.get("decision"),
                    "source_adapter_status": data_gate.get("source_adapter_status"),
                    "aime_admission_status": data_gate.get("aime_admission_status"),
                    "missing_evidence": data_gate.get("missing_evidence", []),
                    "notes": data_gate.get("notes", []),
                },
                "training_adapter": {
                    "implementation_state": training_plan.get("adapter", {}).get("implementation_state"),
                    "entrypoint": training_plan.get("adapter", {}).get("entrypoint"),
                    "limitations": training_plan.get("adapter", {}).get("limitations", []),
                },
            })
        dataset_rows.append({
            "dataset_id": dataset_id,
            "name": dataset["name"],
            "source_adapter_status": dataset["adapter_status"],
            "access_policy": dataset["access_policy"],
            "task_count": len(task_rows),
            "tasks": task_rows,
        })

    return {
        "schema_version": "1.0",
        "campaign_id": config["campaign_id"],
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "execution_mode": "SEQUENTIAL_DATASET_THEN_TASK",
        "allow_exploratory": allow_exploratory,
        "repository_head": _git_head(root),
        "datasets": dataset_rows,
        "limitations": [
            "Dataset retrieval is not performed; restricted access and credentials remain with the operator.",
            "AIME DatasetRecord admission and task-specific source evidence must pass independently.",
            "Reader labels, spatial boxes, lesion contours, tissue masks and pathology references are never substituted for one another.",
            "The campaign uses patient-grouped manifests and frozen protocols supplied for each task; it does not invent patient linkage, labels or splits.",
            "Only existing executable task adapters are dispatched. PARTIAL, NOT_IMPLEMENTED and audit-only source adapters remain blocked.",
            "Exploratory FCM outputs are fuzzy clustering summaries, not validated tissue segmentation or calibrated probabilities.",
            "The existing Experiment Registry result binding is integrated for BCQE FCM only; other task trainers still require task-specific result registration.",
            "Training is research-only and does not establish clinical validity or clinical authorization.",
        ],
    }


def _git_head(root: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=False, timeout=10,
        )
        if completed.returncode == 0:
            value = completed.stdout.strip()
            return value if len(value) == 40 else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None


def execute_dataset_campaign(
    *,
    campaign_path: str | Path,
    repository_root: str | Path,
    output_json: str | Path,
    allow_exploratory: bool = False,
    timeout_seconds: int | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    python_executable: str = sys.executable,
) -> tuple[dict[str, Any], int]:
    root = Path(repository_root).expanduser().resolve(strict=True)
    output_path = Path(output_json).expanduser()
    if not output_path.is_absolute():
        output_path = Path(campaign_path).expanduser().resolve(strict=True).parent / output_path
    output_path = Path(os.path.abspath(output_path))
    _assert_outside_repository(output_path, root, "CAMPAIGN_REPORT_INSIDE_REPOSITORY")
    if output_path.exists() or output_path.is_symlink():
        raise DatasetCampaignError("CAMPAIGN_REPORT_ALREADY_EXISTS")
    plan = build_dataset_campaign_plan(
        campaign_path=campaign_path,
        repository_root=root,
        allow_exploratory=allow_exploratory,
    )
    config_path = Path(campaign_path).expanduser().resolve(strict=True)
    config = _read_json(config_path, "CAMPAIGN_CONFIG_UNREADABLE_OR_INVALID")
    continue_on_failure = config["continue_on_failure"]
    for dataset in plan["datasets"]:
        for task in dataset["tasks"]:
            if not task["dispatchable"]:
                task["execution"] = {"status": "NOT_DISPATCHED"}
                continue
            dataset_config = next(
                item for item in config["datasets"] if item["dataset_id"] == dataset["dataset_id"]
            )
            task_config = dataset_config["tasks"][task["task_id"]]
            runtime, missing = _runtime_configuration(
                task_id=task["task_id"],
                dataset_config=dataset_config,
                task_config=task_config,
                config_dir=config_path.parent,
                repository_root=root,
            )
            if missing:
                task["dispatchable"] = False
                task["disposition"] = "RUNTIME_CONFIGURATION_INCOMPLETE"
                task["missing_runtime_bindings"] = missing
                task["execution"] = {"status": "NOT_DISPATCHED"}
                continue
            command = _build_runner_command(
                task_id=task["task_id"],
                dataset_id=dataset["dataset_id"],
                plan=task,
                runtime=runtime,
                repository_root=root,
                python_executable=python_executable,
            )
            task["execution"] = {"status": "RUNNING"}
            try:
                completed = runner(
                    command,
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=timeout_seconds,
                )
                try:
                    runner_payload = json.loads(completed.stdout)
                except (json.JSONDecodeError, TypeError):
                    runner_payload = None
                ready_preflight_states = {
                    "READY_FOR_EXECUTION",
                    "READY_FOR_EXPLORATORY_EXECUTION",
                }
                execution_payload = (
                    runner_payload.get("execution")
                    if isinstance(runner_payload, dict) else None
                )
                run_manifest_digest = (
                    execution_payload.get("run_manifest_sha256")
                    if isinstance(execution_payload, dict) else None
                )
                valid_runner_result = (
                    isinstance(runner_payload, dict)
                    and runner_payload.get("preflight_status") in ready_preflight_states
                    and isinstance(execution_payload, dict)
                    and isinstance(run_manifest_digest, str)
                    and len(run_manifest_digest) == 64
                    and all(character in "0123456789abcdef" for character in run_manifest_digest)
                )
                if completed.returncode == 0 and valid_runner_result:
                    registration = runner_payload.get("experiment_registration")
                    result_registration = (
                        "VERIFIED_RECEIPT_RETURNED"
                        if isinstance(registration, dict) and bool(registration)
                        else "NOT_REGISTERED_BY_CURRENT_TASK_ADAPTER"
                    )
                    task["execution"] = {
                        "status": "COMPLETED",
                        "exit_code": 0,
                        "preflight_status": runner_payload["preflight_status"],
                        "result_registration": result_registration,
                        "result_summary": _safe_summary(runner_payload),
                    }
                else:
                    reason_code = "TRAINING_RUNNER_FAILED"
                    if completed.returncode == 0:
                        reason_code = (
                            "TRAINING_RUNNER_PREFLIGHT_NOT_READY"
                            if isinstance(runner_payload, dict)
                            and runner_payload.get("preflight_status") not in ready_preflight_states
                            else "TRAINING_RUNNER_OUTPUT_INVALID"
                        )
                    task["execution"] = {
                        "status": "FAILED",
                        "exit_code": completed.returncode,
                        "reason_code": reason_code,
                    }
            except subprocess.TimeoutExpired:
                task["execution"] = {"status": "FAILED", "reason_code": "TRAINING_RUNNER_TIMEOUT"}
            except OSError:
                task["execution"] = {"status": "FAILED", "reason_code": "TRAINING_RUNNER_UNAVAILABLE"}
            if task["execution"]["status"] == "FAILED" and not continue_on_failure:
                break
        if not continue_on_failure and any(
            item.get("execution", {}).get("status") == "FAILED"
            for item in dataset["tasks"]
        ):
            break

    all_tasks = [task for dataset in plan["datasets"] for task in dataset["tasks"]]
    completed_count = sum(task.get("execution", {}).get("status") == "COMPLETED" for task in all_tasks)
    registered_count = sum(
        task.get("execution", {}).get("result_registration") == "VERIFIED_RECEIPT_RETURNED"
        for task in all_tasks
    )
    failed_count = sum(task.get("execution", {}).get("status") == "FAILED" for task in all_tasks)
    dispatched_count = sum(task.get("execution", {}).get("status") in {"COMPLETED", "FAILED"} for task in all_tasks)
    plan["execution_summary"] = {
        "datasets_considered": len(plan["datasets"]),
        "task_dataset_pairs_considered": len(all_tasks),
        "tasks_dispatched": dispatched_count,
        "tasks_completed": completed_count,
        "task_result_receipts_returned": registered_count,
        "tasks_completed_without_registry_receipt": completed_count - registered_count,
        "tasks_failed": failed_count,
        "tasks_not_dispatched": len(all_tasks) - dispatched_count,
        "execution_order": "One process at a time; dataset order follows the canonical catalog; task order follows the compatibility registry.",
    }
    if failed_count:
        plan["campaign_status"] = "COMPLETED_WITH_TRAINING_FAILURES"
        exit_code = 1
    elif completed_count:
        plan["campaign_status"] = "COMPLETED_WITH_GATED_TASKS"
        exit_code = 0
    else:
        plan["campaign_status"] = "NO_ELIGIBLE_TASKS_DISPATCHED"
        exit_code = 2
    encoded = json.dumps(plan, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name("." + output_path.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        raise DatasetCampaignError("CAMPAIGN_REPORT_TEMPORARY_EXISTS")
    try:
        temporary.write_text(encoded, encoding="utf-8", newline="\n")
        os.replace(temporary, output_path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise DatasetCampaignError("CAMPAIGN_REPORT_WRITE_FAILED") from exc
    plan["report_path_written"] = True
    return plan, exit_code


def plan_dataset_campaign(
    *,
    campaign_path: str | Path,
    repository_root: str | Path,
    allow_exploratory: bool = False,
) -> dict[str, Any]:
    plan = build_dataset_campaign_plan(
        campaign_path=campaign_path,
        repository_root=repository_root,
        allow_exploratory=allow_exploratory,
    )
    tasks = [task for dataset in plan["datasets"] for task in dataset["tasks"]]
    plan["plan_summary"] = {
        "datasets_considered": len(plan["datasets"]),
        "task_dataset_pairs_considered": len(tasks),
        "ready_pairs": sum(task["disposition"] == "READY_FOR_EXECUTION" for task in tasks),
        "exploratory_pairs": sum(task["exploratory"] for task in tasks),
        "blocked_or_pending_pairs": sum(task["disposition"] != "READY_FOR_EXECUTION" for task in tasks),
        "runtime_configured_pairs": sum(task["runtime_configuration_status"] == "CONFIGURED" for task in tasks),
    }
    return plan
