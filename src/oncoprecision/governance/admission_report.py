"""Local research admission report; never grants permissions or modifies records."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from oncoprecision.governance.contracts import DatasetRecord


def assess(record: DatasetRecord) -> dict:
    """Report existing academic admission and separate commercial permission."""
    record.validate()
    gate = record.academic_research_use_gate
    return {
        "dataset_id": record.dataset_id,
        "academic_gate": gate,
        "admission_status": record.admission_status.value,
        "commercial_use": record.commercial_use.value,
        "commercial_use_authorized": False,
        "commercial_note": "Separate documented review required; not granted by academic admission.",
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
