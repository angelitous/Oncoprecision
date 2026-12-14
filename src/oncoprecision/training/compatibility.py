"""Fail-closed task/dataset compatibility and training eligibility contracts.

This registry prevents a dataset from being used for a task whose annotation
semantics or reference standard it does not contain. It does not grant data-use
rights or replace the authoritative DatasetRecord/AIME governance gate.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

REGISTRY_ID = "ONCOPRECISION-TASK-DATASET-COMPATIBILITY"
REGISTRY_VERSION = "1.0"
POTENTIAL_STATES = {"POTENTIAL_AFTER_AUDIT", "POTENTIAL_AFTER_PHYSICAL_EVIDENCE"}
BLOCKED_PREFIX = "BLOCKED_"


class TrainingCompatibilityError(ValueError):
    """Raised when a task/dataset registry or requested binding is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TrainingCompatibilityError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _as_object(value: Any, error_code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TrainingCompatibilityError(error_code)
    return value


def validate_compatibility_registry(value: Any) -> list[str]:
    """Validate identifiers, cross references and declared decision states."""
    if not isinstance(value, dict):
        return ["REGISTRY_ROOT_NOT_OBJECT"]
    required_root = {
        "schema_version", "registry_id", "policy_version", "intended_use",
        "default_decision", "invariants", "tasks", "datasets", "compatibility",
    }
    if set(value) != required_root:
        return ["REGISTRY_ROOT_FIELDS_INVALID"]
    if value.get("schema_version") != REGISTRY_VERSION:
        return ["REGISTRY_SCHEMA_VERSION_UNSUPPORTED"]
    if value.get("registry_id") != REGISTRY_ID:
        return ["REGISTRY_ID_INVALID"]
    if value.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        return ["REGISTRY_INTENDED_USE_INVALID"]
    if not isinstance(value.get("policy_version"), str) or not value["policy_version"]:
        return ["REGISTRY_POLICY_VERSION_INVALID"]
    if value.get("default_decision") != "BLOCKED_UNTIL_ALL_TASK_AND_DATA_GATES_PASS":
        return ["REGISTRY_DEFAULT_DECISION_MUST_FAIL_CLOSED"]
    if not isinstance(value.get("invariants"), list) or not value["invariants"] or any(
        not isinstance(item, str) or not item.strip() for item in value["invariants"]
    ):
        return ["REGISTRY_INVARIANTS_INVALID"]

    errors: list[str] =
    for field in ("invariants", "tasks", "datasets", "compatibility"):
        if not isinstance(value.get(field), list) or not value[field]:
            errors.append(f"{field.upper()}_MUST_BE_NON_EMPTY_ARRAY")
    if errors:
        return errors

    task_ids: set[str] = set()
    for index, task in enumerate(value["tasks"]):
        if not isinstance(task, dict):
            errors.append(f"TASK_{index}_NOT_OBJECT")
            continue
        task_id = task.get("task_id")
        if not isinstance(task_id, str) or not task_id or task_id in task_ids:
            errors.append(f"TASK_{index}_ID_INVALID_OR_DUPLICATE")
        else:
            task_ids.add(task_id)
        for field in (
            "pathway", "family", "target", "reference_standard",
            "candidate_method", "loss", "split_unit",
        ):
            if not isinstance(task.get(field), str) or not task[field]:
                errors.append(f"TASK_{index}_{field.upper()}_INVALID")
        if not isinstance(task.get("metrics"), list) or not task["metrics"]:
            errors.append(f"TASK_{index}_METRICS_INVALID")

    dataset_ids: set[str] = set()
    for index, dataset in enumerate(value["datasets"]):
        if not isinstance(dataset, dict):
            errors.append(f"DATASET_{index}_NOT_OBJECT")
            continue
        dataset_id = dataset.get("dataset_id")
        if not isinstance(dataset_id, str) or not dataset_id or dataset_id in dataset_ids:
            errors.append(f"DATASET_{index}_ID_INVALID_OR_DUPLICATE")
        else:
            dataset_ids.add(dataset_id)
        for field in ("name", "source", "domain", "access_state"):
            if not isinstance(dataset.get(field), str) or not dataset[field]:
                errors.append(f"DATASET_{index}_{field.upper()}_INVALID")
        for field in ("candidate_tasks", "not_a_reference_for", "known_constraints"):
            if not isinstance(dataset.get(field), list):
                errors.append(f"DATASET_{index}_{field.upper()}_INVALID")
        if isinstance(dataset.get("candidate_tasks"), list):
            if any(not isinstance(item, str) for item in dataset["candidate_tasks"]):
                errors.append(f"DATASET_{index}_CANDIDATE_TASK_ID_INVALID")
            else:
                unknown = set(dataset["candidate_tasks"]) - task_ids
                if unknown:
                    errors.append(f"DATASET_{index}_UNKNOWN_CANDIDATE_TASK")

    pairs: set[tuple[str, str]] = set()
    allowed_states = POTENTIAL_STATES | {
        "EXPLORATORY_ONLY",
        "BLOCKED_NO_PIXEL_TISSUE_MASKS",
        "BLOCKED_NO_WHOLE_BREAST_MASKS",
        "BLOCKED_SPATIAL_REFERENCE_NOT_ESTABLISHED",
        "BLOCKED_SUBSET_LINKAGE_AUDIT_REQUIRED",
        "BLOCKED_NO_PATHOLOGY_REFERENCE",
        "BLOCKED_WHOLE_BREAST_REFERENCE_NOT_ESTABLISHED",
    }
    for index, item in enumerate(value["compatibility"]):
        if not isinstance(item, dict):
            errors.append(f"COMPATIBILITY_{index}_NOT_OBJECT")
            continue
        task_id = item.get("task_id")
        dataset_id = item.get("dataset_id")
        if not isinstance(task_id, str) or not isinstance(dataset_id, str):
            errors.append(f"COMPATIBILITY_{index}_TASK_DATASET_ID_INVALID")
            continue
        pair = (task_id, dataset_id)
        if task_id not in task_ids or dataset_id not in dataset_ids:
            errors.append(f"COMPATIBILITY_{index}_UNKNOWN_TASK_OR_DATASET")
        if pair in pairs:
            errors.append(f"COMPATIBILITY_{index}_DUPLICATE_PAIR")
        pairs.add(pair)
        if item.get("suitability") not in allowed_states:
            errors.append(f"COMPATIBILITY_{index}_SUITABILITY_INVALID")
        gates = item.get("required_gates")
        if not isinstance(gates, list) or any(
            not isinstance(gate, str) or not gate.strip() for gate in gates
        ):
            errors.append(f"COMPATIBILITY_{index}_REQUIRED_GATES_INVALID")
        if not isinstance(item.get("notes"), list):
            errors.append(f"COMPATIBILITY_{index}_NOTES_INVALID")

    return errors


def load_compatibility_registry(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    try:
        value = json.loads(
            source.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
        )
    except TrainingCompatibilityError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise TrainingCompatibilityError("REGISTRY_FILE_UNREADABLE_OR_INVALID") from exc
    errors = validate_compatibility_registry(value)
    if errors:
        raise TrainingCompatibilityError(";".join(errors))
    return value


def evaluate_task_dataset_eligibility(
    registry: Mapping[str, Any],
    *,
    task_id: str,
    dataset_id: str,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate compatibility only; independent data governance remains mandatory.

    Each required gate must be the literal boolean True. Strings such as "approved",
    truthy integers or missing fields cannot open the gate.
    """
    errors = validate_compatibility_registry(dict(registry))
    if errors:
        raise TrainingCompatibilityError(";".join(errors))
    pair = next(
        (
            item for item in registry["compatibility"]
            if item["task_id"] == task_id and item["dataset_id"] == dataset_id
        ),
        None,
    )
    if pair is None:
        raise TrainingCompatibilityError("TASK_DATASET_PAIR_NOT_REGISTERED")

    suitability = pair["suitability"]
    required_gates = list(pair["required_gates"])
    supplied = dict(evidence or {})
    if suitability.startswith(BLOCKED_PREFIX):
        decision = "BLOCKED"
        missing_gates = []
    elif suitability == "EXPLORATORY_ONLY":
        decision = "EXPLORATORY_ONLY"
        missing_gates = [
            gate for gate in required_gates if supplied.get(gate) is not True
        ]
    elif suitability in POTENTIAL_STATES:
        missing_gates = [
            gate for gate in required_gates if supplied.get(gate) is not True
        ]
        decision = "NEEDS_EVIDENCE" if missing_gates else "READY_FOR_TASK_ADAPTER"
    else:
        raise TrainingCompatibilityError("TASK_DATASET_SUITABILITY_UNHANDLED")

    return {
        "schema_version": "1.0",
        "task_id": task_id,
        "dataset_id": dataset_id,
        "suitability": suitability,
        "decision": decision,
        "required_gates": required_gates,
        "satisfied_gates": [
            gate for gate in required_gates if supplied.get(gate) is True
        ],
        "missing_gates": missing_gates,
        "notes": list(pair["notes"]),
        "invariants": [
            "This decision does not grant source rights or local authorization.",
            "AIME DatasetRecord admission and privacy/ethics review remain independently mandatory.",
            "A READY_FOR_TASK_ADAPTER decision allows adapter preparation only; it does not claim data quality or model validity.",
        ],
    }
