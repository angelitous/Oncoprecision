from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .models import ImageFrame
from .uncertainty import Measurement, UncertaintyComponent, combine_uncertainty


@dataclass(frozen=True)
class NPSResult:
    frequencies_x_cycles_mm: np.ndarray
    frequencies_y_cycles_mm: np.ndarray
    nps_2d: np.ndarray
    radial_frequency_cycles_mm: np.ndarray
    radial_nps: np.ndarray
    unit: str
    evidence_class: str


def _image_array(image: ImageFrame | np.ndarray) -> tuple[np.ndarray, str, tuple[float, float] | None]:
    if isinstance(image, ImageFrame):
        return (
            np.asarray(image.pixels, dtype=np.float64),
            image.evidence_class,
            image.metadata.pixel_spacing_mm,
        )
    return np.asarray(image, dtype=np.float64), "SYNTHETIC", None


def flat_field_uniformity(
    image: ImageFrame | np.ndarray,
    *,
    roi_fraction: float = 0.10,
) -> Measurement:
    """Compare mean signal in four corner ROIs and the central ROI of a flat-field image."""
    pixels, evidence, _spacing = _image_array(image)
    if pixels.ndim != 2 or min(pixels.shape) < 40 or not np.isfinite(pixels).all():
        raise ValueError("Uniformity requires a finite 2D flat-field image at least 40x40")
    if not 0.02 <= roi_fraction <= 0.25:
        raise ValueError("roi_fraction must be between 0.02 and 0.25")
    rows, columns = pixels.shape
    rh, cw = max(2, int(rows * roi_fraction)), max(2, int(columns * roi_fraction))
    patches = [
        pixels[:rh, :cw],
        pixels[:rh, -cw:],
        pixels[-rh:, :cw],
        pixels[-rh:, -cw:],
        pixels[
            rows // 2 - rh // 2 : rows // 2 + rh // 2,
            columns // 2 - cw // 2 : columns // 2 + cw // 2,
        ],
    ]
    means = np.asarray([float(np.mean(patch)) for patch in patches])
    denominator = float(np.max(means) + np.min(means))
    if denominator <= 0:
        raise ValueError("Uniformity is undefined for a non-positive mean signal")
    uniformity_percent = 100.0 * float(np.max(means) - np.min(means)) / denominator
    patch_standard_error = float(np.std(means, ddof=1) / np.sqrt(len(means)))
    return combine_uncertainty(
        uniformity_percent,
        "%",
        [UncertaintyComponent("between_roi_mean_variation", patch_standard_error)],
        evidence_class=evidence,
        method="five_roi_flat_field_uniformity_v0",
        limitations=(
            "This five-ROI descriptor is not a protocol-specific acceptance test.",
            "Phantom positioning, exposure, detector mode and calibration must be recorded.",
        ),
    )


