"""Evidence-first equipment QA records, distinct from per-image QC.

The module records externally authorized criteria and measurements. It does not
invent tolerances, infer equipment performance from clinical images, or verify
the identity/credentials of a reviewer.
"""
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any

from oncoprecision.contracts import QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


class AcceptanceOperator(StrEnum):
    MINIMUM = "MINIMUM"
    MAXIMUM = "MAXIMUM"
    RANGE = "RANGE"


class EvidenceKind(StrEnum):
    PHANTOM_IMAGE = "PHANTOM_IMAGE"
    MEASUREMENT_REPORT = "MEASUREMENT_REPORT"
    CALIBRATION_CERTIFICATE = "CALIBRATION_CERTIFICATE"
    SERVICE_REPORT = "SERVICE_REPORT"
    OTHER = "OTHER"


class ConditionSource(StrEnum):
    OPERATOR_RECORDED = "OPERATOR_RECORDED"
    DICOM_DECLARED = "DICOM_DECLARED"
    INSTRUMENT_MEASURED = "INSTRUMENT_MEASURED"
    PHANTOM_CERTIFICATE = "PHANTOM_CERTIFICATE"


class ReviewerDecision(StrEnum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    CORRECTIVE_ACTION_REQUIRED = "CORRECTIVE_ACTION_REQUIRED"


class EquipmentQAState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    OUT_OF_CRITERIA = "OUT_OF_CRITERIA"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    CORRECTIVE_ACTION_REQUIRED = "CORRECTIVE_ACTION_REQUIRED"


def _aware_timestamp(value: str) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _sha256(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _norm(value: str | None) -> str | None:
    if value is None:
        return None
    result = " ".join(value.strip().casefold().split())
    return result or None


def _json_safe(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class QAProtocol:
    """A versioned, scoped test procedure; thresholds are not defined here."""

    protocol_id: str
    authority: str
    document_reference: str
    version: str
    test_code: str
    test_name: str
    applicable_manufacturer: str
    applicable_model: str
    applicable_software_versions: tuple[str, ...] = ()
    software_scope_unrestricted: bool = False
    required_condition_names: tuple[str, ...] = ()
    required_measurement_names: tuple[str, ...] = ()
    requires_phantom: bool = True
    reference_uri: str | None = None
    reference_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class PhantomReference:
    phantom_internal_id: str
    phantom_type: str
    manufacturer: str
    model: str
    nominal_thickness_mm: float | None = None
    material_description: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QACondition:
    name: str
    value: str | float | int | bool
    unit: str | None
    source: ConditionSource
    source_tag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class QAMeasurement:
    metric_name: str
    value: float
    unit: str
    method_reference: str
    standard_uncertainty: float | None = None
    instrument_calibration_reference: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QAAcceptanceCriterion:
    """An explicitly authorized criterion; no platform defaults are permitted."""

    metric_name: str
    operator: AcceptanceOperator
    unit: str
    lower_bound: float | None
    upper_bound: float | None
    protocol_id: str
    protocol_version: str
    reference_document: str
    reference_version: str
    reference_section: str
    applicable_manufacturer: str
    applicable_model: str
    applicable_software_versions: tuple[str, ...]
    software_scope_unrestricted: bool
    approved_by_id: str
    approved_by_role: str
    approver_credential_reference: str
    approval_reference: str
    approved_at: str

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class QAEvidenceArtifact:
    artifact_id: str
    kind: EvidenceKind
    content_sha256: str
    media_type: str

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class QAReviewer:
    reviewer_id: str
    role: str
    credential_reference: str
    reviewed_at: str
    decision: ReviewerDecision
    signoff_reference: str

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class EquipmentQARecord:
    record_id: str
    scanner_profile_id: str
    scanner_manufacturer: str
    scanner_model: str
    scanner_software_versions: tuple[str, ...]
    performed_at: str
    protocol: QAProtocol
    phantom: PhantomReference | None
    conditions: tuple[QACondition, ...]
    measurements: tuple[QAMeasurement, ...]
    criteria: tuple[QAAcceptanceCriterion, ...]
    evidence: tuple[QAEvidenceArtifact, ...]
    reviewer: QAReviewer | None = None
    record_schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_schema_version": self.record_schema_version,
            "record_id": self.record_id,
            "scanner_profile_id": self.scanner_profile_id,
            "scanner_manufacturer": self.scanner_manufacturer,
            "scanner_model": self.scanner_model,
            "scanner_software_versions": list(self.scanner_software_versions),
            "performed_at": self.performed_at,
            "protocol": self.protocol.to_dict(),
            "phantom": None if self.phantom is None else self.phantom.to_dict(),
            "conditions": [item.to_dict() for item in self.conditions],
            "measurements": [item.to_dict() for item in self.measurements],
            "criteria": [item.to_dict() for item in self.criteria],
            "evidence": [item.to_dict() for item in self.evidence],
            "reviewer": None if self.reviewer is None else self.reviewer.to_dict(),
        }


@dataclass(frozen=True)
class CriterionComparison:
    metric_name: str
    measured_value: float
    unit: str
    operator: AcceptanceOperator
    lower_bound: float | None
    upper_bound: float | None
    within_criterion: bool

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


@dataclass(frozen=True)
class EquipmentQAEvaluation:
    record_id: str
    state: EquipmentQAState
    comparisons: tuple[CriterionComparison, ...]
    qc_report: QCReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "state": self.state.value,
            "comparisons": [item.to_dict() for item in self.comparisons],
            "qc": self.qc_report.to_dict(),
            "clinical_interpretation": False,
        }


def _criterion_is_well_formed(criterion: QAAcceptanceCriterion) -> bool:
    if not all((
        criterion.metric_name.strip(),
        criterion.unit.strip(),
        criterion.protocol_id.strip(),
        criterion.protocol_version.strip(),
        criterion.reference_document.strip(),
        criterion.reference_version.strip(),
        criterion.reference_section.strip(),
        criterion.applicable_manufacturer.strip(),
        criterion.applicable_model.strip(),
        criterion.approved_by_id.strip(),
        criterion.approver_credential_reference.strip(),
        criterion.approval_reference.strip(),
    )):
        return False
    if criterion.approved_by_role != "MEDICAL_PHYSICIST" or not _aware_timestamp(criterion.approved_at):
        return False
    if not criterion.software_scope_unrestricted and not criterion.applicable_software_versions:
        return False
    if criterion.lower_bound is not None and not _finite_number(criterion.lower_bound):
        return False
    if criterion.upper_bound is not None and not _finite_number(criterion.upper_bound):
        return False
    if criterion.operator is AcceptanceOperator.MINIMUM:
        return criterion.lower_bound is not None and criterion.upper_bound is None
    if criterion.operator is AcceptanceOperator.MAXIMUM:
        return criterion.upper_bound is not None and criterion.lower_bound is None
    if criterion.operator is AcceptanceOperator.RANGE:
        return (
            criterion.lower_bound is not None
            and criterion.upper_bound is not None
            and criterion.lower_bound <= criterion.upper_bound
        )
    return False


def _compare(value: float, criterion: QAAcceptanceCriterion) -> bool:
    if criterion.operator is AcceptanceOperator.MINIMUM:
        return value >= float(criterion.lower_bound)
    if criterion.operator is AcceptanceOperator.MAXIMUM:
        return value <= float(criterion.upper_bound)
    return float(criterion.lower_bound) <= value <= float(criterion.upper_bound)


def evaluate_equipment_qa(record: EquipmentQARecord) -> EquipmentQAEvaluation:
    """Evaluate evidence completeness and explicit criteria; never supply thresholds."""
    blockers: list[str] = []
    checks: list[QCCheck] = []

    if not record.record_id.strip() or not record.scanner_profile_id.strip():
        blockers.append("record_id and scanner_profile_id are required.")
    if not record.scanner_manufacturer.strip() or not record.scanner_model.strip():
        blockers.append("Scanner manufacturer and model are required.")
    if not _aware_timestamp(record.performed_at):
        blockers.append("performed_at must be an ISO-8601 timestamp with timezone.")
    if not all((
        record.protocol.protocol_id.strip(),
        record.protocol.authority.strip(),
        record.protocol.document_reference.strip(),
        record.protocol.version.strip(),
        record.protocol.test_code.strip(),
        record.protocol.test_name.strip(),
        record.protocol.applicable_manufacturer.strip(),
        record.protocol.applicable_model.strip(),
    )):
        blockers.append("The QA protocol requires authority, document, version, test and scope.")
    if record.protocol.reference_sha256 is not None and not _sha256(record.protocol.reference_sha256):
        blockers.append("Protocol reference SHA-256 is invalid.")
    if not record.protocol.software_scope_unrestricted and not record.protocol.applicable_software_versions:
        blockers.append("Protocol software scope must be explicit.")
    if _norm(record.scanner_manufacturer) != _norm(record.protocol.applicable_manufacturer):
        blockers.append("QA protocol manufacturer scope does not match the scanner record.")
    if _norm(record.scanner_model) != _norm(record.protocol.applicable_model):
        blockers.append("QA protocol model scope does not match the scanner record.")
    if record.protocol.applicable_software_versions and not (
        set(record.scanner_software_versions) & set(record.protocol.applicable_software_versions)
    ):
        blockers.append("Scanner software version is outside the QA protocol scope.")
    if not record.protocol.applicable_software_versions and not record.protocol.software_scope_unrestricted:
        blockers.append("Protocol does not define an applicable software version.")

    if record.protocol.requires_phantom:
        if record.phantom is None:
            blockers.append("This protocol requires an identified phantom.")
        elif not all((
            record.phantom.phantom_internal_id.strip(),
            record.phantom.phantom_type.strip(),
            record.phantom.manufacturer.strip(),
            record.phantom.model.strip(),
        )):
            blockers.append("Phantom type, manufacturer, model and internal ID are required.")

    condition_names = [item.name for item in record.conditions]
    if len(condition_names) != len(set(condition_names)):
        blockers.append("Duplicate acquisition condition names are not permitted.")
    for condition in record.conditions:
        if not condition.name.strip() or (
            isinstance(condition.value, (int, float))
            and not isinstance(condition.value, bool)
            and not _finite_number(condition.value)
        ):
            blockers.append("Acquisition conditions require named, finite numeric values.")
            break
    if record.phantom is not None and record.phantom.nominal_thickness_mm is not None and (
        not _finite_number(record.phantom.nominal_thickness_mm)
        or record.phantom.nominal_thickness_mm <= 0
    ):
        blockers.append("Phantom nominal thickness must be positive and finite when supplied.")

    missing_conditions = sorted(set(record.protocol.required_condition_names) - set(condition_names))
    if missing_conditions:
        blockers.append(f"Required acquisition conditions are missing: {', '.join(missing_conditions)}.")

    measurement_names = [item.metric_name for item in record.measurements]
    if len(measurement_names) != len(set(measurement_names)):
        blockers.append("Duplicate measurement metric names are not permitted.")
    missing_measurements = sorted(set(record.protocol.required_measurement_names) - set(measurement_names))
    if missing_measurements:
        blockers.append(f"Required measurement metrics are missing: {', '.join(missing_measurements)}.")

    if not record.evidence:
        blockers.append("At least one immutable evidence artifact is required.")
    for artifact in record.evidence:
        if not artifact.artifact_id.strip() or not artifact.media_type.strip() or not _sha256(artifact.content_sha256):
            blockers.append("Evidence artifact requires ID, media type and a valid SHA-256.")
            break
    if record.protocol.requires_phantom and not any(
        item.kind is EvidenceKind.PHANTOM_IMAGE for item in record.evidence
    ):
        blockers.append("A phantom protocol requires a hashed phantom-image artifact.")

    if not record.measurements:
        blockers.append("At least one measured result is required.")
    for measurement in record.measurements:
        if (
            not measurement.metric_name.strip()
            or not measurement.unit.strip()
            or not measurement.method_reference.strip()
            or not _finite_number(measurement.value)
        ):
            blockers.append("Every measurement requires metric, finite value, unit and method reference.")
            break
        if measurement.standard_uncertainty is not None and (
            not _finite_number(measurement.standard_uncertainty)
            or measurement.standard_uncertainty < 0
        ):
            blockers.append("Measurement uncertainty must be finite and non-negative.")
            break

    comparisons: list[CriterionComparison] = []
    if not blockers:
        criteria_by_metric: dict[str, QAAcceptanceCriterion] = {}
        for criterion in record.criteria:
            if criterion.metric_name in criteria_by_metric:
                blockers.append(f"Duplicate acceptance criterion for metric: {criterion.metric_name}.")
                break
            criteria_by_metric[criterion.metric_name] = criterion

        for measurement in record.measurements:
            criterion = criteria_by_metric.get(measurement.metric_name)
            if criterion is None:
                blockers.append(f"No authorized acceptance criterion for metric: {measurement.metric_name}.")
                break
            if not _criterion_is_well_formed(criterion):
                blockers.append(f"Acceptance criterion is incomplete or not approved for: {measurement.metric_name}.")
                break
            if criterion.unit != measurement.unit:
                blockers.append(f"Measurement/criterion unit mismatch for: {measurement.metric_name}.")
                break
            if (
                criterion.protocol_id != record.protocol.protocol_id
                or criterion.protocol_version != record.protocol.version
                or criterion.reference_version.strip() == ""
                or _norm(criterion.applicable_manufacturer) != _norm(record.scanner_manufacturer)
                or _norm(criterion.applicable_model) != _norm(record.scanner_model)
            ):
                blockers.append(f"Acceptance criterion scope does not match protocol/scanner: {measurement.metric_name}.")
                break
            if criterion.applicable_software_versions and not (
                set(record.scanner_software_versions) & set(criterion.applicable_software_versions)
            ):
                blockers.append(f"Acceptance criterion software scope mismatch: {measurement.metric_name}.")
                break
            if not criterion.applicable_software_versions and not criterion.software_scope_unrestricted:
                blockers.append(f"Acceptance criterion software scope is undefined: {measurement.metric_name}.")
                break
            comparisons.append(CriterionComparison(
                metric_name=measurement.metric_name,
                measured_value=float(measurement.value),
                unit=measurement.unit,
                operator=criterion.operator,
                lower_bound=criterion.lower_bound,
                upper_bound=criterion.upper_bound,
                within_criterion=_compare(float(measurement.value), criterion),
            ))

    if blockers:
        checks.append(QCCheck(
            "qa_record_completeness", QCStatus.ABSTAIN,
            "Equipment QA record is not evaluable; required evidence or scope is incomplete.",
            {"blockers": tuple(blockers)},
        ))
        return EquipmentQAEvaluation(
            record_id=record.record_id,
            state=EquipmentQAState.NOT_EVALUABLE,
            comparisons=tuple(comparisons),
            qc_report=build_qc_report("equipment_qa", checks),
        )

    out_of_criteria = [item.metric_name for item in comparisons if not item.within_criterion]
    checks.extend([
        QCCheck(
            "qa_protocol_scope", QCStatus.PASS,
            "Protocol document/version and scanner scope are explicit and match.",
            {"protocol_id": record.protocol.protocol_id, "protocol_version": record.protocol.version},
        ),
        QCCheck(
            "phantom_and_evidence", QCStatus.PASS,
            "Required phantom identity and hashed evidence artifacts are recorded.",
            {"artifact_count": len(record.evidence), "phantom_required": record.protocol.requires_phantom},
        ),
        QCCheck(
            "measurements_vs_authorized_criteria",
            QCStatus.REVIEW_REQUIRED if out_of_criteria else QCStatus.PASS,
            "One or more measurements fall outside the explicitly approved criteria."
            if out_of_criteria else "All recorded measurements are within the explicitly approved criteria.",
            {"out_of_criteria_metrics": tuple(out_of_criteria), "comparison_count": len(comparisons)},
        ),
    ])

    if out_of_criteria:
        return EquipmentQAEvaluation(
            record_id=record.record_id,
            state=EquipmentQAState.OUT_OF_CRITERIA,
            comparisons=tuple(comparisons),
            qc_report=build_qc_report("equipment_qa", checks),
        )

    reviewer = record.reviewer
    if reviewer is None:
        checks.append(QCCheck(
            "medical_physicist_review", QCStatus.REVIEW_REQUIRED,
            "Within-criterion measurements are not an accepted QA result until a medical physicist signs the record.",
            {"reviewed": False},
        ))
        state = EquipmentQAState.REVIEW_REQUIRED
    elif (
        reviewer.role != "MEDICAL_PHYSICIST"
        or not reviewer.reviewer_id.strip()
        or not reviewer.credential_reference.strip()
        or not reviewer.signoff_reference.strip()
        or not _aware_timestamp(reviewer.reviewed_at)
    ):
        checks.append(QCCheck(
            "medical_physicist_review", QCStatus.REVIEW_REQUIRED,
            "A valid medical-physicist review/credential/sign-off reference is not present.",
            {"reviewed": False, "reviewer_role": reviewer.role},
        ))
        state = EquipmentQAState.REVIEW_REQUIRED
    elif reviewer.decision is ReviewerDecision.ACCEPT:
        checks.append(QCCheck(
            "medical_physicist_review", QCStatus.PASS,
            "A medical-physicist acceptance decision and sign-off reference are recorded.",
            {"reviewed": True, "decision": reviewer.decision.value},
        ))
        state = EquipmentQAState.ACCEPTED
    elif reviewer.decision is ReviewerDecision.REJECT:
        checks.append(QCCheck(
            "medical_physicist_review", QCStatus.REVIEW_REQUIRED,
            "The medical physicist rejected the QA record.",
            {"reviewed": True, "decision": reviewer.decision.value},
        ))
        state = EquipmentQAState.REJECTED
    else:
        checks.append(QCCheck(
            "medical_physicist_review", QCStatus.REVIEW_REQUIRED,
            "The medical physicist requires corrective action.",
            {"reviewed": True, "decision": reviewer.decision.value},
        ))
        state = EquipmentQAState.CORRECTIVE_ACTION_REQUIRED

    return EquipmentQAEvaluation(
        record_id=record.record_id,
        state=state,
        comparisons=tuple(comparisons),
        qc_report=build_qc_report("equipment_qa", checks),
    )


class EquipmentQARegistryStore:
    """Single-writer, atomic JSON store for immutable equipment QA records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": "1.0", "records": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") != "1.0" or not isinstance(data.get("records"), dict):
            raise ValueError("Unsupported or malformed equipment QA registry.")
        return data

    def register(self, record: EquipmentQARecord) -> str:
        data = self._read()
        serialized = record.to_dict()
        existing = data["records"].get(record.record_id)
        if existing is not None:
            if existing == serialized:
                return record.record_id
            raise ValueError("Equipment QA records are immutable; record_id already exists.")
        data["records"][record.record_id] = serialized
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as stream:
                temp_path = stream.name
                json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None and os.path.exists(temp_path):
                os.unlink(temp_path)
        return record.record_id

    def get(self, record_id: str) -> dict[str, Any] | None:
        return self._read()["records"].get(record_id)

    def list_records(self, scanner_profile_id: str | None = None) -> tuple[dict[str, Any], ...]:
        records = self._read()["records"].values()
        if scanner_profile_id is not None:
            records = (
                item for item in records
                if item.get("scanner_profile_id") == scanner_profile_id
            )
        return tuple(records)
