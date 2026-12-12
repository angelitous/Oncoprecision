"""IEC-style mammography signal-transfer calibration and inverse conversion.

The inverse conversion maps detector pixel values to incident-photon-fluence-
equivalent values using an externally characterized SNR_in^2 coefficient.
This module does not derive the X-ray spectrum or SNR_in^2.
"""
from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any, Sequence

import numpy as np

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.phantom.response_noise import KermaKind, KermaSource
from oncoprecision.qc.engine import build_qc_report


IEC_STP_METHOD_ID = "ONCOPRECISION-IEC-MAMMOGRAPHY-STP"
IEC_STP_METHOD_VERSION = "1.0"
IEC_STP_MINIMUM_R_SQUARED = 0.99
IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT = "photons/mm2"
DM_PROCESSING = "1.2.840.10008.5.1.4.1.1.1.2.1"


class IECSTPState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    CALIBRATED = "CALIBRATED"


@dataclass(frozen=True)
class IECSignalTransferExposure:
    """One For Processing calibration exposure with detector-plane kerma."""

    pixels: np.ndarray
    metadata: ImageMetadata
    air_kerma_at_detector_ugy: float
    kerma_source: KermaSource
    kerma_kind: KermaKind
    kerma_reference: str
    dosimeter_calibration_reference: str
    measurement_position_reference: str
    detector_plane_correction_reference: str
    detector_plane_correction_applied: bool
    exposure_setting_reference: str
    image_artifact_reference: str
    image_artifact_sha256: str
    image_pipeline_id: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    detector_calibration_state_reference: str
    environment_reference: str


@dataclass(frozen=True)
class IECSignalTransferConfig:
    """Study scope and externally characterized input-beam SNR coefficient."""

    study_id: str
    calibration_reference: str
    scanner_profile_id: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    image_pipeline_id: str
    operator_reference: str
    analysis_roi_row_start_px: int
    analysis_roi_column_start_px: int
    analysis_roi_height_px: int
    analysis_roi_width_px: int
    analysis_roi_reviewed: bool
    snr_in_squared_per_mm2_per_ugy: float
    snr_in_squared_manufacturer: str
    snr_in_squared_manufacturer_model_name: str
    snr_in_squared_kvp: float
    snr_in_squared_anode_target_material: str
    snr_in_squared_filter_type: str
    snr_in_squared_filter_materials: tuple[str, ...]
    beam_quality_reference: str
    spectrum_reference: str
    snr_in_squared_calculation_reference: str
    snr_in_squared_uncertainty_reference: str
    snr_in_squared_relative_standard_uncertainty: float
    first_hvl_mm_al: float
    hvl_measurement_reference: str


