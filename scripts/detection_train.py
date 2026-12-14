#!/usr/bin/env python3
"""Train the frozen-protocol full-field mammography detection baseline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.detection import (
    DetectionTrainingError,
    train_spatial_detector,
)


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Train a non-pretrained Faster R-CNN research baseline from a canonical "
            "patient-grouped spatial manifest. Requires a FROZEN dataset-specific "
            "protocol, hash-linked freeze record and ACCEPTED AIME DatasetRecord."
        )
    )
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--spatial-manifest", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=repository_root)
    parser.add_argument(
        "--device",
        help="Optional Torch device such as cpu or cuda:0; defaults to CUDA when available.",
    )
    args = parser.parse_args(argv)

    try:
        result = train_spatial_detector(
            data_root=args.data_root,
            spatial_manifest_path=args.spatial_manifest,
            split_manifest_path=args.split_manifest,
            dataset_record_path=args.dataset_record,
            protocol_path=args.protocol,
            output_dir=args.output_dir,
            repository_root=args.repo_root,
            device_name=args.device,
        )
    except (DetectionTrainingError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": (
                str(exc) if isinstance(exc, DetectionTrainingError)
                else type(exc).__name__
            ),
            "message": (
                "Detection training did not complete. The test-access receipt, "
                "when created, is one-time and is not automatically reset."
            ),
        }, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") == "DETECTION_RESEARCH_BASELINE_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
