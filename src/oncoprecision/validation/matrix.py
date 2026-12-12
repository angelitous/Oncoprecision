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
VALIDATION_RANK = {
    "NOT_STARTED": 0,
    "UNIT_TESTED": 1,
    "UNIT_AND_SYNTHETIC_TESTED": 2,
    "REFERENCE_BENCHMARKED": 3,
    "EXTERNALLY_VALIDATED": 4,
}
MVP_RELEASE_TIER_IDS = ("MVP-0A", "MVP-0B", "MVP-0C", "MVP-0D", "MVP-0E")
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
        "mvp_release_tiers", "mvp_out_of_scope_modules",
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
    module_fields = {
        "module_id", "phase", "name", "implementation_status", "validation_level",
        "required_for_full_incan_package", "evidence_paths", "automated_test_paths",
        "dataset_candidates", "reference_benchmarks", "acceptance_criteria",
        "open_gaps", "incan_validation",
    }
    ids: set[str] = set()
    for index, module in enumerate(modules):
        label = f"modules[{index}]"
        if not isinstance(module, dict) or set(module) != module_fields:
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

    module_ids = {module["module_id"] for module in modules}
    tiers = data["mvp_release_tiers"]
    if not isinstance(tiers, list) or any(not isinstance(tier, dict) for tier in tiers):
        raise ValidationMatrixError("MVP release tiers must be an array of objects.")
    if tuple(tier.get("tier_id") for tier in tiers) != MVP_RELEASE_TIER_IDS:
        raise ValidationMatrixError("MVP release tiers are missing or out of order.")
    tier_fields = {
        "tier_id", "name", "inherits", "required_modules", "benchmark_modules",
        "conditional_modules", "acceptance_criteria", "external_validation_required",
        "external_validation_boundary",
    }
    known_tiers: set[str] = set()
    for index, tier in enumerate(tiers):
        label = f"mvp_release_tiers[{index}]"
        if not isinstance(tier, dict) or set(tier) != tier_fields:
            raise ValidationMatrixError(f"{label} has missing or unknown fields.")
        if tier["tier_id"] in known_tiers:
            raise ValidationMatrixError(f"Duplicate MVP tier ID: {tier['tier_id']}")
        known_tiers.add(tier["tier_id"])
        if not isinstance(tier["name"], str) or not tier["name"].strip():
            raise ValidationMatrixError(f"{label}.name must be non-empty.")
        if not isinstance(tier["external_validation_required"], bool):
            raise ValidationMatrixError(f"{label}.external_validation_required must be boolean.")
        if not isinstance(tier["external_validation_boundary"], str) or not tier["external_validation_boundary"].strip():
            raise ValidationMatrixError(f"{label}.external_validation_boundary must be non-empty.")
        for field in ("inherits", "required_modules", "benchmark_modules", "acceptance_criteria"):
            value = tier[field]
            if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
                raise ValidationMatrixError(f"{label}.{field} must contain non-empty strings.")
        if not tier["acceptance_criteria"]:
            raise ValidationMatrixError(f"{label} needs acceptance criteria.")
        if len(set(tier["inherits"])) != len(tier["inherits"]):
            raise ValidationMatrixError(f"{label}.inherits contains duplicates.")
        if len(set(tier["required_modules"])) != len(tier["required_modules"]):
            raise ValidationMatrixError(f"{label}.required_modules contains duplicates.")
        if len(set(tier["benchmark_modules"])) != len(tier["benchmark_modules"]):
            raise ValidationMatrixError(f"{label}.benchmark_modules contains duplicates.")
        if not set(tier["required_modules"]).issubset(module_ids):
            raise ValidationMatrixError(f"{label} references an unknown required module.")
        if not set(tier["benchmark_modules"]).issubset(set(tier["required_modules"])):
            raise ValidationMatrixError(f"{label} benchmarks modules not required by the tier.")
        if not isinstance(tier["conditional_modules"], list):
            raise ValidationMatrixError(f"{label}.conditional_modules must be an array.")
        for conditional in tier["conditional_modules"]:
            if not isinstance(conditional, dict) or set(conditional) != {
                "module_id", "allowed_implementation_statuses", "required_output_status",
                "required_reason_code", "forbidden_result_semantics", "policy",
            }:
                raise ValidationMatrixError(f"{label} has an invalid conditional module policy.")
            if conditional["module_id"] not in module_ids:
                raise ValidationMatrixError(f"{label} conditional module is unknown.")
            if not isinstance(conditional["allowed_implementation_statuses"], list) or not conditional["allowed_implementation_statuses"]:
                raise ValidationMatrixError(f"{label} conditional module needs allowed statuses.")
            if any(s not in IMPLEMENTATION_STATUSES for s in conditional["allowed_implementation_statuses"]):
                raise ValidationMatrixError(f"{label} conditional module has an unsupported status.")
            if any(not isinstance(conditional[k], str) or not conditional[k].strip()
                   for k in ("required_output_status", "required_reason_code", "policy")):
                raise ValidationMatrixError(f"{label} conditional module policy text is invalid.")
            if not isinstance(conditional["forbidden_result_semantics"], list) or not conditional["forbidden_result_semantics"]:
                raise ValidationMatrixError(f"{label} forbidden result semantics must be non-empty.")
    out_of_scope = data["mvp_out_of_scope_modules"]
    if not isinstance(out_of_scope, list):
        raise ValidationMatrixError("MVP out-of-scope registry must be an array.")
    for index, item in enumerate(out_of_scope):
        if not isinstance(item, dict) or set(item) != {"module_id", "reason"}:
            raise ValidationMatrixError(
                f"mvp_out_of_scope_modules[{index}] has missing or unknown fields."
            )
        if (
            not isinstance(item["module_id"], str)
            or item["module_id"] not in module_ids
            or not isinstance(item["reason"], str)
            or not item["reason"].strip()
        ):
            raise ValidationMatrixError(
                f"mvp_out_of_scope_modules[{index}] has an unknown module or empty reason."
            )

    # Inheritance must only point backward; this prevents cycles and hidden scope expansion.
    position = {tier["tier_id"]: i for i, tier in enumerate(tiers)}
    for tier in tiers:
        for parent in tier["inherits"]:
            if parent not in position or position[parent] >= position[tier["tier_id"]]:
                raise ValidationMatrixError(f"{tier['tier_id']} has an unknown or forward tier dependency.")
    return data


