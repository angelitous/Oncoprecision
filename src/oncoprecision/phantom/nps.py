"""IEC 62220-1-2-informed mammography 2D NPS / NNPS analysis.

One invocation analyzes one fixed detector exposure level using repeated
flat-field For Processing images. Pixel linearization and clinical flat-field
correction are external, declared steps; this module does not compute DQE.
"""
from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.phantom.response_noise import KermaKind, KermaSource
from oncoprecision.qc.engine import build_qc_report


MAMMOGRAPHY_NPS_METHOD_ID = "ONCOPRECISION-MAMMOGRAPHY-NPS"
MAMMOGRAPHY_NPS_METHOD_VERSION = "1.0"
IEC_NPS_SOURCE_REFERENCE = "IEC 62220-1-2:2007"
DM_PROCESSING = "1.2.840.10008.5.1.4.1.1.1.2.1"
NPS_ANALYSIS_REGION_MM = 50.0
NPS_MINIMUM_FIELD_EXTENT_MM = 100.0
NPS_REFERENCE_WINDOW_SIZE_PX = 256
NPS_REFERENCE_OVERLAP_PX = 128
NPS_REFERENCE_MINIMUM_SOURCE_PIXELS = 4_000_000
NPS_AXIS_AVERAGING_LINES = 14


class NPSAnalysisState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


class NPSTrendRemovalMethod(StrEnum):
    NONE = "NONE"
    QUADRATIC_2D = "QUADRATIC_2D"


@dataclass(frozen=True)
class MammographyNPSExposure:
    """One flat-field acquisition and externally linearized detector matrix."""

    pixels: np.ndarray
    metadata: ImageMetadata
    air_kerma_ugy: float
    kerma_source: KermaSource
    kerma_kind: KermaKind
    kerma_reference: str
    exposure_setting_reference: str
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    linearized_pixels: bool
    linearization_reference: str
    environment_reference: str


@dataclass(frozen=True)
class MammographyNPSConfig:
    scanner_profile_id: str
    exposure_level_reference: str
    acquisition_setting_reference: str
    detector_calibration_state_reference: str
    flat_field_review_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    linearized_signal_unit: str
    operator_reference: str
    analysis_roi_row_start_px: int
    analysis_roi_column_start_px: int
    relative_kerma_tolerance_percent: float
    window_size_px: int = NPS_REFERENCE_WINDOW_SIZE_PX
    overlap_px: int = NPS_REFERENCE_OVERLAP_PX
    minimum_source_pixel_count: int = NPS_REFERENCE_MINIMUM_SOURCE_PIXELS
    trend_removal_method: NPSTrendRemovalMethod = NPSTrendRemovalMethod.QUADRATIC_2D
    allow_pixel_spacing_fallback: bool = False
    offset_calibration_event_reference: str | None = None
    offset_calibration_only_attested: bool = False


