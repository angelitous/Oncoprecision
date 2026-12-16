"""Resolve a research task to one explicit, executable pathway adapter.

Task/dataset compatibility, AIME governance and adapter implementation state
remain separate gates. This module does not dispatch long-running jobs.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping

from oncoprecision.datasets.catalog import DataCatalogError, evaluate_data_eligibility
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.training.compatibility import (
    evaluate_task_dataset_eligibility,
    load_compatibility_registry,
)

ADAPTER_REGISTRY_ID = "ONCOPRECISION-TRAINING-ADAPTER-REGISTRY"
ADAPTER_REGISTRY_VERSION = "1.0"
ADAPTER_STATES = {
    "IMPLEMENTED_RESEARCH_BASELINE",
    "IMPLEMENTED_EXPLORATORY",
    "CANDIDATE_ONLY",
    "PARTIAL",
    "BLOCKED",
    "NOT_IMPLEMENTED",
    "EXISTING_SEPARATE_WORKFLOW",
}
_EXECUTABLE_STATES = {
    "IMPLEMENTED_RESEARCH_BASELINE",
    "IMPLEMENTED_EXPLORATORY",
    "EXISTING_SEPARATE_WORKFLOW",
}


class TrainingOrchestrationError(ValueError):
    """Raised when the multi-pathway adapter registry or task plan is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TrainingOrchestrationError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_json(path: Path, reason: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                TrainingOrchestrationError("JSON_NONFINITE_VALUE")
            ),
        )
    except TrainingOrchestrationError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TrainingOrchestrationError(reason) from exc
    if not isinstance(value, dict):
        raise TrainingOrchestrationError(reason)
    return value


def _safe_repository_file(value: Any, root: Path) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not posix.parts
        or any(part in {"", ".", ".."} for part in posix.parts)
    ):
        return False
    candidate = root.joinpath(*posix.parts)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError):
        return False
    return resolved.is_file() and not candidate.is_symlink()


def validate_adapter_registry(
    value: Any,
    *,
    task_ids: set[str],
    repository_root: str | Path,
) -> list[str]:
    """Validate exact task coverage and that implemented entrypoints resolve in-repo."""
    if not isinstance(value, dict):
        return ["ADAPTER_REGISTRY_ROOT_NOT_OBJECT"]
    required_root = {
        "schema_version", "registry_id", "intended_use", "policy_version",
        "invariants", "adapters",
    }
    if set(value) != required_root:
        return ["ADAPTER_REGISTRY_ROOT_FIELDS_INVALID"]
    if value.get("schema_version") != ADAPTER_REGISTRY_VERSION:
        return ["ADAPTER_REGISTRY_SCHEMA_UNSUPPORTED"]
    if value.get("registry_id") != ADAPTER_REGISTRY_ID:
        return ["ADAPTER_REGISTRY_ID_INVALID"]
    if value.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        return ["ADAPTER_REGISTRY_INTENDED_USE_INVALID"]
    if not isinstance(value.get("policy_version"), str) or not value["policy_version"]:
        return ["ADAPTER_REGISTRY_POLICY_VERSION_INVALID"]
    invariants = value.get("invariants")
    if (
        not isinstance(invariants, list)
        or not invariants
        or any(not isinstance(item, str) or not item.strip() for item in invariants)
    ):
        return ["ADAPTER_REGISTRY_INVARIANTS_INVALID"]
    adapters = value.get("adapters")
    if not isinstance(adapters, list) or not adapters:
        return ["ADAPTER_REGISTRY_ADAPTERS_INVALID"]

    root = Path(repository_root).resolve(strict=True)
    errors: list[str] = []
    seen: set[str] = set()
    fields = {
        "task_id", "adapter_id", "implementation_state", "entrypoint",
        "required_runtime", "execution_mode", "capabilities", "limitations",
    }
    for index, adapter in enumerate(adapters):
        prefix = f"ADAPTER_{index}"
        if not isinstance(adapter, dict) or set(adapter) != fields:
            errors.append(f"{prefix}_FIELDS_INVALID")
            continue
        task_id = adapter["task_id"]
        if not isinstance(task_id, str) or not task_id or task_id in seen:
            errors.append(f"{prefix}_TASK_ID_INVALID_OR_DUPLICATE")
        else:
            seen.add(task_id)
            if task_id not in task_ids:
                errors.append(f"{prefix}_TASK_NOT_IN_COMPATIBILITY_REGISTRY")
        for field in ("adapter_id", "required_runtime", "execution_mode"):
            if not isinstance(adapter[field], str) or not adapter[field].strip():
                errors.append(f"{prefix}_{field.upper()}_INVALID")
        state = adapter["implementation_state"]
        if not isinstance(state, str) or state not in ADAPTER_STATES:
            errors.append(f"{prefix}_IMPLEMENTATION_STATE_INVALID")
        entrypoint = adapter["entrypoint"]
        if entrypoint is not None and not _safe_repository_file(entrypoint, root):
            errors.append(f"{prefix}_ENTRYPOINT_MISSING_OR_UNSAFE")
        if state in _EXECUTABLE_STATES and entrypoint is None:
            errors.append(f"{prefix}_EXECUTABLE_ENTRYPOINT_REQUIRED")
        for field in ("capabilities", "limitations"):
            items = adapter[field]
            if (
                not isinstance(items, list)
                or any(not isinstance(item, str) or not item.strip() for item in items)
            ):
                errors.append(f"{prefix}_{field.upper()}_INVALID")
        if state in {"NOT_IMPLEMENTED", "BLOCKED"} and adapter["capabilities"]:
            errors.append(f"{prefix}_NON_EXECUTABLE_ADAPTER_CANNOT_DECLARE_CAPABILITIES")

    if seen != task_ids:
        errors.append("ADAPTER_REGISTRY_TASK_COVERAGE_MISMATCH")
    return errors