def _resolve_tier_modules(tiers: list[dict[str, Any]], tier_id: str) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    indexed = {tier["tier_id"]: tier for tier in tiers}
    visited: set[str] = set()
    required: list[str] = []
    benchmarks: list[str] = []
    conditionals: list[dict[str, Any]] = []

    def add(current: str) -> None:
        if current in visited:
            return
        visited.add(current)
        tier = indexed[current]
        for parent in tier["inherits"]:
            add(parent)
        for module_id in tier["required_modules"]:
            if module_id not in required:
                required.append(module_id)
        for module_id in tier["benchmark_modules"]:
            if module_id not in benchmarks:
                benchmarks.append(module_id)
        for module in tier["conditional_modules"]:
            if module["module_id"] not in {item["module_id"] for item in conditionals}:
                conditionals.append(module)

    add(tier_id)
    return required, benchmarks, conditionals


def evaluate_master_validation_matrix(
    matrix_path: str | Path,
    repository_root: str | Path | None = None,
    target_tier: str = "FULL_PLATFORM",
) -> dict[str, Any]:
    """Evaluate either the MVP release tier or the complete future platform."""
    matrix = load_master_validation_matrix(matrix_path)
    root = Path(repository_root if repository_root is not None else Path.cwd()).resolve()
    modules_by_id = {module["module_id"]: module for module in matrix["modules"]}

    if target_tier == "FULL_PLATFORM":
        required_ids = [
            module["module_id"] for module in matrix["modules"]
            if module["required_for_full_incan_package"]
        ]
        benchmark_ids = required_ids[:]
        conditional_policies: list[dict[str, Any]] = []
    else:
        known = {tier["tier_id"] for tier in matrix["mvp_release_tiers"]}
        if target_tier not in known:
            raise ValidationMatrixError(f"Unknown MVP release tier: {target_tier}")
        required_ids, benchmark_ids, conditional_policies = _resolve_tier_modules(
            matrix["mvp_release_tiers"], target_tier
        )

    checked_ids = list(dict.fromkeys(required_ids + [item["module_id"] for item in conditional_policies]))
    missing: list[dict[str, str]] = []
    for module_id in checked_ids:
        module = modules_by_id[module_id]
        for reference in module["evidence_paths"]:
            relative = Path(reference)
            if relative.is_absolute() or ".." in relative.parts:
                missing.append({"module_id": module_id, "path": reference})
                continue
            resolved = (root / relative).resolve()
            try:
                resolved.relative_to(root)
            except ValueError:
                missing.append({"module_id": module_id, "path": reference})
                continue
            if not resolved.is_file():
                missing.append({"module_id": module_id, "path": reference})

    unimplemented = [
        module_id for module_id in required_ids
        if modules_by_id[module_id]["implementation_status"] != "IMPLEMENTED"
    ]
    insufficient_test_level = [
        module_id for module_id in required_ids
        if VALIDATION_RANK.get(modules_by_id[module_id]["validation_level"], -1) < VALIDATION_RANK["UNIT_AND_SYNTHETIC_TESTED"]
    ]
    unbenchmarked = [
        module_id for module_id in benchmark_ids
        if modules_by_id[module_id]["validation_level"] not in _RELEASE_LEVELS
    ]
    conditional_violations = []
    conditional_allowances = []
    for policy in conditional_policies:
        module = modules_by_id[policy["module_id"]]
        if module["implementation_status"] not in policy["allowed_implementation_statuses"]:
            conditional_violations.append(policy["module_id"])
        elif module["implementation_status"] == "BLOCKED":
            conditional_allowances.append({
                "module_id": policy["module_id"],
                "required_output_status": policy["required_output_status"],
                "required_reason_code": policy["required_reason_code"],
                "forbidden_result_semantics": policy["forbidden_result_semantics"],
            })

    gaps = [
        {"module_id": module_id, "items": modules_by_id[module_id]["open_gaps"]}
        for module_id in checked_ids if modules_by_id[module_id]["open_gaps"]
    ]
    ready = (
        not missing and not unimplemented and not insufficient_test_level
        and not unbenchmarked and not conditional_violations
    )

    implementation_counts = {
        status: sum(module["implementation_status"] == status for module in matrix["modules"])
        for status in sorted(IMPLEMENTATION_STATUSES)
    }
    validation_counts = {
        level: sum(module["validation_level"] == level for module in matrix["modules"])
        for level in sorted(VALIDATION_LEVELS)
    }
    disposition = (
        "READY_FOR_EXTERNAL_VALIDATION" if ready else
        "NOT_READY_FOR_EXTERNAL_VALIDATION"
    ) if target_tier != "FULL_PLATFORM" else (
        "READY_FOR_FULL_PLATFORM_RELEASE" if ready and not gaps else
        "NOT_READY_FOR_FULL_PLATFORM_RELEASE"
    )
    if target_tier == "FULL_PLATFORM" and gaps:
        ready = False

    return {
        "matrix_id": matrix["matrix_id"],
        "matrix_version": matrix["matrix_version"],
        "target_tier": target_tier,
        "module_count": len(matrix["modules"]),
        "required_module_count": len(required_ids),
        "required_module_ids": required_ids,
        "benchmark_module_ids": benchmark_ids,
        "implementation_status_counts": implementation_counts,
        "validation_level_counts": validation_counts,
        "missing_evidence_paths": missing,
        "unimplemented_required_modules": unimplemented,
        "required_modules_below_unit_and_synthetic_validation": insufficient_test_level,
        "required_modules_not_reference_benchmarked": unbenchmarked,
        "conditional_module_violations": conditional_violations,
        "conditional_module_allowances": conditional_allowances,
        "known_limitations": gaps,
        "release_disposition": disposition,
        "clinical_use_authorized": False,
    }
