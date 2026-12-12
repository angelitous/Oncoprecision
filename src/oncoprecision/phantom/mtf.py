"""IAEA HHS No. 47 §4.2.11 mammography slanted-edge MTF analysis.

The engine analyzes one operator-selected high-contrast edge ROI from a
linearized mammography image. Pixel linearization is externally performed and
documented; this module never guesses detector response or applies LUTs.
"""
from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any

import numpy as np

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


IAEA_MTF_PROTOCOL_ID = "IAEA-HHS-47-4.2.11"
IAEA_MTF_PROTOCOL_VERSION = "2023"
DM_PROCESSING = "1.2.840.10008.5.1.4.1.1.1.2.1"


class MTFAxis(StrEnum):
    ROW = "ROW"
    COLUMN = "COLUMN"


class MTFAnalysisState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


@dataclass(frozen=True)
class MammographyMTFExposure:
    """One edge acquisition and its externally linearized pixel matrix."""

    pixels: np.ndarray
    metadata: ImageMetadata
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    linearized_pixels: bool
    linearization_reference: str
    exposure_setting_reference: str


@dataclass(frozen=True)
class MammographyMTFConfig:
    scanner_profile_id: str
    manufacturer: str | None
    manufacturer_model_name: str | None
    kvp: float | None
    anode_target_material: str | None
    filter_type: str | None
    filter_materials: tuple[str, ...]
    exposure_control_mode: str | None
    detector_type: str | None
    detector_configuration: str | None
    detector_calibration_state_reference: str | None
    flat_field_correction_reference: str | None
    flat_field_correction_applied: bool | None
    phantom_internal_id: str
    mtf_tool_internal_id: str
    mtf_tool_material: str
    attenuator_thickness_mm: float | None
    pmma_equivalent_thickness_mm: float | None
    tool_height_above_support_mm: float | None
    iaea_45mm_geometry_confirmed: bool
    manual_average_breast_technique_confirmed: bool
    chest_wall_axis_angle_deg: float
    edge_axis: MTFAxis
    roi_row_start_px: int
    roi_column_start_px: int
    roi_height_px: int
    roi_width_px: int
    edge_location_reviewed: bool
    edge_orientation_reviewed: bool
    allow_pixel_spacing_fallback: bool = False
    esf_half_width_mm: float = 1.0
    oversampling_factor: int = 4
    minimum_pixels_per_bin: int = 4
    minimum_profile_fraction: float = 0.70
    detector_calibration_state_reference: str | None = None
    flat_field_correction_reference: str | None = None
    flat_field_correction_applied: bool | None = None


