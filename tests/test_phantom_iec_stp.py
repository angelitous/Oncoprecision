import json
from dataclasses import replace

import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.iec_stp import (
    DM_PROCESSING,
    IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT,
    IECSignalTransferConfig,
    IECSignalTransferExposure,
    IECSTPState,
    apply_iec_inverse_conversion,
    calibrate_iec_signal_transfer,
)
from oncoprecision.phantom.response_noise import KermaKind, KermaSource


def make_config(**overrides):
    values = {
        "study_id": "iec-stp-study-01",
        "calibration_reference": "iec-stp-calibration-v1",
        "scanner_profile_id": "scanner-profile-stp-test",
        "detector_calibration_state_reference": "detector-calibration-state-01",
        "flat_field_correction_reference": "clinical-ffc-v1",
        "flat_field_correction_applied": True,
        "image_pipeline_id": "for-processing-clinical-pipeline-v1",
        "operator_reference": "operator-pseudonym-01",
        "analysis_roi_row_start_px": 10,
        "analysis_roi_column_start_px": 10,
        "analysis_roi_height_px": 40,
        "analysis_roi_width_px": 40,
        "analysis_roi_reviewed": True,
        "snr_in_squared_per_mm2_per_ugy": 1200.0,
        "snr_in_squared_manufacturer": "Hologic",
        "snr_in_squared_manufacturer_model_name": "Selenia Dimensions",
        "snr_in_squared_kvp": 28.0,
        "snr_in_squared_anode_target_material": "W",
        "snr_in_squared_filter_type": "Rh",
        "snr_in_squared_filter_materials": ("Rh",),
        "beam_quality_reference": "beam-quality-W-Rh-28kv-record",
        "spectrum_reference": "spectrum-W-Rh-28kv-record",
        "snr_in_squared_calculation_reference": "IEC-Annex-B-SNRin2-calculation-v1",
        "snr_in_squared_uncertainty_reference": "SNRin2-uncertainty-budget-01",
        "snr_in_squared_relative_standard_uncertainty": 0.04,
        "first_hvl_mm_al": 0.74,
        "hvl_measurement_reference": "first-HVL-measurement-01",
    }
    values.update(overrides)
    return IECSignalTransferConfig(**values)


def make_metadata(**overrides):
    values = {
        "modality": "MG",
        "sop_class_uid": DM_PROCESSING,
        "image_type": ("ORIGINAL", "PRIMARY"),
        "rows": 64,
        "columns": 64,
        "bits_allocated": 16,
        "bits_stored": 14,
        "high_bit": 13,
        "pixel_representation": 0,
        "samples_per_pixel": 1,
        "photometric_interpretation": "MONOCHROME2",
        "imager_pixel_spacing_mm": (0.05, 0.05),
        "manufacturer": "Hologic",
        "manufacturer_model_name": "Selenia Dimensions",
        "kvp": 28.0,
        "anode_target_material": "W",
        "filter_type": "Rh",
        "filter_materials": ("Rh",),
        "detector_type": "DIRECT",
        "detector_configuration": "FULL_FIELD",
        "exposure_control_mode": "MANUAL",
    }
    values.update(overrides)
    return ImageMetadata(**values)


def make_exposures(
    *,
    kerma_values=(10.0, 20.0, 40.0, 80.0),
    intercept=100.0,
    slope=5.0,
    noise_amplitude=0.05,
):
    result = []
    row, column = np.indices((64, 64), dtype=np.float64)
    spatial_noise = noise_amplitude * (
        np.sin(row * 0.7 + column * 0.2)
        + np.cos(row * 0.11 - column * 0.43)
    )
    spatial_noise = spatial_noise - np.mean(spatial_noise[10:50, 10:50])
    for index, kerma in enumerate(kerma_values):
        mean_signal = intercept + slope * kerma
        pixels = (mean_signal + spatial_noise).astype(np.float32)
        result.append(IECSignalTransferExposure(
            pixels=pixels,
            metadata=make_metadata(),
            air_kerma_at_detector_ugy=float(kerma),
            kerma_source=KermaSource.CALIBRATED_DOSIMETER,
            kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
            kerma_reference=f"stp-kerma-reading-{index + 1}",
            dosimeter_calibration_reference="dosimeter-certificate-01",
            measurement_position_reference="detector-plane-position-01",
            detector_plane_correction_reference="detector-plane-correction-v1",
            detector_plane_correction_applied=True,
            exposure_setting_reference=f"stp-exposure-setting-{index + 1}",
            image_artifact_reference=f"artifact://stp-image-{index + 1}",
            image_artifact_sha256=f"{index + 1:064x}",
            image_pipeline_id="for-processing-clinical-pipeline-v1",
            flat_field_correction_reference="clinical-ffc-v1",
            flat_field_correction_applied=True,
            detector_calibration_state_reference="detector-calibration-state-01",
            environment_reference=f"environment-log-{index + 1}",
        ))
    return result


