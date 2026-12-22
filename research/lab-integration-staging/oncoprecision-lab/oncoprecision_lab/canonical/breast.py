from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref
from oncoprecision_lab.foundation.enums import Laterality


@dataclass(frozen=True, kw_only=True)
class BreastRecord(CanonicalEntity):
    KIND: ClassVar[str] = "breast"

    patient_id: str
    study_id: str
    laterality: Laterality

    def __post_init__(self) -> None:
        super().__post_init__()
        check_ref(self.dataset_id, self.patient_id, "patient", "patient_id")
        check_ref(self.dataset_id, self.study_id, "study", "study_id")