@dataclass(frozen=True)
class MammographyMTFResult:
    protocol_id: str
    protocol_version: str
    state: MTFAnalysisState
    qc_report: QCReport
    scanner_profile_id: str
    phantom_internal_id: str
    mtf_tool_internal_id: str
    mtf_tool_material: str
    attenuator_thickness_mm: float | None
    pmma_equivalent_thickness_mm: float | None
    tool_height_above_support_mm: float | None
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    linearization_reference: str
    exposure_setting_reference: str
    spacing_source: str | None
    pixel_spacing_row_mm: float | None
    pixel_spacing_column_mm: float | None
    roi_bounds_px: tuple[int, int, int, int]
    edge_axis: str
    edge_angle_deg: float | None
    mtf_normal_axis_angle_deg: float | None
    chest_wall_axis_angle_deg: float | None
    edge_tilt_relative_to_chest_wall_deg: float | None
    edge_fit_r_squared: float | None
    edge_fit_rmse_mm: float | None
    edge_profile_count: int
    edge_profile_coverage_fraction: float
    esf_step_mm: float | None
    esf_monotonic_adjustment_rms: float | None
    nyquist_frequency_cycles_per_mm: float | None
    mtf50_cycles_per_mm: float | None
    mtf20_cycles_per_mm: float | None
    mtf_at_2_5_cycles_per_mm: float | None
    mtf_at_5_cycles_per_mm: float | None
    mtf_at_7_5_cycles_per_mm: float | None
    frequency_samples_cycles_per_mm: tuple[float, ...]
    mtf_samples: tuple[float, ...]
    limitations: tuple[str, ...]

    def to_qa_measurements(self) -> tuple[Any, ...]:
        """Convert continuous MTF outputs to separate equipment-QA metrics."""
        if self.state is not MTFAnalysisState.MEASURED:
            return ()

        from oncoprecision.qa.equipment import QAMeasurement

        values = (
            ("mtf50_frequency", self.mtf50_cycles_per_mm, "cycles/mm"),
            ("mtf20_frequency", self.mtf20_cycles_per_mm, "cycles/mm"),
            ("mtf_at_2_5_cycles_per_mm", self.mtf_at_2_5_cycles_per_mm, "dimensionless"),
            ("mtf_at_5_cycles_per_mm", self.mtf_at_5_cycles_per_mm, "dimensionless"),
            ("mtf_at_7_5_cycles_per_mm", self.mtf_at_7_5_cycles_per_mm, "dimensionless"),
        )
        method = (
            f"IAEA HHS No. 47 §4.2.11; OncoPrecision edge MTF extractor "
            f"v{self.protocol_version}"
        )
        return tuple(
            QAMeasurement(
                metric_name=name,
                value=float(value),
                unit=unit,
                method_reference=method,
            )
            for name, value, unit in values
            if value is not None
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_id": self.protocol_id,
            "protocol_version": self.protocol_version,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scanner_profile_id": self.scanner_profile_id,
            "manufacturer": self.manufacturer,
            "manufacturer_model_name": self.manufacturer_model_name,
            "kvp": self.kvp,
            "anode_target_material": self.anode_target_material,
            "filter_type": self.filter_type,
            "filter_materials": list(self.filter_materials),
            "exposure_control_mode": self.exposure_control_mode,
            "detector_type": self.detector_type,
            "detector_configuration": self.detector_configuration,
            "detector_calibration_state_reference": self.detector_calibration_state_reference,
            "flat_field_correction_reference": self.flat_field_correction_reference,
            "flat_field_correction_applied": self.flat_field_correction_applied,
            "phantom_internal_id": self.phantom_internal_id,
            "mtf_tool_internal_id": self.mtf_tool_internal_id,
            "mtf_tool_material": self.mtf_tool_material,
            "attenuator_thickness_mm": self.attenuator_thickness_mm,
            "pmma_equivalent_thickness_mm": self.pmma_equivalent_thickness_mm,
            "tool_height_above_support_mm": self.tool_height_above_support_mm,
            "image_artifact_reference": self.image_artifact_reference,
            "image_artifact_sha256": self.image_artifact_sha256,
            "image_pipeline_id": self.image_pipeline_id,
            "linearization_reference": self.linearization_reference,
            "exposure_setting_reference": self.exposure_setting_reference,
            "spacing_source": self.spacing_source,
            "pixel_spacing_row_mm": self.pixel_spacing_row_mm,
            "pixel_spacing_column_mm": self.pixel_spacing_column_mm,
            "roi_bounds_px": list(self.roi_bounds_px),
            "edge_axis": self.edge_axis,
            "edge_angle_deg": self.edge_angle_deg,
            "mtf_normal_axis_angle_deg": self.mtf_normal_axis_angle_deg,
            "chest_wall_axis_angle_deg": self.chest_wall_axis_angle_deg,
            "edge_tilt_relative_to_chest_wall_deg": (
                self.edge_tilt_relative_to_chest_wall_deg
            ),
            "edge_fit_r_squared": self.edge_fit_r_squared,
            "edge_fit_rmse_mm": self.edge_fit_rmse_mm,
            "edge_profile_count": self.edge_profile_count,
            "edge_profile_coverage_fraction": self.edge_profile_coverage_fraction,
            "esf_step_mm": self.esf_step_mm,
            "esf_monotonic_adjustment_rms": self.esf_monotonic_adjustment_rms,
            "nyquist_frequency_cycles_per_mm": self.nyquist_frequency_cycles_per_mm,
            "mtf50_cycles_per_mm": self.mtf50_cycles_per_mm,
            "mtf20_cycles_per_mm": self.mtf20_cycles_per_mm,
            "mtf_at_2_5_cycles_per_mm": self.mtf_at_2_5_cycles_per_mm,
            "mtf_at_5_cycles_per_mm": self.mtf_at_5_cycles_per_mm,
            "mtf_at_7_5_cycles_per_mm": self.mtf_at_7_5_cycles_per_mm,
            "frequency_samples_cycles_per_mm": list(self.frequency_samples_cycles_per_mm),
            "mtf_samples": list(self.mtf_samples),
            "interpretation": "CONTINUOUS_MTF_MEASUREMENTS_ONLY_NO_AUTOMATIC_ACCEPTANCE",
            "clinical_interpretation": False,
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class _EdgeFit:
    intercept_mm: float
    slope: float
    angle_deg: float
    r_squared: float
    rmse_mm: float
    profile_count: int
    coverage_fraction: float


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float, np.number))
        and not isinstance(value, (bool, np.bool_))
        and math.isfinite(float(value))
    )