def load_adapter_registry(
    path: str | Path,
    *,
    compatibility_registry: Mapping[str, Any],
    repository_root: str | Path,
) -> dict[str, Any]:
    """Load and validate the single adapter-state registry for the full MVP task set."""
    source = Path(path).expanduser()
    value = _read_json(source, "ADAPTER_REGISTRY_UNREADABLE_OR_INVALID")
    task_ids = {
        item["task_id"]
        for item in compatibility_registry.get("tasks", [])
        if isinstance(item, dict) and isinstance(item.get("task_id"), str)
    }
    errors = validate_adapter_registry(
        value,
        task_ids=task_ids,
        repository_root=repository_root,
    )
    if errors:
        raise TrainingOrchestrationError(";".join(errors))
    return value


def _load_governance(path: str | Path | None, dataset_id: str) -> tuple[str, str | None]:
    if path is None:
        return "NOT_PROVIDED", None
    payload = _read_json(Path(path).expanduser(), "DATASET_GOVERNANCE_RECORD_INVALID")
    try:
        record = DatasetRecord.from_dict(payload)
    except (TypeError, ValueError):
        return "INVALID", "DATASET_GOVERNANCE_RECORD_INVALID"
    if record.dataset_id != dataset_id:
        return "INVALID", "GOVERNANCE_DATASET_ID_MISMATCH"
    if record.admission_status.value != "ACCEPTED":
        return "REJECTED", "DATASET_GOVERNANCE_NOT_ACCEPTED"
    return "ACCEPTED", None


