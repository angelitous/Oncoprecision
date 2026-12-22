"""Strict 2D digital mammography reader with explicit acquisition support states."""
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
import numpy as np
import pydicom
from pydicom.dataset import Dataset
from pydicom.uid import UID
from oncoprecision.contracts import ImageMetadata


DIGITAL_MAMMOGRAPHY_2D_SOP_CLASSES = frozenset({
    "1.2.840.10008.5.1.4.1.1.1.2",    # For Presentation
    "1.2.840.10008.5.1.4.1.1.1.2.1",  # For Processing
})
BREAST_TOMOSYNTHESIS_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.13.1.3"
BREAST_PROJECTION_SOP_CLASSES = frozenset({
    "1.2.840.10008.5.1.4.1.1.13.1.4",  # For Presentation
    "1.2.840.10008.5.1.4.1.1.13.1.5",  # For Processing
})


class AcquisitionSupport(StrEnum):
    MAMMOGRAPHY_2D = "MAMMOGRAPHY_2D"
    DBT_NOT_SUPPORTED = "DBT_NOT_SUPPORTED"
    BREAST_PROJECTION_SET_NOT_SUPPORTED = "BREAST_PROJECTION_SET_NOT_SUPPORTED"
    MULTIFRAME_NOT_SUPPORTED = "MULTIFRAME_NOT_SUPPORTED"
    PRESENTATION_OBJECT = "PRESENTATION_OBJECT"
    DERIVED_IMAGE_UNSUPPORTED = "DERIVED_IMAGE_UNSUPPORTED"
    UNSUPPORTED_SOP_CLASS = "UNSUPPORTED_SOP_CLASS"


class DicomReadError(ValueError):
    """DICOM object is invalid or outside the supported AIME baseline scope."""

    def __init__(self, message: str, code: str = "DICOM_INVALID") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DicomImage:
    pixels: np.ndarray
    metadata: ImageMetadata
    acquisition_support: AcquisitionSupport
    source_file_sha256: str
    _transform_context: Dataset = field(repr=False, compare=False)


def _text(ds: Dataset, key: str) -> str | None:
    value = getattr(ds, key, None)
    result = "" if value is None else str(value).strip()
    return result or None


def _number(ds: Dataset, key: str) -> float | None:
    value = getattr(ds, key, None)
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def _integer(ds: Dataset, key: str) -> int | None:
    value = getattr(ds, key, None)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_tuple(ds: Dataset, key: str) -> tuple[float, ...]:
    value = getattr(ds, key, None)
    if value is None:
        return ()
    try:
        return tuple(float(v) for v in value)
    except (TypeError, ValueError):
        try:
            return (float(value),)
        except (TypeError, ValueError):
            return ()


def _pair(ds: Dataset, key: str, cast: Any = float) -> tuple[Any, Any] | None:
    value = getattr(ds, key, None)
    if value is None:
        return None
    try:
        if len(value) != 2:
            return None
        result = (cast(value[0]), cast(value[1]))
        if cast is float and not all(np.isfinite(v) for v in result):
            return None
        return result
    except (TypeError, ValueError, IndexError):
        return None


def _classify(sop_class_uid: str, modality: str | None, frame_count: int,
              image_type: tuple[str, ...]) -> AcquisitionSupport:
    if sop_class_uid == BREAST_TOMOSYNTHESIS_SOP_CLASS:
        return AcquisitionSupport.DBT_NOT_SUPPORTED
    if sop_class_uid in BREAST_PROJECTION_SOP_CLASSES:
        return AcquisitionSupport.BREAST_PROJECTION_SET_NOT_SUPPORTED
    if frame_count > 1:
        return AcquisitionSupport.MULTIFRAME_NOT_SUPPORTED
    if sop_class_uid.startswith("1.2.840.10008.5.1.4.1.1.11."):
        return AcquisitionSupport.PRESENTATION_OBJECT
    if "DERIVED" in image_type and sop_class_uid in DIGITAL_MAMMOGRAPHY_2D_SOP_CLASSES:
        return AcquisitionSupport.DERIVED_IMAGE_UNSUPPORTED
    if sop_class_uid in DIGITAL_MAMMOGRAPHY_2D_SOP_CLASSES and modality == "MG":
        return AcquisitionSupport.MAMMOGRAPHY_2D
    return AcquisitionSupport.UNSUPPORTED_SOP_CLASS


def _transform_context(ds: Dataset) -> Dataset:
    """Copy only non-identifying grayscale-transform attributes needed by pydicom."""
    safe = Dataset()
    for name in (
        "ModalityLUTSequence", "RescaleSlope", "RescaleIntercept", "RescaleType",
        "VOILUTSequence", "WindowCenter", "WindowWidth", "VOILUTFunction",
        "PhotometricInterpretation", "BitsStored", "PixelRepresentation",
    ):
        if hasattr(ds, name):
            setattr(safe, name, deepcopy(getattr(ds, name)))
    return safe


