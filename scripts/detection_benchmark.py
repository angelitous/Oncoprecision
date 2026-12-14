#!/usr/bin/env python3
"""Freeze, preflight and run the paired Detection Intelligence benchmark."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.detection import (
    DetectionTrainingError,
    freeze_detection_benchmark_manifest,
    preflight_spatial_detector_benchmark,
    train_spatial_detector_benchmark,
)


def _add_inputs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--spatial-manifest", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument(
        "--protocol",
        type=Path,
        default=Path("docs/research/pathways/full-field-detection/PROTOCOL.json"),
    )
    parser.add_argument(
        "--benchmark-manifest",
        type=Path,
        default=Path("docs/research/pathways/full-field-detection/BENCHMARK.json"),
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    freeze = subparsers.add_parser("freeze", help="Bind the candidate set to an exact accepted dataset and split.")
    _add_inputs(freeze)
    freeze.add_argument("--approver-role", required=True)
    freeze.add_argument("--rationale", required=True)

    preflight = subparsers.add_parser("preflight", help="Validate governance and train/validation files without opening test DICOMs.")
    _add_inputs(preflight)

    train = subparsers.add_parser("train", help="Train all three candidates and consume one shared sealed-test release.")
    _add_inputs(train)
    train.add_argument("--output-dir", type=Path, required=True)
    train.add_argument("--device", help="Optional torch device, for example cpu or cuda:0.")

    args = parser.parse_args(argv)
    try:
        if args.command == "freeze":
            result = freeze_detection_benchmark_manifest(
                data_root=args.data_root,
                spatial_manifest_path=args.spatial_manifest,
                split_manifest_path=args.split_manifest,
                dataset_record_path=args.dataset_record,
                benchmark_manifest_path=args.benchmark_manifest,
                protocol_path=args.protocol,
                repository_root=args.repo_root,
                approver_role=args.approver_role,
                freeze_rationale=args.rationale,
            )
        elif args.command == "preflight":
            result = preflight_spatial_detector_benchmark(
                data_root=args.data_root,
                spatial_manifest_path=args.spatial_manifest,
                split_manifest_path=args.split_manifest,
                dataset_record_path=args.dataset_record,
                protocol_path=args.protocol,
                benchmark_manifest_path=args.benchmark_manifest,
                repository_root=args.repo_root,
            )
        else:
            result = train_spatial_detector_benchmark(
                data_root=args.data_root,
                spatial_manifest_path=args.spatial_manifest,
                split_manifest_path=args.split_manifest,
                dataset_record_path=args.dataset_record,
                protocol_path=args.protocol,
                benchmark_manifest_path=args.benchmark_manifest,
                output_dir=args.output_dir,
                repository_root=args.repo_root,
                device_name=args.device,
            )
    except (DetectionTrainingError, OSError, ValueError, TypeError) as exc:
        code = str(exc) if isinstance(exc, DetectionTrainingError) else type(exc).__name__
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": code,
            "message": (
                "Freeze/preflight do not open test DICOMs. Train can consume the shared one-time "
                "test receipt only after all three validation candidate artifacts are verified."
            ),
        }, indent=2, ensure_ascii=False), file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    allowed = {
        "BENCHMARK_FROZEN_COMMIT_REQUIRED",
        "READY_FOR_TRAINING",
        "READY_AFTER_OPTIONAL_DEPENDENCIES",
        "DETECTION_MULTI_FAMILY_BENCHMARK_COMPLETE",
    }
    return 0 if result.get("status") in allowed else 2


if __name__ == "__main__":
    raise SystemExit(main())
