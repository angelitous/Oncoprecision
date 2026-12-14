"""Descriptive image profiling; no tissue classification or destructive normalization."""
import numpy as np
from oncoprecision.contracts import ImageMetadata, ImageProfile


def _stored_code_bounds(metadata: ImageMetadata, dtype: np.dtype) -> tuple[int, int] | None:
    if metadata.bits_stored is None or metadata.pixel_representation not in (0, 1):
        if np.issubdtype(dtype, np.integer):
            info = np.iinfo(dtype)
            return int(info.min), int(info.max)
        return None
    if metadata.pixel_representation == 0:
        return 0, (1 << metadata.bits_stored) - 1
    return -(1 << (metadata.bits_stored - 1)), (1 << (metadata.bits_stored - 1)) - 1


def profile_image(pixels: np.ndarray, metadata: ImageMetadata | None = None) -> ImageProfile:
    array = np.asarray(pixels)
    if array.ndim != 2 or array.size == 0:
        raise ValueError("Expected a non-empty 2D image.")
    if not np.issubdtype(array.dtype, np.number):
        raise TypeError("Pixels must be numeric.")
    finite = np.isfinite(array)
    if not finite.all():
        raise ValueError("Profiling requires finite pixel values.")
    values = array.astype(np.float64, copy=False)
    q = np.percentile(values, [1, 25, 50, 75, 99])
    info = metadata or ImageMetadata()
    counts, edges = np.histogram(values, bins=32)
    bounds = _stored_code_bounds(info, array.dtype)
    if bounds is None:
        clipping = "UNKNOWN"
        lower_fraction = upper_fraction = 0.0
    else:
        lower, upper = bounds
        lower_fraction = float(np.count_nonzero(values == lower) / values.size)
        upper_fraction = float(np.count_nonzero(values == upper) / values.size)
        clipping = "POTENTIAL" if lower_fraction > 0 or upper_fraction > 0 else "NOT_OBSERVED"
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
        observed_dynamic_range=float(values.max() - values.min()),
        is_constant=bool(values.max() == values.min()),
        histogram_counts=tuple(int(v) for v in counts),
        histogram_edges=tuple(float(v) for v in edges),
        clipping_potential=clipping,
        lower_code_value_fraction=lower_fraction,
        upper_code_value_fraction=upper_fraction,
    )
