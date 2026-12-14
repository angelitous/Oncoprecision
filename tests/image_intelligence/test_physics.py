from __future__ import annotations

import numpy as np
import pytest

from oncoprecision.image_intelligence.physics import (
    calculate_dqe,
    detector_response,
    flat_field_uniformity,
    mtf_slanted_edge,
    noise_power_spectrum,
)
from oncoprecision.image_intelligence.uncertainty import (
    UncertaintyComponent,
    combine_uncertainty,
)


def test_flat_field_uniformity_is_zero_for_uniform_synthetic_phantom():
    field = np.full((128, 128), 1200.0, dtype=np.float32)
    result = flat_field_uniformity(field)
    assert result.value == pytest.approx(0.0)
    assert result.evidence_class == "SYNTHETIC"


def test_flat_field_uniformity_detects_spatial_nonuniformity():
    field = np.full((128, 128), 1000.0, dtype=np.float32)
    field[:, 96:] = 850.0
    result = flat_field_uniformity(field)
    assert result.value > 0


def test_nps_requires_physical_pixel_spacing_and_returns_nonnegative_spectrum():
    rng = np.random.default_rng(42)
    field = 1000 + rng.normal(0, 12, size=(128, 128))
    with pytest.raises(ValueError, match="Pixel spacing"):
        noise_power_spectrum(field)
    result = noise_power_spectrum(field, pixel_spacing_mm=(0.1, 0.1))
    assert result.nps_2d.shape == field.shape
    assert np.all(result.nps_2d >= 0)
    assert result.radial_frequency_cycles_mm.size > 0


def test_response_curve_recovers_linear_slope():
    exposures = [1.0, 2.0, 3.0, 4.0]
    fields = [np.full((64, 64), 10.0 + 5.0 * value) for value in exposures]
    result = detector_response(exposures, fields)
    assert result["slope"].value == pytest.approx(5.0)
    assert result["r_squared"] == pytest.approx(1.0)


def test_slanted_edge_mtf_returns_physical_frequency_curve():
    rows, columns = np.mgrid[:256, :256]
    edge = np.where(columns > 100 + 0.08 * rows, 1000.0, 100.0)
    result = mtf_slanted_edge(edge, pixel_spacing_mm=(0.1, 0.1))
    assert len(result["frequencies_cycles_mm"]) > 5
    assert result["evidence_class"] == "SYNTHETIC"
    assert result["nyquist_cycles_mm"] == pytest.approx(5.0)


def test_dqe_requires_positive_calibrated_incident_fluence():
    with pytest.raises(ValueError, match="positive"):
        calculate_dqe(
            [0.0, 1.0],
            [1.0, 0.5],
            [10.0, 8.0],
            mean_signal=100.0,
            incident_quanta_per_mm2=0.0,
            calibration_uncertainty_fraction=0.05,
            evidence_class="SYNTHETIC",
        )
    result = calculate_dqe(
        [0.0, 1.0],
        [1.0, 0.5],
        [10.0, 8.0],
        mean_signal=100.0,
        incident_quanta_per_mm2=1000.0,
        calibration_uncertainty_fraction=0.05,
        evidence_class="REAL_IMAGE_UNVERIFIED_PHYSICS",
    )
    assert result["calibration_supplied"] is True
    assert result["status"] == "CALCULATED_REQUIRES_PROTOCOL_REVIEW"


def test_uncertainty_uses_root_sum_square_with_sensitivity_coefficients():
    result = combine_uncertainty(
        10.0,
        "mm",
        [
            UncertaintyComponent("pixel_spacing", 0.1, 10.0, "phantom_calibration"),
            UncertaintyComponent("edge_fit", 0.2, 1.0, "repeatability"),
        ],
        evidence_class="SYNTHETIC",
        method="first_order_gum",
    )
    assert result.standard_uncertainty == pytest.approx(np.sqrt(1.04))
    assert result.expanded_uncertainty == pytest.approx(2 * np.sqrt(1.04))
