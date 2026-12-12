"""Research DQE using a published NNPS-based mammography formulation.

This module consumes seven-level NNPS, two perpendicular presampling MTF
measurements, externally characterized incident photon fluence per detector-
plane air kerma, and detector-plane air-kerma measurements. It implements the
NNPS-based equation published by Marshall et al. (2011), not the exact IEC
62220-1-2 W_in/W_out expression described by Dobrzyńska et al. (2022). It never
estimates spectrum, photon fluence, dosimetry or uncertainty from incomplete
metadata and makes no IEC conformity claim.
"""
from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.phantom.mtf import (
    MTFAnalysisState,
    MammographyMTFResult,
)
from oncoprecision.phantom.nps import NPSAnalysisState
from oncoprecision.phantom.nps_series import (
    NPSMultiLevelState,
    MammographyNPSMultiLevelResult,
    NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
)
from oncoprecision.phantom.response_noise import KermaSource
from oncoprecision.qc.engine import build_qc_report


MAMMOGRAPHY_DQE_METHOD_ID = "ONCOPRECISION-MAMMOGRAPHY-DQE-NNPS-RESEARCH"
MAMMOGRAPHY_DQE_METHOD_VERSION = "1.0"
DQE_FORMULA_REFERENCE = (
    "Marshall et al. (2011), Eq. (2), NNPS-based formulation: "
    "DQE(f)=MTF(f)^2/[q0*KAD*NNPS(f)]; "
    "not the exact IEC 62220-1-2 W_in/W_out formulation"
)


class DQEAnalysisState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    CALCULATED = "CALCULATED"


class DQEFrequencyAxis(StrEnum):
    HORIZONTAL = "HORIZONTAL"
    VERTICAL = "VERTICAL"


@dataclass(frozen=True)
class DQEInputFluenceCalibration:
    """Externally characterized incident photon fluence per air kerma."""

    q0_photons_per_mm2_per_ugy: float
    spectrum_reference: str
    fluence_calculation_reference: str
    q0_calibration_reference: str
    beam_quality_reference: str
    first_hvl_mm_al: float
    hvl_measurement_reference: str
    manufacturer: str
    manufacturer_model_name: str
    kvp: float
    anode_target_material: str
    filter_type: str
    filter_materials: tuple[str, ...]
    relative_standard_uncertainty: float
    uncertainty_reference: str


@dataclass(frozen=True)
class DQEAirKermaAtDetector:
    """Traceable incident air kerma corrected to the detector plane, per level."""

    exposure_multiplier: float
    exposure_level_reference: str
    acquisition_setting_reference: str
    kerma_at_detector_ugy: float
    kerma_source: KermaSource
    kerma_reference: str
    dosimeter_calibration_reference: str
    measurement_position_reference: str
    detector_plane_correction_reference: str
    detector_plane_correction_applied: bool
    relative_standard_uncertainty: float
    uncertainty_reference: str


@dataclass(frozen=True)
class DQEDirectionalMTFInput:
    """One presampling MTF curve with externally supplied uncertainty by bin."""

    axis: DQEFrequencyAxis
    mtf_result: MammographyMTFResult
    relative_standard_uncertainty: tuple[float, ...]
    uncertainty_reference: str


@dataclass(frozen=True)
class DQELevelUncertaintyInput:
    """Relative NNPS standard uncertainty vectors for one exposure level."""

    exposure_multiplier: float
    horizontal_nnps_relative_standard_uncertainty: tuple[float, ...]
    vertical_nnps_relative_standard_uncertainty: tuple[float, ...]
    uncertainty_reference: str


@dataclass(frozen=True)
class MammographyDQEConfig:
    study_id: str
    scanner_profile_id: str
    reference_exposure_level_reference: str
    relative_detector_plane_kerma_tolerance_percent: float
    direction_alignment_tolerance_deg: float
    minimum_frequency_bins: int
    expanded_uncertainty_coverage_factor: float
    uncertainty_independence_attested: bool
    uncertainty_independence_reference: str


@dataclass(frozen=True)
class DQECurve:
    exposure_multiplier: float
    axis: DQEFrequencyAxis
    frequency_cycles_per_mm: tuple[float, ...]
    presampling_mtf: tuple[float, ...]
    normalized_nps_mm2: tuple[float, ...]
    input_photon_fluence_per_mm2: float
    kerma_at_detector_ugy: float
    dqe: tuple[float, ...]
    relative_standard_uncertainty: tuple[float, ...]
    standard_uncertainty: tuple[float, ...]
    expanded_uncertainty: tuple[float, ...]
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
            "normalized_nps_mm2": list(self.normalized_nps_mm2),
            "input_photon_fluence_per_mm2": self.input_photon_fluence_per_mm2,
            "kerma_at_detector_ugy": self.kerma_at_detector_ugy,
            "dqe": list(self.dqe),
            "relative_standard_uncertainty": list(
                self.relative_standard_uncertainty
            ),
            "standard_uncertainty": list(self.standard_uncertainty),
            "expanded_uncertainty": list(self.expanded_uncertainty),
            "coverage_factor": self.coverage_factor,
            "input_frequency_bin_count": self.input_frequency_bin_count,
            "valid_frequency_bin_count": self.valid_frequency_bin_count,
            "omitted_frequency_bin_count": self.omitted_frequency_bin_count,
        }


