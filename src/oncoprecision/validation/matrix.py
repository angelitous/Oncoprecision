"""Strict validation and readiness calculation for the master validation matrix."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any


MATRIX_ID = "ONCOPRECISION-MASTER-VALIDATION-MATRIX"
IMPLEMENTATION_STATUSES = {
    "BLOCKED", "IMPLEMENTED", "NOT_IMPLEMENTED", "PARTIAL", "PROTOTYPE", "SPECIFIED"
}
VALIDATION_LEVELS = {
    "BLOCKED", "EXTERNALLY_VALIDATED", "NOT_STARTED",
    "REFERENCE_BENCHMARKED", "UNIT_AND_SYNTHETIC_TESTED", "UNIT_TESTED",
}
_RELEASE_LEVELS = {"REFERENCE_BENCHMARKED", "EXTERNALLY_VALIDATED"}


class ValidationMatrixError(ValueError):
    """Invalid or internally inconsistent master validation matrix."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValidationMatrixError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_master_validation_matrix(path: str | Path) -> dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationMatrixError("Unable to read master validation matrix.") from exc
    try:
        data = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(
                ValidationMatrixError(f"Non-finite JSON number: {value}")
            ),
        )
    except json.JSONDecodeError as exc:
        raise ValidationMatrixError("Master validation matrix is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ValidationMatrixError("Matrix root must be an object.")

    root_fields = {
        "matrix_id", "matrix_version", "as_of", "repository_branch", "product_status",
        "release_target", "release_definition", "implementation_status_values",
        "validation_level_values", "release_rule", "modules",
    }
    if set(data) != root_fields or data["matrix_id"] != MATRIX_ID:
        raise ValidationMatrixError("Matrix root fields or matrix ID are invalid.")
    if data["product_status"] != "RESEARCH_PROTOTYPE_NOT_FOR_CLINICAL_USE":
        raise ValidationMatrixError("Research-only product boundary cannot be altered.")
    for field in ("matrix_version", "as_of", "repository_branch", "release_target", "release_definition"):
        if not isinstance(data[field], str) or not data[field].strip():
            raise ValidationMatrixError(f"{field} must be a non-empty string.")
    for field, allowed in (
        ("implementation_status_values", IMPLEMENTATION_STATUSES),
        ("validation_level_values", VALIDATION_LEVELS),
    ):
        values = data[field]
        if not isinstance(values, list) or len(values) != len(set(values)):
            raise ValidationMatrixError(f"{field} must be a unique array.")
        if set(values) != allowed or values != sorted(values):
            raise ValidationMatrixError(f"{field} enumeration is incomplete or not sorted.")

    rule_fields = {"required_module_condition", "external_validation_boundary", "clinical_boundary"}
    rule = data["release_rule"]
    if not isinstance(rule, dict) or set(rule) != rule_fields:
        raise ValidationMatrixError("Release rule fields are invalid.")
    if any(not isinstance(rule[key], str) or not rule[key].strip() for key in rule_fields):
        raise ValidationMatrixError("Release rule values must be non-empty strings.")

    modules = data["modules"]
    if not isinstance(modules, list) or len(modules) < 20:
        raise ValidationMatrixError("At least twenty module records are required.")
    fields = {
        "module_id", "phase", "name", "implementation_status", "validation_level",
        "required_for_full_incan_package", "evidence_paths", "automated_test_paths",
        "dataset_candidates", "reference_benchmarks", "acceptance_criteria",
        "open_gaps", "incan_validation",
    }
    ids: set[str] = set()
    for index, module in enumerate(modules):
        label = f"modules[{index}]"
        if not isinstance(module, dict) or set(module) != fields:
            raise ValidationMatrixError(f"{label} has missing or unknown fields.")
        for key in ("module_id", "phase", "name"):
            if not isinstance(module[key], str) or not module[key].strip():
                raise ValidationMatrixError(f"{label}.{key} must be non-empty.")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", module["module_id"]):
            raise ValidationMatrixError(f"{label}.module_id is not kebab-case.")
        if module["module_id"] in ids:
            raise ValidationMatrixError(f"Duplicate module ID: {module['module_id']}")
        ids.add(module["module_id"])

        status, level = module["implementation_status"], module["validation_level"]
        if status not in IMPLEMENTATION_STATUSES or level not in VALIDATION_LEVELS:
            raise ValidationMatrixError(f"{label} has unsupported states.")
        if status == "BLOCKED" and level != "BLOCKED":
            raise ValidationMatrixError(f"{label}: BLOCKED implementation must have BLOCKED validation.")
        if status == "NOT_IMPLEMENTED" and level != "NOT_STARTED":
            raise ValidationMatrixError(f"{label}: NOT_IMPLEMENTED must have NOT_STARTED validation.")
        if status == "IMPLEMENTED" and level in {"NOT_STARTED", "BLOCKED"}:
            raise ValidationMatrixError(f"{label}: IMPLEMENTED requires a verification level.")
        if not isinstance(module["required_for_full_incan_package"], bool):
            raise ValidationMatrixError(f"{label}.required_for_full_incan_package must be boolean.")

        array_fields = (
            "evidence_paths", "automated_test_paths", "dataset_candidates",
            "reference_benchmarks", "acceptance_criteria", "open_gaps", "incan_validation",
        )
        for key in array_fields:
            value = module[key]
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item.strip() for item in value
            ):
                raise ValidationMatrixError(f"{label}.{key} must contain non-empty strings.")
        if not module["evidence_paths"] or not module["acceptance_criteria"] or not module["incan_validation"]:
            raise ValidationMatrixError(f"{label} requires evidence, acceptance criteria and INCAN validation.")
        if not set(module["automated_test_paths"]).issubset(set(module["evidence_paths"])):
            raise ValidationMatrixError(f"{label} test paths must be included in evidence_paths.")
        if len(set(module["evidence_paths"])) != len(module["evidence_paths"]):
            raise ValidationMatrixError(f"{label} evidence paths must be unique.")

    if not any(module["required_for_full_incan_package"] for module in modules):
        raise ValidationMatrixError("The full INCAN package has no required modules.")
    return data


