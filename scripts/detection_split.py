"""Create an immutable patient-grouped split for an admitted detection cohort."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile

from oncoprecision.datasets.spatial import (
    SpatialDatasetError,
    canonical_sha256,
    create_patient_grouped_detection_splits,
    load_spatial_manifest,
    validate_detection_split,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _external(path: Path, *, exists: bool) -> Path:
    raw = path.expanduser().absolute()
    if raw.is_symlink() or any(parent.is_symlink() for parent in raw.parents):
        raise SpatialDatasetError("SPLIT_PATH_SYMLINK_REJECTED")
    resolved = raw.resolve(strict=exists)
    try:
        resolved.relative_to(_PROJECT_ROOT)
    except ValueError:
        return resolved
    raise SpatialDatasetError("RESEARCH_SPLITS_MUST_REMAIN_OUTSIDE_GIT")


def _write_new(path: Path, payload: dict) -> None:
    if path.exists():
        raise SpatialDatasetError("SPLIT_OUTPUT_ALREADY_EXISTS")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spatial-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--train-fraction", type=float, default=0.70)
    parser.add_argument("--validation-fraction", type=float, default=0.15)
    parser.add_argument("--test-fraction", type=float, default=0.15)
    parser.add_argument("--minimum-patients", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        manifest_path = _external(args.spatial_manifest, exists=True)
        output_path = _external(args.output, exists=False)
        manifest = load_spatial_manifest(manifest_path)
        split = create_patient_grouped_detection_splits(
            manifest,
            seed=args.seed,
            train_fraction=args.train_fraction,
            validation_fraction=args.validation_fraction,
            test_fraction=args.test_fraction,
            minimum_patients=args.minimum_patients,
        )
        errors = validate_detection_split(split, manifest)
        if errors:
            raise SpatialDatasetError(";".join(errors))
        _write_new(output_path, split)
        print(json.dumps({
            "status": "PATIENT_GROUPED_SPLIT_CREATED",
            "output": str(output_path),
            "split_manifest_sha256": split["split_manifest_sha256"],
            "patient_counts_by_split": split["patient_counts_by_split"],
            "image_counts_by_split": split["image_counts_by_split"],
            "annotation_state_counts_by_split": split["annotation_state_counts_by_split"],
            "unknown_images_excluded_from_loss_and_metrics": split["unknown_images_excluded_from_loss_and_metrics"],
            "label_fields_used_for_partitioning": split["label_fields_used_for_partitioning"],
            "sealed_test_accessed": False,
        }, indent=2))
        return 0
    except (OSError, ValueError, SpatialDatasetError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