def build_training_plan(
    *,
    task_id: str,
    dataset_id: str,
    repository_root: str | Path,
    compatibility_registry_path: str | Path | None = None,
    adapter_registry_path: str | Path | None = None,
    dataset_record_path: str | Path | None = None,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine reference compatibility, implementation state and AIME governance."""
    root = Path(repository_root).expanduser().resolve(strict=True)
    compatibility_path = Path(compatibility_registry_path) if compatibility_registry_path else (
        root / "docs" / "research" / "registry" / "task_dataset_compatibility.json"
    )
    compatibility_registry = load_compatibility_registry(compatibility_path)
    adapter_path = Path(adapter_registry_path) if adapter_registry_path else (
        root / "docs" / "research" / "registry" / "training_adapter_registry.json"
    )
    adapter_registry = load_adapter_registry(
        adapter_path,
        compatibility_registry=compatibility_registry,
        repository_root=root,
    )
    compatibility = evaluate_task_dataset_eligibility(
        compatibility_registry,
        task_id=task_id,
        dataset_id=dataset_id,
        evidence=evidence,
    )
    adapter = next(
        (item for item in adapter_registry["adapters"] if item["task_id"] == task_id),
        None,
    )
    if adapter is None:
        raise TrainingOrchestrationError("TASK_ADAPTER_NOT_REGISTERED")

    # PHANTOM_MEASUREMENTS are governed by physical acquisition evidence rather
    # than the DICOM AIME DatasetRecord. Patient-cohort tasks require ACCEPTED AIME.
    task = next(item for item in compatibility_registry["tasks"] if item["task_id"] == task_id)
    if task.get("family") == "PHYSICAL_MEASUREMENT_NOT_ML_TRAINING":
        governance_status, governance_reason = "PHYSICAL_EVIDENCE_GATES_ONLY", None
    else:
        governance_status, governance_reason = _load_governance(
            dataset_record_path,
            dataset_id,
        )

    # Source-adapter readiness is an independent gate from label compatibility,
    # implementation state and AIME governance. This is also enforced here so
    # legacy direct Windows/CLI entrypoints cannot bypass the campaign controller.
    source_eligibility: dict[str, Any] | None = None
    if task.get("family") == "PHYSICAL_MEASUREMENT_NOT_ML_TRAINING":
        source_decision = "NOT_APPLICABLE_PHYSICAL_MEASUREMENT"
    else:
        try:
            source_eligibility = evaluate_data_eligibility(
                task_id=task_id,
                dataset_id=dataset_id,
                evidence=evidence,
                dataset_record_path=dataset_record_path,
                compatibility_registry_path=compatibility_path,
            )
        except DataCatalogError as exc:
            raise TrainingOrchestrationError(
                "DATASET_SOURCE_ELIGIBILITY_INVALID"
            ) from exc
        source_decision = source_eligibility["decision"]

    decision = compatibility["decision"]
    implementation_state = adapter["implementation_state"]
    if decision == "BLOCKED":
        status = "BLOCKED_REFERENCE_INCOMPATIBLE"
    elif source_decision in {
        "BLOCKED_ADAPTER_NOT_TRAINING_READY",
        "BLOCKED_ADAPTER_NOT_AVAILABLE",
    }:
        status = "BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY"
    elif source_decision in {
        "BLOCKED_BY_AIME_GOVERNANCE",
        "BLOCKED_DATASET_RECORD_ID_MISMATCH",
    }:
        status = "BLOCKED_GOVERNANCE"
    elif source_decision == "BLOCKED_DATASET_VERSION_MISMATCH":
        status = "BLOCKED_DATASET_VERSION_MISMATCH"
    elif source_decision == "BLOCKED_NON_ML_DATASET":
        status = "BLOCKED_NON_ML_DATASET"
    elif source_decision == "NEEDS_GOVERNANCE_REVIEW" or governance_status == "NOT_PROVIDED":
        status = "NEEDS_GOVERNANCE_RECORD"
    elif source_decision == "NEEDS_SOURCE_OR_TASK_EVIDENCE" or decision == "NEEDS_EVIDENCE":
        status = "NEEDS_EVIDENCE"
    elif source_decision == "EXPLORATORY_ONLY" and implementation_state == "IMPLEMENTED_EXPLORATORY":
        status = "READY_FOR_EXPLORATORY_EXECUTION"
    elif source_decision == "READY_FOR_TASK_ADAPTER" and implementation_state == "IMPLEMENTED_RESEARCH_BASELINE":
        status = "READY_FOR_EXECUTION"
    elif (
        source_decision == "NOT_APPLICABLE_PHYSICAL_MEASUREMENT"
        and implementation_state == "EXISTING_SEPARATE_WORKFLOW"
        and decision == "READY_FOR_TASK_ADAPTER"
        and governance_status == "PHYSICAL_EVIDENCE_GATES_ONLY"
    ):
        status = "READY_FOR_SEPARATE_PHYSICAL_WORKFLOW"
    elif implementation_state == "CANDIDATE_ONLY":
        status = "CANDIDATE_ONLY_NOT_A_SUPERVISED_ADAPTER"
    elif implementation_state == "PARTIAL":
        status = "PARTIAL_NOT_EXECUTABLE"
    elif implementation_state == "BLOCKED":
        status = "BLOCKED_NO_EXECUTABLE_ADAPTER"
    else:
        status = "BLOCKED_ADAPTER_COMPATIBILITY_MISMATCH"

    ready_states = {
        "READY_FOR_EXECUTION",
        "READY_FOR_EXPLORATORY_EXECUTION",
        "READY_FOR_SEPARATE_PHYSICAL_WORKFLOW",
    }
    return {
        "schema_version": "1.0",
        "task_id": task_id,
        "dataset_id": dataset_id,
        "status": status,
        "can_execute": status in ready_states,
        "compatibility": compatibility,
        "source_eligibility": source_eligibility,
        "source_eligibility_decision": source_decision,
        "governance_status": governance_status,
        "governance_reason_code": governance_reason,
        "adapter": {
            "adapter_id": adapter["adapter_id"],
            "implementation_state": implementation_state,
            "entrypoint": adapter["entrypoint"],
            "required_runtime": adapter["required_runtime"],
            "execution_mode": adapter["execution_mode"],
            "capabilities": list(adapter["capabilities"]),
            "limitations": list(adapter["limitations"]),
        },
        "invariants": [
            "This plan does not grant data-use rights, institutional authorization or credentialed dataset access.",
            "A ready plan establishes code-path availability and declared eligibility; it does not establish scientific validity.",
            "Exploratory FCM memberships are not tissue segmentation, pathology or calibrated probabilities.",
            "No task is routed to another task's model merely because a source dataset is available.",
        ],
    }


def list_training_adapters(
    *,
    compatibility_registry_path: str | Path,
    adapter_registry_path: str | Path,
    repository_root: str | Path,
) -> dict[str, Any]:
    root = Path(repository_root).expanduser().resolve(strict=True)
    compatibility = load_compatibility_registry(compatibility_registry_path)
    adapters = load_adapter_registry(
        adapter_registry_path,
        compatibility_registry=compatibility,
        repository_root=root,
    )
    return {
        "schema_version": "1.0",
        "task_count": len(adapters["adapters"]),
        "adapters": [
            {
                "task_id": item["task_id"],
                "adapter_id": item["adapter_id"],
                "implementation_state": item["implementation_state"],
                "entrypoint": item["entrypoint"],
                "required_runtime": item["required_runtime"],
                "execution_mode": item["execution_mode"],
                "limitations": item["limitations"],
            }
            for item in adapters["adapters"]
        ],
    }
