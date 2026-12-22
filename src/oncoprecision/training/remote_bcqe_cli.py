"""Operator command for a preregistered remote Mammo-MX BCQE campaign.

This command consumes an already completed remote audit and an already active
Experiment Registry run. It does not acquire a full archive, rerun the audit,
create an experiment, or open the sealed TEST partition.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

from oncoprecision.datasets import remote_audit_cli
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXRemoteError,
    MammoMXRemoteZipProvider,
    load_mammo_mx_archive_specs,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)
from oncoprecision.experiments.registry import (
    ExperimentRegistry,
    ExperimentRegistryError,
)
from oncoprecision.training.remote_bcqe import (
    RemoteBCQEError,
    _preflight_remote_bcqe_preregistration,
    run_remote_bcqe_fcm_from_audit,
)
from oncoprecision.training.streamed_bcqe import (
    ExperimentArtifactWriter,
    StreamedBCQEError,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_REASON_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,100}$")
_COMPLETION_STATUS = "EXPLORATORY_CLUSTERING_COMPLETE"
_RESULT_FIELDS = (
    "status",
    "experiment_id",
    "run_id",
    "manifest_sha256",
    "result_sha256",
    "event_sha256",
    "sequence_number",
)


class RemoteBCQECommandError(RuntimeError):
    """Safe, reason-coded operator command failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _positive_float(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _existing_external_file(value: str | Path, code: str) -> Path:
    target = remote_audit_cli._external_path(value, code)
    if not target.is_file():
        raise RemoteBCQECommandError(f"{code}_FILE_NOT_FOUND")
    return target


def _existing_external_directory(value: str | Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.exists() or not candidate.is_dir():
        raise RemoteBCQECommandError(f"{code}_DIRECTORY_NOT_FOUND")
    return remote_audit_cli._external_path(candidate, code, directory=True)


def _safe_registry_result(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, Any] = {}
    for key in _RESULT_FIELDS:
        item = value.get(key)
        if isinstance(item, (str, int)) and not isinstance(item, bool):
            result[key] = item
    return result


def _read_completed_run_manifest(
    *,
    run_root: Path,
    expected_run_id: str,
) -> dict[str, Any]:
    manifest_path = run_root / "run_manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise RemoteBCQECommandError("REMOTE_BCQE_RUN_MANIFEST_MISSING")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteBCQECommandError("REMOTE_BCQE_RUN_MANIFEST_INVALID") from exc
    if not isinstance(payload, dict):
        raise RemoteBCQECommandError("REMOTE_BCQE_RUN_MANIFEST_INVALID")
    if (
        payload.get("run_id") != expected_run_id
        or payload.get("status") != _COMPLETION_STATUS
        or payload.get("test_access_status") != "NOT_ACCESSED"
        or not isinstance(payload.get("run_manifest_sha256"), str)
        or not _SHA256_RE.fullmatch(payload["run_manifest_sha256"])
    ):
        raise RemoteBCQECommandError("REMOTE_BCQE_COMPLETION_OR_TEST_BOUNDARY_INVALID")
    return payload


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run the preregistered Mammo-MX remote BCQE campaign from a completed "
            "remote audit. The command never downloads complete cohort ZIP archives."
        )
    )
    parser.add_argument("--repo-root", type=Path, default=remote_audit_cli._PROJECT_ROOT)
    parser.add_argument("--dataset-record", type=Path, required=True)
    parser.add_argument("--identity-key-file", type=Path, required=True)
    parser.add_argument("--identity-key-version", required=True)
    parser.add_argument("--metadata-csv", type=Path, required=True)
    parser.add_argument("--catalog-db", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--cache-max-bytes", type=_positive_int, default=2 * 1024**3)
    parser.add_argument("--journal-db", type=Path, required=True)
    parser.add_argument("--audit-output-dir", type=Path, required=True)
    parser.add_argument("--frozen-split-manifest", type=Path, required=True)
    parser.add_argument("--frozen-split-manifest-sha256", required=True)
    parser.add_argument("--protocol-snapshot", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--registry-db", type=Path, required=True)
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument(
        "--run-root",
        type=Path,
        required=True,
        help="Existing external run directory used by experiment start-verified.",
    )
    parser.add_argument("--trust-store", type=Path)
    parser.add_argument("--timeout-seconds", type=_positive_float, default=45.0)
    parser.add_argument("--report-json", type=Path)
    return parser


def _validate_arguments(args: argparse.Namespace) -> dict[str, Path]:
    if args.repo_root is None:
        raise RemoteBCQECommandError("PROJECT_CHECKOUT_ROOT_NOT_DISCOVERED")
    repository_root = Path(args.repo_root).expanduser().resolve(strict=True)
    if not (repository_root / ".git").exists():
        raise RemoteBCQECommandError("PROJECT_CHECKOUT_ROOT_INVALID")
    if not _SHA256_RE.fullmatch(str(args.frozen_split_manifest_sha256)):
        raise RemoteBCQECommandError("FROZEN_SPLIT_SHA256_INVALID")
    if not args.identity_key_version.strip():
        raise RemoteBCQECommandError("IDENTITY_KEY_VERSION_REQUIRED")
    if not args.experiment_id.strip():
        raise RemoteBCQECommandError("EXPERIMENT_ID_REQUIRED")

    paths = {
        "repository_root": repository_root,
        "dataset_record": _existing_external_file(
            args.dataset_record, "DATASET_RECORD"
        ),
        "identity_key_file": _existing_external_file(
            args.identity_key_file, "IDENTITY_KEY"
        ),
        "metadata_csv_path": _existing_external_file(
            args.metadata_csv, "MAMMO_MX_METADATA"
        ),
        "catalog_path": _existing_external_file(args.catalog_db, "REMOTE_CATALOG"),
        "cache_root": _existing_external_directory(args.cache_root, "REMOTE_CACHE"),
        "journal_path": _existing_external_file(
            args.journal_db, "REMOTE_AUDIT_JOURNAL"
        ),
        "audit_output_directory": _existing_external_directory(
            args.audit_output_dir, "REMOTE_AUDIT_OUTPUT"
        ),
        "frozen_split_manifest_path": _existing_external_file(
            args.frozen_split_manifest, "FROZEN_SPLIT_MANIFEST"
        ),
        "protocol_snapshot_path": Path(args.protocol_snapshot).expanduser().resolve(
            strict=True
        ),
        "bundle_path": Path(args.bundle).expanduser(),
        "registry_path": _existing_external_file(args.registry_db, "EXPERIMENT_REGISTRY"),
        "run_root": _existing_external_directory(args.run_root, "EXPERIMENT_RUN_ROOT"),
    }
    if args.trust_store is not None:
        paths["trust_store_path"] = _existing_external_file(
            args.trust_store, "EXPERIMENT_TRUST_STORE"
        )
    return paths


def _write_report(path: Path | None, report: Mapping[str, Any]) -> None:
    if path is None:
        return
    remote_audit_cli._write_report(path, dict(report))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "command": "oncoprecision-mammo-mx-remote-bcqe",
        "status": "BLOCKED",
        "reason_code": None,
        "source": "mammo-mx-17740027",
        "test_access_status": "NOT_ACCESSED",
        "whole_archive_download": False,
    }

    try:
        paths = _validate_arguments(args)
        dataset_record = remote_audit_cli._load_dataset_record(
            paths["dataset_record"]
        )
        identity_key = remote_audit_cli._load_identity_key(
            paths["identity_key_file"]
        )

        # Constructing the writer proves that an immutable experiment is already
        # registered and RUN_STARTED. This occurs before the only network call.
        registry = ExperimentRegistry(paths["registry_path"])
        writer = ExperimentArtifactWriter(
            registry=registry,
            experiment_id=args.experiment_id,
            run_root=paths["run_root"],
        )

        _preflight_remote_bcqe_preregistration(
            experiment_writer=writer,
            bundle_path=paths["bundle_path"],
            repository_root=paths["repository_root"],
            protocol_snapshot_path=paths["protocol_snapshot_path"],
            frozen_split_manifest_path=paths["frozen_split_manifest_path"],
            frozen_split_manifest_sha256=args.frozen_split_manifest_sha256,
        )
        report["preregistration_preflight"] = "PASS"
        report["governance_admission"] = "ACCEPTED"

        # Only lightweight record metadata is fetched here. The ZIP archives are
        # never downloaded; image access remains selective and lease-scoped.
        archives = load_mammo_mx_archive_specs(
            timeout_seconds=args.timeout_seconds
        )
        catalog = MammoMXRemoteCatalog(paths["catalog_path"])
        cache = BoundedAssetCache(
            paths["cache_root"],
            max_bytes=args.cache_max_bytes,
        )
        provider = MammoMXRemoteZipProvider(
            timeout_seconds=args.timeout_seconds
        )

        result = run_remote_bcqe_fcm_from_audit(
            metadata_csv_path=paths["metadata_csv_path"],
            archives=archives,
            dataset_record=dataset_record,
            identity_key=identity_key,
            identity_key_version=args.identity_key_version,
            catalog=catalog,
            provider=provider,
            cache=cache,
            journal_path=paths["journal_path"],
            audit_output_directory=paths["audit_output_directory"],
            frozen_split_manifest_path=paths["frozen_split_manifest_path"],
            frozen_split_manifest_sha256=args.frozen_split_manifest_sha256,
            artifact_writer=writer,
            bundle_path=paths["bundle_path"],
            repository_root=paths["repository_root"],
            protocol_snapshot_path=paths["protocol_snapshot_path"],
            trust_store_path=paths.get("trust_store_path"),
        )
        run_manifest = _read_completed_run_manifest(
            run_root=paths["run_root"],
            expected_run_id=writer.run_id,
        )
        report.update(
            {
                "status": "RECORDED",
                "reason_code": None,
                "completion_status": run_manifest["status"],
                "test_access_status": run_manifest["test_access_status"],
                "run_manifest_sha256": run_manifest["run_manifest_sha256"],
                "registry_result": _safe_registry_result(result),
                "preregistration_preflight": "PASS",
                "governance_admission": "ACCEPTED",
            }
        )
        _write_report(args.report_json, report)
        print(json.dumps(report, sort_keys=True, indent=2))
        return 0

    except (
        RemoteBCQECommandError,
        RemoteBCQEError,
        MammoMXRemoteError,
        MammoMXRemoteCatalogError,
        StreamingAssetError,
        ExperimentRegistryError,
        StreamedBCQEError,
        remote_audit_cli.RemoteAuditCommandError,
        OSError,
        ValueError,
        TypeError,
    ) as exc:
        code = getattr(exc, "code", None)
        if not isinstance(code, str) or not _SAFE_REASON_RE.fullmatch(code):
            message = str(exc)
            code = message if _SAFE_REASON_RE.fullmatch(message) else type(exc).__name__
        report["reason_code"] = code
        report["status"] = "BLOCKED"
        _write_report(args.report_json, report)
        print(json.dumps(report, sort_keys=True, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
