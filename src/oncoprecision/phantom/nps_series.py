"""Seven-level mammography NPS exposure-series orchestration.

This layer validates seven separately computed NPS results against the
1/8-to-8-times reference incident-air-kerma design. It does not calculate DQE.
"""
from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.phantom.nps import MammographyNPSResult, NPSAnalysisState
from oncoprecision.qc.engine import build_qc_report


NPS_MULTI_LEVEL_METHOD_ID = "ONCOPRECISION-MAMMOGRAPHY-NPS-SERIES"
NPS_MULTI_LEVEL_METHOD_VERSION = "1.0"
NPS_REQUIRED_EXPOSURE_MULTIPLIERS = (
    0.125,
    0.25,
    0.5,
    1.0,
    2.0,
    4.0,
    8.0,
)


class NPSMultiLevelState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


@dataclass(frozen=True)
class MammographyNPSLevelInput:
    """One independently analyzed NPS level and its target kerma multiplier."""

    exposure_multiplier: float
    nps_result: MammographyNPSResult


@dataclass(frozen=True)
class MammographyNPSMultiLevelConfig:
    study_id: str
    scanner_profile_id: str
    reference_exposure_level_reference: str
    reference_incident_air_kerma_ugy: float
    relative_kerma_tolerance_percent: float
    allow_offset_calibration_only_changes: bool = False
    offset_calibration_policy_reference: str | None = None


@dataclass(frozen=True)
class NPSExposureLevelSummary:
    exposure_multiplier: float | None
    exposure_level_reference: str
    acquisition_setting_reference: str
    target_incident_air_kerma_ugy: float | None
    measured_incident_air_kerma_ugy: float | None
    relative_kerma_deviation_percent: float | None
    detector_calibration_state_reference: str
    offset_calibration_event_reference: str | None
    offset_calibration_only_attested: bool
    image_count: int
    source_pixel_count: int
    roi_count: int
    nps_unit: str
    nnps_available: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MammographyNPSMultiLevelResult:
    method_id: str
    method_version: str
    study_id: str
    state: NPSMultiLevelState
    qc_report: QCReport
    scanner_profile_id: str
    reference_exposure_level_reference: str
    reference_incident_air_kerma_ugy: float
    relative_kerma_tolerance_percent: float
    offset_calibration_exception_used: bool
    offset_calibration_policy_reference: str | None
    level_summaries: tuple[NPSExposureLevelSummary, ...]
    nps_levels: tuple[MammographyNPSLevelInput, ...]
    limitations: tuple[str, ...]

    def to_dict(self, include_level_curves: bool = False) -> dict[str, Any]:
        """Serialize the seven-level design; optionally embed all 2D spectra."""
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "study_id": self.study_id,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scope": {
                "scanner_profile_id": self.scanner_profile_id,
                "reference_exposure_level_reference": (
                    self.reference_exposure_level_reference
                ),
                "reference_incident_air_kerma_ugy": (
                    self.reference_incident_air_kerma_ugy
                ),
                "relative_kerma_tolerance_percent": (
                    self.relative_kerma_tolerance_percent
                ),
                "expected_exposure_multipliers": list(
                    NPS_REQUIRED_EXPOSURE_MULTIPLIERS
                ),
                "offset_calibration_exception_used": (
                    self.offset_calibration_exception_used
                ),
                "offset_calibration_policy_reference": (
                    self.offset_calibration_policy_reference
                ),
            },
            "level_summaries": [
                item.to_dict() for item in self.level_summaries
            ],
            "nps_level_analyses": (
                [
                    {
                        "exposure_multiplier": (float(level.exposure_multiplier) if _finite(level.exposure_multiplier) else None),
                        "analysis": level.nps_result.to_dict(),
                    }
                    for level in self.nps_levels
                ]
                if include_level_curves
                else None
            ),
            "dqe_calculated": False,
            "equipment_acceptance": False,
            "clinical_interpretation": False,
            "limitations": list(self.limitations),
        }


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _required_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _level_summary(
    item: MammographyNPSLevelInput,
    config: MammographyNPSMultiLevelConfig,
) -> NPSExposureLevelSummary:
    result = item.nps_result
    multiplier = (
        float(item.exposure_multiplier)
        if _finite(item.exposure_multiplier) else None
    )
    target = (
        config.reference_incident_air_kerma_ugy * multiplier
        if multiplier is not None and _finite(config.reference_incident_air_kerma_ugy)
        and config.reference_incident_air_kerma_ugy > 0
        else None
    )
    measured = (
        float(result.air_kerma_mean_ugy)
        if _finite(result.air_kerma_mean_ugy) else None
    )
    deviation = (
        abs(measured - target) / target * 100.0
        if measured is not None and target is not None and target > 0
        else None
    )
    return NPSExposureLevelSummary(
        exposure_multiplier=multiplier,
        exposure_level_reference=result.exposure_level_reference,
        acquisition_setting_reference=result.acquisition_setting_reference,
        target_incident_air_kerma_ugy=target,
        measured_incident_air_kerma_ugy=measured,
        relative_kerma_deviation_percent=deviation,
        detector_calibration_state_reference=(
            result.detector_calibration_state_reference
        ),
        offset_calibration_event_reference=(
            result.offset_calibration_event_reference
        ),
        offset_calibration_only_attested=(
            result.offset_calibration_only_attested
        ),
        image_count=result.exposure_count,
        source_pixel_count=result.source_pixel_count,
        roi_count=result.roi_count,
        nps_unit=result.nps_unit,
        nnps_available=result.nnps_2d is not None,
    )


