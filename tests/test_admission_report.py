from oncoprecision.governance.admission_report import assess
from oncoprecision.governance.contracts import DatasetRecord, UsagePermission


def test_unknown_record_requires_review():
    report = assess(DatasetRecord(dataset_id="test", name="Test"))
    assert report["academic_gate"] == "REVIEW_REQUIRED"
    assert not report["execution_allowed"]
    assert not report["commercial_use_authorized"]


def test_prohibited_academic_use_blocks():
    report = assess(DatasetRecord(
        dataset_id="test", name="Test", academic_use=UsagePermission.PROHIBITED,
    ))
    assert report["academic_gate"] == "BLOCKED"
    assert not report["execution_allowed"]