@dataclass(frozen=True)
class MammographyNPSProvenance:
    exposure_index: int
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    linearization_reference: str
    exposure_setting_reference: str
    air_kerma_ugy: float | None
    kerma_source: str
    kerma_kind: str
    kerma_reference: str
    environment_reference: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MammographyNPSResult:
    method_id: str
    method_version: str
    standard_reference: str
    state: NPSAnalysisState
    qc_report: QCReport
    scanner_profile_id: str
    exposure_level_reference: str
    acquisition_setting_reference: str
    detector_calibration_state_reference: str
    flat_field_review_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    operator_reference: str
    manufacturer: str | None
    manufacturer_model_name: str | None
    kvp: float | None
    anode_target_material: str | None
    filter_type: str | None
    filter_materials: tuple[str, ...]
    exposure_control_mode: str | None
    detector_type: str | None
    detector_configuration: str | None
    offset_calibration_event_reference: str | None
    offset_calibration_only_attested: bool
    linearized_signal_unit: str
    nps_unit: str
    nnps_unit: str
    spacing_source: str | None
    pixel_spacing_row_mm: float | None
    pixel_spacing_column_mm: float | None
    analysis_roi_bounds_px: tuple[int, int, int, int]
    analysis_region_width_mm: float
    analysis_region_height_mm: float
    trend_removal_method: str
    window_size_px: int
    overlap_px: int
    exposure_count: int
    source_pixel_count: int
    roi_count: int
    linearized_signal_mean: float | None
    air_kerma_mean_ugy: float | None
    air_kerma_standard_deviation_ugy: float | None
    air_kerma_max_relative_deviation_percent: float | None
    air_kerma_source: str | None
    air_kerma_kind: str | None
    frequency_row_cycles_per_mm: tuple[float, ...]
    frequency_column_cycles_per_mm: tuple[float, ...]
    nps_2d: tuple[tuple[float, ...], ...]
    nnps_2d: tuple[tuple[float, ...], ...] | None
    frequency_horizontal_cycles_per_mm: tuple[float, ...]
    nps_horizontal: tuple[float, ...]
    nnps_horizontal: tuple[float, ...] | None
    frequency_vertical_cycles_per_mm: tuple[float, ...]
    nps_vertical: tuple[float, ...]
    nnps_vertical: tuple[float, ...] | None
    provenance: tuple[MammographyNPSProvenance, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "standard_reference": self.standard_reference,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scope": {
                "scanner_profile_id": self.scanner_profile_id,
                "exposure_level_reference": self.exposure_level_reference,
                "acquisition_setting_reference": self.acquisition_setting_reference,
                "detector_calibration_state_reference": self.detector_calibration_state_reference,
                "flat_field_review_reference": self.flat_field_review_reference,
                "flat_field_correction_reference": self.flat_field_correction_reference,
                "flat_field_correction_applied": self.flat_field_correction_applied,
                "operator_reference": self.operator_reference,
                "manufacturer": self.manufacturer,
                "manufacturer_model_name": self.manufacturer_model_name,
                "kvp": self.kvp,
                "anode_target_material": self.anode_target_material,
                "filter_type": self.filter_type,
                "filter_materials": list(self.filter_materials),
                "exposure_control_mode": self.exposure_control_mode,
                "detector_type": self.detector_type,
                "detector_configuration": self.detector_configuration,
                "offset_calibration_event_reference": self.offset_calibration_event_reference,
                "offset_calibration_only_attested": self.offset_calibration_only_attested,
                "linearized_signal_unit": self.linearized_signal_unit,
                "nps_unit": self.nps_unit,
                "nnps_unit": self.nnps_unit,
            },
            "spacing_source": self.spacing_source,
            "pixel_spacing_row_mm": self.pixel_spacing_row_mm,
            "pixel_spacing_column_mm": self.pixel_spacing_column_mm,
            "analysis_roi_bounds_px": list(self.analysis_roi_bounds_px),
            "analysis_region_width_mm": self.analysis_region_width_mm,
            "analysis_region_height_mm": self.analysis_region_height_mm,
            "trend_removal_method": self.trend_removal_method,
            "window_size_px": self.window_size_px,
            "overlap_px": self.overlap_px,
            "exposure_count": self.exposure_count,
            "source_pixel_count": self.source_pixel_count,
            "roi_count": self.roi_count,
            "linearized_signal_mean": self.linearized_signal_mean,
            "air_kerma_mean_ugy": self.air_kerma_mean_ugy,
            "air_kerma_standard_deviation_ugy": self.air_kerma_standard_deviation_ugy,
            "air_kerma_max_relative_deviation_percent": (
                self.air_kerma_max_relative_deviation_percent
            ),
            "air_kerma_source": self.air_kerma_source,
            "air_kerma_kind": self.air_kerma_kind,
            "frequency_row_cycles_per_mm": list(self.frequency_row_cycles_per_mm),
            "frequency_column_cycles_per_mm": list(self.frequency_column_cycles_per_mm),
            "nps_2d": [list(row) for row in self.nps_2d],
            "nnps_2d": (
                None if self.nnps_2d is None
                else [list(row) for row in self.nnps_2d]
            ),
            "frequency_horizontal_cycles_per_mm": list(
                self.frequency_horizontal_cycles_per_mm
            ),
            "nps_horizontal": list(self.nps_horizontal),
            "nnps_horizontal": (
                None if self.nnps_horizontal is None
                else list(self.nnps_horizontal)
            ),
            "frequency_vertical_cycles_per_mm": list(
                self.frequency_vertical_cycles_per_mm
            ),
            "nps_vertical": list(self.nps_vertical),
            "nnps_vertical": (
                None if self.nnps_vertical is None
                else list(self.nnps_vertical)
            ),
            "provenance": [item.to_dict() for item in self.provenance],
            "interpretation": "2D_NPS_AND_AXIS_AVERAGED_NNPS_AT_ONE_EXPOSURE_LEVEL",
            "equipment_acceptance": False,
            "dqe_calculated": False,
            "clinical_interpretation": False,
            "limitations": list(self.limitations),
        }


def _nps_unit_for_signal(signal_unit: str) -> str:
    """Return the physical unit after squaring signal and multiplying by mm²."""
    if signal_unit == "photons/mm2":
        return "photons^2/mm^2"
    return f"{signal_unit}^2 mm^2"


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float, np.number))
        and not isinstance(value, (bool, np.bool_))
        and math.isfinite(float(value))
    )


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _valid_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _spacing_for_image(
    metadata: ImageMetadata,
    allow_fallback: bool,
) -> tuple[tuple[float, float] | None, str | None]:
    spacing = metadata.imager_pixel_spacing_mm
    if spacing is not None:
        source = "IMAGER_PIXEL_SPACING"
    elif allow_fallback:
        spacing = metadata.pixel_spacing_mm
        source = "PIXEL_SPACING_EXPLICIT_FALLBACK"
    else:
        return None, None

    if (
        not isinstance(spacing, (tuple, list))
        or len(spacing) != 2
        or not all(_finite(value) and float(value) > 0 for value in spacing)
    ):
        return None, source
    return (float(spacing[0]), float(spacing[1])), source


def _quadratic_detrend(region: np.ndarray) -> np.ndarray:
    """Remove one second-order surface fitted over the full 50 mm analysis area."""
    height, width = region.shape
    row_axis = np.linspace(-1.0, 1.0, height, dtype=np.float64)
    column_axis = np.linspace(-1.0, 1.0, width, dtype=np.float64)
    row_grid, column_grid = np.meshgrid(row_axis, column_axis, indexing="ij")
    design = np.column_stack((
        np.ones(region.size, dtype=np.float64),
        column_grid.ravel(),
        row_grid.ravel(),
        np.square(column_grid.ravel()),
        column_grid.ravel() * row_grid.ravel(),
        np.square(row_grid.ravel()),
    ))
    coefficients, *_ = np.linalg.lstsq(
        design, region.astype(np.float64, copy=False).ravel(), rcond=None
    )
    trend = (design @ coefficients).reshape(region.shape)
    return region.astype(np.float64, copy=False) - trend


