from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Optional

from oncoprecision_lab.canonical.base import CanonicalEntity
from oncoprecision_lab.foundation.enums import AcquisitionType
from oncoprecision_lab.foundation.errors import ContractError


@dataclass(frozen=True, kw_only=True)
class AcquisitionRecord(CanonicalEntity):
    KIND: ClassVar[str] = "acquisition"

    acquisition_type: AcquisitionType = AcquisitionType.UNKNOWN
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    institution_code: Optional[str] = None   # pseudonymous site code, never a name+address
    country: Optional[str] = None
    detector_type: Optional[str] = None
    kvp: Optional[float] = None
    exposure_mas: Optional[float] = None
    compression_force_n: Optional[float] = None

    def __post_init__(self) -> None:
        super().__post_init__()
        for name in ("kvp", "exposure_mas", "compression_force_n"):
            v = getattr(self, name)
            if v is not None and not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
                raise ContractError(f"{name} must be a positive number or None (None means UNKNOWN)")

    @property
    def domain_key(self) -> str:
        """Acquisition domain used for stratification; unknown parts are explicit."""
        parts = (self.manufacturer, self.model, self.institution_code, self.country)
        return "|".join(p if p else "UNKNOWN" for p in parts)

    @property
    def domain_is_complete(self) -> bool:
        return bool(self.manufacturer and self.model)
