"""Single-frame DICOM reader with a PHI-minimized metadata return type."""
from dataclasses import dataclass
from pathlib import Path
import numpy as np
import pydicom
from pydicom.dataset import Dataset
from oncoprecision.contracts import ImageMetadata


class DicomReadError(ValueError):
    """DICOM object is invalid or outside supported baseline scope."""


@dataclass(frozen=True)
class DicomImage:
    pixels: np.ndarray
    metadata: ImageMetadata


def _text(ds: Dataset, key: str) -> str | None:
    value = getattr(ds, key, None)
    result = "" if value is None else str(value).strip()
    return result or None


def _integer(ds: Dataset, key: str) -> int | None:
    value = getattr(ds, key, None)
    return None if value is None else int(value)


def _metadata(ds: Dataset) -> ImageMetadata:
    spacing = getattr(ds, "PixelSpacing", None)
    try:
        pixel_spacing = (float(spacing[0]), float(spacing[1])) if spacing is not None else None
    except (TypeError, ValueError, IndexError):
        pixel_spacing = None
    return ImageMetadata(
        modality=_text(ds, "Modality"), manufacturer=_text(ds, "Manufacturer"),
        manufacturer_model_name=_text(ds, "ManufacturerModelName"),
        image_type=tuple(str(v) for v in getattr(ds, "ImageType", ())),
        view_position=_text(ds, "ViewPosition"),
        laterality=_text(ds, "ImageLaterality") or _text(ds, "Laterality"),
        rows=_integer(ds, "Rows"), columns=_integer(ds, "Columns"),
        bits_allocated=_integer(ds, "BitsAllocated"), bits_stored=_integer(ds, "BitsStored"),
        high_bit=_integer(ds, "HighBit"), pixel_spacing_mm=pixel_spacing,
        photometric_interpretation=_text(ds, "PhotometricInterpretation"),
        number_of_frames=_integer(ds, "NumberOfFrames") or 1,
    )


def read_dicom(path: str | Path, require_mammography: bool = True) -> DicomImage:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    try:
        ds = pydicom.dcmread(str(source), force=False)
    except Exception as exc:
        raise DicomReadError(f"DICOM parsing failed: {type(exc).__name__}") from exc
    if "PixelData" not in ds:
        raise DicomReadError("DICOM object has no PixelData.")
    meta = _metadata(ds)
    if require_mammography and meta.modality != "MG":
        raise DicomReadError("Expected Modality=MG.")
    if meta.number_of_frames != 1:
        raise DicomReadError("Multiframe/DBT is not supported; no silent frame selection.")
    try:
        pixels = np.asarray(ds.pixel_array)
    except Exception as exc:
        raise DicomReadError("PixelData decoding failed; required codec may be unavailable.") from exc
    if pixels.ndim != 2:
        raise DicomReadError(f"Expected a 2D matrix; received ndim={pixels.ndim}.")
    if meta.rows is not None and meta.rows != pixels.shape[0]:
        raise DicomReadError("Decoded rows do not match DICOM Rows.")
    if meta.columns is not None and meta.columns != pixels.shape[1]:
        raise DicomReadError("Decoded columns do not match DICOM Columns.")
    return DicomImage(pixels=pixels, metadata=meta)
