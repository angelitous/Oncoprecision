"""Cost-gated Modal runtime policy for ARTOS.

This module deliberately has no Modal SDK dependency. It validates research inputs,
compute-credit authorization and event transitions before an optional Modal adapter
requests any GPU. PHI is never accepted by this runtime.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping


class ModalRuntimeError(ValueError):
    """Raised when a Modal run is not safe or not explicitly funded."""


_ALLOWED_CLASSIFICATIONS = {"SYNTHETIC_ONLY", "PUBLIC_DEIDENTIFIED"}
_POLICY_FIELDS = {
    "schema_version",
    "provider",
    "execution_enabled",
    "data_classification",
    "contains_phi",
    "grant_type",
    "grant_reference",
    "credits_awarded_usd",
    "credits_remaining_usd",
    "spend_limit_usd",
    "gpu_hourly_cost_ceiling_usd",
    "max_cost_per_job_usd",
    "max_gpu_seconds_per_job",
    "max_jobs_per_event",
    "max_concurrent_workers",
    "spend_controls_verified",
    "operator_approval_reference",
}
_MANIFEST_FIELDS = {
    "schema_version",
    "dataset_id",
    "dataset_version",
    "approval_status",
    "data_classification",
    "contains_phi",
    "dataset_manifest_sha256",
    "source_license",
    "authorization_reference",
    "privacy_review_reference",
}


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ModalRuntimeError("MODAL_CANONICAL_JSON_INVALID") from exc
    return hashlib.sha256(encoded).hexdigest()


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def load_json_object(path: str | Path, reason: str) -> dict[str, Any]:
    requested = Path(path).expanduser().absolute()
    if requested.is_symlink() or any(parent.is_symlink() for parent in requested.parents):
        raise ModalRuntimeError(reason + "_SYMLINK_REJECTED")

    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ModalRuntimeError(reason + "_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        payload = json.loads(
            requested.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicates,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ModalRuntimeError(reason + "_NONFINITE_NUMBER")
            ),
        )
    except ModalRuntimeError:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise ModalRuntimeError(reason + "_INVALID") from exc
    if not isinstance(payload, dict):
        raise ModalRuntimeError(reason + "_MUST_BE_OBJECT")
    return payload


def validate_modal_execution_policy(policy: Mapping[str, Any]) -> dict[str, Any]:
    if set(policy) != _POLICY_FIELDS:
        raise ModalRuntimeError("MODAL_POLICY_FIELDS_INVALID")
    if policy.get("schema_version") != "1.0" or policy.get("provider") != "modal":
        raise ModalRuntimeError("MODAL_POLICY_SCHEMA_UNSUPPORTED")
    if not isinstance(policy.get("execution_enabled"), bool):
        raise ModalRuntimeError("MODAL_EXECUTION_FLAG_INVALID")
    if policy.get("contains_phi") is not False:
        raise ModalRuntimeError("MODAL_PHI_DATA_PROHIBITED")
    classification = policy.get("data_classification")
    if classification not in _ALLOWED_CLASSIFICATIONS:
        raise ModalRuntimeError("MODAL_DATA_CLASSIFICATION_PROHIBITED")
    if not isinstance(policy.get("spend_controls_verified"), bool):
        raise ModalRuntimeError("MODAL_SPEND_CONTROLS_FLAG_INVALID")

    numeric_fields = (
        "credits_awarded_usd",
        "credits_remaining_usd",
        "spend_limit_usd",
        "gpu_hourly_cost_ceiling_usd",
        "max_cost_per_job_usd",
    )
    for field in numeric_fields:
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModalRuntimeError("MODAL_POLICY_" + field.upper() + "_INVALID")
        if not math.isfinite(float(value)) or float(value) < 0:
            raise ModalRuntimeError("MODAL_POLICY_" + field.upper() + "_INVALID")

    integer_fields = (
        ("max_gpu_seconds_per_job", 0, 8 * 60 * 60 + 30 * 60),
        ("max_jobs_per_event", 0, 5),
        ("max_concurrent_workers", 1, 1),
    )
    for field, minimum, maximum in integer_fields:
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ModalRuntimeError("MODAL_POLICY_" + field.upper() + "_INVALID")

    for field in ("grant_type", "grant_reference", "operator_approval_reference"):
        value = policy.get(field)
        if not isinstance(value, str):
            raise ModalRuntimeError("MODAL_POLICY_" + field.upper() + "_INVALID")

    if policy["execution_enabled"]:
        if policy["grant_type"] not in {"MODAL_FOR_BUILDERS", "MODAL_LIFE_SCIENCES"}:
            raise ModalRuntimeError("MODAL_APPROVED_GRANT_REQUIRED")
        if not policy["grant_reference"].strip():
            raise ModalRuntimeError("MODAL_GRANT_REFERENCE_REQUIRED")
        if not policy["operator_approval_reference"].strip():
            raise ModalRuntimeError("MODAL_OPERATOR_APPROVAL_REFERENCE_REQUIRED")
        if not policy["spend_controls_verified"]:
            raise ModalRuntimeError("MODAL_HARD_SPEND_CONTROLS_NOT_VERIFIED")
        if (
            policy["credits_awarded_usd"] <= 0
            or policy["credits_remaining_usd"] <= 0
            or policy["spend_limit_usd"] <= 0
            or policy["gpu_hourly_cost_ceiling_usd"] <= 0
            or policy["max_cost_per_job_usd"] <= 0
            or policy["max_gpu_seconds_per_job"] <= 0
            or policy["max_jobs_per_event"] <= 0
        ):
            raise ModalRuntimeError("MODAL_GPU_BUDGET_MUST_BE_POSITIVE")
        if policy["spend_limit_usd"] > policy["credits_awarded_usd"]:
            raise ModalRuntimeError("MODAL_SPEND_LIMIT_EXCEEDS_AWARDED_CREDITS")
        projected_cost = (
            policy["gpu_hourly_cost_ceiling_usd"]
            * policy["max_gpu_seconds_per_job"]
            / 3600.0
        )
        if projected_cost > policy["max_cost_per_job_usd"]:
            raise ModalRuntimeError("MODAL_PROJECTED_JOB_COST_EXCEEDS_JOB_CAP")
        if projected_cost > min(
            policy["credits_remaining_usd"],
            policy["spend_limit_usd"],
        ):
            raise ModalRuntimeError("MODAL_PROJECTED_JOB_COST_EXCEEDS_REMAINING_BUDGET")

    return dict(policy)


def validate_research_input_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    if set(manifest) != _MANIFEST_FIELDS:
        raise ModalRuntimeError("MODAL_INPUT_MANIFEST_FIELDS_INVALID")
    if manifest.get("schema_version") != "1.0":
        raise ModalRuntimeError("MODAL_INPUT_MANIFEST_SCHEMA_UNSUPPORTED")
    if manifest.get("approval_status") != "APPROVED":
        raise ModalRuntimeError("MODAL_INPUTS_NOT_APPROVED")
    if manifest.get("contains_phi") is not False:
        raise ModalRuntimeError("MODAL_PHI_DATA_PROHIBITED")
    if manifest.get("data_classification") not in _ALLOWED_CLASSIFICATIONS:
        raise ModalRuntimeError("MODAL_DATA_CLASSIFICATION_PROHIBITED")
    for field in (
        "dataset_id",
        "dataset_version",
        "source_license",
        "authorization_reference",
    ):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ModalRuntimeError("MODAL_INPUT_MANIFEST_" + field.upper() + "_INVALID")
    if not _is_sha256(manifest.get("dataset_manifest_sha256")):
        raise ModalRuntimeError("MODAL_DATASET_MANIFEST_SHA256_INVALID")
    if (
        manifest["data_classification"] == "PUBLIC_DEIDENTIFIED"
        and (
            not isinstance(manifest.get("privacy_review_reference"), str)
            or not manifest["privacy_review_reference"].strip()
        )
    ):
        raise ModalRuntimeError("MODAL_PUBLIC_DATA_PRIVACY_REVIEW_REQUIRED")
    if (
        manifest["data_classification"] == "SYNTHETIC_ONLY"
        and manifest.get("privacy_review_reference") not in {"", "NOT_APPLICABLE"}
    ):
        raise ModalRuntimeError("MODAL_SYNTHETIC_PRIVACY_REVIEW_FIELD_INVALID")
    return dict(manifest)


def hash_source_tree(source_root: str | Path) -> str:
    root = Path(source_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ModalRuntimeError("MODAL_SOURCE_ROOT_INVALID")
    excluded_directories = {
        ".git", ".venv", "venv", "__pycache__", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", "node_modules", ".oncoprecision",
        "secrets", ".secrets",
    }
    allowed_suffixes = {".py", ".json", ".toml", ".yaml", ".yml", ".ps1", ".sh"}
    digest = hashlib.sha256()
    files: list[Path] = []
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise ModalRuntimeError("MODAL_SOURCE_TREE_SYMLINK_REJECTED")
        if not candidate.is_file() or candidate.suffix.lower() not in allowed_suffixes:
            continue
        relative = candidate.relative_to(root)
        if any(part in excluded_directories for part in relative.parts):
            continue
        if relative.parts and relative.parts[0] in {"data", "datasets", "artifacts", "outputs", "cache"}:
            continue
        if candidate.name.startswith(".env") or candidate.suffix.lower() in {".key", ".pem", ".p12", ".pfx"}:
            continue
        files.append(candidate)
    if not files:
        raise ModalRuntimeError("MODAL_SOURCE_TREE_EMPTY")
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        content_sha = hashlib.sha256(path.read_bytes()).digest()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(content_sha)
    return digest.hexdigest()


def build_research_event_fingerprint(
    manifest: Mapping[str, Any],
    *,
    config_path: str | Path,
    source_root: str | Path,
) -> str:
    validated = validate_research_input_manifest(manifest)
    requested_config = Path(config_path).expanduser().absolute()
    if requested_config.is_symlink() or any(parent.is_symlink() for parent in requested_config.parents):
        raise ModalRuntimeError("MODAL_SUPERVISOR_CONFIG_INVALID")
    config = requested_config.resolve(strict=True)
    if not config.is_file():
        raise ModalRuntimeError("MODAL_SUPERVISOR_CONFIG_INVALID")
    payload = {
        "dataset_id": validated["dataset_id"],
        "dataset_version": validated["dataset_version"],
        "dataset_manifest_sha256": validated["dataset_manifest_sha256"],
        "data_classification": validated["data_classification"],
        "authorization_reference": validated["authorization_reference"],
        "supervisor_config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
        "source_tree_sha256": hash_source_tree(source_root),
    }
    return _canonical_sha256(payload)


def decide_modal_cycle(
    policy: Mapping[str, Any],
    manifest: Mapping[str, Any],
    state: Mapping[str, Any],
    *,
    config_path: str | Path,
    source_root: str | Path,
) -> dict[str, Any]:
    validated_policy = validate_modal_execution_policy(policy)
    validated_manifest = validate_research_input_manifest(manifest)
    event_sha256 = build_research_event_fingerprint(
        validated_manifest,
        config_path=config_path,
        source_root=source_root,
    )
    if not validated_policy["execution_enabled"]:
        return {
            "action": "BLOCKED",
            "reason_code": "MODAL_GPU_EXECUTION_DISABLED_NO_APPROVED_CREDITS",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": 0.0,
        }

    previous_event = state.get("event_sha256")
    previous_status = state.get("last_status")
    previous_attempts = state.get("attempts_for_event", 0)
    if isinstance(previous_attempts, bool) or not isinstance(previous_attempts, int) or previous_attempts < 0:
        raise ModalRuntimeError("MODAL_SCHEDULER_ATTEMPT_STATE_INVALID")

    gpu_cost_estimate = (
        validated_policy["gpu_hourly_cost_ceiling_usd"]
        * validated_policy["max_gpu_seconds_per_job"]
        / 3600.0
    )
    # Reserve the operator-declared full job cap, not only the GPU component.
    # The cap must include CPU, RAM, storage, network and other billable resources.
    projected_cost = max(
        gpu_cost_estimate,
        validated_policy["max_cost_per_job_usd"],
    )
    estimated_spend = state.get("estimated_spend_usd", 0.0)
    if isinstance(estimated_spend, bool) or not isinstance(estimated_spend, (int, float)):
        raise ModalRuntimeError("MODAL_SCHEDULER_SPEND_STATE_INVALID")
    if not math.isfinite(float(estimated_spend)) or estimated_spend < 0:
        raise ModalRuntimeError("MODAL_SCHEDULER_SPEND_STATE_INVALID")
    remaining = min(
        validated_policy["credits_remaining_usd"],
        validated_policy["spend_limit_usd"] - float(estimated_spend),
    )
    if remaining < projected_cost:
        return {
            "action": "BLOCKED",
            "reason_code": "MODAL_REMAINING_BUDGET_BELOW_PROJECTED_JOB_COST",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }

    same_event = previous_event == event_sha256
    previous_reason = state.get("last_reason_code")
    retryable_budget_block = previous_reason in {
        "MODAL_GPU_EXECUTION_DISABLED_NO_APPROVED_CREDITS",
        "MODAL_REMAINING_BUDGET_BELOW_PROJECTED_JOB_COST",
        "MODAL_PROJECTED_JOB_COST_EXCEEDS_JOB_CAP",
        "MODAL_HARD_SPEND_CONTROLS_NOT_VERIFIED",
    }
    if same_event and previous_status in {"COMPLETED", "NO_WORK"}:
        return {
            "action": "NOOP",
            "reason_code": "NO_NEW_APPROVED_DATA_OR_CODE_EVENT",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }
    if same_event and previous_status == "BLOCKED" and not retryable_budget_block:
        return {
            "action": "NOOP",
            "reason_code": "PREVIOUS_GOVERNANCE_OR_COMPATIBILITY_BLOCK_REQUIRES_NEW_EVENT",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }
    if same_event and previous_status == "BLOCKED" and retryable_budget_block:
        return {
            "action": "RUN_NEW",
            "reason_code": "PREVIOUS_BUDGET_BLOCK_RESOLVED",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }
    if same_event and previous_status in {"RECOVERABLE", "FAILED_RETRYABLE"}:
        if previous_attempts >= validated_policy["max_jobs_per_event"]:
            return {
                "action": "BLOCKED",
                "reason_code": "MODAL_MAX_JOBS_PER_EVENT_REACHED",
                "event_sha256": event_sha256,
                "projected_job_cost_usd": projected_cost,
            }
        return {
            "action": "RETRY_RECOVERABLE",
            "reason_code": "IDENTICAL_APPROVED_EVENT_WITH_RETRYABLE_STATE",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }
    if same_event and previous_status in {"RUNNING", "SUBMITTED"}:
        return {
            "action": "WAIT",
            "reason_code": "MODAL_WORKER_ALREADY_SUBMITTED",
            "event_sha256": event_sha256,
            "projected_job_cost_usd": projected_cost,
        }
    return {
        "action": "RUN_NEW",
        "reason_code": "NEW_APPROVED_DATA_OR_CODE_EVENT",
        "event_sha256": event_sha256,
        "projected_job_cost_usd": projected_cost,
    }


def write_json_atomic(path: str | Path, payload: Mapping[str, Any]) -> None:
    destination = Path(path).expanduser().absolute()
    if destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents):
        raise ModalRuntimeError("MODAL_STATE_PATH_SYMLINK_REJECTED")
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(dict(payload), stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
