from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from oncoprecision_lab.foundation.enums import EvidenceStatus, Severity
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import sha256_json


@dataclass(frozen=True, kw_only=True)
class EvidenceRecord:
    """Structured result of one validation check, bound to an exact dataset release."""
    check_id: str
    dataset_id: str
    release: str
    status: EvidenceStatus
    severity: Severity
    method: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    n_checked: int = 0
    n_failed: int = 0
    evidence_id: str = ""

    def __post_init__(self) -> None:
        if not (self.check_id and self.dataset_id and self.release and self.method):
            raise ContractError("check_id, dataset_id, release and method are required")
        if self.n_checked < 0 or self.n_failed < 0 or self.n_failed > max(self.n_checked, self.n_failed):
            raise ContractError("invalid counters")
        if self.status is EvidenceStatus.VERIFIED and self.n_failed > 0:
            raise ContractError("a VERIFIED evidence record cannot report failures")
        body = {"check_id": self.check_id, "dataset_id": self.dataset_id, "release": self.release,
                "status": self.status, "severity": self.severity, "method": self.method,
                "message": self.message, "details": self.details,
                "n_checked": self.n_checked, "n_failed": self.n_failed}
        object.__setattr__(self, "evidence_id", sha256_json(body)[:16])
