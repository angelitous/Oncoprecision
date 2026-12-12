import json
from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.nps import (
    DM_PROCESSING,
    NPSAnalysisState,
    NPSTrendRemovalMethod,
    MammographyNPSConfig,
    MammographyNPSExposure,
    analyze_mammography_nps,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource


def make_config(**overrides):
    values = {
        "scanner_profile_id": "scanner-class-nps-test",
        "exposure_level_reference": "reference-exposure-level-01",
        "acquisition_setting_reference": "manual-flatfield-28kv-10mas",
        "detector_calibration_state_reference": "detector-calibration-state-01",
        "flat_field_review_reference": "flat-field-review-record-01",
        "flat_field_correction_reference": "clinical-ffc-pipeline-v1",
        "flat_field_correction_applied": True,
        "linearized_signal_unit": "uGy",
        "operator_reference": "operator-pseudonym-01",
        "analysis_roi_row_start_px": 10,
        "analysis_roi_column_start_px": 10,
        "relative_kerma_tolerance_percent": 2.0,
        "window_size_px": 32,
        "overlap_px": 16,
        "minimum_source_pixel_count": 40_000,
        "trend_removal_method": NPSTrendRemovalMethod.QUADRATIC_2D,
    }
    values.update(overrides)
    return MammographyNPSConfig(**values)


def make_exposures(
    *,
    count=4,
    noise_sd=2.0,
    mean_signal=100.0,
    spacing=(1.0, 1.0),
    add_quadratic_trend=False,
    air_kerma_values=None,
    kerma_source=KermaSource.CALIBRATED_DOSIMETER,
):
    rows = max(100, int(np.ceil(100.0 / spacing[0])))
    columns = max(100, int(np.ceil(100.0 / spacing[1])))
    row, column = np.indices((rows, columns), dtype=np.float64)
    exposures = []
    for index in range(count):
        rng = np.random.default_rng(1729 + index)
        pixels = mean_signal + rng.normal(0.0, noise_sd, size=(rows, columns))
        if mean_signal == 0.0:
            analysis_region = pixels[10:60, 10:60]
            pixels[10:60, 10:60] = analysis_region - np.mean(analysis_region)
        if add_quadratic_trend:
            x = (column - columns / 2.0) / columns
            y = (row - rows / 2.0) / rows
            pixels = pixels + 8.0 * x + 5.0 * y + 12.0 * x * x + 7.0 * x * y
        metadata = ImageMetadata(
            modality="MG",
            sop_class_uid=DM_PROCESSING,
            image_type=("ORIGINAL", "PRIMARY"),
            rows=rows,
            columns=columns,
            number_of_frames=1,
            photometric_interpretation="MONOCHROME2",
            imager_pixel_spacing_mm=spacing,
            manufacturer="Hologic",
            manufacturer_model_name="Selenia Dimensions",
            kvp=28.0,
            exposure_mas=10.0,
            anode_target_material="W",
            filter_type="Rh",
            filter_materials=("Rh",),
            exposure_control_mode="MANUAL",
            detector_type="DIRECT",
            detector_configuration="FULL_FIELD",
        )
        kerma = 50.0 if air_kerma_values is None else air_kerma_values[index]
        exposures.append(MammographyNPSExposure(
            pixels=pixels.astype(np.float32),
            metadata=metadata,
            air_kerma_ugy=kerma,
            kerma_source=kerma_source,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"dosimeter-reading-{index + 1}",
            exposure_setting_reference="manual-flatfield-28kv-10mas",
            image_artifact_reference=f"artifact://flatfield-{index + 1}",
            image_artifact_sha256=f"{index + 1:064x}",
            image_pipeline_id="linearized-clinical-ffc-v1",
            linearized_pixels=True,
            linearization_reference="inverse-response-curve-validation-v1",
            environment_reference=f"environment-log-{index + 1}",
        ))
    return exposures


def test_white_noise_nps_matches_analytic_noise_power_density():
    exposures = make_exposures(noise_sd=2.0, mean_signal=100.0)
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.MEASURED
    assert result.exposure_count == 4
    assert result.roi_count == 16
    assert result.source_pixel_count == 40_000
    assert result.nps_unit == "uGy^2 mm^2"
    assert result.nnps_unit == "mm^2"
    # For spatially white noise, E[NPS] = variance * pixel area.
    # Exclude the lowest spatial-frequency bins affected by detrending.
    central = np.asarray(result.nps_2d)[4:-4, 4:-4]
    assert float(np.mean(central)) == pytest.approx(4.0, rel=0.20)
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_photon_fluence_signal_uses_dimensionally_correct_output_nps_unit():
    result = analyze_mammography_nps(
        make_exposures(noise_sd=0.2, mean_signal=100.0),
        make_config(linearized_signal_unit="photons/mm2"),
    )

    assert result.state is NPSAnalysisState.MEASURED
    assert result.linearized_signal_unit == "photons/mm2"
    assert result.nps_unit == "photons^2/mm^2"
    assert result.nnps_unit == "mm^2"


def test_nnps_is_nps_divided_by_squared_mean_linearized_signal():
    result = analyze_mammography_nps(
        make_exposures(noise_sd=2.0, mean_signal=100.0),
        make_config(),
    )

    nps = np.asarray(result.nps_2d)
    nnps = np.asarray(result.nnps_2d)
    assert result.linearized_signal_mean == pytest.approx(100.0, abs=0.2)
    assert nnps == pytest.approx(nps / result.linearized_signal_mean**2)
    assert result.nnps_horizontal == pytest.approx(
        np.asarray(result.nps_horizontal) / result.linearized_signal_mean**2
    )


def test_quadratic_field_trend_is_removed_before_sub_roi_extraction():
    flat = analyze_mammography_nps(
        make_exposures(add_quadratic_trend=False),
        make_config(),
    )
    trended = analyze_mammography_nps(
        make_exposures(add_quadratic_trend=True),
        make_config(),
    )

    assert flat.state is NPSAnalysisState.MEASURED
    assert trended.state is NPSAnalysisState.MEASURED
    assert np.asarray(trended.nps_2d) == pytest.approx(
        np.asarray(flat.nps_2d),
        rel=0.04,
        abs=1e-8,
    )


def test_serialization_preserves_curve_units_exposure_and_image_provenance():
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(),
    )
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))

    assert payload["interpretation"] == "2D_NPS_AND_AXIS_AVERAGED_NNPS_AT_ONE_EXPOSURE_LEVEL"
    assert payload["dqe_calculated"] is False
    assert payload["equipment_acceptance"] is False
    assert payload["scope"]["exposure_level_reference"] == "reference-exposure-level-01"
    assert payload["scope"]["flat_field_correction_applied"] is True
    assert len(payload["nps_2d"]) == 32
    assert len(payload["nps_2d"][0]) == 32
    assert len(payload["provenance"]) == 4
    assert payload["provenance"][0]["image_artifact_sha256"] == f"{1:064x}"


