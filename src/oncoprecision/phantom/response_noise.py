"""IAEA HHS No. 47 §4.2.9 response-function and noise evaluation.

This module analyzes a manually acquired 8–10 exposure 45 mm PMMA series.
It preserves source pixel arrays and requires explicit CR normalization and
manufacturer response-curve documentation. It reports fits, not acceptance.
"""
from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


IAEA_RESPONSE_NOISE_PROTOCOL_ID = "IAEA-HHS-47-4.2.9"
IAEA_RESPONSE_NOISE_PROTOCOL_VERSION = "2023"
DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"
DM_PROCESSING = "1.2.840.10008.5.1.4.1.1.1.2.1"
CR_IMAGE_STORAGE = "1.2.840.10008.5.1.4.1.1.1"


class ImagingSystemType(StrEnum):
    DIGITAL_RADIOGRAPHY = "DR"
    COMPUTED_RADIOGRAPHY = "CR"


class ExposureQuantity(StrEnum):
    INCIDENT_AIR_KERMA = "INCIDENT_AIR_KERMA"
    MAS = "MAS"


class ResponseTransform(StrEnum):
    LINEAR = "LINEAR"
    NATURAL_LOG = "NATURAL_LOG"


class KermaSource(StrEnum):
    CALIBRATED_DOSIMETER = "CALIBRATED_DOSIMETER"
    CONSOLE_FEEDBACK = "CONSOLE_FEEDBACK"
    TRACEABLE_CALCULATION = "TRACEABLE_CALCULATION"


class KermaKind(StrEnum):
    INCIDENT_AIR_KERMA = "INCIDENT_AIR_KERMA"
    ESAK = "ESAK"


class ResponseNoiseState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


@dataclass(frozen=True)
class ResponseNoiseExposure:
    """One exposure and its decoded, unmodified pixel matrix.

    air_kerma_ugy is recorded in microgray. For an ESAK measurement, kerma_kind
    preserves that distinction; the software does not relabel it as incident
    air kerma.
    """

    pixels: np.ndarray
    metadata: ImageMetadata
    mas: float
    air_kerma_ugy: float
    kerma_source: KermaSource
    kerma_kind: KermaKind
    kerma_reference: str
    exposure_setting_reference: str
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    exposure_index: float | None = None
    cr_plate_reference: str | None = None
    cr_reading_mode: str | None = None


@dataclass(frozen=True)
class ResponseNoiseAnalysisConfig:
    scanner_profile_id: str
    system_type: ImagingSystemType
    phantom_internal_id: str
    pmma_nominal_thickness_mm: float
    manual_exposure_mode_confirmed: bool
    aec_reference_setup_confirmed: bool
    compression_setup_reviewed: bool
    anode_target_material: str
    filter_materials: tuple[str, ...]
    kvp: float
    roi_row_start_px: int
    roi_column_start_px: int
    roi_height_px: int
    roi_width_px: int
    roi_distance_from_chest_wall_mm: float = 60.0
    roi_area_reviewed_as_approximately_1cm2: bool = False
    roi_location_reviewed: bool = False
    allow_pixel_spacing_fallback: bool = False
    noise_exposure_quantity: ExposureQuantity = ExposureQuantity.INCIDENT_AIR_KERMA
    cr_response_quantity: ExposureQuantity | None = None
    cr_response_transform: ResponseTransform | None = None
    cr_manufacturer_reference: str | None = None
    cr_pixel_normalization_applied: bool = False
    cr_normalization_reference: str | None = None


