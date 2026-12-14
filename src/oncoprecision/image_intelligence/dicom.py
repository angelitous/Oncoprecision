from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal
import hashlib
import math

import numpy as np

from .models import ImageFrame, ImageMetadata, ImageProvenance


class DicomValidationError(ValueError):
    """A DICOM input failed a structural, modality or pixel-decoding gate."""


@dataclass(frozen=True)
class DicomReadPolicy:
    allowed_modalities: tuple[str, ...] = ("MG",)
    require_modality: bool = True
    allow_missing_preamble: bool = True
    source_kind: Literal["dicom", "synthetic"] = "dicom"
    allow_multiframe: bool = False
    maximum_file_bytes: int = 2_000_000_000


def _optional_float(dataset: object, tag: str) -> float | None:
    value = dataset.get(tag)  # type: ignore[attr-defined]
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _pixel_spacing(dataset: object) -> tuple[float, float] | None:
    value = dataset.get("PixelSpacing")  # type: ignore[attr-defined]
    if value is None:
        return None
    try:
        spacing = tuple(float(item) for item in value)
    except (TypeError, ValueError):
        return None
    if len(spacing) != 2 or any(not math.isfinite(x) or x <= 0 for x in spacing):
        return None
    return spacing[0], spacing[1]


def read_dicom(
    path: str | Path,
    policy: DicomReadPolicy | None = None,
) -> ImageFrame:
    """Read one mammography DICOM frame without VOI, rescale or display transformations.

    The original stored-pixel matrix is retained. Patient/study identifiers and private
    tags are deliberately not copied to the returned object or diagnostic messages.
    """
    policy = policy or DicomReadPolicy()
    source = Path(path)
    if not source.is_file():
        raise DicomValidationError("DICOM source is not a readable file")

    size = source.stat().st_size
    if size < 8 or size > policy.maximum_file_bytes:
        raise DicomValidationError("DICOM file size is outside the configured safety limits")

    digest = hashlib.sha256()
    with source.open("rb") as stream:
        header = stream.read(132)
        digest.update(header)
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)

    has_part10_preamble = (
        len(header) >= 132 and header[:128] == b"\x00" * 128 and header[128:132] == b"DICM"
    )
    if not has_part10_preamble and not policy.allow_missing_preamble:
        raise DicomValidationError("DICOM Part 10 preamble is absent")

    try:
        import pydicom
    except ImportError as exc:
        raise DicomValidationError("pydicom is required to decode DICOM inputs") from exc

    try:
        dataset = pydicom.dcmread(str(source), force=not has_part10_preamble)
    except Exception as exc:
        raise DicomValidationError("DICOM parser rejected the input") from exc

    warnings: list[str] = []
    if not has_part10_preamble:
        warnings.append("DICOM_MISSING_PREAMBLE_ACCEPTED")

    modality = str(dataset.get("Modality", "")).strip().upper()
    if policy.require_modality and not modality:
        raise DicomValidationError("Required DICOM Modality attribute is missing")
    if modality and modality not in policy.allowed_modalities:
        raise DicomValidationError("DICOM Modality is outside the configured mammography policy")

    for tag in ("SOPClassUID", "SOPInstanceUID", "Rows", "Columns", "BitsStored", "PixelData"):
        if tag not in dataset:
            raise DicomValidationError("A required DICOM image attribute is missing")

    file_meta = getattr(dataset, "file_meta", None)
    transfer_syntax = getattr(file_meta, "TransferSyntaxUID", None) if file_meta else None
    if not transfer_syntax:
        raise DicomValidationError("Transfer Syntax UID is missing; pixel decoding is unsafe")

    rows = int(dataset.Rows)
    columns = int(dataset.Columns)
    frames = int(dataset.get("NumberOfFrames", 1) or 1)
    if rows <= 0 or columns <= 0:
        raise DicomValidationError("DICOM image dimensions are invalid")
    if frames != 1 and not policy.allow_multiframe:
        raise DicomValidationError("Multi-frame mammography is not enabled by this 2D reader")
    if frames != 1:
        raise DicomValidationError("ImageFrame currently accepts only one 2D frame")

    samples_per_pixel = int(dataset.get("SamplesPerPixel", 1) or 1)
    if samples_per_pixel != 1:
        raise DicomValidationError("Only single-sample monochrome mammography is supported")

    photometric = str(dataset.get("PhotometricInterpretation", "")).upper()
    if photometric not in {"MONOCHROME1", "MONOCHROME2"}:
        raise DicomValidationError("Only MONOCHROME1 and MONOCHROME2 inputs are supported")

    if not dataset.get("SOPClassUID"):
        raise DicomValidationError("SOP Class UID is empty")

    try:
        pixels = np.asarray(dataset.pixel_array)
    except Exception as exc:
        raise DicomValidationError(
            "Pixel data could not be decoded; verify transfer syntax and codec availability"
        ) from exc

    if pixels.ndim != 2 or pixels.shape != (rows, columns):
        raise DicomValidationError("Decoded pixel matrix does not match the declared 2D dimensions")
    if pixels.size == 0 or not np.issubdtype(pixels.dtype, np.integer):
        raise DicomValidationError("Decoded mammography pixels must be a non-empty integer matrix")

    spacing = _pixel_spacing(dataset)
    if spacing is None:
        warnings.append("PIXEL_SPACING_MISSING_OR_INVALID")
    else:
        warnings.append("PIXEL_SPACING_DICOM_REPORTED_NOT_PHANTOM_VERIFIED")

    metadata = ImageMetadata(
        modality=modality or "UNKNOWN",
        rows=rows,
        columns=columns,
        photometric_interpretation=photometric,
        bits_stored=int(dataset.BitsStored),
        pixel_spacing_mm=spacing,
        laterality=str(dataset.get("ImageLaterality") or dataset.get("Laterality") or "").strip()
        or None,
        view_position=str(dataset.get("ViewPosition") or "").strip() or None,
        manufacturer=str(dataset.get("Manufacturer") or "").strip() or None,
        rescale_slope=_optional_float(dataset, "RescaleSlope") or 1.0,
        rescale_intercept=_optional_float(dataset, "RescaleIntercept") or 0.0,
        exposure_mas=_optional_float(dataset, "Exposure"),
        exposure_time_ms=_optional_float(dataset, "ExposureTime"),
        kvp=_optional_float(dataset, "KVP"),
        transfer_syntax_uid=str(transfer_syntax),
        number_of_frames=frames,
    )
    return ImageFrame(
        pixels=pixels,
        metadata=metadata,
        provenance=ImageProvenance(
            source_kind=policy.source_kind,
            source_label=("synthetic_dicom_fixture" if policy.source_kind == "synthetic" else "local_dicom"),
            source_sha256=digest.hexdigest(),
        ),
        source_warnings=tuple(warnings),
    )
