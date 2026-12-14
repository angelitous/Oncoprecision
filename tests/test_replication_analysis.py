"""Adversarial and statistical tests for E0.19 replication analysis."""
from __future__ import annotations

import hashlib
import json
import math

import pytest
from scipy.stats import t as student_t

from oncoprecision.experiments.replication_analysis import (
    ReplicateObservation,
    ReplicationAnalysisError,
    ReplicationAnalysisPlan,
    aggregate_continuous_replicates,
)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write_plan(tmp_path, **overrides):
    payload = {
        "schema_version": "1.0",
        "analysis_id": "continuous-primary-analysis",
        "experiment_id": "research-dqe-study",
        "data_scope": "RESEARCH_COHORT",
        "replication_unit_type": "INDEPENDENT_PATIENT_COHORT",
        "replication_unit_definition": (
            "Disjoint patient-level cohorts with no patient overlap across replicate slots."
        ),
        "target_replicates": 4,
        "minimum_replicates": 3,
        "stopping_rule": "FIXED_N",
        "missingness_policy": "FAIL_CLOSED",
        "primary_endpoint_id": "primary-sensitivity",
        "endpoint_unit": "ratio",
        "estimand": "UNWEIGHTED_MEAN_OF_REPLICATE_ESTIMATES",
        "confidence_level": 0.95,
        "interval_method": "STUDENT_T",
        "replicate_units": [
            {"replicate_id": f"replicate-{index:03d}", "unit_id_sha256": _digest(f"unit-{index}")}
            for index in range(1, 5)
        ],
    }
    payload.update(overrides)
    path = tmp_path / "analysis-plan.json"
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    return path, payload


def _observations(plan, values=(0.70, 0.75, 0.80, 0.85)):
    expected = {
        item["replicate_id"]: item["unit_id_sha256"]
        for item in plan.payload["replicate_units"]
    }
    return [
        ReplicateObservation(
            replicate_id=f"replicate-{index:03d}",
            unit_id_sha256=expected[f"replicate-{index:03d}"],
            value=value,
            unit="ratio",
            method="predeclared-threshold-v1",
            result_report_sha256=_digest(f"report-{index}"),
        )
        for index, value in enumerate(values, start=1)
    ]


def test_student_t_interval_uses_between_replicate_variance(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    result = aggregate_continuous_replicates(plan, _observations(plan))

    values = [0.70, 0.75, 0.80, 0.85]
    mean = sum(values) / len(values)
    sample_sd = math.sqrt(sum((value - mean) ** 2 for value in values) / 3)
    critical = float(student_t.ppf(0.975, 3))
    margin = critical * sample_sd / math.sqrt(4)

    assert result["status"] == "ESTIMATED"
    assert result["n_independent_replicates"] == 4
    assert result["mean"] == pytest.approx(mean)
    assert result["sample_standard_deviation_between_replicates"] == pytest.approx(sample_sd)
    assert result["confidence_interval"]["lower"] == pytest.approx(mean - margin)
    assert result["confidence_interval"]["upper"] == pytest.approx(mean + margin)
    assert result["degrees_of_freedom"] == 3
    assert "within-run sampling uncertainty" in result["limitations"][0]


def test_plan_requires_unique_preregistered_independent_units(tmp_path):
    path, payload = _write_plan(tmp_path)
    duplicated = [dict(item) for item in payload["replicate_units"]]
    duplicated[1]["unit_id_sha256"] = duplicated[0]["unit_id_sha256"]
    path, _ = _write_plan(tmp_path, replicate_units=duplicated)
    with pytest.raises(ReplicationAnalysisError, match="REPLICATE_UNITS_NOT_UNIQUE"):
        ReplicationAnalysisPlan.from_file(path)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("stopping_rule", "INTERIM_LOOK", "STOPPING_RULE_NOT_SUPPORTED"),
        ("missingness_policy", "AVAILABLE_CASE", "MISSINGNESS_POLICY_NOT_SUPPORTED"),
        ("interval_method", "NORMAL_Z", "INTERVAL_METHOD_NOT_SUPPORTED"),
        ("estimand", "POOLED_OBSERVATIONS", "ESTIMAND_NOT_SUPPORTED"),
        ("minimum_replicates", 2, "MINIMUM_REPLICATES_OUT_OF_RANGE"),
    ],
)
def test_plan_rejects_unimplemented_or_unpreregistered_methods(
    tmp_path, field, value, error
):
    path, _ = _write_plan(tmp_path, **{field: value})
    with pytest.raises(ReplicationAnalysisError, match=error):
        ReplicationAnalysisPlan.from_file(path)