def evaluate_master_validation_matrix(
    matrix_path: str | Path,
    repository_root: str | Path | None = None,
) -> dict[str, Any]:
    """Verify referenced evidence files and evaluate the full-package readiness gate."""
    matrix = load_master_validation_matrix(matrix_path)
    root = Path(repository_root if repository_root is not None else Path.cwd()).resolve()
    missing: list[dict[str, str]] = []
    for module in matrix["modules"]:
        for reference in module["evidence_paths"]:
            relative = Path(reference)
            if relative.is_absolute() or ".." in relative.parts:
                missing.append({"module_id": module["module_id"], "path": reference})
                continue
            resolved = (root / relative).resolve()
            try:
                resolved.relative_to(root)
            except ValueError:
                missing.append({"module_id": module["module_id"], "path": reference})
                continue
            if not resolved.is_file():
                missing.append({"module_id": module["module_id"], "path": reference})

    required = [m for m in matrix["modules"] if m["required_for_full_incan_package"]]
    unimplemented = [m["module_id"] for m in required if m["implementation_status"] != "IMPLEMENTED"]
    unbenchmarked = [m["module_id"] for m in required if m["validation_level"] not in _RELEASE_LEVELS]
    gaps = [m["module_id"] for m in required if m["open_gaps"]]
    ready = not missing and not unimplemented and not unbenchmarked and not gaps
    return {
        "matrix_id": matrix["matrix_id"],
        "matrix_version": matrix["matrix_version"],
        "module_count": len(matrix["modules"]),
        "required_module_count": len(required),
        "implementation_status_counts": {
            s: sum(m["implementation_status"] == s for m in matrix["modules"])
            for s in sorted(IMPLEMENTATION_STATUSES)
        },
        "validation_level_counts": {
            s: sum(m["validation_level"] == s for m in matrix["modules"])
            for s in sorted(VALIDATION_LEVELS)
        },
        "missing_evidence_paths": missing,
        "unimplemented_required_modules": unimplemented,
        "required_modules_not_reference_benchmarked": unbenchmarked,
        "required_modules_with_open_gaps": gaps,
        "release_disposition": "READY_FOR_INCAN_VALIDATION" if ready else "NOT_READY_FOR_INCAN_VALIDATION",
        "clinical_use_authorized": False,
    }
