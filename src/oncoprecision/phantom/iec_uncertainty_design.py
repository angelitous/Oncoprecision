"""Prospective repeat-block design for empirical IEC DQE correlation studies.

The planner is precision-based, not a hypothesis-test power calculation. It
uses the Fisher-z approximation for Pearson correlation with independent
experimental blocks and optional Bonferroni family-wise error control.
"""
from dataclasses import asdict, dataclass
import math
from statistics import NormalDist
from typing import Any


IEC_DQE_DESIGN_METHOD_ID = "ONCOPRECISION-IEC-DQE-REPEAT-STUDY-DESIGN"
IEC_DQE_DESIGN_METHOD_VERSION = "1.0"
IEC_DQE_COMPONENTS = (
    "MTF",
    "SNR_IN_SQUARED",
    "K_AD",
    "NPS_OUT",
)
IEC_DQE_ALL_CORRELATION_PAIRS = (
    ("MTF", "SNR_IN_SQUARED"),
    ("MTF", "K_AD"),
    ("MTF", "NPS_OUT"),
    ("SNR_IN_SQUARED", "K_AD"),
    ("SNR_IN_SQUARED", "NPS_OUT"),
    ("K_AD", "NPS_OUT"),
)
IEC_DQE_MINIMUM_FULL_RANK_BLOCKS = 5


@dataclass(frozen=True)
class IECDQERepeatStudyDesignConfig:
    """Target precision and multiplicity scope for a repeat-block study."""

    study_id: str
    target_absolute_correlation_ci_half_width: float
    confidence_level: float = 0.95
    curve_count: int = 1
    frequency_bins_per_curve: int = 1
    correlation_pairs: tuple[tuple[str, str], ...] = IEC_DQE_ALL_CORRELATION_PAIRS
    familywise_error_control: bool = True
    minimum_independent_blocks: int = IEC_DQE_MINIMUM_FULL_RANK_BLOCKS
    maximum_independent_blocks: int = 10000


@dataclass(frozen=True)
class IECDQERepeatStudyDesignResult:
    method_id: str
    method_version: str
    study_id: str
    estimable: bool
    planned_independent_blocks: int | None
    algebraic_full_rank_floor: int
    target_absolute_correlation_ci_half_width: float
    confidence_level: float
    per_comparison_confidence_level: float
    curve_count: int
    frequency_bins_per_curve: int
    correlation_pairs: tuple[tuple[str, str], ...]
    number_of_pairwise_comparisons: int
    familywise_error_control: bool
    fisher_z_critical_value: float
    achieved_worst_case_absolute_half_width: float | None
    minimum_independent_blocks: int
    maximum_independent_blocks: int
    method: str
    assumptions: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["correlation_pairs"] = [
            list(pair) for pair in self.correlation_pairs
        ]
        return payload


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _invalid_result(
    config: IECDQERepeatStudyDesignConfig,
    reasons: tuple[str, ...],
) -> IECDQERepeatStudyDesignResult:
    return IECDQERepeatStudyDesignResult(
        method_id=IEC_DQE_DESIGN_METHOD_ID,
        method_version=IEC_DQE_DESIGN_METHOD_VERSION,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        estimable=False,
        planned_independent_blocks=None,
        algebraic_full_rank_floor=IEC_DQE_MINIMUM_FULL_RANK_BLOCKS,
        target_absolute_correlation_ci_half_width=(
            float(config.target_absolute_correlation_ci_half_width)
            if _finite(config.target_absolute_correlation_ci_half_width) else 0.0
        ),
        confidence_level=float(config.confidence_level) if _finite(config.confidence_level) else 0.0,
        per_comparison_confidence_level=0.0,
        curve_count=config.curve_count if isinstance(config.curve_count, int) else 0,
        frequency_bins_per_curve=(
            config.frequency_bins_per_curve
            if isinstance(config.frequency_bins_per_curve, int) else 0
        ),
        correlation_pairs=(),
        number_of_pairwise_comparisons=0,
        familywise_error_control=bool(config.familywise_error_control),
        fisher_z_critical_value=0.0,
        achieved_worst_case_absolute_half_width=None,
        minimum_independent_blocks=(
            config.minimum_independent_blocks
            if isinstance(config.minimum_independent_blocks, int) else 0
        ),
        maximum_independent_blocks=(
            config.maximum_independent_blocks
            if isinstance(config.maximum_independent_blocks, int) else 0
        ),
        method="FISHER_Z_PRECISION_APPROXIMATION",
        assumptions=("No design estimate is emitted for an invalid configuration.",),
        limitations=reasons,
    )