def _empty_result(
    config: MammographyNPSConfig,
    exposures: Sequence[MammographyNPSExposure],
    blockers: Sequence[str],
    spacing_source: str | None = None,
    spacing: tuple[float, float] | None = None,
    source_pixel_count: int = 0,
) -> MammographyNPSResult:
    check = QCCheck(
        "nps_input_contract",
        QCStatus.ABSTAIN,
        "The mammography NPS acquisition series or analysis inputs are insufficient.",
        {"blockers": tuple(blockers)},
    )
    provenance = tuple(
        MammographyNPSProvenance(
            exposure_index=index,
            image_artifact_reference=(
                item.image_artifact_reference
                if isinstance(item.image_artifact_reference, str) else ""
            ),
            image_artifact_sha256=(
                item.image_artifact_sha256
                if isinstance(item.image_artifact_sha256, str) else ""
            ),
            image_pipeline_id=(
                item.image_pipeline_id if isinstance(item.image_pipeline_id, str) else ""
            ),
            linearization_reference=(
                item.linearization_reference
                if isinstance(item.linearization_reference, str) else ""
            ),
            exposure_setting_reference=(
                item.exposure_setting_reference
                if isinstance(item.exposure_setting_reference, str) else ""
            ),
            air_kerma_ugy=(
                float(item.air_kerma_ugy) if _finite(item.air_kerma_ugy) else None
            ),
            kerma_source=(
                item.kerma_source.value if isinstance(item.kerma_source, KermaSource) else ""
            ),
            kerma_kind=(
                item.kerma_kind.value if isinstance(item.kerma_kind, KermaKind) else ""
            ),
            kerma_reference=item.kerma_reference if isinstance(item.kerma_reference, str) else "",
            environment_reference=(
                item.environment_reference
                if isinstance(item.environment_reference, str) else ""
            ),
        )
        for index, item in enumerate(exposures)
    )
    return MammographyNPSResult(
        method_id=MAMMOGRAPHY_NPS_METHOD_ID,
        method_version=MAMMOGRAPHY_NPS_METHOD_VERSION,
        standard_reference=IEC_NPS_SOURCE_REFERENCE,
        state=NPSAnalysisState.NOT_EVALUABLE,
        qc_report=build_qc_report("mammography_nps", [check]),
        scanner_profile_id=(
            config.scanner_profile_id if isinstance(config.scanner_profile_id, str) else ""
        ),
        exposure_level_reference=(
            config.exposure_level_reference
            if isinstance(config.exposure_level_reference, str) else ""
        ),
        acquisition_setting_reference=(
            config.acquisition_setting_reference
            if isinstance(config.acquisition_setting_reference, str) else ""
        ),
        detector_calibration_state_reference=(
            config.detector_calibration_state_reference
            if isinstance(config.detector_calibration_state_reference, str) else ""
        ),
        flat_field_review_reference=(
            config.flat_field_review_reference
            if isinstance(config.flat_field_review_reference, str) else ""
        ),
        flat_field_correction_reference=(
            config.flat_field_correction_reference
            if isinstance(config.flat_field_correction_reference, str) else ""
        ),
        flat_field_correction_applied=bool(config.flat_field_correction_applied),
        operator_reference=(
            config.operator_reference if isinstance(config.operator_reference, str) else ""
        ),
        manufacturer=None,
        manufacturer_model_name=None,
        kvp=None,
        anode_target_material=None,
        filter_type=None,
        filter_materials=(),
        exposure_control_mode=None,
        detector_type=None,
        detector_configuration=None,
        offset_calibration_event_reference=(
            config.offset_calibration_event_reference
            if isinstance(config.offset_calibration_event_reference, str) else None
        ),
        offset_calibration_only_attested=bool(config.offset_calibration_only_attested),
        linearized_signal_unit=(
            config.linearized_signal_unit
            if isinstance(config.linearized_signal_unit, str) else ""
        ),
        nps_unit=_nps_unit_for_signal(config.linearized_signal_unit),
        nnps_unit="mm^2",
        spacing_source=spacing_source,
        pixel_spacing_row_mm=None if spacing is None else spacing[0],
        pixel_spacing_column_mm=None if spacing is None else spacing[1],
        analysis_roi_bounds_px=(
            config.analysis_roi_row_start_px,
            config.analysis_roi_column_start_px,
            0,
            0,
        ),
        analysis_region_width_mm=NPS_ANALYSIS_REGION_MM,
        analysis_region_height_mm=NPS_ANALYSIS_REGION_MM,
        trend_removal_method=getattr(
            config.trend_removal_method, "value", str(config.trend_removal_method)
        ),
        window_size_px=(
            config.window_size_px if _positive_int(config.window_size_px) else 0
        ),
        overlap_px=config.overlap_px if _positive_int(config.overlap_px) else 0,
        exposure_count=len(exposures),
        source_pixel_count=source_pixel_count,
        roi_count=0,
        linearized_signal_mean=None,
        air_kerma_mean_ugy=None,
        air_kerma_standard_deviation_ugy=None,
        air_kerma_max_relative_deviation_percent=None,
        air_kerma_source=None,
        air_kerma_kind=None,
        frequency_row_cycles_per_mm=(),
        frequency_column_cycles_per_mm=(),
        nps_2d=(),
        nnps_2d=None,
        frequency_horizontal_cycles_per_mm=(),
        nps_horizontal=(),
        nnps_horizontal=None,
        frequency_vertical_cycles_per_mm=(),
        nps_vertical=(),
        nnps_vertical=None,
        provenance=provenance,
        limitations=(
            "No NPS or NNPS curve is reported when the input series or analysis design is not evaluable.",
        ),
    )


