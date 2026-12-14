import math

import pytest

from oncoprecision.phantom.iec_uncertainty_design import (
    IEC_DQE_ALL_CORRELATION_PAIRS,
    IEC_DQE_MINIMUM_FULL_RANK_BLOCKS,
    IECDQERepeatStudyDesignConfig,
    plan_iec_dqe_repeat_study,
)


def make_config(**overrides):
    values = {
        "study_id": "iec-dqe-design-test",
        "target_absolute_correlation_ci_half_width": 0.20,
        "confidence_level": 0.95,
        "curve_count": 1,
        "frequency_bins_per_curve": 1,
        "correlation_pairs": IEC_DQE_ALL_CORRELATION_PAIRS,
        "familywise_error_control": True,
        "minimum_independent_blocks": 5,
        "maximum_independent_blocks": 10000,
    }
    values.update(overrides)
    return IECDQERepeatStudyDesignConfig(**values)


def test_primary_condition_design_returns_fisher_z_sample_size():
    result = plan_iec_dqe_repeat_study(make_config())

    assert result.estimable is True
    assert result.number_of_pairwise_comparisons == 6
    assert result.planned_independent_blocks > IEC_DQE_MINIMUM_FULL_RANK_BLOCKS
    assert result.achieved_worst_case_absolute_half_width <= 0.20
    assert result.achieved_worst_case_absolute_half_width == pytest.approx(
        math.tanh(
            result.fisher_z_critical_value
            / math.sqrt(result.planned_independent_blocks - 3)
        )
    )
    assert result.per_comparison_confidence_level > result.confidence_level


def test_familywise_control_increases_sample_size_over_unadjusted_intervals():
    adjusted = plan_iec_dqe_repeat_study(
        make_config(familywise_error_control=True)
    )
    unadjusted = plan_iec_dqe_repeat_study(
        make_config(familywise_error_control=False)
    )

    assert adjusted.estimable
    assert unadjusted.estimable
    assert adjusted.planned_independent_blocks > unadjusted.planned_independent_blocks
    assert unadjusted.per_comparison_confidence_level == pytest.approx(0.95)


def test_planning_all_curves_and_frequency_bins_controls_a_larger_family():
    primary = plan_iec_dqe_repeat_study(make_config())
    complete_family = plan_iec_dqe_repeat_study(
        make_config(curve_count=14, frequency_bins_per_curve=128)
    )

    assert complete_family.estimable
    assert complete_family.number_of_pairwise_comparisons == 14 * 128 * 6
    assert complete_family.planned_independent_blocks > primary.planned_independent_blocks


def test_more_stringent_precision_target_requires_more_independent_blocks():
    loose = plan_iec_dqe_repeat_study(
        make_config(target_absolute_correlation_ci_half_width=0.25)
    )
    strict = plan_iec_dqe_repeat_study(
        make_config(target_absolute_correlation_ci_half_width=0.10)
    )

    assert strict.planned_independent_blocks > loose.planned_independent_blocks


def test_minimum_five_blocks_is_only_a_floor_not_automatic_sample_target():
    result = plan_iec_dqe_repeat_study(
        make_config(
            target_absolute_correlation_ci_half_width=0.9999,
            minimum_independent_blocks=IEC_DQE_MINIMUM_FULL_RANK_BLOCKS,
        )
    )

    assert result.planned_independent_blocks == IEC_DQE_MINIMUM_FULL_RANK_BLOCKS


def test_required_sample_size_above_maximum_is_not_silently_capped():
    result = plan_iec_dqe_repeat_study(
        make_config(
            target_absolute_correlation_ci_half_width=0.05,
            maximum_independent_blocks=100,
        )
    )

    assert result.estimable is False
    assert result.planned_independent_blocks is None
    assert any("exceeds configured maximum" in item for item in result.limitations)


@pytest.mark.parametrize(
    "field,value",
    [
        ("study_id", ""),
        ("target_absolute_correlation_ci_half_width", 0.0),
        ("target_absolute_correlation_ci_half_width", 1.0),
        ("confidence_level", 0.5),
        ("confidence_level", 1.0),
        ("curve_count", 0),
        ("frequency_bins_per_curve", 0),
        ("minimum_independent_blocks", 4),
        ("maximum_independent_blocks", 4),
    ],
)
def test_invalid_design_inputs_are_rejected(field, value):
    result = plan_iec_dqe_repeat_study(make_config(**{field: value}))

    assert result.estimable is False
    assert result.planned_independent_blocks is None
    assert result.limitations


def test_duplicate_or_self_correlation_pairs_are_rejected():
    result = plan_iec_dqe_repeat_study(
        make_config(
            correlation_pairs=(
                ("MTF", "K_AD"),
                ("K_AD", "MTF"),
            )
        )
    )

    assert result.estimable is False
    assert any("unique" in item for item in result.limitations)

    result = plan_iec_dqe_repeat_study(
        make_config(correlation_pairs=(("MTF", "MTF"),))
    )
    assert result.estimable is False


def test_no_correlation_pairs_is_rejected():
    result = plan_iec_dqe_repeat_study(
        make_config(correlation_pairs=())
    )

    assert result.estimable is False
