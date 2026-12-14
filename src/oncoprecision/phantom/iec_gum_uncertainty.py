"""GUM and JCGM 101 uncertainty budget for one IEC DQE output point.

Type A covariance comes from the paired repeat-block engine. Fixed Type B
sources use explicit PDFs and relative influence coefficients. The exact
nonlinear DQE equation is evaluated for every Monte Carlo draw.
"""
from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np
from scipy.stats import norm, t

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


IEC_DQE_GUM_METHOD_ID = "ONCOPRECISION-IEC-DQE-GUM-JCGM101"
IEC_DQE_GUM_METHOD_VERSION = "1.0"
IEC_DQE_GUM_COMPONENT_ORDER = ("MTF", "SNR_IN_SQUARED", "K_AD", "NPS_OUT")
IEC_DQE_GUM_LOG_SENSITIVITY = (2.0, 1.0, 1.0, -1.0)
IEC_DQE_GUM_DISTRIBUTIONS = ("NORMAL", "RECTANGULAR", "TRIANGULAR", "U_SHAPED")
IEC_DQE_GUM_TYPE_A_ESTIMATORS = ("SINGLE_BLOCK", "MEAN_OF_INDEPENDENT_BLOCKS")


class IECDQEGUMState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    PILOT_ONLY = "PILOT_ONLY"
    EVALUATED = "EVALUATED"


class IECDQETypeBDistribution(StrEnum):
    NORMAL = "NORMAL"
    RECTANGULAR = "RECTANGULAR"
    TRIANGULAR = "TRIANGULAR"
    U_SHAPED = "U_SHAPED"


@dataclass(frozen=True)
class IECDQETypeBSource:
    """One independently sampled Type B source with a four-input influence vector."""

    source_id: str
    category: str
    reference: str
    distribution: IECDQETypeBDistribution
    standard_uncertainty: float
    relative_sensitivity_coefficients: tuple[float, float, float, float]
    degrees_of_freedom: float | None
    evaluation_note: str = ""


@dataclass(frozen=True)
class IECDQEGUMBudgetConfig:
    """Input evidence for one prespecified frequency/exposure/direction point."""

    study_id: str
    evaluation_reference: str
    axis: str
    exposure_multiplier: float
    frequency_cycles_per_mm: float
    mtf: float | None
    snr_in_squared: float | None
    kad_ugy: float | None
    nps_out: float | None
    type_a_relative_covariance: tuple[tuple[float, ...], ...]
    type_a_independent_block_count: int
    type_a_estimator: str
    type_a_covariance_reference: str
    type_a_result_sha256: str
    type_b_sources: tuple[IECDQETypeBSource, ...]
    type_b_inventory_complete: bool
    type_a_type_b_independent: bool
    type_b_sources_independent: bool
    dependence_assessment_reference: str
    analysis_stage: str
    planned_independent_block_count: int
    design_plan_reference: str
    design_plan_sha256: str
    monte_carlo_draws: int = 100000
    random_seed: int = 20261212
    coverage_probability: float = 0.95
    first_order_comparison_tolerance_percent: float | None = None
    monte_carlo_stability_tolerance_percent: float = 2.0