@dataclass(frozen=True)
class IECSignalTransferCalibrationResult:
    method_id: str
    method_version: str
    study_id: str
    calibration_reference: str
    state: IECSTPState
    qc_report: QCReport
    scanner_profile_id: str
    manufacturer: str | None
    manufacturer_model_name: str | None
    kvp: float | None
    anode_target_material: str | None
    filter_type: str | None
    filter_materials: tuple[str, ...]
    detector_type: str | None
    detector_configuration: str | None
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    image_pipeline_id: str
    analysis_roi_bounds_px: tuple[int, int, int, int]
    beam_quality_reference: str
    spectrum_reference: str
    first_hvl_mm_al: float
    hvl_measurement_reference: str
    snr_in_squared_per_mm2_per_ugy: float
    snr_in_squared_relative_standard_uncertainty: float
    snr_in_squared_calculation_reference: str
    snr_in_squared_uncertainty_reference: str
    slope_pixel_value_per_ugy: float | None
    intercept_pixel_value: float | None
    response_r_squared: float | None
    response_rmse_pixel_value: float | None
    exposure_count: int
    air_kerma_values_ugy: tuple[float, ...]
    mean_pixel_values: tuple[float, ...]
    exposure_setting_references: tuple[str, ...]
    kerma_references: tuple[str, ...]
    image_artifact_references: tuple[str, ...]
    image_artifact_sha256: tuple[str, ...]
    dosimeter_calibration_reference: str
    measurement_position_reference: str
    detector_plane_correction_reference: str
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "method_version": self.method_version,
            "study_id": self.study_id,
            "calibration_reference": self.calibration_reference,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "scanner_profile_id": self.scanner_profile_id,
            "detector_signature": {
                "manufacturer": self.manufacturer,
                "manufacturer_model_name": self.manufacturer_model_name,
                "kvp": self.kvp,
                "anode_target_material": self.anode_target_material,
                "filter_type": self.filter_type,
                "filter_materials": list(self.filter_materials),
                "detector_type": self.detector_type,
                "detector_configuration": self.detector_configuration,
            },
            "detector_calibration_state_reference": (
                self.detector_calibration_state_reference
            ),
            "flat_field_correction_reference": self.flat_field_correction_reference,
            "flat_field_correction_applied": self.flat_field_correction_applied,
            "image_pipeline_id": self.image_pipeline_id,
            "analysis_roi_bounds_px": list(self.analysis_roi_bounds_px),
            "input_beam": {
                "beam_quality_reference": self.beam_quality_reference,
                "spectrum_reference": self.spectrum_reference,
                "first_hvl_mm_al": self.first_hvl_mm_al,
                "hvl_measurement_reference": self.hvl_measurement_reference,
                "snr_in_squared_per_mm2_per_ugy": (
                    self.snr_in_squared_per_mm2_per_ugy
                ),
                "snr_in_squared_relative_standard_uncertainty": (
                    self.snr_in_squared_relative_standard_uncertainty
                ),
                "snr_in_squared_calculation_reference": (
                    self.snr_in_squared_calculation_reference
                ),
                "snr_in_squared_uncertainty_reference": (
                    self.snr_in_squared_uncertainty_reference
                ),
            },
            "signal_transfer": {
                "slope_pixel_value_per_ugy": self.slope_pixel_value_per_ugy,
                "intercept_pixel_value": self.intercept_pixel_value,
                "response_r_squared": self.response_r_squared,
                "response_rmse_pixel_value": self.response_rmse_pixel_value,
                "minimum_required_r_squared": IEC_STP_MINIMUM_R_SQUARED,
                "inverse_conversion_output_unit": IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT,
            },
            "exposure_count": self.exposure_count,
            "air_kerma_values_ugy": list(self.air_kerma_values_ugy),
            "mean_pixel_values": list(self.mean_pixel_values),
            "exposure_setting_references": list(self.exposure_setting_references),
            "kerma_references": list(self.kerma_references),
            "image_artifact_references": list(self.image_artifact_references),
            "image_artifact_sha256": list(self.image_artifact_sha256),
            "dosimeter_calibration_reference": self.dosimeter_calibration_reference,
            "measurement_position_reference": self.measurement_position_reference,
            "detector_plane_correction_reference": (
                self.detector_plane_correction_reference
            ),
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class IECFluenceLinearizedImage:
    """Read-only detector array expressed in incident-photon-fluence-equivalent units."""

    pixels: np.ndarray
    source_image_artifact_reference: str
    source_image_artifact_sha256: str
    source_image_pipeline_id: str
    inverse_conversion_calibration_reference: str
    signal_unit: str
    detector_calibration_state_reference: str
    flat_field_correction_reference: str
    flat_field_correction_applied: bool
    exposure_setting_reference: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_image_artifact_reference": self.source_image_artifact_reference,
            "source_image_artifact_sha256": self.source_image_artifact_sha256,
            "source_image_pipeline_id": self.source_image_pipeline_id,
            "inverse_conversion_calibration_reference": (
                self.inverse_conversion_calibration_reference
            ),
            "signal_unit": self.signal_unit,
            "detector_calibration_state_reference": (
                self.detector_calibration_state_reference
            ),
            "flat_field_correction_reference": self.flat_field_correction_reference,
            "flat_field_correction_applied": self.flat_field_correction_applied,
            "exposure_setting_reference": self.exposure_setting_reference,
            "shape": list(self.pixels.shape),
            "dtype": self.pixels.dtype.str,
            "source_pixels_serialized": False,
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