def calibrate(exposures=None, config=None):
    return calibrate_iec_signal_transfer(
        make_exposures() if exposures is None else exposures,
        make_config() if config is None else config,
    )


def test_signal_transfer_recovers_linear_response_and_meets_r2_gate():
    result = calibrate()

    assert result.state is IECSTPState.CALIBRATED
    assert result.slope_pixel_value_per_ugy == pytest.approx(5.0, rel=1e-4)
    assert result.intercept_pixel_value == pytest.approx(100.0, abs=0.1)
    assert result.response_r_squared >= 0.99
    assert result.response_r_squared == pytest.approx(1.0, abs=1e-5)
    assert result.exposure_count == 4
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_inverse_conversion_maps_pixels_to_incident_photon_fluence_equivalent():
    exposures = make_exposures()
    calibration = calibrate(exposures)
    source = exposures[2]
    converted = apply_iec_inverse_conversion(
        source.pixels,
        source.metadata,
        image_artifact_reference=source.image_artifact_reference,
        image_artifact_sha256=source.image_artifact_sha256,
        image_pipeline_id=source.image_pipeline_id,
        detector_calibration_state_reference=source.detector_calibration_state_reference,
        flat_field_correction_reference=source.flat_field_correction_reference,
        flat_field_correction_applied=source.flat_field_correction_applied,
        exposure_setting_reference=source.exposure_setting_reference,
        calibration=calibration,
    )

    expected = (
        (source.pixels.astype(np.float64) - calibration.intercept_pixel_value)
        / calibration.slope_pixel_value_per_ugy
        * 1200.0
    )
    assert converted.pixels == pytest.approx(expected)
    assert converted.signal_unit == IEC_FLUENCE_LINEARIZED_SIGNAL_UNIT
    assert converted.inverse_conversion_calibration_reference == "iec-stp-calibration-v1"
    assert converted.pixels.flags.writeable is False
    assert converted.to_dict()["source_pixels_serialized"] is False


def test_inverse_conversion_does_not_modify_source_pixel_array():
    exposures = make_exposures()
    calibration = calibrate(exposures)
    source = exposures[0]
    original = source.pixels.copy()

    converted = apply_iec_inverse_conversion(
        source.pixels,
        source.metadata,
        image_artifact_reference=source.image_artifact_reference,
        image_artifact_sha256=source.image_artifact_sha256,
        image_pipeline_id=source.image_pipeline_id,
        detector_calibration_state_reference=source.detector_calibration_state_reference,
        flat_field_correction_reference=source.flat_field_correction_reference,
        flat_field_correction_applied=source.flat_field_correction_applied,
        exposure_setting_reference=source.exposure_setting_reference,
        calibration=calibration,
    )

    assert np.array_equal(source.pixels, original)
    assert not np.shares_memory(converted.pixels, source.pixels)


def test_inverse_conversion_keeps_negative_noise_deviations_without_clipping():
    exposures = make_exposures()
    calibration = calibrate(exposures)
    source = exposures[0]
    pixels = source.pixels.copy()
    pixels[20, 20] = calibration.intercept_pixel_value - 0.5

    converted = apply_iec_inverse_conversion(
        pixels,
        source.metadata,
        image_artifact_reference=source.image_artifact_reference,
        image_artifact_sha256=source.image_artifact_sha256,
        image_pipeline_id=source.image_pipeline_id,
        detector_calibration_state_reference=source.detector_calibration_state_reference,
        flat_field_correction_reference=source.flat_field_correction_reference,
        flat_field_correction_applied=source.flat_field_correction_applied,
        exposure_setting_reference=source.exposure_setting_reference,
        calibration=calibration,
    )

    assert converted.pixels[20, 20] < 0.0


