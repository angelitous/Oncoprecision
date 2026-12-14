"""Unified, fail-closed dataset catalog and task eligibility service.

This module composes existing source adapters, AIME DatasetRecord governance,
and task/dataset compatibility. It does not download data or authenticate
external legal/institutional documents.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.training.compatibility import (
    TrainingCompatibilityError,
    evaluate_task_dataset_eligibility,
    load_compatibility_registry,
)

# Include non-patient source metadata in wheels so the CLI also works outside
# a source checkout. CI keeps these files byte-identical to their canonical
# documentation counterparts under docs/research/registry/.
PACKAGE_DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_COMPATIBILITY_REGISTRY = PACKAGE_DATA_DIR / "task_dataset_compatibility.json"
DEFAULT_SOURCE_PROFILES = PACKAGE_DATA_DIR / "dataset_source_profiles.json"
DEFAULT_SOURCE_AUDIT_REGISTRY = PACKAGE_DATA_DIR / "source_audit_registry.json"

PROFILE_REGISTRY_ID = "ONCOPRECISION-DATASET-SOURCE-PROFILES"
PROFILE_SCHEMA_VERSION = "1.0"
ADAPTER_STATES = {
    "IMPLEMENTED_TASK_READY",
    "IMPLEMENTED_AUDIT_ONLY",
    "IMPLEMENTED_METADATA_AUDIT_ONLY",
    "NOT_IMPLEMENTED",
    "NON_ML_PHYSICAL_MEASUREMENT",
}


class DataCatalogError(ValueError):
    """Raised when source profiles, dataset records or task bindings are invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DataCatalogError("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json_object(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    try:
        value = json.loads(
            source.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                DataCatalogError("JSON_NONFINITE_VALUE")
            ),
        )
    except DataCatalogError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DataCatalogError("JSON_FILE_UNREADABLE_OR_INVALID") from exc
    if not isinstance(value, dict):
        raise DataCatalogError("JSON_ROOT_NOT_OBJECT")
    return value


