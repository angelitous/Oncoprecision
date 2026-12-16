#!/usr/bin/env python3
"""Audit coded DICOM context headers without exporting clinical code content."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pydicom
from pydicom.dataset import Dataset

SAFE_CODE_SCHEMES = {
    "DCM", "SRT", "SCT", "LN", "UCUM", "NCI", "SNM3", "99SDM",
    "FMA", "CPT", "ICD10CM", "RXNORM", "RFC5646",
}
CODED_VALUE_TAGS = {
    0x00080100,  # CodeValue
    0x00080101,  # ExtendedCodeValue
    0x00080104,  # CodeMeaning
    0x00080119,  # LongCodeValue
    0x00080120,  # URNCodeValue
}
DESIGNATOR_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,16}$")


def iter_contexts(
    dataset: Dataset,
    sequence_path: tuple[str, ...] = (),
) -> Iterable[tuple[Dataset, tuple[str, ...]]]:
    """Walk sequence items while retaining only public DICOM tag paths."""
    yield dataset, sequence_path
    for element in dataset:
        if element.VR != "SQ":
            continue
        next_path = sequence_path + (
            f"{element.tag.group:04X},{element.tag.element:04X}",
        )
        for item in element.value or ():
            yield from iter_contexts(item, next_path)


def safe_designator(dataset: Dataset) -> tuple[str, str]:
    raw = str(getattr(dataset, "CodingSchemeDesignator", "") or "").strip()
    if not raw:
        return "MISSING", "MISSING"
    if not DESIGNATOR_PATTERN.fullmatch(raw):
        return "UNSAFE_FORMAT", "UNSAFE_FORMAT"
    normalized = raw.upper()
    if normalized in SAFE_CODE_SCHEMES:
        return normalized, "ALLOWLISTED_STANDARD"
    return normalized, "UNRECOGNIZED_OR_PRIVATE"


def audit_coded_contexts(dicom_root: Path) -> dict[str, Any]:
    if not dicom_root.is_dir():
        raise FileNotFoundError("SOURCE_DICOM_DIRECTORY_MISSING")

    files = sorted(
        path for path in dicom_root.rglob("*")
        if path.is_file() and not path.is_symlink()
    )
    aggregates: dict[tuple[str, str, str], dict[str, Any]] = {}
    parse_failures = 0
    parsed_files = 0
    coded_items = 0
    coded_files: set[str] = set()

    for file_index, path in enumerate(files):
        try:
            # stop_before_pixels is intentional: this is a header-only audit.
            dataset = pydicom.dcmread(
                str(path),
                force=False,
                stop_before_pixels=True,
            )
        except Exception:
            parse_failures += 1
            continue

        parsed_files += 1
        file_token = str(file_index)
        for current, sequence_path in iter_contexts(dataset):
            if not any(pydicom.tag.Tag(tag) in current for tag in CODED_VALUE_TAGS):
                continue

            designator, classification = safe_designator(current)
            path_label = "/".join(sequence_path) if sequence_path else "ROOT"
            key = (designator, classification, path_label)
            aggregate = aggregates.setdefault(
                key,
                {"items": 0, "files": set()},
            )
            aggregate["items"] += 1
            aggregate["files"].add(file_token)
            coded_items += 1
            coded_files.add(file_token)

    coded_contexts = [
        {
            "coding_scheme_designator": designator,
            "classification": classification,
            "sequence_path": path_label,
            "items": aggregate["items"],
            "files": len(aggregate["files"]),
        }
        for (designator, classification, path_label), aggregate
        in sorted(aggregates.items())
    ]

    return {
        "schema": "mammo-mx-coded-context-audit-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files_discovered": len(files),
        "files_parsed": parsed_files,
        "parse_failures": parse_failures,
        "coded_context_items": coded_items,
        "files_with_coded_context": len(coded_files),
        "coded_contexts": coded_contexts,
        "source_pixel_data_read": False,
        "raw_code_values_exported": False,
        "raw_code_meanings_exported": False,
        "raw_uid_values_exported": False,
        "patient_identifiers_exported": False,
        "source_file_names_exported": False,
        "source_file_paths_exported": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Header-only aggregate audit of DICOM coded contexts."
    )
    parser.add_argument("--dicom-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-count", type=int, default=20)
    args = parser.parse_args()

    report = audit_coded_contexts(args.dicom_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print("MAMMO_MX_CODED_CONTEXT_AUDIT=PASS")
    print(f"FILES_DISCOVERED={report['files_discovered']}")
    print(f"FILES_PARSED={report['files_parsed']}")
    print(f"PARSE_FAILURES={report['parse_failures']}")
    print(f"CODED_CONTEXT_ITEMS={report['coded_context_items']}")
    print(f"FILES_WITH_CODED_CONTEXT={report['files_with_coded_context']}")
    for entry in report["coded_contexts"]:
        print(
            "CODED_CONTEXT="
            f"{entry['coding_scheme_designator']}|"
            f"{entry['classification']}|"
            f"{entry['sequence_path']}|"
            f"items:{entry['items']}|files:{entry['files']}"
        )
    print("SOURCE_PIXEL_DATA_READ=FALSE")
    print("RAW_CODE_VALUES_EXPORTED=FALSE")
    print("RAW_CODE_MEANINGS_EXPORTED=FALSE")
    print("RAW_UID_VALUES_EXPORTED=FALSE")
    print(f"JSON_FILE={args.output}")

    if report["files_discovered"] != args.expected_count:
        print("EXPECTED_FILE_COUNT_MATCH=FALSE")
        return 2
    if report["parse_failures"] or report["files_parsed"] != args.expected_count:
        print("DICOM_HEADER_PARSE=FAIL")
        return 2
    print("EXPECTED_FILE_COUNT_MATCH=TRUE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
