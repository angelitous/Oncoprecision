from pydicom.tag import Tag

from scripts.audit_mammo_mx_privacy_v2 import (
    classify_value,
    is_private_creator_reservation,
    private_creator_slot,
    safe_vendor_class,
)


def test_empty_attribute_classification():
    assert classify_value(None) == "EMPTY"
    assert classify_value("   ") == "EMPTY"


def test_placeholder_classification_does_not_echo_value():
    assert classify_value("ToBeFilled") == "PLACEHOLDER_CANDIDATE"
    assert classify_value("ANONYMIZED") == "PLACEHOLDER_CANDIDATE"
    assert classify_value("  XXXX  ") == "PLACEHOLDER_CANDIDATE"


def test_non_placeholder_classification():
    assert classify_value("20261215") == "PRESENT_NONPLACEHOLDER"


def test_private_creator_reservation_slot():
    assert is_private_creator_reservation(Tag(0x0019, 0x0010))
    assert is_private_creator_reservation(Tag(0x0019, 0x00FF))
    assert not is_private_creator_reservation(Tag(0x0019, 0x0001))
    assert not is_private_creator_reservation(Tag(0x0018, 0x0010))


def test_private_data_element_maps_to_creator_block():
    assert private_creator_slot(Tag(0x0019, 0x1006)) == (0x0019, 0x10)
    assert private_creator_slot(Tag(0x0043, 0x103F)) == (0x0043, 0x10)
    assert private_creator_slot(Tag(0x7FD9, 0x1060)) == (0x7FD9, 0x10)
    assert private_creator_slot(Tag(0x0019, 0x0010)) is None
    assert private_creator_slot(Tag(0x0018, 0x1000)) is None


def test_vendor_mapping_is_allowlisted():
    assert safe_vendor_class("GEMS") == "GE"
    assert safe_vendor_class("GE MEDICAL SYSTEMS") == "GE"
    assert safe_vendor_class("SIEMENS HEALTHINEERS") == "SIEMENS"
    assert safe_vendor_class("Hologic, Inc.") == "HOLOGIC"
    assert safe_vendor_class("unrecognized text") == "OTHER_MANUFACTURER"
    assert safe_vendor_class("unrecognized text", creator=True) == "OTHER_CREATOR"


def test_vendor_mapping_never_echoes_unrecognized_input():
    secret_like = "PATIENT_ANGEL_123456"
    result = safe_vendor_class(secret_like, creator=True)
    assert secret_like not in result
    assert result == "OTHER_CREATOR"

def test_audit_separates_root_and_nested_patient_attributes(tmp_path):
    import json

    from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
    from pydicom.sequence import Sequence
    from pydicom.tag import Tag
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    from scripts.audit_mammo_mx_privacy_v2 import audit

    sop_class = "1.2.840.10008.5.1.4.1.1.1.2"
    sop_instance = generate_uid()
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = sop_class
    file_meta.MediaStorageSOPInstanceUID = sop_instance
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian

    source = FileDataset(
        str(tmp_path / "synthetic.dcm"),
        {},
        file_meta=file_meta,
        preamble=b"\x00" * 128,
    )
    source.SOPClassUID = sop_class
    source.SOPInstanceUID = sop_instance
    source.StudyInstanceUID = generate_uid()
    source.Modality = "MG"
    source.Manufacturer = "GE MEDICAL SYSTEMS"
    source.PatientID = "ROOT-PATIENT-SECRET"
    source.PatientName = "ROOT-NAME-SECRET"
    source.PatientIdentityRemoved = "YES"
    source.BurnedInAnnotation = "NO"

    source.add_new(Tag(0x0019, 0x0010), "LO", "GEMS")
    source.add_new(Tag(0x0019, 0x1006), "LO", "PRIVATE-VALUE-SECRET")

    nested = Dataset()
    nested.PatientID = "NESTED-PATIENT-SECRET"
    nested.PatientName = "NESTED-NAME-SECRET"
    source.add_new(Tag(0x0008, 0x1110), "SQ", Sequence([nested]))

    dicom_path = tmp_path / "dicom"
    dicom_path.mkdir()
    source.save_as(dicom_path / "synthetic.dcm", enforce_file_format=True)

    report = audit(dicom_path)
    serialized = json.dumps(report)

    assert report["files_found"] == 1
    assert report["files_parsed"] == 1
    assert report["unique_root_patient_ids"] == 1
    assert report["files_with_private_data"] == 1
    assert report["files_with_unmapped_private_blocks"] == 0

    patient_id = report["sensitive_attribute_classification"]["0010,0020"]
    patient_name = report["sensitive_attribute_classification"]["0010,0010"]

    assert patient_id["root"]["classification"]["PRESENT_NONPLACEHOLDER"] == 1
    assert patient_id["nested"]["classification"]["PRESENT_NONPLACEHOLDER"] == 1
    assert patient_name["root"]["classification"]["PRESENT_NONPLACEHOLDER"] == 1
    assert patient_name["nested"]["classification"]["PRESENT_NONPLACEHOLDER"] == 1

    private_blocks = report["private_creator_inventory"]
    assert any(item["creator_class"] == "GE" for item in private_blocks)

    for secret in (
        "ROOT-PATIENT-SECRET",
        "ROOT-NAME-SECRET",
        "NESTED-PATIENT-SECRET",
        "NESTED-NAME-SECRET",
        "PRIVATE-VALUE-SECRET",
        "GEMS",
    ):
        assert secret not in serialized

    assert report["raw_identifiers_emitted"] is False
    assert report["private_creator_values_emitted"] is False
    assert report["private_tag_values_emitted"] is False
    assert report["pixel_data_read"] is False