def validate_source_profile_registry(
    profiles: Any,
    compatibility_registry: Mapping[str, Any],
    source_audit_registry: Mapping[str, Any] | None = None,
) -> list[str]:
    """Validate source profiles and prove one-to-one coverage of the catalog."""
    root_fields = {"schema_version", "registry_id", "intended_use", "profiles"}
    if not isinstance(profiles, dict) or set(profiles) != root_fields:
        return ["SOURCE_PROFILE_ROOT_FIELDS_INVALID"]
    if profiles.get("schema_version") != PROFILE_SCHEMA_VERSION:
        return ["SOURCE_PROFILE_SCHEMA_VERSION_UNSUPPORTED"]
    if profiles.get("registry_id") != PROFILE_REGISTRY_ID:
        return ["SOURCE_PROFILE_REGISTRY_ID_INVALID"]
    if profiles.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        return ["SOURCE_PROFILE_INTENDED_USE_INVALID"]

    entries = profiles.get("profiles")
    if not isinstance(entries, list) or not entries:
        return ["SOURCE_PROFILES_MUST_BE_NON_EMPTY_ARRAY"]

    required_fields = {
        "dataset_id",
        "name",
        "source_reference",
        "source_identifier",
        "source_audit_record_ids",
        "source_version",
        "source_domain",
        "image_formats",
        "annotation_families",
        "access_policy",
        "rights_status",
        "license_id",
        "commercial_use_state",
        "patient_linkage_policy",
        "adapter_status",
        "adapter_entrypoint",
        "required_evidence",
        "limitations",
    }
    errors: list[str] = []
    profile_ids: set[str] = set()
    for index, profile in enumerate(entries):
        if not isinstance(profile, dict) or set(profile) != required_fields:
            errors.append(f"SOURCE_PROFILE_{index}_FIELDS_INVALID")
            continue

        dataset_id = profile.get("dataset_id")
        if (
            not isinstance(dataset_id, str)
            or not dataset_id.strip()
            or dataset_id in profile_ids
        ):
            errors.append(f"SOURCE_PROFILE_{index}_ID_INVALID_OR_DUPLICATE")
        else:
            profile_ids.add(dataset_id)

        for field in (
            "name",
            "source_reference",
            "source_identifier",
            "source_version",
            "source_domain",
            "access_policy",
            "rights_status",
            "license_id",
            "commercial_use_state",
            "patient_linkage_policy",
        ):
            if not isinstance(profile.get(field), str) or not profile[field].strip():
                errors.append(f"SOURCE_PROFILE_{index}_{field.upper()}_INVALID")

        for field in ("image_formats", "annotation_families", "source_audit_record_ids", "required_evidence", "limitations"):
            value = profile.get(field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item.strip() for item in value
            ):
                errors.append(f"SOURCE_PROFILE_{index}_{field.upper()}_INVALID")

        if profile.get("adapter_status") not in ADAPTER_STATES:
            errors.append(f"SOURCE_PROFILE_{index}_ADAPTER_STATUS_INVALID")
        entrypoint = profile.get("adapter_entrypoint")
        if entrypoint is not None and (
            not isinstance(entrypoint, str) or not entrypoint.strip()
        ):
            errors.append(f"SOURCE_PROFILE_{index}_ADAPTER_ENTRYPOINT_INVALID")
        if (
            profile.get("adapter_status") == "NOT_IMPLEMENTED"
            and entrypoint is not None
        ):
            errors.append(f"SOURCE_PROFILE_{index}_UNIMPLEMENTED_ADAPTER_HAS_ENTRYPOINT")
        if (
            profile.get("adapter_status") != "NOT_IMPLEMENTED"
            and not isinstance(entrypoint, str)
        ):
            errors.append(f"SOURCE_PROFILE_{index}_IMPLEMENTED_ADAPTER_MISSING_ENTRYPOINT")

    if source_audit_registry is not None:
        if (
            set(source_audit_registry) != {"schema_version", "registry_id", "source_records"}
            or source_audit_registry.get("schema_version") != "1.0"
            or source_audit_registry.get("registry_id") != "ONCOPRECISION-SOURCE-AUDIT-REGISTRY"
            or not isinstance(source_audit_registry.get("source_records"), list)
        ):
            errors.append("SOURCE_AUDIT_REGISTRY_INVALID")
        else:
            audit_records = {
                item.get("source_id"): item
                for item in source_audit_registry["source_records"]
                if isinstance(item, dict) and isinstance(item.get("source_id"), str)
            }
            for index, profile in enumerate(entries):
                record_ids = profile.get("source_audit_record_ids")
                if not isinstance(record_ids, list) or any(
                    not isinstance(item, str) or not item.strip() for item in record_ids
                ):
                    errors.append(f"SOURCE_PROFILE_{index}_AUDIT_RECORD_IDS_INVALID")
                    continue
                if len(record_ids) != len(set(record_ids)):
                    errors.append(f"SOURCE_PROFILE_{index}_AUDIT_RECORD_IDS_DUPLICATE")
                missing_records = set(record_ids) - set(audit_records)
                if missing_records:
                    errors.append(f"SOURCE_PROFILE_{index}_AUDIT_RECORDS_UNRESOLVED")
                local_only = profile.get("dataset_id") in {
                    "local-expert-mask-cohort",
                    "mammography-phantom-repeat-blocks",
                }
                if local_only and record_ids:
                    errors.append(f"SOURCE_PROFILE_{index}_LOCAL_SOURCE_HAS_EXTERNAL_AUDIT_RECORD")
                if not local_only:
                    if not record_ids:
                        errors.append(f"SOURCE_PROFILE_{index}_EXTERNAL_SOURCE_AUDIT_REQUIRED")
                    primary_match = any(
                        audit_records.get(record_id, {}).get("canonical_reference")
                        == profile.get("source_reference")
                        and audit_records.get(record_id, {}).get("canonical_identifier")
                        == profile.get("source_identifier")
                        for record_id in record_ids
                    )
                    if record_ids and not primary_match:
                        errors.append(f"SOURCE_PROFILE_{index}_SOURCE_IDENTITY_NOT_LINKED_TO_AUDIT")

    registry_datasets = compatibility_registry.get("datasets")
    if not isinstance(registry_datasets, list):
        return [*errors, "COMPATIBILITY_DATASET_LIST_INVALID"]
    registry_ids = {
        item.get("dataset_id")
        for item in registry_datasets
        if isinstance(item, dict) and isinstance(item.get("dataset_id"), str)
    }
    if profile_ids != registry_ids:
        errors.append("SOURCE_PROFILE_DATASET_COVERAGE_MISMATCH")
    return errors