def _sha256_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _text_tuple(ds: Dataset, key: str) -> tuple[str, ...]:
    value = getattr(ds, key, None)
    if value is None:
        return ()
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def _integer_tuple(ds: Dataset, key: str) -> tuple[int, ...]:
    value = getattr(ds, key, None)
    if value is None:
        return ()
    try:
        return tuple(int(item) for item in value)
    except (TypeError, ValueError):
        try:
            return (int(value),)
        except (TypeError, ValueError):
            return ()


def _code_tuple(ds: Dataset, key: str) -> tuple[str | None, str | None, str | None] | None:
    sequence = getattr(ds, key, None)
    if not sequence:
        return None
    item = sequence[0]
    return (
        _text(item, "CodeValue") or _text(item, "LongCodeValue") or _text(item, "URNCodeValue"),
        _text(item, "CodingSchemeDesignator"),
        _text(item, "CodeMeaning"),
    )


def _code_tuples(ds: Dataset, key: str) -> tuple[tuple[str | None, str | None, str | None], ...]:
    sequence = getattr(ds, key, None)
    if not sequence:
        return ()
    result = []
    for item in sequence:
        result.append((
            _text(item, "CodeValue") or _text(item, "LongCodeValue") or _text(item, "URNCodeValue"),
            _text(item, "CodingSchemeDesignator"),
            _text(item, "CodeMeaning"),
        ))
    return tuple(result)


def _metadata(ds: Dataset, sop_class_uid: str, transfer_syntax_uid: str) -> ImageMetadata:
    spacing = _pair(ds, "PixelSpacing")
    imager_spacing = _pair(ds, "ImagerPixelSpacing")
    pixel_aspect = _pair(ds, "PixelAspectRatio", int)
    transfer_syntax = UID(transfer_syntax_uid)
    view_code = _code_tuple(ds, "ViewCodeSequence")
    return ImageMetadata(
        modality=_text(ds, "Modality"),
        sop_class_uid=sop_class_uid,
        transfer_syntax_uid=transfer_syntax_uid,
        transfer_syntax_name=transfer_syntax.name,
        transfer_syntax_compressed=bool(transfer_syntax.is_compressed),
        manufacturer=_text(ds, "Manufacturer"),
        manufacturer_model_name=_text(ds, "ManufacturerModelName"),
        software_versions=tuple(str(v) for v in getattr(ds, "SoftwareVersions", ())),
        image_type=tuple(str(v) for v in getattr(ds, "ImageType", ())),
        view_position=_text(ds, "ViewPosition"),
        laterality=_text(ds, "ImageLaterality") or _text(ds, "Laterality"),
        rows=_integer(ds, "Rows"),
        columns=_integer(ds, "Columns"),
        bits_allocated=_integer(ds, "BitsAllocated"),
        bits_stored=_integer(ds, "BitsStored"),
        high_bit=_integer(ds, "HighBit"),
        pixel_representation=_integer(ds, "PixelRepresentation"),
        samples_per_pixel=_integer(ds, "SamplesPerPixel"),
        pixel_spacing_mm=spacing,
        imager_pixel_spacing_mm=imager_spacing,
        pixel_aspect_ratio=pixel_aspect,
        photometric_interpretation=_text(ds, "PhotometricInterpretation"),
        pixel_padding_value=_integer(ds, "PixelPaddingValue"),
        pixel_padding_range_limit=_integer(ds, "PixelPaddingRangeLimit"),
        number_of_frames=_integer(ds, "NumberOfFrames") or 1,
        rescale_slope=_number(ds, "RescaleSlope"),
        rescale_intercept=_number(ds, "RescaleIntercept"),
        modality_lut_present=bool(getattr(ds, "ModalityLUTSequence", None)),
        voi_lut_present=bool(getattr(ds, "VOILUTSequence", None)),
        window_center=_float_tuple(ds, "WindowCenter"),
        window_width=_float_tuple(ds, "WindowWidth"),
        image_orientation_patient=_float_tuple(ds, "ImageOrientationPatient") or None,
        image_position_patient=_float_tuple(ds, "ImagePositionPatient") or None,
        acquisition_date_present=hasattr(ds, "AcquisitionDate") or hasattr(ds, "AcquisitionDateTime"),
        private_tags_present=any(tag.is_private for tag in ds.keys()),
        burned_in_annotation=_text(ds, "BurnedInAnnotation"),
        positioner_type=_text(ds, "PositionerType"),
        distance_source_to_detector_mm=_number(ds, "DistanceSourceToDetector"),
        distance_source_to_patient_mm=_number(ds, "DistanceSourceToPatient"),
        positioner_primary_angle_deg=_number(ds, "PositionerPrimaryAngle"),
        positioner_primary_angle_direction=_text(ds, "PositionerPrimaryAngleDirection"),
        positioner_secondary_angle_deg=_number(ds, "PositionerSecondaryAngle"),
        detector_primary_angle_deg=_number(ds, "DetectorPrimaryAngle"),
        detector_secondary_angle_deg=_number(ds, "DetectorSecondaryAngle"),
        view_code_value=None if view_code is None else view_code[0],
        view_code_scheme=None if view_code is None else view_code[1],
        view_code_meaning=None if view_code is None else view_code[2],
        view_modifier_codes=_code_tuples(ds, "ViewModifierCodeSequence"),
        partial_view=_text(ds, "PartialView"),
        breast_implant_present=_text(ds, "BreastImplantPresent"),
        body_part_thickness_mm=_number(ds, "BodyPartThickness"),
        compression_force_n=_number(ds, "CompressionForce"),
        compression_pressure_kpa=_number(ds, "CompressionPressure"),
        compression_contact_area_mm2=_number(ds, "CompressionContactArea"),
        kvp=_number(ds, "KVP"),
        xray_tube_current_ma=_number(ds, "XRayTubeCurrent"),
        xray_tube_current_ua=_number(ds, "XRayTubeCurrentInuA"),
        exposure_time_ms=_number(ds, "ExposureTime"),
        exposure_time_us=_number(ds, "ExposureTimeInuS"),
        exposure_mas=_number(ds, "Exposure"),
        exposure_uas=_number(ds, "ExposureInuAs"),
        exposure_control_mode=_text(ds, "ExposureControlMode"),
        exposure_status=_text(ds, "ExposureStatus"),
        focal_spots_mm=_float_tuple(ds, "FocalSpots"),
        anode_target_material=_text(ds, "AnodeTargetMaterial"),
        filter_type=_text(ds, "FilterType"),
        filter_materials=_text_tuple(ds, "FilterMaterial"),
        exposure_index=_number(ds, "ExposureIndex"),
        target_exposure_index=_number(ds, "TargetExposureIndex"),
        deviation_index=_number(ds, "DeviationIndex"),
        detector_type=_text(ds, "DetectorType"),
        detector_configuration=_text(ds, "DetectorConfiguration"),
        detector_mode=_text(ds, "DetectorMode"),
        detector_manufacturer_name=_text(ds, "DetectorManufacturerName"),
        detector_manufacturer_model_name=_text(ds, "DetectorManufacturerModelName"),
        detector_conditions_nominal_flag=_text(ds, "DetectorConditionsNominalFlag"),
        detector_temperature_c=_number(ds, "DetectorTemperature"),
        detector_binning=_integer_tuple(ds, "DetectorBinning"),
    )


