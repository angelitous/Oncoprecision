from dataclasses import replace
import json

import pytest

from oncoprecision.contracts import QCStatus
from oncoprecision.qa.equipment import (
    AcceptanceOperator,
    ConditionSource,
    EquipmentQARecord,
    EquipmentQARegistryStore,
    EquipmentQAState,
    EvidenceKind,
    QAAcceptanceCriterion,
    QACondition,
    QAEvidenceArtifact,
    QAMeasurement,
    QAProtocol,
    QAReviewer,
    PhantomReference,
    ReviewerDecision,
    evaluate_equipment_qa,
)


HASH = "a" * 64


def make_protocol() -> QAProtocol:
    return QAProtocol(
        protocol_id="protocol-acr-dm-2018",
        authority="American College of Radiology",
        document_reference="Digital Mammography Quality Control Manual",
        version="2018",
        test_code="PHANTOM_IMAGE_QUALITY",
        test_name="Digital mammography phantom image quality",
        applicable_manufacturer="Vendor A",
        applicable_model="Mammo X",
        applicable_software_versions=("5.2",),
        required_condition_names=("acquisition_mode", "kvp", "compression_force"),
        required_measurement_names=("uniformity", "noise"),
        requires_phantom=True,
        reference_uri="https://www.acr.org/Accreditation/Resources/Digital-Mammography-QC-Manual",
    )


def make_criteria() -> tuple[QAAcceptanceCriterion, ...]:
    common = {
        "protocol_id": "protocol-acr-dm-2018",
        "protocol_version": "2018",
        "reference_document": "Institution-approved DM QC procedure",
        "reference_version": "QMS-3.1",
        "reference_section": "4.2",
        "applicable_manufacturer": "Vendor A",
        "applicable_model": "Mammo X",
        "applicable_software_versions": ("5.2",),
        "software_scope_unrestricted": False,
        "approved_by_id": "physicist-pseudonym-01",
        "approved_by_role": "MEDICAL_PHYSICIST",
        "approver_credential_reference": "credential-registry-ref-01",
        "approval_reference": "approval-ticket-2026-001",
        "approved_at": "2026-12-12T10:00:00-06:00",
    }
    return (
        QAAcceptanceCriterion(
            metric_name="uniformity",
            operator=AcceptanceOperator.MAXIMUM,
            unit="%",
            lower_bound=None,
            upper_bound=5.0,
            **common,
        ),
        QAAcceptanceCriterion(
            metric_name="noise",
            operator=AcceptanceOperator.RANGE,
            unit="%",
            lower_bound=1.0,
            upper_bound=10.0,
            **common,
        ),
    )


def make_record(*, reviewer=True) -> EquipmentQARecord:
    reviewer_value = QAReviewer(
        reviewer_id="physicist-pseudonym-01",
        role="MEDICAL_PHYSICIST",
        credential_reference="credential-registry-ref-01",
        reviewed_at="2026-12-12T12:00:00-06:00",
        decision=ReviewerDecision.ACCEPT,
        signoff_reference="signed-report-ref-2026-001",
    ) if reviewer else None
    return EquipmentQARecord(
        record_id="qa-record-001",
        scanner_profile_id="scanner-class-v1:0123456789abcdef0123",
        scanner_manufacturer="Vendor A",
        scanner_model="Mammo X",
        scanner_software_versions=("5.2",),
        performed_at="2026-12-12T09:00:00-06:00",
        protocol=make_protocol(),
        phantom=PhantomReference(
            phantom_internal_id="phantom-site-ref-01",
            phantom_type="DIGITAL_MAMMOGRAPHY",
            manufacturer="Phantom Vendor",
            model="DM-01",
            nominal_thickness_mm=42.0,
            material_description="Specified manufacturer phantom",
        ),
        conditions=(
            QACondition("acquisition_mode", "2D", None, ConditionSource.OPERATOR_RECORDED),
            QACondition("kvp", 28.0, "kV", ConditionSource.DICOM_DECLARED, "(0018,0060)"),
            QACondition("compression_force", 50.0, "N", ConditionSource.INSTRUMENT_MEASURED),
        ),
        measurements=(
            QAMeasurement("uniformity", 3.0, "%", "ROI method 1", 0.2),
            QAMeasurement("noise", 4.0, "%", "ROI method 2", 0.3),
        ),
        criteria=make_criteria(),
        evidence=(
            QAEvidenceArtifact("phantom-dicom-ref-001", EvidenceKind.PHANTOM_IMAGE, HASH, "application/dicom"),
            QAEvidenceArtifact("qa-report-ref-001", EvidenceKind.MEASUREMENT_REPORT, "b" * 64, "application/pdf"),
        ),
        reviewer=reviewer_value,
    )


def test_equipment_qa_is_accepted_only_after_complete_evidence_and_physicist_signoff():
    evaluation = evaluate_equipment_qa(make_record())
    assert evaluation.state is EquipmentQAState.ACCEPTED
    assert evaluation.qc_report.status is QCStatus.PASS
    assert len(evaluation.comparisons) == 2
    assert all(item.within_criterion for item in evaluation.comparisons)
    assert evaluation.to_dict()["clinical_interpretation"] is False


def test_no_platform_default_criterion_is_invented():
    record = replace(make_record(), criteria=())
    evaluation = evaluate_equipment_qa(record)
    assert evaluation.state is EquipmentQAState.NOT_EVALUABLE
    assert evaluation.qc_report.status is QCStatus.ABSTAIN
    assert any("No authorized acceptance criterion" in item for item in
               evaluation.qc_report.checks[0].details["blockers"])


