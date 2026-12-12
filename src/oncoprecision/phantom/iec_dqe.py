"""IEC 62220-1-2 W_in/W_out mammography DQE research implementation.

The pipeline explicitly applies the inverse signal-transfer function to the
For Processing NPS and MTF images. It then calculates DQE using
MTF(u,v)^2 * [SNR_in^2 * K_AD] / NPS_out(u,v).

This implements the published IEC equation path, but does not claim complete
IEC conformity or physical/metrological validation of every acquisition step.
"""
from dataclasses import dataclass, replace
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.phantom.dqe import DQEAirKermaAtDetector, DQEFrequencyAxis
from oncoprecision.phantom.iec_stp import (
    IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT,
    IECSignalTransferCalibrationResult,
    IECSTPState,
    apply_iec_inverse_conversion,
)
from oncoprecision.phantom.mtf import (
    MTFAnalysisState,
    MammographyMTFConfig,
    MammographyMTFExposure,
    MammographyMTFResult,
    analyze_iaea_mammography_mtf,
)
from oncoprecision.phantom.nps import (
    MammographyNPSConfig,
    MammographyNPSExposure,
    MammographyNPSResult,
    NPSAnalysisState,
    analyze_mammography_nps,
)
from oncoprecision.phantom.response_noise import KermaSource
from oncoprecision.phantom.nps_series import (
    NPSMultiLevelState,
    MammographyNPSLevelInput,
    MammographyNPSMultiLevelResult,
    NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
)
from oncoprecision.qc.engine import build_qc_report


IEC_DQE_METHOD_ID = "ONCOPRECISION-IEC-62220-1-2-DQE-WIN-WOUT"
IEC_DQE_METHOD_VERSION = "1.0"
IEC_DQE_FORMULA_REFERENCE = (
    "IEC 62220-1-2:2007 §6.1–6.3; "
    "Dobrzyńska et al. (2022), Eqs. (1)–(3)"
)
IEC_DQE_FORMULA = "DQE(u,v) = MTF(u,v)^2 * [SNR_in^2 * K_AD] / NPS_out(u,v)"
IEC_DQE_UNCERTAINTY_COMPONENT_ORDER = (
    "MTF",
    "SNR_IN_SQUARED",
    "K_AD",
    "NPS_OUT",
)
IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT = "FIRST_ORDER_GUM_RSS_INDEPENDENT"
IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE = "FIRST_ORDER_GUM_RELATIVE_COVARIANCE"


class IECDQEState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    CALCULATED = "CALCULATED"


@dataclass(frozen=True)
class IECLinearizedMTFInput:
    """Directional MTF generated from an image transformed by the same STP."""

    axis: DQEFrequencyAxis
    mtf_result: MammographyMTFResult
    stp_calibration_reference: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    relative_standard_uncertainty: tuple[float, ...]
    uncertainty_reference: str


@dataclass(frozen=True)
class IECOutputNPSUncertainty:
    """Externally justified relative standard uncertainty vectors for W_out."""

    exposure_multiplier: float
    horizontal_relative_standard_uncertainty: tuple[float, ...]
    vertical_relative_standard_uncertainty: tuple[float, ...]
    uncertainty_reference: str


@dataclass(frozen=True)
class IECDQERelativeCovariance:
    """Per-frequency correlation matrices for relative DQE input uncertainties.

    Each matrix is 4x4, row-major in IEC_DQE_UNCERTAINTY_COMPONENT_ORDER.
    Matrices are Pearson correlation coefficients of the input estimates, not
    covariance values. Marginal relative standard uncertainties remain in the
    existing STP, MTF, K_AD and W_out evidence records.
    """

    exposure_multiplier: float
    axis: DQEFrequencyAxis
    frequency_cycles_per_mm: tuple[float, ...]
    correlation_matrices: tuple[tuple[tuple[float, ...], ...], ...]
    uncertainty_reference: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "exposure_multiplier": self.exposure_multiplier,
            "axis": self.axis.value,
            "frequency_cycles_per_mm": list(self.frequency_cycles_per_mm),
            "correlation_matrices": [
                [list(row) for row in matrix]
                for matrix in self.correlation_matrices
            ],
            "uncertainty_reference": self.uncertainty_reference,
            "component_order": list(IEC_DQE_UNCERTAINTY_COMPONENT_ORDER),
        }


@dataclass(frozen=True)
class IECDQESettings:
    study_id: str
    scanner_profile_id: str
    reference_exposure_level_reference: str
    reference_detector_plane_kerma_ugy: float
    relative_detector_plane_kerma_tolerance_percent: float
    direction_alignment_tolerance_deg: float
    minimum_frequency_bins: int
    expanded_uncertainty_coverage_factor: float
    uncertainty_independence_attested: bool
    uncertainty_independence_reference: str


@dataclass(frozen=True)
class IECDQECurve:
    exposure_multiplier: float
    axis: DQEFrequencyAxis
    frequency_cycles_per_mm: tuple[float, ...]
    presampling_mtf: tuple[float, ...]
    input_noise_power: float
    output_noise_power_spectrum: tuple[float, ...]
    output_noise_power_unit: str
    dqe: tuple[float, ...]
    relative_standard_uncertainty: tuple[float, ...]
    standard_uncertainty: tuple[float, ...]
    expanded_uncertainty: tuple[float, ...]
    mtf_relative_standard_uncertainty: tuple[float, ...]
    snr_in_squared_relative_standard_uncertainty: tuple[float, ...]
    kad_relative_standard_uncertainty: tuple[float, ...]
    nps_out_relative_standard_uncertainty: tuple[float, ...]
    relative_uncertainty_correlation_matrices: tuple[
        tuple[tuple[float, ...], ...], ...
    ]
    covariance_contribution_relative_variance: tuple[float, ...]
    uncertainty_covariance_reference: str
    coverage_factor: float
    input_frequency_bin_count: int
    valid_frequency_bin_count: int
    omitted_frequency_bin_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "exposure_multiplier": self.exposure_multiplier,
            "axis": self.axis.value,
            "frequency_cycles_per_mm": list(self.frequency_cycles_per_mm),
            "presampling_mtf": list(self.presampling_mtf),
            "input_noise_power": self.input_noise_power,
            "input_noise_power_unit": "photons/mm2",
            "output_noise_power_spectrum": list(
                self.output_noise_power_spectrum
            ),
            "output_noise_power_unit": self.output_noise_power_unit,
            "dqe": list(self.dqe),
            "relative_standard_uncertainty": list(
                self.relative_standard_uncertainty
            ),
            "standard_uncertainty": list(self.standard_uncertainty),
            "expanded_uncertainty": list(self.expanded_uncertainty),
            "component_relative_standard_uncertainty": {
                "mtf": list(self.mtf_relative_standard_uncertainty),
                "snr_in_squared": list(self.snr_in_squared_relative_standard_uncertainty),
                "kad": list(self.kad_relative_standard_uncertainty),
                "nps_out": list(self.nps_out_relative_standard_uncertainty),
            },
            "relative_uncertainty_correlation_matrices": [
                [list(row) for row in matrix]
                for matrix in self.relative_uncertainty_correlation_matrices
            ],
            "covariance_contribution_relative_variance": list(
                self.covariance_contribution_relative_variance
            ),
            "uncertainty_covariance_reference": self.uncertainty_covariance_reference,
            "coverage_factor": self.coverage_factor,
            "input_frequency_bin_count": self.input_frequency_bin_count,
            "valid_frequency_bin_count": self.valid_frequency_bin_count,
            "omitted_frequency_bin_count": self.omitted_frequency_bin_count,
        }


