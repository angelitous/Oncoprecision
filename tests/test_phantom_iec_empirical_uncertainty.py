from dataclasses import replace
import json

import numpy as np
import pytest

from oncoprecision.contracts import QCStatus
from oncoprecision.phantom.dqe import DQEFrequencyAxis
from oncoprecision.phantom.iec_empirical_uncertainty import (
    IECEmpiricalCorrelationState,
    IECEmpiricalDQECurve,
    IECEmpiricalMTFInput,
    IECEmpiricalNPSLevelInput,
    IECEmpiricalUncertaintyConfig,
    IECEmpiricalUncertaintyState,
    IECDQEExperimentalBlock,
    analyze_iec_dqe_empirical_uncertainty,
)


MULTIPLIERS = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
FREQUENCIES = (0.0, 1.0, 2.0, 3.0)


def make_block(index: int) -> IECDQEExperimentalBlock:
    horizontal_mtf = IECEmpiricalMTFInput(
        axis=DQEFrequencyAxis.HORIZONTAL,
        acquisition_sequence_index=8,
        frequency_cycles_per_mm=FREQUENCIES,
        mtf=(
            1.0,
            0.86 + 0.003 * index,
            0.66 + 0.004 * index,
            0.43 + 0.005 * index,
        ),
        artifact_reference=f"artifact://mtf-h-{index}",
        artifact_sha256=f"{index * 100 + 1:064x}",
        exposure_setting_reference=f"nps-setting-{index}-1",
        stp_calibration_reference=f"stp-calibration-{index}",
        detector_calibration_state_reference="detector-cal-state-01",
        flat_field_correction_reference="ffc-method-01",
        image_pipeline_id="iec-pipeline-01",
    )
    vertical_mtf = IECEmpiricalMTFInput(
        axis=DQEFrequencyAxis.VERTICAL,
        acquisition_sequence_index=9,
        frequency_cycles_per_mm=FREQUENCIES,
        mtf=(
            1.0,
            0.84 + 0.004 * index,
            0.63 + 0.005 * index,
            0.40 + 0.006 * index,
        ),
        artifact_reference=f"artifact://mtf-v-{index}",
        artifact_sha256=f"{index * 100 + 2:064x}",
        exposure_setting_reference=f"nps-setting-{index}-1",
        stp_calibration_reference=f"stp-calibration-{index}",
        detector_calibration_state_reference="detector-cal-state-01",
        flat_field_correction_reference="ffc-method-01",
        image_pipeline_id="iec-pipeline-01",
    )
    levels = []
    for level_index, multiplier in enumerate(MULTIPLIERS):
        nps_scale = 1.0 + 0.002 * index + 0.0002 * index * level_index
        levels.append(IECEmpiricalNPSLevelInput(
            exposure_multiplier=multiplier,
            acquisition_sequence_index=((level_index * 3 + index) % 7) + 1,
            frequency_horizontal_cycles_per_mm=FREQUENCIES,
            nps_out_horizontal=tuple(
                value * nps_scale
                for value in (0.40, 0.80, 1.20, 1.80)
            ),
            frequency_vertical_cycles_per_mm=FREQUENCIES,
            nps_out_vertical=tuple(
                value * nps_scale * 1.03
                for value in (0.43, 0.84, 1.25, 1.87)
            ),
            kad_ugy=80.0 * multiplier * (1.0 + 0.004 * index),
            kad_measurement_reference=f"kad-{index}-{level_index}",
            kad_exposure_level_reference=f"nps-level-{index}-{multiplier:g}",
            kad_acquisition_setting_reference=f"nps-setting-{index}-{multiplier:g}",
            nps_exposure_level_reference=f"nps-level-{index}-{multiplier:g}",
            nps_acquisition_setting_reference=f"nps-setting-{index}-{multiplier:g}",
            nps_artifact_references=(
                f"artifact://nps-{index}-{level_index}-a",
                f"artifact://nps-{index}-{level_index}-b",
            ),
            nps_artifact_sha256=(
                f"{index * 10000 + level_index * 2 + 1000:064x}",
                f"{index * 10000 + level_index * 2 + 1001:064x}",
            ),
            stp_calibration_reference=f"stp-calibration-{index}",
            detector_calibration_state_reference="detector-cal-state-01",
            flat_field_correction_reference="ffc-method-01",
            image_pipeline_id="iec-pipeline-01",
        ))

    return IECDQEExperimentalBlock(
        block_reference=f"repeat-block-{index}",
        session_reference=f"session-{index}",
        acquired_at=f"2026-01-{index + 1:02d}T10:00:00+00:00",
        facility_reference="facility-01",
        scanner_profile_id="scanner-profile-01",
        operator_reference="operator-01",
        phantom_reference="phantom-01",
        protocol_reference="iec-dqe-protocol-v1",
        fixed_setup_reference="fixed-setup-v1",
        beam_quality_reference="beam-quality-28kVp-W-Rh",
        spectrum_reference="spectrum-reference-v1",
        first_hvl_mm_al=0.74 + 0.0001 * index,
        first_hvl_measurement_reference=f"hvl-measurement-{index}",
        detector_calibration_state_reference="detector-cal-state-01",
        flat_field_correction_reference="ffc-method-01",
        flat_field_correction_applied=True,
        image_pipeline_id="iec-pipeline-01",
        dosimeter_calibration_reference="dosimeter-certificate-01",
        detector_plane_correction_reference="detector-plane-correction-v1",
        detector_plane_measurement_position_reference="detector-plane-position-01",
        stp_calibration_reference=f"stp-calibration-{index}",
        stp_calibration_artifact_references=tuple(
            f"artifact://stp-{index}-{calibration_index}"
            for calibration_index in range(3)
        ),
        stp_calibration_artifact_sha256=tuple(
            f"{index * 100000 + calibration_index + 50000:064x}"
            for calibration_index in range(3)
        ),
        stp_slope_pixel_value_per_ugy=5.0 + 0.01 * index,
        stp_intercept_pixel_value=100.0 + 0.2 * index,
        stp_response_r_squared=0.999,
        snr_in_squared_per_mm2_per_ugy=1200.0 * (1.0 + 0.006 * index),
        snr_in_squared_calculation_reference="snr-in-squared-method-v1",
        snr_in_squared_uncertainty_reference="snr-in-squared-budget-v1",
        environment_reference=f"environment-{index}",
        horizontal_mtf=horizontal_mtf,
        vertical_mtf=vertical_mtf,
        nps_levels=tuple(levels),
    )


