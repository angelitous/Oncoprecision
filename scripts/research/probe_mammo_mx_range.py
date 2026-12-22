"""Probe byte-range support for all pinned Mammo-MX Zenodo archive URLs.

This command performs one one-byte GET per archive after loading the small
Zenodo record metadata. It does not download or extract any source archive.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any

from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXRemoteError,
    MammoMXRemoteZipProvider,
    load_mammo_mx_archive_specs,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Probe exact HTTP Range capability for the pinned Mammo-MX release."
    )
    parser.add_argument("--timeout-seconds", type=float, default=45.0)
    args = parser.parse_args()

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "record_id": 17740027,
        "source_version": "1.0.0",
        "operation": "ONE_BYTE_HTTP_RANGE_PROBE_ONLY",
        "archive_count_expected": 13,
        "full_archive_downloaded": False,
        "archive_results": [],
    }

    try:
        archives = load_mammo_mx_archive_specs(timeout_seconds=args.timeout_seconds)
    except MammoMXRemoteError as exc:
        report["status"] = "BLOCKED"
        report["reason_code"] = exc.code
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2

    provider = MammoMXRemoteZipProvider(timeout_seconds=args.timeout_seconds)
    all_passed = True
    for archive in archives:
        try:
            identity = provider.probe_archive(archive)
            report["archive_results"].append(
                {
                    "archive": archive.name,
                    "status": "RANGE_206_VERIFIED",
                    "archive_size_bytes": identity.size_bytes,
                    "final_host": identity.host,
                    "strong_etag_fingerprint": hashlib.sha256(
                        identity.etag.encode("utf-8")
                    ).hexdigest()[:16],
                    "range_bytes_requested": 1,
                    "full_archive_downloaded": False,
                }
            )
        except MammoMXRemoteError as exc:
            all_passed = False
            report["archive_results"].append(
                {
                    "archive": archive.name,
                    "status": "BLOCKED",
                    "reason_code": exc.code,
                    "full_archive_downloaded": False,
                }
            )

    report["status"] = "PASS" if all_passed and len(archives) == 13 else "BLOCKED"
    report["archives_probed"] = len(report["archive_results"])
    report["full_archive_downloaded"] = False
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