def read_dicom(path: str | Path, require_mammography: bool = True) -> DicomImage:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    try:
        ds = pydicom.dcmread(str(source), force=False)
    except Exception as exc:
        raise DicomReadError(
            f"DICOM parsing failed ({type(exc).__name__}).", "DICOM_PARSE_FAILED"
        ) from exc

    file_meta = getattr(ds, "file_meta", None)
    transfer_syntax_uid = _text(file_meta, "TransferSyntaxUID") if file_meta is not None else None
    media_sop_class = _text(file_meta, "MediaStorageSOPClassUID") if file_meta is not None else None
    media_sop_instance = _text(file_meta, "MediaStorageSOPInstanceUID") if file_meta is not None else None
    sop_class_uid = _text(ds, "SOPClassUID")
    sop_instance_uid = _text(ds, "SOPInstanceUID")
    if not all((
        transfer_syntax_uid,
        media_sop_class,
        media_sop_instance,
        sop_class_uid,
        sop_instance_uid,
    )):
        raise DicomReadError(
            "Required Part 10 file-meta or dataset SOP identity attributes are missing.",
            "DICOM_HEADER_INCOMPLETE",
        )
    if media_sop_class != sop_class_uid:
        raise DicomReadError("Media Storage and dataset SOP Class UIDs disagree.", "DICOM_UID_MISMATCH")
    if media_sop_instance != sop_instance_uid:
        raise DicomReadError(
            "Media Storage and dataset SOP Instance UIDs disagree.",
            "DICOM_UID_MISMATCH",
        )

    raw_frame_count = getattr(ds, "NumberOfFrames", None)
    if raw_frame_count is None:
        frames = 1
    else:
        try:
            frames = int(raw_frame_count)
        except (TypeError, ValueError, OverflowError) as exc:
            raise DicomReadError(
                "NumberOfFrames must be a positive integer when present.",
                "FRAME_COUNT_INVALID",
            ) from exc
        if frames < 1:
            raise DicomReadError(
                "NumberOfFrames must be a positive integer when present.",
                "FRAME_COUNT_INVALID",
            )
    image_type = tuple(str(v) for v in getattr(ds, "ImageType", ()))
    support = _classify(sop_class_uid, _text(ds, "Modality"), frames, image_type)
    if support is not AcquisitionSupport.MAMMOGRAPHY_2D:
        reason = {
            AcquisitionSupport.DBT_NOT_SUPPORTED: "DBT is recognized but not supported by the 2D reader.",
            AcquisitionSupport.BREAST_PROJECTION_SET_NOT_SUPPORTED: (
                "Breast Projection X-Ray Image is a separate image-set IOD; "
                "it is not accepted by the traditional single-image 2D mammography path."
            ),
            AcquisitionSupport.MULTIFRAME_NOT_SUPPORTED: "Multiframe DICOM is recognized but not supported; no frame is discarded.",
            AcquisitionSupport.PRESENTATION_OBJECT: "Presentation-state objects are not image instances for this reader.",
            AcquisitionSupport.DERIVED_IMAGE_UNSUPPORTED: "Derived mammography objects require a separate interpretation policy.",
            AcquisitionSupport.UNSUPPORTED_SOP_CLASS: "SOP Class/Modality is outside supported 2D digital mammography.",
        }[support]
        raise DicomReadError(reason, support.value)

    if "PixelData" not in ds:
        raise DicomReadError("Supported mammography object has no PixelData.", "PIXEL_DATA_MISSING")
    rows, columns = _integer(ds, "Rows"), _integer(ds, "Columns")
    bits_allocated, bits_stored = _integer(ds, "BitsAllocated"), _integer(ds, "BitsStored")
    high_bit, pixel_representation = _integer(ds, "HighBit"), _integer(ds, "PixelRepresentation")
    samples = _integer(ds, "SamplesPerPixel")
    photometric = _text(ds, "PhotometricInterpretation")

    if not rows or not columns or rows < 1 or columns < 1:
        raise DicomReadError("Rows and Columns must be positive.", "PIXEL_DIMENSIONS_INVALID")
    if bits_allocated not in (8, 16):
        raise DicomReadError("Baseline AIME supports BitsAllocated of 8 or 16.", "PIXEL_ENCODING_UNSUPPORTED")
    if bits_stored is None or not 1 <= bits_stored <= bits_allocated:
        raise DicomReadError("BitsStored is inconsistent with BitsAllocated.", "PIXEL_ENCODING_INVALID")
    if high_bit != bits_stored - 1:
        raise DicomReadError("HighBit must equal BitsStored - 1.", "PIXEL_ENCODING_INVALID")
    if pixel_representation not in (0, 1):
        raise DicomReadError("PixelRepresentation must be 0 (unsigned) or 1 (signed).", "PIXEL_ENCODING_INVALID")
    if samples != 1:
        raise DicomReadError("Only single-sample grayscale images are supported.", "PIXEL_SAMPLES_UNSUPPORTED")
    if photometric not in ("MONOCHROME1", "MONOCHROME2"):
        raise DicomReadError("Only MONOCHROME1 and MONOCHROME2 are supported.", "PHOTOMETRIC_UNSUPPORTED")

    try:
        pixels = np.asarray(ds.pixel_array)
    except Exception as exc:
        raise DicomReadError(
            "PixelData decoding failed; transfer syntax or decoder may be unsupported.",
            "PIXEL_DECODE_FAILED",
        ) from exc
    if pixels.ndim != 2:
        raise DicomReadError(f"Expected a 2D matrix; received ndim={pixels.ndim}.", "PIXEL_DIMENSIONS_INVALID")
    if pixels.shape != (rows, columns):
        raise DicomReadError("Decoded pixel dimensions disagree with Rows/Columns.", "PIXEL_DIMENSIONS_MISMATCH")
    if pixel_representation == 1 and not np.issubdtype(pixels.dtype, np.signedinteger):
        raise DicomReadError("Signed PixelRepresentation did not decode to a signed integer array.", "PIXEL_SIGN_ERROR")
    if pixel_representation == 0 and np.issubdtype(pixels.dtype, np.signedinteger):
        if np.any(pixels < 0):
            raise DicomReadError("Unsigned PixelRepresentation decoded negative values.", "PIXEL_SIGN_ERROR")

    pixels = np.ascontiguousarray(pixels)
    pixels.setflags(write=False)
    meta = _metadata(ds, sop_class_uid, transfer_syntax_uid)
    return DicomImage(
        pixels=pixels,
        metadata=meta,
        acquisition_support=support,
        source_file_sha256=_sha256_file(source),
        _transform_context=_transform_context(ds),
    )