def test_frequency_axes_use_physical_row_and_column_spacing():
    result = analyze_mammography_nps(
        make_exposures(spacing=(0.5, 1.0)),
        make_config(),
    )

    assert result.state is NPSAnalysisState.MEASURED
    assert result.frequency_row_cycles_per_mm[0] == pytest.approx(-1.0)
    assert result.frequency_column_cycles_per_mm[0] == pytest.approx(-0.5)
    assert result.frequency_horizontal_cycles_per_mm[-1] == pytest.approx(0.46875)
    assert result.frequency_vertical_cycles_per_mm[-1] == pytest.approx(0.9375)


def test_axis_profiles_average_fourteen_lines_excluding_the_axis():
    result = analyze_mammography_nps(make_exposures(), make_config())
    nps = np.asarray(result.nps_2d)
    center = 16
    rows = list(range(center - 7, center)) + list(range(center + 1, center + 8))
    columns = rows

    expected_horizontal = np.mean(nps[rows, :], axis=0)[center:]
    expected_vertical = np.mean(nps[:, columns], axis=1)[center:]
    assert result.nps_horizontal == pytest.approx(expected_horizontal)
    assert result.nps_vertical == pytest.approx(expected_vertical)
    assert len(result.nps_horizontal) == 16
    assert len(result.nps_vertical) == 16