def analyze_mammography_nps(
    exposures: Sequence[MammographyNPSExposure],
    config: MammographyNPSConfig,
) -> MammographyNPSResult:
    """Estimate 2D NPS and 14-line horizontal/vertical axis profiles.

    One invocation represents one exposure level. It does not combine exposure
    levels and does not calculate DQE. The implementation uses the IEC-style
    256x256 ROI / 128-pixel overlap defaults, with smaller windows allowed for
    synthetic method tests and explicitly marked for review.
    """
    records = tuple(exposures)
    blockers: list[str] = []

    required_config = (
        config.scanner_profile_id,
        config.exposure_level_reference,
        config.acquisition_setting_reference,
        config.detector_calibration_state_reference,
        config.flat_field_review_reference,
        config.flat_field_correction_reference,
        config.linearized_signal_unit,
        config.operator_reference,
    )
    if any(not isinstance(value, str) or not value.strip() for value in required_config):
        blockers.append("Every NPS study scope and evidence reference is required.")
    if not isinstance(config.flat_field_correction_applied, bool):
        blockers.append("flat_field_correction_applied must be explicitly true or false.")
    if not isinstance(config.offset_calibration_only_attested, bool):
        blockers.append("offset_calibration_only_attested must be explicitly true or false.")
    if config.offset_calibration_event_reference is not None and (
        not isinstance(config.offset_calibration_event_reference, str)
        or not config.offset_calibration_event_reference.strip()
    ):
        blockers.append("An offset calibration event reference must be non-empty when supplied.")
    if config.offset_calibration_only_attested and (
        not isinstance(config.offset_calibration_event_reference, str)
        or not config.offset_calibration_event_reference.strip()
    ):
        blockers.append("An offset-only attestation requires an offset calibration event reference.")
    if config.offset_calibration_event_reference is not None and (
        not config.offset_calibration_only_attested
    ):
        blockers.append("An offset calibration event requires explicit offset-only attestation.")
    if (
        not _finite(config.relative_kerma_tolerance_percent)
        or float(config.relative_kerma_tolerance_percent) < 0
    ):
        blockers.append("A finite, non-negative study-specific air-kerma tolerance is required.")
    if not _positive_int(config.minimum_source_pixel_count):
        blockers.append("minimum_source_pixel_count must be a positive integer.")
    if (
        not _positive_int(config.window_size_px)
        or config.window_size_px < NPS_AXIS_AVERAGING_LINES + 2
        or config.window_size_px % 2 != 0
    ):
        blockers.append("The NPS window size must be an even integer large enough for 14-line axis averaging.")
    if (
        not _positive_int(config.overlap_px)
        or _positive_int(config.window_size_px)
        and config.overlap_px != config.window_size_px // 2
    ):
        blockers.append("The NPS overlap must be exactly 50 percent of the window size.")
    if not isinstance(config.trend_removal_method, NPSTrendRemovalMethod):
        blockers.append("The trend-removal method must be explicitly selected.")
    if (
        isinstance(config.analysis_roi_row_start_px, bool)
        or not isinstance(config.analysis_roi_row_start_px, int)
        or isinstance(config.analysis_roi_column_start_px, bool)
        or not isinstance(config.analysis_roi_column_start_px, int)
        or config.analysis_roi_row_start_px < 0
        or config.analysis_roi_column_start_px < 0
    ):
        blockers.append("The reviewed 50 mm analysis ROI origin must use non-negative integer pixels.")
    if len(records) < 2:
        blockers.append("At least two independent flat-field acquisitions are required.")
    if blockers:
        return _empty_result(config, records, blockers)

    observation_ids = [item.image_artifact_reference for item in records]
    artifact_hashes = [
        item.image_artifact_sha256.casefold()
        if isinstance(item.image_artifact_sha256, str) else ""
        for item in records
    ]
    kerma_references = [item.kerma_reference for item in records]
    if any(not isinstance(value, str) or not value.strip() for value in observation_ids):
        blockers.append("Every flat-field image requires an artifact reference.")
    elif len(observation_ids) != len(set(observation_ids)):
        blockers.append("Each flat-field acquisition must have a unique artifact reference.")
    if any(not _valid_sha256(value) for value in artifact_hashes):
        blockers.append("Every flat-field image requires a valid SHA-256 digest.")
    elif len(artifact_hashes) != len(set(artifact_hashes)):
        blockers.append("Repeated image hashes are not independent NPS acquisitions.")
    if any(not isinstance(value, str) or not value.strip() for value in kerma_references):
        blockers.append("Each exposure requires a source reference for incident air kerma.")
    elif len(kerma_references) != len(set(kerma_references)):
        blockers.append("Each air-kerma result must have a unique source reference.")

    source_pixel_count = 0
    spacing_source: str | None = None
    common_spacing: tuple[float, float] | None = None
    common_shape: tuple[int, int] | None = None
    common_dtype: str | None = None
    common_pipeline: str | None = None
    common_linearization: str | None = None
    common_signature: tuple[Any, ...] | None = None
    common_kerma_source: KermaSource | None = None
    kerma_values: list[float] = []
    region_values: list[np.ndarray] = []
    provenance: list[MammographyNPSProvenance] = []

    for index, item in enumerate(records):
        pixels = np.asarray(item.pixels)
        if pixels.ndim != 2 or pixels.size == 0:
            blockers.append("Every NPS exposure requires a non-empty two-dimensional pixel matrix.")
            continue
        if (
            not np.issubdtype(pixels.dtype, np.number)
            or not np.isrealobj(pixels)
            or not np.isfinite(pixels).all()
        ):
            blockers.append("NPS pixel matrices must contain finite real-valued numbers.")
            continue
        source_pixel_count += int(pixels.size)

        metadata = item.metadata
        if metadata.modality != "MG" or metadata.sop_class_uid != DM_PROCESSING:
            blockers.append("Only the 2D Digital Mammography For Processing SOP Class is supported.")
        if not isinstance(metadata.image_type, (tuple, list)):
            blockers.append("DICOM ImageType must be an explicit sequence.")
        elif any(str(value).strip().upper() == "DERIVED" for value in metadata.image_type):
            blockers.append("Derived images are excluded from the initial NPS acquisition route.")
        if metadata.number_of_frames != 1:
            blockers.append("Multiframe mammography images are not supported.")
        if metadata.photometric_interpretation not in ("MONOCHROME1", "MONOCHROME2"):
            blockers.append("Only MONOCHROME1/2 flat-field images are supported.")
        if metadata.samples_per_pixel not in (None, 1):
            blockers.append("Only single-sample monochrome detector images are supported.")
        if metadata.rows is None or metadata.columns is None or (
            metadata.rows != pixels.shape[0] or metadata.columns != pixels.shape[1]
        ):
            blockers.append("Decoded image dimensions must match DICOM Rows and Columns.")

        if (
            not _finite(metadata.kvp)
            or float(metadata.kvp) <= 0
            or not _finite(metadata.exposure_mas)
            or float(metadata.exposure_mas) <= 0
        ):
            blockers.append("A positive DICOM kVp and mAs are required for the exposure-level record.")
        if (
            not isinstance(metadata.manufacturer, str)
            or not metadata.manufacturer.strip()
            or not isinstance(metadata.manufacturer_model_name, str)
            or not metadata.manufacturer_model_name.strip()
        ):
            blockers.append("DICOM manufacturer and model are required for the scanner scope.")
        if not isinstance(metadata.anode_target_material, str) or not metadata.anode_target_material.strip():
            blockers.append("The DICOM X-ray anode/target material is required.")
        if not (
            (isinstance(metadata.filter_type, str) and metadata.filter_type.strip())
            or metadata.filter_materials
        ):
            blockers.append("DICOM filter type or filter material is required.")
        if not isinstance(metadata.exposure_control_mode, str) or not metadata.exposure_control_mode.strip():
            blockers.append("DICOM exposure-control mode is required.")

        spacing, current_spacing_source = _spacing_for_image(
            metadata, config.allow_pixel_spacing_fallback
        )
        if spacing is None:
            blockers.append("Positive detector-plane ImagerPixelSpacing is required.")
            continue
        if common_spacing is None:
            common_spacing = spacing
            spacing_source = current_spacing_source
        elif spacing != common_spacing:
            blockers.append("Pixel spacing must be identical across all NPS exposures.")
        if current_spacing_source != spacing_source:
            blockers.append("All NPS exposures must use the same pixel-spacing source.")

        if pixels.shape[0] * spacing[0] < NPS_MINIMUM_FIELD_EXTENT_MM or (
            pixels.shape[1] * spacing[1] < NPS_MINIMUM_FIELD_EXTENT_MM
        ):
            blockers.append("Every source flat-field image must cover at least 100 mm x 100 mm.")

        if not item.linearized_pixels or (
            not isinstance(item.linearization_reference, str)
            or not item.linearization_reference.strip()
        ):
            blockers.append("Externally linearized pixels and a documented inverse-response reference are required.")
        if not isinstance(item.image_pipeline_id, str) or not item.image_pipeline_id.strip():
            blockers.append("Every exposure requires an image-processing pipeline reference.")
        if not isinstance(item.exposure_setting_reference, str) or (
            item.exposure_setting_reference != config.acquisition_setting_reference
        ):
            blockers.append("Every exposure must match the fixed acquisition-setting reference.")
        if not isinstance(item.environment_reference, str) or not item.environment_reference.strip():
            blockers.append("Every exposure requires an environmental-condition reference.")
        if not isinstance(item.kerma_source, KermaSource):
            blockers.append("Every exposure requires an explicit air-kerma source.")
        elif common_kerma_source is None:
            common_kerma_source = item.kerma_source
        elif item.kerma_source is not common_kerma_source:
            blockers.append("All images in one NPS exposure level must use the same air-kerma source.")
        if item.kerma_kind is not KermaKind.INCIDENT_AIR_KERMA:
            blockers.append("This NPS profile requires incident air kerma, not ESAK.")
        if not _finite(item.air_kerma_ugy) or float(item.air_kerma_ugy) <= 0:
            blockers.append("Incident air kerma must be positive and finite.")
        else:
            kerma_values.append(float(item.air_kerma_ugy))

        if item.image_pipeline_id and common_pipeline is None:
            common_pipeline = item.image_pipeline_id
        elif item.image_pipeline_id != common_pipeline:
            blockers.append("All NPS exposures must use the same image-processing pipeline.")
        if item.linearization_reference and common_linearization is None:
            common_linearization = item.linearization_reference
        elif item.linearization_reference != common_linearization:
            blockers.append("All NPS exposures must use the same detector linearization method.")

        signature = (
            metadata.kvp,
            metadata.exposure_mas,
            metadata.anode_target_material,
            metadata.filter_materials,
            metadata.filter_type,
            metadata.exposure_control_mode,
            metadata.manufacturer,
            metadata.manufacturer_model_name,
            metadata.detector_type,
            metadata.detector_configuration,
        )
        if common_signature is None:
            common_signature = signature
        elif signature != common_signature:
            blockers.append("kVp, mAs, target/filter and scanner/detector acquisition metadata must match across exposures.")

        if common_shape is None:
            common_shape = pixels.shape
            common_dtype = pixels.dtype.str
        elif pixels.shape != common_shape:
            blockers.append("All NPS exposure images must have identical matrix dimensions.")
        elif pixels.dtype.str != common_dtype:
            blockers.append("All NPS exposure images must use the same pixel dtype.")

        if isinstance(spacing, tuple) and pixels.ndim == 2:
            region_height = int(round(NPS_ANALYSIS_REGION_MM / spacing[0]))
            region_width = int(round(NPS_ANALYSIS_REGION_MM / spacing[1]))
            row_start = config.analysis_roi_row_start_px
            column_start = config.analysis_roi_column_start_px
            if (
                abs(region_height * spacing[0] - NPS_ANALYSIS_REGION_MM) > spacing[0] / 2.0
                or abs(region_width * spacing[1] - NPS_ANALYSIS_REGION_MM) > spacing[1] / 2.0
            ):
                blockers.append("The selected detector sampling cannot represent a 50 mm x 50 mm analysis area within half-pixel tolerance.")
            elif row_start + region_height > pixels.shape[0] or (
                column_start + region_width > pixels.shape[1]
            ):
                blockers.append("The reviewed 50 mm analysis ROI must lie inside every flat-field image.")
            elif region_height <= config.window_size_px or region_width <= config.window_size_px:
                blockers.append("The 50 mm analysis ROI must contain multiple configured NPS sub-ROIs.")
            else:
                region = np.asarray(
                    pixels[
                        row_start:row_start + region_height,
                        column_start:column_start + region_width,
                    ],
                    dtype=np.float64,
                )
                region_values.append(region)
        provenance.append(MammographyNPSProvenance(
            exposure_index=index,
            image_artifact_reference=(
                item.image_artifact_reference
                if isinstance(item.image_artifact_reference, str) else ""
            ),
            image_artifact_sha256=(
                item.image_artifact_sha256
                if isinstance(item.image_artifact_sha256, str) else ""
            ),
            image_pipeline_id=(
                item.image_pipeline_id if isinstance(item.image_pipeline_id, str) else ""
            ),
            linearization_reference=(
                item.linearization_reference
                if isinstance(item.linearization_reference, str) else ""
            ),
            exposure_setting_reference=(
                item.exposure_setting_reference
                if isinstance(item.exposure_setting_reference, str) else ""
            ),
            air_kerma_ugy=(
                float(item.air_kerma_ugy) if _finite(item.air_kerma_ugy) else None
            ),
            kerma_source=(
                item.kerma_source.value if isinstance(item.kerma_source, KermaSource) else ""
            ),
            kerma_kind=(
                item.kerma_kind.value if isinstance(item.kerma_kind, KermaKind) else ""
            ),
            kerma_reference=(
                item.kerma_reference if isinstance(item.kerma_reference, str) else ""
            ),
            environment_reference=(
                item.environment_reference
                if isinstance(item.environment_reference, str) else ""
            ),
        ))

    if len(kerma_values) == len(records):
        kerma_mean = float(np.mean(kerma_values))
        kerma_sd = float(np.std(kerma_values, ddof=1)) if len(kerma_values) > 1 else 0.0
        max_deviation = max(
            abs(value - kerma_mean) / kerma_mean * 100.0 for value in kerma_values
        )
        if max_deviation > config.relative_kerma_tolerance_percent:
            blockers.append("Incident air-kerma values exceed the study-declared same-exposure tolerance.")
    else:
        kerma_mean = None
        kerma_sd = None
        max_deviation = None

    if blockers:
        return _empty_result(
            config, records, blockers, spacing_source, common_spacing, source_pixel_count
        )
    assert common_spacing is not None
    assert len(region_values) == len(records)
    assert kerma_mean is not None and kerma_sd is not None and max_deviation is not None

    row_spacing, column_spacing = common_spacing
    region_height = region_values[0].shape[0]
    region_width = region_values[0].shape[1]
    signal_means = [float(np.mean(region)) for region in region_values]
    signal_mean = float(np.mean(signal_means))

    row_starts = list(range(
        0,
        region_height - config.window_size_px + 1,
        config.window_size_px - config.overlap_px,
    ))
    column_starts = list(range(
        0,
        region_width - config.window_size_px + 1,
        config.window_size_px - config.overlap_px,
    ))
    roi_count_per_exposure = len(row_starts) * len(column_starts)
    roi_count = roi_count_per_exposure * len(records)
    if roi_count < 2:
        return _empty_result(
            config, records,
            ("At least two overlapping NPS sub-ROIs are required across the flat-field series.",),
            spacing_source, common_spacing, source_pixel_count,
        )

    periodogram_sum = np.zeros(
        (config.window_size_px, config.window_size_px), dtype=np.float64
    )
    for region in region_values:
        if config.trend_removal_method is NPSTrendRemovalMethod.QUADRATIC_2D:
            analysis_values = _quadratic_detrend(region)
        else:
            analysis_values = region
        for row in row_starts:
            for column in column_starts:
                patch = analysis_values[
                    row:row + config.window_size_px,
                    column:column + config.window_size_px,
                ]
                transform = np.fft.fft2(patch)
                with np.errstate(over="ignore", invalid="ignore"):
                    periodogram_sum += np.square(np.abs(transform))

    nps = (
        np.fft.fftshift(periodogram_sum)
        * (row_spacing * column_spacing)
        / (roi_count * config.window_size_px * config.window_size_px)
    )
    if not np.isfinite(nps).all():
        return _empty_result(
            config, records,
            ("NPS periodogram accumulation exceeded the finite numeric range.",),
            spacing_source, common_spacing, source_pixel_count,
        )
    row_frequencies = np.fft.fftshift(
        np.fft.fftfreq(config.window_size_px, d=row_spacing)
    )
    column_frequencies = np.fft.fftshift(
        np.fft.fftfreq(config.window_size_px, d=column_spacing)
    )
    center = config.window_size_px // 2
    axis_offsets = np.concatenate((
        np.arange(center - 7, center, dtype=np.int64),
        np.arange(center + 1, center + 8, dtype=np.int64),
    ))
    nps_horizontal_all = np.mean(nps[axis_offsets, :], axis=0)
    nps_vertical_all = np.mean(nps[:, axis_offsets], axis=1)
    nps_horizontal = nps_horizontal_all[center:]
    nps_vertical = nps_vertical_all[center:]
    frequency_horizontal = column_frequencies[center:]
    frequency_vertical = row_frequencies[center:]

    nnps: np.ndarray | None = None
    nnps_horizontal: np.ndarray | None = None
    nnps_vertical: np.ndarray | None = None
    extra_checks: list[QCCheck] = []
    signal_scale = max(
        float(np.std(np.concatenate([region.ravel() for region in region_values]))),
        np.finfo(float).tiny,
    )
    mean_signal_numerical_floor = max(
        np.finfo(float).eps,
        signal_scale * math.sqrt(np.finfo(float).eps),
    )
    if _finite(signal_mean) and signal_mean > mean_signal_numerical_floor:
        # Divide in two steps to avoid overflowing mean_signal**2 when the
        # externally linearized signal uses a large finite physical scale.
        nnps = (nps / signal_mean) / signal_mean
        nnps_horizontal = (nps_horizontal / signal_mean) / signal_mean
        nnps_vertical = (nps_vertical / signal_mean) / signal_mean
        if not (
            np.isfinite(nnps).all()
            and np.isfinite(nnps_horizontal).all()
            and np.isfinite(nnps_vertical).all()
        ):
            return _empty_result(
                config, records,
                ("NNPS normalization exceeded the finite numeric range.",),
                spacing_source, common_spacing, source_pixel_count,
            )
    else:
        extra_checks.append(QCCheck(
            "nnps_normalization",
            QCStatus.REVIEW_REQUIRED,
            "NNPS was omitted because the mean linearized signal is zero or non-positive.",
            {"linearized_signal_mean": signal_mean},
        ))

    checks = [
        QCCheck(
            "flat_field_acquisition_scope",
            QCStatus.PASS,
            "Images share one declared For Processing detector exposure level and fixed correction/linearization pipeline.",
            {
                "exposure_count": len(records),
                "exposure_level_reference": config.exposure_level_reference,
                "acquisition_setting_reference": config.acquisition_setting_reference,
                "flat_field_correction_applied": config.flat_field_correction_applied,
                "detector_calibration_state_reference": config.detector_calibration_state_reference,
            },
        ),
        QCCheck(
            "air_kerma_level_consistency",
            QCStatus.PASS,
            "All images are within the study-declared incident air-kerma tolerance for one exposure level.",
            {
                "mean_air_kerma_ugy": kerma_mean,
                "sample_sd_air_kerma_ugy": kerma_sd,
                "maximum_relative_deviation_percent": max_deviation,
                "study_tolerance_percent": config.relative_kerma_tolerance_percent,
                "source": records[0].kerma_source.value,
                "kind": records[0].kerma_kind.value,
            },
        ),
        QCCheck(
            "nps_roi_ensemble",
            QCStatus.REVIEW_REQUIRED if (
                config.window_size_px != NPS_REFERENCE_WINDOW_SIZE_PX
                or config.overlap_px != NPS_REFERENCE_OVERLAP_PX
            ) else QCStatus.PASS,
            "The 2D NPS is averaged over the declared overlapping sub-ROI ensemble.",
            {
                "roi_count": roi_count,
                "window_size_px": config.window_size_px,
                "overlap_px": config.overlap_px,
                "reference_window_size_px": NPS_REFERENCE_WINDOW_SIZE_PX,
                "reference_overlap_px": NPS_REFERENCE_OVERLAP_PX,
            },
        ),
        QCCheck(
            "source_pixel_sampling",
            QCStatus.REVIEW_REQUIRED if (
                source_pixel_count < config.minimum_source_pixel_count
            ) else QCStatus.PASS,
            "Source-image sampling is below the declared reference minimum."
            if source_pixel_count < config.minimum_source_pixel_count
            else "Source-image pixel count meets the study-declared sampling reference.",
            {
                "source_pixel_count": source_pixel_count,
                "minimum_source_pixel_count": config.minimum_source_pixel_count,
                "reference_minimum_from_published_implementation": (
                    NPS_REFERENCE_MINIMUM_SOURCE_PIXELS
                ),
            },
        ),
        QCCheck(
            "trend_removal",
            QCStatus.REVIEW_REQUIRED if (
                config.trend_removal_method is NPSTrendRemovalMethod.NONE
            ) else QCStatus.PASS,
            "A second-order polynomial surface was fitted over the complete 50 mm region before sub-ROI extraction."
            if config.trend_removal_method is NPSTrendRemovalMethod.QUADRATIC_2D
            else "No spatial trend was removed; inspect field non-uniformity and low-frequency leakage.",
            {"method": config.trend_removal_method.value},
        ),
        QCCheck(
            "physicist_interpretation",
            QCStatus.REVIEW_REQUIRED,
            "NPS/NNPS curves are continuous measurements for one exposure level; compare against a documented equipment baseline under medical-physicist review. No equipment acceptance or DQE is inferred.",
            {"dqe_calculated": False},
        ),
    ]
    checks.extend(extra_checks)

    if spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK":
        checks.append(QCCheck(
            "pixel_spacing_fallback",
            QCStatus.REVIEW_REQUIRED,
            "PixelSpacing fallback was used instead of detector-plane ImagerPixelSpacing.",
            {},
        ))
    if (
        config.trend_removal_method is NPSTrendRemovalMethod.NONE
        or config.window_size_px != NPS_REFERENCE_WINDOW_SIZE_PX
    ):
        checks.append(QCCheck(
            "method_profile_deviation",
            QCStatus.REVIEW_REQUIRED,
            "The analysis differs from the reference NPS window/trend-removal profile.",
            {},
        ))

    def as_matrix(values: np.ndarray) -> tuple[tuple[float, ...], ...]:
        return tuple(tuple(float(value) for value in row) for row in values)

    def as_vector(values: np.ndarray) -> tuple[float, ...]:
        return tuple(float(value) for value in values)

    return MammographyNPSResult(
        method_id=MAMMOGRAPHY_NPS_METHOD_ID,
        method_version=MAMMOGRAPHY_NPS_METHOD_VERSION,
        standard_reference=IEC_NPS_SOURCE_REFERENCE,
        state=NPSAnalysisState.MEASURED,
        qc_report=build_qc_report("mammography_nps", checks),
        scanner_profile_id=config.scanner_profile_id,
        exposure_level_reference=config.exposure_level_reference,
        acquisition_setting_reference=config.acquisition_setting_reference,
        detector_calibration_state_reference=config.detector_calibration_state_reference,
        flat_field_review_reference=config.flat_field_review_reference,
        flat_field_correction_reference=config.flat_field_correction_reference,
        flat_field_correction_applied=config.flat_field_correction_applied,
        operator_reference=config.operator_reference,
        manufacturer=records[0].metadata.manufacturer,
        manufacturer_model_name=records[0].metadata.manufacturer_model_name,
        kvp=float(records[0].metadata.kvp),
        anode_target_material=records[0].metadata.anode_target_material,
        filter_type=records[0].metadata.filter_type,
        filter_materials=(
            tuple(records[0].metadata.filter_materials)
            if isinstance(records[0].metadata.filter_materials, (tuple, list))
            else ()
        ),
        exposure_control_mode=records[0].metadata.exposure_control_mode,
        detector_type=records[0].metadata.detector_type,
        detector_configuration=records[0].metadata.detector_configuration,
        offset_calibration_event_reference=config.offset_calibration_event_reference,
        offset_calibration_only_attested=config.offset_calibration_only_attested,
        linearized_signal_unit=config.linearized_signal_unit,
        nps_unit=_nps_unit_for_signal(config.linearized_signal_unit),
        nnps_unit="mm^2",
        spacing_source=spacing_source,
        pixel_spacing_row_mm=row_spacing,
        pixel_spacing_column_mm=column_spacing,
        analysis_roi_bounds_px=(
            config.analysis_roi_row_start_px,
            config.analysis_roi_column_start_px,
            region_height,
            region_width,
        ),
        analysis_region_width_mm=region_width * column_spacing,
        analysis_region_height_mm=region_height * row_spacing,
        trend_removal_method=config.trend_removal_method.value,
        window_size_px=config.window_size_px,
        overlap_px=config.overlap_px,
        exposure_count=len(records),
        source_pixel_count=source_pixel_count,
        roi_count=roi_count,
        linearized_signal_mean=signal_mean,
        air_kerma_mean_ugy=kerma_mean,
        air_kerma_standard_deviation_ugy=kerma_sd,
        air_kerma_max_relative_deviation_percent=max_deviation,
        air_kerma_source=records[0].kerma_source.value,
        air_kerma_kind=records[0].kerma_kind.value,
        frequency_row_cycles_per_mm=as_vector(row_frequencies),
        frequency_column_cycles_per_mm=as_vector(column_frequencies),
        nps_2d=as_matrix(nps),
        nnps_2d=None if nnps is None else as_matrix(nnps),
        frequency_horizontal_cycles_per_mm=as_vector(frequency_horizontal),
        nps_horizontal=as_vector(nps_horizontal),
        nnps_horizontal=(
            None if nnps_horizontal is None else as_vector(nnps_horizontal)
        ),
        frequency_vertical_cycles_per_mm=as_vector(frequency_vertical),
        nps_vertical=as_vector(nps_vertical),
        nnps_vertical=None if nnps_vertical is None else as_vector(nnps_vertical),
        provenance=tuple(provenance),
        limitations=(
            "One analysis contains one detector exposure level; a complete multi-level exposure characterization requires separate acquisitions and an orchestration layer.",
            "The source-image minimum of four million pixels is an engineering sampling reference reported by a published IEC-oriented implementation; it is not a device acceptance threshold.",
            "The implementation uses a 50 mm x 50 mm analysis region and overlapping 256 x 256 sub-ROIs with 128-pixel overlap by default. Smaller windows are permitted for synthetic tests and trigger review.",
            "A second-order polynomial is fitted to the entire selected analysis region, then subtracted before sub-ROI extraction; other detrending or windowing approaches are not mixed silently.",
            "The 2D NPS uses the periodogram scaling Δx·Δy/(M·N²) for unnormalized 2D FFTs. The one-dimensional horizontal/vertical profiles average 14 bins adjacent to each axis while excluding the central axis.",
            "NNPS is NPS divided by the square of the mean linearized signal in the 50 mm analysis region. It is omitted if that mean is zero or non-positive.",
            "The result preserves the selected signal units; it does not assume that the linearized signal is air kerma or photon fluence.",
            "Incident air kerma source and references are retained and checked for one declared exposure level; no dosimeter calibration is performed.",
            "The code does not calculate DQE, NEQ, photon fluence, MTF, uncertainty budgets, clinical detectability or an automatic equipment PASS/FAIL.",
            "The images, geometry, detector correction and linearization are externally attested; synthetic fixtures do not establish physical detector validation or IEC conformity.",
        ),
    )
