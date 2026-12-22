from __future__ import annotations

from dataclasses import dataclass

from oncoprecision_lab.foundation.enums import Severity


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    message: str