def test_out_of_criterion_measurement_never_passes_even_if_reviewer_accepts():
    record = replace(
        make_record(),
        measurements=(
            QAMeasurement("uniformity", 8.0, "%", "ROI method 1"),
            QAMeasurement("noise", 4.0, "%", "ROI method 2"),
        ),
    )
    evaluation = evaluate_equipment_qa(record)
    assert evaluation.state is EquipmentQAState.OUT_OF_CRITERIA
    assert evaluation.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_absent_physicist_signoff_keeps_record_in_review():
    evaluation = evaluate_equipment_qa(make_record(reviewer=False))
    assert evaluation.state is EquipmentQAState.REVIEW_REQUIRED
    assert evaluation.qc_report.status is QCStatus.REVIEW_REQUIRED


def test_technologist_cannot_finalize_equipment_qa_acceptance():
    record = make_record()
    reviewer = replace(record.reviewer, role="RADIOLOGIC_TECHNOLOGIST")
    evaluation = evaluate_equipment_qa(replace(record, reviewer=reviewer))
    assert evaluation.state is EquipmentQAState.REVIEW_REQUIRED


def test_software_scope_mismatch_blocks_evaluation():
    record = replace(make_record(), scanner_software_versions=("6.0",))
    evaluation = evaluate_equipment_qa(record)
    assert evaluation.state is EquipmentQAState.NOT_EVALUABLE


def test_phantom_test_requires_phantom_and_hashed_phantom_image():
    record = replace(make_record(), phantom=None)
    evaluation = evaluate_equipment_qa(record)
    assert evaluation.state is EquipmentQAState.NOT_EVALUABLE
    evidence_without_image = replace(
        record,
        phantom=make_record().phantom,
        evidence=(QAEvidenceArtifact("report", EvidenceKind.MEASUREMENT_REPORT, HASH, "application/pdf"),),
    )
    assert evaluate_equipment_qa(evidence_without_image).state is EquipmentQAState.NOT_EVALUABLE


def test_criterion_units_must_match_measurement_units():
    record = make_record()
    criteria = (replace(record.criteria[0], unit="mm"), record.criteria[1])
    evaluation = evaluate_equipment_qa(replace(record, criteria=criteria))
    assert evaluation.state is EquipmentQAState.NOT_EVALUABLE


def test_rejected_and_corrective_action_decisions_are_not_passes():
    record = make_record()
    rejected = replace(record, reviewer=replace(record.reviewer, decision=ReviewerDecision.REJECT))
    corrective = replace(
        record,
        reviewer=replace(record.reviewer, decision=ReviewerDecision.CORRECTIVE_ACTION_REQUIRED),
    )
    assert evaluate_equipment_qa(rejected).state is EquipmentQAState.REJECTED
    assert evaluate_equipment_qa(corrective).state is EquipmentQAState.CORRECTIVE_ACTION_REQUIRED


def test_registry_is_atomic_idempotent_and_immutable(tmp_path):
    store = EquipmentQARegistryStore(tmp_path / "qa" / "records.json")
    record = make_record()
    assert store.register(record) == record.record_id
    assert store.register(record) == record.record_id
    assert store.get(record.record_id)["scanner_profile_id"] == record.scanner_profile_id
    assert len(store.list_records(scanner_profile_id=record.scanner_profile_id)) == 1
    with pytest.raises(ValueError, match="immutable"):
        store.register(replace(record, record_id=record.record_id, scanner_model="Changed"))
    serialized = json.loads((tmp_path / "qa" / "records.json").read_text())
    assert "DeviceSerialNumber" not in json.dumps(serialized)
    assert str(tmp_path) not in json.dumps(serialized)


def test_record_does_not_store_paths_or_device_serial_numbers():
    serialized = json.dumps(make_record().to_dict())
    assert "DeviceSerialNumber" not in serialized
    assert "DetectorID" not in serialized
    assert "C:\\" not in serialized



def test_nan_infinity_and_negative_uncertainty_cannot_be_recorded_as_valid_results():
    record = make_record()
    nan_measurement = replace(
        record,
        measurements=(
            QAMeasurement("uniformity", float("nan"), "%", "ROI method 1"),
            record.measurements[1],
        ),
    )
    infinite_condition = replace(
        record,
        conditions=(
            QACondition("acquisition_mode", "2D", None, ConditionSource.OPERATOR_RECORDED),
            QACondition("kvp", float("inf"), "kV", ConditionSource.DICOM_DECLARED),
            record.conditions[2],
        ),
    )
    negative_uncertainty = replace(
        record,
        measurements=(
            QAMeasurement("uniformity", 3.0, "%", "ROI method 1", -0.1),
            record.measurements[1],
        ),
    )
    assert evaluate_equipment_qa(nan_measurement).state is EquipmentQAState.NOT_EVALUABLE
    assert evaluate_equipment_qa(infinite_condition).state is EquipmentQAState.NOT_EVALUABLE
    assert evaluate_equipment_qa(negative_uncertainty).state is EquipmentQAState.NOT_EVALUABLE


def test_duplicate_condition_and_measurement_names_are_not_evaluable():
    record = make_record()
    duplicate_measurements = replace(
        record, measurements=(record.measurements[0], record.measurements[0])
    )
    duplicate_conditions = replace(
        record, conditions=(record.conditions[0], record.conditions[0], record.conditions[2])
    )
    assert evaluate_equipment_qa(duplicate_measurements).state is EquipmentQAState.NOT_EVALUABLE
    assert evaluate_equipment_qa(duplicate_conditions).state is EquipmentQAState.NOT_EVALUABLE
