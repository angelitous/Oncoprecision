"""Empirical shared-uncertainty characterization for IEC mammography DQE.

This module consumes complete, independently repeated IEC measurement blocks.
Each block has one STP calibration shared by both directional MTF measurements
and all seven output-NPS levels. A single block index is resampled per Monte
Carlo realization, preserving dependencies across components, frequencies,
directions and exposure levels.

The empirical distribution is a discrete repeat-block distribution. It is not
a complete JCGM 101 evaluation of Type B probability distributions and does
not establish a GUM coverage interval or physical IEC conformity.
"""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.phantom.dqe import DQEFrequencyAxis
from oncoprecision.phantom.nps_series import NPS_REQUIRED_EXPOSURE_MULTIPLIERS
from oncoprecision.qc.engine import build_qc_report


IEC_EMPIRICAL_UNCERTAINTY_METHOD_ID = (
    "ONCOPRECISION-IEC-DQE-EMPIRICAL-SHARED-UNCERTAINTY"
)
IEC_EMPIRICAL_UNCERTAINTY_METHOD_VERSION = "1.0"
IEC_EMPIRICAL_COMPONENT_ORDER = (
    "MTF",
    "SNR_IN_SQUARED",
    "K_AD",
    "NPS_OUT",
)
IEC_EMPIRICAL_LOG_SENSITIVITY = (2.0, 1.0, 1.0, -1.0)


class IECEmpiricalUncertaintyState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    ESTIMATED = "ESTIMATED"


class IECEmpiricalCorrelationState(StrEnum):
    ESTIMABLE = "ESTIMABLE"
    UNDEFINED_ZERO_VARIANCE = "UNDEFINED_ZERO_VARIANCE"
    UNDEFINED_NON_POSITIVE_MEAN = "UNDEFINED_NON_POSITIVE_MEAN"


@dataclass(frozen=True)
class IECEmpiricalMTFInput:
    """One measured directional presampling-MTF curve within a repeat block."""

    axis: DQEFrequencyAxis
    acquisition_sequence_index: int
    frequency_cycles_per_mm: tuple[float, ...]
    mtf: tuple[float, ...]
    artifact_reference: str
    artifact_sha256: str
    exposure_setting_reference: str
    stp_calibration_reference: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    image_pipeline_id: str


@dataclass(frozen=True)
class IECEmpiricalNPSLevelInput:
    """One exposure level's directional W_out profiles and detector-plane K_AD."""

    exposure_multiplier: float
    acquisition_sequence_index: int
    frequency_horizontal_cycles_per_mm: tuple[float, ...]
    nps_out_horizontal: tuple[float, ...]
    frequency_vertical_cycles_per_mm: tuple[float, ...]
    nps_out_vertical: tuple[float, ...]
    kad_ugy: float
    kad_measurement_reference: str
    kad_exposure_level_reference: str
    kad_acquisition_setting_reference: str
    nps_exposure_level_reference: str
    nps_acquisition_setting_reference: str
    nps_artifact_references: tuple[str, ...]
    nps_artifact_sha256: tuple[str, ...]
    stp_calibration_reference: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    image_pipeline_id: str


@dataclass(frozen=True)
class IECDQEExperimentalBlock:
    """A complete independent repeated acquisition/calibration block.

    One block is the resampling unit. Its STP calibration must be unique to the
    block and shared by its H/V MTF and all seven NPS levels.
    """

    block_reference: str
    session_reference: str
    acquired_at: str
    facility_reference: str
    scanner_profile_id: str
    operator_reference: str
    phantom_reference: str
    protocol_reference: str
    fixed_setup_reference: str
    beam_quality_reference: str
    spectrum_reference: str
    first_hvl_mm_al: float
    first_hvl_measurement_reference: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    image_pipeline_id: str
    dosimeter_calibration_reference: str
    detector_plane_correction_reference: str
    detector_plane_measurement_position_reference: str
    stp_calibration_reference: str
    stp_calibration_artifact_references: tuple[str, ...]
    stp_calibration_artifact_sha256: tuple[str, ...]
    stp_slope_pixel_value_per_ugy: float
    stp_intercept_pixel_value: float
    stp_response_r_squared: float
    snr_in_squared_per_mm2_per_ugy: float
    snr_in_squared_calculation_reference: str
    snr_in_squared_uncertainty_reference: str
    environment_reference: str
    horizontal_mtf: IECEmpiricalMTFInput
    vertical_mtf: IECEmpiricalMTFInput
    nps_levels: tuple[IECEmpiricalNPSLevelInput, ...]


@dataclass(frozen=True)
class IECEmpiricalUncertaintyConfig:
    """Reproducible empirical resampling configuration.

    Five independent blocks is the mathematical minimum that permits a
    full-rank sample covariance for four components. It is not a claim that
    five blocks provide adequate statistical precision.
    """

    study_id: str
    minimum_independent_blocks: int = 5
    monte_carlo_draws: int = 20000
    random_seed: int = 20261212
    zero_variance_tolerance: float = 1e-14
    first_order_comparison_tolerance_percent: float | None = None
    reference_first_hvl_mm_al: float | None = None
    first_hvl_relative_tolerance_percent: float | None = None


@dataclass(frozen=True)
class IECEmpiricalCovarianceBin:
    frequency_cycles_per_mm: float
    component_mean_values: tuple[float, float, float, float]
    relative_covariance_matrix: tuple[tuple[float, ...], ...] | None
    relative_correlation_matrix: tuple[tuple[float, ...], ...] | None
    correlation_state: IECEmpiricalCorrelationState
    unestimable_components: tuple[str, ...]
    stp_slope_pearson_correlations: tuple[float | None, ...]
    stp_slope_correlation_state: str
    stp_slope_unestimable_components: tuple[str, ...]
    stp_intercept_pearson_correlations: tuple[float | None, ...]
    stp_intercept_correlation_state: str
    stp_intercept_unestimable_components: tuple[str, ...]
    first_order_relative_standard_uncertainty: float | None
    monte_carlo_mean_dqe: float
    monte_carlo_standard_uncertainty: float
    monte_carlo_relative_standard_uncertainty: float | None
    empirical_q025_dqe: float
    empirical_median_dqe: float
    empirical_q975_dqe: float
    first_order_vs_monte_carlo_difference_percent: float | None
    monte_carlo_mean_shift_percent: float | None
    comparison_state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "frequency_cycles_per_mm": self.frequency_cycles_per_mm,
            "component_mean_values": list(self.component_mean_values),
            "relative_covariance_matrix": (
                None
                if self.relative_covariance_matrix is None
                else [list(row) for row in self.relative_covariance_matrix]
            ),
            "relative_correlation_matrix": (
                None
                if self.relative_correlation_matrix is None
                else [list(row) for row in self.relative_correlation_matrix]
            ),
            "correlation_state": self.correlation_state.value,
            "unestimable_components": list(self.unestimable_components),
            "stp_parameter_correlation_component_order": list(
                IEC_EMPIRICAL_COMPONENT_ORDER
            ),
            "stp_slope_pearson_correlations": list(
                self.stp_slope_pearson_correlations
            ),
            "stp_slope_correlation_state": self.stp_slope_correlation_state,
            "stp_slope_unestimable_components": list(
                self.stp_slope_unestimable_components
            ),
            "stp_intercept_pearson_correlations": list(
                self.stp_intercept_pearson_correlations
            ),
            "stp_intercept_correlation_state": (
                self.stp_intercept_correlation_state
            ),
            "stp_intercept_unestimable_components": list(
                self.stp_intercept_unestimable_components
            ),
            "first_order_relative_standard_uncertainty": (
                self.first_order_relative_standard_uncertainty
            ),
            "monte_carlo_mean_dqe": self.monte_carlo_mean_dqe,
            "monte_carlo_standard_uncertainty": (
                self.monte_carlo_standard_uncertainty
            ),
            "monte_carlo_relative_standard_uncertainty": (
                self.monte_carlo_relative_standard_uncertainty
            ),
            "empirical_q025_dqe": self.empirical_q025_dqe,
            "empirical_median_dqe": self.empirical_median_dqe,
            "empirical_q975_dqe": self.empirical_q975_dqe,
            "first_order_vs_monte_carlo_difference_percent": (
                self.first_order_vs_monte_carlo_difference_percent
            ),
            "monte_carlo_mean_shift_percent": self.monte_carlo_mean_shift_percent,
            "comparison_state": self.comparison_state,
        }