def _empty_result(
    levels: Sequence[MammographyNPSLevelInput],
    config: MammographyNPSMultiLevelConfig,
    blockers: Sequence[str],
) -> MammographyNPSMultiLevelResult:
    summaries = tuple(
        _level_summary(item, config)
        for item in levels
        if isinstance(item, MammographyNPSLevelInput)
        and isinstance(item.nps_result, MammographyNPSResult)
    )
    check = QCCheck(
        "nps_multi_level_design",
        QCStatus.ABSTAIN,
        "The seven-level NPS study is incomplete or fails its acquisition-continuity contract.",
        {"blockers": tuple(blockers)},
    )
    return MammographyNPSMultiLevelResult(
        method_id=NPS_MULTI_LEVEL_METHOD_ID,
        method_version=NPS_MULTI_LEVEL_METHOD_VERSION,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        state=NPSMultiLevelState.NOT_EVALUABLE,
        qc_report=build_qc_report("mammography_nps_multi_level", [check]),
        scanner_profile_id=(
            config.scanner_profile_id
            if isinstance(config.scanner_profile_id, str) else ""
        ),
        reference_exposure_level_reference=(
            config.reference_exposure_level_reference
            if isinstance(config.reference_exposure_level_reference, str) else ""
        ),
        reference_incident_air_kerma_ugy=(
            float(config.reference_incident_air_kerma_ugy)
            if _finite(config.reference_incident_air_kerma_ugy) else 0.0
        ),
        relative_kerma_tolerance_percent=(
            float(config.relative_kerma_tolerance_percent)
            if _finite(config.relative_kerma_tolerance_percent) else 0.0
        ),
        offset_calibration_exception_used=False,
        offset_calibration_policy_reference=(
            config.offset_calibration_policy_reference
            if isinstance(config.offset_calibration_policy_reference, str) else None
        ),
        level_summaries=summaries,
        nps_levels=tuple(
            item for item in levels
            if isinstance(item, MammographyNPSLevelInput)
            and isinstance(item.nps_result, MammographyNPSResult)
        ),
        limitations=(
            "No seven-level exposure characterization is reported when the series contract is invalid.",
        ),
    )