@dataclass(frozen=True)
class IECDQEResult:
    method_id: str
    method_version: str
    formula_reference: str
    formula: str
    study_id: str
    state: IECDQEState
    qc_report: QCReport
    scanner_profile_id: str
    stp_calibration_reference: str
    stp_slope_pixel_value_per_ugy: float | None
    stp_intercept_pixel_value: float | None
    stp_response_r_squared: float | None
    snr_in_squared_per_mm2_per_ugy: float | None
    snr_in_squared_uncertainty: float | None
    snr_in_squared_calculation_reference: str
    snr_in_squared_uncertainty_reference: str
    beam_quality_reference: str
    spectrum_reference: str
    first_hvl_mm_al: float | None
    hvl_measurement_reference: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    image_pipeline_id: str
    reference_exposure_level_reference: str
    reference_detector_plane_kerma_ugy: float | None
    relative_detector_plane_kerma_tolerance_percent: float | None
    dosimeter_calibration_reference: str
    detector_plane_correction_reference: str
    detector_plane_measurement_position_reference: str
    mtf_exposure_setting_reference: str
    mtf_artifact_references: tuple[str, ...]
    mtf_artifact_sha256: tuple[str, ...]
    nps_level_references: tuple[str, ...]
    nps_acquisition_setting_references: tuple[str, ...]
    kad_measurement_references: tuple[str, ...]
    uncertainty_independence_reference: str
    uncertainty_model: str
    uncertainty_component_order: tuple[str, ...]
    uncertainty_covariance_references: tuple[str, ...]
    expanded_uncertainty_coverage_factor: float | None
    curves: tuple[IECDQECurve, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "formula_reference": self.formula_reference,
            "formula": self.formula,
            "study_id": self.study_id,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scope": {
                "scanner_profile_id": self.scanner_profile_id,
                "stp_calibration_reference": self.stp_calibration_reference,
                "stp_slope_pixel_value_per_ugy": (
                    self.stp_slope_pixel_value_per_ugy
                ),
                "stp_intercept_pixel_value": self.stp_intercept_pixel_value,
                "stp_response_r_squared": self.stp_response_r_squared,
                "detector_calibration_state_reference": (
                    self.detector_calibration_state_reference
                ),
                "flat_field_correction_reference": (
                    self.flat_field_correction_reference
                ),
                "flat_field_correction_applied": (
                    self.flat_field_correction_applied
                ),
                "image_pipeline_id": self.image_pipeline_id,
                "reference_exposure_level_reference": (
                    self.reference_exposure_level_reference
                ),
            },
            "input_noise_power": {
                "snr_in_squared_per_mm2_per_ugy": (
                    self.snr_in_squared_per_mm2_per_ugy
                ),
                "relative_standard_uncertainty": (
                    self.snr_in_squared_uncertainty
                ),
                "calculation_reference": (
                    self.snr_in_squared_calculation_reference
                ),
                "uncertainty_reference": (
                    self.snr_in_squared_uncertainty_reference
                ),
                "beam_quality_reference": self.beam_quality_reference,
                "spectrum_reference": self.spectrum_reference,
                "first_hvl_mm_al": self.first_hvl_mm_al,
                "hvl_measurement_reference": self.hvl_measurement_reference,
                "reference_detector_plane_kerma_ugy": (
                    self.reference_detector_plane_kerma_ugy
                ),
            },
            "dosimetry": {
                "relative_detector_plane_kerma_tolerance_percent": (
                    self.relative_detector_plane_kerma_tolerance_percent
                ),
                "dosimeter_calibration_reference": (
                    self.dosimeter_calibration_reference
                ),
                "detector_plane_correction_reference": (
                    self.detector_plane_correction_reference
                ),
                "measurement_position_reference": (
                    self.detector_plane_measurement_position_reference
                ),
                "kad_measurement_references": list(
                    self.kad_measurement_references
                ),
            },
            "mtf": {
                "exposure_setting_reference": self.mtf_exposure_setting_reference,
                "artifact_references": list(self.mtf_artifact_references),
                "artifact_sha256": list(self.mtf_artifact_sha256),
                "directions": ["HORIZONTAL", "VERTICAL"],
            },
            "nps": {
                "exposure_level_references": list(self.nps_level_references),
                "acquisition_setting_references": list(
                    self.nps_acquisition_setting_references
                ),
                "exposure_multipliers": list(NPS_REQUIRED_EXPOSURE_MULTIPLIERS),
                "linearization": "IEC_INVERSE_SIGNAL_TRANSFER",
                "output_noise_power": "NPS_OUT_NOT_NNPS",
            },
            "uncertainty_model": {
                "model": self.uncertainty_model,
                "component_order": list(self.uncertainty_component_order),
                "independence_attested": (
                    self.uncertainty_model == IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
                ),
                "independence_reference": self.uncertainty_independence_reference,
                "covariance_references": list(
                    self.uncertainty_covariance_references
                ),
                "expanded_coverage_factor": self.expanded_uncertainty_coverage_factor,
                "propagation": (
                    "g^T D R D g; g=(2,1,1,-1), relative standard uncertainties"
                    if self.uncertainty_model == IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE
                    else (
                        "sqrt((2*u_MTF)^2 + u_SNRin2^2 + u_KAD^2 + u_NPSout^2)"
                        if self.uncertainty_model == IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
                        else "NOT_EVALUATED"
                    )
                ),
                "linearization_order": "FIRST_ORDER",
                "cross_frequency_covariance_modeled": False,
            },
            "curves": [item.to_dict() for item in self.curves],
            "exposure_multipliers": list(NPS_REQUIRED_EXPOSURE_MULTIPLIERS),
            "directions": ["HORIZONTAL", "VERTICAL"],
            "output_domain": "ONE_DIMENSIONAL_HORIZONTAL_AND_VERTICAL_AXIAL_CUTS",
            "full_2d_dqe_map": False,
            "equipment_acceptance": False,
            "clinical_interpretation": False,
            "regulatory_conformity_claim": False,
            "full_iec_62220_1_2_validation": False,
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


def _sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _angle_difference_180(first: float, second: float) -> float:
    return abs((first - second + 90.0) % 180.0 - 90.0)


def _validate_relative_correlation_record(
    item: IECDQERelativeCovariance,
    expected_frequency: np.ndarray,
    label: str,
) -> tuple[np.ndarray | None, list[str]]:
    """Validate per-frequency 4x4 Pearson correlation matrices."""
    blockers: list[str] = []
    try:
        raw_frequency = np.asarray(item.frequency_cycles_per_mm)
        raw_matrices = np.asarray(item.correlation_matrices)
        if not np.isrealobj(raw_frequency) or not np.isrealobj(raw_matrices):
            return None, [f"{label} covariance arrays must contain real-valued numbers."]
        frequency = np.asarray(raw_frequency, dtype=np.float64)
        matrices = np.asarray(raw_matrices, dtype=np.float64)
    except (TypeError, ValueError, OverflowError):
        return None, [f"{label} covariance arrays must be rectangular numeric sequences."]

    if frequency.ndim != 1 or frequency.size < 2 or (
        not np.isfinite(frequency).all()
        or np.any(frequency < 0.0)
        or np.any(np.diff(frequency) <= 0.0)
    ):
        blockers.append(f"{label} covariance frequency axis must be finite, non-negative and strictly increasing.")
    if frequency.shape != expected_frequency.shape or not np.allclose(
        frequency, expected_frequency, rtol=0.0, atol=1e-12
    ):
        blockers.append(f"{label} covariance frequency axis must exactly match its NPS profile grid.")
    if matrices.shape != (frequency.size, 4, 4):
        blockers.append(f"{label} requires one 4x4 correlation matrix for every NPS frequency bin.")
        return None, blockers
    if not np.isfinite(matrices).all():
        blockers.append(f"{label} correlation matrices must contain finite values.")
        return None, blockers
    if np.any(np.abs(matrices) > 1.0 + 1e-10):
        blockers.append(f"{label} correlation coefficients must lie in [-1, 1].")
    if not np.allclose(
        matrices, np.swapaxes(matrices, 1, 2), rtol=0.0, atol=1e-10
    ):
        blockers.append(f"{label} correlation matrices must be symmetric.")
        return None, blockers
    diagonal = np.diagonal(matrices, axis1=1, axis2=2)
    if not np.allclose(diagonal, 1.0, rtol=0.0, atol=1e-8):
        blockers.append(f"{label} correlation matrices must have unit diagonal.")
    symmetric_matrices = 0.5 * (matrices + np.swapaxes(matrices, 1, 2))
    for index, matrix in enumerate(symmetric_matrices):
        try:
            eigenvalues = np.linalg.eigvalsh(matrix)
        except np.linalg.LinAlgError:
            blockers.append(f"{label} correlation matrix at bin {index} could not be decomposed.")
            continue
        if float(eigenvalues.min()) < -1e-8:
            blockers.append(
                f"{label} correlation matrix at bin {index} is not positive semidefinite."
            )
    if blockers:
        return None, blockers
    return symmetric_matrices, []


def analyze_iec_nps_level(
    exposures: Sequence[MammographyNPSExposure],
    config: MammographyNPSConfig,
    calibration: IECSignalTransferCalibrationResult,
) -> MammographyNPSResult:
    """Apply the STP inverse conversion to raw flat-fields, then calculate W_out.

    Input pixels must be raw For Processing detector values. Passing an image
    already linearized by another procedure is rejected to prevent double
    conversion. The returned NPS uses the photon-fluence-equivalent signal.
    """
    if not isinstance(calibration, IECSignalTransferCalibrationResult):
        raise TypeError("calibration must be an IECSignalTransferCalibrationResult")
    if calibration.state is not IECSTPState.CALIBRATED:
        raise ValueError("A calibrated IEC signal-transfer result is required.")
    if not isinstance(config, MammographyNPSConfig):
        raise TypeError("config must be a MammographyNPSConfig")
    if (
        config.scanner_profile_id != calibration.scanner_profile_id
        or config.detector_calibration_state_reference
        != calibration.detector_calibration_state_reference
        or config.flat_field_correction_reference
        != calibration.flat_field_correction_reference
        or config.flat_field_correction_applied
        is not calibration.flat_field_correction_applied
    ):
        raise ValueError(
            "NPS scope, detector calibration, flat-field correction or pipeline "
            "differs from the STP calibration."
        )
    if config.linearized_signal_unit != IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT:
        raise ValueError(
            "IEC NPS output must use photon-fluence-equivalent signal units."
        )
    if (
        not isinstance(config.flat_field_correction_applied, bool)
        or not _text(config.detector_calibration_state_reference)
        or not _text(config.flat_field_correction_reference)
    ):
        raise ValueError(
            "IEC NPS requires explicit detector calibration, flat-field correction "
            "and pipeline provenance."
        )

    try:
        records = tuple(exposures)
    except TypeError as exc:
        raise TypeError("NPS exposures must be an iterable sequence") from exc
    if not records:
        raise ValueError("At least one raw NPS exposure is required.")

    converted_records: list[MammographyNPSExposure] = []
    for index, item in enumerate(records):
        if not isinstance(item, MammographyNPSExposure):
            raise TypeError(
                "Every IEC NPS exposure must be a MammographyNPSExposure."
            )
        if item.linearized_pixels is True:
            raise ValueError(
                f"NPS exposure {index} is already marked linearized; "
                "double conversion is not allowed."
            )
        if item.linearized_pixels is not False:
            raise ValueError(
                f"NPS exposure {index} has an unknown pixel linearization state."
            )
        if item.image_pipeline_id != calibration.image_pipeline_id:
            raise ValueError(
                f"NPS exposure {index} pipeline differs from the STP calibration."
            )
        try:
            converted = apply_iec_inverse_conversion(
                item.pixels,
                item.metadata,
                image_artifact_reference=item.image_artifact_reference,
                image_artifact_sha256=item.image_artifact_sha256,
                image_pipeline_id=item.image_pipeline_id,
                detector_calibration_state_reference=(
                    calibration.detector_calibration_state_reference
                ),
                flat_field_correction_reference=(
                    calibration.flat_field_correction_reference
                ),
                flat_field_correction_applied=(
                    calibration.flat_field_correction_applied
                ),
                exposure_setting_reference=item.exposure_setting_reference,
                calibration=calibration,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"IEC inverse conversion failed for NPS exposure {index}: {exc}"
            ) from exc
        converted_records.append(replace(
            item,
            pixels=converted.pixels,
            linearized_pixels=True,
            linearization_reference=calibration.calibration_reference,
        ))

    return analyze_mammography_nps(tuple(converted_records), config)