def make_blocks(count: int = 8):
    return tuple(make_block(index) for index in range(count))


def make_config(**overrides):
    values = {
        "study_id": "iec-dqe-repeat-study-01",
        "minimum_independent_blocks": 5,
        "monte_carlo_draws": 2500,
        "random_seed": 12345,
        "zero_variance_tolerance": 1e-14,
        "first_order_comparison_tolerance_percent": None,
        "reference_first_hvl_mm_al": 0.74035,
        "first_hvl_relative_tolerance_percent": 0.10,
    }
    values.update(overrides)
    return IECEmpiricalUncertaintyConfig(**values)


def test_empirical_uncertainty_estimates_fourteen_repeat_block_curves():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())

    assert result.state is IECEmpiricalUncertaintyState.ESTIMATED
    assert result.independent_block_count == 8
    assert len(result.curves) == 14
    assert {item.exposure_multiplier for item in result.curves} == set(MULTIPLIERS)
    assert {item.axis for item in result.curves} == {
        DQEFrequencyAxis.HORIZONTAL,
        DQEFrequencyAxis.VERTICAL,
    }
    assert all(isinstance(item, IECEmpiricalDQECurve) for item in result.curves)
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_zero_variance_mtf_at_dc_has_covariance_but_no_fabricated_correlation():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    dc = curve.bins[0]

    assert dc.frequency_cycles_per_mm == 0.0
    assert dc.correlation_state is IECEmpiricalCorrelationState.UNDEFINED_ZERO_VARIANCE
    assert dc.unestimable_components == ("MTF",)
    assert dc.relative_correlation_matrix is None
    assert dc.relative_covariance_matrix is not None
    assert np.asarray(dc.relative_covariance_matrix)[0, 0] == pytest.approx(0.0)
    assert dc.first_order_relative_standard_uncertainty is not None