def test_calibration_serialization_preserves_fit_and_beam_quality_provenance():
    result = calibrate()
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))

    assert payload["state"] == "CALIBRATED"
    assert payload["signal_transfer"]["minimum_required_r_squared"] == 0.99
    assert payload["input_beam"]["snr_in_squared_per_mm2_per_ugy"] == 1200.0
    assert payload["input_beam"]["first_hvl_mm_al"] == pytest.approx(0.74)
    assert payload["detector_signature"]["manufacturer"] == "Hologic"
    assert len(payload["kerma_references"]) == 4
    assert "pixels" not in payload


def test_fit_below_r2_threshold_abstains():
    exposures = make_exposures()
    altered = [item for item in exposures]
    bad_means = (100.0, 210.0, 280.0, 650.0)
    for index, item in enumerate(altered):
        row, column = np.indices(item.pixels.shape)
        noise = (0.2 * np.sin(row * (index + 1) + column * 0.13)).astype(np.float32)
        pixels = bad_means[index] + noise
        altered[index] = replace(item, pixels=pixels.astype(np.float32))

    result = calibrate(altered)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN
    assert result.response_r_squared is not None
    assert result.response_r_squared < 0.99


def test_non_positive_signal_transfer_slope_abstains():
    result = calibrate(
        make_exposures(intercept=700.0, slope=-2.0),
    )

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "increase with incident air kerma" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_two_exposures_are_insufficient_for_stp_fit():
    result = calibrate(make_exposures(kerma_values=(10.0, 20.0)))

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_duplicate_kerma_levels_abstain():
    result = calibrate(make_exposures(kerma_values=(10.0, 10.0, 20.0, 40.0)))

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "distinct detector-plane air-kerma levels" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_presentation_sop_class_abstains():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=make_metadata(sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2"),
    )

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_derived_image_abstains():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=make_metadata(image_type=("DERIVED", "PRIMARY")),
    )

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_untraceable_console_kerma_abstains():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], kerma_source=KermaSource.CONSOLE_FEEDBACK)

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any("calibrated dosimeter" in item for item in result.qc_report.checks[0].details["blockers"])


def test_missing_detector_plane_geometry_correction_abstains():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], detector_plane_correction_applied=False)

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_duplicate_source_image_hash_abstains():
    exposures = make_exposures()
    exposures[-1] = replace(exposures[-1], image_artifact_sha256=exposures[0].image_artifact_sha256)

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_different_detector_calibration_state_abstains():
    exposures = make_exposures()
    exposures[1] = replace(
        exposures[1],
        detector_calibration_state_reference="different-calibration-state",
    )

    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_mismatched_snr_in_squared_beam_quality_abstains():
    result = calibrate(
        config=make_config(snr_in_squared_filter_type="Mo"),
    )

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "beam-quality manufacturer/model/kVp/target/filter" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("study_id", ""),
        ("calibration_reference", ""),
        ("scanner_profile_id", ""),
        ("flat_field_correction_reference", ""),
        ("image_pipeline_id", ""),
        ("operator_reference", ""),
        ("snr_in_squared_per_mm2_per_ugy", 0.0),
        ("snr_in_squared_kvp", float("nan")),
        ("snr_in_squared_filter_materials", ()),
        ("beam_quality_reference", ""),
        ("spectrum_reference", ""),
        ("snr_in_squared_calculation_reference", ""),
        ("snr_in_squared_uncertainty_reference", ""),
        ("first_hvl_mm_al", 0.0),
        ("hvl_measurement_reference", ""),
        ("analysis_roi_reviewed", False),
        ("analysis_roi_height_px", 0),
    ],
)
def test_invalid_stp_configuration_abstains(field, value):
    result = calibrate(
        config=make_config(**{field: value}),
    )

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_inverse_conversion_requires_matching_pipeline_and_detector_state():
    calibration = calibrate()
    source = make_exposures()[0]

    with pytest.raises(ValueError, match="pipeline"):
        apply_iec_inverse_conversion(
            source.pixels,
            source.metadata,
            image_artifact_reference=source.image_artifact_reference,
            image_artifact_sha256=source.image_artifact_sha256,
            image_pipeline_id="different-pipeline",
            detector_calibration_state_reference=source.detector_calibration_state_reference,
            flat_field_correction_reference=source.flat_field_correction_reference,
            flat_field_correction_applied=source.flat_field_correction_applied,
            exposure_setting_reference=source.exposure_setting_reference,
            calibration=calibration,
        )


