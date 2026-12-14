"""Shared PHI-minimizing contracts for acquisition, image analysis and QC."""
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class QCStatus(StrEnum):
    PASS = "PASS"
    WARNING = "WARNING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    ABSTAIN = "ABSTAIN"


class QCSeverity(StrEnum):
    INFORMATIONAL = "INFORMATIONAL"
    WARNING = "WARNING"
    HARD_FAILURE = "HARD_FAILURE"


QC_RULESET_VERSION = "1.1.0"


@dataclass(frozen=True)
class QCCheck:
    name: str
    status: QCStatus
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)
    rule_id: str | None = None

    @property
    def severity(self) -> QCSeverity:
        if self.status is QCStatus.ABSTAIN:
            return QCSeverity.HARD_FAILURE
        if self.status in (QCStatus.WARNING, QCStatus.REVIEW_REQUIRED):
            return QCSeverity.WARNING
        return QCSeverity.INFORMATIONAL


@dataclass(frozen=True)
class QCReport:
    status: QCStatus
    checks: tuple[QCCheck, ...]
    stage: str
    ruleset_version: str = QC_RULESET_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "status": self.status.value,
            "ruleset_version": self.ruleset_version,
            "checks": [{
                "name": c.name,
                "rule_id": c.rule_id or c.name,
                "rule_version": self.ruleset_version,
                "severity": c.severity.value,
                "status": c.status.value,
                "message": c.message,
                "details": dict(c.details),
            } for c in self.checks],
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
    pixel_padding_value: int | None = None
    pixel_padding_range_limit: int | None = None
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
    positioner_type: str | None = None
    distance_source_to_detector_mm: float | None = None
    distance_source_to_patient_mm: float | None = None
    positioner_primary_angle_deg: float | None = None
    positioner_primary_angle_direction: str | None = None
    positioner_secondary_angle_deg: float | None = None
    detector_primary_angle_deg: float | None = None
    detector_secondary_angle_deg: float | None = None
    view_code_value: str | None = None
    view_code_scheme: str | None = None
    view_code_meaning: str | None = None
    view_modifier_codes: tuple[tuple[str | None, str | None, str | None], ...] = ()
    partial_view: str | None = None
    breast_implant_present: str | None = None
    body_part_thickness_mm: float | None = None
    compression_force_n: float | None = None
    compression_pressure_kpa: float | None = None
    compression_contact_area_mm2: float | None = None
    kvp: float | None = None
    xray_tube_current_ma: float | None = None
    xray_tube_current_ua: float | None = None
    exposure_time_ms: float | None = None
    exposure_time_us: float | None = None
    exposure_mas: float | None = None
    exposure_uas: float | None = None
    exposure_control_mode: str | None = None
    exposure_status: str | None = None
    focal_spots_mm: tuple[float, ...] = ()
    anode_target_material: str | None = None
    filter_type: str | None = None
    filter_materials: tuple[str, ...] = ()
    exposure_index: float | None = None
    target_exposure_index: float | None = None
    deviation_index: float | None = None
    detector_type: str | None = None
    detector_configuration: str | None = None
    detector_mode: str | None = None
    detector_manufacturer_name: str | None = None
    detector_manufacturer_model_name: str | None = None
    detector_conditions_nominal_flag: str | None = None
    detector_temperature_c: float | None = None
    detector_binning: tuple[int, ...] = ()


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
