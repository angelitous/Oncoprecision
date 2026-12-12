"""Shared PHI-minimizing contracts for acquisition, image analysis and QC."""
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
    """Non-identifying DICOM acquisition subset; patient IDs and UIDs are excluded."""
    modality: str | None = None
    sop_class_uid: str | None = None
    transfer_syntax_uid: str | None = None
    transfer_syntax_name: str | None = None
    transfer_syntax_compressed: bool | None = None
    manufacturer: str | None = None
    manufacturer_model_name: str | None = None
    software_versions: tuple[str, ...] = ()
    image_type: tuple[str, ...] = ()
    view_position: str | None = None
    laterality: str | None = None
    rows: int | None = None
    columns: int | None = None
    bits_allocated: int | None = None
    bits_stored: int | None = None
    high_bit: int | None = None
    pixel_representation: int | None = None
    samples_per_pixel: int | None = None
    pixel_spacing_mm: tuple[float, float] | None = None
    imager_pixel_spacing_mm: tuple[float, float] | None = None
    pixel_aspect_ratio: tuple[int, int] | None = None
    photometric_interpretation: str | None = None
    number_of_frames: int = 1
    rescale_slope: float | None = None
    rescale_intercept: float | None = None
    modality_lut_present: bool = False
    voi_lut_present: bool = False
    window_center: tuple[float, ...] = ()
    window_width: tuple[float, ...] = ()
    image_orientation_patient: tuple[float, ...] | None = None
    image_position_patient: tuple[float, ...] | None = None
    acquisition_date_present: bool = False
    private_tags_present: bool = False
    burned_in_annotation: str | None = None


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
    observed_dynamic_range: float
    is_constant: bool
    histogram_counts: tuple[int, ...]
    histogram_edges: tuple[float, ...]
    clipping_potential: str
    lower_code_value_fraction: float
    upper_code_value_fraction: float