@dataclass(frozen=True)
class IECEmpiricalDQECurve:
    exposure_multiplier: float
    axis: DQEFrequencyAxis
    frequency_cycles_per_mm: tuple[float, ...]
    bins: tuple[IECEmpiricalCovarianceBin, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "exposure_multiplier": self.exposure_multiplier,
            "axis": self.axis.value,
            "frequency_cycles_per_mm": list(self.frequency_cycles_per_mm),
            "bins": [item.to_dict() for item in self.bins],
        }


@dataclass(frozen=True)
class IECEmpiricalUncertaintyResult:
    method_id: str
    method_version: str
    study_id: str
    state: IECEmpiricalUncertaintyState
    qc_report: QCReport
    independent_block_count: int
    monte_carlo_draws: int
    random_seed: int
    minimum_independent_blocks: int
    component_order: tuple[str, ...]
    log_sensitivity: tuple[float, ...]
    block_references: tuple[str, ...]
    session_references: tuple[str, ...]
    stp_calibration_references: tuple[str, ...]
    common_dosimeter_calibration_reference: str
    common_detector_calibration_state_reference: str
    common_flat_field_correction_reference: str
    common_image_pipeline_id: str
    reference_first_hvl_mm_al: float | None
    first_hvl_relative_tolerance_percent: float | None
    first_order_comparison_tolerance_percent: float | None
    curves: tuple[IECEmpiricalDQECurve, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "study_id": self.study_id,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "sampling_model": (
                "EMPIRICAL_DISCRETE_COMPLETE_REPEAT_BLOCK_RESAMPLING"
            ),
            "independent_block_count": self.independent_block_count,
            "monte_carlo_draws": self.monte_carlo_draws,
            "random_seed": self.random_seed,
            "minimum_independent_blocks": self.minimum_independent_blocks,
            "component_order": list(self.component_order),
            "log_sensitivity": list(self.log_sensitivity),
            "block_references": list(self.block_references),
            "session_references": list(self.session_references),
            "stp_calibration_references": list(self.stp_calibration_references),
            "beam_quality_scope": {
                "reference_first_hvl_mm_al": self.reference_first_hvl_mm_al,
                "relative_tolerance_percent": self.first_hvl_relative_tolerance_percent,
            },
            "common_sources": {
                "dosimeter_calibration_reference": (
                    self.common_dosimeter_calibration_reference
                ),
                "detector_calibration_state_reference": (
                    self.common_detector_calibration_state_reference
                ),
                "flat_field_correction_reference": (
                    self.common_flat_field_correction_reference
                ),
                "image_pipeline_id": self.common_image_pipeline_id,
            },
            "first_order_comparison_tolerance_percent": (
                self.first_order_comparison_tolerance_percent
            ),
            "curves": [item.to_dict() for item in self.curves],
            "full_2d_dqe_map": False,
            "gum_coverage_interval_claim": False,
            "equipment_acceptance": False,
            "clinical_interpretation": False,
            "limitations": list(self.limitations),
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


def _frequency(values: Sequence[float], label: str) -> np.ndarray:
    raw = np.asarray(values)
    if not np.isrealobj(raw):
        raise ValueError(f"{label} frequency values must be real.")
    data = np.asarray(raw, dtype=np.float64)
    if (
        data.ndim != 1
        or data.size < 2
        or not np.isfinite(data).all()
        or np.any(data < 0.0)
        or np.any(np.diff(data) <= 0.0)
    ):
        raise ValueError(
            f"{label} frequencies must be finite, non-negative, "
            "strictly increasing one-dimensional values."
        )
    return data


def _positive_vector(values: Sequence[float], size: int, label: str) -> np.ndarray:
    raw = np.asarray(values)
    if not np.isrealobj(raw):
        raise ValueError(f"{label} values must be real.")
    data = np.asarray(raw, dtype=np.float64)
    if (
        data.ndim != 1
        or data.size != size
        or not np.isfinite(data).all()
        or np.any(data <= 0.0)
    ):
        raise ValueError(
            f"{label} values must be positive, finite and aligned to the frequency grid."
        )
    return data


def _timestamp(value: str) -> datetime | None:
    if not _text(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _empty_result(
    config: IECEmpiricalUncertaintyConfig,
    blocks: Sequence[IECDQEExperimentalBlock],
    blockers: Sequence[str],
) -> IECEmpiricalUncertaintyResult:
    check = QCCheck(
        "iec_dqe_empirical_block_design",
        QCStatus.ABSTAIN,
        "Empirical shared-uncertainty estimation cannot proceed from the supplied blocks.",
        {"blockers": tuple(blockers)},
    )
    return IECEmpiricalUncertaintyResult(
        method_id=IEC_EMPIRICAL_UNCERTAINTY_METHOD_ID,
        method_version=IEC_EMPIRICAL_UNCERTAINTY_METHOD_VERSION,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        state=IECEmpiricalUncertaintyState.NOT_EVALUABLE,
        qc_report=build_qc_report("iec_dqe_empirical_uncertainty", [check]),
        independent_block_count=len(blocks),
        monte_carlo_draws=(
            config.monte_carlo_draws
            if isinstance(config.monte_carlo_draws, int) else 0
        ),
        random_seed=config.random_seed if isinstance(config.random_seed, int) else 0,
        minimum_independent_blocks=(
            config.minimum_independent_blocks
            if isinstance(config.minimum_independent_blocks, int) else 0
        ),
        component_order=IEC_EMPIRICAL_COMPONENT_ORDER,
        log_sensitivity=IEC_EMPIRICAL_LOG_SENSITIVITY,
        block_references=tuple(
            item.block_reference for item in blocks
            if isinstance(item.block_reference, str)
        ),
        session_references=tuple(
            item.session_reference for item in blocks
            if isinstance(item.session_reference, str)
        ),
        stp_calibration_references=tuple(
            item.stp_calibration_reference for item in blocks
            if isinstance(item.stp_calibration_reference, str)
        ),
        common_dosimeter_calibration_reference="",
        common_detector_calibration_state_reference="",
        common_flat_field_correction_reference="",
        common_image_pipeline_id="",
        reference_first_hvl_mm_al=(
            config.reference_first_hvl_mm_al
            if _finite(config.reference_first_hvl_mm_al) else None
        ),
        first_hvl_relative_tolerance_percent=(
            config.first_hvl_relative_tolerance_percent
            if _finite(config.first_hvl_relative_tolerance_percent) else None
        ),
        first_order_comparison_tolerance_percent=(
            config.first_order_comparison_tolerance_percent
            if _finite(config.first_order_comparison_tolerance_percent) else None
        ),
        curves=(),
        limitations=(
            "No empirical covariance or Monte Carlo DQE result is emitted after a design/provenance failure.",
            "No clinical, regulatory, equipment-acceptance or full IEC-conformity interpretation is generated.",
        ),
    )


def _validate_block(
    block: IECDQEExperimentalBlock,
    index: int,
) -> list[str]:
    label = f"block[{index}]"
    blockers: list[str] = []
    required = (
        block.block_reference,
        block.session_reference,
        block.facility_reference,
        block.scanner_profile_id,
        block.operator_reference,
        block.phantom_reference,
        block.protocol_reference,
        block.fixed_setup_reference,
        block.beam_quality_reference,
        block.spectrum_reference,
        block.first_hvl_measurement_reference,
        block.detector_calibration_state_reference,
        block.flat_field_correction_reference,
        block.image_pipeline_id,
        block.dosimeter_calibration_reference,
        block.detector_plane_correction_reference,
        block.detector_plane_measurement_position_reference,
        block.stp_calibration_reference,
        block.snr_in_squared_calculation_reference,
        block.snr_in_squared_uncertainty_reference,
        block.environment_reference,
    )
    if not all(_text(value) for value in required):
        blockers.append(f"{label} is missing one or more mandatory provenance references.")
    if _timestamp(block.acquired_at) is None:
        blockers.append(f"{label} acquired_at must be a timezone-aware ISO-8601 timestamp.")
    if not isinstance(block.flat_field_correction_applied, bool) or (
        not block.flat_field_correction_applied
    ):
        blockers.append(f"{label} requires an explicit applied flat-field correction.")
    for value, name in (
        (block.first_hvl_mm_al, "first_hvl_mm_al"),
        (block.stp_slope_pixel_value_per_ugy, "STP slope"),
        (block.snr_in_squared_per_mm2_per_ugy, "SNR_in_squared"),
    ):
        if not _finite(value) or float(value) <= 0.0:
            blockers.append(f"{label} {name} must be positive and finite.")
    if not _finite(block.stp_intercept_pixel_value):
        blockers.append(f"{label} STP intercept must be finite.")
    stp_artifacts = block.stp_calibration_artifact_references
    stp_hashes = block.stp_calibration_artifact_sha256
    if not (
        isinstance(stp_artifacts, (tuple, list))
        and isinstance(stp_hashes, (tuple, list))
        and len(stp_artifacts) >= 3
        and len(stp_artifacts) == len(stp_hashes)
        and all(_text(value) for value in stp_artifacts)
        and all(_valid_sha256(value) for value in stp_hashes)
        and len(set(stp_artifacts)) == len(stp_artifacts)
        and len({value.casefold() for value in stp_hashes}) == len(stp_hashes)
    ):
        blockers.append(
            f"{label} STP calibration requires at least three distinct source artifacts with SHA-256 hashes."
        )
    if not _finite(block.stp_response_r_squared) or not (
        0.99 <= float(block.stp_response_r_squared) <= 1.0
    ):
        blockers.append(f"{label} STP calibration must satisfy the R^2 >= 0.99 fit gate.")

    for expected_axis, item in (
        (DQEFrequencyAxis.HORIZONTAL, block.horizontal_mtf),
        (DQEFrequencyAxis.VERTICAL, block.vertical_mtf),
    ):
        if not isinstance(item, IECEmpiricalMTFInput):
            blockers.append(f"{label} is missing a typed {expected_axis.value} MTF input.")
            continue
        if item.axis is not expected_axis:
            blockers.append(f"{label} MTF direction labels are inconsistent.")
        if (
            isinstance(item.acquisition_sequence_index, bool)
            or not isinstance(item.acquisition_sequence_index, int)
            or not 1 <= item.acquisition_sequence_index <= 9
        ):
            blockers.append(
                f"{label} {expected_axis.value} MTF acquisition_sequence_index must be an integer from 1 to 9."
            )
        if (
            item.stp_calibration_reference != block.stp_calibration_reference
            or item.detector_calibration_state_reference
            != block.detector_calibration_state_reference
            or item.flat_field_correction_reference
            != block.flat_field_correction_reference
            or item.image_pipeline_id != block.image_pipeline_id
        ):
            blockers.append(f"{label} {expected_axis.value} MTF does not share the block STP/correction/pipeline.")
        if not all(_text(value) for value in (
            item.artifact_reference,
            item.exposure_setting_reference,
        )) or not _valid_sha256(item.artifact_sha256):
            blockers.append(f"{label} {expected_axis.value} MTF requires artifact, SHA-256 and exposure references.")
        try:
            frequency = _frequency(
                item.frequency_cycles_per_mm,
                f"{label} {expected_axis.value} MTF",
            )
            raw = np.asarray(item.mtf)
            if not np.isrealobj(raw):
                raise ValueError("MTF values must be real.")
            mtf = np.asarray(raw, dtype=np.float64)
            if (
                mtf.ndim != 1
                or mtf.size != frequency.size
                or not np.isfinite(mtf).all()
                or np.any(mtf < 0.0)
            ):
                raise ValueError("MTF must be finite, non-negative and frequency-aligned.")
            if not (
                math.isclose(float(frequency[0]), 0.0, abs_tol=1e-12)
                and math.isclose(float(mtf[0]), 1.0, rel_tol=0.0, abs_tol=1e-6)
            ):
                raise ValueError("MTF must start at zero frequency and unity DC.")
        except (TypeError, ValueError, OverflowError) as exc:
            blockers.append(f"{label} {expected_axis.value} MTF is invalid: {exc}")

    if (
        isinstance(block.horizontal_mtf, IECEmpiricalMTFInput)
        and isinstance(block.vertical_mtf, IECEmpiricalMTFInput)
    ):
        if (
            block.horizontal_mtf.exposure_setting_reference
            != block.vertical_mtf.exposure_setting_reference
        ):
            blockers.append(
                f"{label} orthogonal MTF images must share one acquisition setting."
            )
        if (
            block.horizontal_mtf.artifact_reference
            == block.vertical_mtf.artifact_reference
            or block.horizontal_mtf.artifact_sha256.casefold()
            == block.vertical_mtf.artifact_sha256.casefold()
        ):
            blockers.append(
                f"{label} horizontal and vertical MTF images must be distinct."
            )

    if not isinstance(block.nps_levels, (tuple, list)) or len(block.nps_levels) != 7:
        blockers.append(f"{label} requires exactly seven typed NPS/K_AD exposure levels.")
        return blockers
    multipliers = []
    sequence_indices = [
        item.acquisition_sequence_index
        for item in (block.horizontal_mtf, block.vertical_mtf)
        if isinstance(item, IECEmpiricalMTFInput)
        and isinstance(item.acquisition_sequence_index, int)
        and not isinstance(item.acquisition_sequence_index, bool)
    ]
    nps_settings = []
    kad_references = []
    for level_index, level in enumerate(block.nps_levels):
        level_label = f"{label} NPS level[{level_index}]"
        if not isinstance(level, IECEmpiricalNPSLevelInput):
            blockers.append(f"{level_label} must be an IECEmpiricalNPSLevelInput.")
            continue
        if not _finite(level.exposure_multiplier):
            blockers.append(f"{level_label} exposure multiplier must be finite.")
            continue
        multipliers.append(float(level.exposure_multiplier))
        if (
            isinstance(level.acquisition_sequence_index, bool)
            or not isinstance(level.acquisition_sequence_index, int)
            or not 1 <= level.acquisition_sequence_index <= 9
        ):
            blockers.append(
                f"{level_label} acquisition_sequence_index must be an integer from 1 to 9."
            )
        else:
            sequence_indices.append(level.acquisition_sequence_index)
        if (
            level.stp_calibration_reference != block.stp_calibration_reference
            or level.detector_calibration_state_reference
            != block.detector_calibration_state_reference
            or level.flat_field_correction_reference
            != block.flat_field_correction_reference
            or level.image_pipeline_id != block.image_pipeline_id
        ):
            blockers.append(f"{level_label} NPS does not share the block STP/correction/pipeline.")
        if (
            not _finite(level.kad_ugy)
            or float(level.kad_ugy) <= 0.0
            or not _text(level.kad_measurement_reference)
            or not _text(level.kad_exposure_level_reference)
            or not _text(level.kad_acquisition_setting_reference)
            or not _text(level.nps_exposure_level_reference)
            or not _text(level.nps_acquisition_setting_reference)
        ):
            blockers.append(f"{level_label} requires positive K_AD and complete linked NPS/dosimetry references.")
        if (
            level.kad_exposure_level_reference != level.nps_exposure_level_reference
            or level.kad_acquisition_setting_reference
            != level.nps_acquisition_setting_reference
        ):
            blockers.append(f"{level_label} K_AD must point to its exact NPS exposure/acquisition setting.")
        nps_settings.append(level.nps_acquisition_setting_reference)
        kad_references.append(level.kad_measurement_reference)

        try:
            horizontal_frequency = _frequency(
                level.frequency_horizontal_cycles_per_mm,
                f"{level_label} horizontal",
            )
            vertical_frequency = _frequency(
                level.frequency_vertical_cycles_per_mm,
                f"{level_label} vertical",
            )
            _positive_vector(
                level.nps_out_horizontal,
                horizontal_frequency.size,
                f"{level_label} horizontal NPS_out",
            )
            _positive_vector(
                level.nps_out_vertical,
                vertical_frequency.size,
                f"{level_label} vertical NPS_out",
            )
            if not _np_allclose(horizontal_frequency, vertical_frequency):
                blockers.append(f"{level_label} horizontal/vertical NPS profiles must use the same frequency grid.")
            if not (
                len(level.nps_artifact_references) >= 2
                and len(level.nps_artifact_references) == len(level.nps_artifact_sha256)
                and all(_text(value) for value in level.nps_artifact_references)
                and all(_valid_sha256(value) for value in level.nps_artifact_sha256)
                and len(set(level.nps_artifact_references))
                == len(level.nps_artifact_references)
                and len({value.casefold() for value in level.nps_artifact_sha256})
                == len(level.nps_artifact_sha256)
            ):
                blockers.append(f"{level_label} requires at least two uniquely referenced/hash-identified NPS source images.")
        except (TypeError, ValueError, OverflowError) as exc:
            blockers.append(f"{level_label} profile is invalid: {exc}")

    if sorted(multipliers) != sorted(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        blockers.append(f"{label} must contain each prescribed NPS exposure multiplier exactly once.")
    if len(nps_settings) == 7 and (
        len(set(nps_settings)) != 7 or any(not _text(value) for value in nps_settings)
    ):
        blockers.append(f"{label} requires seven unique NPS acquisition-setting references.")
    if len(kad_references) == 7 and (
        len(set(kad_references)) != 7 or any(not _text(value) for value in kad_references)
    ):
        blockers.append(f"{label} requires seven unique K_AD measurement references.")
    if len(sequence_indices) == 9 and sorted(sequence_indices) != list(range(1, 10)):
        blockers.append(
            f"{label} requires a unique, gap-free acquisition sequence index from 1 to 9 across two MTF and seven NPS/K_AD acquisitions."
        )
    return blockers


def _np_allclose(first: np.ndarray, second: np.ndarray) -> bool:
    return (
        first.shape == second.shape
        and bool(np.allclose(first, second, rtol=0.0, atol=1e-12))
    )


def _paired_pearson_correlations(
    calibration_parameter: np.ndarray,
    components: np.ndarray,
    tolerance: float,
) -> tuple[tuple[float | None, ...], str, tuple[str, ...]]:
    """Correlate one STP fit parameter with the four paired DQE components."""
    parameter_sd = float(np.std(calibration_parameter, ddof=1))
    if parameter_sd <= tolerance:
        return (
            (None, None, None, None),
            "UNDEFINED_ZERO_VARIANCE",
            IEC_EMPIRICAL_COMPONENT_ORDER,
        )

    correlations: list[float | None] = []
    unestimable: list[str] = []
    for index, component_name in enumerate(IEC_EMPIRICAL_COMPONENT_ORDER):
        component = components[:, index]
        component_sd = float(np.std(component, ddof=1))
        if component_sd <= tolerance:
            correlations.append(None)
            unestimable.append(component_name)
            continue
        covariance = float(np.cov(
            calibration_parameter,
            component,
            ddof=1,
        )[0, 1])
        coefficient = covariance / (parameter_sd * component_sd)
        correlations.append(float(np.clip(coefficient, -1.0, 1.0)))

    state = "PARTIALLY_ESTIMABLE" if unestimable else "ESTIMABLE"
    return tuple(correlations), state, tuple(unestimable)


def _shared_scope_blockers(
    blocks: Sequence[IECDQEExperimentalBlock],
) -> list[str]:
    fields = (
        "facility_reference",
        "scanner_profile_id",
        "operator_reference",
        "phantom_reference",
        "protocol_reference",
        "fixed_setup_reference",
        "beam_quality_reference",
        "spectrum_reference",
        "detector_calibration_state_reference",
        "flat_field_correction_reference",
        "image_pipeline_id",
        "dosimeter_calibration_reference",
        "detector_plane_correction_reference",
        "detector_plane_measurement_position_reference",
    )
    blockers: list[str] = []
    def _unique_count(values: Sequence[Any]) -> int:
        return len({repr(value) for value in values})

    for field in fields:
        values = [getattr(item, field) for item in blocks]
        if values and any(value != values[0] for value in values[1:]):
            blockers.append(
                f"All repeat blocks must hold {field} fixed; stratify separate scopes instead of pooling them."
            )
    if _unique_count([item.block_reference for item in blocks]) != len(blocks):
        blockers.append("Every independent repeat block requires a unique block reference.")
    if _unique_count([item.session_reference for item in blocks]) != len(blocks):
        blockers.append("Each block must come from a distinct independent session; within-session repeats are not independent blocks.")
    if _unique_count([item.stp_calibration_reference for item in blocks]) != len(blocks):
        blockers.append("Each independent block requires a distinct STP calibration shared only within that block.")
    timestamps = [_timestamp(item.acquired_at) for item in blocks]
    if any(value is None for value in timestamps):
        blockers.append("Every repeat block requires a timezone-aware acquisition timestamp.")
    elif len({value.isoformat() for value in timestamps if value is not None}) != len(blocks):
        blockers.append("Independent repeat blocks require distinct acquisition timestamps.")
    if _unique_count([item.first_hvl_measurement_reference for item in blocks]) != len(blocks):
        blockers.append("Each block requires a distinct first-HVL measurement reference.")
    return blockers


@dataclass(frozen=True)
class IECDQEBlockPreflight:
    block_reference: str
    status: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_reference": self.block_reference,
            "status": self.status,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class IECDQEPilotPreflightResult:
    study_id: str
    study_status: str
    minimum_independent_blocks: int
    submitted_block_count: int
    accepted_block_count: int
    quarantined_block_count: int
    rejected_block_count: int
    study_level_blockers: tuple[str, ...]
    blocks: tuple[IECDQEBlockPreflight, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": "ONCOPRECISION-IEC-DQE-PILOT-PREFLIGHT",
            "method_version": "1.0",
            "use": "research_only",
            "study_id": self.study_id,
            "study_status": self.study_status,
            "minimum_independent_blocks": self.minimum_independent_blocks,
            "submitted_block_count": self.submitted_block_count,
            "accepted_block_count": self.accepted_block_count,
            "quarantined_block_count": self.quarantined_block_count,
            "rejected_block_count": self.rejected_block_count,
            "study_level_blockers": list(self.study_level_blockers),
            "blocks": [item.to_dict() for item in self.blocks],
            "limitations": [
                "Preflight checks manifest structure, provenance references and declared numeric gates only.",
                "It does not verify the physical truth of calibrations, source documents or measurements.",
                "No block is silently omitted; a held study must be investigated and versioned before analysis.",
                "READY_FOR_PILOT_ANALYSIS is not confirmatory inference, equipment acceptance or IEC conformity.",
            ],
        }


def _pilot_hard_reject_reason(reason: str) -> bool:
    text = reason.casefold()
    hard_gates = (
        "outside the study-declared beam-quality tolerance",
        "stp calibration must satisfy the r^2 >= 0.99 fit gate",
        "must be positive and finite",
        "must be positive, finite",
        "non-positive nps_out",
        "mtf must be finite, non-negative",
        "mtf must start at zero frequency and unity dc",
        "mtf is invalid:",
    )
    return any(fragment in text for fragment in hard_gates)


def _block_artifact_tokens(block: IECDQEExperimentalBlock) -> tuple[str, ...]:
    tokens: list[str] = []
    stp_references = getattr(block, "stp_calibration_artifact_references", ())
    stp_hashes = getattr(block, "stp_calibration_artifact_sha256", ())
    if isinstance(stp_references, (tuple, list)):
        for reference in stp_references:
            if _text(reference):
                tokens.append(reference.casefold())
    if isinstance(stp_hashes, (tuple, list)):
        for digest in stp_hashes:
            if _text(digest):
                tokens.append(digest.casefold())
    for mtf in (
        getattr(block, "horizontal_mtf", None),
        getattr(block, "vertical_mtf", None),
    ):
        if isinstance(mtf, IECEmpiricalMTFInput):
            for value in (mtf.artifact_reference, mtf.artifact_sha256):
                if _text(value):
                    tokens.append(value.casefold())
    levels = getattr(block, "nps_levels", ())
    if isinstance(levels, (tuple, list)):
        for level in levels:
            if not isinstance(level, IECEmpiricalNPSLevelInput):
                continue
            for values in (
                level.nps_artifact_references,
                level.nps_artifact_sha256,
            ):
                if isinstance(values, (tuple, list)):
                    for value in values:
                        if _text(value):
                            tokens.append(value.casefold())
    return tuple(tokens)


def assess_iec_dqe_pilot_blocks(
    blocks: Sequence[IECDQEExperimentalBlock],
    config: IECEmpiricalUncertaintyConfig,
) -> IECDQEPilotPreflightResult:
    """Assess each block without estimating DQE or silently dropping evidence.

    ACCEPT_FOR_PILOT is assigned only when all block-level checks pass.
    REJECT identifies an incompatible/invalid measured result; QUARANTINE
    identifies incomplete provenance or a study-scope issue requiring review.
    The study is ready only when every submitted block is accepted and the
    prespecified minimum count is met.
    """
    if not isinstance(config, IECEmpiricalUncertaintyConfig):
        raise TypeError("config must be IECEmpiricalUncertaintyConfig.")
    try:
        records = tuple(blocks)
    except TypeError as exc:
        raise TypeError("blocks must be an iterable sequence.") from exc
    if any(not isinstance(block, IECDQEExperimentalBlock) for block in records):
        raise TypeError("Every pilot block must be IECDQEExperimentalBlock.")

    minimum = config.minimum_independent_blocks
    study_blockers: list[str] = []
    if not _text(config.study_id):
        study_blockers.append("A non-empty study_id is required.")
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 5:
        study_blockers.append("minimum_independent_blocks must be an integer of at least five.")
        minimum = 5
    if len(records) < minimum:
        study_blockers.append(
            f"Only {len(records)} block(s) were submitted; at least {minimum} independent complete blocks are required."
        )
    if (
        not _finite(config.reference_first_hvl_mm_al)
        or config.reference_first_hvl_mm_al <= 0.0
        or not _finite(config.first_hvl_relative_tolerance_percent)
        or config.first_hvl_relative_tolerance_percent < 0.0
    ):
        study_blockers.append(
            "A positive reference first-HVL and non-negative prospective relative tolerance are required."
        )

    reasons_by_index: list[list[str]] = []
    statuses: list[str] = []
    for index, block in enumerate(records):
        reasons = _validate_block(block, index)
        if (
            _finite(config.reference_first_hvl_mm_al)
            and config.reference_first_hvl_mm_al > 0.0
            and _finite(config.first_hvl_relative_tolerance_percent)
            and config.first_hvl_relative_tolerance_percent >= 0.0
            and _finite(block.first_hvl_mm_al)
            and block.first_hvl_mm_al > 0.0
        ):
            deviation = (
                abs(float(block.first_hvl_mm_al) - float(config.reference_first_hvl_mm_al))
                / float(config.reference_first_hvl_mm_al)
                * 100.0
            )
            if deviation > float(config.first_hvl_relative_tolerance_percent):
                reasons.append(
                    f"block[{index}] measured first HVL is outside the study-declared beam-quality tolerance."
                )
        reasons_by_index.append(reasons)
        if not reasons:
            statuses.append("ACCEPT_FOR_PILOT")
        elif any(_pilot_hard_reject_reason(reason) for reason in reasons):
            statuses.append("REJECT")
        else:
            statuses.append("QUARANTINE")

    # Shared experimental scope is an all-block design constraint. The
    # preflight does not guess which stratum should be retained.
    shared_scope = _shared_scope_blockers(records) if records else []
    if shared_scope:
        study_blockers.extend(shared_scope)
        for index, status in enumerate(statuses):
            if status == "ACCEPT_FOR_PILOT":
                statuses[index] = "QUARANTINE"
                reasons_by_index[index].append(
                    "The pooled study scope is inconsistent; create and review separate strata instead of auto-selecting a reference."
                )

    frequency_grid_blockers: list[str] = []

    def _frequency_equal(first_values: Any, second_values: Any) -> bool:
        try:
            first_array = np.asarray(first_values, dtype=np.float64)
            second_array = np.asarray(second_values, dtype=np.float64)
        except (TypeError, ValueError, OverflowError):
            return True
        return _np_allclose(first_array, second_array)

    if len(records) > 1:
        for axis, mtf_name in (
            (DQEFrequencyAxis.HORIZONTAL, "horizontal_mtf"),
            (DQEFrequencyAxis.VERTICAL, "vertical_mtf"),
        ):
            reference_mtf = getattr(records[0], mtf_name)
            for block_index, block in enumerate(records[1:], start=1):
                current_mtf = getattr(block, mtf_name)
                if (
                    isinstance(reference_mtf, IECEmpiricalMTFInput)
                    and isinstance(current_mtf, IECEmpiricalMTFInput)
                    and not _frequency_equal(
                        reference_mtf.frequency_cycles_per_mm,
                        current_mtf.frequency_cycles_per_mm,
                    )
                ):
                    frequency_grid_blockers.append(
                        f"{axis.value} MTF frequency grids differ between repeat blocks."
                    )
                    break
        for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
            reference_levels = [
                level for level in records[0].nps_levels
                if isinstance(level, IECEmpiricalNPSLevelInput)
                and _finite(level.exposure_multiplier)
                and math.isclose(
                    float(level.exposure_multiplier),
                    float(multiplier),
                    rel_tol=0.0,
                    abs_tol=1e-12,
                )
            ]
            if len(reference_levels) != 1:
                continue
            reference_level = reference_levels[0]
            for block in records[1:]:
                current_levels = [
                    level for level in block.nps_levels
                    if isinstance(level, IECEmpiricalNPSLevelInput)
                    and _finite(level.exposure_multiplier)
                    and math.isclose(
                        float(level.exposure_multiplier),
                        float(multiplier),
                        rel_tol=0.0,
                        abs_tol=1e-12,
                    )
                ]
                if len(current_levels) != 1:
                    continue
                current_level = current_levels[0]
                if (
                    not _frequency_equal(
                        reference_level.frequency_horizontal_cycles_per_mm,
                        current_level.frequency_horizontal_cycles_per_mm,
                    )
                    or not _frequency_equal(
                        reference_level.frequency_vertical_cycles_per_mm,
                        current_level.frequency_vertical_cycles_per_mm,
                    )
                ):
                    frequency_grid_blockers.append(
                        f"NPS frequency grids differ between repeat blocks at {float(multiplier):g}x exposure."
                    )
                    break
    if frequency_grid_blockers:
        for blocker in sorted(set(frequency_grid_blockers)):
            study_blockers.append(blocker)
        for index, status in enumerate(statuses):
            if status == "ACCEPT_FOR_PILOT":
                statuses[index] = "QUARANTINE"
                reasons_by_index[index].append(
                    "A shared frequency grid is required across all pooled repeat blocks."
                )

    token_owners: dict[str, list[int]] = {}
    for index, block in enumerate(records):
        for token in _block_artifact_tokens(block):
            token_owners.setdefault(token, []).append(index)
    duplicated_owners = {
        index
        for owners in token_owners.values()
        if len(owners) > 1
        for index in owners
    }
    if duplicated_owners:
        study_blockers.append(
            "Artifact references or SHA-256 hashes are reused across independent blocks."
        )
        for index in sorted(duplicated_owners):
            if statuses[index] == "ACCEPT_FOR_PILOT":
                statuses[index] = "QUARANTINE"
            reasons_by_index[index].append(
                "One or more source artifact references/hashes are duplicated across blocks."
            )

    assessments = tuple(
        IECDQEBlockPreflight(
            block_reference=(
                block.block_reference
                if _text(block.block_reference)
                else f"UNIDENTIFIED_BLOCK_{index + 1}"
            ),
            status=statuses[index],
            reasons=tuple(reasons_by_index[index]),
        )
        for index, block in enumerate(records)
    )
    accepted = sum(item.status == "ACCEPT_FOR_PILOT" for item in assessments)
    quarantined = sum(item.status == "QUARANTINE" for item in assessments)
    rejected = sum(item.status == "REJECT" for item in assessments)
    ready = (
        len(records) >= minimum
        and accepted == len(records)
        and quarantined == 0
        and rejected == 0
        and not study_blockers
    )
    return IECDQEPilotPreflightResult(
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        study_status="READY_FOR_PILOT_ANALYSIS" if ready else "HOLD",
        minimum_independent_blocks=minimum,
        submitted_block_count=len(records),
        accepted_block_count=accepted,
        quarantined_block_count=quarantined,
        rejected_block_count=rejected,
        study_level_blockers=tuple(study_blockers),
        blocks=assessments,
    )


def _collect_artifact_ids(
    blocks: Sequence[IECDQEExperimentalBlock],
) -> list[str]:
    identifiers: list[str] = []
    for block in blocks:
        identifiers.extend(block.stp_calibration_artifact_references)
        identifiers.extend(
            value.casefold() for value in block.stp_calibration_artifact_sha256
        )
        for mtf in (block.horizontal_mtf, block.vertical_mtf):
            identifiers.extend((mtf.artifact_reference, mtf.artifact_sha256.casefold()))
        for level in block.nps_levels:
            identifiers.extend(level.nps_artifact_references)
            identifiers.extend(value.casefold() for value in level.nps_artifact_sha256)
    return identifiers


def analyze_iec_dqe_empirical_uncertainty(
    blocks: Sequence[IECDQEExperimentalBlock],
    config: IECEmpiricalUncertaintyConfig,
) -> IECEmpiricalUncertaintyResult:
    """Estimate Type A covariance and assess first-order DQE via joint block MCM.

    Monte Carlo realizations resample the same complete block index across all
    seven exposure levels, both directions and every frequency bin. The
    resulting empirical joint distribution preserves shared STP and other
    within-block dependencies. It is descriptive of the observed repeat-block
    population, not a parametric Type B probability model.
    """
    if not isinstance(config, IECEmpiricalUncertaintyConfig):
        raise TypeError("config must be IECEmpiricalUncertaintyConfig")
    try:
        records = tuple(blocks)
    except TypeError as exc:
        raise TypeError("blocks must be an iterable sequence") from exc
    if any(not isinstance(item, IECDQEExperimentalBlock) for item in records):
        raise TypeError("Every repeat block must be IECDQEExperimentalBlock.")

    blockers: list[str] = []
    if not _text(config.study_id):
        blockers.append("A non-empty empirical uncertainty study_id is required.")
    if (
        isinstance(config.minimum_independent_blocks, bool)
        or not isinstance(config.minimum_independent_blocks, int)
        or config.minimum_independent_blocks < 5
    ):
        blockers.append("minimum_independent_blocks must be an integer of at least five.")
    if (
        isinstance(config.monte_carlo_draws, bool)
        or not isinstance(config.monte_carlo_draws, int)
        or config.monte_carlo_draws < 1000
    ):
        blockers.append("monte_carlo_draws must be an integer of at least 1000.")
    if (
        isinstance(config.random_seed, bool)
        or not isinstance(config.random_seed, int)
        or config.random_seed < 0
    ):
        blockers.append("random_seed must be a non-negative integer.")
    if not _finite(config.zero_variance_tolerance) or (
        config.zero_variance_tolerance < 0.0
    ):
        blockers.append("zero_variance_tolerance must be finite and non-negative.")
    if config.first_order_comparison_tolerance_percent is not None and (
        not _finite(config.first_order_comparison_tolerance_percent)
        or config.first_order_comparison_tolerance_percent < 0.0
    ):
        blockers.append("The optional first-order comparison tolerance must be finite and non-negative.")
    if (
        not _finite(config.reference_first_hvl_mm_al)
        or config.reference_first_hvl_mm_al <= 0.0
    ):
        blockers.append("A positive study reference first-HVL value in mm Al is required.")
    if (
        not _finite(config.first_hvl_relative_tolerance_percent)
        or config.first_hvl_relative_tolerance_percent < 0.0
    ):
        blockers.append("A finite, non-negative relative first-HVL tolerance is required.")
    if len(records) < max(
        5,
        config.minimum_independent_blocks
        if isinstance(config.minimum_independent_blocks, int) else 5,
    ):
        blockers.append("The study has fewer complete independent blocks than its declared minimum.")
    for index, block in enumerate(records):
        blockers.extend(_validate_block(block, index))
        if (
            _finite(config.reference_first_hvl_mm_al)
            and config.reference_first_hvl_mm_al > 0.0
            and _finite(config.first_hvl_relative_tolerance_percent)
            and config.first_hvl_relative_tolerance_percent >= 0.0
            and _finite(block.first_hvl_mm_al)
            and block.first_hvl_mm_al > 0.0
        ):
            hvl_deviation = (
                abs(float(block.first_hvl_mm_al) - float(config.reference_first_hvl_mm_al))
                / float(config.reference_first_hvl_mm_al)
                * 100.0
            )
            if hvl_deviation > float(config.first_hvl_relative_tolerance_percent):
                blockers.append(
                    f"block[{index}] measured first HVL is outside the study-declared beam-quality tolerance."
                )
    blockers.extend(_shared_scope_blockers(records))
    artifact_ids = _collect_artifact_ids(records)
    if len(artifact_ids) != len(set(artifact_ids)):
        blockers.append("Source MTF/NPS artifacts and hashes must be unique across every repeat block.")
    if blockers:
        return _empty_result(config, records, blockers)

    # Stable ordering makes serialized evidence and Monte Carlo runs reproducible.
    ordered = tuple(sorted(records, key=lambda item: _timestamp(item.acquired_at)))
    expected_multipliers = tuple(NPS_REQUIRED_EXPOSURE_MULTIPLIERS)
    mtf_frequency_by_axis: dict[DQEFrequencyAxis, np.ndarray] = {}
    nps_frequency_by_key: dict[
        tuple[float, DQEFrequencyAxis], np.ndarray
    ] = {}
    prepared: dict[
        tuple[float, DQEFrequencyAxis], list[np.ndarray]
    ] = {}

    for axis, mtf_name in (
        (DQEFrequencyAxis.HORIZONTAL, "horizontal_mtf"),
        (DQEFrequencyAxis.VERTICAL, "vertical_mtf"),
    ):
        reference_mtf = getattr(ordered[0], mtf_name)
        mtf_frequency_by_axis[axis] = _frequency(
            reference_mtf.frequency_cycles_per_mm,
            f"{axis.value} MTF",
        )
        for block in ordered:
            mtf_item = getattr(block, mtf_name)
            current_frequency = _frequency(
                mtf_item.frequency_cycles_per_mm,
                f"{axis.value} MTF",
            )
            if not _np_allclose(current_frequency, mtf_frequency_by_axis[axis]):
                return _empty_result(
                    config,
                    ordered,
                    (f"{axis.value} MTF frequency grids must be invariant across repeated blocks.",),
                )

    for multiplier in expected_multipliers:
        for axis in (DQEFrequencyAxis.HORIZONTAL, DQEFrequencyAxis.VERTICAL):
            values_by_block: list[np.ndarray] = []
            expected_frequency: np.ndarray | None = None
            for block in ordered:
                level = next(
                    item for item in block.nps_levels
                    if math.isclose(
                        float(item.exposure_multiplier),
                        multiplier,
                        rel_tol=0.0,
                        abs_tol=1e-12,
                    )
                )
                if axis is DQEFrequencyAxis.HORIZONTAL:
                    frequency_values = level.frequency_horizontal_cycles_per_mm
                    nps_values = level.nps_out_horizontal
                    mtf_item = block.horizontal_mtf
                else:
                    frequency_values = level.frequency_vertical_cycles_per_mm
                    nps_values = level.nps_out_vertical
                    mtf_item = block.vertical_mtf
                frequency = _frequency(
                    frequency_values,
                    f"{multiplier:g}x {axis.value} NPS_out",
                )
                if expected_frequency is None:
                    expected_frequency = frequency
                elif not _np_allclose(frequency, expected_frequency):
                    return _empty_result(
                        config,
                        ordered,
                        (f"{multiplier:g}x {axis.value} NPS frequency grids must be invariant across repeat blocks.",),
                    )
                nps = _positive_vector(
                    nps_values,
                    frequency.size,
                    f"{multiplier:g}x {axis.value} NPS_out",
                )
                mtf_frequency = mtf_frequency_by_axis[axis]
                if (
                    frequency[0] < mtf_frequency[0] - 1e-12
                    or frequency[-1] > mtf_frequency[-1] + 1e-12
                ):
                    return _empty_result(
                        config,
                        ordered,
                        (f"{multiplier:g}x {axis.value} NPS grid extends beyond measured MTF; empirical analysis does not extrapolate.",),
                    )
                mtf = np.interp(
                    frequency,
                    mtf_frequency,
                    np.asarray(mtf_item.mtf, dtype=np.float64),
                )
                kad = next(
                    item.kad_ugy for item in block.nps_levels
                    if math.isclose(
                        float(item.exposure_multiplier),
                        multiplier,
                        rel_tol=0.0,
                        abs_tol=1e-12,
                    )
                )
                components = np.column_stack((
                    mtf,
                    np.full(frequency.shape, block.snr_in_squared_per_mm2_per_ugy),
                    np.full(frequency.shape, kad),
                    nps,
                ))
                values_by_block.append(components)
            assert expected_frequency is not None
            key = (multiplier, axis)
            nps_frequency_by_key[key] = expected_frequency
            prepared[key] = values_by_block

    rng = np.random.default_rng(config.random_seed)
    # One complete block is drawn once per realization and reused across all
    # 14 curves and all frequencies; this is the essential paired design.
    draw_indices = rng.integers(0, len(ordered), size=config.monte_carlo_draws)
    sensitivity = np.asarray(IEC_EMPIRICAL_LOG_SENSITIVITY, dtype=np.float64)
    curves: list[IECEmpiricalDQECurve] = []
    unestimable_correlation_bins = 0
    above_tolerance_bins = 0

    for multiplier in expected_multipliers:
        for axis in (DQEFrequencyAxis.HORIZONTAL, DQEFrequencyAxis.VERTICAL):
            key = (multiplier, axis)
            frequency = nps_frequency_by_key[key]
            samples = np.stack(prepared[key], axis=0)  # blocks x bins x components
            output_bins: list[IECEmpiricalCovarianceBin] = []
            for bin_index, frequency_value in enumerate(frequency):
                component_samples = samples[:, bin_index, :]
                means = component_samples.mean(axis=0)
                slope_correlations, slope_state, slope_unestimable = (
                    _paired_pearson_correlations(
                        np.asarray(
                            [
                                block.stp_slope_pixel_value_per_ugy
                                for block in ordered
                            ],
                            dtype=np.float64,
                        ),
                        component_samples,
                        config.zero_variance_tolerance,
                    )
                )
                intercept_correlations, intercept_state, intercept_unestimable = (
                    _paired_pearson_correlations(
                        np.asarray(
                            [
                                block.stp_intercept_pixel_value
                                for block in ordered
                            ],
                            dtype=np.float64,
                        ),
                        component_samples,
                        config.zero_variance_tolerance,
                    )
                )
                empirical_dqe = (
                    np.square(component_samples[:, 0])
                    * component_samples[:, 1]
                    * component_samples[:, 2]
                    / component_samples[:, 3]
                )
                simulated_dqe = empirical_dqe[draw_indices]
                mc_mean = float(np.mean(simulated_dqe))
                mc_sd = float(np.std(simulated_dqe, ddof=1))
                q025, median, q975 = (
                    float(value)
                    for value in np.quantile(simulated_dqe, (0.025, 0.5, 0.975))
                )
                mc_relative_u = (
                    mc_sd / mc_mean if mc_mean > 0.0 else None
                )
                nominal_dqe = (
                    float(means[0] ** 2 * means[1] * means[2] / means[3])
                )
                mean_shift = (
                    (mc_mean - nominal_dqe) / nominal_dqe * 100.0
                    if nominal_dqe > 0.0 else None
                )

                relative_covariance: np.ndarray | None = None
                relative_correlation: np.ndarray | None = None
                first_order_u: float | None = None
                unestimable: tuple[str, ...] = ()
                if np.all(means > 0.0):
                    relative_samples = component_samples / means[None, :] - 1.0
                    relative_covariance = np.cov(
                        relative_samples,
                        rowvar=False,
                        ddof=1,
                    )
                    relative_covariance = 0.5 * (
                        relative_covariance + relative_covariance.T
                    )
                    variances = np.diag(relative_covariance)
                    standard_deviations = np.sqrt(np.maximum(variances, 0.0))
                    undefined = standard_deviations <= config.zero_variance_tolerance
                    if np.any(undefined):
                        correlation_state = (
                            IECEmpiricalCorrelationState.UNDEFINED_ZERO_VARIANCE
                        )
                        unestimable = tuple(
                            IEC_EMPIRICAL_COMPONENT_ORDER[index]
                            for index in np.flatnonzero(undefined)
                        )
                        unestimable_correlation_bins += 1
                    else:
                        relative_correlation = relative_covariance / np.outer(
                            standard_deviations,
                            standard_deviations,
                        )
                        relative_correlation = 0.5 * (
                            relative_correlation + relative_correlation.T
                        )
                        correlation_state = IECEmpiricalCorrelationState.ESTIMABLE
                    first_order_variance = float(
                        sensitivity @ relative_covariance @ sensitivity
                    )
                    if first_order_variance < -1e-12:
                        return _empty_result(
                            config,
                            ordered,
                            (f"{multiplier:g}x {axis.value} covariance at {frequency_value:g} cycles/mm produced negative first-order variance.",),
                        )
                    first_order_u = math.sqrt(max(first_order_variance, 0.0))
                else:
                    correlation_state = (
                        IECEmpiricalCorrelationState.UNDEFINED_NON_POSITIVE_MEAN
                    )
                    unestimable = tuple(
                        IEC_EMPIRICAL_COMPONENT_ORDER[index]
                        for index in np.flatnonzero(means <= 0.0)
                    )
                    unestimable_correlation_bins += 1

                difference_percent: float | None = None
                comparison_state = "NOT_ASSESSED"
                if first_order_u is not None and mc_relative_u is not None:
                    if first_order_u > config.zero_variance_tolerance:
                        difference_percent = (
                            abs(mc_relative_u - first_order_u)
                            / first_order_u * 100.0
                        )
                    elif mc_relative_u <= config.zero_variance_tolerance:
                        difference_percent = 0.0
                    else:
                        difference_percent = None
                    tolerance = config.first_order_comparison_tolerance_percent
                    if tolerance is None:
                        comparison_state = "NOT_ASSESSED"
                    elif difference_percent is None:
                        comparison_state = "INDETERMINATE_ZERO_FIRST_ORDER_UNCERTAINTY"
                    elif difference_percent <= tolerance:
                        comparison_state = "FIRST_ORDER_WITHIN_DECLARED_TOLERANCE"
                    else:
                        comparison_state = "FIRST_ORDER_DIFFERS_FROM_MONTE_CARLO"
                        above_tolerance_bins += 1

                covariance_tuple = (
                    None if relative_covariance is None
                    else tuple(
                        tuple(float(value) for value in row)
                        for row in relative_covariance
                    )
                )
                correlation_tuple = (
                    None if relative_correlation is None
                    else tuple(
                        tuple(float(value) for value in row)
                        for row in relative_correlation
                    )
                )
                output_bins.append(IECEmpiricalCovarianceBin(
                    frequency_cycles_per_mm=float(frequency_value),
                    component_mean_values=tuple(float(value) for value in means),
                    relative_covariance_matrix=covariance_tuple,
                    relative_correlation_matrix=correlation_tuple,
                    correlation_state=correlation_state,
                    unestimable_components=unestimable,
                    stp_slope_pearson_correlations=slope_correlations,
                    stp_slope_correlation_state=slope_state,
                    stp_slope_unestimable_components=slope_unestimable,
                    stp_intercept_pearson_correlations=intercept_correlations,
                    stp_intercept_correlation_state=intercept_state,
                    stp_intercept_unestimable_components=intercept_unestimable,
                    first_order_relative_standard_uncertainty=first_order_u,
                    monte_carlo_mean_dqe=mc_mean,
                    monte_carlo_standard_uncertainty=mc_sd,
                    monte_carlo_relative_standard_uncertainty=mc_relative_u,
                    empirical_q025_dqe=q025,
                    empirical_median_dqe=median,
                    empirical_q975_dqe=q975,
                    first_order_vs_monte_carlo_difference_percent=difference_percent,
                    monte_carlo_mean_shift_percent=mean_shift,
                    comparison_state=comparison_state,
                ))
            curves.append(IECEmpiricalDQECurve(
                exposure_multiplier=multiplier,
                axis=axis,
                frequency_cycles_per_mm=tuple(float(value) for value in frequency),
                bins=tuple(output_bins),
            ))

    checks = [
        QCCheck(
            "independent_repeat_block_design",
            QCStatus.PASS,
            "Each complete block has a distinct session and STP calibration; its STP reference is shared by both directional MTF inputs and all seven NPS levels.",
            {
                "independent_block_count": len(ordered),
                "stp_calibration_references": tuple(
                    item.stp_calibration_reference for item in ordered
                ),
                "block_resampling_unit": "COMPLETE_EXPERIMENTAL_BLOCK",
            },
        ),
        QCCheck(
            "beam_quality_hvl_scope",
            QCStatus.PASS,
            "Every independently measured first-HVL value lies within the study-declared reference/tolerance and shares the declared beam-quality/spectrum scope.",
            {
                "reference_first_hvl_mm_al": config.reference_first_hvl_mm_al,
                "first_hvl_values_mm_al": tuple(item.first_hvl_mm_al for item in ordered),
                "relative_tolerance_percent": config.first_hvl_relative_tolerance_percent,
                "measurement_references": tuple(
                    item.first_hvl_measurement_reference for item in ordered
                ),
            },
        ),
        QCCheck(
            "experimental_scope_and_shared_sources",
            QCStatus.REVIEW_REQUIRED,
            "The repeat study fixes facility, scanner, operator, phantom, protocol, beam quality, processing and dosimeter-calibration references; fixed common-source Type B uncertainty is not estimated by repeat-block variation.",
            {
                "dosimeter_calibration_reference": ordered[0].dosimeter_calibration_reference,
                "detector_calibration_state_reference": ordered[0].detector_calibration_state_reference,
                "flat_field_correction_reference": ordered[0].flat_field_correction_reference,
                "image_pipeline_id": ordered[0].image_pipeline_id,
            },
        ),
        QCCheck(
            "empirical_covariance_and_monte_carlo",
            QCStatus.REVIEW_REQUIRED,
            "Relative Type A covariance is estimated from paired complete blocks. The empirical Monte Carlo resamples one whole block index per draw across all curves and bins.",
            {
                "draws": config.monte_carlo_draws,
                "random_seed": config.random_seed,
                "component_order": IEC_EMPIRICAL_COMPONENT_ORDER,
                "log_sensitivity": IEC_EMPIRICAL_LOG_SENSITIVITY,
                "stp_calibration_diagnostics": (
                    "PER_FREQUENCY_PEARSON_CORRELATION_WITH_SLOPE_AND_INTERCEPT; "
                    "DIAGNOSTIC_ONLY_NOT_ADDED_AS_EXTRA_DQE_SENSITIVITY_TERMS"
                ),
                "covariance_bins_with_undefined_pearson_correlation": (
                    unestimable_correlation_bins
                ),
                "bins_exceeding_declared_first_order_difference_tolerance": (
                    above_tolerance_bins
                ),
                "first_order_comparison_tolerance_percent": (
                    config.first_order_comparison_tolerance_percent
                ),
            },
        ),
    ]
    if unestimable_correlation_bins:
        checks.append(QCCheck(
            "correlation_estimability",
            QCStatus.WARNING,
            "Pearson correlations are not emitted where a component has zero empirical variance; the estimated covariance matrix is retained without fabricating undefined correlation coefficients.",
            {"unestimable_bins": unestimable_correlation_bins},
        ))
    if above_tolerance_bins:
        checks.append(QCCheck(
            "first_order_nonlinearity_screen",
            QCStatus.WARNING,
            "The Monte Carlo relative standard uncertainty differs from first-order propagation beyond the study-declared comparison tolerance in one or more bins.",
            {"affected_bins": above_tolerance_bins},
        ))
    if config.first_order_comparison_tolerance_percent is None:
        checks.append(QCCheck(
            "first_order_nonlinearity_screen",
            QCStatus.REVIEW_REQUIRED,
            "No decision threshold was declared; first-order versus Monte Carlo differences are reported but not classified as acceptable or unacceptable.",
            {"comparison": "NOT_ASSESSED"},
        ))
    checks.append(QCCheck(
        "scope_limitations",
        QCStatus.REVIEW_REQUIRED,
        "Empirical resampling characterizes observed complete-block variability only. It does not supply Type B PDFs, common dosimeter-certificate uncertainty, unobserved calibration drift or a complete JCGM 101/GUM budget.",
        {
            "gum_coverage_interval_claim": False,
            "full_2d_dqe_map": False,
            "clinical_interpretation": False,
            "equipment_acceptance": False,
            "full_iec_conformity": False,
        },
    ))

    return IECEmpiricalUncertaintyResult(
        method_id=IEC_EMPIRICAL_UNCERTAINTY_METHOD_ID,
        method_version=IEC_EMPIRICAL_UNCERTAINTY_METHOD_VERSION,
        study_id=config.study_id,
        state=IECEmpiricalUncertaintyState.ESTIMATED,
        qc_report=build_qc_report("iec_dqe_empirical_uncertainty", checks),
        independent_block_count=len(ordered),
        monte_carlo_draws=config.monte_carlo_draws,
        random_seed=config.random_seed,
        minimum_independent_blocks=config.minimum_independent_blocks,
        component_order=IEC_EMPIRICAL_COMPONENT_ORDER,
        log_sensitivity=IEC_EMPIRICAL_LOG_SENSITIVITY,
        block_references=tuple(item.block_reference for item in ordered),
        session_references=tuple(item.session_reference for item in ordered),
        stp_calibration_references=tuple(
            item.stp_calibration_reference for item in ordered
        ),
        common_dosimeter_calibration_reference=(
            ordered[0].dosimeter_calibration_reference
        ),
        common_detector_calibration_state_reference=(
            ordered[0].detector_calibration_state_reference
        ),
        common_flat_field_correction_reference=(
            ordered[0].flat_field_correction_reference
        ),
        common_image_pipeline_id=ordered[0].image_pipeline_id,
        reference_first_hvl_mm_al=float(config.reference_first_hvl_mm_al),
        first_hvl_relative_tolerance_percent=float(
            config.first_hvl_relative_tolerance_percent
        ),
        first_order_comparison_tolerance_percent=(
            config.first_order_comparison_tolerance_percent
        ),
        curves=tuple(curves),
        limitations=(
            "The empirical distribution is formed by resampling complete observed blocks with replacement; it is not a parametric Type B probability model.",
            "Every block's measured first HVL is checked against a study-declared reference and relative tolerance; this does not replace traceable beam-quality metrology.",
            "STP calibration provenance requires at least three distinct source acquisitions and their SHA-256 hashes; the R-squared fit statistic alone is not sufficient traceability.",
            "The block is the shared experimental unit: one STP calibration is applied to both directional MTF images and all seven NPS levels in that block.",
            "At least five blocks permits a full-rank sample covariance for four components in principle, but does not guarantee statistical adequacy; study design and confidence in correlations require more repeats and expert review.",
            "Pearson correlation is mathematically undefined when a component has zero empirical variance; the covariance matrix is retained and correlation is explicitly omitted for that bin.",
            "The NPS profiles include the zero-frequency bin and MTF is normalized to unity at DC; zero-variance DC correlation is therefore expected for normalized MTF and is not fabricated.",
            "The first-order comparison uses the relative log-sensitivity (2, 1, 1, -1); its discrepancy is descriptive unless the study declares a comparison tolerance.",
            "Empirical q0.025/q0.975 values are descriptive repeat-block quantiles, not a GUM 95 percent coverage interval.",
            "Common Type B sources held fixed across blocks, including dosimeter calibration certificate and detector/processing references, are not estimated from repeatability; quantify them separately and combine only with a justified joint model.",
            "Monte Carlo resampling captures within-block cross-component, cross-frequency, directional and exposure-level dependence by using one block index per realization, but does not estimate a full global covariance matrix across all output bins.",
            "The result contains 14 one-dimensional directional exposure-level curves; it does not construct a full two-dimensional DQE(u,v) surface.",
            "Synthetic tests establish software behavior only, not physical DQE accuracy, complete IEC 62220-1-2 conformity, clinical validity or equipment acceptance.",
        ),
    )