@dataclass(frozen=True)
class IECDQEGUMResult:
    state: IECDQEGUMState
    qc_report: QCReport
    study_id: str
    evaluation_reference: str
    blockers: tuple[str, ...]
    analysis: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": IEC_DQE_GUM_METHOD_ID,
            "method_version": IEC_DQE_GUM_METHOD_VERSION,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "study_id": self.study_id,
            "evaluation_reference": self.evaluation_reference,
            "component_order": list(IEC_DQE_GUM_COMPONENT_ORDER),
            "log_sensitivity": list(IEC_DQE_GUM_LOG_SENSITIVITY),
            "blockers": list(self.blockers),
            "analysis": self.analysis,
            "claims": {
                "gum_first_order": self.analysis is not None,
                "jcgm101_monte_carlo": self.analysis is not None,
                "predeclared_block_target_met": bool(
                    self.analysis
                    and self.analysis.get("study_design", {}).get(
                        "predeclared_block_target_met", False
                    )
                ),
                "pilot_only": self.state is IECDQEGUMState.PILOT_ONLY,
                "full_iec_conformity": False,
                "physical_validation": False,
                "equipment_acceptance": False,
                "clinical_interpretation": False,
                "full_2d_dqe_map": False,
            },
            "limitations": [
                "Type A Monte Carlo input PDF is multivariate normal using the supplied "
                "repeat-block covariance; covariance-estimation uncertainty is not sampled.",
                "Type B source PDFs are independent in this version. A shared source affecting "
                "multiple inputs must be one source with a four-component relative-sensitivity vector.",
                "Each Type B source-to-input mapping is a first-order relative influence model; "
                "the nonlinear DQE equation itself is evaluated exactly in Monte Carlo.",
                "Only one exposure, direction and frequency point is evaluated; cross-frequency "
                "and cross-exposure covariance are not modeled.",
                "This is not a complete IEC conformity assessment or a physically validated "
                "detector uncertainty statement.",
            ],
        }


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float, np.number))
        and not isinstance(value, (bool, np.bool_))
        and math.isfinite(float(value))
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _matrix(value: Any) -> np.ndarray | None:
    try:
        raw = np.asarray(value)
        if not np.isrealobj(raw):
            return None
        matrix = np.asarray(raw, dtype=np.float64)
    except (TypeError, ValueError, OverflowError):
        return None
    if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
        return None
    return matrix


def _abstain(
    config: IECDQEGUMBudgetConfig,
    blockers: Sequence[str],
) -> IECDQEGUMResult:
    details = tuple(blockers)
    check = QCCheck(
        "iec_dqe_gum_budget",
        QCStatus.ABSTAIN,
        "The GUM/JCGM 101 budget cannot be evaluated from the supplied evidence.",
        {"blockers": details},
    )
    return IECDQEGUMResult(
        IECDQEGUMState.NOT_EVALUABLE,
        build_qc_report("iec_dqe_gum_budget", [check]),
        config.study_id if isinstance(config.study_id, str) else "",
        config.evaluation_reference if isinstance(config.evaluation_reference, str) else "",
        details,
        None,
    )


def _standardized_draws(
    rng: np.random.Generator,
    distribution: IECDQETypeBDistribution,
    count: int,
) -> np.ndarray:
    if distribution is IECDQETypeBDistribution.NORMAL:
        return rng.standard_normal(count)
    if distribution is IECDQETypeBDistribution.RECTANGULAR:
        return rng.uniform(-math.sqrt(3.0), math.sqrt(3.0), count)
    if distribution is IECDQETypeBDistribution.TRIANGULAR:
        limit = math.sqrt(6.0)
        return rng.triangular(-limit, 0.0, limit, count)
    if distribution is IECDQETypeBDistribution.U_SHAPED:
        return math.sqrt(2.0) * np.cos(rng.uniform(0.0, math.pi, count))
    raise ValueError("Unsupported Type B probability distribution.")


def _correlation_matrix(covariance: np.ndarray) -> list[list[float | None]]:
    diagonal = np.diag(covariance)
    output: list[list[float | None]] = []
    for row in range(4):
        values: list[float | None] = []
        for column in range(4):
            denominator = math.sqrt(max(0.0, diagonal[row] * diagonal[column]))
            values.append(
                None if denominator <= 1e-15
                else float(covariance[row, column] / denominator)
            )
        output.append(values)
    return output


