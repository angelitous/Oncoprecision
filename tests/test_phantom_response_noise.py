import numpy as np
import pytest

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.phantom.response_noise import (
    DM_PRESENTATION,
    CR_IMAGE_STORAGE,
    ExposureQuantity,
    ImagingSystemType,
    KermaKind,
    KermaSource,
    ResponseNoiseAnalysisConfig,
    ResponseNoiseExposure,
    ResponseNoiseState,
    ResponseTransform,
    analyze_iaea_response_noise,
)


def make_metadata(system=ImagingSystemType.DIGITAL_RADIOGRAPHY, kvp=28.0):
    is_cr = system is ImagingSystemType.COMPUTED_RADIOGRAPHY
    return ImageMetadata(
        modality="CR" if is_cr else "MG",
        sop_class_uid=CR_IMAGE_STORAGE if is_cr else DM_PRESENTATION,
        manufacturer="Vendor A",
        manufacturer_model_name="Mammo X",
        rows=800,
        columns=800,
        bits_allocated=16,
        bits_stored=14,
        pixel_representation=0,
        samples_per_pixel=1,
        photometric_interpretation="MONOCHROME2",
        number_of_frames=1,
        imager_pixel_spacing_mm=(0.1, 0.1),
        kvp=kvp,
        anode_target_material="TUNGSTEN",
        filter_materials=("RHODIUM",),
    )


def make_config(system=ImagingSystemType.DIGITAL_RADIOGRAPHY, **overrides):
    values = {
        "scanner_profile_id": "scanner-class-v1:0123456789abcdef0123",
        "system_type": system,
        "phantom_internal_id": "phantom-site-ref-01",
        "pmma_nominal_thickness_mm": 45.0,
        "manual_exposure_mode_confirmed": True,
        "aec_reference_setup_confirmed": True,
        "compression_setup_reviewed": True,
        "anode_target_material": "TUNGSTEN",
        "filter_materials": ("RHODIUM",),
        "kvp": 28.0,
        "roi_row_start_px": 550,
        "roi_column_start_px": 300,
        "roi_height_px": 100,
        "roi_width_px": 100,
        "roi_distance_from_chest_wall_mm": 60.0,
        "roi_area_reviewed_as_approximately_1cm2": True,
        "roi_location_reviewed": True,
        "noise_exposure_quantity": ExposureQuantity.INCIDENT_AIR_KERMA,
    }
    if system is ImagingSystemType.COMPUTED_RADIOGRAPHY:
        values.update({
            "cr_response_quantity": ExposureQuantity.INCIDENT_AIR_KERMA,
            "cr_response_transform": ResponseTransform.NATURAL_LOG,
            "cr_manufacturer_reference": "Vendor A processing manual section 8.4",
            "cr_pixel_normalization_applied": True,
            "cr_normalization_reference": "Vendor A CR normalization protocol v2",
        })
    values.update(overrides)
    return ResponseNoiseAnalysisConfig(**values)


def make_exposures(
    system=ImagingSystemType.DIGITAL_RADIOGRAPHY,
    *,
    bad_step=False,
    pipeline_id="processing-v1",
    kvp_values=None,
    cr_plate_refs=None,
    kerma_source=KermaSource.CALIBRATED_DOSIMETER,
    kerma_kind=KermaKind.INCIDENT_AIR_KERMA,
):
    mAs_values = [12.5 * (1.5 ** index) for index in range(8)]
    if bad_step:
        mAs_values[3] = mAs_values[2] * 1.8
        for index in range(4, 8):
            mAs_values[index] = mAs_values[index - 1] * 1.5
    kerma_values = [1.2 * value for value in mAs_values]
    exposures = []
    rng = np.random.default_rng(7)
    noise_pattern = rng.normal(size=(100, 100))
    noise_pattern -= noise_pattern.mean()
    noise_pattern /= noise_pattern.std(ddof=1)
    for index, (mas, kerma) in enumerate(zip(mAs_values, kerma_values, strict=True)):
        metadata = make_metadata(system, kvp=28.0 if kvp_values is None else kvp_values[index])
        signal = 800.0 + 5.0 * kerma
        sd = np.sqrt(4.0 + 0.75 * kerma)
        image = np.full((800, 800), signal, dtype=np.float64)
        image[550:650, 300:400] = signal + sd * noise_pattern
        exposures.append(ResponseNoiseExposure(
            pixels=image,
            metadata=metadata,
            mas=mas,
            air_kerma_ugy=kerma,
            kerma_source=kerma_source,
            kerma_kind=kerma_kind,
            kerma_reference=f"dosimeter-reading-{index + 1}",
            exposure_setting_reference=f"console-setting-{index + 1}",
            image_artifact_reference=f"phantom-exposure-{index + 1}",
            image_artifact_sha256=f"{index + 1:064x}",
            image_pipeline_id=pipeline_id,
            exposure_index=100 + index if system is ImagingSystemType.COMPUTED_RADIOGRAPHY else None,
            cr_plate_reference="cr-plate-pseudoref-01" if cr_plate_refs is None else cr_plate_refs[index],
            cr_reading_mode="STANDARD" if system is ImagingSystemType.COMPUTED_RADIOGRAPHY else None,
        ))
    return exposures


