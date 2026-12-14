#!/usr/bin/env python3
"""Train one frozen-protocol U-Net target from an adjudicated mask manifest."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.segmentation import (
    SegmentationTrainingError,
    train_mask_unet,
)


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Train one task-specific 2D U-Net from a canonical adjudicated mask manifest. "
            "Requires ACCEPTED AIME governance, patient-level splits, a FROZEN Research OS "
            "protocol and a hash-linked freeze receipt."
        )
    )
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--mask-manifest", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=repository_root)
    parser.add_argument("--device", help="Optional Torch device such as cpu or cuda:0.")
    parser.add_argument(
        "--experiment-id",
        help="Optional immutable Experiment Registry experiment ID with a verified active RUN_STARTED receipt.",
    )
    parser.add_argument(
        "--experiment-bundle",
        type=Path,
        help="Verified experiment bundle path inside the repository; required with --experiment-id.",
    )
    parser.add_argument(
        "--experiment-registry",
        type=Path,
        help="SQLite Experiment Registry path; defaults to .oncoprecision/experiments.sqlite3.",
    )
    parser.add_argument("--trust-store", type=Path, help="Optional executor trust store for result attestation.")
    parser.add_argument("--result-report", default="result-report.json")
    args = parser.parse_args(argv)

    try:
        result = train_mask_unet(
            data_root=args.data_root,
            mask_manifest_path=args.mask_manifest,
            split_manifest_path=args.split_manifest,
            dataset_record_path=args.dataset_record,
            protocol_path=args.protocol,
            output_dir=args.output_dir,
            repository_root=args.repo_root,
            device_name=args.device,
            experiment_id=args.experiment_id,
            experiment_bundle_path=args.experiment_bundle,
            experiment_registry_path=args.experiment_registry,
            experiment_trust_store_path=args.trust_store,
            result_report_path=args.result_report,
        )
    except (SegmentationTrainingError, OSError, ValueError, TypeError, RuntimeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": (
                str(exc) if isinstance(exc, SegmentationTrainingError)
                else type(exc).__name__
            ),
            "message": (
                "Segmentation training did not complete. A claimed sealed-test receipt "
                "is one-time and is not automatically reset."
            ),
        }, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    registry_result = result.get("experiment_registry_registration")
    registry_failed = (
        isinstance(registry_result, dict)
        and registry_result.get("status") == "REGISTRATION_FAILED"
    )
    if registry_failed:
        return 2
    return 0 if result.get("status") == "MASK_SEGMENTATION_RESEARCH_BASELINE_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