@dataclass(frozen=True)
class ResponseNoiseExposureResult:
    exposure_index: int
    mas: float
    air_kerma_ugy: float
    kerma_kind: str
    kerma_source: str
    kerma_reference: str
    exposure_setting_reference: str
    image_artifact_reference: str
    image_artifact_sha256: str
    exposure_index_value: float | None
    roi_mean_pixel_value: float
    roi_standard_deviation: float
    roi_variance: float
    roi_pixel_count: int
    response_x: float
    noise_x: float
    response_equation9_index: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LinearFit:
    intercept: float
    slope: float
    r_squared: float | None
    sample_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResponseNoiseAnalysisResult:
    protocol_id: str
    protocol_version: str
    state: ResponseNoiseState
    qc_report: QCReport
    system_type: str
    scanner_profile_id: str
    phantom_internal_id: str
    image_pipeline_id: str | None
    exposure_count: int
    roi_rectangle_px: tuple[int, int, int, int]
    roi_area_mm2: float | None
    roi_spacing_source: str | None
    roi_distance_from_chest_wall_mm: float
    response_quantity: str | None
    response_transform: str | None
    response_x_unit: str | None
    response_fit: LinearFit | None
    response_equation9_indices: tuple[float | None, ...]
    response_index_cv_percent: float | None
    noise_quantity: str
    noise_x_transform: str
    noise_x_unit: str
    noise_variance_fit: LinearFit | None
    exposures: tuple[ResponseNoiseExposureResult, ...]
    limitations: tuple[str, ...]

    def to_qa_measurements(self) -> tuple[Any, ...]:
        """Convert continuous model outputs into Equipment QA measurement records."""
        from oncoprecision.qa.equipment import QAMeasurement

        measurements = []
        if self.response_fit is not None:
            if self.response_fit.r_squared is not None:
                measurements.append(QAMeasurement(
                    metric_name="response_function_r_squared",
                    value=float(self.response_fit.r_squared),
                    unit="dimensionless",
                    method_reference="IAEA HHS No. 47 §4.2.9.4(a), Eq. (8); least-squares fit",
                ))
            measurements.append(QAMeasurement(
                metric_name="response_function_slope",
                value=float(self.response_fit.slope),
                unit=f"pixel_value_per_{self.response_x_unit}",
                method_reference="IAEA HHS No. 47 §4.2.9.4(a), Eq. (8); least-squares fit",
            ))
        if self.response_index_cv_percent is not None:
            measurements.append(QAMeasurement(
                metric_name="response_function_index_cv",
                value=float(self.response_index_cv_percent),
                unit="%",
                method_reference=(
                    "Engineering summary: coefficient of variation across per-exposure "
                    "Eq. (9) response indices; not an independently authorized tolerance"
                ),
            ))
        if self.noise_variance_fit is not None:
            base_noise_unit = (
                "uGy"
                if self.noise_quantity == ExposureQuantity.INCIDENT_AIR_KERMA.value
                else "mAs"
            )
            noise_slope_unit = (
                f"pixel_value_squared_times_{base_noise_unit}"
                if self.noise_x_transform == "RECIPROCAL"
                else f"pixel_value_squared_per_{base_noise_unit}"
            )
            if self.noise_variance_fit.r_squared is not None:
                measurements.append(QAMeasurement(
                    metric_name="noise_variance_fit_r_squared",
                    value=float(self.noise_variance_fit.r_squared),
                    unit="dimensionless",
                    method_reference="IAEA HHS No. 47 §4.2.9.4(b), Eq. (10); least-squares fit",
                ))
            measurements.append(QAMeasurement(
                metric_name="noise_variance_fit_slope",
                value=float(self.noise_variance_fit.slope),
                unit=noise_slope_unit,
                method_reference="IAEA HHS No. 47 §4.2.9.4(b), Eq. (10); least-squares fit",
            ))
        return tuple(measurements)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_id": self.protocol_id,
            "protocol_version": self.protocol_version,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "system_type": self.system_type,
            "scanner_profile_id": self.scanner_profile_id,
            "phantom_internal_id": self.phantom_internal_id,
            "image_pipeline_id": self.image_pipeline_id,
            "exposure_count": self.exposure_count,
            "roi_rectangle_px": list(self.roi_rectangle_px),
            "roi_area_mm2": self.roi_area_mm2,
            "roi_spacing_source": self.roi_spacing_source,
            "roi_distance_from_chest_wall_mm": self.roi_distance_from_chest_wall_mm,
            "response_quantity": self.response_quantity,
            "response_transform": self.response_transform,
            "response_x_unit": self.response_x_unit,
            "response_fit": None if self.response_fit is None else self.response_fit.to_dict(),
            "response_equation9_indices": list(self.response_equation9_indices),
            "response_index_cv_percent": self.response_index_cv_percent,
            "noise_quantity": self.noise_quantity,
            "noise_x_transform": self.noise_x_transform,
            "noise_x_unit": self.noise_x_unit,
            "noise_variance_fit": None if self.noise_variance_fit is None else self.noise_variance_fit.to_dict(),
            "exposures": [item.to_dict() for item in self.exposures],
            "interpretation": "CONTINUOUS_MEASUREMENTS_ONLY_NO_AUTOMATIC_ACCEPTANCE",
            "limitations": list(self.limitations),
        }


