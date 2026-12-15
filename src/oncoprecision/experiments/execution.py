"""Hash-verified result evidence contracts for preregistered experiments.

This module validates outputs produced by a pathway-specific runner. It does not
train models, create labels, infer reference standards, or claim scientific validity.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import os
import re
from typing import Any
from datetime import datetime

from oncoprecision.experiments.registry import ExperimentManifest, canonical_sha256

RESULT_SCHEMA_VERSION = "1.0"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PATH_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_FORBIDDEN_KEYS = {
    "patientid", "patientinternalid", "patientidentifier", "patientname",
    "subjectid", "subjectidentifier", "studyinstanceuid", "studyinternalid",
    "seriesinstanceuid", "seriesinternalid", "sopinstanceuid", "instanceinternalid",
    "originaluid", "originalinstanceuid", "originalstudyuid", "originalseriesuid",
    "dicomuid", "accessionnumber", "medicalrecordnumber", "mrn", "hmackey",
    "secret", "password", "apikey", "absolutepath", "localpath", "datapath",
    "sourcepath", "imagepath", "datasetpath", "dicompath", "inputdir",
    "sourcedir", "filepath", "directory", "folder",
}
_REPORT_FIELDS = {
    "schema_version", "experiment_id", "run_id", "manifest_sha256",
    "bundle_sha256", "execution_context_sha256", "data_scope", "protocol_sha256",
    "dataset_manifest_sha256", "split_manifest_sha256", "split_audit_sha256",
    "preprocessing_sha256", "config_sha256", "statistical_analysis_plan_sha256",
    "code_commit_sha", "code_tree_sha", "runtime", "random_seeds",
    "started_utc", "finished_utc", "result_status", "endpoint_results",
    "artifacts", "limitations",
}
_ENDPOINT_FIELDS = {
    "endpoint_id", "status", "value", "unit", "sample_size", "method",
    "reference_standard_id", "uncertainty", "limitations",
}
_ARTIFACT_FIELDS = {
    "artifact_id", "role", "path", "media_type", "sha256", "byte_size",
}


class ExperimentResultError(ValueError):
    """Raised when an experiment result report or its evidence is invalid."""


def _strict_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ExperimentResultError("RESULT_JSON_DUPLICATE_KEY")
            value[key] = item
        return value

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ExperimentResultError("RESULT_JSON_NONFINITE_VALUE")
            ),
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ExperimentResultError("RESULT_JSON_UNREADABLE") from exc
    if not isinstance(value, dict):
        raise ExperimentResultError("RESULT_SCHEMA_INVALID")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _aware_timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ExperimentResultError("RESULT_TIMESTAMP_INVALID")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExperimentResultError("RESULT_TIMESTAMP_INVALID") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ExperimentResultError("RESULT_TIMESTAMP_INVALID")
    return parsed


def _safe_relative_path(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ExperimentResultError("RESULT_ARTIFACT_PATH_INVALID")
    segments = value.split("/")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or any(part in {"", ".", ".."} for part in segments)
        or not posix.parts
        or tuple(segments) != posix.parts
        or any(not _PATH_PART_RE.fullmatch(part) for part in posix.parts)
    ):
        raise ExperimentResultError("RESULT_ARTIFACT_PATH_INVALID")
    return posix


def _reject_sensitive_keys(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if normalized in _FORBIDDEN_KEYS:
                raise ExperimentResultError("RESULT_SENSITIVE_METADATA_FORBIDDEN")
            _reject_sensitive_keys(item)
    elif isinstance(value, list):
        for item in value:
            _reject_sensitive_keys(item)


def _resolve_artifact(root: Path, relative: PurePosixPath) -> Path:
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ExperimentResultError("RESULT_ARTIFACT_SYMLINK_FORBIDDEN")
    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ExperimentResultError("RESULT_ARTIFACT_PATH_INVALID") from exc
    if not resolved.is_file():
        raise ExperimentResultError("RESULT_ARTIFACT_NOT_FILE")
    return resolved


def build_execution_context(
    manifest: ExperimentManifest,
    *,
    bundle_sha256: str,
    run_id: str,
    runner: str,
    host_class: str,
    started_utc: str,
    input_snapshot_sha256: str | None = None,
    executor_id: str | None = None,
    executor_key_id: str | None = None,
    trust_store_sha256: str | None = None,
    provenance_nonce: str | None = None,
) -> dict[str, Any]:
    """Create the deterministic run identity payload recorded at RUN_STARTED."""
    manifest.validate()
    if not isinstance(run_id, str) or not _SLUG_RE.fullmatch(run_id):
        raise ExperimentResultError("RUN_ID_INVALID")
    if not isinstance(runner, str) or not _SLUG_RE.fullmatch(runner):
        raise ExperimentResultError("RUNNER_INVALID")
    if not isinstance(host_class, str) or not _SLUG_RE.fullmatch(host_class):
        raise ExperimentResultError("HOST_CLASS_INVALID")
    if not _SHA256_RE.fullmatch(bundle_sha256):
        raise ExperimentResultError("BUNDLE_HASH_INVALID")
    _aware_timestamp(started_utc)
    base = {
        "run_id": run_id,
        "runner": runner,
        "host_class": host_class,
        "bundle_sha256": bundle_sha256,
        "manifest_sha256": manifest.sha256,
        "runtime": manifest.payload["environment"],
        "random_seeds": manifest.payload["random_seeds"],
        "started_utc": started_utc,
    }
    if input_snapshot_sha256 is not None:
        if not isinstance(input_snapshot_sha256, str) or not _SHA256_RE.fullmatch(
            input_snapshot_sha256
        ):
            raise ExperimentResultError("INPUT_SNAPSHOT_HASH_INVALID")
        base["input_snapshot_sha256"] = input_snapshot_sha256
    provenance_values = (
        executor_id, executor_key_id, trust_store_sha256, provenance_nonce
    )
    if any(value is not None for value in provenance_values):
        if (
            input_snapshot_sha256 is None
            or not isinstance(executor_id, str) or not _SLUG_RE.fullmatch(executor_id)
            or not isinstance(executor_key_id, str) or not _SHA256_RE.fullmatch(executor_key_id)
            or not isinstance(trust_store_sha256, str) or not _SHA256_RE.fullmatch(trust_store_sha256)
            or not isinstance(provenance_nonce, str) or not re.fullmatch(r"[0-9a-f]{64}", provenance_nonce)
        ):
            raise ExperimentResultError("PROVENANCE_EXECUTION_CONTEXT_INVALID")
        base.update({
            "executor_id": executor_id,
            "executor_key_id": executor_key_id,
            "trust_store_sha256": trust_store_sha256,
            "provenance_nonce": provenance_nonce,
        })
    return {
        **base,
        "execution_context_sha256": canonical_sha256(base),
    }


def validate_execution_result(
    report_path: str | Path,
    *,
    run_root: str | Path,
    manifest: ExperimentManifest,
    bundle_receipt: dict[str, Any],
    start_receipt: dict[str, Any],
) -> dict[str, Any]:
    """Recompute report/artifact hashes and validate every preregistered endpoint."""
    manifest.validate()
    root = Path(run_root).resolve(strict=True)
    if not root.is_dir():
        raise ExperimentResultError("RESULT_RUN_ROOT_INVALID")
    report_file = Path(report_path)
    report_absolute = Path(os.path.abspath(report_file))
    try:
        report_lexical_relative = report_absolute.relative_to(root)
    except ValueError as exc:
        raise ExperimentResultError("RESULT_REPORT_OUTSIDE_RUN_ROOT") from exc
    if any((root / part).is_symlink() for part in report_lexical_relative.parts):
        raise ExperimentResultError("RESULT_REPORT_SYMLINK_FORBIDDEN")
    try:
        report_resolved = report_absolute.resolve(strict=True)
        report_relative = report_resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ExperimentResultError("RESULT_REPORT_OUTSIDE_RUN_ROOT") from exc

    report = _strict_json(report_resolved)
    expected_report_fields = set(_REPORT_FIELDS)
    if "input_snapshot_sha256" in start_receipt:
        expected_report_fields.add("input_snapshot_sha256")
    if "executor_id" in start_receipt:
        expected_report_fields.update({"executor_id", "executor_key_id", "trust_store_sha256"})
    if set(report) != expected_report_fields:
        raise ExperimentResultError("RESULT_SCHEMA_INVALID")
    _reject_sensitive_keys(report)

    expected = manifest.payload
    checks = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": bundle_receipt.get("bundle_sha256"),
        "execution_context_sha256": start_receipt.get("execution_context_sha256"),
        "data_scope": expected["data_scope"],
        "protocol_sha256": expected["protocol_sha256"],
        "dataset_manifest_sha256": expected["dataset_manifest_sha256"],
        "split_manifest_sha256": expected["split_manifest_sha256"],
        "split_audit_sha256": expected["split_audit_sha256"],
        "preprocessing_sha256": expected["preprocessing_sha256"],
        "config_sha256": expected["config_sha256"],
        "statistical_analysis_plan_sha256": expected["statistical_analysis_plan_sha256"],
        "code_commit_sha": expected["code_commit_sha"],
        "code_tree_sha": expected["code_tree_sha"],
        "runtime": expected["environment"],
        "random_seeds": expected["random_seeds"],
        "run_id": start_receipt.get("run_id"),
        "started_utc": start_receipt.get("started_utc"),
    }
    if "input_snapshot_sha256" in start_receipt:
        checks["input_snapshot_sha256"] = start_receipt["input_snapshot_sha256"]
    if "executor_id" in start_receipt:
        for key in ("executor_id", "executor_key_id", "trust_store_sha256"):
            checks[key] = start_receipt[key]
    if any(report.get(key) != value for key, value in checks.items()):
        raise ExperimentResultError("RESULT_CONTEXT_MISMATCH")

    started = _aware_timestamp(report["started_utc"])
    finished = _aware_timestamp(report["finished_utc"])
    if finished <= started:
        raise ExperimentResultError("RESULT_TIME_ORDER_INVALID")
    if not isinstance(report["run_id"], str) or not _SLUG_RE.fullmatch(report["run_id"]):
        raise ExperimentResultError("RUN_ID_INVALID")

    endpoints = report["endpoint_results"]
    if not isinstance(endpoints, list) or len(endpoints) != len(expected["endpoint_ids"]):
        raise ExperimentResultError("RESULT_ENDPOINT_INVENTORY_MISMATCH")
    endpoint_ids: list[str] = []
    normalized_endpoints: list[dict[str, Any]] = []
    for item in endpoints:
        if not isinstance(item, dict) or set(item) != _ENDPOINT_FIELDS:
            raise ExperimentResultError("RESULT_ENDPOINT_SCHEMA_INVALID")
        endpoint_id = item["endpoint_id"]
        if (
            not isinstance(endpoint_id, str)
            or endpoint_id not in expected["endpoint_ids"]
            or endpoint_id in endpoint_ids
        ):
            raise ExperimentResultError("RESULT_ENDPOINT_INVENTORY_MISMATCH")
        endpoint_ids.append(endpoint_id)
        if item["reference_standard_id"] != expected["reference_standard_id"]:
            raise ExperimentResultError("RESULT_REFERENCE_STANDARD_MISMATCH")
        if (
            not isinstance(item["unit"], str) or not item["unit"].strip()
            or not isinstance(item["method"], str) or not item["method"].strip()
            or not isinstance(item["sample_size"], int)
            or isinstance(item["sample_size"], bool) or item["sample_size"] < 0
            or not isinstance(item["limitations"], list)
            or any(not isinstance(value, str) or not value.strip() for value in item["limitations"])
        ):
            raise ExperimentResultError("RESULT_ENDPOINT_SCHEMA_INVALID")
        status = item["status"]
        value = item["value"]
        if status == "ESTIMATED":
            if (
                value is None
                or isinstance(value, (dict, list))
                or isinstance(value, float) and not math.isfinite(value)
                or item["sample_size"] < 1
                or item["limitations"]
            ):
                raise ExperimentResultError("RESULT_ENDPOINT_VALUE_INVALID")
        elif status == "NOT_EVALUABLE":
            if value is not None or item["sample_size"] != 0 or not item["limitations"]:
                raise ExperimentResultError("RESULT_ENDPOINT_NOT_EVALUABLE_INVALID")
        else:
            raise ExperimentResultError("RESULT_ENDPOINT_STATUS_INVALID")
        uncertainty = item["uncertainty"]
        if uncertainty is not None:
            if (
                not isinstance(uncertainty, dict)
                or set(uncertainty) != {"method", "lower", "upper", "confidence_level"}
                or not isinstance(uncertainty["method"], str)
                or not uncertainty["method"].strip()
                or any(
                    not isinstance(uncertainty[key], (int, float))
                    or isinstance(uncertainty[key], bool)
                    or not math.isfinite(float(uncertainty[key]))
                    for key in ("lower", "upper", "confidence_level")
                )
                or uncertainty["lower"] > uncertainty["upper"]
                or not 0 < uncertainty["confidence_level"] < 1
                or not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not uncertainty["lower"] <= value <= uncertainty["upper"]
            ):
                raise ExperimentResultError("RESULT_UNCERTAINTY_INVALID")
        normalized_endpoints.append(item)
    if set(endpoint_ids) != set(expected["endpoint_ids"]):
        raise ExperimentResultError("RESULT_ENDPOINT_INVENTORY_MISMATCH")

    by_id = {item["endpoint_id"]: item for item in normalized_endpoints}
    primary_id = expected["primary_endpoint_id"]
    if by_id[primary_id]["status"] != "ESTIMATED":
        raise ExperimentResultError("PRIMARY_ENDPOINT_NOT_EVALUATED")
    has_limitations = any(
        item["status"] == "NOT_EVALUABLE" or item["limitations"]
        for item in normalized_endpoints
    ) or bool(report["limitations"])
    expected_status = "COMPLETE_WITH_LIMITATIONS" if has_limitations else "COMPLETE"
    if report["result_status"] != expected_status:
        raise ExperimentResultError("RESULT_COMPLETION_STATUS_MISMATCH")
    if (
        not isinstance(report["limitations"], list)
        or any(not isinstance(value, str) or not value.strip() for value in report["limitations"])
        or expected_status == "COMPLETE_WITH_LIMITATIONS" and not report["limitations"]
    ):
        raise ExperimentResultError("RESULT_LIMITATIONS_INVALID")

    artifacts = report["artifacts"]
    if not isinstance(artifacts, list) or not artifacts:
        raise ExperimentResultError("RESULT_ARTIFACT_INVENTORY_EMPTY")
    artifact_ids: set[str] = set()
    artifact_records: list[dict[str, Any]] = []
    for item in artifacts:
        if not isinstance(item, dict) or set(item) != _ARTIFACT_FIELDS:
            raise ExperimentResultError("RESULT_ARTIFACT_SCHEMA_INVALID")
        artifact_id = item["artifact_id"]
        role = item["role"]
        if (
            not isinstance(artifact_id, str) or not _SLUG_RE.fullmatch(artifact_id)
            or artifact_id in artifact_ids
            or not isinstance(role, str) or not _SLUG_RE.fullmatch(role)
            or not isinstance(item["media_type"], str) or "/" not in item["media_type"]
            or not isinstance(item["sha256"], str) or not _SHA256_RE.fullmatch(item["sha256"])
            or not isinstance(item["byte_size"], int)
            or isinstance(item["byte_size"], bool) or item["byte_size"] < 0
        ):
            raise ExperimentResultError("RESULT_ARTIFACT_SCHEMA_INVALID")
        artifact_ids.add(artifact_id)
        relative = _safe_relative_path(item["path"])
        if relative.as_posix() == report_relative.as_posix():
            raise ExperimentResultError("RESULT_ARTIFACT_SELF_REFERENCE")
        artifact_file = _resolve_artifact(root, relative)
        actual_size = artifact_file.stat().st_size
        actual_hash = sha256_file(artifact_file)
        if actual_size != item["byte_size"] or actual_hash != item["sha256"]:
            raise ExperimentResultError("RESULT_ARTIFACT_HASH_MISMATCH")
        artifact_records.append({
            "artifact_id": artifact_id,
            "artifact_sha256": actual_hash,
            "media_type": item["media_type"],
            "byte_size": actual_size,
            "role": role,
        })

    if "executor_id" in start_receipt:
        required_provenance_artifacts = {
            "execution-attestation": ("execution-provenance-attestation", "execution-attestation.json"),
            "provenance-trust-store": ("execution-provenance-trust-store", "provenance-trust-store.json"),
        }
        for artifact_id, (role, relative_path) in required_provenance_artifacts.items():
            matches = [item for item in artifacts if item["artifact_id"] == artifact_id]
            if len(matches) != 1 or matches[0]["role"] != role or matches[0]["path"] != relative_path:
                raise ExperimentResultError("RESULT_PROVENANCE_ARTIFACT_INVENTORY_INVALID")

    result_bytes_hash = sha256_file(report_resolved)
    artifact_set_sha256 = canonical_sha256(artifacts)
    return {
        "status": "PASS",
        "experiment_id": manifest.experiment_id,
        "run_id": report["run_id"],
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": bundle_receipt["bundle_sha256"],
        "execution_context_sha256": start_receipt["execution_context_sha256"],
        "input_snapshot_sha256": start_receipt.get("input_snapshot_sha256"),
        "executor_id": start_receipt.get("executor_id"),
        "executor_key_id": start_receipt.get("executor_key_id"),
        "trust_store_sha256": start_receipt.get("trust_store_sha256"),
        "execution_attestation_sha256": next(
            (item["sha256"] for item in artifacts if item["artifact_id"] == "execution-attestation"),
            None,
        ),
        "result_report_sha256": result_bytes_hash,
        "result_status": expected_status,
        "endpoint_result_count": len(normalized_endpoints),
        "endpoint_ids": expected["endpoint_ids"],
        "primary_endpoint_id": primary_id,
        "primary_endpoint_status": by_id[primary_id]["status"],
        "artifact_count": len(artifact_records),
        "artifact_records": artifact_records,
        "artifact_set_sha256": artifact_set_sha256,
        "finished_utc": report["finished_utc"],
        "limitations": report["limitations"],
    }