def load_data_catalog(
    *,
    compatibility_registry_path: str | Path = DEFAULT_COMPATIBILITY_REGISTRY,
    source_profiles_path: str | Path = DEFAULT_SOURCE_PROFILES,
    source_audit_registry_path: str | Path = DEFAULT_SOURCE_AUDIT_REGISTRY,
) -> dict[str, Any]:
    """Load and join the task-compatibility registry with audited source profiles."""
    try:
        compatibility = load_compatibility_registry(compatibility_registry_path)
    except TrainingCompatibilityError as exc:
        raise DataCatalogError("TASK_COMPATIBILITY_REGISTRY_INVALID") from exc
    profiles = _read_json_object(source_profiles_path)
    source_audit = _read_json_object(source_audit_registry_path)
    errors = validate_source_profile_registry(profiles, compatibility, source_audit)
    if errors:
        raise DataCatalogError(";".join(errors))

    pairs_by_dataset: dict[str, list[dict[str, Any]]] = {
        item["dataset_id"]: [] for item in profiles["profiles"]
    }
    for pair in compatibility["compatibility"]:
        pairs_by_dataset[pair["dataset_id"]].append({
            "task_id": pair["task_id"],
            "suitability": pair["suitability"],
            "required_gates": list(pair["required_gates"]),
            "notes": list(pair["notes"]),
        })

    datasets = []
    for profile in sorted(profiles["profiles"], key=lambda item: item["dataset_id"]):
        datasets.append({
            **profile,
            "candidate_tasks": sorted({
                pair["task_id"] for pair in compatibility["compatibility"]
                if pair["dataset_id"] == profile["dataset_id"]
            }),
            "source_audit_status": "REFERENCE_LINKED" if profile["source_audit_record_ids"] else "LOCAL_EVIDENCE_REQUIRED",
            "task_bindings": sorted(
                pairs_by_dataset[profile["dataset_id"]],
                key=lambda item: item["task_id"],
            ),
        })
    return {
        "schema_version": "1.0",
        "registry_id": "ONCOPRECISION-UNIFIED-DATA-CATALOG",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "dataset_count": len(datasets),
        "task_count": len(compatibility["tasks"]),
        "source_audit_registry": Path(source_audit_registry_path).name,
        "datasets": datasets,
        "tasks": compatibility["tasks"],
    }