def _empty_result(
    config: ResponseNoiseAnalysisConfig,
    checks: list[QCCheck],
    *,
    spacing_source: str | None = None,
    roi_area_mm2: float | None = None,
    image_pipeline_id: str | None = None,
    exposures: tuple[ResponseNoiseExposureResult, ...] = (),
) -> ResponseNoiseAnalysisResult:
    return ResponseNoiseAnalysisResult(
        protocol_id=IAEA_RESPONSE_NOISE_PROTOCOL_ID,
        protocol_version=IAEA_RESPONSE_NOISE_PROTOCOL_VERSION,
        state=ResponseNoiseState.NOT_EVALUABLE,
        qc_report=build_qc_report("phantom_response_noise", checks),
        system_type=config.system_type.value,
        scanner_profile_id=config.scanner_profile_id,
        phantom_internal_id=config.phantom_internal_id,
        image_pipeline_id=image_pipeline_id,
        exposure_count=len(exposures),
        roi_rectangle_px=(
            config.roi_row_start_px, config.roi_column_start_px,
            config.roi_height_px, config.roi_width_px,
        ),
        roi_area_mm2=roi_area_mm2,
        roi_spacing_source=spacing_source,
        roi_distance_from_chest_wall_mm=config.roi_distance_from_chest_wall_mm,
        response_quantity=None,
        response_transform=None,
        response_x_unit=None,
        response_fit=None,
        response_equation9_indices=(),
        response_index_cv_percent=None,
        noise_quantity=config.noise_exposure_quantity.value,
        noise_x_transform="NOT_COMPUTED",
        noise_x_unit="NOT_COMPUTED",
        noise_variance_fit=None,
        exposures=exposures,
        limitations=(
            "At least eight valid exposures and an explicitly reviewed ROI/procedure are required.",
            "No tolerance, baseline, clinical adequacy or equipment acceptance is inferred.",
        ),
    )


def _positive_finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float, np.number))
        and not isinstance(value, (bool, np.bool_))
        and math.isfinite(float(value))
        and float(value) > 0
    )


def _linear_fit(x_values: Sequence[float], y_values: Sequence[float]) -> LinearFit:
    x = np.asarray(x_values, dtype=np.float64)
    y = np.asarray(y_values, dtype=np.float64)
    if x.size < 3 or y.size != x.size or np.unique(x).size < 3:
        raise ValueError("At least three distinct x values are required for linear fitting.")
    design = np.column_stack((np.ones(x.size, dtype=np.float64), x))
    intercept, slope = np.linalg.lstsq(design, y, rcond=None)[0]
    fitted = intercept + slope * x
    residual_sum = float(np.sum((y - fitted) ** 2))
    total_sum = float(np.sum((y - float(y.mean())) ** 2))
    r_squared = None if total_sum <= np.finfo(np.float64).eps else 1.0 - residual_sum / total_sum
    return LinearFit(
        intercept=float(intercept),
        slope=float(slope),
        r_squared=None if r_squared is None else float(r_squared),
        sample_count=int(x.size),
    )


def _response_x(
    exposure: ResponseNoiseExposure,
    config: ResponseNoiseAnalysisConfig,
) -> tuple[float, str]:
    if config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY:
        return float(exposure.air_kerma_ugy), "uGy"
    quantity = config.cr_response_quantity
    transform = config.cr_response_transform
    raw_value = (
        exposure.air_kerma_ugy
        if quantity is ExposureQuantity.INCIDENT_AIR_KERMA
        else exposure.mas
    )
    transformed = float(raw_value) if transform is ResponseTransform.LINEAR else math.log(float(raw_value))
    unit = (
        "uGy"
        if quantity is ExposureQuantity.INCIDENT_AIR_KERMA
        else "mAs"
    )
    return transformed, unit if transform is ResponseTransform.LINEAR else f"ln_{unit}"


def _noise_x(
    exposure: ResponseNoiseExposure,
    config: ResponseNoiseAnalysisConfig,
) -> tuple[float, str, str]:
    raw_value = (
        exposure.air_kerma_ugy
        if config.noise_exposure_quantity is ExposureQuantity.INCIDENT_AIR_KERMA
        else exposure.mas
    )
    unit = "uGy" if config.noise_exposure_quantity is ExposureQuantity.INCIDENT_AIR_KERMA else "mAs"
    if config.system_type is ImagingSystemType.COMPUTED_RADIOGRAPHY:
        return 1.0 / float(raw_value), f"1/{unit}", "RECIPROCAL"
    return float(raw_value), unit, "DIRECT"


