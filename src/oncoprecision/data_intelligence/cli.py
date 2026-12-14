from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import asdict
from pathlib import Path

from .catalog import get_dataset, list_datasets
from .physionet import PhysioNetCLI, PhysioNetError
from .security import default_data_root, ensure_private_data_root
from .vindr_mammo import (
    SLUG,
    VERSION,
    audit_vindr_mammo,
    iter_vindr_records,
)

ANNOTATION_FILES = (
    "metadata.csv",
    "breast-level_annotations.csv",
    "finding_annotations.csv",
)
FULL_FILES = (*ANNOTATION_FILES, "images/*/*.dicom")


def _json(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _patterns(profile: str) -> tuple[str, ...]:
    return ANNOTATION_FILES if profile == "annotations" else FULL_FILES


def _root(value: str | None) -> Path:
    return ensure_private_data_root(value or default_data_root())


def _catalog(_: argparse.Namespace) -> int:
    _json([asdict(item) for item in list_datasets()])
    return 0


def _plan(args: argparse.Namespace) -> int:
    spec = get_dataset(args.dataset)
    if spec.slug != SLUG:
        print("This source does not have an automated remote connector yet.", file=sys.stderr)
        return 2
    root = _root(args.data_root)
    output = root / SLUG / VERSION
    profile = args.profile
    patterns = _patterns(profile)
    _json(
        {
            "dataset": SLUG,
            "version": VERSION,
            "source": "PhysioNet",
            "profile": profile,
            "destination": str(output),
            "include_patterns": list(patterns),
            "execution": "NOT_STARTED",
            "credentials": "LOCAL_PHYSIONET_LOGIN_ONLY",
            "estimated_scope": (
                "three CSV annotation/metadata files"
                if profile == "annotations"
                else "three CSV files plus all 20,000 expected DICOM images; substantial disk and network use"
            ),
            "next_command": (
                f"python -m oncoprecision.data_intelligence.cli acquire --dataset {SLUG} "
                f"--profile {profile} --execute"
            ),
        }
    )
    return 0


def _login(_: argparse.Namespace) -> int:
    try:
        print(PhysioNetCLI().login())
    except PhysioNetError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


def _access(args: argparse.Namespace) -> int:
    spec = get_dataset(args.dataset)
    if spec.slug != SLUG or not spec.version:
        print("No automated PhysioNet access check is registered for this dataset.", file=sys.stderr)
        return 2
    try:
        status = PhysioNetCLI().access(spec.slug, spec.version)
    except PhysioNetError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    _json(
        {
            "dataset": spec.slug,
            "version": spec.version,
            "authenticated": status.authenticated,
            "can_download": status.can_download,
            "requirements": list(status.requirements),
            "status": status.raw_status,
            "account_identity_emitted": False,
        }
    )
    return 0 if status.can_download else 3


def _acquire(args: argparse.Namespace) -> int:
    spec = get_dataset(args.dataset)
    if spec.slug != SLUG or not spec.version:
        print("No automated remote acquisition connector is registered for this dataset.", file=sys.stderr)
        return 2

    root = _root(args.data_root)
    output = root / SLUG / VERSION
    patterns = _patterns(args.profile)
    output.mkdir(parents=True, exist_ok=True)
    client = PhysioNetCLI()

    try:
        access = client.access(SLUG, VERSION)
    except PhysioNetError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if not access.can_download:
        _json(
            {
                "dataset": SLUG,
                "access": "BLOCKED",
                "can_download": False,
                "requirements": list(access.requirements),
                "download_started": False,
                "next_step": "Complete the outstanding requirements in the licensee's own PhysioNet account.",
            }
        )
        return 3

    try:
        client.download(
            slug=SLUG,
            version=VERSION,
            output_dir=output,
            include=patterns,
            jobs=args.jobs,
            dry_run=not args.execute,
        )
        if not args.execute:
            _json(
                {
                    "dataset": SLUG,
                    "access": "AUTHORIZED",
                    "download": "DRY_RUN_COMPLETE",
                    "profile": args.profile,
                    "destination": str(output),
                    "include_patterns": list(patterns),
                    "data_downloaded": False,
                }
            )
            return 0

        client.verify(
            dataset_dir=output,
            slug=SLUG,
            version=VERSION,
            include=patterns,
            jobs=args.jobs,
        )
        report = audit_vindr_mammo(
            root,
            require_images=args.profile == "all",
            create_manifest=True,
        )
    except (PhysioNetError, FileNotFoundError, ValueError, OSError) as exc:
        print(f"Acquisition/validation failed: {exc}", file=sys.stderr)
        return 4

    _json(
        {
            "dataset": SLUG,
            "download": "COMPLETE",
            "checksum_verification": "PASS",
            "audit": asdict(report),
            "data_destination": str(output),
            "data_uploaded_to_git": False,
        }
    )
    return 0 if report.status == "PASS" else 5


def _audit(args: argparse.Namespace) -> int:
    root = _root(args.data_root)
    try:
        report = audit_vindr_mammo(
            root,
            require_images=not args.annotations_only,
            create_manifest=True,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"VinDr-Mammo audit failed: {exc}", file=sys.stderr)
        return 4
    _json(asdict(report))
    return 0 if report.status == "PASS" else 5


def _sample_decode(args: argparse.Namespace) -> int:
    try:
        from oncoprecision.image_intelligence.dicom import read_dicom

        root = _root(args.data_root)
        sample_size = max(1, args.sample_size)
        rng = random.Random(args.seed)
        reservoir = []
        for index, record in enumerate(iter_vindr_records(root), start=1):
            if len(reservoir) < sample_size:
                reservoir.append(record)
            else:
                replacement = rng.randint(1, index)
                if replacement <= sample_size:
                    reservoir[replacement - 1] = record

        if not reservoir:
            raise ValueError("No VinDr-Mammo records are available for decoding")
        decoded = 0
        dimension_mismatches = 0
        failures = 0
        for record in reservoir:
            try:
                frame = read_dicom(record.dicom_path)
                decoded += 1
                if frame.pixels.shape != (record.height, record.width):
                    dimension_mismatches += 1
            except (ValueError, OSError, ImportError):
                failures += 1

        result = {
            "dataset": SLUG,
            "sample_size": len(reservoir),
            "decoded": decoded,
            "dimension_mismatches": dimension_mismatches,
            "decode_failures": failures,
            "evidence_class": "REAL_IMAGE_UNVERIFIED_PHYSICS",
            "patient_or_image_ids_emitted": False,
        }
        _json(result)
        return 0 if decoded == len(reservoir) and dimension_mismatches == 0 else 5
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"Sample decoding failed: {exc}", file=sys.stderr)
        return 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-data",
        description="Secure local dataset access and schema integration for OncoPrecision.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("catalog", help="List registered dataset access adapters.")

    plan = subparsers.add_parser("plan", help="Create a non-downloading acquisition plan.")
    plan.add_argument("--dataset", default=SLUG)
    plan.add_argument("--profile", choices=("annotations", "all"), default="all")
    plan.add_argument("--data-root")

    subparsers.add_parser("login", help="Start the official local PhysioNet browser sign-in.")

    access = subparsers.add_parser("access", help="Check the licensee's own PhysioNet access.")
    access.add_argument("--dataset", default=SLUG)

    acquire = subparsers.add_parser("acquire", help="Download and validate an authorized dataset.")
    acquire.add_argument("--dataset", default=SLUG)
    acquire.add_argument("--profile", choices=("annotations", "all"), default="all")
    acquire.add_argument("--data-root")
    acquire.add_argument("--jobs", type=int, default=4)
    acquire.add_argument(
        "--execute",
        action="store_true",
        help="Actually download. Without this flag, only the official dry-run is executed.",
    )

    audit = subparsers.add_parser("audit", help="Validate original VinDr CSV structure and joins.")
    audit.add_argument("--data-root")
    audit.add_argument("--annotations-only", action="store_true")

    sample = subparsers.add_parser("sample-decode", help="Decode a reproducible sample of real DICOMs.")
    sample.add_argument("--data-root")
    sample.add_argument("--sample-size", type=int, default=64)
    sample.add_argument("--seed", type=int, default=20261214)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "catalog": _catalog,
        "plan": _plan,
        "login": _login,
        "access": _access,
        "acquire": _acquire,
        "audit": _audit,
        "sample-decode": _sample_decode,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