@dataclass(frozen=True)
class MammographyDQEResult:
    method_id: str
    method_version: str
    formula_reference: str
    study_id: str
    state: DQEAnalysisState
    qc_report: QCReport
    scanner_profile_id: str
    manufacturer: str
    manufacturer_model_name: str
    kvp: float
    anode_target_material: str
    filter_type: str
    filter_materials: tuple[str, ...]
    detector_type: str
    detector_configuration: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    signal_linearization_reference: str
    image_processing_pipeline_reference: str
    reference_exposure_level_reference: str
    input_fluence_calibration_reference: str
    beam_quality_reference: str
    first_hvl_mm_al: float
    hvl_measurement_reference: str
    spectrum_reference: str
    fluence_calculation_reference: str
    q0_photons_per_mm2_per_ugy: float
    q0_relative_standard_uncertainty: float
    q0_uncertainty_reference: str
    dosimeter_calibration_reference: str
    detector_plane_correction_reference: str
    mtf_exposure_setting_reference: str
    uncertainty_independence_reference: str
    expanded_uncertainty_coverage_factor: float
    relative_detector_plane_kerma_tolerance_percent: float
    direction_alignment_tolerance_deg: float
    curves: tuple[DQECurve, ...]
    mtf_artifact_references: tuple[str, ...]
    mtf_artifact_sha256: tuple[str, ...]
    level_kerma_references: tuple[str, ...]
    level_exposure_references: tuple[str, ...]
    level_acquisition_setting_references: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "formula_reference": self.formula_reference,
            "study_id": self.study_id,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scope": {
                "scanner_profile_id": self.scanner_profile_id,
                "manufacturer": self.manufacturer,
                "manufacturer_model_name": self.manufacturer_model_name,
                "kvp": self.kvp,
                "anode_target_material": self.anode_target_material,
                "filter_type": self.filter_type,
                "filter_materials": list(self.filter_materials),
                "detector_type": self.detector_type,
                "detector_configuration": self.detector_configuration,
                "detector_calibration_state_reference": (
                    self.detector_calibration_state_reference
                ),
                "flat_field_correction_reference": (
                    self.flat_field_correction_reference
                ),
                "flat_field_correction_applied": self.flat_field_correction_applied,
                "signal_linearization_reference": self.signal_linearization_reference,
                "image_processing_pipeline_reference": (
                    self.image_processing_pipeline_reference
                ),
                "reference_exposure_level_reference": (
                    self.reference_exposure_level_reference
                ),
                "mtf_exposure_setting_reference": self.mtf_exposure_setting_reference,
            },
            "input_fluence_calibration": {
                "reference": self.input_fluence_calibration_reference,
                "beam_quality_reference": self.beam_quality_reference,
                "first_hvl_mm_al": self.first_hvl_mm_al,
                "hvl_measurement_reference": self.hvl_measurement_reference,
                "spectrum_reference": self.spectrum_reference,
                "fluence_calculation_reference": self.fluence_calculation_reference,
                "q0_photons_per_mm2_per_ugy": self.q0_photons_per_mm2_per_ugy,
                "relative_standard_uncertainty": (
                    self.q0_relative_standard_uncertainty
                ),
                "uncertainty_reference": self.q0_uncertainty_reference,
            },
            "dosimetry": {
                "dosimeter_calibration_reference": self.dosimeter_calibration_reference,
                "detector_plane_correction_reference": (
                    self.detector_plane_correction_reference
                ),
                "level_kerma_references": list(self.level_kerma_references),
                "level_exposure_references": list(self.level_exposure_references),
                "level_acquisition_setting_references": list(
                    self.level_acquisition_setting_references
                ),
            },
            "uncertainty_model": {
                "independence_attested": True,
                "independence_reference": self.uncertainty_independence_reference,
                "expanded_coverage_factor": (
                    self.expanded_uncertainty_coverage_factor
                ),
            },
            "relative_detector_plane_kerma_tolerance_percent": (
                self.relative_detector_plane_kerma_tolerance_percent
            ),
            "direction_alignment_tolerance_deg": self.direction_alignment_tolerance_deg,
            "curves": [item.to_dict() for item in self.curves],
            "directions": ["HORIZONTAL", "VERTICAL"],
            "exposure_multipliers": list(NPS_REQUIRED_EXPOSURE_MULTIPLIERS),
            "equipment_acceptance": False,
            "clinical_interpretation": False,
            "regulatory_conformity_claim": False,
            "iec_exact_w_in_over_w_out_formula": False,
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


def _angle_difference_180(first: float, second: float) -> float:
    return abs((first - second + 90.0) % 180.0 - 90.0)


def _empty_result(
    config: MammographyDQEConfig,
    blockers: Sequence[str],
) -> MammographyDQEResult:
    check = QCCheck(
        "dqe_input_contract",
        QCStatus.ABSTAIN,
        "The DQE inputs are incomplete, incompatible or lack traceable measurement evidence.",
        {"blockers": tuple(blockers)},
    )
    return MammographyDQEResult(
        method_id=MAMMOGRAPHY_DQE_METHOD_ID,
        method_version=MAMMOGRAPHY_DQE_METHOD_VERSION,
        formula_reference=DQE_FORMULA_REFERENCE,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        state=DQEAnalysisState.NOT_EVALUABLE,
        qc_report=build_qc_report("mammography_dqe", [check]),
        scanner_profile_id=config.scanner_profile_id if isinstance(config.scanner_profile_id, str) else "",
        manufacturer="",
        manufacturer_model_name="",
        kvp=0.0,
        anode_target_material="",
        filter_type="",
        filter_materials=(),
        detector_type="",
        detector_configuration="",
        detector_calibration_state_reference="",
        flat_field_correction_reference="",
        flat_field_correction_applied=False,
        signal_linearization_reference="",
        image_processing_pipeline_reference="",
        reference_exposure_level_reference=(
            config.reference_exposure_level_reference
            if isinstance(config.reference_exposure_level_reference, str) else ""
        ),
        input_fluence_calibration_reference="",
        beam_quality_reference="",
        first_hvl_mm_al=0.0,
        hvl_measurement_reference="",
        spectrum_reference="",
        fluence_calculation_reference="",
        q0_photons_per_mm2_per_ugy=0.0,
        q0_relative_standard_uncertainty=0.0,
        q0_uncertainty_reference="",
        dosimeter_calibration_reference="",
        detector_plane_correction_reference="",
        mtf_exposure_setting_reference="",
        uncertainty_independence_reference=(
            config.uncertainty_independence_reference
            if isinstance(config.uncertainty_independence_reference, str) else ""
        ),
        expanded_uncertainty_coverage_factor=(
            float(config.expanded_uncertainty_coverage_factor)
            if _finite(config.expanded_uncertainty_coverage_factor) else 0.0
        ),
        relative_detector_plane_kerma_tolerance_percent=(
            float(config.relative_detector_plane_kerma_tolerance_percent)
            if _finite(config.relative_detector_plane_kerma_tolerance_percent) else 0.0
        ),
        direction_alignment_tolerance_deg=(
            float(config.direction_alignment_tolerance_deg)
            if _finite(config.direction_alignment_tolerance_deg) else 0.0
        ),
        curves=(),
        mtf_artifact_references=(),
        mtf_artifact_sha256=(),
        level_kerma_references=(),
        level_exposure_references=(),
        level_acquisition_setting_references=(),
        limitations=(
            "No DQE curves are reported when traceable input fluence, detector-plane kerma, orthogonal MTF, seven-level NNPS or uncertainty inputs are invalid.",
        ),
    )


