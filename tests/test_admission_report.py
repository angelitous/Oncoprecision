from oncoprecision.governance.admission_report import assess
from oncoprecision.governance.contracts import DatasetRecord, UsagePermission


def test_unknown_record_requires_review_and_lists_missing_evidence():
    report = assess(DatasetRecord(dataset_id="test", name="Test"))
    assert report["academic_gate"] == "REVIEW_REQUIRED"
    assert not report["execution_allowed"]
    assert not report["commercial_use_declared_allowed"]
    assert not report["commercial_permission_independently_verified"]
    assert "authorization_evidence_reference" in report["missing_academic_requirements"]
    assert "ethics_status=APPROVED_OR_NOT_APPLICABLE" in report["missing_academic_requirements"]


def test_prohibited_academic_use_blocks():
    report = assess(DatasetRecord(
        dataset_id="test", name="Test", academic_use=UsagePermission.PROHIBITED,
    ))
    assert report["academic_gate"] == "BLOCKED"
    assert not report["execution_allowed"]
    assert "academic_use=PROHIBITED" in report["blocking_conditions"]


def test_commercial_declaration_does_not_change_academic_gate():
    report = assess(DatasetRecord(
        dataset_id="test",
        name="Test",
        commercial_use=UsagePermission.ALLOWED,
    ))
    assert report["academic_gate"] == "REVIEW_REQUIRED"
    assert report["commercial_use_declared_permission"] == "ALLOWED"
    assert report["commercial_use_declared_allowed"]
    assert not report["commercial_permission_independently_verified"]
    assert not report["execution_allowed"]