def test_stp_slope_and_intercept_correlate_with_paired_dqe_components():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    dc = curve.bins[0]
    nonzero = curve.bins[1]

    assert dc.stp_slope_correlation_state == "PARTIALLY_ESTIMABLE"
    assert dc.stp_slope_pearson_correlations[0] is None
    assert dc.stp_intercept_pearson_correlations[0] is None
    assert nonzero.stp_slope_correlation_state == "ESTIMABLE"
    assert nonzero.stp_intercept_correlation_state == "ESTIMABLE"
    assert all(value is not None for value in nonzero.stp_slope_pearson_correlations)
    assert all(value is not None for value in nonzero.stp_intercept_pearson_correlations)


def test_nonzero_frequency_empirical_pearson_matrix_is_symmetric_and_unit_diagonal():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    curve = next(
        item for item in result.curves
        if item.exposure_multiplier == 1.0
        and item.axis is DQEFrequencyAxis.HORIZONTAL
    )
    covariance_bin = curve.bins[1]

    assert covariance_bin.correlation_state is IECEmpiricalCorrelationState.ESTIMABLE
    matrix = np.asarray(covariance_bin.relative_correlation_matrix)
    assert matrix.shape == (4, 4)
    assert np.allclose(matrix, matrix.T)
    assert np.allclose(np.diag(matrix), 1.0)
    assert np.linalg.eigvalsh(matrix).min() >= -1e-10


def test_paired_block_monte_carlo_is_reproducible_and_returns_empirical_quantiles():
    first = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    second = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    first_bin = first.curves[0].bins[2]
    second_bin = second.curves[0].bins[2]

    assert first_bin.monte_carlo_mean_dqe == pytest.approx(
        second_bin.monte_carlo_mean_dqe
    )
    assert first_bin.monte_carlo_standard_uncertainty == pytest.approx(
        second_bin.monte_carlo_standard_uncertainty
    )
    assert first_bin.empirical_q025_dqe <= first_bin.empirical_median_dqe
    assert first_bin.empirical_median_dqe <= first_bin.empirical_q975_dqe
    assert first_bin.monte_carlo_standard_uncertainty > 0
    assert first_bin.first_order_relative_standard_uncertainty is not None


def test_declared_tolerance_classifies_first_order_vs_monte_carlo_difference():
    result = analyze_iec_dqe_empirical_uncertainty(
        make_blocks(),
        make_config(first_order_comparison_tolerance_percent=0.0),
    )
    states = {
        item.comparison_state
        for curve in result.curves
        for item in curve.bins
    }

    assert "NOT_ASSESSED" not in states
    assert states <= {
        "FIRST_ORDER_WITHIN_DECLARED_TOLERANCE",
        "FIRST_ORDER_DIFFERS_FROM_MONTE_CARLO",
        "INDETERMINATE_ZERO_FIRST_ORDER_UNCERTAINTY",
    }


def test_no_declared_tolerance_keeps_nonlinearity_decision_unassessed():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())

    assert all(
        item.comparison_state == "NOT_ASSESSED"
        for curve in result.curves
        for item in curve.bins
    )