def _valid_sha256(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _angle_difference_180(first: float, second: float) -> float:
    return abs((first - second + 90.0) % 180.0 - 90.0)


def _weighted_isotonic_increasing(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Weighted pool-adjacent-violators algorithm."""
    levels: list[float] = []
    masses: list[float] = []
    starts: list[int] = []
    ends: list[int] = []

    for index, (value, weight) in enumerate(zip(values, weights, strict=True)):
        levels.append(float(value))
        masses.append(float(weight))
        starts.append(index)
        ends.append(index + 1)
        while len(levels) >= 2 and levels[-2] > levels[-1]:
            combined_mass = masses[-2] + masses[-1]
            combined_level = (
                levels[-2] * masses[-2] + levels[-1] * masses[-1]
            ) / combined_mass
            levels[-2:] = [combined_level]
            masses[-2:] = [combined_mass]
            ends[-2:] = [ends[-1]]
            starts.pop()

    output = np.empty_like(values, dtype=np.float64)
    for level, start, end in zip(levels, starts, ends, strict=True):
        output[start:end] = level
    return output


def _find_crossing(profile: np.ndarray, threshold: float) -> float | None:
    shifted = profile.astype(np.float64, copy=False) - threshold
    candidates = np.flatnonzero(shifted[:-1] * shifted[1:] <= 0.0)
    if candidates.size == 0:
        return None
    gradients = np.abs(np.diff(profile.astype(np.float64, copy=False)))[candidates]
    index = int(candidates[int(np.argmax(gradients))])
    first = float(profile[index])
    second = float(profile[index + 1])
    if math.isclose(second, first, rel_tol=0.0, abs_tol=np.finfo(float).eps):
        return float(index) + 0.5
    fraction = (threshold - first) / (second - first)
    return float(index) + float(np.clip(fraction, 0.0, 1.0))


def _fit_edge(
    roi: np.ndarray,
    config: MammographyMTFConfig,
    row_spacing: float,
    column_spacing: float,
) -> _EdgeFit | None:
    lower, upper = np.quantile(roi.astype(np.float64), (0.10, 0.90))
    if not math.isfinite(float(lower + upper)) or upper <= lower:
        return None
    threshold = float((lower + upper) / 2.0)
    positions: list[float] = []
    independent: list[float] = []

    if config.edge_axis is MTFAxis.ROW:
        profiles = roi.T
        for index, profile in enumerate(profiles):
            crossing = _find_crossing(profile, threshold)
            if crossing is None:
                continue
            independent.append((config.roi_column_start_px + index + 0.5) * column_spacing)
            positions.append((config.roi_row_start_px + crossing + 0.5) * row_spacing)
        expected = roi.shape[1]
    else:
        profiles = roi
        for index, profile in enumerate(profiles):
            crossing = _find_crossing(profile, threshold)
            if crossing is None:
                continue
            independent.append((config.roi_row_start_px + index + 0.5) * row_spacing)
            positions.append((config.roi_column_start_px + crossing + 0.5) * column_spacing)
        expected = roi.shape[0]

    coverage = len(positions) / expected if expected else 0.0
    if coverage < config.minimum_profile_fraction or len(positions) < 3:
        return None

    x = np.asarray(independent, dtype=np.float64)
    y = np.asarray(positions, dtype=np.float64)
    slope, intercept = np.polyfit(x, y, 1)
    predicted = intercept + slope * x
    residuals = y - predicted
    ss_res = float(np.square(residuals).sum())
    ss_tot = float(np.square(y - y.mean()).sum())
    r_squared = 1.0 if ss_tot <= np.finfo(float).eps else 1.0 - ss_res / ss_tot
    rmse = math.sqrt(float(np.mean(np.square(residuals))))

    if config.edge_axis is MTFAxis.ROW:
        angle = math.degrees(math.atan(float(slope)))
    else:
        angle = math.degrees(math.atan2(1.0, float(slope)))

    return _EdgeFit(
        intercept_mm=float(intercept),
        slope=float(slope),
        angle_deg=float(angle),
        r_squared=float(r_squared),
        rmse_mm=float(rmse),
        profile_count=len(positions),
        coverage_fraction=float(coverage),
    )


def _frequency_at_level(
    frequencies: np.ndarray,
    mtf: np.ndarray,
    level: float,
) -> float | None:
    for index in range(len(mtf) - 1):
        first = float(mtf[index])
        second = float(mtf[index + 1])
        if first >= level and second <= level:
            if math.isclose(first, second, rel_tol=0.0, abs_tol=np.finfo(float).eps):
                return float(frequencies[index])
            fraction = (level - first) / (second - first)
            return float(
                frequencies[index]
                + fraction * (frequencies[index + 1] - frequencies[index])
            )
    return None


def _empty_result(
    config: MammographyMTFConfig,
    exposure: MammographyMTFExposure,
    blockers: tuple[str, ...],
    spacing_source: str | None = None,
    spacing: tuple[float, float] | None = None,
) -> MammographyMTFResult:
    metadata = exposure.metadata
    check = QCCheck(
        "mtf_analysis_input",
        QCStatus.ABSTAIN,
        "The edge MTF acquisition or analysis inputs are insufficient.",
        {"blockers": blockers},
    )
    return MammographyMTFResult(
        protocol_id=IAEA_MTF_PROTOCOL_ID,
        protocol_version=IAEA_MTF_PROTOCOL_VERSION,
        state=MTFAnalysisState.NOT_EVALUABLE,
        qc_report=build_qc_report("mammography_mtf", [check]),
        scanner_profile_id=config.scanner_profile_id,
        manufacturer=(
            metadata.manufacturer if isinstance(metadata.manufacturer, str) else None
        ),
        manufacturer_model_name=(
            metadata.manufacturer_model_name
            if isinstance(metadata.manufacturer_model_name, str) else None
        ),
        kvp=float(metadata.kvp) if _finite(metadata.kvp) else None,
        anode_target_material=(
            metadata.anode_target_material
            if isinstance(metadata.anode_target_material, str) else None
        ),
        filter_type=metadata.filter_type if isinstance(metadata.filter_type, str) else None,
        filter_materials=(
            tuple(metadata.filter_materials)
            if isinstance(metadata.filter_materials, (tuple, list)) else ()
        ),
        exposure_control_mode=(
            metadata.exposure_control_mode
            if isinstance(metadata.exposure_control_mode, str) else None
        ),
        detector_type=metadata.detector_type if isinstance(metadata.detector_type, str) else None,
        detector_configuration=(
            metadata.detector_configuration
            if isinstance(metadata.detector_configuration, str) else None
        ),
        detector_calibration_state_reference=config.detector_calibration_state_reference,
        flat_field_correction_reference=config.flat_field_correction_reference,
        flat_field_correction_applied=config.flat_field_correction_applied,
        phantom_internal_id=config.phantom_internal_id,
        mtf_tool_internal_id=config.mtf_tool_internal_id,
        mtf_tool_material=config.mtf_tool_material,
        attenuator_thickness_mm=float(config.attenuator_thickness_mm) if _finite(config.attenuator_thickness_mm) else None,
        pmma_equivalent_thickness_mm=float(config.pmma_equivalent_thickness_mm) if _finite(config.pmma_equivalent_thickness_mm) else None,
        tool_height_above_support_mm=float(config.tool_height_above_support_mm) if _finite(config.tool_height_above_support_mm) else None,
        image_artifact_reference=(
            exposure.image_artifact_reference
            if isinstance(exposure.image_artifact_reference, str) else ""
        ),
        image_artifact_sha256=(
            exposure.image_artifact_sha256
            if isinstance(exposure.image_artifact_sha256, str) else ""
        ),
        image_pipeline_id=exposure.image_pipeline_id if isinstance(exposure.image_pipeline_id, str) else "",
        linearization_reference=(
            exposure.linearization_reference
            if isinstance(exposure.linearization_reference, str) else ""
        ),
        exposure_setting_reference=(
            exposure.exposure_setting_reference
            if isinstance(exposure.exposure_setting_reference, str) else ""
        ),
        spacing_source=spacing_source,
        pixel_spacing_row_mm=(
            float(spacing[0])
            if isinstance(spacing, (tuple, list)) and len(spacing) == 2 and _finite(spacing[0])
            else None
        ),
        pixel_spacing_column_mm=(
            float(spacing[1])
            if isinstance(spacing, (tuple, list)) and len(spacing) == 2 and _finite(spacing[1])
            else None
        ),
        roi_bounds_px=(
            config.roi_row_start_px, config.roi_column_start_px,
            config.roi_height_px, config.roi_width_px,
        ),
        edge_axis=getattr(config.edge_axis, "value", str(config.edge_axis)),
        edge_angle_deg=None,
        mtf_normal_axis_angle_deg=None,
        chest_wall_axis_angle_deg=float(config.chest_wall_axis_angle_deg) if _finite(config.chest_wall_axis_angle_deg) else None,
        edge_tilt_relative_to_chest_wall_deg=None,
        edge_fit_r_squared=None,
        edge_fit_rmse_mm=None,
        edge_profile_count=0,
        edge_profile_coverage_fraction=0.0,
        esf_step_mm=None,
        esf_monotonic_adjustment_rms=None,
        nyquist_frequency_cycles_per_mm=None,
        mtf50_cycles_per_mm=None,
        mtf20_cycles_per_mm=None,
        mtf_at_2_5_cycles_per_mm=None,
        mtf_at_5_cycles_per_mm=None,
        mtf_at_7_5_cycles_per_mm=None,
        frequency_samples_cycles_per_mm=(),
        mtf_samples=(),
        limitations=("No MTF curve is reported when the input protocol or image is not evaluable.",),
    )


def analyze_iaea_mammography_mtf(
    exposure: MammographyMTFExposure,
    config: MammographyMTFConfig,
) -> MammographyMTFResult:
    """Measure one slanted-edge MTF curve; do not apply acceptance thresholds."""
    blockers: list[str] = []
    if not all(
        isinstance(value, str) and value.strip()
        for value in (
            config.scanner_profile_id,
            config.phantom_internal_id,
            config.mtf_tool_internal_id,
            config.mtf_tool_material,
        )
    ):
        blockers.append("Scanner, phantom and MTF tool references/material are required.")
    if not _finite(config.attenuator_thickness_mm) or config.attenuator_thickness_mm <= 0:
        blockers.append("A positive, finite metal attenuator thickness is required.")
    if not _finite(config.pmma_equivalent_thickness_mm) or config.pmma_equivalent_thickness_mm <= 0:
        blockers.append("PMMA-equivalent thickness must be positive and finite.")
    if not _finite(config.tool_height_above_support_mm) or config.tool_height_above_support_mm <= 0:
        blockers.append("MTF tool height above the breast support must be positive and finite.")
    if not config.iaea_45mm_geometry_confirmed:
        blockers.append("The operator must confirm the IAEA 45 mm test geometry.")
    if not config.manual_average_breast_technique_confirmed:
        blockers.append("Manual exposure factors representative of the average breast must be confirmed.")
    if not _finite(config.chest_wall_axis_angle_deg):
        blockers.append("The reviewed chest-wall axis angle must be finite.")
    if not isinstance(config.edge_axis, MTFAxis):
        blockers.append("Edge search axis must be explicit.")
    if not config.edge_location_reviewed or not config.edge_orientation_reviewed:
        blockers.append("The edge ROI location and orientation require operator review.")
    if config.detector_calibration_state_reference is not None and (
        not isinstance(config.detector_calibration_state_reference, str)
        or not config.detector_calibration_state_reference.strip()
    ):
        blockers.append("A detector calibration-state reference must be non-empty when supplied.")
    if config.flat_field_correction_reference is not None and (
        not isinstance(config.flat_field_correction_reference, str)
        or not config.flat_field_correction_reference.strip()
    ):
        blockers.append("A flat-field correction reference must be non-empty when supplied.")
    if config.flat_field_correction_applied is not None and (
        not isinstance(config.flat_field_correction_applied, bool)
    ):
        blockers.append("flat_field_correction_applied must be true or false when supplied.")
    if not _finite(config.esf_half_width_mm) or config.esf_half_width_mm <= 0:
        blockers.append("ESF half-width must be positive and finite.")
    if (
        isinstance(config.oversampling_factor, bool)
        or not isinstance(config.oversampling_factor, int)
        or config.oversampling_factor < 2
    ):
        blockers.append("ESF oversampling factor must be an integer of at least two.")
    if (
        isinstance(config.minimum_pixels_per_bin, bool)
        or not isinstance(config.minimum_pixels_per_bin, int)
        or config.minimum_pixels_per_bin < 1
    ):
        blockers.append("Minimum ESF bin population must be a positive integer.")
    if (
        not _finite(config.minimum_profile_fraction)
        or not 0.0 < config.minimum_profile_fraction <= 1.0
    ):
        blockers.append("Minimum edge-profile coverage must be in (0, 1].")
    if blockers:
        return _empty_result(config, exposure, tuple(blockers))

    pixels = np.asarray(exposure.pixels)
    if pixels.ndim != 2 or pixels.size == 0:
        blockers.append("A non-empty two-dimensional pixel matrix is required.")
    elif (
        not np.issubdtype(pixels.dtype, np.number)
        or not np.isrealobj(pixels)
        or not np.isfinite(pixels).all()
    ):
        blockers.append("Pixel matrix values must be finite real numbers.")
    metadata = exposure.metadata
    if metadata.modality != "MG" or metadata.sop_class_uid != DM_PROCESSING:
        blockers.append(
            "Only Digital Mammography X-Ray Image Storage - For Processing SOP Class is supported."
        )
    if any(str(item).strip().upper() == "DERIVED" for item in metadata.image_type):
        blockers.append("Derived images are excluded from the initial MTF acquisition route.")
    if metadata.number_of_frames != 1:
        blockers.append("Multiframe mammography objects are not supported.")
    if metadata.photometric_interpretation not in ("MONOCHROME1", "MONOCHROME2"):
        blockers.append("Only MONOCHROME1/2 images are supported.")
    if (
        not exposure.linearized_pixels
        or not isinstance(exposure.linearization_reference, str)
        or not exposure.linearization_reference.strip()
    ):
        blockers.append("An externally linearized detector-signal array and its method reference are required.")
    if (
        not isinstance(exposure.image_artifact_reference, str)
        or not exposure.image_artifact_reference.strip()
        or not _valid_sha256(exposure.image_artifact_sha256)
    ):
        blockers.append("A source image artifact reference and SHA-256 are required.")
    if (
        not isinstance(exposure.image_pipeline_id, str)
        or not exposure.image_pipeline_id.strip()
        or not isinstance(exposure.exposure_setting_reference, str)
        or not exposure.exposure_setting_reference.strip()
    ):
        blockers.append("Image processing pipeline and exposure-setting references are required.")
    if pixels.ndim == 2 and (
        (metadata.rows is not None and metadata.rows != pixels.shape[0])
        or (metadata.columns is not None and metadata.columns != pixels.shape[1])
    ):
        blockers.append("Decoded pixel dimensions do not match DICOM Rows/Columns.")

    spacing_source = "IMAGER_PIXEL_SPACING"
    spacing = metadata.imager_pixel_spacing_mm
    if spacing is None and config.allow_pixel_spacing_fallback:
        spacing = metadata.pixel_spacing_mm
        spacing_source = "PIXEL_SPACING_EXPLICIT_FALLBACK"
    spacing_valid = (
        isinstance(spacing, (tuple, list))
        and len(spacing) == 2
        and all(_finite(value) and float(value) > 0 for value in spacing)
    )
    if not spacing_valid:
        blockers.append("Valid detector-plane pixel spacing is required for cycles/mm.")
    if blockers:
        return _empty_result(config, exposure, tuple(blockers), spacing_source, spacing)

    assert pixels.ndim == 2 and spacing is not None
    row_spacing, column_spacing = float(spacing[0]), float(spacing[1])
    row_start, column_start = config.roi_row_start_px, config.roi_column_start_px
    height, width = config.roi_height_px, config.roi_width_px
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (
        row_start, column_start, height, width
    )):
        blockers.append("ROI coordinates and dimensions must be integers.")
    elif row_start < 0 or column_start < 0 or height < 3 or width < 3 or (
        row_start + height > pixels.shape[0] or column_start + width > pixels.shape[1]
    ):
        blockers.append("The reviewed edge ROI must be at least 3x3 pixels and lie inside the image.")
    if blockers:
        return _empty_result(config, exposure, tuple(blockers), spacing_source, spacing)

    roi = np.asarray(
        pixels[row_start:row_start + height, column_start:column_start + width],
        dtype=np.float64,
    )
    fit = _fit_edge(roi, config, row_spacing, column_spacing)
    if fit is None:
        return _empty_result(
            config, exposure,
            ("A sufficiently continuous high-contrast edge could not be fitted inside the reviewed ROI.",),
            spacing_source, spacing,
        )

    tilt = _angle_difference_180(fit.angle_deg, config.chest_wall_axis_angle_deg)
    review_messages: list[str] = []
    if not 2.0 <= tilt <= 5.0:
        review_messages.append(
            "Measured edge tilt is outside the IAEA approximate 2–5 degree placement range."
        )
    if spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK":
        review_messages.append("PixelSpacing fallback was used instead of detector-plane ImagerPixelSpacing.")

    rows, columns = np.indices(roi.shape, dtype=np.float64)
    x_mm = (column_start + columns + 0.5) * column_spacing
    y_mm = (row_start + rows + 0.5) * row_spacing
    if config.edge_axis is MTFAxis.ROW:
        normal_distance = (
            y_mm - fit.intercept_mm - fit.slope * x_mm
        ) / math.sqrt(1.0 + fit.slope * fit.slope)
        normal_row = 1.0 / math.sqrt(1.0 + fit.slope * fit.slope)
        normal_column = -fit.slope / math.sqrt(1.0 + fit.slope * fit.slope)
    else:
        normal_distance = (
            x_mm - fit.intercept_mm - fit.slope * y_mm
        ) / math.sqrt(1.0 + fit.slope * fit.slope)
        normal_column = 1.0 / math.sqrt(1.0 + fit.slope * fit.slope)
        normal_row = -fit.slope / math.sqrt(1.0 + fit.slope * fit.slope)

    half_width = float(config.esf_half_width_mm)
    positive_side = roi[normal_distance >= 0.5 * half_width]
    negative_side = roi[normal_distance <= -0.5 * half_width]
    if positive_side.size == 0 or negative_side.size == 0:
        return _empty_result(
            config, exposure,
            ("The edge ROI does not contain sufficient signal on both sides of the fitted edge.",),
            spacing_source, spacing,
        )
    if float(np.mean(positive_side)) < float(np.mean(negative_side)):
        normal_distance = -normal_distance
        normal_row = -normal_row
        normal_column = -normal_column

    # The sampled detector grid has a rectangular Nyquist region. The
    # directional cutoff is the first intersection of the edge-normal ray
    # with that region; a radial projection of pixel pitch would be incorrect
    # for anisotropic spacing and over-restrict diagonal directions.
    nyquist_candidates = []
    if abs(normal_column) > np.finfo(float).eps:
        nyquist_candidates.append(
            1.0 / (2.0 * column_spacing * abs(normal_column))
        )
    if abs(normal_row) > np.finfo(float).eps:
        nyquist_candidates.append(
            1.0 / (2.0 * row_spacing * abs(normal_row))
        )
    nyquist = min(nyquist_candidates)
    esf_step = min(row_spacing, column_spacing) / config.oversampling_factor
    number_of_bins = int(math.floor(2.0 * half_width / esf_step))
    if number_of_bins < 8:
        return _empty_result(
            config, exposure,
            ("The ESF interval yields too few oversampled bins.",),
            spacing_source, spacing,
        )

    bin_index = np.floor((normal_distance + half_width) / esf_step).astype(np.int64)
    in_range = (bin_index >= 0) & (bin_index < number_of_bins)
    selected_bins = bin_index[in_range]
    selected_values = roi[in_range]
    counts = np.bincount(selected_bins, minlength=number_of_bins)
    sums = np.bincount(selected_bins, weights=selected_values, minlength=number_of_bins)
    if np.any(counts < config.minimum_pixels_per_bin):
        return _empty_result(
            config, exposure,
            ("One or more oversampled ESF bins have insufficient pixel support.",),
            spacing_source, spacing,
        )

    raw_esf = sums / counts
    monotonic_esf = _weighted_isotonic_increasing(raw_esf, counts.astype(np.float64))
    adjustment = float(np.sqrt(np.mean(np.square(monotonic_esf - raw_esf))))
    lsf = (monotonic_esf[2:] - monotonic_esf[:-2]) / (2.0 * esf_step)
    if lsf.size < 8 or not np.isfinite(lsf).all():
        return _empty_result(
            config, exposure,
            ("The differentiated line-spread function is insufficient or non-finite.",),
            spacing_source, spacing,
        )

    n_fft_target = max(1024, 4 * lsf.size)
    n_fft = 1 << (n_fft_target - 1).bit_length()
    fft_values = np.abs(np.fft.rfft(lsf, n=n_fft))
    if fft_values.size == 0 or not _finite(fft_values[0]) or fft_values[0] <= 0:
        return _empty_result(
            config, exposure,
            ("The line-spread function has no positive DC component.",),
            spacing_source, spacing,
        )

    frequencies = np.fft.rfftfreq(n_fft, d=esf_step)
    mtf = fft_values / float(fft_values[0])
    # The central difference is [ESF(i+1)-ESF(i-1)]/(2*h): samples
    # are 2*h apart, but sit at offsets +/-h from the centre. Its discrete
    # derivative response is sin(omega*h)/h, so the correction phase uses h.
    derivative_half_spacing = esf_step
    derivative_phase = 2.0 * math.pi * frequencies * derivative_half_spacing
    correction = np.ones_like(derivative_phase)
    nonzero = derivative_phase > np.finfo(float).eps
    correction[nonzero] = (
        derivative_phase[nonzero] / np.sin(derivative_phase[nonzero])
    )
    mtf *= correction

    valid = frequencies <= nyquist
    frequencies = frequencies[valid]
    mtf = mtf[valid]
    mtf50 = _frequency_at_level(frequencies, mtf, 0.50)
    mtf20 = _frequency_at_level(frequencies, mtf, 0.20)

    def mtf_at(target: float) -> float | None:
        if target > nyquist:
            return None
        return float(np.interp(target, frequencies, mtf))

    checks = [
        QCCheck(
            "iaea_mtf_acquisition_context",
            QCStatus.PASS,
            "Operator-confirmed 45 mm geometry and manual average-breast exposure context are recorded.",
            {
                "pmma_equivalent_thickness_mm": config.pmma_equivalent_thickness_mm,
                "tool_height_above_support_mm": config.tool_height_above_support_mm,
                "attenuator_thickness_mm": config.attenuator_thickness_mm,
            },
        ),
        QCCheck(
            "linearized_pixel_representation",
            QCStatus.PASS,
            "An externally linearized image array and source-method reference were supplied.",
            {"linearization_reference": exposure.linearization_reference},
        ),
        QCCheck(
            "edge_fit_and_sampling",
            QCStatus.REVIEW_REQUIRED,
            "The edge fit and oversampled edge-spread function require inspection before physical QA interpretation.",
            {
                "edge_fit_r_squared": fit.r_squared,
                "edge_fit_rmse_mm": fit.rmse_mm,
                "edge_angle_deg": fit.angle_deg,
                "edge_tilt_relative_to_chest_wall_deg": tilt,
                "profile_coverage_fraction": fit.coverage_fraction,
                "esf_bin_width_mm": esf_step,
                "esf_monotonic_adjustment_rms": adjustment,
                "review_items": tuple(review_messages),
            },
        ),
        QCCheck(
            "physicist_interpretation",
            QCStatus.REVIEW_REQUIRED,
            "MTF50/MTF20 and MTF values at reference frequencies are continuous measurements only; compare with manufacturer specifications and an approved baseline under medical-physicist review.",
            {"nyquist_frequency_cycles_per_mm": nyquist},
        ),
    ]
    if mtf50 is None or mtf20 is None:
        checks.append(QCCheck(
            "mtf_crossing_range",
            QCStatus.REVIEW_REQUIRED,
            "MTF50 or MTF20 did not cross within the detector Nyquist range; inspect the curve and acquisition.",
            {"mtf50_cycles_per_mm": mtf50, "mtf20_cycles_per_mm": mtf20},
        ))
    return MammographyMTFResult(
        protocol_id=IAEA_MTF_PROTOCOL_ID,
        protocol_version=IAEA_MTF_PROTOCOL_VERSION,
        state=MTFAnalysisState.MEASURED,
        qc_report=build_qc_report("mammography_mtf", checks),
        scanner_profile_id=config.scanner_profile_id,
        manufacturer=(
            metadata.manufacturer if isinstance(metadata.manufacturer, str) else None
        ),
        manufacturer_model_name=(
            metadata.manufacturer_model_name
            if isinstance(metadata.manufacturer_model_name, str) else None
        ),
        kvp=float(metadata.kvp) if _finite(metadata.kvp) else None,
        anode_target_material=(
            metadata.anode_target_material
            if isinstance(metadata.anode_target_material, str) else None
        ),
        filter_type=metadata.filter_type if isinstance(metadata.filter_type, str) else None,
        filter_materials=(
            tuple(metadata.filter_materials)
            if isinstance(metadata.filter_materials, (tuple, list)) else ()
        ),
        exposure_control_mode=(
            metadata.exposure_control_mode
            if isinstance(metadata.exposure_control_mode, str) else None
        ),
        detector_type=metadata.detector_type if isinstance(metadata.detector_type, str) else None,
        detector_configuration=(
            metadata.detector_configuration
            if isinstance(metadata.detector_configuration, str) else None
        ),
        detector_calibration_state_reference=config.detector_calibration_state_reference,
        flat_field_correction_reference=config.flat_field_correction_reference,
        flat_field_correction_applied=config.flat_field_correction_applied,
        phantom_internal_id=config.phantom_internal_id,
        mtf_tool_internal_id=config.mtf_tool_internal_id,
        mtf_tool_material=config.mtf_tool_material,
        attenuator_thickness_mm=float(config.attenuator_thickness_mm),
        pmma_equivalent_thickness_mm=float(config.pmma_equivalent_thickness_mm),
        tool_height_above_support_mm=float(config.tool_height_above_support_mm),
        image_artifact_reference=exposure.image_artifact_reference,
        image_artifact_sha256=exposure.image_artifact_sha256,
        image_pipeline_id=exposure.image_pipeline_id,
        linearization_reference=exposure.linearization_reference,
        exposure_setting_reference=exposure.exposure_setting_reference,
        spacing_source=spacing_source,
        pixel_spacing_row_mm=row_spacing,
        pixel_spacing_column_mm=column_spacing,
        roi_bounds_px=(row_start, column_start, height, width),
        edge_axis=config.edge_axis.value,
        edge_angle_deg=fit.angle_deg,
        mtf_normal_axis_angle_deg=(fit.angle_deg + 90.0) % 180.0,
        chest_wall_axis_angle_deg=float(config.chest_wall_axis_angle_deg),
        edge_tilt_relative_to_chest_wall_deg=tilt,
        edge_fit_r_squared=fit.r_squared,
        edge_fit_rmse_mm=fit.rmse_mm,
        edge_profile_count=fit.profile_count,
        edge_profile_coverage_fraction=fit.coverage_fraction,
        esf_step_mm=esf_step,
        esf_monotonic_adjustment_rms=adjustment,
        nyquist_frequency_cycles_per_mm=nyquist,
        mtf50_cycles_per_mm=mtf50,
        mtf20_cycles_per_mm=mtf20,
        mtf_at_2_5_cycles_per_mm=mtf_at(2.5),
        mtf_at_5_cycles_per_mm=mtf_at(5.0),
        mtf_at_7_5_cycles_per_mm=mtf_at(7.5),
        frequency_samples_cycles_per_mm=tuple(float(value) for value in frequencies),
        mtf_samples=tuple(float(value) for value in mtf),
        limitations=(
            "The 45 mm test geometry, MTF tool material/edge quality, manual technique and edge ROI are operator-attested; the tool certificate is not independently verified.",
            "Pixel values must already be linearized with a documented detector inverse-response method; this module does not linearize, rescale, invert MONOCHROME1 or apply VOI.",
            "The edge is fitted from an operator-reviewed rectangular ROI using a global 10th/90th percentile threshold; complex backgrounds, multiple edges and nonuniform scatter can bias the fit.",
            "The edge-spread function is oversampled by signed physical distance, weighted-monotonic constrained, differentiated by a central finite difference and Fourier transformed with a finite-difference correction.",
            "The ESF monotonic constraint is an explicit noise-control step; its RMS adjustment is retained so reviewers can inspect the amount of alteration.",
            "The reported curve is restricted to the directional detector Nyquist frequency; it is a one-dimensional directional presampling MTF estimate.",
            "This is an engineering implementation informed by the IAEA edge procedure and published IEC-style slanted-edge processing; no claim of full IEC 62220-1-2 compliance is made.",
            "No baseline comparison, manufacturer tolerance, spatial-uniformity map or automatic equipment acceptance is applied.",
            "Synthetic validation does not establish physical phantom agreement, test-tool accuracy or clinical image quality.",
        ),
    )
