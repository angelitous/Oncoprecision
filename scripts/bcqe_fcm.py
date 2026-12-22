#!/usr/bin/env python3
"""Run the exploratory, patient-grouped BCQE B0/B1 FCM workflow."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.bcqe_fcm import (
    BCQEFuzzyTrainingError,
    run_bcqe_fcm,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run exploratory B0 intensity and B1 multi-feature FCM on an "
            "admitted Mammo-MX cohort. Set ONCOPRECISION_IDENTITY_KEY to the same secret used by AIME. "
            "Test-patient DICOM files remain unaccessed until protocol freeze; this is not supervised tissue segmentation."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="Fit patient-grouped B0/B1 FCM and generate downsampled membership previews.",
    )
    run.add_argument("--data-root", type=Path, required=True)
    run.add_argument("--dataset-manifest", type=Path, required=True)
    run.add_argument(
        "--dataset-record",
        type=Path,
        help="Accepted AIME governance record; defaults to DATA_ROOT/dataset_record.local.json.",
    )
    run.add_argument("--output-dir", type=Path, required=True)
    run.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    run.add_argument("--registry", type=Path)
    run.add_argument("--seed", type=int, default=20261214)
    run.add_argument("--samples-per-patient", type=int, default=64)
    run.add_argument("--max-iterations", type=int, default=150)
    run.add_argument("--stability-repeats", type=int, default=3)
    run.add_argument("--map-images-per-split", type=int, default=4)
    run.add_argument("--map-side", type=int, default=512)
    run.add_argument("--minimum-patients", type=int, default=20)
    args = parser.parse_args(argv)

    record_path = args.dataset_record or args.data_root / "dataset_record.local.json"
    try:
        result = run_bcqe_fcm(
            data_root=args.data_root,
            dataset_manifest_path=args.dataset_manifest,
            dataset_record_path=record_path,
            output_dir=args.output_dir,
            repository_root=args.repo_root,
            registry_path=args.registry,
            seed=args.seed,
            samples_per_patient=args.samples_per_patient,
            max_iterations=args.max_iterations,
            stability_repeats=args.stability_repeats,
            map_images_per_split=args.map_images_per_split,
            map_side=args.map_side,
            minimum_patients=args.minimum_patients,
        )
    except (BCQEFuzzyTrainingError, OSError, ValueError, TypeError) as exc:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "reason_code": str(exc) if isinstance(exc, BCQEFuzzyTrainingError)
                    else type(exc).__name__,
                    "message": (
                        "BCQE FCM did not complete. Source identifiers, local paths "
                        "and image contents are not logged."
                    ),
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") == "EXPLORATORY_CLUSTERING_COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