def analyze_iec_mammography_mtf(
    exposure: MammographyMTFExposure,
    config: MammographyMTFConfig,
    calibration: IECSignalTransferCalibrationResult,
    *,
    axis: DQEFrequencyAxis,
    detector_calibration_state_reference: str,
    flat_field_correction_reference: str,
    flat_field_correction_applied: bool,
    relative_standard_uncertainty: Sequence[float],
    uncertainty_reference: str,
) -> IECLinearizedMTFInput:
    """Apply the same STP inverse conversion before directional MTF extraction."""
    if not isinstance(exposure, MammographyMTFExposure):
        raise TypeError("exposure must be a MammographyMTFExposure")
    if not isinstance(config, MammographyMTFConfig):
        raise TypeError("config must be a MammographyMTFConfig")
    if not isinstance(calibration, IECSignalTransferCalibrationResult):
        raise TypeError("calibration must be an IECSignalTransferCalibrationResult")
    if not isinstance(axis, DQEFrequencyAxis):
        raise TypeError("axis must be a DQEFrequencyAxis")
    if calibration.state is not IECSTPState.CALIBRATED:
        raise ValueError("A calibrated IEC signal-transfer result is required.")
    if exposure.linearized_pixels is not False:
        raise ValueError(
            "MTF source must be an unlinearized For Processing image; "
            "double conversion or unknown pixel state is not allowed."
        )
    if (
        config.scanner_profile_id != calibration.scanner_profile_id
        or exposure.image_pipeline_id != calibration.image_pipeline_id
        or detector_calibration_state_reference
        != calibration.detector_calibration_state_reference
        or flat_field_correction_reference
        != calibration.flat_field_correction_reference
        or flat_field_correction_applied
        is not calibration.flat_field_correction_applied
        or (
            config.detector_calibration_state_reference is not None
            and config.detector_calibration_state_reference
            != calibration.detector_calibration_state_reference
        )
        or (
            config.flat_field_correction_reference is not None
            and config.flat_field_correction_reference
            != calibration.flat_field_correction_reference
        )
        or (
            config.flat_field_correction_applied is not None
            and config.flat_field_correction_applied
            is not calibration.flat_field_correction_applied
        )
    ):
        raise ValueError(
            "MTF image/system/pipeline/flat-field context differs from the STP calibration."
        )
    try:
        converted = apply_iec_inverse_conversion(
            exposure.pixels,
            exposure.metadata,
            image_artifact_reference=exposure.image_artifact_reference,
            image_artifact_sha256=exposure.image_artifact_sha256,
            image_pipeline_id=exposure.image_pipeline_id,
            detector_calibration_state_reference=detector_calibration_state_reference,
            flat_field_correction_reference=flat_field_correction_reference,
            flat_field_correction_applied=flat_field_correction_applied,
            exposure_setting_reference=exposure.exposure_setting_reference,
            calibration=calibration,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"IEC inverse conversion failed for MTF image: {exc}") from exc

    converted_exposure = replace(
        exposure,
        pixels=converted.pixels,
        linearized_pixels=True,
        linearization_reference=calibration.calibration_reference,
    )
    mtf_result = analyze_iaea_mammography_mtf(converted_exposure, config)
    try:
        uncertainty = tuple(float(value) for value in relative_standard_uncertainty)
    except (TypeError, ValueError) as exc:
        raise TypeError("MTF relative uncertainty must be a numeric iterable") from exc
    if mtf_result.state is MTFAnalysisState.MEASURED and (
        len(uncertainty) != len(mtf_result.frequency_samples_cycles_per_mm)
        or not all(_finite(value) and value >= 0 for value in uncertainty)
        or not _text(uncertainty_reference)
    ):
        raise ValueError(
            "MTF uncertainty values must be finite, non-negative and aligned with "
            "the measured MTF frequency grid."
        )
    return IECLinearizedMTFInput(
        axis=axis,
        mtf_result=mtf_result,
        stp_calibration_reference=calibration.calibration_reference,
        detector_calibration_state_reference=detector_calibration_state_reference,
        flat_field_correction_reference=flat_field_correction_reference,
        flat_field_correction_applied=flat_field_correction_applied,
        relative_standard_uncertainty=uncertainty,
        uncertainty_reference=uncertainty_reference,
    )


def _empty_result(
    config: IECDQESettings,
    calibration: IECSignalTransferCalibrationResult,
    blockers: Sequence[str],
) -> IECDQEResult:
    check = QCCheck(
        "iec_w_in_w_out_dqe",
        QCStatus.ABSTAIN,
        "The IEC W_in/W_out DQE calculation cannot be evaluated from the supplied provenance and measurements.",
        {"blockers": tuple(blockers)},
    )
    return IECDQEResult(
        method_id=IEC_DQE_METHOD_ID,
        method_version=IEC_DQE_METHOD_VERSION,
        formula_reference=IEC_DQE_FORMULA_REFERENCE,
        formula=IEC_DQE_FORMULA,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        state=IECDQEState.NOT_EVALUABLE,
        qc_report=build_qc_report("iec_mammography_dqe", [check]),
        scanner_profile_id=(
            config.scanner_profile_id
            if isinstance(config.scanner_profile_id, str) else ""
        ),
        stp_calibration_reference=(
            calibration.calibration_reference
            if isinstance(calibration.calibration_reference, str) else ""
        ),
        stp_slope_pixel_value_per_ugy=(
            calibration.slope_pixel_value_per_ugy
        ),
        stp_intercept_pixel_value=calibration.intercept_pixel_value,
        stp_response_r_squared=calibration.response_r_squared,
        snr_in_squared_per_mm2_per_ugy=(
            calibration.snr_in_squared_per_mm2_per_ugy
        ),
        snr_in_squared_uncertainty=(
            calibration.snr_in_squared_relative_standard_uncertainty
        ),
        snr_in_squared_calculation_reference=(
            calibration.snr_in_squared_calculation_reference
        ),
        snr_in_squared_uncertainty_reference=(
            calibration.snr_in_squared_uncertainty_reference
        ),
        beam_quality_reference=calibration.beam_quality_reference,
        spectrum_reference=calibration.spectrum_reference,
        first_hvl_mm_al=calibration.first_hvl_mm_al,
        hvl_measurement_reference=calibration.hvl_measurement_reference,
        detector_calibration_state_reference=(
            calibration.detector_calibration_state_reference
        ),
        flat_field_correction_reference=(
            calibration.flat_field_correction_reference
        ),
        flat_field_correction_applied=calibration.flat_field_correction_applied,
        image_pipeline_id=calibration.image_pipeline_id,
        reference_exposure_level_reference=(
            config.reference_exposure_level_reference
            if isinstance(config.reference_exposure_level_reference, str) else ""
        ),
        reference_detector_plane_kerma_ugy=(
            float(config.reference_detector_plane_kerma_ugy)
            if _finite(config.reference_detector_plane_kerma_ugy) else None
        ),
        relative_detector_plane_kerma_tolerance_percent=(
            float(config.relative_detector_plane_kerma_tolerance_percent)
            if _finite(config.relative_detector_plane_kerma_tolerance_percent)
            else None
        ),
        dosimeter_calibration_reference="",
        detector_plane_correction_reference="",
        detector_plane_measurement_position_reference="",
        mtf_exposure_setting_reference="",
        mtf_artifact_references=(),
        mtf_artifact_sha256=(),
        nps_level_references=(),
        nps_acquisition_setting_references=(),
        kad_measurement_references=(),
        uncertainty_independence_reference=(
            config.uncertainty_independence_reference
            if isinstance(config.uncertainty_independence_reference, str) else ""
        ),
        uncertainty_model=(
            IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
            if config.uncertainty_independence_attested is True
            else "NOT_EVALUATED"
        ),
        uncertainty_component_order=IEC_DQE_UNCERTAINTY_COMPONENT_ORDER,
        uncertainty_covariance_references=(),
        expanded_uncertainty_coverage_factor=(
            float(config.expanded_uncertainty_coverage_factor)
            if _finite(config.expanded_uncertainty_coverage_factor) else None
        ),
        curves=(),
        limitations=(
            "No W_in/W_out DQE curves are emitted when input validation fails.",
            "No IEC conformity, equipment acceptance or clinical interpretation is claimed.",
        ),
    )


