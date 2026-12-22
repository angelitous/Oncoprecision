"""Local research admission report; never grants permissions or modifies records."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


def _known(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() != "UNKNOWN"


def assess(record: DatasetRecord) -> dict[str, Any]:
    """Explain academic admission requirements without authenticating external evidence."""
    record.validate()
    missing: list[str] = []
    blocked: list[str] = []
    if record.validation_status is DatasetValidationState.BLOCKED:
        blocked.append("validation_status=BLOCKED")
    elif record.validation_status is not DatasetValidationState.VALIDATED:
        missing.append("validation_status=VALIDATED")
    if record.academic_use is UsagePermission.PROHIBITED:
        blocked.append("academic_use=PROHIBITED")
    elif record.academic_use is not UsagePermission.ALLOWED:
        missing.append("academic_use=ALLOWED")
    if not _known(record.license_id):
        missing.append("license_id")
    if not _known(record.license_reference):
        missing.append("license_reference")
    if not _known(record.authorization_date):
        missing.append("authorization_date")
    if not _known(record.authorization_evidence_reference):
        missing.append("authorization_evidence_reference")
    for field in (
        "rights_holder", "permitted_use_scope", "redistribution_conditions",
        "research_restrictions", "responsible_for_intake",
    ):
        if not _known(getattr(record, field)):
            missing.append(field)
    for field in ("consent_status", "ethics_status"):
        value = getattr(record, field)
        if value is GovernanceEvidenceStatus.REJECTED:
            blocked.append(f"{field}=REJECTED")
        elif value not in (GovernanceEvidenceStatus.APPROVED, GovernanceEvidenceStatus.NOT_APPLICABLE):
            missing.append(f"{field}=APPROVED_OR_NOT_APPLICABLE")
    if record.deidentification_status is DeidentificationStatus.REJECTED:
        blocked.append("deidentification_status=REJECTED")
    elif record.deidentification_status not in (
        DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
    ):
        missing.append("deidentification_status=VERIFIED_FOR_RESEARCH_OR_SYNTHETIC")
    gate = record.academic_research_use_gate
    commercial = record.commercial_use
    return {
        "dataset_id": record.dataset_id,
        "academic_gate": gate,
        "admission_status": record.admission_status.value,
        "missing_academic_requirements": missing,
        "blocking_conditions": blocked,
        "commercial_use_declared_permission": commercial.value,
        "commercial_use_declared_allowed": commercial is UsagePermission.ALLOWED,
        "commercial_permission_independently_verified": False,
        "commercial_note": (
            "This is only the DatasetRecord declaration. Verify license scope, rights holder, "
            "third-party content and institutional terms independently; academic admission "
            "does not establish commercial permission."
        ),
        "execution_allowed": gate == "PASS",
        "scope": "ACADEMIC_RESEARCH_ONLY",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="Local DatasetRecord JSON")
    args = parser.parse_args()
    try:
        payload = json.loads(args.record.read_text(encoding="utf-8"))
        report = assess(DatasetRecord.from_dict(payload))
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"error": "INVALID_RECORD", "detail": str(exc)}))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["execution_allowed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
