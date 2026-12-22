from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from oncoprecision_lab.canonical.base import CanonicalEntity
from oncoprecision_lab.foundation.enums import IdentityResolution
from oncoprecision_lab.foundation.errors import ContractError


@dataclass(frozen=True, kw_only=True)
class PatientRecord(CanonicalEntity):
    """Grouping unit used for splits. Pseudonymous: carries no direct identifiers."""
    KIND: ClassVar[str] = "patient"

    identity_resolution: IdentityResolution
    alternate_source_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.source_record_id in self.alternate_source_ids:
            raise ContractError("alternate_source_ids must not repeat source_record_id")
