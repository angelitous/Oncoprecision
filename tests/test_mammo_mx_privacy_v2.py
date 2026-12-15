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
    assert safe_vendor_class("SIEMENS HEALTHINEERS") == "SIEMENS"
    assert safe_vendor_class("Hologic, Inc.") == "HOLOGIC"
    assert safe_vendor_class("unrecognized text") == "OTHER_MANUFACTURER"
    assert safe_vendor_class("unrecognized text", creator=True) == "OTHER_CREATOR"


def test_vendor_mapping_never_echoes_unrecognized_input():
    secret_like = "PATIENT_ANGEL_123456"
    result = safe_vendor_class(secret_like, creator=True)
    assert secret_like not in result
    assert result == "OTHER_CREATOR"
