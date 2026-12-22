"""Typed dataset provenance and governance contracts."""
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class UsagePermission(StrEnum):
    UNKNOWN = "UNKNOWN"
    ALLOWED = "ALLOWED"
    PROHIBITED = "PROHIBITED"
    REQUIRES_PERMISSION = "REQUIRES_PERMISSION"


class DatasetValidationState(StrEnum):
    UNKNOWN = "UNKNOWN"
    PENDING = "PENDING"
    VALIDATED = "VALIDATED"
    BLOCKED = "BLOCKED"


class GovernanceEvidenceStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    REJECTED = "REJECTED"


class DeidentificationStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    VERIFIED_FOR_RESEARCH = "VERIFIED_FOR_RESEARCH"
    SYNTHETIC_NO_PATIENT_DATA = "SYNTHETIC_NO_PATIENT_DATA"
    REJECTED = "REJECTED"


class DatasetAdmissionStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


@dataclass(frozen=True)
class DatasetRecord:
    dataset_id: str
    name: str
    source: str = "UNKNOWN"
    version: str = "UNKNOWN"
    acquired_or_downloaded_at: str | None = None
    license_id: str = "UNKNOWN"
    license_reference: str | None = None
    modality: str = "UNKNOWN"
    cohort_description: str | None = None
    annotation_schema: str | None = None
    documentation_reference: str | None = None
    version_hash: str | None = None
    validation_status: DatasetValidationState = DatasetValidationState.PENDING
    commercial_use: UsagePermission = UsagePermission.UNKNOWN
    academic_use: UsagePermission = UsagePermission.UNKNOWN
    rights_holder: str = "UNKNOWN"
    permitted_use_scope: str = "UNKNOWN"
    redistribution_conditions: str = "UNKNOWN"
    research_restrictions: str = "UNKNOWN"
    consent_status: GovernanceEvidenceStatus = GovernanceEvidenceStatus.UNKNOWN
    ethics_status: GovernanceEvidenceStatus = GovernanceEvidenceStatus.UNKNOWN
    deidentification_status: DeidentificationStatus = DeidentificationStatus.UNKNOWN
    authorization_date: str | None = None
    authorization_evidence_reference: str | None = None
    responsible_for_intake: str | None = None
    notes: str | None = None

    @property
    def academic_research_use_gate(self) -> str:
        """Fail closed unless rights, ethics, consent and privacy evidence are explicit."""
        if (
            self.validation_status is DatasetValidationState.BLOCKED
            or self.academic_use is UsagePermission.PROHIBITED
            or self.consent_status is GovernanceEvidenceStatus.REJECTED
            or self.ethics_status is GovernanceEvidenceStatus.REJECTED
            or self.deidentification_status is DeidentificationStatus.REJECTED
        ):
            return "BLOCKED"

        def known_text(value: object) -> bool:
            return (
                isinstance(value, str)
                and bool(value.strip())
                and value.strip().upper() != "UNKNOWN"
            )
        license_known = known_text(self.license_id)
        license_reference_present = known_text(self.license_reference)
        authorization_present = (
            known_text(self.authorization_date)
            and known_text(self.authorization_evidence_reference)
        )
        governance_fields_present = all((
            known_text(self.rights_holder),
            known_text(self.permitted_use_scope),
            known_text(self.redistribution_conditions),
            known_text(self.research_restrictions),
            known_text(self.responsible_for_intake),
        ))
        consent_and_ethics_resolved = (
            self.consent_status in (
                GovernanceEvidenceStatus.APPROVED,
                GovernanceEvidenceStatus.NOT_APPLICABLE,
            )
            and self.ethics_status in (
                GovernanceEvidenceStatus.APPROVED,
                GovernanceEvidenceStatus.NOT_APPLICABLE,
            )
        )
        privacy_resolved = self.deidentification_status in (
            DeidentificationStatus.VERIFIED_FOR_RESEARCH,
            DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        )
        if (
            self.validation_status is DatasetValidationState.VALIDATED
            and license_known
            and license_reference_present
            and self.academic_use is UsagePermission.ALLOWED
            and authorization_present
            and governance_fields_present
            and consent_and_ethics_resolved
            and privacy_resolved
        ):
            return "PASS"
        return "REVIEW_REQUIRED"

    @property
    def admission_status(self) -> DatasetAdmissionStatus:
        gate = self.academic_research_use_gate
        if gate == "PASS":
            return DatasetAdmissionStatus.ACCEPTED
        if gate == "BLOCKED":
            return DatasetAdmissionStatus.REJECTED
        return DatasetAdmissionStatus.REQUIRES_REVIEW

    def validate(self) -> None:
        if not self.dataset_id.strip() or not self.name.strip():
            raise ValueError("dataset_id and name must be non-empty.")
        if any(ch.isspace() for ch in self.dataset_id):
            raise ValueError("dataset_id must not contain whitespace.")
        if not isinstance(self.validation_status, DatasetValidationState):
            raise ValueError("validation_status must be a DatasetValidationState.")
        if not isinstance(self.commercial_use, UsagePermission):
            raise ValueError("commercial_use must be a UsagePermission.")
        if not isinstance(self.academic_use, UsagePermission):
            raise ValueError("academic_use must be a UsagePermission.")
        if not isinstance(self.consent_status, GovernanceEvidenceStatus):
            raise ValueError("consent_status must be a GovernanceEvidenceStatus.")
        if not isinstance(self.ethics_status, GovernanceEvidenceStatus):
            raise ValueError("ethics_status must be a GovernanceEvidenceStatus.")
        if not isinstance(self.deidentification_status, DeidentificationStatus):
            raise ValueError("deidentification_status must be a DeidentificationStatus.")
        for field_name in (
            "rights_holder",
            "permitted_use_scope",
            "redistribution_conditions",
            "research_restrictions",
        ):
            if not isinstance(getattr(self, field_name), str):
                raise ValueError(f"{field_name} must be a string.")
        for field_name in (
            "license_reference",
            "authorization_date",
            "authorization_evidence_reference",
            "responsible_for_intake",
        ):
            field_value = getattr(self, field_name)
            if field_value is not None and not isinstance(field_value, str):
                raise ValueError(f"{field_name} must be a string when provided.")
        if self.authorization_date is not None:
            if self.authorization_date.strip().upper() != "UNKNOWN":
                from datetime import date
                try:
                    date.fromisoformat(self.authorization_date)
                except (TypeError, ValueError) as exc:
                    raise ValueError("authorization_date must use ISO YYYY-MM-DD format.") from exc
        if self.version_hash is not None:
            if len(self.version_hash) not in (40, 64) or any(
                ch not in "0123456789abcdefABCDEF" for ch in self.version_hash
            ):
                raise ValueError("version_hash must be a SHA-1 or SHA-256 hexadecimal digest.")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["validation_status"] = self.validation_status.value
        result["commercial_use"] = self.commercial_use.value
        result["academic_use"] = self.academic_use.value
        result["consent_status"] = self.consent_status.value
        result["ethics_status"] = self.ethics_status.value
        result["deidentification_status"] = self.deidentification_status.value
        return result

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "DatasetRecord":
        data = dict(value)
        data["validation_status"] = DatasetValidationState(data.get("validation_status", "PENDING"))
        data["commercial_use"] = UsagePermission(data.get("commercial_use", "UNKNOWN"))
        data["academic_use"] = UsagePermission(data.get("academic_use", "UNKNOWN"))
        data["consent_status"] = GovernanceEvidenceStatus(
            data.get("consent_status", "UNKNOWN")
        )
        data["ethics_status"] = GovernanceEvidenceStatus(
            data.get("ethics_status", "UNKNOWN")
        )
        data["deidentification_status"] = DeidentificationStatus(
            data.get("deidentification_status", "UNKNOWN")
        )
        record = cls(**data)
        record.validate()
        return record


@dataclass(frozen=True)
class DatasetRegistry:
    schema_version: str = "1.0"
    datasets: tuple[DatasetRecord, ...] = ()

    def validate(self) -> None:
        ids = [record.dataset_id for record in self.datasets]
        if len(ids) != len(set(ids)):
            raise ValueError("Dataset registry contains duplicate dataset_id values.")
        for record in self.datasets:
            record.validate()

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version,
                "datasets": [record.to_dict() for record in self.datasets]}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "DatasetRegistry":
        registry = cls(
            schema_version=str(value.get("schema_version", "1.0")),
            datasets=tuple(DatasetRecord.from_dict(item) for item in value.get("datasets", [])),
        )
        registry.validate()
        return registry
