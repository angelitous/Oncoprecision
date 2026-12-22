from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref, parse_canonical_id
from oncoprecision_lab.canonical.vocab import BIRADS_VALUES, DENSITY_VALUES
from oncoprecision_lab.foundation.enums import (
    AssertionState, Availability, Concept, FindingCategory, LabelOrigin, LabelScope, VerificationLevel)
from oncoprecision_lab.foundation.errors import ContractError

_VOCAB = {
    Concept.BIRADS: BIRADS_VALUES,
    Concept.FINDING_BIRADS: BIRADS_VALUES,
    Concept.BREAST_DENSITY: DENSITY_VALUES,
    Concept.FINDING_CATEGORY: tuple(c.value for c in FindingCategory),
}
_TARGET_KIND = {LabelScope.IMAGE: "image", LabelScope.BREAST: "breast", LabelScope.STUDY: "study",
                LabelScope.PATIENT: "patient", LabelScope.LESION: "annotation"}


@dataclass(frozen=True, kw_only=True)
class LabelAssertion(CanonicalEntity):
    """A radiologic label with an explicit scope. There is no universal cancer=True/False."""
    KIND: ClassVar[str] = "label"

    concept: Concept
    value: str
    scope: LabelScope
    target_id: str
    origin: LabelOrigin
    verification: VerificationLevel
    completeness: Availability = Availability.AVAILABLE
    state: AssertionState = AssertionState.POSITIVE

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.state in (AssertionState.POSITIVE, AssertionState.EXPLICIT_NEGATIVE) \
                and self.value not in _VOCAB[self.concept]:
            raise ContractError(
                f"value {self.value!r} is outside the controlled vocabulary of {self.concept}; "
                "preserve unmapped source values with state UNKNOWN instead")
        if self.origin is LabelOrigin.HISTOPATHOLOGY:
            raise ContractError(f"{self.concept} is a radiologic concept; histopathology belongs in PathologyRecord")
        if self.scope is LabelScope.SPECIMEN:
            raise ContractError("labels cannot target specimens; use PathologyRecord")
        kind = _TARGET_KIND.get(self.scope)
        if kind is not None:
            check_ref(self.dataset_id, self.target_id, kind, "target_id")
        else:  # scope UNKNOWN: the source did not say; target is the row the value came from
            d, k, _ = parse_canonical_id(self.target_id)
            if d != self.dataset_id or k not in ("image", "breast", "study", "patient", "annotation"):
                raise ContractError("target_id must reference an entity of the same dataset")