def evaluate_data_eligibility(
    *,
    task_id: str,
    dataset_id: str,
    evidence: Mapping[str, Any] | None = None,
    dataset_record_path: str | Path | None = None,
    compatibility_registry_path: str | Path = DEFAULT_COMPATIBILITY_REGISTRY,
    source_profiles_path: str | Path = DEFAULT_SOURCE_PROFILES,
    source_audit_registry_path: str | Path = DEFAULT_SOURCE_AUDIT_REGISTRY,
) -> dict[str, Any]:
    """Combine task fit, source adapter availability and authoritative AIME admission.

    All evidence booleans must be literal True. A source profile is descriptive
    provenance; it cannot grant rights or substitute for the external documents.
    """
    catalog = load_data_catalog(
        compatibility_registry_path=compatibility_registry_path,
        source_profiles_path=source_profiles_path,
        source_audit_registry_path=source_audit_registry_path,
    )
    profile = next(
        (item for item in catalog["datasets"] if item["dataset_id"] == dataset_id),
        None,
    )
    if profile is None:
        raise DataCatalogError("DATASET_NOT_IN_SOURCE_CATALOG")

    compatibility = load_compatibility_registry(compatibility_registry_path)
    supplied = dict(evidence or {})
    task_result = evaluate_task_dataset_eligibility(
        compatibility,
        task_id=task_id,
        dataset_id=dataset_id,
        evidence=supplied,
    )

    admission_state = "MISSING_RECORD"
    version_match = False
    if dataset_record_path is not None:
        record_data = _read_json_object(dataset_record_path)
        try:
            record = DatasetRecord.from_dict(record_data)
        except (TypeError, ValueError, KeyError) as exc:
            raise DataCatalogError("AIME_DATASET_RECORD_INVALID") from exc
        if record.dataset_id != dataset_id:
            return {
                "schema_version": "1.0",
                "task_id": task_id,
                "dataset_id": dataset_id,
                "decision": "BLOCKED_DATASET_RECORD_ID_MISMATCH",
                "aime_admission_status": record.admission_status.value,
                "missing_evidence": [],
                "notes": ["DatasetRecord dataset_id does not match the requested source."],
            }
        admission_state = record.admission_status.value
        expected_version = profile["source_version"]
        source_version_pinned = (
            isinstance(expected_version, str)
            and bool(expected_version)
            and not expected_version.startswith("UNPINNED")
            and expected_version != "UNKNOWN"
        )
        version_match = source_version_pinned and record.version == expected_version

    required_evidence = sorted(set(
        profile["required_evidence"] + task_result["required_gates"]
    ))
    satisfied_evidence = [
        gate for gate in required_evidence if supplied.get(gate) is True
    ]
    missing_evidence = [
        gate for gate in required_evidence if supplied.get(gate) is not True
    ]

    source_version_pinned = (
        isinstance(profile["source_version"], str)
        and bool(profile["source_version"])
        and not profile["source_version"].startswith("UNPINNED")
        and profile["source_version"] != "UNKNOWN"
    )
    if task_result["decision"] == "BLOCKED":
        decision = "BLOCKED_TASK_DATASET_INCOMPATIBLE"
    elif not source_version_pinned:
        decision = "BLOCKED_SOURCE_RELEASE_UNPINNED"
    elif profile["adapter_status"] == "NOT_IMPLEMENTED":
        decision = "BLOCKED_ADAPTER_NOT_AVAILABLE"
    elif profile["adapter_status"] in {
        "IMPLEMENTED_AUDIT_ONLY",
        "IMPLEMENTED_METADATA_AUDIT_ONLY",
    }:
        decision = "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    elif profile["adapter_status"] == "NON_ML_PHYSICAL_MEASUREMENT":
        decision = "BLOCKED_NON_ML_DATASET"
    elif admission_state == "REJECTED":
        decision = "BLOCKED_BY_AIME_GOVERNANCE"
    elif admission_state != "ACCEPTED":
        decision = "NEEDS_GOVERNANCE_REVIEW"
    elif not version_match:
        decision = "BLOCKED_DATASET_VERSION_MISMATCH"
    elif missing_evidence:
        decision = "NEEDS_SOURCE_OR_TASK_EVIDENCE"
    elif task_result["decision"] == "EXPLORATORY_ONLY":
        decision = "EXPLORATORY_ONLY"
    else:
        decision = "READY_FOR_TASK_ADAPTER"

    return {
        "schema_version": "1.0",
        "task_id": task_id,
        "dataset_id": dataset_id,
        "decision": decision,
        "source_adapter_status": profile["adapter_status"],
        "source_adapter_entrypoint": profile["adapter_entrypoint"],
        "aime_admission_status": admission_state,
        "source_version": profile["source_version"],
        "source_version_pinned": source_version_pinned,
        "dataset_record_version_match": version_match,
        "task_compatibility_decision": task_result["decision"],
        "required_evidence": required_evidence,
        "satisfied_evidence": satisfied_evidence,
        "missing_evidence": missing_evidence,
        "notes": [
            *task_result["notes"],
            *profile["limitations"],
            "READY_FOR_TASK_ADAPTER is a data-preparation gate, not evidence of model validity or clinical authorization.",
            "AIME admission records declared governance evidence; external documents and institutional approvals still require human verification.",
        ],
    }
