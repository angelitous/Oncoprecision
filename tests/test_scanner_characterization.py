import json

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.scanner.characterization import characterize_scanner


def test_scanner_class_signature_is_stable_across_per_exposure_changes():
    base = ImageMetadata(
        manufacturer="  Vendor A ",
        manufacturer_model_name="Mammo X",
        software_versions=("5.2", "Build 17"),
        detector_manufacturer_name="Detector Corp",
        detector_manufacturer_model_name="Flat Panel 2",
        detector_type="SCINTILLATOR",
        kvp=28,
        exposure_mas=8,
    )
    changed_exposure = ImageMetadata(
        manufacturer="vendor a",
        manufacturer_model_name="MAMMO X",
        software_versions=("5.2", "Build 17"),
        detector_manufacturer_name="Detector Corp",
        detector_manufacturer_model_name="Flat Panel 2",
        detector_type="SCINTILLATOR",
        kvp=30,
        exposure_mas=10,
    )
    first = characterize_scanner(base)
    second = characterize_scanner(changed_exposure)
    assert first.scanner_profile_id is not None
    assert first.scanner_profile_id == second.scanner_profile_id
    assert first.identity_scope == "MANUFACTURER_MODEL_SOFTWARE_DETECTOR_CLASS"
    assert first.device_identity_verified is False


def test_scanner_profile_records_declared_facts_with_tags_and_units():
    metadata = ImageMetadata(
        manufacturer="Vendor A",
        manufacturer_model_name="Mammo X",
        kvp=28,
        distance_source_to_detector_mm=650,
        body_part_thickness_mm=48,
        compression_force_n=110,
        compression_pressure_kpa=12,
        pixel_spacing_mm=(0.07, 0.07),
        filter_materials=("RHODIUM", "SILVER"),
    )
    profile = characterize_scanner(metadata)
    value = profile.to_dict()
    facts = {fact["keyword"]: fact for fact in value["facts"]}
    assert facts["kvp"]["tag"] == "(0018,0060)"
    assert facts["kvp"]["unit"] == "kV"
    assert facts["compression_force"]["unit"] == "N"
    assert facts["compression_pressure"]["unit"] == "kPa"
    assert facts["filter_materials"]["value"] == ["RHODIUM", "SILVER"]
    assert profile.physical_qa_record_linked is False


def test_missing_scanner_identity_remains_unresolved_and_requires_review():
    profile = characterize_scanner(ImageMetadata(kvp=28))
    assert profile.scanner_profile_id is None
    assert profile.identity_scope == "UNRESOLVED"
    assert profile.qc_report.status == QCStatus.REVIEW_REQUIRED


def test_non_nominal_detector_flag_requires_review():
    profile = characterize_scanner(ImageMetadata(
        manufacturer="Vendor A",
        manufacturer_model_name="Mammo X",
        detector_conditions_nominal_flag="NO",
    ))
    checks = {check.name: check.status for check in profile.qc_report.checks}
    assert checks["detector_conditions_nominal"] == QCStatus.REVIEW_REQUIRED


def test_scanner_profile_does_not_serialize_device_serial_numbers():
    profile = characterize_scanner(ImageMetadata(
        manufacturer="Vendor A",
        manufacturer_model_name="Mammo X",
    ))
    serialized = json.dumps(profile.to_dict())
    assert "DetectorID" not in serialized
    assert "DeviceSerialNumber" not in serialized