def _validate_mtf_input(
    item: IECLinearizedMTFInput,
    expected_axis: DQEFrequencyAxis,
    calibration: IECSignalTransferCalibrationResult,
    alignment_tolerance_deg: float,
) -> tuple[np.ndarray | None, np.ndarray | None, list[str]]:
    blockers: list[str] = []
    result = item.mtf_result
    if item.axis is not expected_axis:
        blockers.append(
            f"The {expected_axis.value} DQE direction requires an MTF tagged {expected_axis.value}."
        )
    if result.state is not MTFAnalysisState.MEASURED:
        blockers.append(f"The {expected_axis.value} MTF is not measured.")
    if (
        item.stp_calibration_reference != calibration.calibration_reference
        or result.linearization_reference != calibration.calibration_reference
    ):
        blockers.append(
            f"The {expected_axis.value} MTF was not linearized by the selected STP calibration."
        )
    if (
        item.detector_calibration_state_reference
        != calibration.detector_calibration_state_reference
        or item.flat_field_correction_reference
        != calibration.flat_field_correction_reference
        or item.flat_field_correction_applied
        is not calibration.flat_field_correction_applied
        or result.image_pipeline_id != calibration.image_pipeline_id
    ):
        blockers.append(
            f"The {expected_axis.value} MTF acquisition context differs from STP calibration."
        )
    if result.scanner_profile_id != calibration.scanner_profile_id:
        blockers.append("MTF scanner profile differs from the STP calibration.")
    normal_angle = result.mtf_normal_axis_angle_deg
    expected_angle = (
        0.0 if expected_axis is DQEFrequencyAxis.HORIZONTAL else 90.0
    )
    if not _finite(normal_angle) or (
        _angle_difference_180(float(normal_angle), expected_angle)
        > alignment_tolerance_deg
    ):
        blockers.append(
            f"The {expected_axis.value} MTF normal is not aligned with its NPS axis."
        )

    frequency = np.asarray(
        result.frequency_samples_cycles_per_mm, dtype=np.float64
    )
    mtf = np.asarray(result.mtf_samples, dtype=np.float64)
    uncertainty = np.asarray(
        item.relative_standard_uncertainty, dtype=np.float64
    )
    if (
        frequency.ndim != 1 or mtf.ndim != 1 or uncertainty.ndim != 1
        or frequency.size < 2 or frequency.size != mtf.size
        or frequency.size != uncertainty.size
    ):
        blockers.append(
            f"{expected_axis.value} MTF and uncertainty arrays are not aligned."
        )
        return None, None, blockers
    if (
        not np.isfinite(frequency).all()
        or not np.isfinite(mtf).all()
        or not np.isfinite(uncertainty).all()
        or np.any(frequency < 0.0)
        or np.any(mtf < 0.0)
        or np.any(uncertainty < 0.0)
        or np.any(np.diff(frequency) <= 0.0)
    ):
        blockers.append(
            f"{expected_axis.value} MTF and uncertainty values must be finite, "
            "non-negative and frequency-ordered."
        )
        return None, None, blockers
    if not _text(item.uncertainty_reference):
        blockers.append(
            f"{expected_axis.value} MTF uncertainty requires a source reference."
        )
    if not (
        math.isclose(float(frequency[0]), 0.0, rel_tol=0.0, abs_tol=1e-12)
        and math.isclose(float(mtf[0]), 1.0, rel_tol=0.0, abs_tol=1e-6)
    ):
        blockers.append(
            f"{expected_axis.value} MTF must start at zero frequency and unity DC."
        )
    nyquist = result.nyquist_frequency_cycles_per_mm
    if not _finite(nyquist) or float(nyquist) <= 0:
        blockers.append(
            f"{expected_axis.value} MTF requires a positive directional Nyquist frequency."
        )
    elif frequency[-1] > float(nyquist) + 1e-9:
        blockers.append(
            f"{expected_axis.value} MTF extends beyond its declared directional Nyquist."
        )
    if not _text(result.image_artifact_reference) or not _sha256(
        result.image_artifact_sha256
    ):
        blockers.append(
            f"{expected_axis.value} MTF requires a source artifact reference and SHA-256."
        )
    return frequency, np.vstack((mtf, uncertainty)), blockers


