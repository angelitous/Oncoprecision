import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from oncoprecision.contracts import QCStatus
from oncoprecision.phantom.precision import (
    PrecisionAnalysisState,
    PrecisionObservation,
    PrecisionStudyConfig,
    analyze_phantom_precision,
)


def make_config(**overrides):
    values = {
        "study_id": "study-precision-01",
        "facility_reference": "facility-pseudo-01",
        "scanner_profile_id": "scanner-class-01",
        "operator_reference": "operator-pseudo-01",
        "phantom_internal_id": "phantom-01",
        "protocol_id": "IAEA-HHS-47-4.2.10",
        "protocol_version": "2021",
        "metric_name": "local_uniformity",
        "unit": "%",
        "method_reference": "IAEA HHS No. 47 §4.2.10; local procedure v1",
        "image_pipeline_id": "pipeline-for-processing-v1",
        "fixed_setup_reference": "fixed-aec-and-acquisition-setup-v1",
        "repeatability_window_hours": 1.0,
        "minimum_session_separation_hours": 20.0,
    }
    values.update(overrides)
    return PrecisionStudyConfig(**values)


def make_observations(
    offsets=(-2.0, -1.0, 1.0, 2.0),
    residuals=(-1.0, 0.0, 1.0),
):
    records = []
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    index = 0
    for session_index, offset in enumerate(offsets):
        start = origin + timedelta(days=session_index)
        for replicate_index, residual in enumerate(residuals):
            index += 1
            acquired_at = start + timedelta(minutes=15 * replicate_index)
            records.append(PrecisionObservation(
                observation_id=f"observation-{index}",
                session_id=f"session-{session_index + 1}",
                acquired_at=acquired_at.isoformat(),
                value=50.0 + offset + residual,
                measurement_reference=f"measurement-{index}",
                image_artifact_reference=f"phantom-image-{index}",
                image_artifact_sha256=f"{index:064x}",
                environment_reference=f"environment-session-{session_index + 1}",
            ))
    return records


def test_balanced_anova_estimates_repeatability_and_session_components():
    result = analyze_phantom_precision(make_observations(), make_config())

    assert result.state is PrecisionAnalysisState.MEASURED
    assert result.session_count == 4
    assert result.replicates_per_session == 3
    assert result.observation_count == 12
    assert result.grand_mean == pytest.approx(50.0)
    assert result.repeatability_variance == pytest.approx(1.0)
    assert result.repeatability_standard_deviation == pytest.approx(1.0)
    assert result.between_session_variance == pytest.approx(3.0)
    assert result.between_session_standard_deviation == pytest.approx(3.0 ** 0.5)
    assert result.intermediate_precision_variance == pytest.approx(4.0)
    assert result.intermediate_precision_standard_deviation == pytest.approx(2.0)
    assert result.repeatability_cv_percent == pytest.approx(2.0)
    assert result.intermediate_precision_cv_percent == pytest.approx(4.0)
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_precision_metrics_can_be_transferred_to_equipment_qa():
    result = analyze_phantom_precision(make_observations(), make_config())
    measurements = {item.metric_name: item for item in result.to_qa_measurements()}

    assert measurements["repeatability_standard_deviation"].value == pytest.approx(1.0)
    assert measurements["between_session_standard_deviation"].value == pytest.approx(3.0 ** 0.5)
    assert measurements["intermediate_precision_standard_deviation"].value == pytest.approx(2.0)
    assert measurements["repeatability_standard_deviation"].unit == "%"
    assert measurements["repeatability_cv"].unit == "%"


def test_serialization_preserves_scope_and_does_not_claim_acceptance():
    result = analyze_phantom_precision(make_observations(), make_config())
    payload = json.loads(json.dumps(result.to_dict()))

    assert payload["interpretation"] == "WITHIN_FACILITY_TEMPORAL_INTERMEDIATE_PRECISION_ONLY"
    assert payload["equipment_acceptance"] is False
    assert payload["clinical_interpretation"] is False
    assert payload["scope"]["scanner_profile_id"] == "scanner-class-01"
    assert len(payload["sessions"]) == 4


def test_unbalanced_session_replicates_abstain():
    observations = make_observations()
    result = analyze_phantom_precision(observations[:-1], make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert any("same number" in item for item in result.qc_report.checks[0].details["blockers"])


def test_single_session_abstains():
    observations = make_observations(offsets=(0.0,))
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_each_session_requires_at_least_two_replicates():
    observations = make_observations(offsets=(0.0, 1.0), residuals=(0.0,))
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_repeated_source_image_hash_abstains():
    observations = make_observations()
    observations[-1] = replace(
        observations[-1],
        image_artifact_sha256=observations[0].image_artifact_sha256,
    )
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE
    assert any("distinct source image hashes" in item for item in result.qc_report.checks[0].details["blockers"])


def test_invalid_measurement_timestamp_abstains():
    observations = make_observations()
    observations[0] = replace(observations[0], acquired_at="2026-01-01T00:00:00")
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_session_exceeding_repeatability_window_abstains():
    observations = make_observations()
    observations[1] = replace(
        observations[1],
        acquired_at="2026-01-01T03:00:00+00:00",
    )
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_sessions_without_required_separation_abstain():
    observations = make_observations()
    observations[3:] = [
        replace(
            item,
            acquired_at=(
                datetime(2026, 1, 1, 2, tzinfo=timezone.utc)
                + timedelta(minutes=15 * index)
            ).isoformat(),
        )
        for index, item in enumerate(observations[3:])
    ]
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_negative_raw_session_variance_is_reported_and_truncated_not_hidden():
    observations = make_observations(offsets=(0.0, 0.0, 0.0))
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.MEASURED
    assert result.anova is not None
    assert result.anova.between_session_variance_component_raw < 0
    assert result.anova.between_session_variance_component == 0
    assert result.anova.variance_component_truncated_at_zero is True
    assert result.between_session_standard_deviation == 0
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_cv_is_omitted_when_grand_mean_is_zero():
    observations = make_observations(offsets=(-2.0, -1.0, 1.0, 2.0))
    observations = [replace(item, value=item.value - 50.0) for item in observations]
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.MEASURED
    assert result.grand_mean == pytest.approx(0.0)
    assert result.repeatability_cv_percent is None
    assert result.intermediate_precision_cv_percent is None
    assert "repeatability_cv" not in {item.metric_name for item in result.to_qa_measurements()}


def test_non_finite_values_abstain():
    observations = make_observations()
    observations[0] = replace(observations[0], value=float("nan"))
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


@pytest.mark.parametrize(
    "field,value",
    [
        ("scanner_profile_id", ""),
        ("operator_reference", ""),
        ("fixed_setup_reference", ""),
        ("repeatability_window_hours", 0.0),
        ("minimum_session_separation_hours", float("nan")),
    ],
)
def test_incomplete_or_invalid_study_scope_abstains(field, value):
    result = analyze_phantom_precision(
        make_observations(),
        make_config(**{field: value}),
    )

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_missing_artifact_reference_abstains():
    observations = make_observations()
    observations[0] = replace(observations[0], image_artifact_reference="")
    result = analyze_phantom_precision(observations, make_config())

    assert result.state is PrecisionAnalysisState.NOT_EVALUABLE


def test_analysis_does_not_create_measurements_when_not_evaluable():
    result = analyze_phantom_precision(make_observations()[:-1], make_config())

    assert result.to_qa_measurements() == ()