def _signature(metadata: ImageMetadata) -> tuple[Any, ...]:
    filter_materials = (
        tuple(metadata.filter_materials)
        if isinstance(metadata.filter_materials, (tuple, list)) else ()
    )
    return (
        metadata.manufacturer,
        metadata.manufacturer_model_name,
        metadata.kvp,
        metadata.anode_target_material,
        metadata.filter_type,
        filter_materials,
        metadata.detector_type,
        metadata.detector_configuration,
        metadata.imager_pixel_spacing_mm,
        metadata.rows,
        metadata.columns,
        metadata.bits_allocated,
        metadata.bits_stored,
        metadata.high_bit,
        metadata.pixel_representation,
    )


def _is_supported_for_processing(
    pixels: np.ndarray,
    metadata: ImageMetadata,
) -> bool:
    return bool(
        isinstance(metadata, ImageMetadata)
        and pixels.ndim == 2
        and pixels.size
        and np.issubdtype(pixels.dtype, np.number)
        and np.isrealobj(pixels)
        and np.isfinite(pixels).all()
        and metadata.modality == "MG"
        and metadata.sop_class_uid == DM_PROCESSING
        and metadata.number_of_frames == 1
        and metadata.samples_per_pixel in (None, 1)
        and metadata.photometric_interpretation in ("MONOCHROME1", "MONOCHROME2")
        and isinstance(metadata.image_type, (tuple, list))
        and not any(str(value).strip().upper() == "DERIVED" for value in metadata.image_type)
        and metadata.rows == pixels.shape[0]
        and metadata.columns == pixels.shape[1]
    )


def _empty_result(
    config: IECSignalTransferConfig,
    exposures: Sequence[IECSignalTransferExposure],
    blockers: Sequence[str],
    *,
    means: Sequence[float] = (),
    kerma_values: Sequence[float] = (),
    signature: tuple[Any, ...] | None = None,
    slope: float | None = None,
    intercept: float | None = None,
    r_squared: float | None = None,
    rmse: float | None = None,
) -> IECSignalTransferCalibrationResult:
    check = QCCheck(
        "iec_signal_transfer_calibration",
        QCStatus.ABSTAIN,
        "The signal-transfer calibration cannot produce an IEC inverse conversion.",
        {"blockers": tuple(blockers)},
    )
    metadata_values = signature or (None,) * 15
    return IECSignalTransferCalibrationResult(
        method_id=IEC_STP_METHOD_ID,
        method_version=IEC_STP_METHOD_VERSION,
        study_id=config.study_id if isinstance(config.study_id, str) else "",
        calibration_reference=(
            config.calibration_reference
            if isinstance(config.calibration_reference, str) else ""
        ),
        state=IECSTPState.NOT_EVALUABLE,
        qc_report=build_qc_report("iec_signal_transfer", [check]),
        scanner_profile_id=(
            config.scanner_profile_id if isinstance(config.scanner_profile_id, str) else ""
        ),
        manufacturer=metadata_values[0],
        manufacturer_model_name=metadata_values[1],
        kvp=float(metadata_values[2]) if _finite(metadata_values[2]) else None,
        anode_target_material=metadata_values[3],
        filter_type=metadata_values[4],
        filter_materials=metadata_values[5] if isinstance(metadata_values[5], tuple) else (),
        detector_type=metadata_values[6],
        detector_configuration=metadata_values[7],
        detector_calibration_state_reference=(
            config.detector_calibration_state_reference
            if isinstance(config.detector_calibration_state_reference, str) else ""
        ),
        flat_field_correction_reference=(
            config.flat_field_correction_reference
            if isinstance(config.flat_field_correction_reference, str) else ""
        ),
        flat_field_correction_applied=bool(config.flat_field_correction_applied),
        image_pipeline_id=config.image_pipeline_id if isinstance(config.image_pipeline_id, str) else "",
        analysis_roi_bounds_px=(
            config.analysis_roi_row_start_px,
            config.analysis_roi_column_start_px,
            config.analysis_roi_height_px,
            config.analysis_roi_width_px,
        ),
        beam_quality_reference=config.beam_quality_reference if isinstance(config.beam_quality_reference, str) else "",
        spectrum_reference=config.spectrum_reference if isinstance(config.spectrum_reference, str) else "",
        first_hvl_mm_al=float(config.first_hvl_mm_al) if _finite(config.first_hvl_mm_al) else 0.0,
        hvl_measurement_reference=(
            config.hvl_measurement_reference
            if isinstance(config.hvl_measurement_reference, str) else ""
        ),
        snr_in_squared_per_mm2_per_ugy=(
            float(config.snr_in_squared_per_mm2_per_ugy)
            if _finite(config.snr_in_squared_per_mm2_per_ugy) else 0.0
        ),
        snr_in_squared_relative_standard_uncertainty=(
            float(config.snr_in_squared_relative_standard_uncertainty)
            if _finite(config.snr_in_squared_relative_standard_uncertainty) else 0.0
        ),
        snr_in_squared_calculation_reference=(
            config.snr_in_squared_calculation_reference
            if isinstance(config.snr_in_squared_calculation_reference, str) else ""
        ),
        snr_in_squared_uncertainty_reference=(
            config.snr_in_squared_uncertainty_reference
            if isinstance(config.snr_in_squared_uncertainty_reference, str) else ""
        ),
        slope_pixel_value_per_ugy=slope,
        intercept_pixel_value=intercept,
        response_r_squared=r_squared,
        response_rmse_pixel_value=rmse,
        exposure_count=len(exposures),
        air_kerma_values_ugy=tuple(float(value) for value in kerma_values),
        mean_pixel_values=tuple(float(value) for value in means),
        exposure_setting_references=tuple(
            item.exposure_setting_reference
            for item in exposures if isinstance(item.exposure_setting_reference, str)
        ),
        kerma_references=tuple(
            item.kerma_reference
            for item in exposures if isinstance(item.kerma_reference, str)
        ),
        image_artifact_references=tuple(
            item.image_artifact_reference
            for item in exposures if isinstance(item.image_artifact_reference, str)
        ),
        image_artifact_sha256=tuple(
            item.image_artifact_sha256
            for item in exposures if isinstance(item.image_artifact_sha256, str)
        ),
        dosimeter_calibration_reference="",
        measurement_position_reference="",
        detector_plane_correction_reference="",
        limitations=(
            "No inverse-conversion function is issued when the signal-transfer fit or its provenance is invalid.",
        ),
    )


