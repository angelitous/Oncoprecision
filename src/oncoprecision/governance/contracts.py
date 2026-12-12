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
    notes: str | None = None

    @property
    def academic_research_use_gate(self) -> str:
        """Fail closed unless academic research rights are explicitly evidenced."""
        if (
            self.validation_status is DatasetValidationState.BLOCKED
            or self.academic_use is UsagePermission.PROHIBITED
        ):
            return "BLOCKED"
        license_known = self.license_id.strip().upper() not in ("", "UNKNOWN")
        license_reference_present = (
            isinstance(self.license_reference, str)
            and bool(self.license_reference.strip())
        )
        if (
            self.validation_status is DatasetValidationState.VALIDATED
            and license_known
            and license_reference_present
            and self.academic_use is UsagePermission.ALLOWED
        ):
            return "PASS"
        return "REVIEW_REQUIRED"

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
        return result

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "DatasetRecord":
        data = dict(value)
        data["validation_status"] = DatasetValidationState(data.get("validation_status", "PENDING"))
        data["commercial_use"] = UsagePermission(data.get("commercial_use", "UNKNOWN"))
        data["academic_use"] = UsagePermission(data.get("academic_use", "UNKNOWN"))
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