def analyze_iaea_response_noise(
    exposures: Sequence[ResponseNoiseExposure],
    config: ResponseNoiseAnalysisConfig,
) -> ResponseNoiseAnalysisResult:
    """Analyze IAEA §4.2.9 response and noise from an 8–10 exposure PMMA series.

    The ROI is fixed in pixel coordinates across exposures. Its placement 60 mm
    from the chest-wall edge and approximate 1 cm² area are operator-reviewed
    inputs. For CR, normalized pixels must be supplied by a manufacturer-documented
    external processing step; this method never transforms source pixels.
    """
    checks: list[QCCheck] = []
    fatal: list[str] = []
    review: list[str] = []

    if not config.scanner_profile_id.strip() or not config.phantom_internal_id.strip():
        fatal.append("Scanner profile and phantom internal references are required.")
    if not math.isclose(config.pmma_nominal_thickness_mm, 45.0, rel_tol=0.0, abs_tol=1e-6):
        fatal.append("IAEA HHS No. 47 §4.2.9 requires 45 mm PMMA.")
    if not config.manual_exposure_mode_confirmed:
        fatal.append("Manual exposure mode must be confirmed.")
    if not config.aec_reference_setup_confirmed:
        fatal.append("Anode/filter/kVp must be selected to match the AEC reference configuration.")
    if not config.compression_setup_reviewed:
        fatal.append("PMMA compression geometry must be reviewed.")
    if not config.anode_target_material.strip() or not config.filter_materials:
        fatal.append("Anode target and filter materials are required.")
    if not _positive_finite(config.kvp):
        fatal.append("A positive finite kVp is required.")
    if (
        config.roi_row_start_px < 0 or config.roi_column_start_px < 0
        or config.roi_height_px < 1 or config.roi_width_px < 1
    ):
        fatal.append("ROI coordinates and dimensions must be non-negative and non-zero.")
    if not math.isclose(config.roi_distance_from_chest_wall_mm, 60.0, rel_tol=0.0, abs_tol=0.5):
        fatal.append("The ROI centre must be placed 60 mm from the chest-wall edge.")
    if not config.roi_location_reviewed:
        fatal.append("The approximately central ROI location must be reviewed.")
    if not config.roi_area_reviewed_as_approximately_1cm2:
        fatal.append("The approximately 1 cm² ROI area must be reviewed.")
    if config.system_type is ImagingSystemType.COMPUTED_RADIOGRAPHY:
        if config.cr_response_quantity is None or config.cr_response_transform is None:
            fatal.append("CR response quantity and linear/log transform require manufacturer documentation.")
        if not config.cr_manufacturer_reference or not config.cr_manufacturer_reference.strip():
            fatal.append("CR manufacturer response-curve reference is required.")
        if not config.cr_pixel_normalization_applied or not config.cr_normalization_reference:
            fatal.append("CR pixel normalization and its manufacturer reference must be explicit.")
    elif config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY:
        if config.cr_response_quantity is not None or config.cr_response_transform is not None:
            fatal.append("CR response transforms cannot be applied to the DR response model.")
    if len(exposures) < 8 or len(exposures) > 10:
        fatal.append("The IAEA procedure requires a total of eight to ten exposures.")
    if fatal:
        checks.append(QCCheck(
            "protocol_setup",
            QCStatus.ABSTAIN,
            "The exposure series does not satisfy the required test context.",
            {"errors": tuple(fatal)},
        ))
        return _empty_result(config, checks)

    matrices: list[np.ndarray] = []
    spacing_values: list[tuple[float, float]] = []
    spacing_source: str | None = None
    image_pipeline_ids = {item.image_pipeline_id for item in exposures}
    if len(image_pipeline_ids) != 1 or not next(iter(image_pipeline_ids)).strip():
        fatal.append("The same image-processing pipeline/reading mode must be used for every exposure.")

    expected_modality = "MG" if config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY else "CR"
    expected_sops = (
        {DM_PRESENTATION, DM_PROCESSING}
        if config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY
        else {CR_IMAGE_STORAGE}
    )
    expected_photometric: set[str] = set()
    expected_shapes: set[tuple[int, ...]] = set()
    expected_dtypes: set[str] = set()
    manufacturers = set()
    models = set()
    kvp_values = []
    anodes = set()
    filters = set()
    exposures_mas = []
    exposures_kerma = []
    roi_statistics: list[tuple[float, float, int]] = []
    common_spacing: tuple[float, float] | None = None

    for index, exposure in enumerate(exposures):
        array = np.asarray(exposure.pixels)
        metadata = exposure.metadata
        if array.ndim != 2 or array.size == 0:
            fatal.append(f"Exposure {index + 1}: a non-empty 2D pixel matrix is required.")
            break
        if not np.issubdtype(array.dtype, np.number) or not np.isfinite(array).all():
            fatal.append(f"Exposure {index + 1}: pixel values must be finite numeric values.")
            break
        if metadata.modality != expected_modality or metadata.sop_class_uid not in expected_sops:
            fatal.append(f"Exposure {index + 1}: modality/SOP Class is outside the selected system type.")
            break
        if metadata.number_of_frames != 1:
            fatal.append(f"Exposure {index + 1}: multiframe objects are not supported.")
            break
        if metadata.photometric_interpretation not in ("MONOCHROME1", "MONOCHROME2"):
            fatal.append(f"Exposure {index + 1}: only MONOCHROME1/2 pixel data are supported.")
            break
        if metadata.rows is not None and metadata.rows != array.shape[0]:
            fatal.append(f"Exposure {index + 1}: decoded rows do not match DICOM Rows.")
            break
        if metadata.columns is not None and metadata.columns != array.shape[1]:
            fatal.append(f"Exposure {index + 1}: decoded columns do not match DICOM Columns.")
            break
        if not _positive_finite(exposure.mas) or not _positive_finite(exposure.air_kerma_ugy):
            fatal.append(f"Exposure {index + 1}: mAs and air kerma must be positive and finite.")
            break
        if not exposure.kerma_reference.strip() or not exposure.exposure_setting_reference.strip():
            fatal.append(f"Exposure {index + 1}: kerma and mAs evidence references are required.")
            break
        if (
            not exposure.image_artifact_reference.strip()
            or len(exposure.image_artifact_sha256) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in exposure.image_artifact_sha256)
        ):
            fatal.append(f"Exposure {index + 1}: an internal image artifact reference and SHA-256 are required.")
            break
        if not isinstance(exposure.kerma_source, KermaSource):
            fatal.append(f"Exposure {index + 1}: kerma source must be explicit.")
            break
        if not isinstance(exposure.kerma_kind, KermaKind):
            fatal.append(f"Exposure {index + 1}: kerma kind must be explicit.")
            break
        if config.system_type is ImagingSystemType.COMPUTED_RADIOGRAPHY:
            if not exposure.cr_plate_reference or not exposure.cr_plate_reference.strip():
                fatal.append(f"Exposure {index + 1}: CR plate internal reference is required.")
                break
            if not exposure.cr_reading_mode or not exposure.cr_reading_mode.strip():
                fatal.append(f"Exposure {index + 1}: CR reading mode is required.")
                break
            if not _positive_finite(exposure.exposure_index):
                fatal.append(f"Exposure {index + 1}: CR exposure index is required.")
                break
        if (metadata.kvp is not None and not math.isclose(metadata.kvp, config.kvp, rel_tol=0.0, abs_tol=0.01)):
            fatal.append(f"Exposure {index + 1}: DICOM KVP disagrees with the recorded test setup.")
            break
        metadata_filter = tuple(item.casefold() for item in metadata.filter_materials)
        expected_filter = tuple(item.casefold() for item in config.filter_materials)
        if metadata.anode_target_material and metadata.anode_target_material.casefold() != config.anode_target_material.casefold():
            fatal.append(f"Exposure {index + 1}: anode target differs from the test setup.")
            break
        if metadata.filter_materials and metadata_filter != expected_filter:
            fatal.append(f"Exposure {index + 1}: filter materials differ from the test setup.")
            break

        spacing = metadata.imager_pixel_spacing_mm
        source = "IMAGER_PIXEL_SPACING"
        if spacing is None and config.allow_pixel_spacing_fallback:
            spacing = metadata.pixel_spacing_mm
            source = "PIXEL_SPACING_EXPLICIT_FALLBACK"
            if spacing is not None:
                review.append("PixelSpacing fallback is enabled; it may represent magnification-corrected geometry.")
        if spacing is None or len(spacing) != 2 or not all(_positive_finite(v) for v in spacing):
            fatal.append(f"Exposure {index + 1}: valid detector-plane pixel spacing is required.")
            break
        current_spacing = (float(spacing[0]), float(spacing[1]))
        if common_spacing is None:
            common_spacing = current_spacing
            spacing_source = source
        elif not np.allclose(current_spacing, common_spacing, rtol=1e-6, atol=1e-8):
            fatal.append("Detector-plane pixel spacing must be identical across exposures.")
            break

        row_start = config.roi_row_start_px
        column_start = config.roi_column_start_px
        row_end = row_start + config.roi_height_px
        column_end = column_start + config.roi_width_px
        if row_end > array.shape[0] or column_end > array.shape[1]:
            fatal.append(f"Exposure {index + 1}: fixed ROI lies outside the image matrix.")
            break
        roi_values = np.asarray(array[row_start:row_end, column_start:column_end], dtype=np.float64)
        if roi_values.size < 2:
            fatal.append(f"Exposure {index + 1}: ROI has insufficient pixels.")
            break
        roi_mean = float(roi_values.mean())
        roi_sd = float(roi_values.std(ddof=1))
        roi_statistics.append((roi_mean, roi_sd, int(roi_values.size)))
        matrices.append(array)
        spacing_values.append(current_spacing)
        expected_photometric.add(metadata.photometric_interpretation)
        expected_shapes.add(tuple(array.shape))
        expected_dtypes.add(str(array.dtype))
        if metadata.manufacturer:
            manufacturers.add(metadata.manufacturer.casefold())
        if metadata.manufacturer_model_name:
            models.add(metadata.manufacturer_model_name.casefold())
        if metadata.kvp is not None:
            kvp_values.append(float(metadata.kvp))
        if metadata.anode_target_material:
            anodes.add(metadata.anode_target_material.casefold())
        if metadata.filter_materials:
            filters.add(metadata_filter)
        exposures_mas.append(float(exposure.mas))
        exposures_kerma.append(float(exposure.air_kerma_ugy))

    if fatal:
        checks.append(QCCheck(
            "exposure_series_validation",
            QCStatus.ABSTAIN,
            "One or more exposures fail image/acquisition metadata validation.",
            {"errors": tuple(fatal)},
        ))
        return _empty_result(config, checks, spacing_source=spacing_source)

    if len(expected_photometric) != 1 or len(expected_shapes) != 1 or len(expected_dtypes) != 1:
        fatal.append("Photometric interpretation, image shape and pixel dtype must remain constant.")
    sop_classes = {item.metadata.sop_class_uid for item in exposures}
    if len(sop_classes) != 1:
        fatal.append("The same DICOM SOP Class and pixel representation route must be used for all exposures.")
    if len(manufacturers) > 1 or len(models) > 1 or len(anodes) > 1 or len(filters) > 1:
        fatal.append("Manufacturer/model/anode/filter combination changes within the series.")
    if len(kvp_values) and not np.allclose(kvp_values, config.kvp, rtol=0.0, atol=0.01):
        fatal.append("kVp is not constant across exposures.")
    if config.system_type is ImagingSystemType.COMPUTED_RADIOGRAPHY:
        plate_refs = {item.cr_plate_reference for item in exposures}
        reading_modes = {item.cr_reading_mode for item in exposures}
        if len(plate_refs) != 1 or len(reading_modes) != 1:
            fatal.append("CR series must use the same plate and reading mode for every exposure.")
    if fatal:
        checks.append(QCCheck(
            "series_consistency",
            QCStatus.ABSTAIN,
            "The acquisition series is not internally consistent.",
            {"errors": tuple(fatal)},
        ))
        return _empty_result(config, checks, spacing_source=spacing_source)

    if any(np.diff(exposures_mas) <= 0) or any(np.diff(exposures_kerma) <= 0):
        fatal.append("mAs and air kerma must increase strictly with each exposure.")
    if fatal:
        checks.append(QCCheck(
            "exposure_progression",
            QCStatus.ABSTAIN,
            "The exposure series must increase monotonically in mAs and kerma.",
            {"errors": tuple(fatal)},
        ))
        return _empty_result(config, checks, spacing_source=spacing_source)

    step_ratios = np.asarray(exposures_mas[1:], dtype=np.float64) / np.asarray(exposures_mas[:-1], dtype=np.float64)
    if np.any((step_ratios < 1.4) | (step_ratios > 1.6)):
        review.append("One or more mAs increments fall outside the approximate IAEA factor 1.4–1.6.")
    if not 200.0 <= exposures_mas[-1] <= 300.0:
        review.append("Final mAs is outside the approximate IAEA procedure range of 200–300 mAs.")
    if any(item.kerma_kind is KermaKind.ESAK for item in exposures):
        review.append("One or more exposures use ESAK rather than incident air kerma; preserve this distinction in interpretation.")
    if any(item.kerma_source is KermaSource.CONSOLE_FEEDBACK for item in exposures):
        review.append("Air-kerma values include console feedback, not exclusively independent dosimeter measurements.")
    if spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK":
        review.append("PixelSpacing was used instead of detector-plane ImagerPixelSpacing.")
    assert common_spacing is not None
    roi_area = config.roi_height_px * common_spacing[0] * config.roi_width_px * common_spacing[1]
    pipeline_id = exposures[0].image_pipeline_id
    response_x_values = []
    response_units = None
    noise_x_values = []
    noise_unit = None
    noise_transform = None
    for exposure in exposures:
        x_response, unit = _response_x(exposure, config)
        x_noise, noise_unit, noise_transform = _noise_x(exposure, config)
        response_x_values.append(x_response)
        noise_x_values.append(x_noise)
        response_units = unit

    mpv_values = [item[0] for item in roi_statistics]
    sd_values = [item[1] for item in roi_statistics]
    variance_values = [value * value for value in sd_values]
    try:
        response_fit = _linear_fit(response_x_values, mpv_values)
        noise_fit = _linear_fit(noise_x_values, variance_values)
    except (ValueError, np.linalg.LinAlgError) as exc:
        checks.append(QCCheck(
            "least_squares_fit",
            QCStatus.ABSTAIN,
            "At least three distinct exposure-axis values are required for both models.",
            {"error_type": type(exc).__name__},
        ))
        return _empty_result(config, checks, spacing_source=spacing_source, roi_area_mm2=roi_area)

    equation9_indices: list[float | None] = []
    for mpv, x in zip(mpv_values, response_x_values, strict=True):
        if math.isclose(x, 0.0, abs_tol=np.finfo(float).eps):
            equation9_indices.append(None)
        else:
            equation9_indices.append(float((mpv - response_fit.intercept) / x))
    valid_indices = np.asarray([item for item in equation9_indices if item is not None], dtype=np.float64)
    response_cv = None
    if valid_indices.size >= 2 and abs(float(valid_indices.mean())) > np.finfo(float).eps:
        response_cv = float(valid_indices.std(ddof=1) / abs(float(valid_indices.mean())) * 100.0)

    exposure_results = tuple(
        ResponseNoiseExposureResult(
            exposure_index=index + 1,
            mas=float(exposure.mas),
            air_kerma_ugy=float(exposure.air_kerma_ugy),
            kerma_kind=exposure.kerma_kind.value,
            kerma_source=exposure.kerma_source.value,
            kerma_reference=exposure.kerma_reference,
            exposure_setting_reference=exposure.exposure_setting_reference,
            image_artifact_reference=exposure.image_artifact_reference,
            image_artifact_sha256=exposure.image_artifact_sha256,
            exposure_index_value=None if exposure.exposure_index is None else float(exposure.exposure_index),
            roi_mean_pixel_value=float(mpv_values[index]),
            roi_standard_deviation=float(sd_values[index]),
            roi_variance=float(variance_values[index]),
            roi_pixel_count=roi_statistics[index][2],
            response_x=float(response_x_values[index]),
            noise_x=float(noise_x_values[index]),
            response_equation9_index=equation9_indices[index],
        )
        for index, exposure in enumerate(exposures)
    )

    checks.extend([
        QCCheck(
            "series_count_and_mas_progression",
            QCStatus.REVIEW_REQUIRED if review else QCStatus.PASS,
            "Eight to ten manual exposures and acquisition progression were recorded."
            if not review else "Series was measured; one or more procedure/context items require review.",
            {"exposure_count": len(exposures), "mAs_step_ratios": tuple(float(v) for v in step_ratios),
             "final_mas": exposures_mas[-1]},
        ),
        QCCheck(
            "fixed_roi_measurements",
            QCStatus.PASS,
            "The same operator-reviewed ROI coordinates were applied to every exposure.",
            {"roi_rectangle_px": (
                config.roi_row_start_px, config.roi_column_start_px,
                config.roi_height_px, config.roi_width_px,
            ), "roi_area_mm2": float(roi_area),
             "roi_distance_from_chest_wall_mm": config.roi_distance_from_chest_wall_mm},
        ),
        QCCheck(
            "response_function_fit",
            QCStatus.PASS if response_fit.r_squared is not None else QCStatus.WARNING,
            "Least-squares MPV response function was fitted; no R² tolerance was applied.",
            {"intercept": response_fit.intercept, "slope": response_fit.slope,
             "r_squared": response_fit.r_squared, "x_unit": response_units},
        ),
        QCCheck(
            "noise_variance_fit",
            QCStatus.PASS if noise_fit.r_squared is not None else QCStatus.WARNING,
            "Least-squares SD² noise model was fitted; no R² tolerance was applied.",
            {"intercept": noise_fit.intercept, "slope": noise_fit.slope,
             "r_squared": noise_fit.r_squared, "x_transform": noise_transform,
             "x_unit": noise_unit},
        ),
    ])
    if response_cv is not None:
        checks.append(QCCheck(
            "response_function_index_dispersion",
            QCStatus.PASS,
            "Descriptive CV across per-exposure Eq. (9) response indices was calculated; it is not an acceptance decision.",
            {"response_index_cv_percent": response_cv},
        ))
    if review:
        checks.append(QCCheck(
            "procedure_review",
            QCStatus.REVIEW_REQUIRED,
            "All continuous measurements were calculated, but acquisition/procedure assumptions require review.",
            {"review_items": tuple(review)},
        ))

    return ResponseNoiseAnalysisResult(
        protocol_id=IAEA_RESPONSE_NOISE_PROTOCOL_ID,
        protocol_version=IAEA_RESPONSE_NOISE_PROTOCOL_VERSION,
        state=ResponseNoiseState.MEASURED,
        qc_report=build_qc_report("phantom_response_noise", checks),
        system_type=config.system_type.value,
        scanner_profile_id=config.scanner_profile_id,
        phantom_internal_id=config.phantom_internal_id,
        image_pipeline_id=pipeline_id,
        exposure_count=len(exposures),
        roi_rectangle_px=(
            config.roi_row_start_px, config.roi_column_start_px,
            config.roi_height_px, config.roi_width_px,
        ),
        roi_area_mm2=float(roi_area),
        roi_spacing_source=spacing_source,
        roi_distance_from_chest_wall_mm=float(config.roi_distance_from_chest_wall_mm),
        response_quantity=(
            ExposureQuantity.INCIDENT_AIR_KERMA.value
            if config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY
            else config.cr_response_quantity.value
        ),
        response_transform=(
            ResponseTransform.LINEAR.value
            if config.system_type is ImagingSystemType.DIGITAL_RADIOGRAPHY
            else config.cr_response_transform.value
        ),
        response_x_unit=response_units,
        response_fit=response_fit,
        response_equation9_indices=tuple(equation9_indices),
        response_index_cv_percent=response_cv,
        noise_quantity=config.noise_exposure_quantity.value,
        noise_x_transform=noise_transform or "DIRECT",
        noise_x_unit=noise_unit or "UNKNOWN",
        noise_variance_fit=noise_fit,
        exposures=exposure_results,
        limitations=(
            "The 45 mm PMMA setup, manual mode, compression geometry, ROI location and AEC-reference technique are operator-attested.",
            "The same ROI pixel coordinates are used for all images; ROI placement is not automatically inferred from chest-wall orientation.",
            "Incident air kerma/ESAK values are supplied with provenance; the software does not perform dosimetry or calibration.",
            "CR pixel normalization and linear/log response configuration are external manufacturer-documented inputs; no normalization is applied here.",
            "Pixel means and variances depend on vendor processing, image pipeline and pixel-value semantics.",
            "The Eq. (9) per-exposure indices are recorded; their CV is a descriptive engineering summary and not a platform threshold.",
            "The ROI standard deviation is a sample statistic, not a metrological uncertainty estimate.",
            "No tolerance, baseline, repeat interval, equipment acceptance or clinical image-quality decision is applied.",
        ),
    )
