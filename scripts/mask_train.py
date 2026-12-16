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
    parser.add_argument("--dataset", required=True, help="Canonical source dataset ID.")
    parser.add_argument("--task", required=True, help="Canonical target task ID.")
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=repository_root)
    parser.add_argument("--device", help="Optional Torch device such as cpu or cuda:0.")
    args = parser.parse_args(argv)

    try:
        evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        if not isinstance(evidence, dict):
            raise ValueError("EVIDENCE_ROOT_MUST_BE_OBJECT")
        manifest_payload = json.loads(args.mask_manifest.read_text(encoding="utf-8"))
        if (
            manifest_payload.get("dataset_id") != args.dataset
            or manifest_payload.get("target_task_id") != args.task
        ):
            raise ValueError("MASK_MANIFEST_DATASET_OR_TASK_ID_MISMATCH")
        from oncoprecision.training.orchestrator import build_training_plan
        preflight = build_training_plan(
            task_id=args.task,
            dataset_id=args.dataset,
            repository_root=args.repo_root,
            dataset_record_path=args.dataset_record,
            evidence=evidence,
        )
        if not preflight.get("can_execute"):
            print(json.dumps({
                "status": preflight["status"],
                "can_execute": False,
                "preflight": preflight,
            }, indent=2), file=sys.stderr)
            return 2
        result = train_mask_unet(
            data_root=args.data_root,
            mask_manifest_path=args.mask_manifest,
            split_manifest_path=args.split_manifest,
            dataset_record_path=args.dataset_record,
            protocol_path=args.protocol,
            output_dir=args.output_dir,
            repository_root=args.repo_root,
            device_name=args.device,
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
    return 0 if result.get("status") == "MASK_SEGMENTATION_RESEARCH_BASELINE_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