def test_mean_subtracted_normalization_omits_nnps_when_signal_mean_is_zero():
    result = analyze_mammography_nps(
        make_exposures(noise_sd=1.0, mean_signal=0.0),
        make_config(),
    )

    assert result.state is NPSAnalysisState.MEASURED
    assert result.linearized_signal_mean == pytest.approx(0.0, abs=0.2)
    assert result.nnps_2d is None
    assert result.nnps_horizontal is None
    assert result.nnps_vertical is None
    assert any(
        check.name == "nnps_normalization" and check.status is QCStatus.REVIEW_REQUIRED
        for check in result.qc_report.checks
    )


def test_overflowing_periodogram_abstains_without_non_finite_result():
    exposures = make_exposures()
    exposures = [
        replace(item, pixels=np.full((100, 100), 1e200, dtype=np.float64))
        for item in exposures
    ]
    result = analyze_mammography_nps(
        exposures,
        make_config(trend_removal_method=NPSTrendRemovalMethod.NONE),
    )

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert result.nps_2d == ()
    assert any(
        "finite numeric range" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_constant_flat_field_can_report_zero_nps_without_false_acceptance():
    exposures = make_exposures(noise_sd=0.0, mean_signal=100.0)
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.MEASURED
    assert np.asarray(result.nps_2d) == pytest.approx(0.0)
    assert np.asarray(result.nnps_2d) == pytest.approx(0.0)
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_small_source_pixel_count_is_reviewed_not_automatically_rejected():
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(minimum_source_pixel_count=100_000),
    )

    assert result.state is NPSAnalysisState.MEASURED
    check = next(item for item in result.qc_report.checks if item.name == "source_pixel_sampling")
    assert check.status is QCStatus.REVIEW_REQUIRED
    assert check.details["source_pixel_count"] == 40_000


def test_small_non_reference_window_is_reviewed():
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(window_size_px=32, overlap_px=16),
    )

    assert result.state is NPSAnalysisState.MEASURED
    check = next(item for item in result.qc_report.checks if item.name == "nps_roi_ensemble")
    assert check.status is QCStatus.REVIEW_REQUIRED


def test_pixel_spacing_fallback_is_explicit_and_reviewed():
    exposures = make_exposures()
    exposures = [
        replace(
            item,
            metadata=replace(
                item.metadata,
                imager_pixel_spacing_mm=None,
                pixel_spacing_mm=(1.0, 1.0),
            ),
        )
        for item in exposures
    ]
    result = analyze_mammography_nps(
        exposures,
        make_config(allow_pixel_spacing_fallback=True),
    )

    assert result.state is NPSAnalysisState.MEASURED
    assert result.spacing_source == "PIXEL_SPACING_EXPLICIT_FALLBACK"
    assert any(item.name == "pixel_spacing_fallback" for item in result.qc_report.checks)