def plan_iec_dqe_repeat_study(
    config: IECDQERepeatStudyDesignConfig,
) -> IECDQERepeatStudyDesignResult:
    """Calculate independent complete blocks needed for CI half-width precision.

    For Pearson's r, Fisher's transform z=atanh(r) is approximately normal
    with standard error 1/sqrt(n-3) for independent bivariate-normal pairs.
    The worst-case absolute half-width on the r scale occurs at rho=0, where
    tanh(z_critical/sqrt(n-3)) <= the requested target half-width.

    Bonferroni correction is optional and is applied across every declared
    curve x frequency bin x component-pair comparison. This is conservative.
    """
    if not isinstance(config, IECDQERepeatStudyDesignConfig):
        raise TypeError("config must be IECDQERepeatStudyDesignConfig")

    blockers: list[str] = []
    if not isinstance(config.study_id, str) or not config.study_id.strip():
        blockers.append("study_id must be a non-empty string.")
    if not _finite(config.target_absolute_correlation_ci_half_width) or not (
        0.0 < config.target_absolute_correlation_ci_half_width < 1.0
    ):
        blockers.append("target_absolute_correlation_ci_half_width must be in (0, 1).")
    if not _finite(config.confidence_level) or not (
        0.5 < config.confidence_level < 1.0
    ):
        blockers.append("confidence_level must be in (0.5, 1).")
    for value, name in (
        (config.curve_count, "curve_count"),
        (config.frequency_bins_per_curve, "frequency_bins_per_curve"),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            blockers.append(f"{name} must be a positive integer.")
    if not isinstance(config.familywise_error_control, bool):
        blockers.append("familywise_error_control must be an explicit boolean.")
    if (
        isinstance(config.minimum_independent_blocks, bool)
        or not isinstance(config.minimum_independent_blocks, int)
        or config.minimum_independent_blocks < IEC_DQE_MINIMUM_FULL_RANK_BLOCKS
    ):
        blockers.append(
            f"minimum_independent_blocks cannot be below the algebraic floor of {IEC_DQE_MINIMUM_FULL_RANK_BLOCKS}."
        )
    if (
        isinstance(config.maximum_independent_blocks, bool)
        or not isinstance(config.maximum_independent_blocks, int)
        or config.maximum_independent_blocks < config.minimum_independent_blocks
    ):
        blockers.append("maximum_independent_blocks must be >= minimum_independent_blocks.")

    pairs: list[tuple[str, str]] = []
    for pair in config.correlation_pairs:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            blockers.append("Every correlation pair must name exactly two components.")
            continue
        first, second = pair
        if (
            first not in IEC_DQE_COMPONENTS
            or second not in IEC_DQE_COMPONENTS
            or first == second
        ):
            blockers.append("Correlation pairs must name two distinct DQE components.")
            continue
        canonical = tuple(sorted((first, second)))
        if canonical in pairs:
            blockers.append("Correlation pairs must be unique, irrespective of component order.")
            continue
        pairs.append(canonical)
    if not pairs:
        blockers.append("At least one pairwise correlation must be prespecified.")

    if blockers:
        return _invalid_result(config, tuple(blockers))

    comparisons = (
        config.curve_count
        * config.frequency_bins_per_curve
        * len(pairs)
    )
    family_alpha = 1.0 - float(config.confidence_level)
    per_comparison_alpha = (
        family_alpha / comparisons
        if config.familywise_error_control
        else family_alpha
    )
    per_comparison_confidence = 1.0 - per_comparison_alpha
    z_critical = NormalDist().inv_cdf(1.0 - per_comparison_alpha / 2.0)
    fisher_half_width = math.atanh(
        float(config.target_absolute_correlation_ci_half_width)
    )
    calculated_n = math.ceil(
        3.0 + (z_critical / fisher_half_width) ** 2
    )
    planned_n = max(
        IEC_DQE_MINIMUM_FULL_RANK_BLOCKS,
        config.minimum_independent_blocks,
        calculated_n,
    )
    if planned_n > config.maximum_independent_blocks:
        return _invalid_result(
            config,
            (
                f"Required block count ({planned_n}) exceeds configured maximum ({config.maximum_independent_blocks}); "
                "relax the precision target, reduce the prespecified comparison family, or raise the maximum after feasibility review.",
            ),
        )
    achieved_half_width = math.tanh(
        z_critical / math.sqrt(planned_n - 3.0)
    )

    return IECDQERepeatStudyDesignResult(
        method_id=IEC_DQE_DESIGN_METHOD_ID,
        method_version=IEC_DQE_DESIGN_METHOD_VERSION,
        study_id=config.study_id,
        estimable=True,
        planned_independent_blocks=planned_n,
        algebraic_full_rank_floor=IEC_DQE_MINIMUM_FULL_RANK_BLOCKS,
        target_absolute_correlation_ci_half_width=float(
            config.target_absolute_correlation_ci_half_width
        ),
        confidence_level=float(config.confidence_level),
        per_comparison_confidence_level=per_comparison_confidence,
        curve_count=config.curve_count,
        frequency_bins_per_curve=config.frequency_bins_per_curve,
        correlation_pairs=tuple(pairs),
        number_of_pairwise_comparisons=comparisons,
        familywise_error_control=config.familywise_error_control,
        fisher_z_critical_value=z_critical,
        achieved_worst_case_absolute_half_width=achieved_half_width,
        minimum_independent_blocks=config.minimum_independent_blocks,
        maximum_independent_blocks=config.maximum_independent_blocks,
        method="FISHER_Z_PRECISION_APPROXIMATION_WITH_OPTIONAL_BONFERRONI",
        assumptions=(
            "The independent experimental unit is one complete repeat block/session; repeated images within one session are not separate independent observations.",
            "The Fisher-z approximation assumes independent blocks and an approximately bivariate-normal distribution for each prespecified component pair.",
            "The worst-case absolute Pearson-r confidence-interval half-width is bounded at rho=0 by tanh(z_critical/sqrt(n-3)).",
            "Bonferroni controls family-wise error conservatively across the declared curve, frequency-bin and component-pair comparisons when enabled.",
            "The calculation is a confidence-interval precision design, not a power calculation for testing a particular non-zero correlation.",
        ),
        limitations=(
            "This sample-size calculation is approximate and must be reviewed against pilot-data distributions, outliers, serial dependence, missingness and the intended inferential target.",
            "It plans precision for correlations only. It does not power the DQE repeatability estimate, Monte Carlo quantiles, Type B uncertainty, or physical equipment-acceptance criteria.",
            "A five-block full-rank floor is not a scientifically adequate target sample size.",
            "If operators, scanners, sites or detector calibration states are intentionally varied, use a hierarchical or crossed design; do not pool those sources into this fixed-scope one-way repeat-block design.",
            "The empirical estimator resamples observed blocks. Its percentile distribution is not a complete JCGM 101 propagation of all Type A and Type B input PDFs.",
        ),
    )