def analyze_iec_dqe_gum_budget(
    config: IECDQEGUMBudgetConfig,
) -> IECDQEGUMResult:
    """Evaluate first-order GUM and exact-model Monte Carlo for one DQE point."""
    if not isinstance(config, IECDQEGUMBudgetConfig):
        raise TypeError("config must be an IECDQEGUMBudgetConfig.")
    blockers: list[str] = []

    if not all(_text(value) for value in (
        config.study_id, config.evaluation_reference, config.axis,
        config.type_a_covariance_reference,
        config.dependence_assessment_reference,
        config.design_plan_reference,
    )):
        blockers.append(
            "Study, evaluation, Type A covariance, dependence-assessment and design-plan references are required."
        )
    if config.axis not in ("HORIZONTAL", "VERTICAL"):
        blockers.append("axis must be HORIZONTAL or VERTICAL.")
    if not _finite(config.exposure_multiplier) or float(config.exposure_multiplier) not in (
        0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0
    ):
        blockers.append("exposure_multiplier must be one of the seven prespecified NPS levels.")
    if not _finite(config.frequency_cycles_per_mm) or config.frequency_cycles_per_mm < 0:
        blockers.append("frequency_cycles_per_mm must be finite and non-negative.")

    input_values = (config.mtf, config.snr_in_squared, config.kad_ugy, config.nps_out)
    if not all(_finite(value) and float(value) > 0.0 for value in input_values):
        blockers.append("MTF, SNR_in_squared, K_AD and NPS_out must be positive and finite.")

    covariance = _matrix(config.type_a_relative_covariance)
    if covariance is None:
        blockers.append("Type A relative covariance must be a finite real 4x4 matrix.")
    else:
        if not np.allclose(covariance, covariance.T, rtol=0.0, atol=1e-10):
            blockers.append("Type A relative covariance must be symmetric.")
        else:
            covariance = 0.5 * (covariance + covariance.T)
            if float(np.linalg.eigvalsh(covariance).min()) < -1e-10:
                blockers.append("Type A relative covariance must be positive semidefinite.")

    block_count = config.type_a_independent_block_count
    if isinstance(block_count, bool) or not isinstance(block_count, int) or block_count < 5:
        blockers.append("At least five independent Type A repeat blocks are required.")
    planned_blocks = config.planned_independent_block_count
    if (
        isinstance(planned_blocks, bool)
        or not isinstance(planned_blocks, int)
        or planned_blocks < 5
    ):
        blockers.append("planned_independent_block_count must be an integer of at least five.")
    if config.analysis_stage not in ("PILOT", "CONFIRMATORY"):
        blockers.append("analysis_stage must be PILOT or CONFIRMATORY.")
    if (
        config.analysis_stage == "CONFIRMATORY"
        and isinstance(block_count, int)
        and not isinstance(block_count, bool)
        and isinstance(planned_blocks, int)
        and not isinstance(planned_blocks, bool)
        and block_count < planned_blocks
    ):
        blockers.append(
            "Confirmatory analysis is blocked because actual independent blocks are below "
            "the predeclared design-plan requirement."
        )
    if not _valid_sha256(config.design_plan_sha256):
        blockers.append("design_plan_sha256 must be the SHA-256 of the predeclared design-plan artifact.")
    if config.type_a_estimator not in IEC_DQE_GUM_TYPE_A_ESTIMATORS:
        blockers.append("type_a_estimator must be SINGLE_BLOCK or MEAN_OF_INDEPENDENT_BLOCKS.")
    if not _valid_sha256(config.type_a_result_sha256):
        blockers.append("type_a_result_sha256 must be the SHA-256 of the Type A analysis artifact.")

    if config.type_b_inventory_complete is not True:
        blockers.append("A signed-off complete Type B source inventory is required.")
    if config.type_a_type_b_independent is not True:
        blockers.append("Type A/Type B independence must be declared; cross-covariance is not modeled.")
    if config.type_b_sources_independent is not True:
        blockers.append(
            "Type B sources must be independent; combine a common latent source into one "
            "four-component source record."
        )
    if not isinstance(config.type_b_sources, (tuple, list)):
        blockers.append("type_b_sources must be an array.")

    draws = config.monte_carlo_draws
    if isinstance(draws, bool) or not isinstance(draws, int) or not 10000 <= draws <= 2000000 or draws % 2:
        blockers.append("monte_carlo_draws must be an even integer from 10000 to 2000000.")
    if isinstance(config.random_seed, bool) or not isinstance(config.random_seed, int) or config.random_seed < 0:
        blockers.append("random_seed must be a non-negative integer.")
    if not _finite(config.coverage_probability) or not 0.5 < float(config.coverage_probability) < 0.9999:
        blockers.append("coverage_probability must be greater than 0.5 and less than 0.9999.")
    for value, label in (
        (config.first_order_comparison_tolerance_percent, "first_order_comparison_tolerance_percent"),
        (config.monte_carlo_stability_tolerance_percent, "monte_carlo_stability_tolerance_percent"),
    ):
        if value is not None and (not _finite(value) or float(value) < 0.0):
            blockers.append(f"{label} must be finite and non-negative.")

    source_ids: set[str] = set()
    validated_sources: list[tuple[IECDQETypeBSource, IECDQETypeBDistribution]] = []
    type_b_sources = (
        config.type_b_sources
        if isinstance(config.type_b_sources, (tuple, list))
        else ()
    )
    for index, source in enumerate(type_b_sources):
        label = f"type_b_sources[{index}]"
        if not isinstance(source, IECDQETypeBSource):
            blockers.append(f"{label} must be an IECDQETypeBSource.")
            continue
        if not all(_text(value) for value in (source.source_id, source.category, source.reference)):
            blockers.append(f"{label} requires source_id, category and evidence reference.")
        if _text(source.source_id):
            if source.source_id in source_ids:
                blockers.append(f"{label} duplicates a Type B source_id.")
            source_ids.add(source.source_id)
        try:
            distribution = IECDQETypeBDistribution(source.distribution)
        except (ValueError, TypeError):
            blockers.append(f"{label} has an unsupported Type B distribution.")
            continue
        if not _finite(source.standard_uncertainty) or source.standard_uncertainty <= 0.0:
            blockers.append(f"{label}.standard_uncertainty must be positive and finite.")
        raw_coefficients = source.relative_sensitivity_coefficients
        if (
            not isinstance(raw_coefficients, (tuple, list))
            or len(raw_coefficients) != 4
            or not all(_finite(value) for value in raw_coefficients)
        ):
            coefficients = np.asarray([], dtype=np.float64)
        else:
            coefficients = np.asarray(raw_coefficients, dtype=np.float64)
        if (
            coefficients.shape != (4,)
            or not np.isfinite(coefficients).all()
            or np.allclose(coefficients, 0.0)
        ):
            blockers.append(
                f"{label} requires four finite, non-zero numeric relative sensitivity coefficients."
            )
        degrees = source.degrees_of_freedom
        if degrees is not None and (not _finite(degrees) or degrees <= 0.0):
            blockers.append(f"{label}.degrees_of_freedom must be positive or null for infinity.")
        if not _text(source.evaluation_note):
            blockers.append(f"{label}.evaluation_note must document the PDF and uncertainty evaluation.")
        validated_sources.append((source, distribution))

    if blockers:
        return _abstain(config, blockers)

    assert covariance is not None
    type_a_covariance = covariance.copy()
    if config.type_a_estimator == "MEAN_OF_INDEPENDENT_BLOCKS":
        type_a_covariance /= float(block_count)

    type_b_covariance = np.zeros((4, 4), dtype=np.float64)
    source_rows: list[dict[str, Any]] = []
    gradient = np.asarray(IEC_DQE_GUM_LOG_SENSITIVITY, dtype=np.float64)
    for source, distribution in validated_sources:
        coefficients = np.asarray(source.relative_sensitivity_coefficients, dtype=np.float64)
        type_b_covariance += (
            float(source.standard_uncertainty) ** 2 * np.outer(coefficients, coefficients)
        )
        output_coefficient = float(gradient @ coefficients)
        source_rows.append({
            "source_id": source.source_id,
            "category": source.category,
            "reference": source.reference,
            "distribution": distribution.value,
            "standard_uncertainty": float(source.standard_uncertainty),
            "relative_sensitivity_coefficients": list(coefficients),
            "dqe_relative_sensitivity_coefficient": output_coefficient,
            "dqe_relative_standard_uncertainty": (
                abs(output_coefficient) * float(source.standard_uncertainty)
            ),
            "dqe_relative_variance_contribution": (
                output_coefficient * float(source.standard_uncertainty)
            ) ** 2,
            "degrees_of_freedom": source.degrees_of_freedom,
            "degrees_of_freedom_interpretation": (
                "INFINITE_ASSUMED" if source.degrees_of_freedom is None else "FINITE"
            ),
            "evaluation_note": source.evaluation_note,
        })

    combined_covariance = type_a_covariance + type_b_covariance
    combined_covariance = 0.5 * (combined_covariance + combined_covariance.T)
    variance_a = max(0.0, float(gradient @ type_a_covariance @ gradient))
    variance_b = max(0.0, float(gradient @ type_b_covariance @ gradient))
    variance_total = max(0.0, float(gradient @ combined_covariance @ gradient))
    nominal_dqe = (
        float(config.mtf) ** 2 * float(config.snr_in_squared)
        * float(config.kad_ugy) / float(config.nps_out)
    )
    u_a_relative = math.sqrt(variance_a)
    u_b_relative = math.sqrt(variance_b)
    u_c_relative = math.sqrt(variance_total)
    u_a_absolute = nominal_dqe * u_a_relative
    u_b_absolute = nominal_dqe * u_b_relative
    u_c_absolute = nominal_dqe * u_c_relative

    finite_df_terms: list[tuple[float, float]] = []
    if variance_a > 0.0:
        finite_df_terms.append((variance_a, float(block_count - 1)))
    for source, _ in validated_sources:
        coefficient = float(
            gradient @ np.asarray(source.relative_sensitivity_coefficients, dtype=np.float64)
        )
        source_variance = (coefficient * float(source.standard_uncertainty)) ** 2
        if source_variance > 0.0 and source.degrees_of_freedom is not None:
            finite_df_terms.append((source_variance, float(source.degrees_of_freedom)))
    denominator = sum(value ** 2 / degrees for value, degrees in finite_df_terms)
    effective_df = (
        math.inf if variance_total <= 0.0 or denominator <= 0.0
        else variance_total ** 2 / denominator
    )
    tail = (1.0 - float(config.coverage_probability)) / 2.0
    coverage_factor = (
        float(norm.ppf(1.0 - tail)) if math.isinf(effective_df)
        else float(t.ppf(1.0 - tail, effective_df))
    )
    expanded_uncertainty = coverage_factor * u_c_absolute

    eigenvalues, eigenvectors = np.linalg.eigh(type_a_covariance)
    factor = eigenvectors @ np.diag(np.sqrt(np.maximum(eigenvalues, 0.0)))
    rng = np.random.default_rng(config.random_seed)
    relative_perturbations = rng.standard_normal((draws, 4)) @ factor.T
    for source, distribution in validated_sources:
        source_draw = _standardized_draws(rng, distribution, draws) * float(source.standard_uncertainty)
        coefficients = np.asarray(source.relative_sensitivity_coefficients, dtype=np.float64)
        relative_perturbations += source_draw[:, None] * coefficients[None, :]

    factors = 1.0 + relative_perturbations
    invalid_draw_count = int(np.count_nonzero(factors <= 0.0))
    if invalid_draw_count:
        return _abstain(config, (
            f"{invalid_draw_count} Monte Carlo draw(s) produced a non-positive DQE input. "
            "Review the assigned PDFs and influence coefficients; invalid draws are never discarded.",
        ))
    perturbed = factors * np.asarray(input_values, dtype=np.float64)[None, :]
    dqe_draws = perturbed[:, 0] ** 2 * perturbed[:, 1] * perturbed[:, 2] / perturbed[:, 3]
    if not np.isfinite(dqe_draws).all():
        return _abstain(config, ("Monte Carlo DQE output contains non-finite values.",))

    mc_mean = float(np.mean(dqe_draws))
    mc_u = float(np.std(dqe_draws, ddof=1))
    mc_median = float(np.median(dqe_draws))
    lower_probability, upper_probability = tail, 1.0 - tail
    mc_lower, mc_upper = (
        float(value) for value in np.quantile(
            dqe_draws, (lower_probability, upper_probability)
        )
    )
    half = draws // 2
    batch_stats = [
        (
            float(np.std(batch, ddof=1)),
            float(np.quantile(batch, lower_probability)),
            float(np.quantile(batch, upper_probability)),
        )
        for batch in (dqe_draws[:half], dqe_draws[half:])
    ]
    stability_percent = 100.0 * max(
        abs(batch_stats[0][index] - batch_stats[1][index]) for index in range(3)
    ) / max(mc_u, np.finfo(float).tiny)
    stability_state = (
        "WITHIN_DECLARED_TOLERANCE"
        if stability_percent <= float(config.monte_carlo_stability_tolerance_percent)
        else "EXCEEDS_DECLARED_TOLERANCE"
    )

    if u_c_absolute <= np.finfo(float).tiny:
        difference_percent = None
        comparison_state = "ZERO_LINEARIZED_UNCERTAINTY"
    else:
        difference_percent = abs(mc_u - u_c_absolute) / u_c_absolute * 100.0
        tolerance = config.first_order_comparison_tolerance_percent
        if tolerance is None:
            comparison_state = "NOT_ASSESSED_NO_PRESPECIFIED_TOLERANCE"
        elif difference_percent <= tolerance:
            comparison_state = "WITHIN_DECLARED_TOLERANCE"
        else:
            comparison_state = "FIRST_ORDER_DIFFERS_FROM_MONTE_CARLO"

    analysis = {
        "measurand": "IEC W_in/W_out DQE at one prespecified axial frequency point",
        "study_design": {
            "analysis_stage": config.analysis_stage,
            "planned_independent_block_count": planned_blocks,
            "actual_independent_block_count": block_count,
            "design_plan_reference": config.design_plan_reference,
            "design_plan_sha256": config.design_plan_sha256.lower(),
            "predeclared_block_target_met": block_count >= planned_blocks,
        },
        "inputs": {
            "mtf": float(config.mtf),
            "snr_in_squared": float(config.snr_in_squared),
            "kad_ugy": float(config.kad_ugy),
            "nps_out": float(config.nps_out),
            "nominal_dqe": nominal_dqe,
            "axis": config.axis,
            "exposure_multiplier": float(config.exposure_multiplier),
            "frequency_cycles_per_mm": float(config.frequency_cycles_per_mm),
        },
        "type_a": {
            "pdf_model": "MULTIVARIATE_NORMAL_FROM_EMPIRICAL_COVARIANCE",
            "covariance_reference": config.type_a_covariance_reference,
            "result_sha256": config.type_a_result_sha256.lower(),
            "independent_block_count": block_count,
            "degrees_of_freedom": block_count - 1,
            "estimator": config.type_a_estimator,
            "covariance_divisor": block_count if config.type_a_estimator == "MEAN_OF_INDEPENDENT_BLOCKS" else 1,
            "relative_covariance_matrix": type_a_covariance.tolist(),
            "relative_standard_uncertainty_of_dqe": u_a_relative,
            "standard_uncertainty_of_dqe": u_a_absolute,
        },
        "type_b": {
            "inventory_complete": True,
            "sources_independent": True,
            "relative_covariance_matrix": type_b_covariance.tolist(),
            "relative_standard_uncertainty_of_dqe": u_b_relative,
            "standard_uncertainty_of_dqe": u_b_absolute,
            "sources": source_rows,
        },
        "combined_gum_first_order": {
            "relative_covariance_matrix": combined_covariance.tolist(),
            "relative_correlation_matrix": _correlation_matrix(combined_covariance),
            "combined_relative_standard_uncertainty": u_c_relative,
            "combined_standard_uncertainty": u_c_absolute,
            "effective_degrees_of_freedom": None if math.isinf(effective_df) else effective_df,
            "effective_degrees_of_freedom_state": "INFINITE" if math.isinf(effective_df) else "WELCH_SATTERTHWAITE",
            "coverage_probability": float(config.coverage_probability),
            "coverage_factor": coverage_factor,
            "expanded_uncertainty": expanded_uncertainty,
            "interval_lower": nominal_dqe - expanded_uncertainty,
            "interval_upper": nominal_dqe + expanded_uncertainty,
        },
        "jcgm101_monte_carlo": {
            "input_pdf_model": "TYPE_A_MULTIVARIATE_NORMAL_PLUS_INDEPENDENT_TYPE_B_MARGINAL_PDFS",
            "draw_count": draws,
            "random_seed": config.random_seed,
            "invalid_draw_count": 0,
            "mean": mc_mean,
            "median": mc_median,
            "standard_uncertainty": mc_u,
            "equal_tail_coverage_interval": {
                "coverage_probability": float(config.coverage_probability),
                "lower_probability": lower_probability,
                "upper_probability": upper_probability,
                "lower": mc_lower,
                "upper": mc_upper,
            },
            "relative_standard_uncertainty_vs_nominal": mc_u / nominal_dqe,
            "mean_shift_percent_vs_nominal": (mc_mean - nominal_dqe) / nominal_dqe * 100.0,
            "first_order_standard_uncertainty_difference_percent": difference_percent,
            "first_order_comparison_state": comparison_state,
            "two_half_batch_stability_difference_percent": stability_percent,
            "two_half_batch_stability_tolerance_percent": float(config.monte_carlo_stability_tolerance_percent),
            "numerical_stability_state": stability_state,
            "mean_monte_carlo_standard_error": mc_u / math.sqrt(draws),
        },
        "model_assumptions": {
            "dependence_assessment_reference": config.dependence_assessment_reference,
            "type_a_type_b_independent": True,
            "type_b_sources_independent": True,
            "type_b_source_effect": "ADDITIVE_RELATIVE_FIRST_ORDER_INFLUENCE",
            "dqe_model": "MTF^2 * SNR_in_squared * K_AD / NPS_out",
            "dqe_equation_evaluated_exactly_per_draw": True,
            "cross_frequency_covariance_modeled": False,
        },
    }
    result_state = (
        IECDQEGUMState.PILOT_ONLY
        if config.analysis_stage == "PILOT"
        else IECDQEGUMState.EVALUATED
    )
    check = QCCheck(
        "iec_dqe_gum_budget",
        QCStatus.REVIEW_REQUIRED,
        (
            "Pilot-only GUM and JCGM 101 estimates were computed; do not use them as confirmatory "
            "inference. Source assignments and physical evidence require independent review."
            if result_state is IECDQEGUMState.PILOT_ONLY
            else "GUM and JCGM 101 estimates were computed; source assignments and physical evidence "
                 "still require independent metrologist/medical-physicist review."
        ),
        {
            "type_b_source_count": len(validated_sources),
            "monte_carlo_numerical_stability": stability_state,
            "first_order_comparison": comparison_state,
        },
    )
    return IECDQEGUMResult(
        result_state,
        build_qc_report("iec_dqe_gum_budget", [check]),
        config.study_id,
        config.evaluation_reference,
        (),
        analysis,
    )
