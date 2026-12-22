from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Optional

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref
from oncoprecision_lab.foundation.enums import StudyGrouping
from oncoprecision_lab.foundation.errors import ContractError


@dataclass(frozen=True, kw_only=True)
class StudyRecord(CanonicalEntity):
    KIND: ClassVar[str] = "study"

    patient_id: str
    grouping: StudyGrouping
    study_ordinal: Optional[int] = None   # position within the patient's studies, when the source defines one

    def __post_init__(self) -> None:
        super().__post_init__()
        check_ref(self.dataset_id, self.patient_id, "patient", "patient_id")
        if self.study_ordinal is not None and (isinstance(self.study_ordinal, bool) or self.study_ordinal < 0):
            raise ContractError("study_ordinal must be a non-negative integer or None")
