#!/usr/bin/env python3
"""Governed workflow for first Mammo-MX BCQE density training."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def _json_print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit Mammo-MX, create patient-level partitions and train a research-only BCQE baseline."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    template = commands.add_parser(
        "create-record-template",
        help="Write a local dataset-record template which remains REQUIRES_REVIEW.",
    )
    template.add_argument("--output", type=Path, required=True)

    audit = commands.add_parser(
        "audit",
        help="Reconcile Metadata.csv, image files, DICOM headers, pixel decoding and patient linkage.",
    )
    audit.add_argument("--data-root", type=Path, required=True)
    audit.add_argument("--dataset-record", type=Path, required=True)
    audit.add_argument("--identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")

    remote_index = commands.add_parser(
        "index-remote",
        help="Build an encrypted ZIP-member locator index using HTTP ranges; downloads no DICOM bytes.",
    )
    remote_index.add_argument("--metadata-csv", type=Path, required=True)
    remote_index.add_argument("--dataset-record", type=Path, required=True)
    remote_index.add_argument("--locator-db", type=Path, required=True)
    remote_index.add_argument("--output-manifest", type=Path, required=True)
    remote_index.add_argument("--identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")
    remote_index.add_argument("--locator-key-env", default="ONCOPRECISION_LOCATOR_ENCRYPTION_KEY")

    splits = commands.add_parser(
        "make-splits",
        help="Create deterministic train/validation/test partitions grouped by patient.",
    )
    splits.add_argument("--dataset-manifest", type=Path, required=True)
    splits.add_argument("--output", type=Path, required=True)
    splits.add_argument("--seed", type=int, default=20261213)
    splits.add_argument("--train-fraction", type=float, default=0.70)
    splits.add_argument("--validation-fraction", type=float, default=0.15)
    splits.add_argument("--test-fraction", type=float, default=0.15)

    train = commands.add_parser(
        "train",
        help="Fit BCQECNN and evaluate the sealed patient-level test split once.",
    )
    train.add_argument("--data-root", type=Path, required=True)
    train.add_argument("--dataset-manifest", type=Path, required=True)
    train.add_argument("--split-manifest", type=Path, required=True)
    train.add_argument("--dataset-record", type=Path, required=True)
    train.add_argument(
        "--evidence", type=Path, required=True,
        help="Private JSON evidence object; each required gate must be literal true.",
    )
    train.add_argument("--output-dir", type=Path, required=True)
    train.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    train.add_argument("--image-size", type=int, default=512)
    train.add_argument("--batch-size", type=int, default=8)
    train.add_argument("--max-epochs", type=int, default=30)
    train.add_argument("--patience", type=int, default=7)
    train.add_argument("--learning-rate", type=float, default=0.001)
    train.add_argument("--weight-decay", type=float, default=0.0001)
    train.add_argument("--label-smoothing", type=float, default=0.03)
    train.add_argument("--seed", type=int, default=20261213)
    train.add_argument("--bootstrap-draws", type=int, default=1000)

    args = parser.parse_args(argv)
    try:
        if args.command == "create-record-template":
            from oncoprecision.datasets.mammo_mx import write_dataset_record_template
            path = write_dataset_record_template(args.output)
            _json_print({
                "status": "TEMPLATE_CREATED_NOT_ADMITTED",
                "path": str(path),
                "required_action": "Complete local governance evidence and independent privacy review.",
            })
            return 0

        if args.command == "audit":
            from oncoprecision.datasets.mammo_mx import audit_mammo_mx
            secret = os.environ.get(args.identity_key_env)
            if secret is None or len(secret.encode("utf-8")) < 32:
                raise ValueError(
                    f"Environment variable {args.identity_key_env} must contain at least 32 bytes."
                )
            result = audit_mammo_mx(
                data_root=args.data_root,
                dataset_record_path=args.dataset_record,
                identity_key=secret.encode("utf-8"),
            )
            _json_print(result)
            return 0 if result.get("training_eligible") else 2

        if args.command == "index-remote":
            from oncoprecision.datasets.mammo_mx_remote import (
                MammoMXRemoteLocatorCatalog,
                build_mammo_mx_remote_locator_index,
                decode_locator_key,
            )
            identity_secret = os.environ.get(args.identity_key_env)
            locator_secret = os.environ.get(args.locator_key_env)
            if identity_secret is None or len(identity_secret.encode("utf-8")) < 32:
                raise ValueError(
                    f"Environment variable {args.identity_key_env} must contain at least 32 bytes."
                )
            if not locator_secret:
                raise ValueError(
                    f"Environment variable {args.locator_key_env} must contain a base64url 32-byte key."
                )
            catalog = MammoMXRemoteLocatorCatalog(
                args.locator_db,
                identity_key=identity_secret.encode("utf-8"),
                locator_encryption_key=decode_locator_key(locator_secret),
            )
            result = build_mammo_mx_remote_locator_index(
                metadata_csv=args.metadata_csv,
                dataset_record_path=args.dataset_record,
                catalog=catalog,
                output_manifest_path=args.output_manifest,
            )
            _json_print({
                "status": "REMOTE_LOCATOR_INDEX_CREATED",
                "manifest_sha256": result["manifest_sha256"],
                "locator_index_sha256": result["locator_index_sha256"],
                "asset_count": result["asset_count"],
                "patient_count": result["patient_count"],
                "full_cohort_archive_coverage": result["full_cohort_archive_coverage"],
                "pixel_bytes_downloaded": 0,
                "admission_status": result["admission_status"],
                "training_eligible": False,
            })
            return 0 if result["full_cohort_archive_coverage"] is True else 2

        if args.command == "make-splits":
            from oncoprecision.datasets.splits import create_patient_group_splits
            result = create_patient_group_splits(
                dataset_manifest_path=args.dataset_manifest,
                output_path=args.output,
                seed=args.seed,
                train_fraction=args.train_fraction,
                validation_fraction=args.validation_fraction,
                test_fraction=args.test_fraction,
            )
            _json_print({
                "status": "PATIENT_GROUPED_SPLIT_CREATED",
                "split_manifest_sha256": result["split_manifest_sha256"],
                "patient_counts_by_split": result["patient_counts_by_split"],
                "image_counts_by_split": result["image_counts_by_split"],
                "class_patient_counts_by_split": result["class_patient_counts_by_split"],
            })
            return 0

        if args.command == "train":
            evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
            if not isinstance(evidence, dict):
                raise ValueError("EVIDENCE_ROOT_MUST_BE_OBJECT")
            from oncoprecision.training.density import train_density_model
            result = train_density_model(
                data_root=args.data_root,
                dataset_manifest_path=args.dataset_manifest,
                split_manifest_path=args.split_manifest,
                output_dir=args.output_dir,
                repository_root=args.repo_root,
                dataset_record_path=args.dataset_record,
                evidence=evidence,
                image_size=args.image_size,
                batch_size=args.batch_size,
                max_epochs=args.max_epochs,
                patience=args.patience,
                learning_rate=args.learning_rate,
                weight_decay=args.weight_decay,
                label_smoothing=args.label_smoothing,
                seed=args.seed,
                bootstrap_draws=args.bootstrap_draws,
            )
            _json_print(result)
            return 0

    except Exception as exc:
        print(
            f"BCQE_WORKFLOW_BLOCKED: {type(exc).__name__}. "
            "Identifiers, image contents and local paths are not logged.",
            file=sys.stderr,
        )
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