def test_plan_rejects_synthetic_test_cases_as_inferential_units(tmp_path):
    path, _ = _write_plan(
        tmp_path,
        data_scope="SYNTHETIC_SOFTWARE_FIXTURES",
        replication_unit_type="SYNTHETIC_TEST_CASE",
    )
    with pytest.raises(ReplicationAnalysisError, match="INFERENTIAL_DATA_SCOPE_UNSUPPORTED"):
        ReplicationAnalysisPlan.from_file(path)


def test_missing_slots_fail_closed_and_never_shrink_the_planned_n(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    observations = _observations(plan)[:-1]
    with pytest.raises(ReplicationAnalysisError, match="MISSING_REPLICATES_FAIL_CLOSED"):
        aggregate_continuous_replicates(plan, observations)


def test_retry_attempts_cannot_be_passed_as_independent_observations(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    observations = _observations(plan)
    observations.append(observations[0])
    with pytest.raises(ReplicationAnalysisError, match="DUPLICATE_REPLICATE_OBSERVATION"):
        aggregate_continuous_replicates(plan, observations)


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"value": True}, "ENDPOINT_VALUE_NOT_FINITE_NUMERIC"),
        ({"value": float("nan")}, "ENDPOINT_VALUE_NOT_FINITE_NUMERIC"),
        ({"unit": "percent"}, "ENDPOINT_UNIT_MISMATCH"),
        ({"unit_id_sha256": _digest("other-unit")}, "REPLICATION_UNIT_ID_MISMATCH"),
        ({"result_report_sha256": "not-a-hash"}, "RESULT_REPORT_DIGEST_INVALID"),
    ],
)
def test_observation_rejects_invalid_values_and_bindings(tmp_path, changes, error):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    observations = _observations(plan)
    observations[0] = ReplicateObservation(
        **{
            **observations[0].__dict__,
            **changes,
        }
    )
    with pytest.raises(ReplicationAnalysisError, match=error):
        aggregate_continuous_replicates(plan, observations)


def test_observations_must_use_the_same_endpoint_method(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    observations = _observations(plan)
    observations[-1] = ReplicateObservation(
        **{
            **observations[-1].__dict__,
            "method": "different-estimator",
        }
    )
    with pytest.raises(ReplicationAnalysisError, match="ENDPOINT_METHOD_HETEROGENEITY"):
        aggregate_continuous_replicates(plan, observations)


def test_zero_between_replicate_variance_is_explicitly_flagged(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    result = aggregate_continuous_replicates(
        plan, _observations(plan, values=(0.8, 0.8, 0.8, 0.8))
    )
    assert result["zero_between_replicate_variance"] is True
    assert result["quality_flags"] == ["ZERO_BETWEEN_REPLICATE_VARIANCE_CI_DEGENERATE"]
    assert result["confidence_interval"]["lower"] == result["mean"]
    assert result["confidence_interval"]["upper"] == result["mean"]



def test_extreme_integer_confidence_level_is_rejected_without_overflow(tmp_path):
    path, _ = _write_plan(tmp_path, confidence_level=10**400)
    with pytest.raises(ReplicationAnalysisError, match="CONFIDENCE_LEVEL_OUT_OF_RANGE"):
        ReplicationAnalysisPlan.from_file(path)


def test_extreme_integer_endpoint_is_rejected_without_overflow(tmp_path):
    path, _ = _write_plan(tmp_path)
    plan = ReplicationAnalysisPlan.from_file(path)
    observations = _observations(plan)
    observations[0] = ReplicateObservation(
        **{
            **observations[0].__dict__,
            "value": 10**400,
        }
    )
    with pytest.raises(ReplicationAnalysisError, match="ENDPOINT_VALUE_NOT_FINITE_NUMERIC"):
        aggregate_continuous_replicates(plan, observations)

def test_strict_plan_json_rejects_duplicate_keys(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema_version":"1.0","schema_version":"1.0"}', encoding="utf-8")
    with pytest.raises(ReplicationAnalysisError, match="DUPLICATE_JSON_KEY"):
        ReplicationAnalysisPlan.from_file(path)
