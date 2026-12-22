from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Optional

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref
from oncoprecision_lab.foundation.enums import (
    AssertionState, Availability, Laterality, LocalizationBasis, Split, ViewPosition)
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import is_sha256
from oncoprecision_lab.foundation.provenance import is_unsafe_path


@dataclass(frozen=True, kw_only=True)
class ScaleInfo:
    """Physical pixel scale. Unknown spacing never justifies reporting millimetres."""
    state: Availability = Availability.UNKNOWN
    row_mm: Optional[float] = None
    col_mm: Optional[float] = None
    source: Optional[str] = None

    def __post_init__(self) -> None:
        if self.state is Availability.AVAILABLE:
            for v in (self.row_mm, self.col_mm):
                if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
                    raise ContractError("AVAILABLE scale requires positive row_mm and col_mm")
        elif self.row_mm is not None or self.col_mm is not None:
            raise ContractError("row_mm/col_mm must be None unless state is AVAILABLE")

    @property
    def known(self) -> bool:
        return self.state is Availability.AVAILABLE


@dataclass(frozen=True, kw_only=True)
class ImageRecord(CanonicalEntity):
    KIND: ClassVar[str] = "image"

    patient_id: str
    study_id: str
    breast_id: str
    laterality: Laterality
    view: ViewPosition
    acquisition_id: Optional[str] = None
    rows: Optional[int] = None
    cols: Optional[int] = None
    scale: ScaleInfo = ScaleInfo()
    original_file: Optional[str] = None
    file_sha256: Optional[str] = None
    pixel_sha256: Optional[str] = None
    published_split: Split = Split.UNASSIGNED
    localization_state: AssertionState = AssertionState.UNKNOWN
    localization_basis: LocalizationBasis = LocalizationBasis.NO_ANNOTATION_SOURCE

    def __post_init__(self) -> None:
        super().__post_init__()
        check_ref(self.dataset_id, self.patient_id, "patient", "patient_id")
        check_ref(self.dataset_id, self.study_id, "study", "study_id")
        check_ref(self.dataset_id, self.breast_id, "breast", "breast_id")
        if self.acquisition_id is not None:
            check_ref(self.dataset_id, self.acquisition_id, "acquisition", "acquisition_id")
        for name in ("rows", "cols"):
            v = getattr(self, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
                raise ContractError(f"{name} must be a positive integer or None (None means UNKNOWN)")
        if self.original_file is not None and is_unsafe_path(self.original_file):
            raise ContractError("original_file must be a safe relative path (privacy)")
        for name in ("file_sha256", "pixel_sha256"):
            v = getattr(self, name)
            if v is not None and not is_sha256(v):
                raise ContractError(f"{name} must be a lowercase SHA-256 hex digest or None")
        annotated = self.localization_basis is LocalizationBasis.ANNOTATED
        if (self.localization_state is AssertionState.POSITIVE) != annotated:
            raise ContractError("localization_state POSITIVE requires basis ANNOTATED, and vice versa")
        if (self.localization_state is AssertionState.EXPLICIT_NEGATIVE) != (
                self.localization_basis is LocalizationBasis.SOURCE_DECLARES_NO_FINDING):
            raise ContractError("EXPLICIT_NEGATIVE requires basis SOURCE_DECLARES_NO_FINDING, and vice versa")