def _interp_no_extrapolation(
    source_frequency: np.ndarray,
    source_values: np.ndarray,
    target_frequency: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    valid = (
        (target_frequency >= source_frequency[0])
        & (target_frequency <= source_frequency[-1])
    )
    interpolated = np.full(target_frequency.shape, np.nan, dtype=np.float64)
    interpolated[valid] = np.interp(
        target_frequency[valid], source_frequency, source_values
    )
    return interpolated, valid


def _validate_mtf(
    item: DQEDirectionalMTFInput,
    expected_axis: DQEFrequencyAxis,
    reference_nps: Any,
    alignment_tolerance_deg: float,
) -> tuple[np.ndarray | None, np.ndarray | None, list[str]]:
    blockers: list[str] = []
    result = item.mtf_result
    if item.axis is not expected_axis:
        blockers.append(f"The {expected_axis.value} DQE input must use a matching {expected_axis.value} MTF assignment.")
    if result.state is not MTFAnalysisState.MEASURED:
        blockers.append(f"The {expected_axis.value} MTF input is not measured.")
    if result.scanner_profile_id != reference_nps.scanner_profile_id:
        blockers.append("MTF scanner profile differs from the seven-level NPS scanner profile.")
    angle = result.mtf_normal_axis_angle_deg
    expected_angle = 0.0 if expected_axis is DQEFrequencyAxis.HORIZONTAL else 90.0
    if not _finite(angle) or _angle_difference_180(float(angle), expected_angle) > alignment_tolerance_deg:
        blockers.append(f"The {expected_axis.value} MTF normal is not aligned with its NPS frequency axis.")
    frequency = np.asarray(result.frequency_samples_cycles_per_mm, dtype=np.float64)
    mtf = np.asarray(result.mtf_samples, dtype=np.float64)
    uncertainty = np.asarray(item.relative_standard_uncertainty, dtype=np.float64)
    if (
        frequency.ndim != 1 or mtf.ndim != 1 or uncertainty.ndim != 1
        or frequency.size < 2 or frequency.size != mtf.size
        or frequency.size != uncertainty.size
    ):
        blockers.append(f"The {expected_axis.value} MTF and uncertainty vectors are not aligned.")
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
        blockers.append(f"The {expected_axis.value} MTF inputs must be finite, non-negative and frequency-ordered.")
        return None, None, blockers
    if not _text(item.uncertainty_reference):
        blockers.append(f"The {expected_axis.value} MTF uncertainty requires a source reference.")
    if not (
        math.isclose(float(frequency[0]), 0.0, rel_tol=0.0, abs_tol=1e-12)
        and math.isclose(float(mtf[0]), 1.0, rel_tol=0.0, abs_tol=1e-6)
    ):
        blockers.append(
            f"The {expected_axis.value} MTF must start at zero spatial frequency with unity DC normalization."
        )
    if not (
        math.isclose(float(frequency[0]), 0.0, rel_tol=0.0, abs_tol=1e-12)
        and math.isclose(float(mtf[0]), 1.0, rel_tol=0.0, abs_tol=1e-6)
    ):
        blockers.append(
            f"The {expected_axis.value} MTF must start at zero spatial frequency with unity DC normalization."
        )
    if result.nyquist_frequency_cycles_per_mm is None or not _finite(
        result.nyquist_frequency_cycles_per_mm
    ) or result.nyquist_frequency_cycles_per_mm <= 0:
        blockers.append(f"The {expected_axis.value} MTF requires a positive directional Nyquist frequency.")
    elif frequency[-1] > result.nyquist_frequency_cycles_per_mm + 1e-9:
        blockers.append(f"The {expected_axis.value} MTF curve extends beyond its declared detector Nyquist frequency.")
    if not _text(result.image_artifact_reference) or not _valid_sha256(result.image_artifact_sha256):
        blockers.append(f"The {expected_axis.value} MTF image requires a source reference and SHA-256.")
    return frequency, np.vstack((mtf, uncertainty)), blockers


def analyze_mammography_dqe(
    nps_series: MammographyNPSMultiLevelResult,
    horizontal_mtf: DQEDirectionalMTFInput,
    vertical_mtf: DQEDirectionalMTFInput,
    input_fluence: DQEInputFluenceCalibration,
    detector_plane_kerma: Sequence[DQEAirKermaAtDetector],
    nnps_uncertainty: Sequence[DQELevelUncertaintyInput],
    config: MammographyDQEConfig,
) -> MammographyDQEResult:
    """Calculate per-axis DQE for each of seven NPS levels with uncertainty.

    DQE(f) = MTF(f)^2 / [q0 * K_AD * NNPS(f)]

    All multiplicative uncertainty sources are propagated in relative form by
    root-sum-of-squares only when the caller explicitly attests independence.
    No spectral, fluence, kerma, MTF, NNPS or uncertainty value is inferred.
    """
    if not isinstance(config, MammographyDQEConfig):
        raise TypeError("config must be a MammographyDQEConfig instance")
    if not isinstance(nps_series, MammographyNPSMultiLevelResult):
        raise TypeError("nps_series must be a MammographyNPSMultiLevelResult")
    if not isinstance(horizontal_mtf, DQEDirectionalMTFInput):
        raise TypeError("horizontal_mtf must be a DQEDirectionalMTFInput")
    if not isinstance(vertical_mtf, DQEDirectionalMTFInput):
        raise TypeError("vertical_mtf must be a DQEDirectionalMTFInput")
    if not isinstance(input_fluence, DQEInputFluenceCalibration):
        raise TypeError("input_fluence must be a DQEInputFluenceCalibration")
    try:
        kerma_records = tuple(detector_plane_kerma)
        uncertainty_records = tuple(nnps_uncertainty)
    except TypeError as exc:
        raise TypeError("KAD and NNPS uncertainty inputs must be iterable records") from exc
    if any(not isinstance(item, DQEAirKermaAtDetector) for item in kerma_records):
        raise TypeError("Every detector-plane KAD item must be a DQEAirKermaAtDetector")
    if any(not isinstance(item, DQELevelUncertaintyInput) for item in uncertainty_records):
        raise TypeError("Every NNPS uncertainty item must be a DQELevelUncertaintyInput")

    blockers: list[str] = []
    if not _text(config.study_id) or not _text(config.scanner_profile_id):
        blockers.append("A DQE study ID and scanner-profile reference are required.")
    if not _text(config.reference_exposure_level_reference):
        blockers.append("A DQE reference exposure-level identity is required.")
    if not _finite(config.relative_detector_plane_kerma_tolerance_percent) or (
        config.relative_detector_plane_kerma_tolerance_percent < 0
    ):
        blockers.append("A finite, non-negative detector-plane kerma tolerance is required.")
    if not _finite(config.direction_alignment_tolerance_deg) or not (
        0.0 <= config.direction_alignment_tolerance_deg < 45.0
    ):
        blockers.append("The MTF/NPS direction-alignment tolerance must be in [0, 45) degrees.")
    if (
        isinstance(config.minimum_frequency_bins, bool)
        or not isinstance(config.minimum_frequency_bins, int)
        or config.minimum_frequency_bins < 2
    ):
        blockers.append("minimum_frequency_bins must be an integer of at least two.")
    if not _finite(config.expanded_uncertainty_coverage_factor) or (
        config.expanded_uncertainty_coverage_factor <= 0
    ):
        blockers.append("A positive expanded-uncertainty coverage factor is required.")
    if not isinstance(config.uncertainty_independence_attested, bool) or (
        not config.uncertainty_independence_attested
    ) or not _text(config.uncertainty_independence_reference):
        blockers.append("An explicit, referenced independence attestation is required for RSS uncertainty propagation.")

    if nps_series.state is not NPSMultiLevelState.MEASURED:
        blockers.append("A measured seven-level NPS series is required.")
    if nps_series.scanner_profile_id != config.scanner_profile_id:
        blockers.append("The DQE study scanner profile differs from the seven-level NPS result.")
    if nps_series.reference_exposure_level_reference != config.reference_exposure_level_reference:
        blockers.append("The DQE reference exposure identity differs from the NPS series.")
    if nps_series.offset_calibration_exception_used:
        blockers.append("DQE is blocked when an offset-only calibration exception was used; matching MTF across calibration states is not established.")
    if len(nps_series.nps_levels) != 7 or len(nps_series.level_summaries) != 7:
        blockers.append("Exactly seven individually analyzed NPS levels are required.")
    nps_multipliers = tuple(sorted(
        float(item.exposure_multiplier)
        for item in nps_series.nps_levels
        if _finite(item.exposure_multiplier)
    ))
    if nps_multipliers != tuple(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        blockers.append("The DQE input must contain each prescribed NPS exposure multiplier exactly once.")
    nps_exposure_refs = [
        item.nps_result.exposure_level_reference
        for item in nps_series.nps_levels
    ]
    if len(nps_exposure_refs) != len(set(nps_exposure_refs)):
        blockers.append("Each DQE NPS exposure level must have a unique exposure reference.")
    reference_nps_level = next(
        (
            item.nps_result for item in nps_series.nps_levels
            if _finite(item.exposure_multiplier)
            and math.isclose(float(item.exposure_multiplier), 1.0)
        ),
        None,
    )
    if (
        reference_nps_level is None
        or reference_nps_level.exposure_level_reference
        != config.reference_exposure_level_reference
    ):
        blockers.append("The DQE 1x NPS result must match the declared reference exposure identity.")

    if (
        not _finite(input_fluence.q0_photons_per_mm2_per_ugy)
        or input_fluence.q0_photons_per_mm2_per_ugy <= 0
    ):
        blockers.append("q0 must be a positive photon-fluence-per-kerma value.")
    if not all(_text(value) for value in (
        input_fluence.spectrum_reference,
        input_fluence.fluence_calculation_reference,
        input_fluence.q0_calibration_reference,
        input_fluence.uncertainty_reference,
        input_fluence.manufacturer,
        input_fluence.manufacturer_model_name,
        input_fluence.anode_target_material,
        input_fluence.filter_type,
    )) or not input_fluence.filter_materials:
        blockers.append("The incident spectrum, q0 calculation, calibration and uncertainty references are required.")
    if not _finite(input_fluence.kvp) or input_fluence.kvp <= 0:
        blockers.append("The q0 spectrum kVp must be positive and finite.")
    if not _finite(input_fluence.relative_standard_uncertainty) or (
        input_fluence.relative_standard_uncertainty < 0
    ):
        blockers.append("q0 relative standard uncertainty must be finite and non-negative.")
    if not _finite(input_fluence.first_hvl_mm_al) or input_fluence.first_hvl_mm_al <= 0:
        blockers.append("The first HVL must be positive and finite.")
    if not _text(input_fluence.beam_quality_reference) or not _text(
        input_fluence.hvl_measurement_reference
    ):
        blockers.append("Beam-quality and first-HVL measurement references are required.")
    if not all(_text(value) for value in input_fluence.filter_materials):
        blockers.append("Every q0 filter-material entry must be a non-empty string.")
    if not _finite(input_fluence.first_hvl_mm_al) or input_fluence.first_hvl_mm_al <= 0:
        blockers.append("The first HVL must be positive and finite.")
    if not _text(input_fluence.beam_quality_reference) or not _text(
        input_fluence.hvl_measurement_reference
    ):
        blockers.append("Beam-quality and first-HVL measurement references are required.")
    if not all(_text(value) for value in input_fluence.filter_materials):
        blockers.append("Every q0 filter-material entry must be a non-empty string.")

    levels = tuple(sorted(
        kerma_records,
        key=lambda item: float(item.exposure_multiplier)
        if _finite(item.exposure_multiplier) else math.inf,
    ))
    expected_multipliers = tuple(NPS_REQUIRED_EXPOSURE_MULTIPLIERS)
    if len(levels) != 7:
        blockers.append("Seven detector-plane air-kerma measurements are required, one per NPS level.")
    if tuple(
        float(item.exposure_multiplier)
        for item in levels if _finite(item.exposure_multiplier)
    ) != expected_multipliers:
        blockers.append("Detector-plane kerma measurements must cover the seven exact NPS multipliers once each.")

    level_uncertainties = tuple(sorted(
        uncertainty_records,
        key=lambda item: float(item.exposure_multiplier)
        if _finite(item.exposure_multiplier) else math.inf,
    ))
    if len(level_uncertainties) != 7 or tuple(
        float(item.exposure_multiplier)
        for item in level_uncertainties if _finite(item.exposure_multiplier)
    ) != expected_multipliers:
        blockers.append("Seven NNPS uncertainty records are required, one per prescribed exposure level.")

    if blockers:
        return _empty_result(config, blockers)

    nps_results = tuple(item.nps_result for item in nps_series.nps_levels)
    first = nps_results[0]
    if any(result.state is not NPSAnalysisState.MEASURED for result in nps_results):
        blockers.append("Every exposure level must contain a measured NPS result.")
    beam_quality = (
        first.manufacturer,
        first.manufacturer_model_name,
        first.kvp,
        first.anode_target_material,
        first.filter_type,
        first.filter_materials,
        first.detector_type,
        first.detector_configuration,
    )
    if not all(
        _text(value) if isinstance(value, str) else _finite(value)
        for value in (beam_quality[0], beam_quality[1], beam_quality[2], beam_quality[3], beam_quality[4])
    ) or not first.filter_materials or not _text(first.detector_type) or not _text(first.detector_configuration):
        blockers.append("NPS beam-quality and detector metadata are incomplete for DQE.")
    fluence_beam_quality = (
        input_fluence.manufacturer,
        input_fluence.manufacturer_model_name,
        input_fluence.kvp,
        input_fluence.anode_target_material,
        input_fluence.filter_type,
        tuple(input_fluence.filter_materials),
    )
    if fluence_beam_quality != beam_quality[:6]:
        blockers.append(
            "The external photon-spectrum/q0 calibration beam quality does not match the NPS acquisition."
        )
    for result in nps_results[1:]:
        candidate = (
            result.manufacturer,
            result.manufacturer_model_name,
            result.kvp,
            result.anode_target_material,
            result.filter_type,
            result.filter_materials,
            result.detector_type,
            result.detector_configuration,
        )
        if candidate != beam_quality:
            blockers.append("Manufacturer, model, kVp, target/filter and detector configuration must be invariant across NPS levels.")
            break

    if (
        input_fluence.spectrum_reference == ""
        or not _text(input_fluence.spectrum_reference)
    ):
        blockers.append("A source-spectrum evidence reference is required.")
    # Spectrum characterization is supplied externally; this module never
    # infers q0 from the DICOM kVp/filter fields.
    if input_fluence.spectrum_reference and not _text(input_fluence.fluence_calculation_reference):
        blockers.append("A source-specific fluence conversion reference is required.")

    for result in nps_results:
        if result.nnps_horizontal is None or result.nnps_vertical is None:
            blockers.append("Both horizontal and vertical NNPS are required for every exposure level.")
        if result.nnps_unit != "mm^2":
            blockers.append("NNPS must use the documented dimensionless-signal normalization unit mm^2.")
        for frequencies, label in (
            (result.frequency_horizontal_cycles_per_mm, "horizontal"),
            (result.frequency_vertical_cycles_per_mm, "vertical"),
        ):
            values = np.asarray(frequencies, dtype=np.float64)
            if (
                values.ndim != 1
                or values.size < 2
                or not np.isfinite(values).all()
                or np.any(values < 0.0)
                or np.any(np.diff(values) <= 0.0)
            ):
                blockers.append(f"Every {label} NNPS frequency axis must be finite, non-negative and strictly increasing.")
        if result.air_kerma_kind != "INCIDENT_AIR_KERMA":
            blockers.append("The NPS input must use incident air kerma, not ESAK.")
        if result.air_kerma_source != KermaSource.CALIBRATED_DOSIMETER.value:
            blockers.append("NPS exposure levels for DQE must use a calibrated-dosimeter kerma source.")
        if not _text(result.detector_calibration_state_reference):
            blockers.append("Every NPS level requires detector calibration-state provenance.")
        if not _text(result.flat_field_correction_reference):
            blockers.append("Every NPS level requires a flat-field correction reference.")
    calibration_states = {result.detector_calibration_state_reference for result in nps_results}
    if len(calibration_states) != 1:
        blockers.append("Detector calibration-state reference must remain constant across all seven levels.")

    nps_pipeline_refs = {
        item.image_pipeline_id
        for result in nps_results for item in result.provenance
        if _text(item.image_pipeline_id)
    }
    nps_linearization_refs = {
        item.linearization_reference
        for result in nps_results for item in result.provenance
        if _text(item.linearization_reference)
    }
    if len(nps_pipeline_refs) != 1 or len(nps_linearization_refs) != 1:
        blockers.append("Seven-level NPS must have one invariant processing pipeline and signal-linearization reference.")
    nps_pipeline = next(iter(nps_pipeline_refs), "")
    nps_linearization = next(iter(nps_linearization_refs), "")
    if len(calibration_states) == 1 and next(iter(calibration_states)) != nps_series.nps_levels[0].nps_result.detector_calibration_state_reference:
        blockers.append("NPS calibration state is inconsistent across levels.")

    if not all(_text(value) for value in (
        first.flat_field_correction_reference,
        first.manufacturer,
        first.manufacturer_model_name,
        first.detector_type,
        first.detector_configuration,
    )):
        blockers.append("NPS detector calibration, manufacturer and flat-field correction references are incomplete.")

    # Check the spectrum/q0 beam-quality metadata against the seven-level NPS.
    # q0 is external; it is never estimated from a generic kVp/filter lookup.
    mtf_artifact_refs = (
        horizontal_mtf.mtf_result.image_artifact_reference,
        vertical_mtf.mtf_result.image_artifact_reference,
    )
    mtf_artifact_hashes = (
        horizontal_mtf.mtf_result.image_artifact_sha256,
        vertical_mtf.mtf_result.image_artifact_sha256,
    )
    if not all(_text(value) for value in mtf_artifact_refs):
        blockers.append("Both orthogonal MTF images require source-artifact references.")
    if len(set(mtf_artifact_refs)) != 2 or len(set(mtf_artifact_hashes)) != 2:
        blockers.append("Orthogonal MTF inputs must originate from two distinct source images.")
    if not all(_valid_sha256(value) for value in mtf_artifact_hashes):
        blockers.append("Both orthogonal MTF images require valid SHA-256 hashes.")

    for mtf_input, axis in (
        (horizontal_mtf, DQEFrequencyAxis.HORIZONTAL),
        (vertical_mtf, DQEFrequencyAxis.VERTICAL),
    ):
        mtf_result = mtf_input.mtf_result
        if mtf_result.scanner_profile_id != config.scanner_profile_id:
            blockers.append(f"{axis.value} MTF scanner profile differs from the DQE study.")
        if (
            mtf_result.manufacturer,
            mtf_result.manufacturer_model_name,
            mtf_result.kvp,
            mtf_result.anode_target_material,
            mtf_result.filter_type,
            mtf_result.filter_materials,
            mtf_result.detector_type,
            mtf_result.detector_configuration,
        ) != beam_quality:
            blockers.append(f"{axis.value} MTF beam quality or detector type differs from the NPS series.")
        if mtf_result.detector_calibration_state_reference != next(iter(calibration_states), None):
            blockers.append(f"{axis.value} MTF detector calibration state differs from NPS.")
        if (
            mtf_result.flat_field_correction_reference != first.flat_field_correction_reference
            or mtf_result.flat_field_correction_applied != first.flat_field_correction_applied
        ):
            blockers.append(f"{axis.value} MTF flat-field correction state differs from NPS.")
        if mtf_result.image_pipeline_id != nps_pipeline:
            blockers.append(f"{axis.value} MTF processing pipeline differs from NPS.")
        if mtf_result.linearization_reference != nps_linearization:
            blockers.append(f"{axis.value} MTF signal linearization differs from NPS.")
        if (
            mtf_result.pixel_spacing_row_mm != first.pixel_spacing_row_mm
            or mtf_result.pixel_spacing_column_mm != first.pixel_spacing_column_mm
        ):
            blockers.append(f"{axis.value} MTF detector pixel spacing differs from NPS.")

    if (
        not _text(horizontal_mtf.mtf_result.exposure_setting_reference)
        or horizontal_mtf.mtf_result.exposure_setting_reference
        != vertical_mtf.mtf_result.exposure_setting_reference
    ):
        blockers.append(
            "Orthogonal MTF images must share one documented manual exposure-setting reference."
        )

    if (
        horizontal_mtf.mtf_result.phantom_internal_id
        != vertical_mtf.mtf_result.phantom_internal_id
        or horizontal_mtf.mtf_result.mtf_tool_internal_id
        != vertical_mtf.mtf_result.mtf_tool_internal_id
        or horizontal_mtf.mtf_result.mtf_tool_material
        != vertical_mtf.mtf_result.mtf_tool_material
        or horizontal_mtf.mtf_result.attenuator_thickness_mm
        != vertical_mtf.mtf_result.attenuator_thickness_mm
        or horizontal_mtf.mtf_result.pmma_equivalent_thickness_mm
        != vertical_mtf.mtf_result.pmma_equivalent_thickness_mm
        or horizontal_mtf.mtf_result.tool_height_above_support_mm
        != vertical_mtf.mtf_result.tool_height_above_support_mm
    ):
        blockers.append("Orthogonal MTF measurements must use the same phantom, certified edge tool and physical geometry.")

    horizontal_frequency, horizontal_values, horizontal_blockers = _validate_mtf(
        horizontal_mtf,
        DQEFrequencyAxis.HORIZONTAL,
        first,
        config.direction_alignment_tolerance_deg,
    )
    vertical_frequency, vertical_values, vertical_blockers = _validate_mtf(
        vertical_mtf,
        DQEFrequencyAxis.VERTICAL,
        first,
        config.direction_alignment_tolerance_deg,
    )
    blockers.extend(horizontal_blockers)
    blockers.extend(vertical_blockers)

    kerma_by_level = {
        float(item.exposure_multiplier): item for item in levels
    }
    uncertainty_by_level = {
        float(item.exposure_multiplier): item for item in level_uncertainties
    }
    if len(kerma_by_level) != 7 or len(uncertainty_by_level) != 7:
        blockers.append("Detector-plane kerma and NNPS uncertainty multipliers must be unique.")
    for multiplier, item in kerma_by_level.items():
        nps_match = next(
            (
                level.nps_result for level in nps_series.nps_levels
                if _finite(level.exposure_multiplier)
                and math.isclose(float(level.exposure_multiplier), multiplier)
            ),
            None,
        )
        if nps_match is None:
            blockers.append(f"Detector-plane KAD at {multiplier:g}x has no corresponding NPS result.")
        else:
            if item.exposure_level_reference != nps_match.exposure_level_reference:
                blockers.append(
                    f"Detector-plane KAD at {multiplier:g}x references a different NPS exposure-level ID."
                )
            if item.acquisition_setting_reference != nps_match.acquisition_setting_reference:
                blockers.append(
                    f"Detector-plane KAD at {multiplier:g}x references a different NPS acquisition setting."
                )
        if item.kerma_source is not KermaSource.CALIBRATED_DOSIMETER:
            blockers.append("Detector-plane KAD must originate from a calibrated dosimeter, not console feedback.")
        if not _finite(item.kerma_at_detector_ugy) or item.kerma_at_detector_ugy <= 0:
            blockers.append("Detector-plane KAD must be positive and finite.")
        if not all(_text(value) for value in (
            item.exposure_level_reference,
            item.acquisition_setting_reference,
            item.kerma_reference,
            item.dosimeter_calibration_reference,
            item.measurement_position_reference,
            item.detector_plane_correction_reference,
            item.uncertainty_reference,
        )):
            blockers.append("Detector-plane KAD requires measurement, dosimeter, geometry and uncertainty references.")
        if not isinstance(item.detector_plane_correction_applied, bool) or (
            not item.detector_plane_correction_applied
        ):
            blockers.append("KAD must be corrected to the detector plane with a referenced geometry correction.")
        if not _finite(item.relative_standard_uncertainty) or item.relative_standard_uncertainty < 0:
            blockers.append("Detector-plane KAD uncertainty must be finite and non-negative.")
    if len({item.kerma_reference for item in levels}) != 7:
        blockers.append("Each detector-plane KAD result must have a unique source reference.")
    if len({item.exposure_level_reference for item in levels}) != 7:
        blockers.append("Each detector-plane KAD result must have a unique exposure-level reference.")
    if len({item.acquisition_setting_reference for item in levels}) != 7:
        blockers.append("Each detector-plane KAD result must have a unique acquisition-setting reference.")
    if len({item.dosimeter_calibration_reference for item in levels}) != 1:
        blockers.append("All seven KAD measurements must share one dosimeter calibration reference.")
    if len({item.detector_plane_correction_reference for item in levels}) != 1:
        blockers.append("All seven KAD measurements must share one detector-plane geometry correction method.")
    if len({item.measurement_position_reference for item in levels}) != 1:
        blockers.append("All seven KAD measurements must use the same detector-plane measurement position.")

    reference_kad = kerma_by_level.get(1.0)
    if reference_kad is not None and _finite(reference_kad.kerma_at_detector_ugy) and reference_kad.kerma_at_detector_ugy > 0:
        for multiplier, item in kerma_by_level.items():
            target = reference_kad.kerma_at_detector_ugy * multiplier
            deviation = abs(item.kerma_at_detector_ugy - target) / target * 100.0 if _finite(item.kerma_at_detector_ugy) else math.inf
            if deviation > config.relative_detector_plane_kerma_tolerance_percent:
                blockers.append(f"Detector-plane KAD at {multiplier:g}x is outside the study-declared exposure multiplier tolerance.")

    for multiplier, uncertainty in uncertainty_by_level.items():
        nps_level = next(
            (item.nps_result for item in nps_series.nps_levels
             if _finite(item.exposure_multiplier)
             and math.isclose(float(item.exposure_multiplier), multiplier)),
            None,
        )
        if nps_level is None:
            blockers.append(f"No NPS result was found for NNPS uncertainty level {multiplier:g}x.")
            continue
        horizontal_nnps_u = np.asarray(
            uncertainty.horizontal_nnps_relative_standard_uncertainty,
            dtype=np.float64,
        )
        vertical_nnps_u = np.asarray(
            uncertainty.vertical_nnps_relative_standard_uncertainty,
            dtype=np.float64,
        )
        horizontal_nnps = np.asarray(nps_level.nnps_horizontal, dtype=np.float64)
        vertical_nnps = np.asarray(nps_level.nnps_vertical, dtype=np.float64)
        if (
            horizontal_nnps_u.shape != horizontal_nnps.shape
            or vertical_nnps_u.shape != vertical_nnps.shape
            or not np.isfinite(horizontal_nnps_u).all()
            or not np.isfinite(vertical_nnps_u).all()
            or np.any(horizontal_nnps_u < 0)
            or np.any(vertical_nnps_u < 0)
        ):
            blockers.append(f"NNPS uncertainty vectors at {multiplier:g}x must align with each directional NNPS profile.")
        if not _text(uncertainty.uncertainty_reference):
            blockers.append(f"NNPS uncertainty at {multiplier:g}x requires a source reference.")

    if blockers:
        return _empty_result(config, blockers)

    assert horizontal_frequency is not None and horizontal_values is not None
    assert vertical_frequency is not None and vertical_values is not None
    q0 = float(input_fluence.q0_photons_per_mm2_per_ugy)
    q0_u = float(input_fluence.relative_standard_uncertainty)
    coverage = float(config.expanded_uncertainty_coverage_factor)
    curves: list[DQECurve] = []
    review_items: list[str] = []
    for level in nps_series.nps_levels:
        multiplier = float(level.exposure_multiplier)
        nps_result = level.nps_result
        kad_item = kerma_by_level[multiplier]
        uncertainty_item = uncertainty_by_level[multiplier]
        kad = float(kad_item.kerma_at_detector_ugy)
        input_fluence_per_mm2 = q0 * kad
        if not math.isfinite(input_fluence_per_mm2) or input_fluence_per_mm2 <= 0:
            blockers.append("Input photon fluence q0*KAD must be positive and finite.")
            continue

        axis_inputs = (
            (
                DQEFrequencyAxis.HORIZONTAL,
                np.asarray(nps_result.frequency_horizontal_cycles_per_mm, dtype=np.float64),
                np.asarray(nps_result.nnps_horizontal, dtype=np.float64),
                np.asarray(uncertainty_item.horizontal_nnps_relative_standard_uncertainty, dtype=np.float64),
                horizontal_frequency,
                horizontal_values[0],
                horizontal_values[1],
            ),
            (
                DQEFrequencyAxis.VERTICAL,
                np.asarray(nps_result.frequency_vertical_cycles_per_mm, dtype=np.float64),
                np.asarray(nps_result.nnps_vertical, dtype=np.float64),
                np.asarray(uncertainty_item.vertical_nnps_relative_standard_uncertainty, dtype=np.float64),
                vertical_frequency,
                vertical_values[0],
                vertical_values[1],
            ),
        )
        for (
            axis, frequency, nnps, nnps_u, mtf_frequency, mtf, mtf_u
        ) in axis_inputs:
            interpolated_mtf, in_mtf_range = _interp_no_extrapolation(
                mtf_frequency, mtf, frequency
            )
            interpolated_mtf_u, _ = _interp_no_extrapolation(
                mtf_frequency, mtf_u, frequency
            )
            valid = (
                in_mtf_range
                & np.isfinite(nnps)
                & (nnps > 0.0)
                & np.isfinite(interpolated_mtf)
                & np.isfinite(interpolated_mtf_u)
                & np.isfinite(nnps_u)
            )
            valid &= frequency <= float(
                np.max(mtf_frequency)
            )
            valid_count = int(np.count_nonzero(valid))
            if valid_count < config.minimum_frequency_bins:
                blockers.append(
                    f"{multiplier:g}x {axis.value} DQE has fewer than the minimum number of valid, non-extrapolated frequency bins."
                )
                continue
            selected_frequency = frequency[valid]
            selected_mtf = interpolated_mtf[valid]
            selected_nnps = nnps[valid]
            selected_mtf_u = interpolated_mtf_u[valid]
            selected_nnps_u = nnps_u[valid]
            dqe_values = np.square(selected_mtf) / (
                input_fluence_per_mm2 * selected_nnps
            )
            relative_u = np.sqrt(
                np.square(2.0 * selected_mtf_u)
                + q0_u**2
                + float(kad_item.relative_standard_uncertainty) ** 2
                + np.square(selected_nnps_u)
            )
            if (
                not np.isfinite(dqe_values).all()
                or not np.isfinite(relative_u).all()
                or np.any(dqe_values < 0.0)
            ):
                blockers.append(f"{multiplier:g}x {axis.value} DQE produced non-finite or invalid numeric values.")
                continue
            standard_u = dqe_values * relative_u
            expanded_u = coverage * standard_u
            if np.any(dqe_values > 1.0):
                review_items.append(
                    f"{multiplier:g}x {axis.value} DQE exceeds unity at one or more frequency bins; inspect q0, KAD, MTF, NNPS and calibration."
                )
            curves.append(DQECurve(
                exposure_multiplier=multiplier,
                axis=axis,
                frequency_cycles_per_mm=tuple(float(x) for x in selected_frequency),
                presampling_mtf=tuple(float(x) for x in selected_mtf),
                normalized_nps_mm2=tuple(float(x) for x in selected_nnps),
                input_photon_fluence_per_mm2=input_fluence_per_mm2,
                kerma_at_detector_ugy=kad,
                dqe=tuple(float(x) for x in dqe_values),
                relative_standard_uncertainty=tuple(float(x) for x in relative_u),
                standard_uncertainty=tuple(float(x) for x in standard_u),
                expanded_uncertainty=tuple(float(x) for x in expanded_u),
                coverage_factor=coverage,
                input_frequency_bin_count=len(frequency),
                valid_frequency_bin_count=valid_count,
                omitted_frequency_bin_count=len(frequency) - valid_count,
            ))
    if blockers:
        return _empty_result(config, blockers)

    checks = [
        QCCheck(
            "seven_level_dqe_inputs",
            QCStatus.PASS,
            "Seven NPS/NNPS levels and detector-plane kerma measurements are traceably matched to the prescribed multipliers.",
            {"exposure_multipliers": NPS_REQUIRED_EXPOSURE_MULTIPLIERS},
        ),
        QCCheck(
            "input_photon_fluence",
            QCStatus.REVIEW_REQUIRED,
            "q0 was supplied from an external spectrum/fluence calculation and was not inferred from kVp or filter metadata.",
            {
                "q0_photons_per_mm2_per_ugy": q0,
                "spectrum_reference": input_fluence.spectrum_reference,
                "fluence_calculation_reference": input_fluence.fluence_calculation_reference,
            },
        ),
        QCCheck(
            "orthogonal_presampling_mtf",
            QCStatus.PASS,
            "Two distinct presampling MTF measurements were aligned to horizontal and vertical NPS frequency axes without extrapolation.",
            {
                "horizontal_mtf_normal_angle_deg": horizontal_mtf.mtf_result.mtf_normal_axis_angle_deg,
                "vertical_mtf_normal_angle_deg": vertical_mtf.mtf_result.mtf_normal_axis_angle_deg,
                "direction_alignment_tolerance_deg": config.direction_alignment_tolerance_deg,
            },
        ),
        QCCheck(
            "dqe_uncertainty",
            QCStatus.REVIEW_REQUIRED,
            "Relative standard uncertainties were propagated by root-sum-of-squares under an externally attested independence assumption; expanded uncertainty uses the declared coverage factor.",
            {
                "independence_reference": config.uncertainty_independence_reference,
                "coverage_factor": coverage,
            },
        ),
        QCCheck(
            "medical_physicist_interpretation",
            QCStatus.REVIEW_REQUIRED,
            "DQE curves require independent medical-physicist review, verification of spectrum/fluence and detector-plane dosimetry, and comparison with applicable equipment specifications; no acceptance threshold is applied.",
            {},
        ),
    ]
    if review_items:
        checks.append(QCCheck(
            "dqe_above_unity",
            QCStatus.WARNING,
            "One or more DQE bins exceed unity; they are retained without clipping and require investigation.",
            {"items": tuple(review_items)},
        ))
    checks.append(QCCheck(
        "frequency_interpolation",
        QCStatus.PASS,
        "MTF was interpolated onto the measured NNPS frequency grid only within the overlapping measured frequency domain; no extrapolation was performed.",
        {"curve_count": len(curves)},
    ))

    return MammographyDQEResult(
        method_id=MAMMOGRAPHY_DQE_METHOD_ID,
        method_version=MAMMOGRAPHY_DQE_METHOD_VERSION,
        formula_reference=DQE_FORMULA_REFERENCE,
        study_id=config.study_id,
        state=DQEAnalysisState.CALCULATED,
        qc_report=build_qc_report("mammography_dqe", checks),
        scanner_profile_id=config.scanner_profile_id,
        manufacturer=first.manufacturer or "",
        manufacturer_model_name=first.manufacturer_model_name or "",
        kvp=float(first.kvp),
        anode_target_material=first.anode_target_material or "",
        filter_type=first.filter_type or "",
        filter_materials=tuple(first.filter_materials),
        detector_type=first.detector_type or "",
        detector_configuration=first.detector_configuration or "",
        detector_calibration_state_reference=first.detector_calibration_state_reference,
        flat_field_correction_reference=first.flat_field_correction_reference,
        flat_field_correction_applied=first.flat_field_correction_applied,
        signal_linearization_reference=nps_linearization,
        image_processing_pipeline_reference=nps_pipeline,
        reference_exposure_level_reference=config.reference_exposure_level_reference,
        input_fluence_calibration_reference=input_fluence.q0_calibration_reference,
        beam_quality_reference=input_fluence.beam_quality_reference,
        first_hvl_mm_al=float(input_fluence.first_hvl_mm_al),
        hvl_measurement_reference=input_fluence.hvl_measurement_reference,
        spectrum_reference=input_fluence.spectrum_reference,
        fluence_calculation_reference=input_fluence.fluence_calculation_reference,
        q0_photons_per_mm2_per_ugy=q0,
        q0_relative_standard_uncertainty=q0_u,
        q0_uncertainty_reference=input_fluence.uncertainty_reference,
        dosimeter_calibration_reference=levels[0].dosimeter_calibration_reference,
        detector_plane_correction_reference=levels[0].detector_plane_correction_reference,
        mtf_exposure_setting_reference=horizontal_mtf.mtf_result.exposure_setting_reference,
        uncertainty_independence_reference=config.uncertainty_independence_reference,
        expanded_uncertainty_coverage_factor=coverage,
        relative_detector_plane_kerma_tolerance_percent=float(
            config.relative_detector_plane_kerma_tolerance_percent
        ),
        direction_alignment_tolerance_deg=float(
            config.direction_alignment_tolerance_deg
        ),
        curves=tuple(curves),
        mtf_artifact_references=(
            horizontal_mtf.mtf_result.image_artifact_reference,
            vertical_mtf.mtf_result.image_artifact_reference,
        ),
        mtf_artifact_sha256=(
            horizontal_mtf.mtf_result.image_artifact_sha256,
            vertical_mtf.mtf_result.image_artifact_sha256,
        ),
        level_kerma_references=tuple(item.kerma_reference for item in levels),
        level_exposure_references=tuple(item.exposure_level_reference for item in levels),
        level_acquisition_setting_references=tuple(
            item.acquisition_setting_reference for item in levels
        ),
        limitations=(
            "The equation is the NNPS-based formulation published by Marshall et al. (2011), Eq. (2); it is not the exact W_in/W_out IEC 62220-1-2 equation described by Dobrzyńska et al. (2022).",
            "The DQE formula uses externally supplied q0 (incident photon fluence per unit detector-plane air kerma) and traceably measured KAD; neither quantity is inferred from kVp, mAs, console feedback or detector signal.",
            "The two MTF inputs are directional presampling MTF measurements with normal axes aligned to the horizontal and vertical NNPS profiles; this module performs no orientation rotation or two-dimensional interpolation.",
            "MTF is linearly interpolated onto each measured NNPS frequency grid only within the overlap; no extrapolation, smoothing or clipping is applied.",
            "Per-frequency MTF and NNPS relative standard uncertainty arrays and q0/KAD uncertainty values are externally supplied. RSS propagation assumes independent components only under the explicit attestation.",
            "DQE greater than unity is retained and flagged for review; no values are clipped to [0,1].",
            "Any offset-only calibration exception in the NPS series blocks DQE because matching MTF across calibration states is not established.",
            "No photon spectrum, q0, inverse-square correction, dosimeter calibration, MTF, NNPS or uncertainty is generated by this engine.",
            "The relative uncertainty is a first-order RSS propagation of externally supplied independent components; it is not a complete GUM uncertainty budget and no covariance matrix is estimated.",
            "This is an initial NNPS-based research implementation. It is not the exact IEC W_in/W_out calculation, a full IEC 62220-1-2 conformance assessment, equipment acceptance test, regulatory certification or clinical performance claim.",
        ),
    )
