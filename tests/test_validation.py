import pytest
from oncoprecision.validation.splits import SplitLeakageError, validate_patient_splits


def test_patient_splits_are_disjoint():
    result = validate_patient_splits({
        "train": ["p1", "p2"], "validation": ["p3"], "test": ["p4"]
    })
    assert result == {"train": 2, "validation": 1, "test": 1}


def test_patient_overlap_is_rejected():
    with pytest.raises(SplitLeakageError):
        validate_patient_splits({
            "train": ["p1"], "validation": ["p1"], "test": ["p2"]
        })
