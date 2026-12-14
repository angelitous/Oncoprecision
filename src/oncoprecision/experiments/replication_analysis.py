"""Preregistered continuous-endpoint aggregation for verified replication campaigns.

E0.19 separates execution-count summaries from scientific inference. A result is
inferential only when every planned replicate has a distinct, predeclared unit
identity and a signed unit-assignment artifact linked to unit-specific evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any, Iterable

from scipy.stats import t as student_t

from oncoprecision.experiments.registry import ExperimentManifest, canonical_sha256
from oncoprecision.experiments.replication import ReplicationCampaign

ANALYSIS_SCHEMA_VERSION = "1.0"
_PLAN_FIELDS = {
    "schema_version",
    "analysis_id",
    "experiment_id",
    "data_scope",
    "replication_unit_type",
    "replication_unit_definition",
    "target_replicates",
    "minimum_replicates",
    "stopping_rule",
    "missingness_policy",
    "primary_endpoint_id",
    "endpoint_unit",
    "estimand",
    "confidence_level",
    "interval_method",
    "replicate_units",
}
_UNIT_TYPES = {
    "RESEARCH_COHORT": "INDEPENDENT_PATIENT_COHORT",
    "PHANTOM_MEASUREMENTS": "INDEPENDENT_ACQUISITION_BLOCK",
}
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ASSIGNMENT_FIELDS = {
    "schema_version",
    "experiment_id",
    "manifest_sha256",
    "run_id",
    "replicate_id",
    "replication_unit_type",
    "unit_id_sha256",
    "unit_evidence_artifact_ids",
    "assignment_basis",
}


class ReplicationAnalysisError(ValueError):
    """Raised when a preregistered analysis or verified observation is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ReplicationAnalysisError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _strict_json_bytes(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ReplicationAnalysisError("NONFINITE_JSON_VALUE")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReplicationAnalysisError("JSON_DOCUMENT_INVALID") from exc
    if not isinstance(value, dict):
        raise ReplicationAnalysisError("JSON_ROOT_MUST_BE_OBJECT")
    return value


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _safe_artifact_path(run_root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise ReplicationAnalysisError("REPLICATION_ARTIFACT_PATH_INVALID")
    path = PurePosixPath(relative)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ReplicationAnalysisError("REPLICATION_ARTIFACT_PATH_INVALID")
    root = run_root.resolve(strict=True)
    candidate = run_root.joinpath(*path.parts)
    cursor = run_root
    for part in path.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ReplicationAnalysisError("REPLICATION_ARTIFACT_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ReplicationAnalysisError("REPLICATION_ARTIFACT_PATH_ESCAPES_RUN_ROOT") from exc
    if not resolved.is_file():
        raise ReplicationAnalysisError("REPLICATION_ARTIFACT_NOT_REGULAR_FILE")
    return resolved


@dataclass(frozen=True)
class ReplicationAnalysisPlan:
    """Strict, content-addressed statistical analysis plan frozen in the experiment bundle."""

    payload: dict[str, Any]
    sha256: str

    @classmethod
    def from_file(cls, path: str | Path) -> "ReplicationAnalysisPlan":
        try:
            raw = Path(path).read_bytes()
        except OSError as exc:
            raise ReplicationAnalysisError("ANALYSIS_PLAN_UNREADABLE") from exc
        payload = _strict_json_bytes(raw)
        plan = cls(payload=payload, sha256=_sha256_bytes(raw))
        plan.validate()
        return plan

    def validate(self) -> None:
        value = self.payload
        if not isinstance(value, dict) or set(value) != _PLAN_FIELDS:
            raise ReplicationAnalysisError("ANALYSIS_PLAN_SCHEMA_INVALID")
        if value["schema_version"] != ANALYSIS_SCHEMA_VERSION:
            raise ReplicationAnalysisError("ANALYSIS_PLAN_VERSION_UNSUPPORTED")
        if not isinstance(value["analysis_id"], str) or not _SLUG_RE.fullmatch(value["analysis_id"]):
            raise ReplicationAnalysisError("ANALYSIS_ID_INVALID")
        if not isinstance(value["experiment_id"], str) or not _SLUG_RE.fullmatch(value["experiment_id"]):
            raise ReplicationAnalysisError("EXPERIMENT_ID_INVALID")
        if not isinstance(value["data_scope"], str) or value["data_scope"] not in _UNIT_TYPES:
            raise ReplicationAnalysisError("INFERENTIAL_DATA_SCOPE_UNSUPPORTED")
        if not isinstance(value["replication_unit_type"], str) or value["replication_unit_type"] != _UNIT_TYPES[value["data_scope"]]:
            raise ReplicationAnalysisError("REPLICATION_UNIT_TYPE_SCOPE_MISMATCH")
        if (
            not isinstance(value["replication_unit_definition"], str)
            or len(value["replication_unit_definition"].strip()) < 24
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_DEFINITION_INSUFFICIENT")
        for key in ("target_replicates", "minimum_replicates"):
            if (
                not isinstance(value[key], int)
                or isinstance(value[key], bool)
                or not 3 <= value[key] <= 100
            ):
                raise ReplicationAnalysisError(f"{key.upper()}_OUT_OF_RANGE")
        if value["minimum_replicates"] > value["target_replicates"]:
            raise ReplicationAnalysisError("MINIMUM_REPLICATES_EXCEED_TARGET")
        if value["stopping_rule"] != "FIXED_N":
            raise ReplicationAnalysisError("STOPPING_RULE_NOT_SUPPORTED")
        if value["missingness_policy"] != "FAIL_CLOSED":
            raise ReplicationAnalysisError("MISSINGNESS_POLICY_NOT_SUPPORTED")
        if value["estimand"] != "UNWEIGHTED_MEAN_OF_REPLICATE_ESTIMATES":
            raise ReplicationAnalysisError("ESTIMAND_NOT_SUPPORTED")
        if value["interval_method"] != "STUDENT_T":
            raise ReplicationAnalysisError("INTERVAL_METHOD_NOT_SUPPORTED")
        if (
            not isinstance(value["primary_endpoint_id"], str)
            or not _SLUG_RE.fullmatch(value["primary_endpoint_id"])
        ):
            raise ReplicationAnalysisError("PRIMARY_ENDPOINT_ID_INVALID")
        if not isinstance(value["endpoint_unit"], str) or not value["endpoint_unit"].strip():
            raise ReplicationAnalysisError("ENDPOINT_UNIT_INVALID")
        confidence = value["confidence_level"]
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            raise ReplicationAnalysisError("CONFIDENCE_LEVEL_OUT_OF_RANGE")
        try:
            confidence_value = float(confidence)
        except (OverflowError, ValueError) as exc:
            raise ReplicationAnalysisError("CONFIDENCE_LEVEL_OUT_OF_RANGE") from exc
        if not math.isfinite(confidence_value) or not 0 < confidence_value < 1:
            raise ReplicationAnalysisError("CONFIDENCE_LEVEL_OUT_OF_RANGE")
        units = value["replicate_units"]
        if not isinstance(units, list) or len(units) != value["target_replicates"]:
            raise ReplicationAnalysisError("REPLICATE_UNIT_INVENTORY_MISMATCH")
        seen_ids: set[str] = set()
        seen_digests: set[str] = set()
        for index, item in enumerate(units, start=1):
            if not isinstance(item, dict) or set(item) != {"replicate_id", "unit_id_sha256"}:
                raise ReplicationAnalysisError("REPLICATE_UNIT_SCHEMA_INVALID")
            expected_id = f"replicate-{index:03d}"
            digest = item["unit_id_sha256"]
            if item["replicate_id"] != expected_id:
                raise ReplicationAnalysisError("REPLICATE_UNIT_ORDINAL_INVALID")
            if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
                raise ReplicationAnalysisError("REPLICATE_UNIT_DIGEST_INVALID")
            if expected_id in seen_ids or digest in seen_digests:
                raise ReplicationAnalysisError("REPLICATE_UNITS_NOT_UNIQUE")
            seen_ids.add(expected_id)
            seen_digests.add(digest)


@dataclass(frozen=True)
class ReplicateObservation:
    """One verified estimate from one planned independent replication unit."""

    replicate_id: str
    unit_id_sha256: str
    value: float
    unit: str
    method: str
    result_report_sha256: str


def aggregate_continuous_replicates(
    plan: ReplicationAnalysisPlan,
    observations: Iterable[ReplicateObservation],
) -> dict[str, Any]:
    """Estimate the unweighted mean across independent replicate-level estimates.

    The within-run endpoint sample_size is deliberately not accepted as a weight.
    Failed attempts are not observations; callers pass at most one successful
    outcome for each logical replicate slot.
    """
    plan.validate()
    expected = {
        item["replicate_id"]: item["unit_id_sha256"]
        for item in plan.payload["replicate_units"]
    }
    received: dict[str, ReplicateObservation] = {}
    for observation in observations:
        if not isinstance(observation, ReplicateObservation):
            raise ReplicationAnalysisError("OBSERVATION_TYPE_INVALID")
        if observation.replicate_id not in expected:
            raise ReplicationAnalysisError("UNPLANNED_REPLICATE_ID")
        if observation.replicate_id in received:
            raise ReplicationAnalysisError("DUPLICATE_REPLICATE_OBSERVATION")
        if observation.unit_id_sha256 != expected[observation.replicate_id]:
            raise ReplicationAnalysisError("REPLICATION_UNIT_ID_MISMATCH")
        if not isinstance(observation.value, (int, float)) or isinstance(
            observation.value, bool
        ):
            raise ReplicationAnalysisError("ENDPOINT_VALUE_NOT_FINITE_NUMERIC")
        try:
            numeric_value = float(observation.value)
        except (OverflowError, ValueError) as exc:
            raise ReplicationAnalysisError("ENDPOINT_VALUE_NOT_FINITE_NUMERIC") from exc
        if not math.isfinite(numeric_value):
            raise ReplicationAnalysisError("ENDPOINT_VALUE_NOT_FINITE_NUMERIC")
        if observation.unit != plan.payload["endpoint_unit"]:
            raise ReplicationAnalysisError("ENDPOINT_UNIT_MISMATCH")
        if not isinstance(observation.method, str) or not observation.method.strip():
            raise ReplicationAnalysisError("ENDPOINT_METHOD_INVALID")
        if not isinstance(observation.result_report_sha256, str) or not _SHA256_RE.fullmatch(
            observation.result_report_sha256
        ):
            raise ReplicationAnalysisError("RESULT_REPORT_DIGEST_INVALID")
        received[observation.replicate_id] = observation

    missing = sorted(set(expected) - set(received))
    if missing:
        raise ReplicationAnalysisError(
            "MISSING_REPLICATES_FAIL_CLOSED:" + ",".join(missing)
        )
    ordered = [received[f"replicate-{index:03d}"] for index in range(1, len(expected) + 1)]
    values = [float(item.value) for item in ordered]
    if len(values) < plan.payload["minimum_replicates"]:
        raise ReplicationAnalysisError("REPLICATES_BELOW_PREREGISTERED_MINIMUM")
    methods = {item.method for item in ordered}
    if len(methods) != 1:
        raise ReplicationAnalysisError("ENDPOINT_METHOD_HETEROGENEITY")
    try:
        mean_value = math.fsum(values) / len(values)
        standard_deviation = math.sqrt(
            math.fsum((value - mean_value) ** 2 for value in values)
            / (len(values) - 1)
        )
        standard_error = standard_deviation / math.sqrt(len(values))
        degrees_of_freedom = len(values) - 1
        alpha = 1.0 - float(plan.payload["confidence_level"])
        critical_value = float(student_t.ppf(1.0 - alpha / 2.0, degrees_of_freedom))
        margin = critical_value * standard_error
    except (OverflowError, ValueError) as exc:
        raise ReplicationAnalysisError("ENDPOINT_AGGREGATION_NUMERIC_OVERFLOW") from exc
    lower = mean_value - margin
    upper = mean_value + margin
    if not all(
        math.isfinite(item)
        for item in (
            mean_value, standard_deviation, standard_error, critical_value,
            margin, lower, upper,
        )
    ):
        raise ReplicationAnalysisError("ENDPOINT_AGGREGATION_NUMERIC_OVERFLOW")
    zero_variance = standard_deviation == 0.0
    return {
        "status": "ESTIMATED",
        "endpoint_id": plan.payload["primary_endpoint_id"],
        "estimand": plan.payload["estimand"],
        "aggregation": "UNWEIGHTED_MEAN_OF_REPLICATE_ESTIMATES",
        "n_independent_replicates": len(values),
        "replication_unit_type": plan.payload["replication_unit_type"],
        "endpoint_unit": plan.payload["endpoint_unit"],
        "endpoint_method": next(iter(methods)),
        "mean": mean_value,
        "sample_standard_deviation_between_replicates": standard_deviation,
        "standard_error_between_replicates": standard_error,
        "degrees_of_freedom": degrees_of_freedom,
        "confidence_level": float(plan.payload["confidence_level"]),
        "confidence_interval": {
            "method": "TWO_SIDED_STUDENT_T",
            "lower": mean_value - margin,
            "upper": mean_value + margin,
        },
        "median": float(sorted(values)[len(values) // 2])
        if len(values) % 2
        else (sorted(values)[len(values) // 2 - 1] + sorted(values)[len(values) // 2]) / 2.0,
        "minimum": min(values),
        "maximum": max(values),
        "zero_between_replicate_variance": zero_variance,
        "quality_flags": (
            ["ZERO_BETWEEN_REPLICATE_VARIANCE_CI_DEGENERATE"] if zero_variance else []
        ),
        "input_result_reports": [
            {
                "replicate_id": item.replicate_id,
                "result_report_sha256": item.result_report_sha256,
            }
            for item in ordered
        ],
        "limitations": [
            "The interval describes variation between preregistered independent replicate-level estimates, not within-run sampling uncertainty.",
            "The Student-t interval assumes independent replicate units and an approximately normal sampling distribution of the replicate-level estimates.",
            "Independence is supported by preregistered unit declarations and signed assignment/evidence receipts; cryptographic verification alone cannot establish scientific independence.",
            "No weighting by within-run sample_size is performed; pooled-observation estimands require a separate preregistered method.",
            "Only one primary continuous endpoint is inferential in schema 1.0; secondary endpoints and multiplicity-adjusted analyses are not implemented.",
        ],
    }


def _read_verified_report(
    campaign: ReplicationCampaign,
    attempt: dict[str, Any],
) -> tuple[dict[str, Any], Path]:
    _, _, run_root = campaign._attempt_registry(attempt)
    report_path = campaign.root / attempt["report_relpath"]
    try:
        resolved_root = run_root.resolve(strict=True)
        lexical_report = Path(os.path.abspath(report_path))
        lexical_relative = lexical_report.relative_to(Path(os.path.abspath(run_root)))
        if not lexical_relative.parts:
            raise ReplicationAnalysisError("RESULT_REPORT_PATH_INVALID")
        cursor = run_root
        for part in lexical_relative.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ReplicationAnalysisError("RESULT_REPORT_SYMLINK_REJECTED")
        resolved_report = report_path.resolve(strict=True)
        resolved_report.relative_to(resolved_root)
        raw = resolved_report.read_bytes()
    except ReplicationAnalysisError:
        raise
    except (OSError, ValueError) as exc:
        raise ReplicationAnalysisError("RESULT_REPORT_UNREADABLE") from exc
    if _sha256_bytes(raw) != attempt.get("result_report_sha256"):
        raise ReplicationAnalysisError("RESULT_REPORT_DIGEST_MISMATCH")
    return _strict_json_bytes(raw), run_root


def _synthetic_summary(
    campaign: ReplicationCampaign,
    verification: dict[str, Any],
    completed: list[dict[str, Any]],
) -> dict[str, Any]:
    reports = [
        _read_verified_report(campaign, attempt)[0]
        for attempt in completed
    ]
    endpoint_ids = sorted({
        item.get("endpoint_id")
        for report in reports
        for item in report.get("endpoint_results", [])
        if isinstance(item, dict) and isinstance(item.get("endpoint_id"), str)
    })
    consistency: list[dict[str, Any]] = []
    for endpoint_id in endpoint_ids:
        values: list[Any] = []
        units: set[str] = set()
        statuses: list[str] = []
        for report in reports:
            result = next(
                (
                    item for item in report.get("endpoint_results", [])
                    if item.get("endpoint_id") == endpoint_id
                ),
                None,
            )
            if result is None:
                statuses.append("MISSING")
                continue
            statuses.append(str(result.get("status")))
            if result.get("status") == "ESTIMATED":
                values.append(result.get("value"))
                units.add(str(result.get("unit")))
        serial = {
            json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
            for value in values
        }
        consistency.append({
            "endpoint_id": endpoint_id,
            "completed_report_count": len(reports),
            "estimated_count": len(values),
            "distinct_value_count": len(serial),
            "all_estimated_values_identical": (
                len(values) == len(reports) and len(serial) == 1 and len(units) == 1
            ),
            "units_consistent": len(units) <= 1,
            "status_counts": {status: statuses.count(status) for status in sorted(set(statuses))},
            "interpretation": "DESCRIPTIVE_EXECUTION_REPEATABILITY_ONLY",
        })
    attempt_records = verification.get("attempts", [])
    attempt_statuses = [item.get("status", "UNKNOWN") for item in attempt_records]
    attempt_status_counts = {
        status: attempt_statuses.count(status)
        for status in sorted(set(attempt_statuses))
    }
    latest_by_replicate: dict[str, dict[str, Any]] = {}
    for item in attempt_records:
        replicate_id = item.get("replicate_id")
        if not isinstance(replicate_id, str):
            continue
        current = latest_by_replicate.get(replicate_id)
        if current is None or item.get("attempt_number", 0) > current.get("attempt_number", 0):
            latest_by_replicate[replicate_id] = item
    failed_latest = sum(item.get("status") == "FAILED" for item in latest_by_replicate.values())
    required_slots = verification.get("replicate_count_required", 0)
    missing_slots = max(0, required_slots - len(latest_by_replicate))
    return {
        "status": "DESCRIPTIVE_ONLY",
        "inferential_status": "BLOCKED_SYNTHETIC_SOFTWARE_REPETITIONS",
        "campaign_id": verification.get("campaign_id"),
        "experiment_id": verification.get("experiment_id"),
        "replicate_count_completed": verification.get("replicate_count_completed", 0),
        "replicate_count_required": required_slots,
        "replicate_slots_observed": len(latest_by_replicate),
        "replicate_slots_with_latest_failed_attempt": failed_latest,
        "missing_replicate_slots": missing_slots,
        "attempt_count": verification.get("attempt_count", 0),
        "retry_attempt_count": sum(
            isinstance(item.get("attempt_number"), int) and item["attempt_number"] > 1
            for item in attempt_records
        ),
        "attempt_status_counts": attempt_status_counts,
        "recovery_required_count": len(verification.get("recovery_required", [])),
        "verification_required_count": len(verification.get("verification_required", [])),
        "endpoint_consistency": consistency,
        "campaign_event_count": verification.get("event_count"),
        "limitations": [
            "The enabled synthetic runner declares randomness_used=false and uses manifest-fixed seeds.",
            "Repeated executions of the same synthetic software contract are not independent scientific observations or stochastic model replicates.",
            "No sample mean, standard deviation, confidence interval, p-value or population inference is computed for this scope.",
            "This report is an operational repeatability summary only; it is not model, diagnostic, clinical or physical validation.",
        ],
    }


def analyze_replication_campaign(
    *,
    campaign_dir: str | Path,
    manifest_path: str | Path,
    trust_store_path: str | Path,
    analysis_plan_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify an E0.18 campaign and produce either a synthetic summary or a CI.

    For scientific scopes, the JSON analysis plan must be the exact statistical
    analysis plan whose raw-byte SHA-256 is frozen in the experiment manifest.
    Every completed replicate must contain a signed replication-unit assignment
    artifact plus at least one signed artifact carrying its unit-specific input.
    """
    manifest = ExperimentManifest.from_file(manifest_path)
    campaign = ReplicationCampaign(campaign_dir)
    verification = campaign.verify(trust_store_path=trust_store_path)
    if (
        verification.get("experiment_id") != manifest.experiment_id
        or verification.get("manifest_sha256") != manifest.sha256
    ):
        return {
            "status": "NOT_VALID",
            "errors": ["CAMPAIGN_MANIFEST_IDENTITY_MISMATCH"],
        }
    if verification.get("status") != "PASS":
        return {
            "status": "ANALYSIS_NOT_READY",
            "campaign_verification_status": verification.get("status"),
            "campaign_id": verification.get("campaign_id"),
            "errors": verification.get("errors", []),
            "recovery_required": verification.get("recovery_required", []),
            "verification_required": verification.get("verification_required", []),
            "limitations": [
                "Scientific aggregation is blocked until the full campaign and current signed evidence verify.",
            ],
        }

    plan_payload, events = campaign._load()
    attempts, state_errors = campaign._derive_state(plan_payload, events)
    if state_errors:
        return {"status": "NOT_VALID", "errors": state_errors}
    latest_by_replicate: dict[str, dict[str, Any]] = {}
    for attempt in attempts.values():
        current = latest_by_replicate.get(attempt["replicate_id"])
        if current is None or attempt["attempt_number"] > current["attempt_number"]:
            latest_by_replicate[attempt["replicate_id"]] = attempt
    completed = sorted(
        (item for item in latest_by_replicate.values() if item["status"] == "COMPLETED"),
        key=lambda item: item["replicate_index"],
    )

    if manifest.payload["data_scope"] == "SYNTHETIC_SOFTWARE_FIXTURES":
        summary = _synthetic_summary(campaign, verification, completed)
        return {
            **summary,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": plan_payload["bundle_sha256"],
            "campaign_verification_status": verification["status"],
            "evidence_files_reverified": verification.get("evidence_files_reverified") is True,
        }

    if analysis_plan_path is None:
        return {
            "status": "ANALYSIS_PLAN_REQUIRED",
            "errors": ["FROZEN_STATISTICAL_ANALYSIS_PLAN_REQUIRED"],
        }
    analysis_plan = ReplicationAnalysisPlan.from_file(analysis_plan_path)
    if analysis_plan.sha256 != manifest.payload["statistical_analysis_plan_sha256"]:
        return {
            "status": "NOT_VALID",
            "errors": ["ANALYSIS_PLAN_HASH_DOES_NOT_MATCH_MANIFEST"],
        }
    if (
        analysis_plan.payload["experiment_id"] != manifest.experiment_id
        or analysis_plan.payload["data_scope"] != manifest.payload["data_scope"]
        or plan_payload["max_replicates"] != analysis_plan.payload["target_replicates"]
        or analysis_plan.payload["primary_endpoint_id"] != manifest.payload["primary_endpoint_id"]
    ):
        return {
            "status": "NOT_VALID",
            "errors": ["ANALYSIS_PLAN_MANIFEST_OR_CAMPAIGN_MISMATCH"],
        }
    if len(completed) != analysis_plan.payload["target_replicates"]:
        return {
            "status": "ANALYSIS_INCOMPLETE",
            "completed_replicates": len(completed),
            "target_replicates": analysis_plan.payload["target_replicates"],
            "missingness_policy": analysis_plan.payload["missingness_policy"],
            "limitations": [
                "The preregistered fixed-N, fail-closed policy prohibits inferential analysis with missing replicate slots.",
            ],
        }

    expected_units = {
        item["replicate_id"]: item["unit_id_sha256"]
        for item in analysis_plan.payload["replicate_units"]
    }
    observations: list[ReplicateObservation] = []
    for attempt in completed:
        report, run_root = _read_verified_report(campaign, attempt)
        artifacts = report.get("artifacts")
        if not isinstance(artifacts, list):
            raise ReplicationAnalysisError("RESULT_ARTIFACT_INVENTORY_INVALID")
        assignment_records = [
            item for item in artifacts
            if isinstance(item, dict) and item.get("artifact_id") == "replication-unit-assignment"
        ]
        if len(assignment_records) != 1:
            raise ReplicationAnalysisError("REPLICATION_UNIT_ASSIGNMENT_ARTIFACT_REQUIRED")
        assignment_record = assignment_records[0]
        if (
            assignment_record.get("role") != "replication-unit-assignment"
            or assignment_record.get("media_type") != "application/json"
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_ASSIGNMENT_ARTIFACT_INVALID")
        assignment_path = _safe_artifact_path(run_root, assignment_record.get("path"))
        assignment_raw = assignment_path.read_bytes()
        if (
            _sha256_bytes(assignment_raw) != assignment_record.get("sha256")
            or len(assignment_raw) != assignment_record.get("byte_size")
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_ASSIGNMENT_DIGEST_MISMATCH")
        assignment = _strict_json_bytes(assignment_raw)
        if set(assignment) != _ASSIGNMENT_FIELDS:
            raise ReplicationAnalysisError("REPLICATION_UNIT_ASSIGNMENT_SCHEMA_INVALID")
        replicate_id = attempt["replicate_id"]
        if (
            assignment["schema_version"] != ANALYSIS_SCHEMA_VERSION
            or assignment["experiment_id"] != manifest.experiment_id
            or assignment["manifest_sha256"] != manifest.sha256
            or assignment["run_id"] != attempt["run_id"]
            or assignment["replicate_id"] != replicate_id
            or assignment["replication_unit_type"] != analysis_plan.payload["replication_unit_type"]
            or assignment["unit_id_sha256"] != expected_units.get(replicate_id)
            or not isinstance(assignment["assignment_basis"], str)
            or len(assignment["assignment_basis"].strip()) < 24
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_ASSIGNMENT_BINDING_MISMATCH")
        evidence_ids = assignment["unit_evidence_artifact_ids"]
        if (
            not isinstance(evidence_ids, list)
            or not evidence_ids
            or any(not isinstance(item, str) for item in evidence_ids)
            or len(evidence_ids) != len(set(evidence_ids))
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_EVIDENCE_INVENTORY_INVALID")
        by_artifact_id = {
            item.get("artifact_id"): item
            for item in artifacts
            if isinstance(item, dict) and isinstance(item.get("artifact_id"), str)
        }
        if any(
            item not in by_artifact_id or item == "replication-unit-assignment"
            for item in evidence_ids
        ):
            raise ReplicationAnalysisError("REPLICATION_UNIT_EVIDENCE_ARTIFACT_MISSING")
        endpoint = next(
            (
                item for item in report.get("endpoint_results", [])
                if isinstance(item, dict)
                and item.get("endpoint_id") == analysis_plan.payload["primary_endpoint_id"]
            ),
            None,
        )
        if endpoint is None or endpoint.get("status") != "ESTIMATED":
            raise ReplicationAnalysisError("PRIMARY_ENDPOINT_MISSING_OR_NOT_EVALUABLE")
        observations.append(
            ReplicateObservation(
                replicate_id=replicate_id,
                unit_id_sha256=assignment["unit_id_sha256"],
                value=endpoint.get("value"),
                unit=endpoint.get("unit"),
                method=endpoint.get("method"),
                result_report_sha256=attempt["result_report_sha256"],
            )
        )

    estimate = aggregate_continuous_replicates(analysis_plan, observations)
    report = {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "status": "INFERENTIAL_ESTIMATE_READY",
        "analysis_id": analysis_plan.payload["analysis_id"],
        "analysis_plan_sha256": analysis_plan.sha256,
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": plan_payload["bundle_sha256"],
        "campaign_id": plan_payload["campaign_id"],
        "campaign_event_head_sha256": events[-1]["event_sha256"],
        "campaign_verification_status": verification["status"],
        "evidence_files_reverified": True,
        "estimate": estimate,
        "independence_status": "PREREGISTERED_AND_SIGNED_UNIT_ASSIGNMENTS_VERIFIED",
        "independence_boundary": (
            "Distinct unit hashes and signed unit-specific artifacts are checked. "
            "The scientific adequacy of the declared independence basis still requires protocol review."
        ),
        "multiple_comparisons": "PRIMARY_ENDPOINT_ONLY; SECONDARY_ENDPOINTS_NOT_INFERRED",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "analysis_report_sha256": None,
    }
    report["analysis_report_sha256"] = canonical_sha256(
        {key: value for key, value in report.items() if key != "analysis_report_sha256"}
    )
    return report
