import numpy as np

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.domain.profile import profile_image
from oncoprecision.qc.engine import (
    evaluate_image_array,
    evaluate_image_technical_qc,
    evaluate_roi_mask,
)
from oncoprecision.qc.orchestrator import aggregate_stage_reports


def test_valid_matrix_passes_when_spacing_is_known():
    assert evaluate_image_array(
        np.arange(100).reshape(10, 10),
        (0.1, 0.1),
    ).status == QCStatus.PASS


def test_missing_spacing_warns_without_fabricating():
    assert evaluate_image_array(np.arange(100).reshape(10, 10)).status == QCStatus.WARNING


def test_non_finite_pixels_abstain():
    report = evaluate_image_array(np.array([[1.0, np.nan], [2.0, 3.0]]))
    assert report.status == QCStatus.ABSTAIN


def test_structural_roi_still_requires_anatomical_reference():
    mask = np.zeros((8, 8), dtype=bool)
    mask[2:6, 2:6] = True
    assert evaluate_roi_mask(mask, (8, 8)).status == QCStatus.REVIEW_REQUIRED


def test_qc_reports_versioned_rules_and_severity_levels():
    report = evaluate_image_array(np.full((4, 4), 7, dtype=np.uint8))
    payload = report.to_dict()
    assert payload["ruleset_version"] == "1.1.0"
    checks = {item["name"]: item for item in payload["checks"]}
    assert checks["signal_variation"]["rule_id"] == "signal_variation"
    assert checks["signal_variation"]["rule_version"] == "1.1.0"
    assert checks["signal_variation"]["severity"] == "WARNING"


def test_image_technical_qc_flags_code_value_boundary_as_warning_only():
    pixels = np.array([[0, 10], [20, 255]], dtype=np.uint8)
    metadata = ImageMetadata(
        rows=2,
        columns=2,
        bits_allocated=8,
        bits_stored=8,
        high_bit=7,
        pixel_representation=0,
        samples_per_pixel=1,
        photometric_interpretation="MONOCHROME2",
        number_of_frames=1,
        pixel_spacing_mm=(0.1, 0.1),
    )
    profile = profile_image(pixels, metadata)
    report = evaluate_image_technical_qc(pixels, metadata, profile)
    checks = {item.name: item for item in report.checks}
    assert report.status == QCStatus.WARNING
    assert checks["dimensions_match_metadata"].status == QCStatus.PASS
    assert checks["pixel_encoding_consistency"].status == QCStatus.PASS
    assert checks["stored_code_value_boundary"].status == QCStatus.WARNING
    assert "not an artifact diagnosis" in checks["stored_code_value_boundary"].message
    assert report.to_dict()["ruleset_version"] == "1.1.0"


def test_image_technical_qc_abstains_on_metadata_dimension_mismatch():
    pixels = np.ones((2, 3), dtype=np.uint8)
    metadata = ImageMetadata(
        rows=3,
        columns=2,
        bits_allocated=8,
        bits_stored=8,
        high_bit=7,
        pixel_representation=0,
        samples_per_pixel=1,
        photometric_interpretation="MONOCHROME2",
    )
    report = evaluate_image_technical_qc(
        pixels,
        metadata,
        profile_image(pixels, metadata),
    )
    checks = {item.name: item for item in report.checks}
    assert report.status == QCStatus.ABSTAIN
    assert checks["dimensions_match_metadata"].severity.value == "HARD_FAILURE"



def test_qc_rule_identifiers_survive_pipeline_aggregation():
    source = evaluate_image_array(np.full((3, 3), 4, dtype=np.uint8))
    aggregated = aggregate_stage_reports([source], "dataset_pipeline")
    payload = aggregated.to_dict()
    signal_check = next(
        check for check in payload["checks"]
        if check["name"].endswith(".signal_variation")
    )
    assert signal_check["rule_id"] == "signal_variation"
    assert signal_check["rule_version"] == "1.1.0"
    assert signal_check["severity"] == "WARNING"
