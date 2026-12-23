"""Operator CLI for preparing and registering a remote Mammo-MX BCQE experiment."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence, Any

from oncoprecision.experiments.registry import ExperimentManifest, ExperimentRegistry, ExperimentRegistryError
from oncoprecision.experiments.remote_bundle import (
    RemoteExperimentBundleError,
    prepare_remote_fcm_experiment,
    validate_remote_fcm_experiment,
)


def _external_registry_path(value: str | Path, repository_root: Path) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_REGISTRY_PATH_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        pass
    else:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_REGISTRY_MUST_BE_OUTSIDE_REPOSITORY")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _repository_path(value: str | Path, repository_root: Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = repository_root / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteExperimentBundleError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(repository_root)
    except (OSError, ValueError) as exc:
        raise RemoteExperimentBundleError(code + "_MUST_BE_REPOSITORY_FILE") from exc
    if not resolved.is_file():
        raise RemoteExperimentBundleError(code + "_NOT_REGULAR_FILE")
    return resolved


def _common_remote_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repository-root", type=Path, default=Path.cwd())
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--audit-output-dir", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, required=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare/register/start a Mammo-MX remote BCQE experiment from a completed "
            "HTTP-Range AIME audit. No whole ZIP archive or TEST DICOM pixel is opened."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare = subparsers.add_parser(
        "prepare",
        help="Validate an admitted remote audit, patient-only split and frozen FCM protocol; create bundle.",
    )
    _common_remote_arguments(prepare)
    prepare.add_argument("--protocol-snapshot", type=Path, required=True)
    prepare.add_argument("--experiment-id", required=True)
    prepare.add_argument("--seed", type=int, default=20261214)
    prepare.add_argument("--samples-per-patient", type=int, default=64)
    prepare.add_argument("--minimum-patients", type=int, default=20)
    prepare.add_argument(
        "--cache-retention-policy",
        choices=("RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"),
        default="EVICT_AFTER_USE",
    )
    prepare.add_argument(
        "--output-root", type=Path, default=Path(".oncoprecision/remote-bcqe-experiments")
    )

    for command in ("register", "start", "validate"):
        item = subparsers.add_parser(command)
        _common_remote_arguments(item)
        item.add_argument("--manifest", type=Path, required=True)
        item.add_argument("--bundle", type=Path, required=True)
        if command in {"register", "start"}:
            item.add_argument("--registry-db", type=Path, required=True)
        if command == "start":
            item.add_argument("--run-id", required=True)
            item.add_argument("--runner", default="oncoprecision-remote-bcqe")
            item.add_argument("--host-class", default="local-operator")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        repository = args.repository_root.expanduser().resolve(strict=True)
        if not (repository / "pyproject.toml").is_file():
            raise RemoteExperimentBundleError("REMOTE_BUNDLE_REPOSITORY_ROOT_INVALID")

        if args.command == "prepare":
            report = prepare_remote_fcm_experiment(
                dataset_record_path=args.dataset_record,
                audit_output_dir=args.audit_output_dir,
                split_manifest_path=args.split_manifest,
                protocol_snapshot_path=args.protocol_snapshot,
                repository_root=repository,
                experiment_id=args.experiment_id,
                seed=args.seed,
                samples_per_patient=args.samples_per_patient,
                minimum_patients=args.minimum_patients,
                cache_retention_policy=args.cache_retention_policy,
                output_root=args.output_root,
            )
        else:
            manifest_path = _repository_path(args.manifest, repository, "REMOTE_BUNDLE_MANIFEST")
            bundle_path = _repository_path(args.bundle, repository, "REMOTE_BUNDLE")
            manifest = ExperimentManifest.from_file(manifest_path)
            common = {
                "manifest_path": manifest_path,
                "bundle_path": bundle_path,
                "dataset_record_path": args.dataset_record,
                "audit_output_dir": args.audit_output_dir,
                "split_manifest_path": args.split_manifest,
                "repository_root": repository,
            }
            if args.command == "validate":
                report = validate_remote_fcm_experiment(**common)
            else:
                registry_path = _external_registry_path(args.registry_db, repository)
                registry = ExperimentRegistry(registry_path)
                if args.command == "register":
                    report = registry.register_remote_verified(manifest, **common)
                else:
                    report = registry.start_remote_verified_run(
                        manifest,
                        **common,
                        run_id=args.run_id,
                        runner=args.runner,
                        host_class=args.host_class,
                    )
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))
        return 0 if report.get("status") not in {"BLOCKED", "NOT_VALID"} else 2
    except (
        RemoteExperimentBundleError,
        ExperimentRegistryError,
        OSError,
        ValueError,
        TypeError,
    ) as exc:
        reason = getattr(exc, "code", None)
        print(json.dumps({
            "schema_version": "1.0",
            "status": "BLOCKED",
            "reason_code": reason if isinstance(reason, str) else str(exc)[:120] or "REMOTE_EXPERIMENT_BUNDLE_FAILED",
            "whole_archive_downloaded": False,
            "dicom_pixels_opened": False,
            "test_pixels_accessed": False,
            "clinical_use_authorized": False,
        }, indent=2, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