def analyze_iec_mammography_dqe(
    nps_series: MammographyNPSMultiLevelResult,
    horizontal_mtf: IECLinearizedMTFInput,
    vertical_mtf: IECLinearizedMTFInput,
    calibration: IECSignalTransferCalibrationResult,
    detector_plane_kerma: Sequence[DQEAirKermaAtDetector],
    output_nps_uncertainty: Sequence[IECOutputNPSUncertainty],
    config: IECDQESettings,
    *,
    uncertainty_covariance: Sequence[IECDQERelativeCovariance] | None = None,
) -> IECDQEResult:
    """Calculate seven-level/two-direction IEC W_in/W_out DQE curves.

    W_in = SNR_in^2 * K_AD; W_out is the NPS calculated from images first
    transformed by the inverse STP to photon-fluence-equivalent data. This is
    distinct from the NNPS-based Marshall research formulation.
    """
    if not isinstance(config, IECDQESettings):
        raise TypeError("config must be IECDQESettings")
    if not isinstance(nps_series, MammographyNPSMultiLevelResult):
        raise TypeError("nps_series must be MammographyNPSMultiLevelResult")
    if not isinstance(calibration, IECSignalTransferCalibrationResult):
        raise TypeError("calibration must be IECSignalTransferCalibrationResult")
    if not isinstance(horizontal_mtf, IECLinearizedMTFInput):
        raise TypeError("horizontal_mtf must be IECLinearizedMTFInput")
    if not isinstance(vertical_mtf, IECLinearizedMTFInput):
        raise TypeError("vertical_mtf must be IECLinearizedMTFInput")
    try:
        kad_records = tuple(detector_plane_kerma)
        uncertainty_records = tuple(output_nps_uncertainty)
        covariance_records = (
            () if uncertainty_covariance is None else tuple(uncertainty_covariance)
        )
    except TypeError as exc:
        raise TypeError("KAD, output-NPS uncertainty and covariance inputs must be iterable") from exc
    if any(not isinstance(item, IECDQERelativeCovariance) for item in covariance_records):
        raise TypeError("Every uncertainty covariance entry must be IECDQERelativeCovariance")
    covariance_mode = bool(covariance_records)
    if any(not isinstance(item, DQEAirKermaAtDetector) for item in kad_records):
        raise TypeError("Every KAD entry must be a DQEAirKermaAtDetector")
    if any(not isinstance(item, IECOutputNPSUncertainty) for item in uncertainty_records):
        raise TypeError("Every W_out uncertainty entry must be IECOutputNPSUncertainty")

    blockers: list[str] = []
    if calibration.state is not IECSTPState.CALIBRATED:
        blockers.append("A calibrated inverse signal-transfer function is required.")
    if not _text(config.study_id) or not _text(config.scanner_profile_id):
        blockers.append("A DQE study and scanner-profile reference are required.")
    if not _text(config.reference_exposure_level_reference):
        blockers.append("The reference exposure-level reference is required.")
    if not _finite(config.reference_detector_plane_kerma_ugy) or (
        config.reference_detector_plane_kerma_ugy <= 0
    ):
        blockers.append("Reference detector-plane air kerma must be positive and finite.")
    if not _finite(config.relative_detector_plane_kerma_tolerance_percent) or (
        config.relative_detector_plane_kerma_tolerance_percent < 0
    ):
        blockers.append("Detector-plane kerma tolerance must be finite and non-negative.")
    if not _finite(config.direction_alignment_tolerance_deg) or not (
        0.0 <= config.direction_alignment_tolerance_deg < 45.0
    ):
        blockers.append("Direction alignment tolerance must be in [0, 45) degrees.")
    if (
        isinstance(config.minimum_frequency_bins, bool)
        or not isinstance(config.minimum_frequency_bins, int)
        or config.minimum_frequency_bins < 2
    ):
        blockers.append("minimum_frequency_bins must be an integer of at least two.")
    if not _finite(config.expanded_uncertainty_coverage_factor) or (
        config.expanded_uncertainty_coverage_factor <= 0
    ):
        blockers.append("Expanded-uncertainty coverage factor must be positive and finite.")
    if not isinstance(config.uncertainty_independence_attested, bool):
        blockers.append("uncertainty_independence_attested must be an explicit boolean.")
    elif covariance_mode:
        if config.uncertainty_independence_attested or _text(
            config.uncertainty_independence_reference
        ):
            blockers.append(
                "Supply either per-frequency covariance matrices or an independence attestation, not both."
            )
    elif (
        not config.uncertainty_independence_attested
        or not _text(config.uncertainty_independence_reference)
    ):
        blockers.append(
            "Without covariance matrices, an explicit referenced independence attestation is required for RSS propagation."
        )
    if nps_series.state is not NPSMultiLevelState.MEASURED:
        blockers.append("A measured seven-level NPS series is required.")
    if not _text(calibration.calibration_reference) or not _text(
        calibration.snr_in_squared_calculation_reference
    ) or not _text(calibration.snr_in_squared_uncertainty_reference) or not _text(
        calibration.beam_quality_reference
    ) or not _text(calibration.spectrum_reference) or not _text(
        calibration.hvl_measurement_reference
    ) or not _finite(calibration.first_hvl_mm_al) or calibration.first_hvl_mm_al <= 0:
        blockers.append("STP must retain SNR_in^2, spectrum, beam-quality and first-HVL source evidence.")
    if nps_series.scanner_profile_id != config.scanner_profile_id:
        blockers.append("NPS series scanner profile differs from DQE settings.")
    if nps_series.reference_exposure_level_reference != config.reference_exposure_level_reference:
        blockers.append("NPS and DQE reference exposure-level identities differ.")
    if nps_series.offset_calibration_exception_used:
        blockers.append("DQE is blocked after an offset-only detector recalibration exception.")
    if (
        not _finite(nps_series.reference_incident_air_kerma_ugy)
        or nps_series.reference_incident_air_kerma_ugy <= 0
    ):
        blockers.append("The seven-level NPS series must retain a positive finite reference incident air kerma.")
    if calibration.scanner_profile_id != config.scanner_profile_id:
        blockers.append("STP calibration scanner profile differs from DQE settings.")
    if (
        not _finite(calibration.snr_in_squared_per_mm2_per_ugy)
        or calibration.snr_in_squared_per_mm2_per_ugy <= 0
    ):
        blockers.append("STP calibration must contain a positive SNR_in^2 value.")
    if (
        not _finite(calibration.snr_in_squared_relative_standard_uncertainty)
        or calibration.snr_in_squared_relative_standard_uncertainty < 0
    ):
        blockers.append("SNR_in^2 relative standard uncertainty must be finite and non-negative.")
    if (
        not _finite(calibration.slope_pixel_value_per_ugy)
        or calibration.slope_pixel_value_per_ugy <= 0
        or not _finite(calibration.intercept_pixel_value)
    ):
        blockers.append("STP inverse conversion requires finite intercept and positive finite response slope.")
    if calibration.response_r_squared is None or not _finite(
        calibration.response_r_squared
    ) or calibration.response_r_squared < 0.99:
        blockers.append("The STP calibration must meet the R^2 >= 0.99 fit gate.")

    if blockers:
        return _empty_result(config, calibration, blockers)

    if (
        not isinstance(nps_series.nps_levels, (tuple, list))
        or any(
            not isinstance(item, MammographyNPSLevelInput)
            or not isinstance(item.nps_result, MammographyNPSResult)
            or not _finite(item.exposure_multiplier)
            for item in nps_series.nps_levels
        )
    ):
        return _empty_result(
            config, calibration,
            ("Every seven-level input must be a typed NPS result with a finite multiplier.",),
        )
    levels = tuple(sorted(
        nps_series.nps_levels,
        key=lambda item: float(item.exposure_multiplier),
    ))
    if len(levels) != 7 or tuple(
        float(item.exposure_multiplier) for item in levels
    ) != tuple(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        blockers.append("The NPS series must contain the seven prescribed exposure levels exactly once.")
    nps_results = tuple(item.nps_result for item in levels)
    if any(result.state is not NPSAnalysisState.MEASURED for result in nps_results):
        blockers.append("Each exposure level must contain a measured W_out NPS result.")
    if tuple(item.exposure_multiplier for item in levels) != tuple(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        blockers.append("Every prescribed NPS exposure multiplier must appear exactly once.")
    exposure_refs = [result.exposure_level_reference for result in nps_results]
    setting_refs = [result.acquisition_setting_reference for result in nps_results]
    if (
        len(exposure_refs) != 7 or len(exposure_refs) != len(set(exposure_refs))
        or any(not _text(value) for value in exposure_refs)
    ):
        blockers.append("Each IEC NPS exposure level requires a unique non-empty reference.")
    if (
        len(setting_refs) != 7 or len(setting_refs) != len(set(setting_refs))
        or any(not _text(value) for value in setting_refs)
    ):
        blockers.append("Each IEC NPS acquisition setting requires a unique non-empty reference.")
    reference_nps = next(
        (item.nps_result for item in levels if item.exposure_multiplier == 1.0),
        None,
    )
    if (
        reference_nps is None
        or not _finite(nps_series.reference_incident_air_kerma_ugy)
        or reference_nps.exposure_level_reference != config.reference_exposure_level_reference
        or not _finite(reference_nps.air_kerma_mean_ugy)
        or abs(reference_nps.air_kerma_mean_ugy - config.reference_detector_plane_kerma_ugy)
        / config.reference_detector_plane_kerma_ugy * 100.0
        > config.relative_detector_plane_kerma_tolerance_percent
        or abs(nps_series.reference_incident_air_kerma_ugy - config.reference_detector_plane_kerma_ugy)
        / config.reference_detector_plane_kerma_ugy * 100.0
        > config.relative_detector_plane_kerma_tolerance_percent
    ):
        blockers.append("The IEC DQE reference kerma and 1x NPS exposure identity/kerma must agree.")

    for result in nps_results:
        if result.linearized_signal_unit != IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT:
            blockers.append("IEC W_out must be calculated from photon-fluence-equivalent linearized signal.")
        if result.nps_unit != "photons^2/mm^2":
            blockers.append("IEC W_out must use the dimensionally correct NPS unit photons^2/mm^2.")
        if (
            result.air_kerma_kind != "INCIDENT_AIR_KERMA"
            or result.air_kerma_source != KermaSource.CALIBRATED_DOSIMETER.value
        ):
            blockers.append("IEC W_out images require incident detector-plane kerma from a calibrated dosimeter.")
        if not _finite(result.air_kerma_mean_ugy) or result.air_kerma_mean_ugy <= 0:
            blockers.append("Every IEC W_out exposure level requires positive finite measured incident kerma.")
        if result.method_id != "ONCOPRECISION-MAMMOGRAPHY-NPS":
            blockers.append("IEC W_out requires results from the validated single-level NPS method.")
        if (
            result.detector_calibration_state_reference
            != calibration.detector_calibration_state_reference
            or result.flat_field_correction_reference
            != calibration.flat_field_correction_reference
            or result.flat_field_correction_applied
            is not calibration.flat_field_correction_applied
        ):
            blockers.append("NPS detector calibration and flat-field correction differ from the STP calibration.")
        if result.scanner_profile_id != config.scanner_profile_id:
            blockers.append("An NPS level scanner profile differs from the DQE scope.")
        if len(result.provenance) != result.exposure_count or not result.provenance:
            blockers.append("Every IEC W_out NPS result requires per-image provenance.")
        provenance_refs = []
        provenance_hashes = []
        for item in result.provenance:
            if (
                item.linearization_reference != calibration.calibration_reference
                or item.image_pipeline_id != calibration.image_pipeline_id
            ):
                blockers.append("An NPS flat-field image was not transformed by the selected STP calibration/pipeline.")
            if (
                not _text(item.image_artifact_reference)
                or not _sha256(item.image_artifact_sha256)
                or not _text(item.kerma_reference)
                or item.kerma_source != KermaSource.CALIBRATED_DOSIMETER.value
                or item.kerma_kind != "INCIDENT_AIR_KERMA"
            ):
                blockers.append("Every IEC W_out flat-field requires unique image/hash and calibrated incident-air-kerma provenance.")
            provenance_refs.append(item.image_artifact_reference)
            provenance_hashes.append(item.image_artifact_sha256.casefold() if _sha256(item.image_artifact_sha256) else "")
        if (
            len(provenance_refs) != len(set(provenance_refs))
            or len(provenance_hashes) != len(set(provenance_hashes))
        ):
            blockers.append("IEC W_out flat-field images and SHA-256 digests must be unique within each level.")
        for frequency, nps_values, axis in (
            (
                result.frequency_horizontal_cycles_per_mm,
                result.nps_horizontal,
                "horizontal",
            ),
            (
                result.frequency_vertical_cycles_per_mm,
                result.nps_vertical,
                "vertical",
            ),
        ):
            freq = np.asarray(frequency, dtype=np.float64)
            spectrum = np.asarray(nps_values, dtype=np.float64)
            if (
                freq.ndim != 1 or spectrum.ndim != 1
                or freq.size < 2 or freq.size != spectrum.size
                or not np.isfinite(freq).all()
                or not np.isfinite(spectrum).all()
                or np.any(freq < 0.0)
                or np.any(spectrum < 0.0)
                or np.any(np.diff(freq) <= 0.0)
            ):
                blockers.append(f"{axis} W_out NPS must be finite, non-negative and aligned to its frequency axis.")

    calibration_signature = (
        calibration.manufacturer,
        calibration.manufacturer_model_name,
        calibration.kvp,
        calibration.anode_target_material,
        calibration.filter_type,
        calibration.filter_materials,
        calibration.detector_type,
        calibration.detector_configuration,
    )
    for result in nps_results:
        result_signature = (
            result.manufacturer,
            result.manufacturer_model_name,
            result.kvp,
            result.anode_target_material,
            result.filter_type,
            result.filter_materials,
            result.detector_type,
            result.detector_configuration,
        )
        if result_signature != calibration_signature:
            blockers.append("NPS beam-quality/detector signature differs from STP calibration.")
            break

    mtf_records = (horizontal_mtf, vertical_mtf)
    reference_acquisition_setting = next(
        (
            item.nps_result.acquisition_setting_reference
            for item in levels if item.exposure_multiplier == 1.0
        ),
        None,
    )
    mtf_artifacts = tuple(item.mtf_result.image_artifact_reference for item in mtf_records)
    mtf_hashes = tuple(item.mtf_result.image_artifact_sha256 for item in mtf_records)
    if (
        len(set(mtf_artifacts)) != 2
        or len(set(mtf_hashes)) != 2
        or not all(_text(item) for item in mtf_artifacts)
        or not all(_sha256(item) for item in mtf_hashes)
    ):
        blockers.append("Horizontal and vertical MTF require distinct source edge images and SHA-256 hashes.")
    for item in mtf_records:
        candidate = (
            item.mtf_result.manufacturer,
            item.mtf_result.manufacturer_model_name,
            item.mtf_result.kvp,
            item.mtf_result.anode_target_material,
            item.mtf_result.filter_type,
            item.mtf_result.filter_materials,
            item.mtf_result.detector_type,
            item.mtf_result.detector_configuration,
        )
        if candidate != calibration_signature:
            blockers.append("MTF beam-quality/detector signature differs from STP calibration.")
        if (
            item.detector_calibration_state_reference
            != calibration.detector_calibration_state_reference
            or item.flat_field_correction_reference
            != calibration.flat_field_correction_reference
            or item.flat_field_correction_applied
            is not calibration.flat_field_correction_applied
            or item.stp_calibration_reference != calibration.calibration_reference
        ):
            blockers.append("MTF acquisition calibration/FFC context differs from STP calibration.")

    if (
        horizontal_mtf.mtf_result.exposure_setting_reference
        != vertical_mtf.mtf_result.exposure_setting_reference
        or not _text(horizontal_mtf.mtf_result.exposure_setting_reference)
    ):
        blockers.append("Horizontal and vertical MTF must share one reviewed exposure-setting reference.")
    if (
        reference_acquisition_setting is None
        or horizontal_mtf.mtf_result.exposure_setting_reference
        != reference_acquisition_setting
    ):
        blockers.append("Orthogonal MTF images must use the declared 1x NPS reference acquisition setting.")
    geometry = (
        "phantom_internal_id",
        "mtf_tool_internal_id",
        "mtf_tool_material",
        "attenuator_thickness_mm",
        "pmma_equivalent_thickness_mm",
        "tool_height_above_support_mm",
    )
    for field in geometry:
        if getattr(horizontal_mtf.mtf_result, field) != getattr(
            vertical_mtf.mtf_result, field
        ):
            blockers.append(f"Orthogonal MTF acquisitions differ in {field}.")
    reference_nps_for_spacing = next(
        (item.nps_result for item in levels if item.exposure_multiplier == 1.0),
        None,
    )
    if reference_nps_for_spacing is not None and any(
        (
            item.mtf_result.pixel_spacing_row_mm
            != reference_nps_for_spacing.pixel_spacing_row_mm
            or item.mtf_result.pixel_spacing_column_mm
            != reference_nps_for_spacing.pixel_spacing_column_mm
        )
        for item in mtf_records
    ):
        blockers.append("Orthogonal MTF detector-plane pixel spacing must match the NPS detector sampling.")
    if (
        horizontal_mtf.mtf_result.image_pipeline_id != calibration.image_pipeline_id
        or vertical_mtf.mtf_result.image_pipeline_id != calibration.image_pipeline_id
    ):
        blockers.append("Both MTF inputs must use the STP calibration image pipeline.")

    horizontal_frequency, horizontal_values, horizontal_blockers = (
        _validate_mtf_input(
            horizontal_mtf,
            DQEFrequencyAxis.HORIZONTAL,
            calibration,
            config.direction_alignment_tolerance_deg,
        )
    )
    vertical_frequency, vertical_values, vertical_blockers = (
        _validate_mtf_input(
            vertical_mtf,
            DQEFrequencyAxis.VERTICAL,
            calibration,
            config.direction_alignment_tolerance_deg,
        )
    )
    blockers.extend(horizontal_blockers)
    blockers.extend(vertical_blockers)

    kad_by_multiplier = {
        float(item.exposure_multiplier): item
        for item in kad_records
        if _finite(item.exposure_multiplier)
    }
    uncertainty_by_multiplier = {
        float(item.exposure_multiplier): item
        for item in uncertainty_records
        if _finite(item.exposure_multiplier)
    }
    expected = set(NPS_REQUIRED_EXPOSURE_MULTIPLIERS)
    if (
        len(kad_records) != 7
        or len(kad_by_multiplier) != 7
        or set(kad_by_multiplier) != expected
    ):
        blockers.append("Seven unique detector-plane KAD measurements are required.")
    if (
        len(uncertainty_records) != 7
        or len(uncertainty_by_multiplier) != 7
        or set(uncertainty_by_multiplier) != expected
    ):
        blockers.append("Seven unique W_out uncertainty vectors are required.")
    if blockers:
        return _empty_result(config, calibration, blockers)

    nps_by_multiplier = {
        float(item.exposure_multiplier): item.nps_result
        for item in levels
    }
    kad_values: list[float] = []
    kad_references: list[str] = []
    exposure_references: list[str] = []
    setting_references: list[str] = []
    dosimeter_refs: list[str] = []
    correction_refs: list[str] = []
    position_refs: list[str] = []
    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        nps_result = nps_by_multiplier[multiplier]
        item = kad_by_multiplier[multiplier]
        target = config.reference_detector_plane_kerma_ugy * multiplier
        if (
            item.exposure_level_reference != nps_result.exposure_level_reference
            or item.acquisition_setting_reference
            != nps_result.acquisition_setting_reference
        ):
            blockers.append(
                f"KAD at {multiplier:g}x does not reference the exact NPS exposure/acquisition IDs."
            )
        if item.kerma_source is not KermaSource.CALIBRATED_DOSIMETER:
            blockers.append("KAD must originate from a calibrated dosimeter.")
        if not _finite(item.kerma_at_detector_ugy) or item.kerma_at_detector_ugy <= 0:
            blockers.append("KAD must be positive and finite.")
        if not _text(item.exposure_level_reference) or not _text(
            item.acquisition_setting_reference
        ):
            blockers.append("KAD must identify its exact source NPS exposure and acquisition setting.")
        if not isinstance(item.detector_plane_correction_applied, bool) or (
            not item.detector_plane_correction_applied
        ):
            blockers.append("KAD requires an explicit detector-plane geometry-correction attestation.")
        refs = (
            item.kerma_reference,
            item.dosimeter_calibration_reference,
            item.measurement_position_reference,
            item.detector_plane_correction_reference,
            item.uncertainty_reference,
        )
        if not all(_text(value) for value in refs):
            blockers.append("Every KAD entry requires measurement, dosimeter, position, correction and uncertainty references.")
        if not _finite(item.relative_standard_uncertainty) or (
            item.relative_standard_uncertainty < 0
        ):
            blockers.append("KAD relative standard uncertainty must be finite and non-negative.")
        if not _finite(target) or target <= 0:
            blockers.append("The target KAD at every level must be positive and finite.")
        elif _finite(item.kerma_at_detector_ugy):
            deviation = abs(item.kerma_at_detector_ugy - target) / target * 100.0
            if deviation > config.relative_detector_plane_kerma_tolerance_percent:
                blockers.append(f"KAD at {multiplier:g}x is outside the declared reference-kerma tolerance.")
        if _finite(item.kerma_at_detector_ugy) and _finite(
            nps_result.air_kerma_mean_ugy
        ) and nps_result.air_kerma_mean_ugy > 0:
            match_deviation = (
                abs(item.kerma_at_detector_ugy - nps_result.air_kerma_mean_ugy)
                / item.kerma_at_detector_ugy * 100.0
            )
            if match_deviation > config.relative_detector_plane_kerma_tolerance_percent:
                blockers.append(f"KAD at {multiplier:g}x does not match the kerma value tied to its NPS images.")
        kad_values.append(
            float(item.kerma_at_detector_ugy)
            if _finite(item.kerma_at_detector_ugy) else 0.0
        )
        kad_references.append(item.kerma_reference if isinstance(item.kerma_reference, str) else "")
        exposure_references.append(item.exposure_level_reference if isinstance(item.exposure_level_reference, str) else "")
        setting_references.append(item.acquisition_setting_reference if isinstance(item.acquisition_setting_reference, str) else "")
        dosimeter_refs.append(item.dosimeter_calibration_reference if isinstance(item.dosimeter_calibration_reference, str) else "")
        correction_refs.append(item.detector_plane_correction_reference if isinstance(item.detector_plane_correction_reference, str) else "")
        position_refs.append(item.measurement_position_reference if isinstance(item.measurement_position_reference, str) else "")

        uncertainty = uncertainty_by_multiplier[multiplier]
        if (
            not isinstance(uncertainty.horizontal_relative_standard_uncertainty, (tuple, list))
            or not isinstance(uncertainty.vertical_relative_standard_uncertainty, (tuple, list))
            or len(uncertainty.horizontal_relative_standard_uncertainty)
            != len(nps_result.nps_horizontal)
            or len(uncertainty.vertical_relative_standard_uncertainty)
            != len(nps_result.nps_vertical)
        ):
            blockers.append(f"W_out uncertainty vectors at {multiplier:g}x must align with the measured NPS profiles.")
        else:
            for vector in (
                uncertainty.horizontal_relative_standard_uncertainty,
                uncertainty.vertical_relative_standard_uncertainty,
            ):
                if not all(_finite(value) and value >= 0 for value in vector):
                    blockers.append(f"W_out uncertainty at {multiplier:g}x must be finite and non-negative.")
        if not _text(uncertainty.uncertainty_reference):
            blockers.append(f"W_out uncertainty at {multiplier:g}x requires a source reference.")

    if len(set(kad_references)) != 7 or len(set(exposure_references)) != 7 or (
        len(set(setting_references)) != 7
    ):
        blockers.append("KAD measurement, exposure-level and acquisition-setting references must be unique.")
    if (
        len(set(dosimeter_refs)) != 1
        or len(set(correction_refs)) != 1
        or len(set(position_refs)) != 1
    ):
        blockers.append("All seven KAD readings must share one dosimeter calibration, measurement position and geometry correction method.")

    covariance_by_key: dict[
        tuple[float, DQEFrequencyAxis], IECDQERelativeCovariance
    ] = {}
    correlation_matrices_by_key: dict[
        tuple[float, DQEFrequencyAxis], np.ndarray
    ] = {}
    if covariance_mode:
        expected_covariance_keys = {
            (multiplier, axis)
            for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
            for axis in (DQEFrequencyAxis.HORIZONTAL, DQEFrequencyAxis.VERTICAL)
        }
        for item in covariance_records:
            if not isinstance(item.axis, DQEFrequencyAxis) or not _finite(
                item.exposure_multiplier
            ):
                blockers.append("Every covariance record requires a valid exposure multiplier and DQE axis.")
                continue
            multiplier = float(item.exposure_multiplier)
            expected_multiplier = next(
                (
                    value for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
                    if math.isclose(multiplier, value, rel_tol=1e-9, abs_tol=1e-12)
                ),
                None,
            )
            if expected_multiplier is None:
                blockers.append("Covariance records must use one of the seven prescribed exposure multipliers.")
                continue
            key = (expected_multiplier, item.axis)
            if key in covariance_by_key:
                blockers.append("A covariance record is duplicated for an exposure level and DQE axis.")
                continue
            if not _text(item.uncertainty_reference):
                blockers.append("Every covariance record requires an uncertainty source reference.")
            nps_result = nps_by_multiplier[expected_multiplier]
            if item.axis is DQEFrequencyAxis.HORIZONTAL:
                expected_frequency = np.asarray(
                    nps_result.frequency_horizontal_cycles_per_mm,
                    dtype=np.float64,
                )
            else:
                expected_frequency = np.asarray(
                    nps_result.frequency_vertical_cycles_per_mm,
                    dtype=np.float64,
                )
            matrices, matrix_blockers = _validate_relative_correlation_record(
                item,
                expected_frequency,
                f"{expected_multiplier:g}x {item.axis.value}",
            )
            blockers.extend(matrix_blockers)
            covariance_by_key[key] = item
            if matrices is not None:
                correlation_matrices_by_key[key] = matrices
        if len(covariance_records) != 14 or set(covariance_by_key) != expected_covariance_keys:
            blockers.append(
                "Exactly one per-frequency correlation record is required for each of seven levels and two DQE axes."
            )
        covariance_references = [
            item.uncertainty_reference
            for item in covariance_records
            if _text(item.uncertainty_reference)
        ]
        if len(covariance_references) != len(covariance_records):
            blockers.append("Every per-frequency correlation record must have a source reference.")
    else:
        covariance_references = []

    if blockers:
        return _empty_result(config, calibration, blockers)

    snr_in_squared = float(
        calibration.snr_in_squared_per_mm2_per_ugy
    )
    snr_u = float(calibration.snr_in_squared_relative_standard_uncertainty)
    coverage = float(config.expanded_uncertainty_coverage_factor)
    curves: list[IECDQECurve] = []
    above_unity: list[dict[str, Any]] = []
    omitted_total = 0

    for multiplier in NPS_REQUIRED_EXPOSURE_MULTIPLIERS:
        nps_result = nps_by_multiplier[multiplier]
        kad_item = kad_by_multiplier[multiplier]
        uncertainty_item = uncertainty_by_multiplier[multiplier]
        w_in = snr_in_squared * float(kad_item.kerma_at_detector_ugy)
        if not _finite(w_in) or w_in <= 0:
            return _empty_result(
                config, calibration,
                (f"W_in at {multiplier:g}x is non-positive or non-finite.",),
            )

        for axis, mtf_input, mtf_frequency, mtf_values, profile_frequency, wout_values, wout_u in (
            (
                DQEFrequencyAxis.HORIZONTAL,
                horizontal_mtf,
                horizontal_frequency,
                horizontal_values,
                nps_result.frequency_horizontal_cycles_per_mm,
                nps_result.nps_horizontal,
                uncertainty_item.horizontal_relative_standard_uncertainty,
            ),
            (
                DQEFrequencyAxis.VERTICAL,
                vertical_mtf,
                vertical_frequency,
                vertical_values,
                nps_result.frequency_vertical_cycles_per_mm,
                nps_result.nps_vertical,
                uncertainty_item.vertical_relative_standard_uncertainty,
            ),
        ):
            assert mtf_frequency is not None and mtf_values is not None
            frequency = np.asarray(profile_frequency, dtype=np.float64)
            w_out = np.asarray(wout_values, dtype=np.float64)
            wout_uncertainty = np.asarray(wout_u, dtype=np.float64)
            mtf = mtf_values[0]
            mtf_uncertainty = mtf_values[1]
            within_range = (
                (frequency >= float(mtf_frequency[0]))
                & (frequency <= float(mtf_frequency[-1]))
            )
            interpolated_mtf = np.interp(
                frequency, mtf_frequency, mtf
            )
            interpolated_mtf_uncertainty = np.interp(
                frequency, mtf_frequency, mtf_uncertainty
            )
            valid = (
                within_range
                & np.isfinite(w_out)
                & (w_out > 0.0)
                & np.isfinite(interpolated_mtf)
                & (interpolated_mtf >= 0.0)
                & np.isfinite(interpolated_mtf_uncertainty)
                & np.isfinite(wout_uncertainty)
                & (wout_uncertainty >= 0.0)
            )
            if int(np.count_nonzero(valid)) < config.minimum_frequency_bins:
                return _empty_result(
                    config, calibration,
                    (f"{multiplier:g}x {axis.value} DQE has fewer than the required valid frequency bins.",),
                )
            selected_mtf = interpolated_mtf[valid]
            selected_wout = w_out[valid]
            selected_mtf_u = interpolated_mtf_uncertainty[valid]
            selected_wout_u = wout_uncertainty[valid]
            selected_kad_u = float(kad_item.relative_standard_uncertainty)
            dqe_values = np.square(selected_mtf) * w_in / selected_wout

            if covariance_mode:
                correlation_matrices = correlation_matrices_by_key[
                    (multiplier, axis)
                ][valid]
                covariance_reference = covariance_by_key[
                    (multiplier, axis)
                ].uncertainty_reference
            else:
                correlation_matrices = np.broadcast_to(
                    np.eye(4, dtype=np.float64),
                    (int(np.count_nonzero(valid)), 4, 4),
                ).copy()
                covariance_reference = config.uncertainty_independence_reference

            # First-order GUM law for relative uncertainty in:
            # DQE = MTF^2 * SNR_in^2 * K_AD / NPS_out.
            # The correlation matrix describes correlations between the
            # untransformed input estimates; the signed sensitivity vector
            # g=(2, 1, 1, -1) is applied to their marginal uncertainties.
            component_uncertainty = np.column_stack((
                2.0 * selected_mtf_u,
                np.full(selected_mtf_u.shape, snr_u, dtype=np.float64),
                np.full(selected_mtf_u.shape, selected_kad_u, dtype=np.float64),
                -selected_wout_u,
            ))
            relative_variance = np.einsum(
                "bi,bij,bj->b",
                component_uncertainty,
                correlation_matrices,
                component_uncertainty,
            )
            diagonal_relative_variance = np.square(component_uncertainty).sum(axis=1)
            covariance_contribution = relative_variance - diagonal_relative_variance
            variance_tolerance = 1e-12 * np.maximum(
                1.0, diagonal_relative_variance
            )
            if np.any(relative_variance < -variance_tolerance):
                return _empty_result(
                    config, calibration,
                    (f"{multiplier:g}x {axis.value} uncertainty covariance produced a negative combined variance.",),
                )
            relative_variance = np.maximum(relative_variance, 0.0)
            relative_u = np.sqrt(relative_variance)
            standard_u = dqe_values * relative_u
            expanded_u = coverage * standard_u
            correlation_matrices_tuple = tuple(
                tuple(
                    tuple(float(value) for value in row)
                    for row in matrix
                )
                for matrix in correlation_matrices
            )
            if not (
                np.isfinite(dqe_values).all()
                and np.isfinite(relative_u).all()
                and np.isfinite(standard_u).all()
                and np.isfinite(expanded_u).all()
            ):
                return _empty_result(
                    config, calibration,
                    (f"{multiplier:g}x {axis.value} DQE or uncertainty exceeded the finite numeric range.",),
                )
            count_above_one = int(np.count_nonzero(dqe_values > 1.0))
            if count_above_one:
                above_unity.append({
                    "exposure_multiplier": multiplier,
                    "axis": axis.value,
                    "frequency_bins_above_unity": count_above_one,
                })
            omitted = int(frequency.size - np.count_nonzero(valid))
            omitted_total += omitted
            curves.append(IECDQECurve(
                exposure_multiplier=multiplier,
                axis=axis,
                frequency_cycles_per_mm=tuple(
                    float(value) for value in frequency[valid]
                ),
                presampling_mtf=tuple(float(value) for value in selected_mtf),
                input_noise_power=w_in,
                output_noise_power_spectrum=tuple(
                    float(value) for value in selected_wout
                ),
                output_noise_power_unit=nps_result.nps_unit,
                dqe=tuple(float(value) for value in dqe_values),
                relative_standard_uncertainty=tuple(
                    float(value) for value in relative_u
                ),
                standard_uncertainty=tuple(float(value) for value in standard_u),
                expanded_uncertainty=tuple(float(value) for value in expanded_u),
                mtf_relative_standard_uncertainty=tuple(
                    float(value) for value in selected_mtf_u
                ),
                snr_in_squared_relative_standard_uncertainty=tuple(
                    snr_u for _ in selected_mtf_u
                ),
                kad_relative_standard_uncertainty=tuple(
                    selected_kad_u for _ in selected_mtf_u
                ),
                nps_out_relative_standard_uncertainty=tuple(
                    float(value) for value in selected_wout_u
                ),
                relative_uncertainty_correlation_matrices=correlation_matrices_tuple,
                covariance_contribution_relative_variance=tuple(
                    float(value) for value in covariance_contribution
                ),
                uncertainty_covariance_reference=covariance_reference,
                coverage_factor=coverage,
                input_frequency_bin_count=int(frequency.size),
                valid_frequency_bin_count=int(np.count_nonzero(valid)),
                omitted_frequency_bin_count=omitted,
            ))

    checks = [
        QCCheck(
            "iec_stp_inverse_conversion",
            QCStatus.PASS,
            "NPS and both directional MTF inputs were derived using the same calibrated inverse signal-transfer reference.",
            {
                "stp_calibration_reference": calibration.calibration_reference,
                "response_r_squared": calibration.response_r_squared,
                "snr_in_squared_per_mm2_per_ugy": snr_in_squared,
                "inverse_output_unit": IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT,
            },
        ),
        QCCheck(
            "iec_w_in_w_out_equation",
            QCStatus.PASS,
            "Fourteen directional exposure-level curves use DQE = MTF² * (SNR_in² * K_AD) / NPS_out; NNPS is not substituted.",
            {
                "curve_count": len(curves),
                "formula": IEC_DQE_FORMULA,
                "dqe_formula_reference": IEC_DQE_FORMULA_REFERENCE,
            },
        ),
        QCCheck(
            "detector_plane_dosimetry",
            QCStatus.REVIEW_REQUIRED,
            "Seven K_AD records are linked to exact NPS exposure/acquisition identifiers and require traceable medical-physics review.",
            {
                "dosimeter_calibration_reference": dosimeter_refs[0],
                "detector_plane_correction_reference": correction_refs[0],
                "measurement_position_reference": position_refs[0],
                "kerma_measurement_references": tuple(kad_references),
            },
        ),
        QCCheck(
            "uncertainty_propagation",
            QCStatus.REVIEW_REQUIRED,
            (
                "First-order GUM relative uncertainties include per-frequency covariance matrices for MTF, SNR_in^2, K_AD and NPS_out."
                if covariance_mode
                else "First-order GUM relative uncertainties use RSS under an explicit, referenced independence attestation."
            ),
            {
                "snr_in_squared_uncertainty_reference": (
                    calibration.snr_in_squared_uncertainty_reference
                ),
                "uncertainty_model": (
                    IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE
                    if covariance_mode
                    else IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
                ),
                "uncertainty_independence_reference": (
                    "" if covariance_mode
                    else config.uncertainty_independence_reference
                ),
                "covariance_references": tuple(covariance_references),
                "component_order": IEC_DQE_UNCERTAINTY_COMPONENT_ORDER,
                "coverage_factor": coverage,
                "omitted_frequency_bins": omitted_total,
                "cross_frequency_covariance_modelled": False,
                "nonlinearity_assessment": "NOT_PERFORMED",
            },
        ),
        QCCheck(
            "medical_physicist_interpretation",
            QCStatus.REVIEW_REQUIRED,
            "The equation path follows IEC W_in/W_out, but the complete test method, spectrum, calibration, physical detector and uncertainty inputs still require qualified review. No equipment acceptance or conformity decision is made.",
            {"full_iec_62220_1_2_validation": False},
        ),
    ]
    if above_unity:
        checks.append(QCCheck(
            "dqe_above_unity",
            QCStatus.WARNING,
            "DQE values above unity are retained without clipping and require investigation.",
            {"curves": tuple(above_unity)},
        ))

    return IECDQEResult(
        method_id=IEC_DQE_METHOD_ID,
        method_version=IEC_DQE_METHOD_VERSION,
        formula_reference=IEC_DQE_FORMULA_REFERENCE,
        formula=IEC_DQE_FORMULA,
        study_id=config.study_id,
        state=IECDQEState.CALCULATED,
        qc_report=build_qc_report("iec_mammography_dqe", checks),
        scanner_profile_id=config.scanner_profile_id,
        stp_calibration_reference=calibration.calibration_reference,
        stp_slope_pixel_value_per_ugy=calibration.slope_pixel_value_per_ugy,
        stp_intercept_pixel_value=calibration.intercept_pixel_value,
        stp_response_r_squared=calibration.response_r_squared,
        snr_in_squared_per_mm2_per_ugy=snr_in_squared,
        snr_in_squared_uncertainty=snr_u,
        snr_in_squared_calculation_reference=(
            calibration.snr_in_squared_calculation_reference
        ),
        snr_in_squared_uncertainty_reference=(
            calibration.snr_in_squared_uncertainty_reference
        ),
        beam_quality_reference=calibration.beam_quality_reference,
        spectrum_reference=calibration.spectrum_reference,
        first_hvl_mm_al=calibration.first_hvl_mm_al,
        hvl_measurement_reference=calibration.hvl_measurement_reference,
        detector_calibration_state_reference=(
            calibration.detector_calibration_state_reference
        ),
        flat_field_correction_reference=(
            calibration.flat_field_correction_reference
        ),
        flat_field_correction_applied=calibration.flat_field_correction_applied,
        image_pipeline_id=calibration.image_pipeline_id,
        reference_exposure_level_reference=(
            config.reference_exposure_level_reference
        ),
        reference_detector_plane_kerma_ugy=(
            config.reference_detector_plane_kerma_ugy
        ),
        relative_detector_plane_kerma_tolerance_percent=(
            config.relative_detector_plane_kerma_tolerance_percent
        ),
        dosimeter_calibration_reference=dosimeter_refs[0],
        detector_plane_correction_reference=correction_refs[0],
        detector_plane_measurement_position_reference=position_refs[0],
        mtf_exposure_setting_reference=(
            horizontal_mtf.mtf_result.exposure_setting_reference
        ),
        mtf_artifact_references=mtf_artifacts,
        mtf_artifact_sha256=mtf_hashes,
        nps_level_references=tuple(
            nps_by_multiplier[value].exposure_level_reference
            for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
        ),
        nps_acquisition_setting_references=tuple(
            nps_by_multiplier[value].acquisition_setting_reference
            for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
        ),
        kad_measurement_references=tuple(kad_references),
        uncertainty_independence_reference=(
            "" if covariance_mode else config.uncertainty_independence_reference
        ),
        uncertainty_model=(
            IEC_DQE_UNCERTAINTY_MODEL_COVARIANCE
            if covariance_mode
            else IEC_DQE_UNCERTAINTY_MODEL_INDEPENDENT
        ),
        uncertainty_component_order=IEC_DQE_UNCERTAINTY_COMPONENT_ORDER,
        uncertainty_covariance_references=(
            tuple(covariance_references)
            if covariance_mode else (config.uncertainty_independence_reference,)
        ),
        expanded_uncertainty_coverage_factor=coverage,
        curves=tuple(curves),
        limitations=(
            "The computation implements the IEC W_in/W_out equation as described in IEC 62220-1-2 §6.1 and Dobrzyńska et al. (2022): W_in = SNR_in^2 * K_AD and W_out = output NPS from inverse-STP-linearized images.",
            "The inverse signal-transfer calibration is fitted as MPV versus detector-plane incident air kerma and must meet R^2 >= 0.99; the resulting inverse conversion multiplies the corrected detector signal by externally supplied, spectrum-specific SNR_in^2.",
            "The same inverse-STP calibration, detector-calibration state, flat-field correction and image pipeline are required for NPS and both orthogonal MTF measurements.",
            "Seven NPS levels, two directional MTF curves, calibrated-detector-plane K_AD, beam-quality-specific SNR_in^2 and source-referenced uncertainty inputs are required.",
            "MTF is interpolated only within its measured frequency range; unsupported or non-positive W_out bins are omitted, not extrapolated or clipped.",
            (
                "First-order GUM relative uncertainty uses per-frequency correlation matrices for MTF, SNR_in^2, K_AD and NPS_out. Correlation inputs are externally sourced; cross-frequency and cross-exposure covariance are not modelled."
                if covariance_mode
                else "First-order GUM relative uncertainty uses RSS only under an explicit referenced independence attestation; the independence assumption is not independently verified."
            ),
            "The uncertainty model is first-order. Nonlinearity of the measurement model is not assessed; JCGM 100:2008/Amd.1:2026 notes that Monte Carlo propagation or higher-order terms should be considered when nonlinearity is significant.",
            "This is an implementation of the W_in/W_out equation path, not a demonstrated full IEC 62220-1-2 conformity implementation or regulatory validation.",
            "No physical phantom, spectrum, q0, dosimeter, edge-tool, DQE accuracy, diagnostic performance or medical-physicist concordance is established by synthetic tests.",
            "No equipment acceptance, clinical interpretation or manufacturer threshold is applied.",
            "The current output consists of one-dimensional horizontal/vertical axial cuts derived from the 2D NPS; no full DQE(u,v) surface is calculated.",
        ),
    )
