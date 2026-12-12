"""Descriptive image profiling; no tissue classification or destructive normalization."""
import numpy as np
from oncoprecision.contracts import ImageMetadata, ImageProfile


def profile_image(pixels: np.ndarray, metadata: ImageMetadata | None = None) -> ImageProfile:
    array = np.asarray(pixels)
    if array.ndim != 2 or array.size == 0:
        raise ValueError("Expected a non-empty 2D image.")
    if not np.issubdtype(array.dtype, np.number):
        raise TypeError("Pixels must be numeric.")
    if not np.isfinite(array).all():
        raise ValueError("Profiling requires finite pixel values.")
    values = array.astype(np.float64, copy=False)
    q = np.percentile(values, [1, 25, 50, 75, 99])
    info = metadata or ImageMetadata()
    return ImageProfile(
        shape=(int(array.shape[0]), int(array.shape[1])), dtype=str(array.dtype),
        minimum=float(values.min()), maximum=float(values.max()), mean=float(values.mean()),
        standard_deviation=float(values.std()),
        percentiles={"p01": float(q[0]), "p25": float(q[1]), "p50": float(q[2]),
                     "p75": float(q[3]), "p99": float(q[4])},
        unique_value_count=int(np.unique(values).size), finite_fraction=1.0,
        pixel_spacing_mm=info.pixel_spacing_mm, manufacturer=info.manufacturer,
        manufacturer_model_name=info.manufacturer_model_name,
        view_position=info.view_position, image_type=info.image_type,
    )
