"""Strict single-frame mammography DICOM decoding for Module 02.

This decoder preserves the native pixel matrix and stored values. It does not
apply presentation transforms, rescale to 8-bit, resize, or infer anatomy.
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from typing import Any

import numpy as np
import pydicom


MAX_DICOM_BYTES = 512 * 1024 * 1024


@dataclass(frozen=True)
class DecodedDicom:
    pixels: np.ndarray
    metadata: dict[str, Any]
    qc: dict[str, Any]


def _text(ds: pydicom.dataset.Dataset, name: str, default: str = "") -> str:
    value = getattr(ds, name, default)
    if isinstance(value, (list, tuple)):
        return " ".join(str(item) for item in value)
    return str(value).strip() if value is not None else default


def _view(value: str) -> str:
    value = value.strip().upper()
    if value in {"CC", "MLO"}:
        return value
    return "UNKNOWN" if not value else "OTHER"


def _laterality(ds: pydicom.dataset.Dataset) -> str:
    value = _text(ds, "ImageLaterality") or _text(ds, "Laterality")
    value = value.strip().upper()
    return value if value in {"L", "R"} else "UNKNOWN"


def decode_mammography_dicom(payload: bytes) -> DecodedDicom:
    """Decode one uncompressed/decompressible 2D MG DICOM without altering scale."""
    if not isinstance(payload, bytes) or not payload:
        raise ValueError("DICOM payload is empty.")
    if len(payload) > MAX_DICOM_BYTES:
        raise ValueError("DICOM payload exceeds the 512 MiB safety limit.")
    try:
        ds = pydicom.dcmread(BytesIO(payload), force=False)
    except Exception as exc:
        raise ValueError("DICOM parsing failed; file is malformed or has no valid DICOM preamble.") from exc

    if _text(ds, "Modality").upper() != "MG":
        raise ValueError("Only Modality=MG is accepted by the mammography image service.")
    frames = int(getattr(ds, "NumberOfFrames", 1) or 1)
    if frames != 1:
        raise ValueError("MULTIFRAME_OR_DBT_NOT_SUPPORTED")
    declared_rows = int(getattr(ds, "Rows", 0) or 0)
    declared_columns = int(getattr(ds, "Columns", 0) or 0)
    if declared_rows < 1 or declared_columns < 1 or declared_rows * declared_columns > 100_000_000:
        raise ValueError("DICOM_DECLARED_GEOMETRY_INVALID_OR_EXCEEDS_SAFETY_LIMIT")
    if int(getattr(ds, "SamplesPerPixel", 1) or 1) != 1:
        raise ValueError("MULTISAMPLE_DICOM_NOT_SUPPORTED")
    if not hasattr(ds, "PixelData"):
        raise ValueError("DICOM PixelData is missing.")

    try:
        pixels = np.asarray(ds.pixel_array)
    except Exception as exc:
        raise ValueError("DICOM PixelData decode failed; required transfer-syntax codec may be unavailable.") from exc
    if pixels.ndim != 2 or pixels.size == 0:
        raise ValueError("Decoded mammography must be a non-empty 2D pixel array.")
    if pixels.dtype.kind not in {"i", "u"} or not np.isfinite(pixels).all():
        raise ValueError("Decoded DICOM pixels must be finite integer samples.")

    rows, columns = (int(pixels.shape[0]), int(pixels.shape[1]))
    if rows * columns > 100_000_000:
        raise ValueError("Decoded DICOM image exceeds the 100 megapixel safety limit.")
    bits_allocated = int(getattr(ds, "BitsAllocated", pixels.dtype.itemsize * 8))
    bits_stored = int(getattr(ds, "BitsStored", bits_allocated))
    high_bit = int(getattr(ds, "HighBit", bits_stored - 1))
    if not (1 <= bits_stored <= bits_allocated <= 64 and bits_stored - 1 <= high_bit < bits_allocated):
        raise ValueError("DICOM bit-depth metadata is internally inconsistent.")
    photometric = _text(ds, "PhotometricInterpretation").upper()
    if photometric not in {"MONOCHROME1", "MONOCHROME2"}:
        raise ValueError("Unsupported PhotometricInterpretation for 2D mammography.")

    reasons: list[str] = []
    if int(pixels.min()) == int(pixels.max()):
        qc_status = "FAIL"
        reasons.append("CONSTANT_PIXEL_ARRAY")
    else:
        qc_status = "PASS"
    if rows < 128 or columns < 128:
        reasons.append("UNUSUALLY_SMALL_IMAGE_DIMENSIONS")
    view = _view(_text(ds, "ViewPosition"))
    laterality = _laterality(ds)
    if view == "UNKNOWN":
        reasons.append("VIEW_POSITION_UNKNOWN")
    if laterality == "UNKNOWN":
        reasons.append("LATERALITY_UNKNOWN")

    spacing: list[float] | None = None
    try:
        candidate = getattr(ds, "PixelSpacing", None)
        if candidate is not None and len(candidate) == 2:
            parsed = [float(candidate[0]), float(candidate[1])]
            if all(np.isfinite(x) and x > 0 for x in parsed):
                spacing = parsed
    except (TypeError, ValueError):
        spacing = None
    if spacing is None:
        reasons.append("PIXEL_SPACING_MISSING_OR_INVALID")

    burned_in = _text(ds, "BurnedInAnnotation").upper()
    recognizable = _text(ds, "RecognizableVisualFeatures").upper()
    privacy_review_required = False
    if burned_in == "YES":
        reasons.append("BURNED_IN_ANNOTATION_PRESENT")
        privacy_review_required = True
    elif burned_in != "NO":
        reasons.append("BURNED_IN_ANNOTATION_STATUS_UNKNOWN")
    if recognizable == "YES":
        reasons.append("RECOGNIZABLE_VISUAL_FEATURES_PRESENT")
        privacy_review_required = True
    elif recognizable != "NO":
        reasons.append("RECOGNIZABLE_VISUAL_FEATURES_STATUS_UNKNOWN")

    image_type = {str(item).strip().upper() for item in getattr(ds, "ImageType", [])}
    if "DERIVED" in image_type or "SECONDARY" in image_type:
        source_type = "PROCESSED"
    elif "ORIGINAL" in image_type or "PRIMARY" in image_type:
        source_type = "RAW"
    else:
        source_type = "UNKNOWN"
        reasons.append("IMAGE_TYPE_UNKNOWN")

    if privacy_review_required:
        qc_status = "REVIEW_REQUIRED"
    elif qc_status != "FAIL" and reasons:
        qc_status = "WARNING"

    transfer_syntax = ""
    try:
        transfer_syntax = str(ds.file_meta.TransferSyntaxUID)
    except Exception:
        pass

    padding_value = None
    padding_range_limit = None
    try:
        if hasattr(ds, "PixelPaddingValue"):
            padding_value = int(ds.PixelPaddingValue)
        if hasattr(ds, "PixelPaddingRangeLimit"):
            padding_range_limit = int(ds.PixelPaddingRangeLimit)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("DICOM PixelPaddingValue/RangeLimit is invalid.")

    metadata = {
        "modality": "MG",
        "view_position": view,
        "laterality": laterality,
        "source_image_type": source_type,
        "rows": rows,
        "columns": columns,
        "photometric_interpretation": photometric,
        "bits_allocated": bits_allocated,
        "bits_stored": bits_stored,
        "pixel_representation": int(getattr(ds, "PixelRepresentation", 0)),
        "pixel_spacing_row_mm": spacing[0] if spacing else None,
        "pixel_spacing_column_mm": spacing[1] if spacing else None,
        "pixel_spacing_validated": spacing is not None,
        "pixel_spacing_source_tag": "0028,0030" if spacing else None,
        "pixel_padding_value": padding_value,
        "pixel_padding_range_limit": padding_range_limit,
        "transfer_syntax_uid": transfer_syntax,
    }
    return DecodedDicom(
        pixels=np.ascontiguousarray(pixels),
        metadata=metadata,
        qc={"status": qc_status, "reason_codes": reasons},
    )
