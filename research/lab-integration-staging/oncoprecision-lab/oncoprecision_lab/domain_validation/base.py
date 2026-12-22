from __future__ import annotations

from typing import Any, Optional

from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.foundation.enums import EvidenceStatus, Severity

_SEVERITY = {EvidenceStatus.VERIFIED: Severity.INFO, EvidenceStatus.NOT_APPLICABLE: Severity.INFO,
             EvidenceStatus.NOT_VERIFIED: Severity.WARNING, EvidenceStatus.FAILED: Severity.ERROR}


def evidence(check: str, snap: DatasetSnapshot, status: EvidenceStatus, message: str, *, method: str,
             details: Optional[dict[str, Any]] = None, n_checked: int = 0, n_failed: int = 0,
             severity: Optional[Severity] = None) -> EvidenceRecord:
    return EvidenceRecord(check_id=check, dataset_id=snap.dataset_id, release=snap.release, status=status,
                          severity=severity or _SEVERITY[status], method=method, message=message,
                          details=details or {}, n_checked=n_checked, n_failed=n_failed)


def sample(items, limit: int = 10) -> list:
    return list(items)[:limit]
