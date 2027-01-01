"""No-cash, credit-gated Lightning AI execution policy for ARTOS.

This module never reads Lightning credentials or creates a cloud job. It validates
the operator's current dashboard-reported promotional credit balance and builds a
finite, single-worker T4 job plan. Provider-side pay-as-you-go must remain impossible:
the launch adapter requires an explicit no-payment-method attestation.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping


class LightningRuntimeError(ValueError):
    """Raised when a Lightning job would exceed the no-cash policy."""


_ALLOWED_DATA_CLASSIFICATIONS = {"SYNTHETIC_ONLY", "PUBLIC_DEIDENTIFIED"}
_POLICY_FIELDS = {
    "schema_version",
    "provider",
    "execution_enabled",
    "billing_mode",
    "data_classification",
    "contains_phi",
    "verified_free_credits_usd",
    "t4_hourly_cost_ceiling_usd",
    "max_job_seconds",
    "max_cost_per_job_usd",
    "max_jobs_per_event",
    "max_concurrent_jobs",
    "interruptible",
    "max_run_attempts",
    "no_payment_method_confirmed",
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
_SHA256_LENGTH = 64
_DEFAULT_T4_HOURLY_USD = 0.55
_COST_SAFETY_FACTOR = 1.5


def _canonical_json_sha256(payload: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise LightningRuntimeError("LIGHTNING_CANONICAL_JSON_INVALID") from exc
    return hashlib.sha256(encoded).hexdigest()


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == _SHA256_LENGTH
        and all(character in "0123456789abcdef" for character in value)
    )


def load_json_object(path: str | Path, reason: str) -> dict[str, Any]:
    requested = Path(path).expanduser().absolute()
    if requested.is_symlink() or any(parent.is_symlink() for parent in requested.parents):
        raise LightningRuntimeError(reason + "_SYMLINK_REJECTED")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        output: dict[str, Any] = {}
        for key, value in pairs:
            if key in output:
                raise LightningRuntimeError(reason + "_DUPLICATE_KEY")
            output[key] = value
        return output

    try:
        value = json.loads(
            requested.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                LightningRuntimeError(reason + "_NONFINITE_NUMBER")
            ),
        )
    except LightningRuntimeError:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise LightningRuntimeError(reason + "_INVALID") from exc
    if not isinstance(value, dict):
        raise LightningRuntimeError(reason + "_MUST_BE_OBJECT")
    return value


def validate_lightning_policy(policy: Mapping[str, Any]) -> dict[str, Any]:
    if set(policy) != _POLICY_FIELDS:
        raise LightningRuntimeError("LIGHTNING_POLICY_FIELDS_INVALID")
    if policy.get("schema_version") != "1.0" or policy.get("provider") != "lightning":
        raise LightningRuntimeError("LIGHTNING_POLICY_SCHEMA_UNSUPPORTED")
    if not isinstance(policy.get("execution_enabled"), bool):
        raise LightningRuntimeError("LIGHTNING_EXECUTION_FLAG_INVALID")
    if policy.get("contains_phi") is not False:
        raise LightningRuntimeError("LIGHTNING_PHI_DATA_PROHIBITED")
    if policy.get("data_classification") not in _ALLOWED_DATA_CLASSIFICATIONS:
        raise LightningRuntimeError("LIGHTNING_DATA_CLASSIFICATION_PROHIBITED")
    if policy.get("billing_mode") != "NO_PAYMENT_METHOD":
        raise LightningRuntimeError("LIGHTNING_NO_CASH_BILLING_MODE_REQUIRED")
    if policy.get("no_payment_method_confirmed") is not True:
        raise LightningRuntimeError("LIGHTNING_PAYMENT_METHOD_MUST_NOT_BE_ON_FILE")
    if policy.get("interruptible") is not True:
        raise LightningRuntimeError("LIGHTNING_INTERRUPTIBLE_JOB_REQUIRED")
    if policy.get("max_run_attempts") != 1:
        raise LightningRuntimeError("LIGHTNING_PROVIDER_RETRIES_MUST_BE_DISABLED")
    if policy.get("max_concurrent_jobs") != 1:
        raise LightningRuntimeError("LIGHTNING_SINGLE_CONCURRENT_JOB_REQUIRED")

    numeric = (
        "verified_free_credits_usd",
        "t4_hourly_cost_ceiling_usd",
        "max_cost_per_job_usd",
    )
    for field in numeric:
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise LightningRuntimeError("LIGHTNING_POLICY_" + field.upper() + "_INVALID")
        if not math.isfinite(float(value)) or float(value) < 0:
            raise LightningRuntimeError("LIGHTNING_POLICY_" + field.upper() + "_INVALID")

    integer = (
        ("max_job_seconds", 60, 4 * 60 * 60),
        ("max_jobs_per_event", 1, 2),
    )
    for field, minimum, maximum in integer:
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise LightningRuntimeError("LIGHTNING_POLICY_" + field.upper() + "_INVALID")

    approval = policy.get("operator_approval_reference")
    if not isinstance(approval, str) or not approval.strip():
        raise LightningRuntimeError("LIGHTNING_OPERATOR_APPROVAL_REFERENCE_REQUIRED")

    if policy["execution_enabled"]:
        if policy["verified_free_credits_usd"] <= 0:
            raise LightningRuntimeError("LIGHTNING_FREE_CREDITS_NOT_VERIFIED")
        if policy["t4_hourly_cost_ceiling_usd"] < _DEFAULT_T4_HOURLY_USD:
            raise LightningRuntimeError("LIGHTNING_T4_COST_CEILING_TOO_LOW")
        if policy["max_cost_per_job_usd"] <= 0:
            raise LightningRuntimeError("LIGHTNING_JOB_BUDGET_MUST_BE_POSITIVE")
        if policy["max_cost_per_job_usd"] > policy["verified_free_credits_usd"]:
            raise LightningRuntimeError("LIGHTNING_JOB_BUDGET_EXCEEDS_VERIFIED_FREE_CREDITS")
        projected = (
            policy["t4_hourly_cost_ceiling_usd"]
            * policy["max_job_seconds"]
            / 3600.0
            * _COST_SAFETY_FACTOR
        )
        if projected > policy["max_cost_per_job_usd"]:
            raise LightningRuntimeError("LIGHTNING_PROJECTED_COST_EXCEEDS_JOB_CAP")
        if projected > policy["verified_free_credits_usd"]:
            raise LightningRuntimeError("LIGHTNING_PROJECTED_COST_EXCEEDS_FREE_CREDITS")
    return dict(policy)


def validate_input_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    if set(manifest) != _MANIFEST_FIELDS:
        raise LightningRuntimeError("LIGHTNING_INPUT_MANIFEST_FIELDS_INVALID")
    if manifest.get("schema_version") != "1.0":
        raise LightningRuntimeError("LIGHTNING_INPUT_MANIFEST_SCHEMA_UNSUPPORTED")
    if manifest.get("approval_status") != "APPROVED":
        raise LightningRuntimeError("LIGHTNING_INPUTS_NOT_APPROVED")
    if manifest.get("contains_phi") is not False:
        raise LightningRuntimeError("LIGHTNING_PHI_DATA_PROHIBITED")
    classification = manifest.get("data_classification")
    if classification not in _ALLOWED_DATA_CLASSIFICATIONS:
        raise LightningRuntimeError("LIGHTNING_DATA_CLASSIFICATION_PROHIBITED")
    for field in ("dataset_id", "dataset_version", "source_license", "authorization_reference"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            raise LightningRuntimeError("LIGHTNING_INPUT_" + field.upper() + "_INVALID")
    if not _is_sha256(manifest.get("dataset_manifest_sha256")):
        raise LightningRuntimeError("LIGHTNING_DATASET_MANIFEST_SHA256_INVALID")
    if classification == "PUBLIC_DEIDENTIFIED":
        privacy = manifest.get("privacy_review_reference")
        if not isinstance(privacy, str) or not privacy.strip():
            raise LightningRuntimeError("LIGHTNING_PUBLIC_DATA_PRIVACY_REVIEW_REQUIRED")
    elif manifest.get("privacy_review_reference") not in {"", "NOT_APPLICABLE"}:
        raise LightningRuntimeError("LIGHTNING_SYNTHETIC_PRIVACY_REFERENCE_INVALID")
    return dict(manifest)


def hash_source_tree(source_root: str | Path) -> str:
    root = Path(source_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise LightningRuntimeError("LIGHTNING_SOURCE_ROOT_INVALID")
    excluded = {
        ".git", ".venv", "venv", "__pycache__", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", "node_modules", ".oncoprecision",
    }
    allowed = {".py", ".json", ".toml", ".yaml", ".yml", ".ps1", ".sh"}
    candidates: list[Path] = []
    for path in root.rglob("*"):
        if path.is_symlink():
            raise LightningRuntimeError("LIGHTNING_SOURCE_TREE_SYMLINK_REJECTED")
        if not path.is_file() or path.suffix.lower() not in allowed:
            continue
        relative = path.relative_to(root)
        if any(part in excluded for part in relative.parts):
            continue
        if relative.parts and relative.parts[0] in {"data", "datasets", "artifacts", "outputs", "cache"}:
            continue
        candidates.append(path)
    if not candidates:
        raise LightningRuntimeError("LIGHTNING_SOURCE_TREE_EMPTY")
    digest = hashlib.sha256()
    for path in sorted(candidates, key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def build_event_fingerprint(
    manifest: Mapping[str, Any],
    *,
    config_path: str | Path,
    source_root: str | Path,
) -> str:
    validated = validate_input_manifest(manifest)
    requested = Path(config_path).expanduser().absolute()
    if requested.is_symlink() or any(parent.is_symlink() for parent in requested.parents):
        raise LightningRuntimeError("LIGHTNING_CONFIG_SYMLINK_REJECTED")
    config = requested.resolve(strict=True)
    if not config.is_file():
        raise LightningRuntimeError("LIGHTNING_SUPERVISOR_CONFIG_INVALID")
    event = {
        "dataset_id": validated["dataset_id"],
        "dataset_version": validated["dataset_version"],
        "dataset_manifest_sha256": validated["dataset_manifest_sha256"],
        "data_classification": validated["data_classification"],
        "authorization_reference": validated["authorization_reference"],
        "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
        "source_tree_sha256": hash_source_tree(source_root),
    }
    return _canonical_json_sha256(event)


def plan_job(
    policy: Mapping[str, Any],
    manifest: Mapping[str, Any],
    state: Mapping[str, Any],
    *,
    config_path: str | Path,
    source_root: str | Path,
) -> dict[str, Any]:
    validated_policy = validate_lightning_policy(policy)
    validated_manifest = validate_input_manifest(manifest)
    if validated_policy["data_classification"] != validated_manifest["data_classification"]:
        raise LightningRuntimeError("LIGHTNING_POLICY_DATA_CLASSIFICATION_MISMATCH")
    event = build_event_fingerprint(
        validated_manifest,
        config_path=config_path,
        source_root=source_root,
    )
    if not validated_policy["execution_enabled"]:
        return {"action": "BLOCKED", "reason_code": "LIGHTNING_GPU_EXECUTION_DISABLED", "event_sha256": event}

    previous_event = state.get("event_sha256")
    previous_status = state.get("last_status")
    attempts = state.get("attempts_for_event", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise LightningRuntimeError("LIGHTNING_SCHEDULER_ATTEMPT_STATE_INVALID")
    projected_cost = (
        validated_policy["t4_hourly_cost_ceiling_usd"]
        * validated_policy["max_job_seconds"]
        / 3600.0
        * _COST_SAFETY_FACTOR
    )
    if projected_cost > validated_policy["verified_free_credits_usd"]:
        return {"action": "BLOCKED", "reason_code": "LIGHTNING_FREE_CREDITS_INSUFFICIENT", "event_sha256": event, "projected_cost_usd": projected_cost}

    same_event = previous_event == event
    if same_event and previous_status in {"COMPLETED", "NO_WORK"}:
        return {"action": "NOOP", "reason_code": "NO_NEW_APPROVED_DATA_OR_CODE_EVENT", "event_sha256": event}
    if same_event and previous_status in {"SUBMITTING", "RUNNING", "SUBMITTED"}:
        return {"action": "WAIT", "reason_code": "LIGHTNING_JOB_ALREADY_SUBMITTED", "event_sha256": event}
    if same_event and previous_status == "RECOVERABLE":
        if attempts >= validated_policy["max_jobs_per_event"]:
            return {"action": "BLOCKED", "reason_code": "LIGHTNING_MAX_JOBS_PER_EVENT_REACHED", "event_sha256": event}
        return {"action": "RETRY_RECOVERABLE", "reason_code": "VERIFIED_CHECKPOINT_RETRY", "event_sha256": event, "projected_cost_usd": projected_cost}
    if same_event and previous_status == "BLOCKED":
        prior_reason = state.get("last_reason_code")
        recoverable_credit_blocks = {
            "LIGHTNING_GPU_EXECUTION_DISABLED",
            "LIGHTNING_FREE_CREDITS_INSUFFICIENT",
        }
        if prior_reason in recoverable_credit_blocks:
            return {
                "action": "RUN_NEW",
                "reason_code": "PREVIOUS_CREDIT_BLOCK_RESOLVED",
                "event_sha256": event,
                "projected_cost_usd": projected_cost,
            }
        return {"action": "NOOP", "reason_code": "PREVIOUS_GOVERNANCE_BLOCK_REQUIRES_NEW_EVENT", "event_sha256": event}
    return {
        "action": "RUN_NEW",
        "reason_code": "NEW_APPROVED_DATA_OR_CODE_EVENT",
        "event_sha256": event,
        "projected_cost_usd": projected_cost,
    }


def write_json_atomic(path: str | Path, payload: Mapping[str, Any]) -> None:
    destination = Path(path).expanduser().absolute()
    if destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents):
        raise LightningRuntimeError("LIGHTNING_STATE_PATH_SYMLINK_REJECTED")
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
