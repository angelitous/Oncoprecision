"""Shared PHI-minimizing contracts."""
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class QCStatus(StrEnum):
    PASS = "PASS"
    WARNING = "WARNING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    ABSTAIN = "ABSTAIN"


@dataclass(frozen=True)
class QCCheck:
    name: str
    status: QCStatus
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class QCReport:
    status: QCStatus
    checks: tuple[QCCheck, ...]
    stage: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage, "status": self.status.value,
            "checks": [{"name": c.name, "status": c.status.value,
                        "message": c.message, "details": dict(c.details)}
                       for c in self.checks],
        }


@dataclass(frozen=True)
class ImageMetadata:
    """Non-identifying metadata subset. Patient IDs and DICOM UIDs are excluded."""
    modality: str | None = None
    manufacturer: str | None = None
    manufacturer_model_name: str | None = None
    image_type: tuple[str, ...] = ()
    view_position: str | None = None
    laterality: str | None = None
    rows: int | None = None
    columns: int | None = None
    bits_allocated: int | None = None
    bits_stored: int | None = None
    high_bit: int | None = None
    pixel_spacing_mm: tuple[float, float] | None = None
    photometric_interpretation: str | None = None
    number_of_frames: int = 1


@dataclass(frozen=True)
class ImageProfile:
    shape: tuple[int, int]
    dtype: str
    minimum: float
    maximum: float
    mean: float
    standard_deviation: float
    percentiles: Mapping[str, float]
    unique_value_count: int
    finite_fraction: float
    pixel_spacing_mm: tuple[float, float] | None
    manufacturer: str | None
    manufacturer_model_name: str | None
    view_position: str | None
    image_type: tuple[str, ...]