def calibrate_iec_signal_transfer(
    exposures: Sequence[IECSignalTransferExposure],
    config: IECSignalTransferConfig,
) -> IECSignalTransferCalibrationResult:
    """Fit mean pixel value versus detector-plane kerma and derive inverse STP.

    The fitted relation is MPV = intercept + slope * K_AD. Photon-fluence-
    equivalent pixels are then calculated as:
        (pixel_value - intercept) / slope * SNR_in_squared

    SNR_in_squared must be an independently characterized, beam-quality-
    specific input. This function never estimates it from DICOM tags.
    """
    try:
        records = tuple(exposures)
    except TypeError:
        records = ()
        return _empty_result(
            config, records,
            ("STP exposures must be supplied as an iterable sequence.",),
        )
    blockers: list[str] = []
    required_text = (
        config.study_id,
        config.calibration_reference,
        config.scanner_profile_id,
        config.detector_calibration_state_reference,
        config.flat_field_correction_reference,
        config.image_pipeline_id,
        config.operator_reference,
        config.beam_quality_reference,
        config.spectrum_reference,
        config.snr_in_squared_calculation_reference,
        config.snr_in_squared_uncertainty_reference,
        config.snr_in_squared_manufacturer,
        config.snr_in_squared_manufacturer_model_name,
        config.snr_in_squared_anode_target_material,
        config.snr_in_squared_filter_type,
        config.hvl_measurement_reference,
    )
    if any(not _text(value) for value in required_text):
        blockers.append("Every STP study, detector, pipeline, beam-quality and evidence reference is required.")
    if not isinstance(config.flat_field_correction_applied, bool):
        blockers.append("Flat-field correction state must be explicit.")
    if not config.analysis_roi_reviewed:
        blockers.append("The signal-transfer analysis ROI must be operator-reviewed.")
    for name, value in (
        ("SNR_in_squared", config.snr_in_squared_per_mm2_per_ugy),
        ("first HVL", config.first_hvl_mm_al),
        ("SNR_in_squared relative uncertainty", config.snr_in_squared_relative_standard_uncertainty),
    ):
        if not _finite(value):
            blockers.append(f"{name} must be finite.")
    if _finite(config.snr_in_squared_per_mm2_per_ugy) and config.snr_in_squared_per_mm2_per_ugy <= 0:
        blockers.append("SNR_in_squared must be positive.")
    if not _finite(config.snr_in_squared_kvp) or config.snr_in_squared_kvp <= 0:
        blockers.append("The SNR_in_squared calibration kVp must be positive and finite.")
    if (
        not isinstance(config.snr_in_squared_filter_materials, (tuple, list))
        or not config.snr_in_squared_filter_materials
        or not all(_text(value) for value in config.snr_in_squared_filter_materials)
    ):
        blockers.append("The SNR_in_squared calibration requires explicit filter material(s).")
    if _finite(config.first_hvl_mm_al) and config.first_hvl_mm_al <= 0:
        blockers.append("First HVL must be positive.")
    if (
        _finite(config.snr_in_squared_relative_standard_uncertainty)
        and config.snr_in_squared_relative_standard_uncertainty < 0
    ):
        blockers.append("SNR_in_squared relative uncertainty cannot be negative.")
    if len(records) < 3:
        blockers.append("At least three calibration exposures are required for a linear fit with residual degrees of freedom.")
    if blockers:
        return _empty_result(config, records, blockers)

    row_start = config.analysis_roi_row_start_px
    column_start = config.analysis_roi_column_start_px
    roi_height = config.analysis_roi_height_px
    roi_width = config.analysis_roi_width_px
    if any(
        isinstance(value, bool) or not isinstance(value, int)
        for value in (row_start, column_start, roi_height, roi_width)
    ) or row_start < 0 or column_start < 0 or roi_height < 2 or roi_width < 2:
        return _empty_result(
            config, records,
            ("A non-empty reviewed ROI with positive integer dimensions and non-negative origin is required.",),
        )

    kerma: list[float] = []
    means: list[float] = []
    signatures: list[tuple[Any, ...]] = []
    hashes: list[str] = []
    image_refs: list[str] = []
    kerma_refs: list[str] = []
    setting_refs: list[str] = []
    dosimeter_refs: list[str] = []
    position_refs: list[str] = []
    correction_refs: list[str] = []

    for item in records:
        pixels = np.asarray(item.pixels)
        metadata = item.metadata
        if not _is_supported_for_processing(pixels, metadata):
            blockers.append("Every STP acquisition must be a conventional 2D For Processing monochrome mammography image with matching pixel metadata.")
            continue
        if row_start + roi_height > pixels.shape[0] or column_start + roi_width > pixels.shape[1]:
            blockers.append("The reviewed STP ROI must fit inside every calibration image.")
            continue
        if item.kerma_source is not KermaSource.CALIBRATED_DOSIMETER:
            blockers.append("STP detector-plane kerma must come from a calibrated dosimeter.")
        if item.kerma_kind is not KermaKind.INCIDENT_AIR_KERMA:
            blockers.append("STP uses incident air kerma at the detector plane, not ESAK.")
        if not _finite(item.air_kerma_at_detector_ugy) or item.air_kerma_at_detector_ugy <= 0:
            blockers.append("Every STP detector-plane kerma value must be positive and finite.")
        if not isinstance(item.detector_plane_correction_applied, bool) or not item.detector_plane_correction_applied:
            blockers.append("Detector-plane kerma must have an explicit geometry-correction attestation.")
        if (
            item.detector_calibration_state_reference != config.detector_calibration_state_reference
            or item.flat_field_correction_reference != config.flat_field_correction_reference
            or item.flat_field_correction_applied != config.flat_field_correction_applied
            or item.image_pipeline_id != config.image_pipeline_id
        ):
            blockers.append("STP images must share the declared detector calibration, flat-field correction and image pipeline.")
        text_values = (
            item.kerma_reference,
            item.dosimeter_calibration_reference,
            item.measurement_position_reference,
            item.detector_plane_correction_reference,
            item.exposure_setting_reference,
            item.image_artifact_reference,
            item.image_pipeline_id,
            item.flat_field_correction_reference,
            item.detector_calibration_state_reference,
            item.environment_reference,
        )
        if not all(_text(value) for value in text_values):
            blockers.append("Every STP exposure requires complete kerma, image, acquisition, calibration and environment provenance.")
        if not _valid_sha256(item.image_artifact_sha256):
            blockers.append("Every STP image requires a valid SHA-256 artifact digest.")
        expected_beam = (
            config.snr_in_squared_manufacturer,
            config.snr_in_squared_manufacturer_model_name,
            float(config.snr_in_squared_kvp),
            config.snr_in_squared_anode_target_material,
            config.snr_in_squared_filter_type,
            tuple(config.snr_in_squared_filter_materials),
        )
        metadata_filter_materials = (
            tuple(metadata.filter_materials)
            if isinstance(metadata.filter_materials, (tuple, list)) else ()
        )
        actual_beam = (
            metadata.manufacturer,
            metadata.manufacturer_model_name,
            float(metadata.kvp) if _finite(metadata.kvp) else None,
            metadata.anode_target_material,
            metadata.filter_type,
            metadata_filter_materials,
        )
        if actual_beam != expected_beam:
            blockers.append(
                "SNR_in_squared beam-quality manufacturer/model/kVp/target/filter does not match the calibration images."
            )
        signatures.append(_signature(metadata))
        if _finite(item.air_kerma_at_detector_ugy):
            kerma.append(float(item.air_kerma_at_detector_ugy))
        with np.errstate(over="ignore", invalid="ignore"):
            roi_mean = float(np.mean(
                pixels[row_start:row_start + roi_height, column_start:column_start + roi_width],
                dtype=np.float64,
            ))
        if not _finite(roi_mean):
            blockers.append("An STP ROI mean pixel value is non-finite or outside the numeric range.")
        else:
            means.append(roi_mean)
        hashes.append(
            item.image_artifact_sha256.casefold()
            if _valid_sha256(item.image_artifact_sha256) else ""
        )
        image_refs.append(item.image_artifact_reference if _text(item.image_artifact_reference) else "")
        kerma_refs.append(item.kerma_reference if _text(item.kerma_reference) else "")
        setting_refs.append(item.exposure_setting_reference if _text(item.exposure_setting_reference) else "")
        dosimeter_refs.append(item.dosimeter_calibration_reference)
        position_refs.append(item.measurement_position_reference)
        correction_refs.append(item.detector_plane_correction_reference)

    if len(kerma) != len(records) or len(means) != len(records):
        blockers.append("Every STP calibration exposure must be numerically evaluable.")
    if len(hashes) == len(records) and len(hashes) != len(set(hashes)):
        blockers.append("Every STP calibration exposure must use a distinct source image.")
    if (
        len(image_refs) == len(records) and len(image_refs) != len(set(image_refs))
    ):
        blockers.append("STP source image artifact references must be unique.")
    if (
        len(kerma_refs) == len(records) and len(kerma_refs) != len(set(kerma_refs))
    ):
        blockers.append("STP kerma evidence references must be unique per exposure.")
    if (
        len(setting_refs) == len(records) and len(setting_refs) != len(set(setting_refs))
    ):
        blockers.append("STP exposure-setting references must be unique per calibration level.")
    if len(set(dosimeter_refs)) != 1 or len(set(position_refs)) != 1 or len(set(correction_refs)) != 1:
        blockers.append("STP exposures must share the same dosimeter calibration, detector-plane measurement position and geometry-correction method.")
    if len(signatures) == len(records) and any(
        value != signatures[0] for value in signatures[1:]
    ):
        blockers.append("STP manufacturer/model, kVp, target/filter, detector, pixel grid and pixel encoding must remain invariant.")

    if blockers:
        return _empty_result(config, records, blockers, means=means, kerma_values=kerma, signature=signatures[0] if signatures else None)

    k = np.asarray(kerma, dtype=np.float64)
    y = np.asarray(means, dtype=np.float64)
    if len(np.unique(k)) != len(k):
        return _empty_result(
            config, records,
            ("STP calibration requires distinct detector-plane air-kerma levels.",),
            means=means, kerma_values=kerma, signature=signatures[0],
        )
    design = np.column_stack((np.ones(k.size, dtype=np.float64), k))
    coefficients, *_ = np.linalg.lstsq(design, y, rcond=None)
    intercept, slope = float(coefficients[0]), float(coefficients[1])
    predicted = design @ coefficients
    residuals = y - predicted
    ss_res = float(np.square(residuals).sum())
    ss_total = float(np.square(y - y.mean()).sum())
    r_squared = 1.0 if ss_total <= np.finfo(float).eps else 1.0 - ss_res / ss_total
    rmse = math.sqrt(float(np.mean(np.square(residuals))))

    if not _finite(slope) or slope <= 0:
        blockers.append("The fitted detector signal must increase with incident air kerma.")
    if not _finite(intercept) or not _finite(r_squared) or not _finite(rmse):
        blockers.append("The fitted signal-transfer coefficients must be finite.")
    if r_squared < IEC_STP_MINIMUM_R_SQUARED:
        blockers.append(
            f"The MPV-versus-kerma fit R²={r_squared:.6f} is below the IEC-compatible minimum 0.99."
        )
    if blockers:
        return _empty_result(
            config, records, blockers, means=means, kerma_values=kerma,
            signature=signatures[0], slope=slope, intercept=intercept,
            r_squared=r_squared, rmse=rmse,
        )

    checks = [
        QCCheck(
            "signal_transfer_linearity",
            QCStatus.PASS,
            "The linear mean-pixel-value versus detector-plane incident-air-kerma fit meets R² ≥ 0.99.",
            {
                "slope_pixel_value_per_ugy": slope,
                "intercept_pixel_value": intercept,
                "r_squared": r_squared,
                "rmse_pixel_value": rmse,
                "minimum_r_squared": IEC_STP_MINIMUM_R_SQUARED,
            },
        ),
        QCCheck(
            "input_snr_in_squared",
            QCStatus.REVIEW_REQUIRED,
            "SNR_in² and beam spectrum/HVL were supplied externally; they were not inferred from DICOM.",
            {
                "snr_in_squared_per_mm2_per_ugy": config.snr_in_squared_per_mm2_per_ugy,
                "beam_quality_reference": config.beam_quality_reference,
                "spectrum_reference": config.spectrum_reference,
                "first_hvl_mm_al": config.first_hvl_mm_al,
            },
        ),
        QCCheck(
            "dosimetry_traceability",
            QCStatus.REVIEW_REQUIRED,
            "Detector-plane kerma inputs have calibrated-dosimeter and geometry-correction references; their external traceability is not independently verified.",
            {
                "dosimeter_calibration_reference": dosimeter_refs[0],
                "measurement_position_reference": position_refs[0],
                "detector_plane_correction_reference": correction_refs[0],
            },
        ),
    ]
    signature = signatures[0]
    return IECSignalTransferCalibrationResult(
        method_id=IEC_STP_METHOD_ID,
        method_version=IEC_STP_METHOD_VERSION,
        study_id=config.study_id,
        calibration_reference=config.calibration_reference,
        state=IECSTPState.CALIBRATED,
        qc_report=build_qc_report("iec_signal_transfer", checks),
        scanner_profile_id=config.scanner_profile_id,
        manufacturer=signature[0],
        manufacturer_model_name=signature[1],
        kvp=float(signature[2]),
        anode_target_material=signature[3],
        filter_type=signature[4],
        filter_materials=tuple(signature[5]),
        detector_type=signature[6],
        detector_configuration=signature[7],
        detector_calibration_state_reference=config.detector_calibration_state_reference,
        flat_field_correction_reference=config.flat_field_correction_reference,
        flat_field_correction_applied=config.flat_field_correction_applied,
        image_pipeline_id=config.image_pipeline_id,
        analysis_roi_bounds_px=(row_start, column_start, roi_height, roi_width),
        beam_quality_reference=config.beam_quality_reference,
        spectrum_reference=config.spectrum_reference,
        first_hvl_mm_al=float(config.first_hvl_mm_al),
        hvl_measurement_reference=config.hvl_measurement_reference,
        snr_in_squared_per_mm2_per_ugy=float(config.snr_in_squared_per_mm2_per_ugy),
        snr_in_squared_relative_standard_uncertainty=float(
            config.snr_in_squared_relative_standard_uncertainty
        ),
        snr_in_squared_calculation_reference=config.snr_in_squared_calculation_reference,
        snr_in_squared_uncertainty_reference=config.snr_in_squared_uncertainty_reference,
        slope_pixel_value_per_ugy=slope,
        intercept_pixel_value=intercept,
        response_r_squared=r_squared,
        response_rmse_pixel_value=rmse,
        exposure_count=len(records),
        air_kerma_values_ugy=tuple(kerma),
        mean_pixel_values=tuple(means),
        exposure_setting_references=tuple(setting_refs),
        kerma_references=tuple(kerma_refs),
        image_artifact_references=tuple(image_refs),
        image_artifact_sha256=tuple(hashes),
        dosimeter_calibration_reference=dosimeter_refs[0],
        measurement_position_reference=position_refs[0],
        detector_plane_correction_reference=correction_refs[0],
        limitations=(
            "The calibration fit is MPV = intercept + slope * detector-plane incident air kerma; R² ≥ 0.99 is required before inverse conversion.",
            "Photon-fluence-equivalent output is calculated as (pixel_value - intercept) / slope * externally supplied SNR_in².",
            "The SNR_in² value and its spectral/HVL basis are supplied externally and are never derived from kVp, target/filter tags or pixel data.",
            "Per-pixel converted values are not clipped at zero; clipping would alter noise statistics. Negative deviations relative to the fitted offset are retained.",
            "This is an IEC-style signal-transfer calibration component, not a complete IEC 62220-1-2 conformity assessment or a physical detector validation.",
        ),
    )


