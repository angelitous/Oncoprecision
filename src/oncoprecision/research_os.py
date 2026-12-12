"""Strict P0 contracts for OncoPrecision's Research Operating System."""
from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

SCHEMA_VERSION = "1.0"
EVIDENCE_REGISTRY_ID = "ONCOPRECISION-EVIDENCE-REGISTRY"
EVIDENCE_TYPES = {"ARTICLE", "STANDARD", "DATASET", "DOCUMENTATION", "INTERNAL_IMPLEMENTATION", "MEASUREMENT"}
EVIDENCE_LEVELS = {"VERIFIED", "SUPPORTED", "HYPOTHESIS"}
PATHWAY_STATUSES = {"DRAFT", "READY_FOR_IMPLEMENTATION", "BLOCKED", "RETIRED"}
PROTOCOL_STATUSES = {"DRAFT", "READY_FOR_REVIEW", "PREREGISTERED", "FROZEN"}
DATA_SCOPES = {"SYNTHETIC_SOFTWARE_FIXTURES", "RESEARCH_COHORT", "PHANTOM_MEASUREMENTS"}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ResearchOSValidationError(ValueError):
    """Raised when a Research OS artifact cannot be parsed or validated."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ResearchOSValidationError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ResearchOSValidationError(f"Non-finite JSON value is not permitted: {value}")


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResearchOSValidationError(f"Unable to read {label}.") from exc
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (json.JSONDecodeError, ResearchOSValidationError) as exc:
        raise ResearchOSValidationError(
            f"{label} is not strict JSON ({type(exc).__name__})."
        ) from exc
    if not isinstance(value, dict):
        raise ResearchOSValidationError(f"{label} root must be an object.")
    return value


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _safe_repository_file(reference: Any, root: Path) -> bool:
    if not _is_text(reference) or "\\" in reference:
        return False
    relative = PurePosixPath(reference)
    if relative.is_absolute() or not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        return False
    candidate = root.joinpath(*relative.parts)
    try:
        candidate.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return candidate.is_file()


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _is_commit(value: Any) -> bool:
    return isinstance(value, str) and _COMMIT_RE.fullmatch(value) is not None


def _require_fields(value: Any, expected: set[str], label: str, errors: list[str]) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object.")
        return False
    missing = sorted(expected - set(value))
    unknown = sorted(set(value) - expected)
    if missing:
        errors.append(f"{label} is missing fields: {', '.join(missing)}.")
    if unknown:
        errors.append(f"{label} has unknown fields: {', '.join(unknown)}.")
    return not missing and not unknown


def _require_text(value: Any, label: str, errors: list[str]) -> None:
    if not _is_text(value):
        errors.append(f"{label} must be a non-empty string.")


def _require_string_list(value: Any, label: str, errors: list[str], *, allow_empty: bool = False) -> None:
    valid = isinstance(value, list)
    if valid:
        valid = (allow_empty or bool(value)) and all(_is_text(item) for item in value)
        if valid:
            valid = len(value) == len(set(value))
    if not valid:
        errors.append(f"{label} must be a unique array of non-empty strings.")


def _validate_repository_paths(
    values: Any, label: str, root: Path, errors: list[str]
) -> None:
    _require_string_list(values, label, errors)
    if isinstance(values, list):
        for item in values:
            if _is_text(item) and not _safe_repository_file(item, root):
                errors.append(f"{label} contains a missing or unsafe repository path.")


def _validate_evidence_registry(
    value: dict[str, Any], root: Path, errors: list[str]
) -> set[str]:
    if not _require_fields(value, {"schema_version", "registry_id", "evidence"}, "evidence_registry", errors):
        return set()
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("evidence_registry.schema_version is unsupported.")
    if value["registry_id"] != EVIDENCE_REGISTRY_ID:
        errors.append("evidence_registry.registry_id is invalid.")
    records = value["evidence"]
    if not isinstance(records, list) or not records:
        errors.append("evidence_registry.evidence must contain at least one record.")
        return set()
    fields = {
        "evidence_id", "source_type", "title", "reference", "source_version",
        "claim", "scope", "evidence_level", "reviewed_on", "reviewer_role", "limitations",
    }
    identifiers: set[str] = set()
    for index, item in enumerate(records):
        label = f"evidence_registry.evidence[{index}]"
        if not _require_fields(item, fields, label, errors):
            continue
        evidence_id = item["evidence_id"]
        if not _is_text(evidence_id) or _SLUG_RE.fullmatch(evidence_id) is None:
            errors.append(f"{label}.evidence_id must be kebab-case.")
        elif evidence_id in identifiers:
            errors.append(f"{label}.evidence_id is duplicated.")
        else:
            identifiers.add(evidence_id)
        for key in ("title", "reference", "source_version", "claim", "scope", "reviewed_on", "reviewer_role"):
            _require_text(item[key], f"{label}.{key}", errors)
        source_type = item["source_type"]
        if not isinstance(source_type, str) or source_type not in EVIDENCE_TYPES:
            errors.append(f"{label}.source_type is unsupported.")
        if not isinstance(item["evidence_level"], str) or item["evidence_level"] not in EVIDENCE_LEVELS:
            errors.append(f"{label}.evidence_level is unsupported.")
        _require_string_list(item["limitations"], f"{label}.limitations", errors)
        try:
            date.fromisoformat(item["reviewed_on"])
        except (TypeError, ValueError):
            errors.append(f"{label}.reviewed_on must use ISO YYYY-MM-DD.")
        if source_type == "INTERNAL_IMPLEMENTATION":
            if not _safe_repository_file(item["reference"], root):
                errors.append(f"{label}.reference must resolve to a safe repository file.")
            if not _is_commit(item["source_version"]):
                errors.append(f"{label}.source_version must be a full source commit SHA.")
        elif not (
            _is_text(item["reference"])
            and item["reference"].strip().lower().startswith(("https://", "http://", "doi:"))
        ):
            errors.append(f"{label}.reference must be an HTTP(S) or DOI reference.")
    return identifiers


def _validate_pathway(
    value: dict[str, Any],
    evidence_ids: set[str],
    root: Path,
    module_evidence: dict[str, set[str]],
    errors: list[str],
) -> str | None:
    fields = {
        "schema_version", "pathway_id", "title", "status", "research_question", "problem",
        "population_image_domain", "intended_use", "mechanism", "observable_data", "method",
        "expected_outputs", "downstream_consumers", "dependencies", "failure_modes",
        "acceptance_criteria", "evidence_ids", "validation_matrix_module_id",
        "source_paths", "test_paths", "limitations",
    }
    if not _require_fields(value, fields, "pathway", errors):
        return None
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("pathway.schema_version is unsupported.")
    identifier = value["pathway_id"]
    if not _is_text(identifier) or _SLUG_RE.fullmatch(identifier) is None:
        errors.append("pathway.pathway_id must be kebab-case.")
        identifier = None
    for key in ("title", "research_question", "problem", "population_image_domain", "mechanism", "method", "validation_matrix_module_id"):
        _require_text(value[key], f"pathway.{key}", errors)
    if value["intended_use"] != "RETROSPECTIVE_RESEARCH_ONLY":
        errors.append("pathway.intended_use must remain RETROSPECTIVE_RESEARCH_ONLY.")
    if not isinstance(value["status"], str) or value["status"] not in PATHWAY_STATUSES:
        errors.append("pathway.status is unsupported.")
    for key in ("observable_data", "expected_outputs", "downstream_consumers", "failure_modes", "acceptance_criteria", "evidence_ids", "limitations"):
        _require_string_list(value[key], f"pathway.{key}", errors)
    _require_string_list(value["dependencies"], "pathway.dependencies", errors, allow_empty=True)
    refs = value["evidence_ids"]
    if isinstance(refs, list) and all(isinstance(ref, str) for ref in refs):
        if set(refs) - evidence_ids:
            errors.append("pathway.evidence_ids contains unresolved evidence references.")
    module_id = value["validation_matrix_module_id"]
    if _is_text(module_id) and module_id not in module_evidence:
        errors.append("pathway.validation_matrix_module_id is absent from the master matrix.")
    _validate_repository_paths(value["source_paths"], "pathway.source_paths", root, errors)
    _validate_repository_paths(value["test_paths"], "pathway.test_paths", root, errors)
    if _is_text(module_id) and module_id in module_evidence:
        paths = value["source_paths"] if isinstance(value["source_paths"], list) else []
        tests = value["test_paths"] if isinstance(value["test_paths"], list) else []
        if all(isinstance(path, str) for path in paths + tests):
            if not set(paths + tests).issubset(module_evidence[module_id]):
                errors.append("pathway source/test paths are not all declared in the validation matrix.")
    return identifier if isinstance(identifier, str) else None


def compute_protocol_sha256(value: dict[str, Any]) -> str:
    """Return a deterministic protocol hash, excluding only its own hash field."""
    payload = {key: item for key, item in value.items() if key != "protocol_sha256"}
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _validate_protocol(value: dict[str, Any], pathway_id: str | None, errors: list[str]) -> str | None:
    fields = {
        "schema_version", "protocol_id", "pathway_id", "version", "status", "data_scope",
        "hypothesis", "population", "inclusion_criteria", "exclusion_criteria",
        "dataset_reference", "reference_standard", "primary_endpoint", "secondary_endpoints",
        "patient_grouping_key", "split_strategy", "statistical_analysis_plan", "stop_conditions",
        "sealed_test_policy", "protocol_sha256", "freeze_record_reference", "limitations",
    }
    if not _require_fields(value, fields, "protocol", errors):
        return None
    if value["schema_version"] != SCHEMA_VERSION:
        errors.append("protocol.schema_version is unsupported.")
    identifier = value["protocol_id"]
    if not _is_text(identifier) or _SLUG_RE.fullmatch(identifier) is None:
        errors.append("protocol.protocol_id must be kebab-case.")
        identifier = None
    for key in ("pathway_id", "version", "hypothesis", "population", "dataset_reference", "reference_standard", "primary_endpoint", "patient_grouping_key", "split_strategy", "statistical_analysis_plan", "sealed_test_policy"):
        _require_text(value[key], f"protocol.{key}", errors)
    status = value["status"]
    scope = value["data_scope"]
    if not isinstance(status, str) or status not in PROTOCOL_STATUSES:
        errors.append("protocol.status is unsupported.")
    if not isinstance(scope, str) or scope not in DATA_SCOPES:
        errors.append("protocol.data_scope is unsupported.")
    for key in ("inclusion_criteria", "exclusion_criteria", "secondary_endpoints", "stop_conditions", "limitations"):
        _require_string_list(value[key], f"protocol.{key}", errors)

    grouping = {
        "SYNTHETIC_SOFTWARE_FIXTURES": ("NOT_APPLICABLE", "NO_SPLIT_SOFTWARE_CONTRACT_TEST", "NO_CLINICAL_TEST_SET"),
        "RESEARCH_COHORT": ("PATIENT", "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST", "NO_TEST_ACCESS_BEFORE_FREEZE"),
        "PHANTOM_MEASUREMENTS": ("INDEPENDENT_ACQUISITION_BLOCK", "BLOCK_GROUPED", "NO_UNBLINDED_CONFIRMATORY_REUSE"),
    }
    if isinstance(scope, str) and scope in grouping:
        actual = (value["patient_grouping_key"], value["split_strategy"], value["sealed_test_policy"])
        if actual != grouping[scope]:
            errors.append("protocol grouping/split/test policy does not match its data scope.")

    digest = value["protocol_sha256"]
    if digest is not None and (not _is_sha256(digest) or digest != compute_protocol_sha256(value)):
        errors.append("protocol.protocol_sha256 is invalid or does not match its contents.")
    if isinstance(status, str) and status in {"PREREGISTERED", "FROZEN"}:
        if not _is_sha256(digest):
            errors.append("A preregistered/frozen protocol requires a valid protocol_sha256.")
        if not _is_text(value["freeze_record_reference"]):
            errors.append("A preregistered/frozen protocol requires a freeze_record_reference.")
    if status == "DRAFT" and digest is not None:
        errors.append("A DRAFT protocol cannot carry a lock hash.")
    if pathway_id is not None and value["pathway_id"] != pathway_id:
        errors.append("protocol.pathway_id does not match the selected pathway.")
    return identifier if isinstance(identifier, str) else None


def validate_research_workspace(
    evidence_registry_path: str | Path,
    pathway_path: str | Path,
    protocol_path: str | Path,
    *,
    repository_root: str | Path,
    validation_matrix_path: str | Path,
) -> dict[str, Any]:
    """Validate evidence, pathway, protocol and their repository traceability."""
    root = Path(repository_root).resolve()
    try:
        evidence = _read_json(Path(evidence_registry_path), "evidence registry")
        pathway = _read_json(Path(pathway_path), "pathway")
        protocol = _read_json(Path(protocol_path), "protocol")
        matrix = _read_json(Path(validation_matrix_path), "master validation matrix")
    except ResearchOSValidationError as exc:
        return {"schema_version": SCHEMA_VERSION, "status": "NOT_VALID", "errors": [str(exc)],
                "limitations": ["Document-contract validation does not establish scientific, legal, physical or clinical validity."]}

    errors: list[str] = []
    module_evidence: dict[str, set[str]] = {}
    modules = matrix.get("modules")
    if not isinstance(modules, list):
        errors.append("master validation matrix has no valid modules array.")
    else:
        for module in modules:
            if isinstance(module, dict) and _is_text(module.get("module_id")):
                paths = module.get("evidence_paths")
                path_set = {item for item in paths if isinstance(item, str)} if isinstance(paths, list) else set()
                module_evidence[module["module_id"]] = path_set

    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    pathway_id = _validate_pathway(pathway, evidence_ids, root, module_evidence, errors)
    protocol_id = _validate_protocol(protocol, pathway_id, errors)
    records = evidence.get("evidence")
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "PASS" if not errors else "NOT_VALID",
        "evidence_record_count": len(records) if isinstance(records, list) else 0,
        "pathway_id": pathway_id,
        "validation_matrix_module_id": pathway.get("validation_matrix_module_id"),
        "protocol_id": protocol_id,
        "protocol_status": protocol.get("status"),
        "protocol_data_scope": protocol.get("data_scope"),
        "errors": errors,
        "limitations": [
            "VERIFIED means that the cited source/provenance was inspected; it is not independent proof that a scientific or clinical claim is true.",
            "Repository-internal evidence verifies software implementation/tests only, not external rights-document authenticity or institutional approval.",
            "Synthetic software fixtures do not establish clinical efficacy, physical metrology accuracy, external generalization or clinical validity.",
            "This validator checks JSON contracts and repository traceability; it does not fetch or authenticate external sources.",
        ],
    }
