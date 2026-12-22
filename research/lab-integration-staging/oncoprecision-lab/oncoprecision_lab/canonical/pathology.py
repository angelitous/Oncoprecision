from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Optional

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref
from oncoprecision_lab.foundation.enums import (
    Availability, DiagnosisCategory, Laterality, LabelScope, LinkageStatus, MolecularSubtype,
    TemporalRelation, VerificationLevel)
from oncoprecision_lab.foundation.errors import ContractError


@dataclass(frozen=True, kw_only=True)
class PathologyLinkage:
    status: LinkageStatus = LinkageStatus.UNVERIFIED
    breast_id: Optional[str] = None
    lesion_id: Optional[str] = None       # canonical id of the AnnotationRecord that localizes the lesion
    temporal: TemporalRelation = TemporalRelation.UNKNOWN
    audit_ref: Optional[str] = None       # who/what verified the link (audit file, reviewer code)


@dataclass(frozen=True, kw_only=True)
class PathologyRecord(CanonicalEntity):
    """Histopathology assertion. BI-RADS 6 is NOT a PathologyRecord."""
    KIND: ClassVar[str] = "pathology"

    patient_id: str
    scope: LabelScope
    diagnosis: DiagnosisCategory
    laterality: Laterality = Laterality.UNKNOWN
    specimen_id: Optional[str] = None
    linkage: PathologyLinkage = PathologyLinkage()
    molecular_subtype: MolecularSubtype = MolecularSubtype.UNKNOWN
    verification: VerificationLevel = VerificationLevel.SOURCE_DECLARED
    completeness: Availability = Availability.AVAILABLE
    source_diagnosis_term: Optional[str] = None   # verbatim, never used for logic

    def __post_init__(self) -> None:
        super().__post_init__()
        check_ref(self.dataset_id, self.patient_id, "patient", "patient_id")
        if self.scope not in (LabelScope.PATIENT, LabelScope.BREAST, LabelScope.LESION,
                              LabelScope.SPECIMEN, LabelScope.UNKNOWN):
            raise ContractError(f"pathology scope {self.scope} is not supported")
        lk = self.linkage
        if lk.breast_id is not None:
            check_ref(self.dataset_id, lk.breast_id, "breast", "linkage.breast_id")
        if lk.lesion_id is not None:
            check_ref(self.dataset_id, lk.lesion_id, "annotation", "linkage.lesion_id")
        if lk.status is LinkageStatus.VERIFIED:
            if self.scope in (LabelScope.PATIENT, LabelScope.UNKNOWN):
                raise ContractError("patient-level or unknown-scope pathology cannot have VERIFIED linkage to a breast")
            if self.laterality is Laterality.UNKNOWN or lk.breast_id is None:
                raise ContractError("VERIFIED linkage requires known laterality and a breast_id")
            if lk.temporal is TemporalRelation.UNKNOWN:
                raise ContractError("VERIFIED linkage requires a known temporal relation between imaging and biopsy")
            if self.scope is LabelScope.LESION and lk.lesion_id is None:
                raise ContractError("lesion-scope VERIFIED linkage requires lesion_id")
            if self.scope is LabelScope.SPECIMEN and not self.specimen_id:
                raise ContractError("specimen-scope VERIFIED linkage requires specimen_id")

    @property
    def lesion_level_usable(self) -> bool:
        return (self.linkage.status is LinkageStatus.VERIFIED
                and self.scope in (LabelScope.LESION, LabelScope.SPECIMEN))

    @property
    def breast_level_usable(self) -> bool:
        return (self.linkage.status is LinkageStatus.VERIFIED
                and self.scope in (LabelScope.BREAST, LabelScope.LESION, LabelScope.SPECIMEN))