def test_unbalanced_air_kerma_level_abstains():
    result = analyze_mammography_nps(
        make_exposures(air_kerma_values=(50.0, 50.0, 55.0, 50.0)),
        make_config(relative_kerma_tolerance_percent=2.0),
    )

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert any(
        "same-exposure tolerance" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_mixed_kerma_sources_abstain():
    exposures = make_exposures()
    exposures[1] = replace(
        exposures[1],
        kerma_source=KermaSource.CONSOLE_FEEDBACK,
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any(
        "same air-kerma source" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_esak_is_not_silently_treated_as_incident_air_kerma():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], kerma_kind=KermaKind.ESAK)
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("not ESAK" in item for item in result.qc_report.checks[0].details["blockers"])


def test_presentation_sop_is_rejected():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(
            exposures[0].metadata,
            sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2",
        ),
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("For Processing" in item for item in result.qc_report.checks[0].details["blockers"])


def test_derived_image_is_rejected():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(exposures[0].metadata, image_type=("DERIVED", "PRIMARY")),
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("Derived images" in item for item in result.qc_report.checks[0].details["blockers"])


def test_different_acquisition_reference_abstains():
    exposures = make_exposures()
    exposures[1] = replace(exposures[1], exposure_setting_reference="other-setting")
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("fixed acquisition-setting" in item for item in result.qc_report.checks[0].details["blockers"])


def test_different_pipeline_abstains():
    exposures = make_exposures()
    exposures[2] = replace(exposures[2], image_pipeline_id="different-pipeline")
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("same image-processing pipeline" in item for item in result.qc_report.checks[0].details["blockers"])


def test_different_linearization_method_abstains():
    exposures = make_exposures()
    exposures[2] = replace(exposures[2], linearization_reference="another-inverse-response")
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("same detector linearization" in item for item in result.qc_report.checks[0].details["blockers"])


def test_duplicate_artifact_hash_abstains():
    exposures = make_exposures()
    exposures[-1] = replace(
        exposures[-1],
        image_artifact_sha256=exposures[0].image_artifact_sha256,
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("not independent" in item for item in result.qc_report.checks[0].details["blockers"])


def test_source_flat_field_extent_must_cover_100mm_by_100mm():
    exposures = make_exposures()
    small = np.ones((80, 80), dtype=np.float32)
    exposures = [
        replace(
            item,
            pixels=small.copy(),
            metadata=replace(item.metadata, rows=80, columns=80),
        )
        for item in exposures
    ]
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("100 mm x 100 mm" in item for item in result.qc_report.checks[0].details["blockers"])


def test_analysis_region_must_fit_inside_image():
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(analysis_roi_row_start_px=60, analysis_roi_column_start_px=60),
    )

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("must lie inside" in item for item in result.qc_report.checks[0].details["blockers"])


def test_requires_two_independent_images():
    result = analyze_mammography_nps(make_exposures(count=1), make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE


def test_complex_pixel_values_abstain():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], pixels=exposures[0].pixels.astype(np.complex64))
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("real-valued" in item for item in result.qc_report.checks[0].details["blockers"])


def test_invalid_kerma_provenance_serializes_without_nan():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], air_kerma_ugy=float("nan"))
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    assert payload["provenance"][0]["air_kerma_ugy"] is None


def test_malformed_image_type_abstains_without_exception():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(exposures[0].metadata, image_type=None),
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any(
        "ImageType" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_missing_external_linearization_reference_abstains():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], linearized_pixels=False)
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("externally linearized" in item.lower() for item in result.qc_report.checks[0].details["blockers"])


def test_different_kvp_or_filter_abstains():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(exposures[0].metadata, kvp=30.0),
    )
    result = analyze_mammography_nps(exposures, make_config())

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert any("kVp, mAs, target/filter" in item for item in result.qc_report.checks[0].details["blockers"])


def test_missing_flat_field_review_reference_abstains():
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(flat_field_review_reference=""),
    )

    assert result.state is NPSAnalysisState.NOT_EVALUABLE


@pytest.mark.parametrize(
    "field,value",
    [
        ("scanner_profile_id", ""),
        ("flat_field_correction_reference", ""),
        ("detector_calibration_state_reference", ""),
        ("operator_reference", ""),
        ("relative_kerma_tolerance_percent", float("nan")),
        ("minimum_source_pixel_count", 0),
        ("window_size_px", 15),
        ("overlap_px", 8),
        ("analysis_roi_row_start_px", -1),
    ],
)
def test_invalid_nps_configuration_abstains(field, value):
    result = analyze_mammography_nps(
        make_exposures(),
        make_config(**{field: value}),
    )

    assert result.state is NPSAnalysisState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