def test_reusing_one_stp_calibration_across_repeat_blocks_abstains():
    blocks = list(make_blocks())
    blocks[1] = replace(
        blocks[1],
        stp_calibration_reference=blocks[0].stp_calibration_reference,
    )

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert any(
        "distinct STP calibration" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_missing_exposure_level_abstains():
    blocks = list(make_blocks())
    blocks[0] = replace(blocks[0], nps_levels=blocks[0].nps_levels[:-1])

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE


def test_nps_frequency_mismatch_across_repeats_abstains_without_interpolation():
    blocks = list(make_blocks())
    level = blocks[2].nps_levels[0]
    changed = replace(
        level,
        frequency_horizontal_cycles_per_mm=(0.0, 0.9, 2.0, 3.0),
        frequency_vertical_cycles_per_mm=(0.0, 0.9, 2.0, 3.0),
    )
    blocks[2] = replace(
        blocks[2],
        nps_levels=(changed,) + blocks[2].nps_levels[1:],
    )

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "frequency grids must be invariant" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_shared_dosimeter_calibration_is_fixed_and_reported_as_type_b_limit():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    payload = json.loads(json.dumps(result.to_dict()))

    assert payload["common_sources"]["dosimeter_calibration_reference"] == (
        "dosimeter-certificate-01"
    )
    assert any(
        "Type B" in item for item in payload["limitations"]
    )
    assert payload["gum_coverage_interval_claim"] is False


def test_source_artifacts_cannot_be_reused_between_independent_blocks():
    blocks = list(make_blocks())
    reused = replace(
        blocks[1].horizontal_mtf,
        artifact_reference=blocks[0].horizontal_mtf.artifact_reference,
        artifact_sha256=blocks[0].horizontal_mtf.artifact_sha256,
    )
    blocks[1] = replace(blocks[1], horizontal_mtf=reused)

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "must be unique across every repeat block" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_minimum_number_of_independent_blocks_cannot_be_lowered_below_five():
    result = analyze_iec_dqe_empirical_uncertainty(
        make_blocks(),
        make_config(minimum_independent_blocks=4),
    )

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "at least five" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_within_session_replicates_are_not_counted_as_independent_blocks():
    blocks = list(make_blocks())
    blocks[1] = replace(blocks[1], session_reference=blocks[0].session_reference)

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "distinct independent session" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )




def test_randomized_nps_exposure_order_is_recorded_and_must_be_complete():
    result = analyze_iec_dqe_empirical_uncertainty(make_blocks(), make_config())
    assert result.state is IECEmpiricalUncertaintyState.ESTIMATED

    blocks = list(make_blocks())
    levels = list(blocks[0].nps_levels)
    levels[1] = replace(
        levels[1],
        acquisition_sequence_index=levels[0].acquisition_sequence_index,
    )
    blocks[0] = replace(blocks[0], nps_levels=tuple(levels))

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())
    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "unique, gap-free acquisition sequence" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_first_hvl_outside_declared_beam_quality_tolerance_abstains():
    blocks = list(make_blocks())
    blocks[3] = replace(blocks[3], first_hvl_mm_al=0.80)

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "first HVL is outside" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_first_hvl_reference_and_tolerance_are_mandatory():
    result = analyze_iec_dqe_empirical_uncertainty(
        make_blocks(),
        make_config(reference_first_hvl_mm_al=None),
    )

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "reference first-HVL" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_stp_calibration_requires_three_distinct_source_artifacts_and_hashes():
    blocks = list(make_blocks())
    blocks[0] = replace(
        blocks[0],
        stp_calibration_artifact_references=("stp-a", "stp-b"),
        stp_calibration_artifact_sha256=("a" * 64, "b" * 64),
    )

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "at least three distinct source artifacts" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_stp_artifacts_cannot_be_reused_across_independent_blocks():
    blocks = list(make_blocks())
    blocks[1] = replace(
        blocks[1],
        stp_calibration_artifact_references=(
            blocks[0].stp_calibration_artifact_references[0],
            "unique-stp-second",
            "unique-stp-third",
        ),
        stp_calibration_artifact_sha256=(
            blocks[0].stp_calibration_artifact_sha256[0],
            "c" * 64,
            "d" * 64,
        ),
    )

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
    assert any(
        "must be unique across every repeat block" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )

def test_non_positive_nps_out_is_rejected():
    blocks = list(make_blocks())
    level = blocks[0].nps_levels[0]
    changed = replace(
        level,
        nps_out_horizontal=(0.4, 0.0, 1.2, 1.8),
    )
    blocks[0] = replace(
        blocks[0],
        nps_levels=(changed,) + blocks[0].nps_levels[1:],
    )

    result = analyze_iec_dqe_empirical_uncertainty(blocks, make_config())

    assert result.state is IECEmpiricalUncertaintyState.NOT_EVALUABLE
