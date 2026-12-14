#!/usr/bin/env python3
"""Validate adjudicated segmentation masks and create patient-level splits."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from oncoprecision.datasets.masks import (
    MaskDatasetError,
    build_mask_split_audit,
    adjudicated_mask_reader_agreement,
    create_patient_grouped_mask_splits,
    load_independent_reader_masks,
    load_mask_manifest,
    pairwise_mask_reader_agreement,
    validate_mask_artifact_file,
    validate_mask_split,
)


def _write_json(path: Path, payload: dict[str, object], repository_root: Path) -> None:
    target = path.expanduser().absolute()
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
        raise MaskDatasetError("OUTPUT_PATH_SYMLINK_REJECTED")
    try:
        target.resolve().relative_to(repository_root.resolve(strict=True))
    except ValueError:
        pass
    else:
        raise MaskDatasetError("RESEARCH_OUTPUT_MUST_REMAIN_OUTSIDE_GIT")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Validate dual-reader adjudicated pixel-mask manifests and create patient-level "
            "splits. No image or mask array is opened by manifest validation or split creation."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="Validate source governance and mask semantics.")
    validate.add_argument("--manifest", type=Path, required=True)

    split = commands.add_parser("make-splits", help="Create deterministic patient-level mask partitions.")
    split.add_argument("--manifest", type=Path, required=True)
    split.add_argument("--output", type=Path, required=True)
    split.add_argument("--seed", type=int, default=20261214)
    split.add_argument("--train-fraction", type=float, default=0.70)
    split.add_argument("--validation-fraction", type=float, default=0.15)
    split.add_argument("--test-fraction", type=float, default=0.15)
    split.add_argument("--minimum-patients", type=int, default=20)
    split.add_argument("--audit-output", type=Path, help="Optional deterministic split-audit JSON output.")

    check = commands.add_parser("validate-split", help="Validate a split against its exact mask manifest.")
    check.add_argument("--manifest", type=Path, required=True)
    check.add_argument("--split-manifest", type=Path, required=True)
    check.add_argument("--audit-output", type=Path)

    audit = commands.add_parser(
        "audit-readers",
        help="Hash-check independent reader masks and report pairwise pixel agreement.",
    )
    audit.add_argument("--manifest", type=Path, required=True)
    audit.add_argument("--data-root", type=Path, required=True)
    audit.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        manifest = load_mask_manifest(args.manifest)
        if args.command == "validate":
            target_summary = {}
            for target in manifest["targets"]:
                target_annotations = [
                    annotation
                    for image in manifest["images"]
                    for annotation in image["target_annotations"]
                    if annotation["target_id"] == target["target_id"]
                ]
                target_summary[target["target_id"]] = {
                    "class_map": target["class_map"],
                    "image_state_counts": {
                        state: sum(item["annotation_state"] == state for item in target_annotations)
                        for state in ("ANNOTATED", "KNOWN_NEGATIVE", "UNKNOWN", "NOT_APPLICABLE")
                    },
                }
            print(json.dumps({
                "status": "ADJUDICATED_MASK_MANIFEST_VALID",
                "dataset_id": manifest["dataset_id"],
                "target_task_id": manifest["target_task_id"],
                "target_family": manifest["target_family"],
                "image_count": len(manifest["images"]),
                "patient_count": len({
                    item["patient_group_hmac_sha256"] for item in manifest["images"]
                }),
                "targets": target_summary,
                "manifest_sha256": manifest["manifest_sha256"],
                "limitations": [
                    "Manifest validation does not establish the truth of expert annotations.",
                    "AIME admission, source rights and adjudication evidence remain independently reviewable.",
                    "No DICOM image or mask array is loaded by this command.",
                ],
            }, indent=2, ensure_ascii=False, sort_keys=True))
            return 0

        if args.command == "audit-readers":
            raw_data_root = args.data_root.expanduser().absolute()
            if raw_data_root.is_symlink() or any(parent.is_symlink() for parent in raw_data_root.parents):
                raise MaskDatasetError("MASK_DATA_ROOT_SYMLINK_REJECTED")
            data_root = raw_data_root.resolve(strict=True)
            try:
                data_root.relative_to(repository_root.resolve(strict=True))
            except ValueError:
                pass
            else:
                raise MaskDatasetError("MASK_DATA_ROOT_MUST_REMAIN_OUTSIDE_GIT")
            if not data_root.is_dir():
                raise MaskDatasetError("MASK_DATA_ROOT_MUST_BE_A_DIRECTORY")
            report_items = []
            for image_index, image in enumerate(manifest["images"]):
                for annotation in image["target_annotations"]:
                    if annotation["annotation_state"] != "ANNOTATED":
                        continue
                    target = next(
                        item for item in manifest["targets"]
                        if item["target_id"] == annotation["target_id"]
                    )
                    artifact = annotation["mask_artifact"]
                    expected_shape = (int(image["height"]), int(image["width"]))
                    adjudicated_mask = validate_mask_artifact_file(
                        artifact,
                        data_root=data_root,
                        expected_shape=expected_shape,
                        class_map=target["class_map"],
                    )
                    reader_masks = load_independent_reader_masks(
                        artifact,
                        data_root=data_root,
                        expected_shape=expected_shape,
                        class_map=target["class_map"],
                    )
                    agreement = pairwise_mask_reader_agreement(
                        reader_masks,
                        class_map=target["class_map"],
                    )
                    adjudication_comparison = adjudicated_mask_reader_agreement(
                        adjudicated_mask,
                        reader_masks,
                        class_map=target["class_map"],
                    )
                    report_items.append({
                        "image_index": image_index,
                        "image_uid": image["image_uid"],
                        "view_position": image["view_position"],
                        "target_id": target["target_id"],
                        "adjudicated_mask_sha256": artifact["sha256"],
                        "reader_count": agreement["reader_count"],
                        "pair_count": agreement["pair_count"],
                        "pairwise_agreement": agreement["pairs"],
                        "adjudicated_vs_reader_agreement": adjudication_comparison["reader_comparisons"],
                    })
            audit_report = {
                "schema_version": "1.0",
                "status": "INDEPENDENT_READER_MASK_AUDIT_COMPLETE",
                "dataset_id": manifest["dataset_id"],
                "dataset_version": manifest["dataset_version"],
                "manifest_sha256": manifest["manifest_sha256"],
                "annotated_image_target_count": len(report_items),
                "items": report_items,
                "limitations": [
                    "Pairwise agreement is descriptive; it is not proof of annotation validity.",
                    "No agreement threshold is inferred. Thresholds must be predeclared in the target-specific protocol.",
                    "Reader identifiers are pseudonymized in the manifest and omitted from this report.",
                    "This audit opens only the consensus and independent reader mask arrays; it does not open source DICOM images.",
                    "Agreement to the consensus output is descriptive, not an independent validation of clinical truth.",
                ],
            }
            _write_json(args.output, audit_report, repository_root)
            print(json.dumps({
                "status": audit_report["status"],
                "dataset_id": audit_report["dataset_id"],
                "annotated_image_target_count": audit_report["annotated_image_target_count"],
                "audit_report_path": str(args.output),
            }, indent=2, ensure_ascii=False, sort_keys=True))
            return 0

        if args.command == "make-splits":
            result = create_patient_grouped_mask_splits(
                manifest,
                seed=args.seed,
                train_fraction=args.train_fraction,
                validation_fraction=args.validation_fraction,
                test_fraction=args.test_fraction,
                minimum_patients=args.minimum_patients,
            )
            _write_json(args.output, result, repository_root)
            audit_result = build_mask_split_audit(result, manifest)
            if args.audit_output is not None:
                _write_json(args.audit_output, audit_result, repository_root)
            print(json.dumps({
                "status": "PATIENT_GROUPED_MASK_SPLIT_CREATED",
                "dataset_id": result["dataset_id"],
                "split_manifest_sha256": result["split_manifest_sha256"],
                "split_audit_sha256": audit_result["split_audit_sha256"],
                "split_audit_output": str(args.audit_output) if args.audit_output is not None else None,
                "patient_counts_by_split": result["patient_counts_by_split"],
                "image_counts_by_split": result["image_counts_by_split"],
                "target_annotation_state_counts": result["target_annotation_state_counts"],
            }, indent=2, ensure_ascii=False, sort_keys=True))
            return 0

        split_manifest = json.loads(args.split_manifest.read_text(encoding="utf-8"))
        errors = validate_mask_split(split_manifest, manifest)
        if errors:
            raise MaskDatasetError(";".join(errors))
        audit_result = build_mask_split_audit(split_manifest, manifest)
        if args.audit_output is not None:
            _write_json(args.audit_output, audit_result, repository_root)
        print(json.dumps({
            "status": "PATIENT_GROUPED_MASK_SPLIT_VALID",
            "dataset_id": manifest["dataset_id"],
            "split_manifest_sha256": split_manifest["split_manifest_sha256"],
            "split_audit_sha256": audit_result["split_audit_sha256"],
            "audit_output": str(args.audit_output) if args.audit_output is not None else None,
            "patient_counts_by_split": split_manifest["patient_counts_by_split"],
            "image_counts_by_split": split_manifest["image_counts_by_split"],
        }, indent=2, ensure_ascii=False, sort_keys=True))
        return 0
    except (MaskDatasetError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc) if isinstance(exc, MaskDatasetError) else type(exc).__name__,
            "message": "The adjudicated mask manifest or patient split did not pass preflight.",
        }, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