def noise_power_spectrum(
    image: ImageFrame | np.ndarray,
    *,
    pixel_spacing_mm: tuple[float, float] | None = None,
) -> NPSResult:
    """Estimate 2D NPS from one ROI using a separable Hann window and mean correction."""
    pixels, evidence, frame_spacing = _image_array(image)
    if pixels.ndim != 2 or min(pixels.shape) < 16 or not np.isfinite(pixels).all():
        raise ValueError("NPS requires a finite 2D ROI of at least 16x16")
    spacing = pixel_spacing_mm or frame_spacing
    if spacing is None:
        raise ValueError("Pixel spacing in mm is required for physical-frequency NPS")
    dy, dx = spacing
    if dy <= 0 or dx <= 0:
        raise ValueError("Pixel spacing must be positive")

    rows, columns = pixels.shape
    window = np.outer(np.hanning(rows), np.hanning(columns))
    window_power = float(np.mean(window**2))
    if window_power <= 0:
        raise ValueError("Window normalization is undefined")
    centered = (pixels - float(np.mean(pixels))) * window
    transform = np.fft.fft2(centered)
    nps = (dx * dy / (rows * columns)) * (np.abs(transform) ** 2) / window_power
    fx = np.fft.fftfreq(columns, d=dx)
    fy = np.fft.fftfreq(rows, d=dy)

    fy_grid, fx_grid = np.meshgrid(fy, fx, indexing="ij")
    radius = np.sqrt(fx_grid**2 + fy_grid**2)
    nyquist = min(0.5 / dx, 0.5 / dy)
    bins = max(8, min(rows, columns) // 2)
    edges = np.linspace(0.0, nyquist, bins + 1)
    radial = np.full(bins, np.nan, dtype=np.float64)
    radial_frequency = (edges[:-1] + edges[1:]) / 2.0
    for index in range(bins):
        selected = (radius >= edges[index]) & (radius < edges[index + 1])
        if np.any(selected):
            radial[index] = float(np.mean(nps[selected]))
    valid = np.isfinite(radial)
    return NPSResult(
        frequencies_x_cycles_mm=fx,
        frequencies_y_cycles_mm=fy,
        nps_2d=nps,
        radial_frequency_cycles_mm=radial_frequency[valid],
        radial_nps=radial[valid],
        unit="raw_pixel_value_squared_mm2",
        evidence_class=evidence,
    )


def detector_response(
    exposure_values: list[float] | np.ndarray,
    flat_fields: list[np.ndarray] | tuple[np.ndarray, ...],
    *,
    evidence_class: str = "SYNTHETIC",
) -> dict[str, object]:
    """Fit mean detector signal against known exposure settings; no dose conversion is implied."""
    x = np.asarray(exposure_values, dtype=np.float64)
    images = [np.asarray(image, dtype=np.float64) for image in flat_fields]
    if x.ndim != 1 or len(x) != len(images) or len(x) < 3:
        raise ValueError("At least three exposure/image pairs are required")
    if not np.isfinite(x).all() or np.any(x <= 0):
        raise ValueError("Exposure values must be positive and finite")
    if any(image.ndim != 2 or not np.isfinite(image).all() for image in images):
        raise ValueError("Each flat field must be a finite 2D image")
    if len({image.shape for image in images}) != 1:
        raise ValueError("All flat-field images must have the same shape")
    y = np.asarray([np.mean(image) for image in images], dtype=np.float64)
    slope, intercept = np.polyfit(x, y, 1)
    predicted = slope * x + intercept
    residual = y - predicted
    ss_res = float(np.sum(residual**2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    slope_se = float(np.sqrt(ss_res / (len(x) - 2) / np.sum((x - np.mean(x)) ** 2)))
    response = combine_uncertainty(
        float(slope),
        "raw_pixel_value_per_exposure_unit",
        [UncertaintyComponent("linear_fit_slope_standard_error", slope_se)],
        evidence_class=evidence_class,
        method="ordinary_least_squares_response_v0",
        limitations=(
            "Exposure units are inherited from the supplied acquisition log.",
            "Linearity does not establish absolute detector calibration or dose accuracy.",
        ),
    )
    return {
        "slope": response,
        "intercept_raw_pixel_value": float(intercept),
        "r_squared": float(r_squared),
        "exposure_values": x.tolist(),
        "mean_signal_values": y.tolist(),
        "residuals": residual.tolist(),
        "evidence_class": evidence_class,
    }


def mtf_slanted_edge(
    edge_image: ImageFrame | np.ndarray,
    *,
    pixel_spacing_mm: tuple[float, float] | None = None,
    edge_axis: str = "vertical",
    oversampling: int = 4,
) -> dict[str, object]:
    """Estimate presampled MTF from a slanted edge; input must be an edge-phantom ROI."""
    pixels, evidence, frame_spacing = _image_array(edge_image)
    spacing = pixel_spacing_mm or frame_spacing
    if spacing is None:
        raise ValueError("DICOM or calibrated phantom pixel spacing is required for MTF")
    if pixels.ndim != 2 or min(pixels.shape) < 32 or not np.isfinite(pixels).all():
        raise ValueError("MTF requires a finite 2D edge ROI at least 32x32")
    if edge_axis not in {"vertical", "horizontal"}:
        raise ValueError("edge_axis must be 'vertical' or 'horizontal'")
    if oversampling < 2 or oversampling > 8:
        raise ValueError("oversampling must be between 2 and 8")

    oriented = pixels if edge_axis == "vertical" else pixels.T
    rows, columns = oriented.shape
    edge_positions = np.argmax(np.abs(np.diff(oriented, axis=1)), axis=1).astype(float) + 0.5
    y = np.arange(rows, dtype=np.float64)
    slope, intercept = np.polyfit(y, edge_positions, 1)
    if abs(slope) < 0.01 or abs(slope) > 0.5:
        raise ValueError("Edge angle is outside the accepted slanted-edge range")
    spacing_mm = spacing[1] if edge_axis == "vertical" else spacing[0]
    signed_distance = (
        np.arange(columns, dtype=np.float64)[None, :]
        - (intercept + slope * y[:, None])
    ) / np.sqrt(1.0 + slope**2)
    signed_distance *= spacing_mm
    bin_width = spacing_mm / oversampling
    bin_index = np.floor((signed_distance - signed_distance.min()) / bin_width).astype(int)
    counts = np.bincount(bin_index.ravel())
    sums = np.bincount(bin_index.ravel(), weights=oriented.ravel())
    valid = counts > 0
    esf = sums[valid] / counts[valid]
    if esf.size < 32:
        raise ValueError("Insufficient oversampled edge-spread samples")
    positions = np.flatnonzero(valid)
    regular_positions = np.arange(positions[0], positions[-1] + 1)
    esf = np.interp(regular_positions, positions, esf)
    line_spread = np.gradient(esf, bin_width)
    window = np.hamming(line_spread.size)
    spectrum = np.abs(np.fft.rfft(line_spread * window))
    if spectrum.size == 0 or spectrum[0] <= 0:
        raise ValueError("MTF normalization failed for the supplied edge ROI")
    mtf = spectrum / spectrum[0]
    frequencies = np.fft.rfftfreq(line_spread.size, d=bin_width)
    nyquist = 0.5 / spacing_mm
    keep = frequencies <= nyquist
    frequencies, mtf = frequencies[keep], mtf[keep]
    crossing = np.flatnonzero(mtf <= 0.5)
    mtf50 = None
    if crossing.size:
        index = int(crossing[0])
        if index > 0:
            x0, x1 = frequencies[index - 1 : index + 1]
            y0, y1 = mtf[index - 1 : index + 1]
            mtf50 = float(x0 + (0.5 - y0) * (x1 - x0) / (y1 - y0))
        else:
            mtf50 = float(frequencies[index])
    return {
        "frequencies_cycles_mm": frequencies.tolist(),
        "mtf": mtf.tolist(),
        "mtf50_cycles_mm": mtf50,
        "nyquist_cycles_mm": nyquist,
        "edge_slope_pixels_per_row": float(slope),
        "edge_axis": edge_axis,
        "evidence_class": evidence,
        "method": "oversampled_slanted_edge_hamming_v0",
        "limitations": [
            "Requires a suitable slanted-edge phantom image and documented ROI.",
            "This implementation has not been cross-validated against a reference MTF implementation.",
            "Pixel spacing must be verified; DICOM-reported spacing alone is not physical calibration.",
        ],
    }


def calculate_dqe(
    frequencies_cycles_mm: list[float] | np.ndarray,
    mtf: list[float] | np.ndarray,
    nps: list[float] | np.ndarray,
    *,
    mean_signal: float,
    incident_quanta_per_mm2: float,
    calibration_uncertainty_fraction: float,
    evidence_class: str,
) -> dict[str, object]:
    """Calculate DQE only when incident fluence calibration is explicitly supplied.

    The input fluence must be traceable to beam quality, spectrum and air-kerma calibration.
    No conversion from DICOM exposure metadata or mAs is performed here.
    """
    frequency = np.asarray(frequencies_cycles_mm, dtype=np.float64)
    mtf_values = np.asarray(mtf, dtype=np.float64)
    nps_values = np.asarray(nps, dtype=np.float64)
    if frequency.ndim != 1 or not (frequency.shape == mtf_values.shape == nps_values.shape):
        raise ValueError("Frequency, MTF and NPS vectors must have matching 1D shapes")
    if frequency.size < 2 or not np.isfinite(frequency).all():
        raise ValueError("At least two finite frequency samples are required")
    if np.any(np.diff(frequency) < 0):
        raise ValueError("Frequency samples must be ordered")
    if not np.isfinite(mtf_values).all() or not np.isfinite(nps_values).all():
        raise ValueError("MTF and NPS values must be finite")
    if np.any(nps_values <= 0) or np.any(mtf_values < 0):
        raise ValueError("NPS must be positive and MTF non-negative")
    if mean_signal <= 0 or incident_quanta_per_mm2 <= 0:
        raise ValueError("Mean signal and calibrated incident fluence must be positive")
    if calibration_uncertainty_fraction < 0:
        raise ValueError("Calibration uncertainty cannot be negative")

    normalized_nps = nps_values / (mean_signal**2)
    dqe_values = (mtf_values**2) / (incident_quanta_per_mm2 * normalized_nps)
    return {
        "frequencies_cycles_mm": frequency.tolist(),
        "dqe": dqe_values.tolist(),
        "evidence_class": evidence_class,
        "incident_quanta_per_mm2": float(incident_quanta_per_mm2),
        "calibration_relative_standard_uncertainty": float(calibration_uncertainty_fraction),
        "calibration_supplied": True,
        "status": "CALCULATED_REQUIRES_PROTOCOL_REVIEW",
        "warnings": (
            ["DQE_ABOVE_ONE_REVIEW_CALIBRATION_AND_NORMALIZATION"]
            if np.any(dqe_values > 1.0)
            else []
        ),
        "limits": [
            "Incident fluence must be calibrated for the beam quality and geometry used.",
            "NPS, MTF and mean signal must use a consistent ROI, detector state and normalization.",
            "A computed curve is not physical validation or a standards-compliance declaration.",
        ],
    }
