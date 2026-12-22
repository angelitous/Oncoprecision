#!/usr/bin/env python3
"""Run the INbreast OsiriX XML metadata-only audit."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.datasets.inbreast import (
    INbreastAuditError,
    audit_inbreast_xml_metadata,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audit INbreast OsiriX XML/Plist annotations without opening DICOM files, "
            "rasterizing masks or claiming dataset rights."
        )
    )
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--xml-directory", type=Path, required=True)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = audit_inbreast_xml_metadata(
            data_root=args.data_root,
            xml_directory=args.xml_directory,
            dataset_record_path=args.dataset_record,
            output_dir=args.output_dir,
        )
    except (INbreastAuditError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": (
                str(exc) if isinstance(exc, INbreastAuditError)
                else type(exc).__name__
            ),
            "message": (
                "INbreast XML metadata audit did not pass structural/provenance checks. "
                "This command never establishes dataset reuse permission."
            ),
        }, indent=2), file=sys.stderr)
        return 2
    print(json.dumps({
        "status": report["status"],
        "dataset_id": report["dataset_id"],
        "adapter_status": report["adapter_status"],
        "aime_admission_status": report["aime_admission_status"],
        "academic_research_use_gate": report["academic_research_use_gate"],
        "training_eligible": report["training_eligible"],
        "xml_file_count": report["xml_file_count"],
        "image_record_count": report["image_record_count"],
        "roi_count": report["roi_count"],
        "roi_counts_by_type": report["roi_counts_by_type"],
        "coordinate_semantics_status": report["coordinate_semantics_status"],
        "audit_sha256": report["audit_sha256"],
        "blocker_count": len(report["blockers"]),
        "report": str(
            Path(args.output_dir).expanduser().absolute()
            / "inbreast_xml_metadata_audit.json"
        ),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
