"""Bind task-specific training outputs to the verified Experiment Registry result contract.

The endpoint-to-metric map is read only from the hash-bound experiment configuration.
This module never invents an endpoint, infers a reference standard or changes a metric.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tempfile
from typing import Any, Mapping

from oncoprecision.experiments.bundle import resolve_bundle_component_path
from oncoprecision.experiments.execution import sha256_file
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
)

ADAPTER_SCHEMA_VERSION = "1.0"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ADAPTER_FIELDS = {
    "schema_version",
    "finished_utc_path",
    "limitations_path",
    "provenance_bindings",
    "runtime_bindings",
    "random_seed_bindings",
    "configuration_bindings",
    "endpoint_bindings",
    "artifact_manifest_path",
    "artifact_roles",
    "auxiliary_artifacts",
    "limitations",
}
_PROVENANCE_BINDINGS = {
    "protocol_sha256",
    "dataset_manifest_sha256",
    "split_manifest_sha256",
    "code_commit_sha",
    "code_tree_sha",
}
_ENDPOINT_BINDING_FIELDS = {
    "endpoint_id",
    "protocol_statement",
    "metric_path",
    "sample_size_path",
    "unit",
    "method",
    "uncertainty",
    "not_evaluable_limitations",
}


class TrainingResultAdapterError(ValueError):
    """Raised when a training run cannot bind to a preregistered experiment."""


def _strict_json(path: Path, reason: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise TrainingResultAdapterError(reason)
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                TrainingResultAdapterError("TRAINING_RESULT_JSON_NONFINITE")
            ),
        )
    except TrainingResultAdapterError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TrainingResultAdapterError(reason) from exc
    if not isinstance(value, dict):
        raise TrainingResultAdapterError(reason)
    return value


def _safe_relative(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise TrainingResultAdapterError("TRAINING_RESULT_PATH_INVALID")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    parts = value.split("/")
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not posix.parts
        or tuple(parts) != posix.parts
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_PATH_INVALID")
    return posix


def _resolve_run_file(run_root: Path, relative: Any) -> Path:
    path = _safe_relative(relative)
    current = run_root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_SYMLINK")
    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(run_root)
    except (OSError, ValueError) as exc:
        raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_PATH_INVALID") from exc
    if not resolved.is_file():
        raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_NOT_FILE")
    return resolved


def _path_value(value: Any, path: Any, *, label: str) -> Any:
    if (
        not isinstance(path, list)
        or not path
        or any(not isinstance(part, str) or not part for part in path)
    ):
        raise TrainingResultAdapterError(f"{label}_PATH_INVALID")
    current = value
    for part in path:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _validate_path_binding(path: Any, label: str) -> None:
    if (
        not isinstance(path, list)
        or not path
        or any(not isinstance(part, str) or not part for part in path)
    ):
        raise TrainingResultAdapterError(f"{label}_PATH_INVALID")


def _aware_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        from datetime import datetime

        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _load_adapter_configuration(
    *,
    bundle_path: Path,
    repository_root: Path,
    manifest: ExperimentManifest,
) -> tuple[dict[str, Any], dict[str, Any]]:
    config_path = resolve_bundle_component_path(
        bundle_path,
        repository_root,
        "config_path",
    )
    if sha256_file(config_path) != manifest.payload["config_sha256"]:
        raise TrainingResultAdapterError("TRAINING_RESULT_CONFIG_HASH_MISMATCH")
    config = _strict_json(config_path, "TRAINING_RESULT_CONFIG_INVALID")
    if (
        config.get("schema_version") != "1.0"
        or set(config) != {"schema_version", "random_seeds", "parameters"}
        or config.get("random_seeds") != manifest.payload["random_seeds"]
        or not isinstance(config.get("parameters"), dict)
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_CONFIG_SCHEMA_INVALID")
    adapter = config["parameters"].get("training_result_adapter")
    if not isinstance(adapter, dict) or set(adapter) != _ADAPTER_FIELDS:
        raise TrainingResultAdapterError("TRAINING_RESULT_ADAPTER_NOT_PREREGISTERED")
    if adapter.get("schema_version") != ADAPTER_SCHEMA_VERSION:
        raise TrainingResultAdapterError("TRAINING_RESULT_ADAPTER_SCHEMA_UNSUPPORTED")
    if (
        not isinstance(adapter.get("provenance_bindings"), dict)
        or set(adapter["provenance_bindings"]) != _PROVENANCE_BINDINGS
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_PROVENANCE_BINDINGS_INVALID")
    for key, path in adapter["provenance_bindings"].items():
        _validate_path_binding(path, f"PROVENANCE_{key.upper()}")
    if (
        not isinstance(adapter.get("runtime_bindings"), dict)
        or set(adapter["runtime_bindings"]) != set(manifest.payload["environment"])
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_RUNTIME_BINDINGS_INVALID")
    for key, path in adapter["runtime_bindings"].items():
        _validate_path_binding(path, f"RUNTIME_{key.upper()}")
    if (
        not isinstance(adapter.get("random_seed_bindings"), dict)
        or set(adapter["random_seed_bindings"]) != set(manifest.payload["random_seeds"])
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_SEED_BINDINGS_INVALID")
    for key, path in adapter["random_seed_bindings"].items():
        _validate_path_binding(path, f"SEED_{key.upper()}")
    if not isinstance(adapter.get("configuration_bindings"), list) or not adapter["configuration_bindings"]:
        raise TrainingResultAdapterError("TRAINING_RESULT_CONFIGURATION_BINDINGS_INVALID")
    for item in adapter["configuration_bindings"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"config_path", "run_manifest_path"}
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_CONFIGURATION_BINDINGS_INVALID")
        _validate_path_binding(item["config_path"], "CONFIGURATION_BINDING_CONFIG")
        _validate_path_binding(item["run_manifest_path"], "CONFIGURATION_BINDING_RUN")
    endpoint_bindings = adapter.get("endpoint_bindings")
    if not isinstance(endpoint_bindings, list) or not endpoint_bindings:
        raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_BINDINGS_INVALID")
    endpoint_ids: list[str] = []
    for item in endpoint_bindings:
        if (
            not isinstance(item, dict)
            or set(item) != _ENDPOINT_BINDING_FIELDS
            or not isinstance(item.get("endpoint_id"), str)
            or not _SLUG_RE.fullmatch(item["endpoint_id"])
            or not isinstance(item.get("protocol_statement"), str)
            or not item["protocol_statement"].strip()
            or not isinstance(item.get("unit"), str)
            or not item["unit"].strip()
            or not isinstance(item.get("method"), str)
            or not item["method"].strip()
            or not isinstance(item.get("not_evaluable_limitations"), list)
            or any(
                not isinstance(value, str) or not value.strip()
                for value in item["not_evaluable_limitations"]
            )
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_BINDINGS_INVALID")
        if item["endpoint_id"] in endpoint_ids:
            raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_BINDINGS_DUPLICATE")
        endpoint_ids.append(item["endpoint_id"])
        _validate_path_binding(item["metric_path"], "ENDPOINT_METRIC")
        _validate_path_binding(item["sample_size_path"], "ENDPOINT_SAMPLE_SIZE")
        uncertainty = item["uncertainty"]
        if uncertainty is not None:
            if (
                not isinstance(uncertainty, dict)
                or set(uncertainty) != {
                    "method",
                    "lower_path",
                    "upper_path",
                    "confidence_level",
                }
                or not isinstance(uncertainty.get("method"), str)
                or not uncertainty["method"].strip()
                or not isinstance(uncertainty.get("confidence_level"), (int, float))
                or isinstance(uncertainty.get("confidence_level"), bool)
                or not math.isfinite(float(uncertainty["confidence_level"]))
                or not 0 < uncertainty["confidence_level"] < 1
            ):
                raise TrainingResultAdapterError("TRAINING_RESULT_UNCERTAINTY_BINDING_INVALID")
            _validate_path_binding(uncertainty["lower_path"], "ENDPOINT_UNCERTAINTY_LOWER")
            _validate_path_binding(uncertainty["upper_path"], "ENDPOINT_UNCERTAINTY_UPPER")
    if set(endpoint_ids) != set(manifest.payload["endpoint_ids"]):
        raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_INVENTORY_MISMATCH")
    for key in ("finished_utc_path", "limitations_path", "artifact_manifest_path"):
        _validate_path_binding(adapter.get(key), key.upper())
    roles = adapter.get("artifact_roles")
    if (
        not isinstance(roles, dict)
        or any(
            not isinstance(path, str)
            or not _safe_relative(path)
            or not isinstance(role, str)
            or not _SLUG_RE.fullmatch(role)
            for path, role in roles.items()
        )
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_ROLES_INVALID")
    auxiliary = adapter.get("auxiliary_artifacts")
    if not isinstance(auxiliary, list):
        raise TrainingResultAdapterError("TRAINING_RESULT_AUXILIARY_ARTIFACTS_INVALID")
    for item in auxiliary:
        if (
            not isinstance(item, dict)
            or set(item) != {"artifact_id", "role", "path", "media_type"}
            or not isinstance(item.get("artifact_id"), str)
            or not _SLUG_RE.fullmatch(item["artifact_id"])
            or not isinstance(item.get("role"), str)
            or not _SLUG_RE.fullmatch(item["role"])
            or not isinstance(item.get("media_type"), str)
            or "/" not in item["media_type"]
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_AUXILIARY_ARTIFACTS_INVALID")
        _safe_relative(item["path"])
    limitations = adapter.get("limitations")
    if (
        not isinstance(limitations, list)
        or not limitations
        or any(not isinstance(value, str) or not value.strip() for value in limitations)
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_ADAPTER_LIMITATIONS_REQUIRED")
    return config, adapter


def _artifact_media_type(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    return {
        ".json": "application/json",
        ".csv": "text/csv",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(suffix, "application/octet-stream")


def _build_artifact_inventory(
    *,
    run_root: Path,
    run_manifest_relative: str,
    run_manifest: Mapping[str, Any],
    adapter: Mapping[str, Any],
) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_ids: set[str] = set()

    def add(
        artifact_id: str,
        role: str,
        relative_path: str,
        media_type: str | None = None,
        expected_sha256: str | None = None,
        expected_size: int | None = None,
    ) -> None:
        if not _SLUG_RE.fullmatch(artifact_id) or artifact_id in seen_ids:
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_ID_DUPLICATE_OR_INVALID")
        if relative_path in seen_paths:
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_PATH_DUPLICATE")
        path = _resolve_run_file(run_root, relative_path)
        actual_hash = sha256_file(path)
        actual_size = path.stat().st_size
        if expected_sha256 is not None and actual_hash != expected_sha256:
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_HASH_MISMATCH")
        if expected_size is not None and actual_size != expected_size:
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_SIZE_MISMATCH")
        artifacts.append({
            "artifact_id": artifact_id,
            "role": role,
            "path": relative_path,
            "media_type": media_type or _artifact_media_type(relative_path),
            "sha256": actual_hash,
            "byte_size": actual_size,
        })
        seen_ids.add(artifact_id)
        seen_paths.add(relative_path)

    run_manifest_path = _safe_relative(run_manifest_relative).as_posix()
    run_manifest_id = PurePosixPath(run_manifest_path).stem.lower().replace("_", "-")
    add(
        f"{run_manifest_id[:56]}-manifest",
        "training-run-manifest",
        run_manifest_path,
        "application/json",
    )

    artifact_items = _path_value(
        run_manifest,
        adapter["artifact_manifest_path"],
        label="ARTIFACT_MANIFEST",
    )
    if not isinstance(artifact_items, list):
        raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_MANIFEST_INVALID")
    for item in artifact_items:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("path"), str)
            or not isinstance(item.get("sha256"), str)
            or not _SHA256_RE.fullmatch(item["sha256"])
            or not isinstance(item.get("byte_size"), int)
            or isinstance(item.get("byte_size"), bool)
            or item["byte_size"] < 0
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_ARTIFACT_MANIFEST_INVALID")
        relative = _safe_relative(item["path"]).as_posix()
        path_id = PurePosixPath(relative).stem.lower().replace("_", "-")
        role = adapter["artifact_roles"].get(relative, "training-output")
        add(
            f"{path_id[:64]}",
            role,
            relative,
            expected_sha256=item["sha256"],
            expected_size=item["byte_size"],
        )

    for item in adapter["auxiliary_artifacts"]:
        add(
            item["artifact_id"],
            item["role"],
            item["path"],
            item["media_type"],
        )
    return artifacts


def build_training_result_report(
    *,
    run_context: Mapping[str, Any],
    bundle_path: str | Path,
    repository_root: str | Path,
    run_root: str | Path,
    run_manifest_path: str = "run_manifest.json",
    report_path: str = "result-report.json",
) -> Path:
    """Build a standard result-report 1.0 using only preregistered endpoint bindings."""
    manifest = ExperimentManifest.from_dict(dict(run_context["manifest"]))
    repository = Path(repository_root).expanduser().resolve(strict=True)
    bundle_file = Path(bundle_path).expanduser()
    if bundle_file.is_absolute():
        try:
            bundle_file = bundle_file.relative_to(repository)
        except ValueError as exc:
            raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_OUTSIDE_REPOSITORY") from exc
    run = Path(run_root).expanduser().resolve(strict=True)
    if not run.is_dir():
        raise TrainingResultAdapterError("TRAINING_RESULT_RUN_ROOT_INVALID")
    run_manifest_relative = _safe_relative(run_manifest_path).as_posix()
    run_manifest_file = _resolve_run_file(run, run_manifest_relative)
    run_manifest = _strict_json(run_manifest_file, "TRAINING_RESULT_RUN_MANIFEST_INVALID")
    declared_run_hash = run_manifest.get("run_manifest_sha256")
    if declared_run_hash is not None:
        payload = {
            key: value for key, value in run_manifest.items()
            if key != "run_manifest_sha256"
        }
        if declared_run_hash != hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest():
            raise TrainingResultAdapterError("TRAINING_RESULT_RUN_MANIFEST_SELF_HASH_MISMATCH")
    run_status = run_manifest.get("status")
    if not isinstance(run_status, str) or "COMPLETE" not in run_status.upper():
        raise TrainingResultAdapterError("TRAINING_RESULT_RUN_NOT_COMPLETE")

    bundle_candidate = repository / bundle_file
    if bundle_candidate.is_symlink() or any(
        parent.is_symlink() for parent in bundle_candidate.parents
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_PATH_SYMLINK")
    try:
        resolved_bundle = bundle_candidate.resolve(strict=True)
        resolved_bundle.relative_to(repository)
    except (OSError, ValueError) as exc:
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_PATH_INVALID") from exc
    bundle_receipt = dict(run_context["bundle_receipt"])
    start_receipt = dict(run_context["start_receipt"])
    if (
        sha256_file(resolved_bundle) != bundle_receipt.get("bundle_sha256")
        or bundle_receipt.get("manifest_sha256") != manifest.sha256
        or start_receipt.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
        or start_receipt.get("manifest_sha256") != manifest.sha256
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_RECEIPT_HASH_MISMATCH")
    config, adapter = _load_adapter_configuration(
        bundle_path=bundle_file,
        repository_root=repository,
        manifest=manifest,
    )
    endpoint_contract_path = resolve_bundle_component_path(
        bundle_file,
        repository,
        "endpoint_contract_path",
    )
    endpoint_contract = _strict_json(
        endpoint_contract_path,
        "TRAINING_RESULT_ENDPOINT_CONTRACT_INVALID",
    )
    contract_endpoints = {
        item["endpoint_id"]: item
        for item in endpoint_contract.get("endpoints", [])
        if isinstance(item, dict) and isinstance(item.get("endpoint_id"), str)
    }
    if set(contract_endpoints) != set(manifest.payload["endpoint_ids"]):
        raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_CONTRACT_MISMATCH")

    for expected_key, run_path in adapter["provenance_bindings"].items():
        observed = _path_value(run_manifest, run_path, label=f"PROVENANCE_{expected_key.upper()}")
        expected = manifest.payload[expected_key]
        if observed != expected:
            raise TrainingResultAdapterError(f"TRAINING_RESULT_PROVENANCE_MISMATCH:{expected_key}")

    for expected_key, run_path in adapter["runtime_bindings"].items():
        observed = _path_value(run_manifest, run_path, label=f"RUNTIME_{expected_key.upper()}")
        if observed != manifest.payload["environment"][expected_key]:
            raise TrainingResultAdapterError(f"TRAINING_RESULT_RUNTIME_MISMATCH:{expected_key}")

    for seed_name, run_path in adapter["random_seed_bindings"].items():
        observed = _path_value(run_manifest, run_path, label=f"SEED_{seed_name.upper()}")
        if observed != manifest.payload["random_seeds"][seed_name]:
            raise TrainingResultAdapterError(f"TRAINING_RESULT_SEED_MISMATCH:{seed_name}")

    for binding in adapter["configuration_bindings"]:
        expected = _path_value(config, binding["config_path"], label="CONFIGURATION_BINDING")
        observed = _path_value(run_manifest, binding["run_manifest_path"], label="RUN_CONFIGURATION_BINDING")
        if expected is None or observed != expected:
            raise TrainingResultAdapterError("TRAINING_RESULT_EXECUTED_CONFIGURATION_MISMATCH")

    endpoint_results: list[dict[str, Any]] = []
    for binding in adapter["endpoint_bindings"]:
        endpoint_id = binding["endpoint_id"]
        contract_item = contract_endpoints.get(endpoint_id)
        if (
            contract_item is None
            or contract_item.get("protocol_statement") != binding["protocol_statement"]
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_STATEMENT_MISMATCH")
        value = _path_value(
            run_manifest,
            binding["metric_path"],
            label=f"ENDPOINT_{endpoint_id.upper()}_VALUE",
        )
        sample_size = _path_value(
            run_manifest,
            binding["sample_size_path"],
            label=f"ENDPOINT_{endpoint_id.upper()}_SAMPLE_SIZE",
        )
        if value is None:
            limitations = binding["not_evaluable_limitations"]
            if endpoint_id == manifest.payload["primary_endpoint_id"]:
                raise TrainingResultAdapterError("TRAINING_RESULT_PRIMARY_ENDPOINT_NOT_ESTIMATED")
            endpoint_results.append({
                "endpoint_id": endpoint_id,
                "status": "NOT_EVALUABLE",
                "value": None,
                "unit": binding["unit"],
                "sample_size": 0,
                "method": binding["method"],
                "reference_standard_id": manifest.payload["reference_standard_id"],
                "uncertainty": None,
                "limitations": limitations or ["The preregistered endpoint value was not emitted by the run."],
            })
            continue
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or not isinstance(sample_size, int)
            or isinstance(sample_size, bool)
            or sample_size < 1
        ):
            raise TrainingResultAdapterError("TRAINING_RESULT_ENDPOINT_VALUE_OR_SAMPLE_SIZE_INVALID")
        uncertainty_binding = binding["uncertainty"]
        uncertainty = None
        if uncertainty_binding is not None:
            lower = _path_value(run_manifest, uncertainty_binding["lower_path"], label="UNCERTAINTY_LOWER")
            upper = _path_value(run_manifest, uncertainty_binding["upper_path"], label="UNCERTAINTY_UPPER")
            if (
                not isinstance(lower, (int, float))
                or isinstance(lower, bool)
                or not math.isfinite(float(lower))
                or not isinstance(upper, (int, float))
                or isinstance(upper, bool)
                or not math.isfinite(float(upper))
                or lower > value
                or value > upper
            ):
                raise TrainingResultAdapterError("TRAINING_RESULT_UNCERTAINTY_VALUE_INVALID")
            uncertainty = {
                "method": uncertainty_binding["method"],
                "lower": float(lower),
                "upper": float(upper),
                "confidence_level": float(uncertainty_binding["confidence_level"]),
            }
        endpoint_results.append({
            "endpoint_id": endpoint_id,
            "status": "ESTIMATED",
            "value": float(value),
            "unit": binding["unit"],
            "sample_size": sample_size,
            "method": binding["method"],
            "reference_standard_id": manifest.payload["reference_standard_id"],
            "uncertainty": uncertainty,
            "limitations": [],
        })

    run_limitations = _path_value(
        run_manifest,
        adapter["limitations_path"],
        label="RUN_LIMITATIONS",
    )
    if (
        not isinstance(run_limitations, list)
        or any(not isinstance(value, str) or not value.strip() for value in run_limitations)
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_RUN_LIMITATIONS_INVALID")
    limitations = list(dict.fromkeys([*run_limitations, *adapter["limitations"]]))
    finished_utc = _path_value(
        run_manifest,
        adapter["finished_utc_path"],
        label="RUN_FINISHED_UTC",
    )
    if not _aware_timestamp(finished_utc):
        raise TrainingResultAdapterError("TRAINING_RESULT_FINISH_TIME_INVALID")
    if not _aware_timestamp(start_receipt.get("started_utc")):
        raise TrainingResultAdapterError("TRAINING_RESULT_START_RECEIPT_INVALID")
    start_time = datetime.fromisoformat(
        start_receipt["started_utc"].replace("Z", "+00:00")
    )
    finish_time = datetime.fromisoformat(finished_utc.replace("Z", "+00:00"))
    created_value = run_manifest.get("created_utc")
    if created_value is not None:
        if not _aware_timestamp(created_value):
            raise TrainingResultAdapterError("TRAINING_RESULT_RUN_CREATION_TIME_INVALID")
        created_time = datetime.fromisoformat(created_value.replace("Z", "+00:00"))
        if created_time < start_time:
            raise TrainingResultAdapterError("TRAINING_RESULT_RUN_PREDATES_REGISTRY_START")
    if finish_time < start_time:
        raise TrainingResultAdapterError("TRAINING_RESULT_FINISH_PREDATES_REGISTRY_START")

    artifacts = _build_artifact_inventory(
        run_root=run,
        run_manifest_relative=run_manifest_relative,
        run_manifest=run_manifest,
        adapter=adapter,
    )
    report = {
        "schema_version": "1.0",
        "experiment_id": manifest.experiment_id,
        "run_id": start_receipt["run_id"],
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": bundle_receipt["bundle_sha256"],
        "execution_context_sha256": start_receipt["execution_context_sha256"],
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
        "started_utc": start_receipt["started_utc"],
        "finished_utc": finished_utc,
        "result_status": (
            "COMPLETE_WITH_LIMITATIONS"
            if limitations or any(item["status"] == "NOT_EVALUABLE" for item in endpoint_results)
            else "COMPLETE"
        ),
        "endpoint_results": endpoint_results,
        "artifacts": artifacts,
        "limitations": limitations,
    }
    for optional_key in (
        "input_snapshot_sha256",
        "executor_id",
        "executor_key_id",
        "trust_store_sha256",
    ):
        if optional_key in start_receipt:
            report[optional_key] = start_receipt[optional_key]
    try:
        report_target = Path(report_path)
        if report_target.is_absolute():
            report_target = report_target.relative_to(run)
        target_relative = _safe_relative(report_target.as_posix())
        target = run.joinpath(*target_relative.parts)
        if target.exists() or target.is_symlink():
            raise TrainingResultAdapterError("TRAINING_RESULT_REPORT_ALREADY_EXISTS")
        if any(parent.is_symlink() for parent in target.parents):
            raise TrainingResultAdapterError("TRAINING_RESULT_REPORT_PATH_SYMLINK")
    except ValueError as exc:
        raise TrainingResultAdapterError("TRAINING_RESULT_REPORT_PATH_INVALID") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


def validate_training_result_preflight(
    *,
    registry: ExperimentRegistry,
    experiment_id: str,
    bundle_path: str | Path,
    repository_root: str | Path,
    expected_provenance: Mapping[str, str],
    expected_runtime: Mapping[str, str],
    expected_random_seeds: Mapping[str, int],
    expected_configuration: Mapping[str, Any],
    expected_identity: Mapping[str, str],
) -> dict[str, Any]:
    """Fail-closed preflight for recording a future task-training result.

    Confirms that a verified active registry run, immutable bundle, frozen
    endpoint adapter, runtime, seeds, code and task configuration are the
    exact values about to be used by a training runner.
    """
    context = registry.get_active_run_context(experiment_id)
    manifest = ExperimentManifest.from_dict(dict(context["manifest"]))
    repository = Path(repository_root).expanduser().resolve(strict=True)
    bundle = Path(bundle_path).expanduser()
    if bundle.is_absolute():
        try:
            bundle = bundle.relative_to(repository)
        except ValueError as exc:
            raise TrainingResultAdapterError(
                "TRAINING_RESULT_BUNDLE_OUTSIDE_REPOSITORY"
            ) from exc
    candidate = repository / bundle
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_PATH_SYMLINK")
    try:
        resolved_bundle = candidate.resolve(strict=True)
        resolved_bundle.relative_to(repository)
    except (OSError, ValueError) as exc:
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_PATH_INVALID") from exc
    receipt = context["bundle_receipt"]
    if (
        sha256_file(resolved_bundle) != receipt.get("bundle_sha256")
        or receipt.get("manifest_sha256") != manifest.sha256
        or context["start_receipt"].get("bundle_sha256") != receipt.get("bundle_sha256")
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_BUNDLE_RECEIPT_HASH_MISMATCH")

    config, adapter = _load_adapter_configuration(
        bundle_path=bundle,
        repository_root=repository,
        manifest=manifest,
    )
    if (
        not isinstance(expected_provenance, Mapping)
        or set(expected_provenance) != _PROVENANCE_BINDINGS
        or any(
            not isinstance(value, str)
            or not (
                re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value)
                if key in {"code_commit_sha", "code_tree_sha"}
                else _SHA256_RE.fullmatch(value)
            )
            for key, value in expected_provenance.items()
        )
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_PROVENANCE_INVALID")
    for key, expected in expected_provenance.items():
        if manifest.payload.get(key) != expected:
            raise TrainingResultAdapterError(
                f"TRAINING_RESULT_PREFLIGHT_PROVENANCE_MISMATCH:{key}"
            )
        if adapter["provenance_bindings"].get(key) != [key]:
            raise TrainingResultAdapterError(
                f"TRAINING_RESULT_PREFLIGHT_PROVENANCE_BINDING_MISMATCH:{key}"
            )

    environment = manifest.payload["environment"]
    if dict(expected_runtime) != environment:
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_RUNTIME_MISMATCH")
    expected_runtime_bindings = {
        key: ["runtime", key] for key in environment
    }
    if adapter["runtime_bindings"] != expected_runtime_bindings:
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_RUNTIME_BINDINGS_MISMATCH")

    seeds = manifest.payload["random_seeds"]
    if dict(expected_random_seeds) != seeds or config.get("random_seeds") != seeds:
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_RANDOM_SEEDS_MISMATCH")
    expected_seed_bindings = {
        key: ["random_seeds", key] for key in seeds
    }
    if adapter["random_seed_bindings"] != expected_seed_bindings:
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_SEED_BINDINGS_MISMATCH")

    parameters = config.get("parameters")
    if not isinstance(parameters, dict):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_PARAMETERS_INVALID")
    if set(expected_configuration) != set(parameters).intersection(expected_configuration):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_CONFIGURATION_INVALID")
    if any(parameters.get(key) != value for key, value in expected_configuration.items()):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_CONFIGURATION_MISMATCH")
    expected_config_bindings = {
        (
            tuple(item["config_path"]),
            tuple(item["run_manifest_path"]),
        )
        for item in adapter["configuration_bindings"]
    }
    required_config_bindings = {
        (("parameters", key), (key,))
        for key in expected_configuration
    }
    if not required_config_bindings <= expected_config_bindings:
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_CONFIGURATION_BINDINGS_MISMATCH")

    if (
        not isinstance(expected_identity, Mapping)
        or not expected_identity
        or any(
            not isinstance(key, str)
            or not isinstance(value, str)
            or manifest.payload.get(key) != value
            for key, value in expected_identity.items()
        )
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_IDENTITY_MISMATCH")

    endpoint_contract_path = resolve_bundle_component_path(
        bundle,
        repository,
        "endpoint_contract_path",
    )
    endpoint_contract = _strict_json(
        endpoint_contract_path,
        "TRAINING_RESULT_ENDPOINT_CONTRACT_INVALID",
    )
    contract_endpoints = {
        item["endpoint_id"]: item
        for item in endpoint_contract.get("endpoints", [])
        if isinstance(item, dict) and isinstance(item.get("endpoint_id"), str)
    }
    endpoint_ids = [item["endpoint_id"] for item in adapter["endpoint_bindings"]]
    if (
        set(endpoint_ids) != set(manifest.payload["endpoint_ids"])
        or set(contract_endpoints) != set(endpoint_ids)
        or any(
            contract_endpoints[key].get("protocol_statement")
            != next(item for item in adapter["endpoint_bindings"] if item["endpoint_id"] == key)["protocol_statement"]
            for key in endpoint_ids
        )
    ):
        raise TrainingResultAdapterError("TRAINING_RESULT_PREFLIGHT_ENDPOINT_CONTRACT_MISMATCH")

    return {
        "status": "PREFLIGHT_PASS",
        "experiment_id": experiment_id,
        "run_id": context["start_receipt"]["run_id"],
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": receipt["bundle_sha256"],
        "endpoint_ids": endpoint_ids,
        "endpoint_count": len(endpoint_ids),
        "random_seed_names": sorted(seeds),
        "configuration_binding_count": len(adapter["configuration_bindings"]),
        "limitations": [
            "Preflight validates registry bindings, not scientific validity or dataset rights beyond the registered bundle.",
            "Result recording remains conditional on the completed run matching every frozen endpoint and artifact binding.",
        ],
    }


def record_training_result(
    *,
    registry: ExperimentRegistry,
    experiment_id: str,
    bundle_path: str | Path,
    repository_root: str | Path,
    run_root: str | Path,
    run_manifest_path: str = "run_manifest.json",
    report_path: str = "result-report.json",
    trust_store_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build, register and re-verify one completed pathway-training result."""
    context = registry.get_active_run_context(experiment_id)
    report_file = build_training_result_report(
        run_context=context,
        bundle_path=bundle_path,
        repository_root=repository_root,
        run_root=run_root,
        run_manifest_path=run_manifest_path,
        report_path=report_path,
    )
    receipt = registry.record_verified_results(
        experiment_id,
        report_path=report_file,
        run_root=run_root,
        trust_store_path=trust_store_path,
    )
    evidence = registry.verify_result_evidence(
        experiment_id,
        report_path=report_file,
        run_root=run_root,
        trust_store_path=trust_store_path,
    )
    if evidence.get("status") != "PASS":
        raise TrainingResultAdapterError("TRAINING_RESULT_EVIDENCE_REVERIFICATION_FAILED")
    return {
        "status": "REGISTERED_AND_VERIFIED",
        "experiment_id": experiment_id,
        "result_receipt": receipt,
        "result_evidence": evidence,
        "result_report_path": report_file.name,
        "limitations": [
            "The Experiment Registry verifies bindings, hashes, schema and declared endpoints.",
            "It does not independently establish scientific validity or clinical performance.",
        ],
    }