def test_inverse_conversion_requires_matching_flat_field_correction_state():
    calibration = calibrate()
    source = make_exposures()[0]

    with pytest.raises(ValueError, match="Flat-field correction"):
        apply_iec_inverse_conversion(
            source.pixels,
            source.metadata,
            image_artifact_reference=source.image_artifact_reference,
            image_artifact_sha256=source.image_artifact_sha256,
            image_pipeline_id=source.image_pipeline_id,
            detector_calibration_state_reference=source.detector_calibration_state_reference,
            flat_field_correction_reference="different-ffc",
            flat_field_correction_applied=source.flat_field_correction_applied,
            exposure_setting_reference=source.exposure_setting_reference,
            calibration=calibration,
        )


def test_inverse_conversion_requires_matching_beam_quality_signature():
    calibration = calibrate()
    source = make_exposures()[0]
    metadata = make_metadata(kvp=30.0)

    with pytest.raises(ValueError, match="beam quality"):
        apply_iec_inverse_conversion(
            source.pixels,
            metadata,
            image_artifact_reference=source.image_artifact_reference,
            image_artifact_sha256=source.image_artifact_sha256,
            image_pipeline_id=source.image_pipeline_id,
            detector_calibration_state_reference=source.detector_calibration_state_reference,
            flat_field_correction_reference=source.flat_field_correction_reference,
            flat_field_correction_applied=source.flat_field_correction_applied,
            exposure_setting_reference=source.exposure_setting_reference,
            calibration=calibration,
        )


def test_inverse_conversion_rejects_non_finite_and_complex_arrays():
    calibration = calibrate()
    source = make_exposures()[0]
    base = {
        "image_artifact_reference": source.image_artifact_reference,
        "image_artifact_sha256": source.image_artifact_sha256,
        "image_pipeline_id": source.image_pipeline_id,
        "detector_calibration_state_reference": source.detector_calibration_state_reference,
        "flat_field_correction_reference": source.flat_field_correction_reference,
        "flat_field_correction_applied": source.flat_field_correction_applied,
        "exposure_setting_reference": source.exposure_setting_reference,
        "calibration": calibration,
    }
    with pytest.raises(ValueError, match="For Processing"):
        apply_iec_inverse_conversion(
            np.full((64, 64), np.nan),
            source.metadata,
            **base,
        )
    with pytest.raises(ValueError, match="For Processing"):
        apply_iec_inverse_conversion(
            np.ones((64, 64), dtype=np.complex64),
            source.metadata,
            **base,
        )


def test_missing_kerma_value_abstains_without_exception():
    exposures = make_exposures()
    exposures[1] = replace(exposures[1], air_kerma_at_detector_ugy="invalid")
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_missing_artifact_reference_abstains_without_unhashable_error():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], image_artifact_reference=[])
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_malformed_filter_metadata_abstains_without_exception():
    exposures = make_exposures()
    exposures[0] = replace(
        exposures[0],
        metadata=replace(exposures[0].metadata, filter_materials=None),
    )
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE


def test_geometry_corrected_kerma_kind_must_be_incident_air_kerma():
    exposures = make_exposures()
    exposures[0] = replace(exposures[0], kerma_kind=KermaKind.ESAK)
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "not ESAK" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_each_exposure_requires_unique_setting_and_source_references():
    exposures = make_exposures()
    exposures[2] = replace(
        exposures[2],
        exposure_setting_reference=exposures[1].exposure_setting_reference,
    )
    result = calibrate(exposures)

    assert result.state is IECSTPState.NOT_EVALUABLE
    assert any(
        "setting references must be unique" in item
        for item in result.qc_report.checks[0].details["blockers"]
    )


def test_invalid_filter_material_contract_abstains():
    result = calibrate(
        config=make_config(snr_in_squared_filter_materials=None),
    )

    assert result.state is IECSTPState.NOT_EVALUABLE
