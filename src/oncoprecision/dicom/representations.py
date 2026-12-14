"""Versioned, non-destructive DICOM pixel representations."""
from dataclasses import dataclass
import hashlib
import numpy as np
from pydicom.pixels import apply_modality_lut, apply_voi_lut
from oncoprecision.dicom.reader import DicomImage


ALGORITHM_VERSION = "1.0.0"


def _array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(tuple(int(v) for v in contiguous.shape)).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


@dataclass(frozen=True)
class PixelRepresentation:
    representation_id: str
    name: str
    input_representation_id: str
    transform_name: str
    parameters: dict[str, object]
    algorithm_version: str
    dtype: str
    shape: tuple[int, int]
    pixel_sha256: str
    potentially_lossy: bool | None
    pixels: np.ndarray


def stored_representation(image: DicomImage) -> PixelRepresentation:
    pixels = np.array(image.pixels, copy=True, order="C")
    pixels.setflags(write=False)
    digest = _array_digest(pixels)
    return PixelRepresentation(
        representation_id=f"stored:{digest[:16]}",
        name="stored_pixel_values_decoded",
        input_representation_id="source_pixel_data",
        transform_name="pydicom_pixel_decode",
        parameters={"transfer_syntax_uid": image.metadata.transfer_syntax_uid,
                    "photometric_interpretation": image.metadata.photometric_interpretation},
        algorithm_version=f"pydicom-{__import__('pydicom').__version__}",
        dtype=str(pixels.dtype),
        shape=tuple(int(v) for v in pixels.shape),
        pixel_sha256=digest,
        potentially_lossy=(None if image.metadata.transfer_syntax_compressed else False),
        pixels=pixels,
    )


def derive_modality_representation(image: DicomImage) -> PixelRepresentation:
    """Apply Modality LUT/Rescale as a derived copy; never modify decoded source pixels."""
    source = np.array(image.pixels, copy=True)
    transformed = np.array(apply_modality_lut(source, image._transform_context), copy=True)
    transformed.setflags(write=False)
    digest = _array_digest(transformed)
    transform_present = image.metadata.modality_lut_present or (
        image.metadata.rescale_slope is not None or image.metadata.rescale_intercept is not None
    )
    return PixelRepresentation(
        representation_id=f"modality:{digest[:16]}",
        name="modality_values",
        input_representation_id=f"stored:{_array_digest(image.pixels)[:16]}",
        transform_name="modality_lut" if image.metadata.modality_lut_present else (
            "rescale" if transform_present else "identity_no_modality_transform"
        ),
        parameters={"rescale_slope": image.metadata.rescale_slope,
                    "rescale_intercept": image.metadata.rescale_intercept,
                    "modality_lut_present": image.metadata.modality_lut_present},
        algorithm_version=f"pydicom-{__import__('pydicom').__version__}",
        dtype=str(transformed.dtype),
        shape=tuple(int(v) for v in transformed.shape),
        pixel_sha256=digest,
        potentially_lossy=False,
        pixels=transformed,
    )


def derive_voi_representation(image: DicomImage, input_representation: PixelRepresentation,
                              index: int = 0) -> PixelRepresentation:
    """Apply a DICOM VOI LUT/window to a modality-domain input as an explicit display derivative."""
    if index < 0:
        raise ValueError("VOI LUT index must be non-negative.")
    if not image.metadata.voi_lut_present and not (
        image.metadata.window_center and image.metadata.window_width
    ):
        raise ValueError("No VOI LUT or WindowCenter/WindowWidth metadata is available.")
    transformed = np.array(
        apply_voi_lut(np.array(input_representation.pixels, copy=True),
                      image._transform_context, index=index),
        copy=True,
    )
    transformed.setflags(write=False)
    digest = _array_digest(transformed)
    return PixelRepresentation(
        representation_id=f"voi:{digest[:16]}",
        name="voi_display_values",
        input_representation_id=input_representation.representation_id,
        transform_name="voi_lut_or_window",
        parameters={"index": index,
                    "voi_lut_present": image.metadata.voi_lut_present,
                    "window_center": image.metadata.window_center,
                    "window_width": image.metadata.window_width,
                    "voi_lut_function": getattr(image._transform_context, "VOILUTFunction", None)},
        algorithm_version=f"pydicom-{__import__('pydicom').__version__}",
        dtype=str(transformed.dtype),
        shape=tuple(int(v) for v in transformed.shape),
        pixel_sha256=digest,
        potentially_lossy=True,
        pixels=transformed,
    )