def test_dr_response_and_noise_regressions_recover_synthetic_models():
    exposures = make_exposures()
    result = analyze_iaea_response_noise(exposures, make_config())
    assert result.state is ResponseNoiseState.MEASURED
    assert result.exposure_count == 8
    assert result.response_fit is not None
    assert result.response_fit.intercept == pytest.approx(800.0, abs=1e-8)
    assert result.response_fit.slope == pytest.approx(5.0, rel=1e-6)
    assert result.response_fit.r_squared == pytest.approx(1.0, abs=1e-10)
    assert result.noise_variance_fit is not None
    assert result.noise_variance_fit.intercept == pytest.approx(4.0, abs=1e-6)
    assert result.noise_variance_fit.slope == pytest.approx(0.75, rel=1e-4)
    assert result.noise_variance_fit.r_squared == pytest.approx(1.0, abs=1e-8)
    assert len(result.response_equation9_indices) == 8
    assert result.qc_report.status is QCStatus.PASS


def test_cr_uses_documented_log_response_and_reciprocal_noise_axis():
    exposures = make_exposures(ImagingSystemType.COMPUTED_RADIOGRAPHY)
    result = analyze_iaea_response_noise(
        exposures,
        make_config(
            ImagingSystemType.COMPUTED_RADIOGRAPHY,
            noise_exposure_quantity=ExposureQuantity.MAS,
        ),
    )
    assert result.state is ResponseNoiseState.MEASURED
    assert result.response_transform == "NATURAL_LOG"
    assert result.noise_x_transform == "RECIPROCAL"
    assert result.noise_variance_fit is not None
    assert result.noise_variance_fit.r_squared is not None
    measurements = {item.metric_name: item for item in result.to_qa_measurements()}
    assert measurements["noise_variance_fit_slope"].unit == "pixel_value_squared_times_mAs"
    assert result.to_qa_measurements()


def test_requires_eight_to_ten_exposures():
    result = analyze_iaea_response_noise(make_exposures()[:7], make_config())
    assert result.state is ResponseNoiseState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_invalid_setup_abstains():
    result = analyze_iaea_response_noise(
        make_exposures(),
        make_config(manual_exposure_mode_confirmed=False),
    )
    assert result.state is ResponseNoiseState.NOT_EVALUABLE
    assert result.qc_report.status is QCStatus.ABSTAIN


def test_same_processing_pipeline_roi_and_geometry_required():
    mixed_pipeline = make_exposures(pipeline_id="pipeline-a")
    mixed_pipeline[-1] = ResponseNoiseExposure(
        **{**mixed_pipeline[-1].__dict__, "image_pipeline_id": "pipeline-b"}
    )
    result = analyze_iaea_response_noise(mixed_pipeline, make_config())
    assert result.state is ResponseNoiseState.NOT_EVALUABLE


def test_kvp_and_anode_filter_cannot_change_during_exposure_series():
    result = analyze_iaea_response_noise(
        make_exposures(kvp_values=[28.0] * 7 + [29.0]),
        make_config(),
    )
    assert result.state is ResponseNoiseState.NOT_EVALUABLE


def test_mas_progression_outside_protocol_range_is_reviewed_not_hidden():
    result = analyze_iaea_response_noise(make_exposures(bad_step=True), make_config())
    assert result.state is ResponseNoiseState.MEASURED
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED
    check = next(item for item in result.qc_report.checks if item.name == "procedure_review")
    assert "mAs increments" in check.details["review_items"][0]


def test_cr_requires_same_plate_reading_mode_and_normalization_provenance():
    result = analyze_iaea_response_noise(
        make_exposures(
            ImagingSystemType.COMPUTED_RADIOGRAPHY,
            cr_plate_refs=["plate-a"] * 7 + ["plate-b"],
        ),
        make_config(ImagingSystemType.COMPUTED_RADIOGRAPHY),
    )
    assert result.state is ResponseNoiseState.NOT_EVALUABLE

    missing_normalization = analyze_iaea_response_noise(
        make_exposures(ImagingSystemType.COMPUTED_RADIOGRAPHY),
        make_config(
            ImagingSystemType.COMPUTED_RADIOGRAPHY,
            cr_pixel_normalization_applied=False,
        ),
    )
    assert missing_normalization.state is ResponseNoiseState.NOT_EVALUABLE


def test_kerma_type_and_source_are_preserved():
    result = analyze_iaea_response_noise(
        make_exposures(
            kerma_source=KermaSource.CONSOLE_FEEDBACK,
            kerma_kind=KermaKind.ESAK,
        ),
        make_config(),
    )
    assert result.state is ResponseNoiseState.MEASURED
    assert result.exposures[0].kerma_kind == "ESAK"
    assert result.exposures[0].kerma_source == "CONSOLE_FEEDBACK"
    assert result.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_requires_fixed_photometric_shape_and_same_roi_extent():
    exposures = make_exposures()
    exposures[-1] = ResponseNoiseExposure(
        **{**exposures[-1].__dict__,
           "pixels": np.zeros((780, 800), dtype=np.float64)}
    )
    result = analyze_iaea_response_noise(exposures, make_config())
    assert result.state is ResponseNoiseState.NOT_EVALUABLE


def test_measurements_can_be_transferred_into_equipment_qa():
    result = analyze_iaea_response_noise(make_exposures(), make_config())
    measurements = {item.metric_name: item for item in result.to_qa_measurements()}
    assert "response_function_r_squared" in measurements
    assert "noise_variance_fit_r_squared" in measurements
    assert measurements["response_function_r_squared"].unit == "dimensionless"


def test_serialization_omits_pixels_and_preserves_measurement_provenance():
    result = analyze_iaea_response_noise(make_exposures(), make_config())
    import json
    serialized = json.dumps(result.to_dict())
    assert '"pixels"' not in serialized
    assert "dosimeter-reading-1" in serialized
    assert "console-setting-1" in serialized
    assert "phantom-exposure-1" in serialized
    assert f"{1:064x}" in serialized