def analyze_mammography_nps_multi_level(
    levels: Sequence[MammographyNPSLevelInput],
    config: MammographyNPSMultiLevelConfig,
) -> MammographyNPSMultiLevelResult:
    """Validate seven independent NPS results at 1/8..8 times reference kerma.

    The orchestration checks the actual mean incident air kerma measured for
    each NPS level against its target multiplier. It holds scanner, technique,
    correction, linearization, sampling and frequency-domain settings fixed.
    Any detector-calibration-state change requires an explicit, referenced
    attestation that only the permitted offset calibration was repeated.
    """
    records = tuple(levels)
    blockers: list[str] = []

    if not _required_text(config.study_id):
        blockers.append("study_id is required.")
    if not _required_text(config.scanner_profile_id):
        blockers.append("scanner_profile_id is required.")
    if not _required_text(config.reference_exposure_level_reference):
        blockers.append("A reference exposure-level reference is required.")
    if not _finite(config.reference_incident_air_kerma_ugy) or (
        config.reference_incident_air_kerma_ugy <= 0
    ):
        blockers.append("Reference incident air kerma must be positive and finite.")
    if not _finite(config.relative_kerma_tolerance_percent) or (
        config.relative_kerma_tolerance_percent < 0
    ):
        blockers.append("The study kerma tolerance must be finite and non-negative.")
    if not isinstance(config.allow_offset_calibration_only_changes, bool):
        blockers.append("Offset-calibration exception selection must be explicit.")
    if config.allow_offset_calibration_only_changes and not _required_text(
        config.offset_calibration_policy_reference
    ):
        blockers.append(
            "An explicit offset-calibration policy reference is required to use the exception."
        )
    if len(records) != len(NPS_REQUIRED_EXPOSURE_MULTIPLIERS):
        blockers.append("Exactly seven NPS level analyses are required.")
    if blockers:
        return _empty_result(records, config, blockers)

    multiplier_map: dict[float, MammographyNPSLevelInput] = {}
    for item in records:
        if not isinstance(item, MammographyNPSLevelInput):
            blockers.append("Every level must be a MammographyNPSLevelInput record.")
            continue
        if not isinstance(item.nps_result, MammographyNPSResult):
            blockers.append("Every level must contain a MammographyNPSResult.")
            continue
        if not _finite(item.exposure_multiplier):
            blockers.append("Every exposure multiplier must be finite.")
            continue
        match = next(
            (
                expected
                for expected in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
                if math.isclose(
                    float(item.exposure_multiplier),
                    expected,
                    rel_tol=1e-9,
                    abs_tol=1e-12,
                )
            ),
            None,
        )
        if match is None:
            blockers.append("Exposure multipliers must be exactly the seven prescribed levels.")
        elif match in multiplier_map:
            blockers.append("Each prescribed exposure multiplier must appear exactly once.")
        else:
            multiplier_map[match] = item

    missing = [
        value for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
        if value not in multiplier_map
    ]
    if missing:
        blockers.append(f"Missing prescribed exposure multiplier(s): {missing}.")

    if blockers:
        return _empty_result(records, config, blockers)

    ordered = tuple(
        multiplier_map[value] for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS
    )
    results = tuple(item.nps_result for item in ordered)

    for item in ordered:
        result = item.nps_result
        if result.state is not NPSAnalysisState.MEASURED:
            blockers.append(
                f"Exposure level {result.exposure_level_reference} is not a measured NPS result."
            )
        if result.scanner_profile_id != config.scanner_profile_id:
            blockers.append("All seven NPS levels must use the configured scanner profile.")
        if not _finite(result.air_kerma_mean_ugy) or (
            result.air_kerma_mean_ugy is None or result.air_kerma_mean_ugy <= 0
        ):
            blockers.append("Every NPS level requires a positive measured incident-air-kerma mean.")
        if result.air_kerma_kind != "INCIDENT_AIR_KERMA":
            blockers.append("Every NPS level must represent incident air kerma, not ESAK.")
        if not _required_text(result.air_kerma_source):
            blockers.append("Every NPS level requires an explicit and consistent kerma source.")
        if not result.nps_2d or not result.frequency_row_cycles_per_mm or (
            not result.frequency_column_cycles_per_mm
        ):
            blockers.append("Every exposure level must contain a measured 2D NPS and frequency axes.")
        else:
            rows = result.nps_2d
            expected_rows = len(result.frequency_row_cycles_per_mm)
            expected_columns = len(result.frequency_column_cycles_per_mm)
            if any(
                not _finite(value)
                for value in (
                    *result.frequency_row_cycles_per_mm,
                    *result.frequency_column_cycles_per_mm,
                )
            ):
                blockers.append("NPS frequency axes must contain finite values.")
            if len(rows) != expected_rows or any(len(row) != expected_columns for row in rows):
                blockers.append("Every 2D NPS matrix must match its row/column frequency axes.")
            elif any(not _finite(value) or float(value) < 0 for row in rows for value in row):
                blockers.append("NPS matrices must contain finite non-negative spectral values.")
            if result.nnps_2d is not None:
                nnps = result.nnps_2d
                if len(nnps) != expected_rows or any(len(row) != expected_columns for row in nnps):
                    blockers.append("Every 2D NNPS matrix must match its row/column frequency axes.")
                elif any(not _finite(value) or float(value) < 0 for row in nnps for value in row):
                    blockers.append("NNPS matrices must contain finite non-negative spectral values.")
        for frequency_values, spectrum_values, label in (
            (result.frequency_horizontal_cycles_per_mm, result.nps_horizontal, "horizontal NPS"),
            (result.frequency_vertical_cycles_per_mm, result.nps_vertical, "vertical NPS"),
        ):
            if len(frequency_values) != len(spectrum_values) or not frequency_values:
                blockers.append(f"The {label} profile must match its spatial-frequency axis.")
            elif any(not _finite(value) for value in frequency_values):
                blockers.append(f"The {label} spatial-frequency axis must contain finite values.")
            elif any(not _finite(value) or float(value) < 0 for value in spectrum_values):
                blockers.append(f"The {label} profile must contain finite non-negative values.")
        if not _required_text(result.exposure_level_reference):
            blockers.append("Every level requires a unique exposure-level reference.")
        if not _required_text(result.acquisition_setting_reference):
            blockers.append("Every level requires an acquisition-setting reference.")

        target = (
            float(config.reference_incident_air_kerma_ugy)
            * float(item.exposure_multiplier)
        )
        if _finite(result.air_kerma_mean_ugy) and target > 0:
            deviation = (
                abs(float(result.air_kerma_mean_ugy) - target) / target * 100.0
            )
            if deviation > config.relative_kerma_tolerance_percent:
                blockers.append(
                    f"Exposure level {result.exposure_level_reference} is outside the study-declared relative kerma tolerance."
                )

    exposure_refs = [result.exposure_level_reference for result in results]
    setting_refs = [result.acquisition_setting_reference for result in results]
    if len(exposure_refs) != len(set(exposure_refs)):
        blockers.append("Exposure-level references must be unique across the seven measurements.")
    if len(setting_refs) != len(set(setting_refs)):
        blockers.append("Acquisition-setting references must be unique for each exposure level.")
    one_x = multiplier_map[1.0].nps_result
    if one_x.exposure_level_reference != config.reference_exposure_level_reference:
        blockers.append("The 1x level must identify the declared reference exposure level.")

    # These fields describe physical and processing conditions that must not
    # drift with the exposure multiplier.
    invariant_fields = (
        "standard_reference",
        "method_id",
        "method_version",
        "manufacturer",
        "manufacturer_model_name",
        "kvp",
        "anode_target_material",
        "filter_type",
        "filter_materials",
        "exposure_control_mode",
        "detector_type",
        "detector_configuration",
        "flat_field_correction_reference",
        "flat_field_correction_applied",
        "linearized_signal_unit",
        "nps_unit",
        "nnps_unit",
        "spacing_source",
        "pixel_spacing_row_mm",
        "pixel_spacing_column_mm",
        "analysis_roi_bounds_px",
        "analysis_region_width_mm",
        "analysis_region_height_mm",
        "trend_removal_method",
        "window_size_px",
        "overlap_px",
        "air_kerma_source",
        "air_kerma_kind",
        "frequency_row_cycles_per_mm",
        "frequency_column_cycles_per_mm",
        "frequency_horizontal_cycles_per_mm",
        "frequency_vertical_cycles_per_mm",
    )
    first = results[0]
    for field in invariant_fields:
        first_value = getattr(first, field)
        if any(getattr(result, field) != first_value for result in results[1:]):
            blockers.append(
                f"NPS level acquisition conditions differ for invariant field '{field}'."
            )

    def provenance_values(field: str) -> set[str]:
        return {
            value
            for result in results
            for value in (
                getattr(item, field)
                for item in result.provenance
            )
            if _required_text(value)
        }

    for field, description in (
        ("image_pipeline_id", "image-processing pipeline"),
        ("linearization_reference", "detector linearization method"),
    ):
        values = provenance_values(field)
        if len(values) != 1:
            blockers.append(
                f"All seven NPS levels must use the same {description} reference."
            )

    shapes = {
        (
            len(result.nps_2d),
            len(result.nps_2d[0]) if result.nps_2d else 0,
        )
        for result in results
    }
    if len(shapes) != 1:
        blockers.append("The seven 2D NPS arrays must have identical frequency-grid dimensions.")

    offset_event_levels = [
        result for result in results
        if _required_text(result.offset_calibration_event_reference)
    ]
    offset_exception_used = False
    if offset_event_levels:
        if not config.allow_offset_calibration_only_changes:
            blockers.append(
                "An offset-calibration event was recorded but the study has not enabled the offset-only exception."
            )
        elif not _required_text(config.offset_calibration_policy_reference):
            blockers.append("Offset-calibration events require an approved policy reference.")
        elif any(
            not result.offset_calibration_only_attested
            for result in offset_event_levels
        ):
            blockers.append(
                "Every offset-calibration event must carry an explicit offset-only attestation."
            )
        else:
            offset_exception_used = True

    calibration_states = [
        result.detector_calibration_state_reference for result in results
    ]
    if any(not _required_text(value) for value in calibration_states):
        blockers.append("Every exposure level requires a detector calibration-state reference.")
    else:
        for previous, current in zip(ordered, ordered[1:], strict=False):
            previous_state = previous.nps_result.detector_calibration_state_reference
            current_result = current.nps_result
            current_state = current_result.detector_calibration_state_reference
            if current_state != previous_state:
                if not config.allow_offset_calibration_only_changes:
                    blockers.append(
                        "Detector calibration state changed between exposure levels without the offset-only exception."
                    )
                elif not (
                    current_result.offset_calibration_only_attested
                    and _required_text(current_result.offset_calibration_event_reference)
                    and _required_text(config.offset_calibration_policy_reference)
                ):
                    blockers.append(
                        "A calibration-state change requires a referenced offset-only event attestation at the affected level."
                    )
                else:
                    offset_exception_used = True

    if blockers:
        return _empty_result(records, config, blockers)

    summaries = tuple(_level_summary(item, config) for item in ordered)
    checks = [
        QCCheck(
            "seven_exposure_levels",
            QCStatus.PASS,
            "All seven prescribed NPS exposure multipliers are present exactly once.",
            {
                "multipliers": NPS_REQUIRED_EXPOSURE_MULTIPLIERS,
                "reference_exposure_level_reference": (
                    config.reference_exposure_level_reference
                ),
            },
        ),
        QCCheck(
            "incident_air_kerma_multipliers",
            QCStatus.PASS,
            "Measured incident air kerma at every level is within the study-declared tolerance of its target.",
            {
                "reference_air_kerma_ugy": config.reference_incident_air_kerma_ugy,
                "tolerance_percent": config.relative_kerma_tolerance_percent,
                "relative_deviations_percent": tuple(
                    item.relative_kerma_deviation_percent for item in summaries
                ),
            },
        ),
        QCCheck(
            "detector_calibration_continuity",
            (
                QCStatus.REVIEW_REQUIRED
                if offset_exception_used else QCStatus.PASS
            ),
            (
                "A detector calibration-state change was explicitly attested as offset-only under the cited policy; verify the event record."
                if offset_exception_used
                else "Detector calibration-state reference is unchanged across all seven exposure levels."
            ),
            {
                "calibration_state_references": tuple(calibration_states),
                "offset_calibration_policy_reference": (
                    config.offset_calibration_policy_reference
                ),
                "offset_exception_used": offset_exception_used,
            },
        ),
        QCCheck(
            "acquisition_and_processing_invariance",
            QCStatus.PASS,
            "Scanner model, kVp, target/filter, exposure mode, detector, flat-field correction, pixel sampling, image pipeline and linearization are invariant across the series.",
            {
                "manufacturer": first.manufacturer,
                "manufacturer_model_name": first.manufacturer_model_name,
                "kvp": first.kvp,
                "anode_target_material": first.anode_target_material,
                "filter_type": first.filter_type,
                "filter_materials": first.filter_materials,
                "exposure_control_mode": first.exposure_control_mode,
                "detector_type": first.detector_type,
                "detector_configuration": first.detector_configuration,
            },
        ),
        QCCheck(
            "dqe_not_calculated",
            QCStatus.REVIEW_REQUIRED,
            "Seven-level NPS is only an input to a future DQE workflow; incident photon-fluence spectrum, required MTF, calibration/uncertainty and full IEC method validation are not provided by this series orchestrator.",
            {"dqe_calculated": False},
        ),
        QCCheck(
            "medical_physicist_review",
            QCStatus.REVIEW_REQUIRED,
            "Seven-level NPS/NNPS measurements require medical-physicist review and equipment-specific interpretation; no acceptance threshold is applied.",
            {},
        ),
    ]
    return MammographyNPSMultiLevelResult(
        method_id=NPS_MULTI_LEVEL_METHOD_ID,
        method_version=NPS_MULTI_LEVEL_METHOD_VERSION,
        study_id=config.study_id,
        state=NPSMultiLevelState.MEASURED,
        qc_report=build_qc_report("mammography_nps_multi_level", checks),
        scanner_profile_id=config.scanner_profile_id,
        reference_exposure_level_reference=(
            config.reference_exposure_level_reference
        ),
        reference_incident_air_kerma_ugy=float(
            config.reference_incident_air_kerma_ugy
        ),
        relative_kerma_tolerance_percent=float(
            config.relative_kerma_tolerance_percent
        ),
        offset_calibration_exception_used=offset_exception_used,
        offset_calibration_policy_reference=(
            config.offset_calibration_policy_reference
        ),
        level_summaries=summaries,
        nps_levels=ordered,
        limitations=(
            "The seven-level series checks the prescribed incident-air-kerma multipliers but does not acquire images or calculate any individual NPS.",
            "Each level must be separately analyzed and referenced using the single-level NPS module.",
            "The calibration-state comparison is based on declared references; an offset-only exception is an external attestation and is not independently verified by the software.",
            "No input photon-fluence spectrum, detector conversion to photon fluence, SNR-in-squared, MTF integration, DQE, NEQ or uncertainty budget is calculated.",
            "The series is not a complete IEC 62220-1-2 validation and applies no manufacturer or equipment acceptance threshold.",
            "All seven level measurements must be reviewed by a qualified medical physicist before use in equipment QA decisions.",
        ),
    )