def apply_iec_inverse_conversion(
    pixels: np.ndarray,
    metadata: ImageMetadata,
    *,
    image_artifact_reference: str,
    image_artifact_sha256: str,
    image_pipeline_id: str,
    detector_calibration_state_reference: str,
    flat_field_correction_reference: str,
    flat_field_correction_applied: bool,
    exposure_setting_reference: str,
    calibration: IECSignalTransferCalibrationResult,
) -> IECFluenceLinearizedImage:
    """Apply the calibrated inverse signal-transfer function to one DICOM image."""
    if calibration.state is not IECSTPState.CALIBRATED:
        raise ValueError("A calibrated IEC signal-transfer result is required.")
    source = np.asarray(pixels)
    if not _is_supported_for_processing(source, metadata):
        raise ValueError("Only a conventional 2D For Processing mammography image is supported.")
    if not all(_text(value) for value in (
        image_artifact_reference,
        image_pipeline_id,
        detector_calibration_state_reference,
        flat_field_correction_reference,
        exposure_setting_reference,
    )) or not _valid_sha256(image_artifact_sha256):
        raise ValueError("Source image, processing, calibration and acquisition provenance is incomplete.")
    if image_pipeline_id != calibration.image_pipeline_id:
        raise ValueError("Image-processing pipeline differs from the STP calibration.")
    if detector_calibration_state_reference != calibration.detector_calibration_state_reference:
        raise ValueError("Detector calibration state differs from the STP calibration.")
    if (
        flat_field_correction_reference != calibration.flat_field_correction_reference
        or flat_field_correction_applied is not calibration.flat_field_correction_applied
    ):
        raise ValueError("Flat-field correction state differs from the STP calibration.")
    if _signature(metadata)[:8] != (
        calibration.manufacturer,
        calibration.manufacturer_model_name,
        calibration.kvp,
        calibration.anode_target_material,
        calibration.filter_type,
        calibration.filter_materials,
        calibration.detector_type,
        calibration.detector_configuration,
    ):
        raise ValueError("Image beam quality or detector identity differs from the STP calibration.")
    assert calibration.slope_pixel_value_per_ugy is not None
    assert calibration.intercept_pixel_value is not None
    signal = (
        (source.astype(np.float64) - calibration.intercept_pixel_value)
        / calibration.slope_pixel_value_per_ugy
        * calibration.snr_in_squared_per_mm2_per_ugy
    )
    if not np.isfinite(signal).all():
        raise ValueError("Inverse-conversion output exceeded the finite numeric range.")
    output = np.array(signal, dtype=np.float64, copy=True)
    output.setflags(write=False)
    return IECFluenceLinearizedImage(
        pixels=output,
        source_image_artifact_reference=image_artifact_reference,
        source_image_artifact_sha256=image_artifact_sha256.casefold(),
        source_image_pipeline_id=image_pipeline_id,
        inverse_conversion_calibration_reference=calibration.calibration_reference,
        signal_unit=IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT,
        detector_calibration_state_reference=detector_calibration_state_reference,
        flat_field_correction_reference=flat_field_correction_reference,
        flat_field_correction_applied=flat_field_correction_applied,
        exposure_setting_reference=exposure_setting_reference,
    )
