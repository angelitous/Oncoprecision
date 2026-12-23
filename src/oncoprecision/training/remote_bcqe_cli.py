"""Operator CLI for a preregistered, remote Mammo-MX BCQE cohort run.

Default mode performs only the small Metadata.csv + one-byte Range preflight.
Cohort execution requires explicit --execute-bcqe plus an accepted DatasetRecord,
a completed remote AIME audit, a frozen patient split and an active verified
Experiment Registry run. No command path downloads complete ZIP archives.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

from oncoprecision.datasets.mammo_mx_remote import MammoMXRemoteError, MammoMXRemoteZipProvider
from oncoprecision.datasets.mammo_mx_remote_audit import MammoMXRemoteAuditError
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
)
from oncoprecision.datasets.remote_audit_cli import (
    RemoteAuditCommandError,
    _PROJECT_ROOT,
    _external_path,
    _load_dataset_record,
    _load_identity_key,
    run_preflight,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.experiments.registry import ExperimentRegistry, ExperimentRegistryError
from oncoprecision.training.remote_bcqe import (
    RemoteBCQEError,
    _preflight_remote_bcqe_preregistration,
    run_remote_bcqe_fcm_from_audit,
)
from oncoprecision.training.streamed_bcqe import (
    ExperimentArtifactWriter,
    StreamedBCQEError,
)


class RemoteBCQECommandError(ValueError):
    """Safe, reason-coded operator failure; never includes source IDs or secrets."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _repository_file(value: str | Path, repository_root: Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    unresolved = candidate if candidate.is_absolute() else repository_root / candidate
    if unresolved.is_symlink() or any(parent.is_symlink() for parent in unresolved.parents):
        raise RemoteBCQECommandError(f"{code}_SYMLINK_REJECTED")
    try:
        resolved = unresolved.resolve(strict=True)
        resolved.relative_to(repository_root)
    except (OSError, ValueError) as exc:
        raise RemoteBCQECommandError(f"{code}_MUST_BE_EXISTING_REPOSITORY_FILE") from exc
    if not resolved.is_file():
        raise RemoteBCQECommandError(f"{code}_NOT_REGULAR_FILE")
    return resolved


def _existing_external_file(value: str | Path, code: str) -> Path:
    path = _external_path(value, code)
    if path.is_symlink() or not path.is_file():
        raise RemoteBCQECommandError(f"{code}_NOT_FOUND_OR_NOT_REGULAR_FILE")
    return path


def _existing_external_directory(value: str | Path, code: str) -> Path:
    raw = Path(value).expanduser().absolute()
    if raw.is_symlink() or any(parent.is_symlink() for parent in raw.parents):
        raise RemoteBCQECommandError(f"{code}_SYMLINK_REJECTED")
    if not raw.is_dir():
        raise RemoteBCQECommandError(f"{code}_NOT_FOUND_OR_NOT_DIRECTORY")
    return _external_path(raw, code, directory=True)


def _write_metadata_ephemeral(directory: Path, payload: bytes, expected_sha256: str) -> Path:
    observed = hashlib.sha256(payload).hexdigest()
    if observed != expected_sha256:
        raise RemoteBCQECommandError("METADATA_CSV_PREFLIGHT_HASH_MISMATCH")
    target = directory / "Metadata.csv"
    descriptor, name = tempfile.mkstemp(
        prefix=".Metadata-",
        suffix=".tmp",
        dir=directory,
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            temporary.chmod(0o600)
        except OSError:
            # On Windows the operator's external directory ACL remains authoritative.
            pass
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


def _write_report(path: str | Path | None, report: Mapping[str, Any]) -> None:
    if path is None:
        return
    target = _external_path(path, "REMOTE_BCQE_REPORT")
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                dict(report),
                stream,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Mammo-MX remote BCQE. Default mode only checks pinned metadata and "
            "one-byte HTTP Range support; image processing requires --execute-bcqe."
        )
    )
    parser.add_argument("--timeout-seconds", type=float, default=45.0)
    parser.add_argument("--report-json", type=Path)
    parser.add_argument(
        "--execute-bcqe",
        action="store_true",
        help="Run the preregistered B0/B1 cohort campaign from a completed remote AIME audit.",
    )
    parser.add_argument("--dataset-record", type=Path)
    parser.add_argument("--identity-key-file", type=Path)
    parser.add_argument("--identity-key-version")
    parser.add_argument("--catalog-db", type=Path)
    parser.add_argument("--cache-root", type=Path)
    parser.add_argument("--cache-max-bytes", type=int, default=2 * 1024 * 1024 * 1024)
    parser.add_argument("--journal-db", type=Path)
    parser.add_argument("--audit-output-dir", type=Path)
    parser.add_argument("--frozen-split-manifest", type=Path)
    parser.add_argument("--experiment-registry-db", type=Path)
    parser.add_argument("--experiment-id")
    parser.add_argument("--run-root", type=Path)
    parser.add_argument("--bundle-path", type=Path)
    parser.add_argument("--protocol-snapshot", type=Path)
    parser.add_argument(
        "--repository-root",
        type=Path,
        default=_PROJECT_ROOT or Path.cwd(),
    )
    parser.add_argument("--trust-store-path", type=Path)
    return parser


def _validate_execute_arguments(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    required = (
        ("--dataset-record", args.dataset_record),
        ("--identity-key-file", args.identity_key_file),
        ("--identity-key-version", args.identity_key_version),
        ("--catalog-db", args.catalog_db),
        ("--cache-root", args.cache_root),
        ("--journal-db", args.journal_db),
        ("--audit-output-dir", args.audit_output_dir),
        ("--frozen-split-manifest", args.frozen_split_manifest),
        ("--experiment-registry-db", args.experiment_registry_db),
        ("--experiment-id", args.experiment_id),
        ("--run-root", args.run_root),
        ("--bundle-path", args.bundle_path),
        ("--protocol-snapshot", args.protocol_snapshot),
    )
    missing = [flag for flag, value in required if value is None]
    if missing:
        parser.error(
            "--execute-bcqe requires " + ", ".join(missing) + "; no image request was made."
        )
    if not isinstance(args.identity_key_version, str) or not args.identity_key_version.strip():
        parser.error("--identity-key-version must not be blank.")
    if not isinstance(args.experiment_id, str) or not args.experiment_id.strip():
        parser.error("--experiment-id must not be blank.")
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be greater than zero.")
    if (
        isinstance(args.cache_max_bytes, bool)
        or not isinstance(args.cache_max_bytes, int)
        or args.cache_max_bytes < 1
    ):
        parser.error("--cache-max-bytes must be a positive integer.")


def prepare_remote_bcqe_operator_context(args: argparse.Namespace) -> dict[str, Any]:
    """Validate all local governance/Registry inputs before any Zenodo request."""
    repository_root = Path(args.repository_root).expanduser().resolve(strict=True)
    if not (repository_root / "pyproject.toml").is_file() or not (
        repository_root / "src" / "oncoprecision"
    ).is_dir():
        raise RemoteBCQECommandError("REPOSITORY_ROOT_INVALID")

    bundle_path = _repository_file(
        args.bundle_path,
        repository_root,
        "EXPERIMENT_BUNDLE",
    )
    protocol_path = _repository_file(
        args.protocol_snapshot,
        repository_root,
        "PROTOCOL_SNAPSHOT",
    )

    dataset_record = _load_dataset_record(args.dataset_record)
    try:
        dataset_record.validate()
    except (TypeError, ValueError) as exc:
        raise RemoteBCQECommandError(
            "REMOTE_BCQE_DATASET_GOVERNANCE_RECORD_INVALID"
        ) from exc
    if (
        dataset_record.dataset_id != "mammo-mx-17740027"
        or dataset_record.version != "1.0.0"
        or dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
    ):
        raise RemoteBCQECommandError("REMOTE_BCQE_DATASET_GOVERNANCE_NOT_ACCEPTED")

    identity_key = _load_identity_key(args.identity_key_file)
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise RemoteBCQECommandError("REMOTE_BCQE_IDENTITY_KEY_INVALID")

    catalog_path = _existing_external_file(args.catalog_db, "REMOTE_CATALOG")
    journal_path = _existing_external_file(args.journal_db, "REMOTE_AUDIT_JOURNAL")
    registry_path = _existing_external_file(
        args.experiment_registry_db,
        "EXPERIMENT_REGISTRY",
    )
    split_path = _existing_external_file(
        args.frozen_split_manifest,
        "FROZEN_SPLIT_MANIFEST",
    )
    audit_output = _existing_external_directory(
        args.audit_output_dir,
        "REMOTE_AUDIT_OUTPUT",
    )
    run_root = _existing_external_directory(
        args.run_root,
        "EXPERIMENT_RUN_ROOT",
    )
    cache_root = _external_path(
        args.cache_root,
        "REMOTE_CACHE_ROOT",
        directory=True,
    )
    trust_store_path = (
        _existing_external_file(args.trust_store_path, "EXECUTION_TRUST_STORE")
        if args.trust_store_path is not None
        else None
    )
    split_sha256 = hashlib.sha256(split_path.read_bytes()).hexdigest()

    registry = ExperimentRegistry(registry_path)
    active_context = registry.get_active_run_context(args.experiment_id)
    start_receipt = active_context.get("start_receipt")
    active_run_id = (
        start_receipt.get("run_id")
        if isinstance(start_receipt, Mapping)
        else None
    )
    if not isinstance(active_run_id, str) or not active_run_id:
        raise RemoteBCQECommandError("EXPERIMENT_ACTIVE_RUN_ID_MISSING")

    # Use a read-only context here. ExperimentArtifactWriter creates its run
    # directory on construction, so defer it until the remote preflight passes.
    preregistration_context = SimpleNamespace(
        registry=registry,
        experiment_id=args.experiment_id,
        run_id=active_run_id,
    )
    try:
        _preflight_remote_bcqe_preregistration(
            experiment_writer=preregistration_context,
            bundle_path=bundle_path,
            repository_root=repository_root,
            protocol_snapshot_path=protocol_path,
            frozen_split_manifest_path=split_path,
            frozen_split_manifest_sha256=split_sha256,
        )
    except RemoteBCQEError as exc:
        code = getattr(exc, "code", None)
        raise RemoteBCQECommandError(
            code if isinstance(code, str) else (
                str(exc) if str(exc).isupper()
                else "REMOTE_BCQE_PREREGISTRATION_PREFLIGHT_FAILED"
            )
        ) from exc

    # Do not initialize the catalog/cache or create artifact directories until
    # all thirteen remote Range probes pass. These are the paths, not live stores.
    return {
        "repository_root": repository_root,
        "bundle_path": bundle_path,
        "protocol_path": protocol_path,
        "dataset_record": dataset_record,
        "identity_key": identity_key,
        "catalog_path": catalog_path,
        "journal_path": journal_path,
        "audit_output": audit_output,
        "split_path": split_path,
        "split_sha256": split_sha256,
        "registry": registry,
        "experiment_id": args.experiment_id,
        "active_run_id": active_run_id,
        "run_root": run_root,
        "cache_root": cache_root,
        "cache_max_bytes": args.cache_max_bytes,
        "trust_store_path": trust_store_path,
    }


def execute_remote_bcqe(
    *,
    args: argparse.Namespace,
    archive_specs: Sequence[Any],
    metadata_bytes: bytes,
    metadata_sha256: str,
    provider: MammoMXRemoteZipProvider,
    execution_context: Mapping[str, Any],
) -> dict[str, Any]:
    """Run one full BCQE cohort using an already validated local run context."""
    if (
        not archive_specs
        or not isinstance(metadata_bytes, bytes)
        or not metadata_bytes
        or not isinstance(metadata_sha256, str)
        or len(metadata_sha256) != 64
    ):
        raise RemoteBCQECommandError("REMOTE_BCQE_PREFLIGHT_ARTIFACTS_INVALID")

    repository_root = execution_context["repository_root"]
    bundle_path = execution_context["bundle_path"]
    protocol_path = execution_context["protocol_path"]
    dataset_record = execution_context["dataset_record"]
    identity_key = execution_context["identity_key"]
    catalog_path = execution_context["catalog_path"]
    journal_path = execution_context["journal_path"]
    audit_output = execution_context["audit_output"]
    split_path = execution_context["split_path"]
    split_sha256 = execution_context["split_sha256"]
    registry = execution_context["registry"]
    experiment_id = execution_context["experiment_id"]
    active_run_id = execution_context["active_run_id"]
    run_root = execution_context["run_root"]
    cache_root = execution_context["cache_root"]
    cache_max_bytes = execution_context["cache_max_bytes"]
    trust_store_path = execution_context["trust_store_path"]

    # This is the first point at which durable cache/catalog/run resources are
    # opened: local preregistration and all thirteen remote Range probes passed.
    catalog = MammoMXRemoteCatalog(catalog_path)
    cache = BoundedAssetCache(cache_root, max_bytes=cache_max_bytes)

    # Do not create the durable streamed-artifact directory until the remote
    # preflight passes. Re-read the Registry to ensure the verified run stayed active.
    artifact_writer = ExperimentArtifactWriter(
        registry=registry,
        experiment_id=experiment_id,
        run_root=run_root,
    )
    if artifact_writer.run_id != active_run_id:
        raise RemoteBCQECommandError("EXPERIMENT_ACTIVE_RUN_CHANGED_DURING_PREFLIGHT")

    # Metadata.csv contains source-level identifiers. Keep its bytes only for the
    # duration of preparation/execution; it is never placed in the persistent cache,
    # artifact archive, repository, report or Experiment Registry.
    metadata_stage_root = cache_root / "control-staging"
    if metadata_stage_root.is_symlink():
        raise RemoteBCQECommandError("REMOTE_BCQE_METADATA_STAGING_SYMLINK_REJECTED")
    metadata_stage_root.mkdir(parents=True, exist_ok=True)
    try:
        metadata_stage_root.resolve(strict=True).relative_to(cache_root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise RemoteBCQECommandError(
            "REMOTE_BCQE_METADATA_STAGING_PATH_INVALID"
        ) from exc

    try:
        with tempfile.TemporaryDirectory(
            prefix="mammo-mx-bcqe-",
            dir=metadata_stage_root,
        ) as temporary_directory:
            metadata_path = _write_metadata_ephemeral(
                Path(temporary_directory),
                metadata_bytes,
                metadata_sha256,
            )
            try:
                result = run_remote_bcqe_fcm_from_audit(
                    metadata_csv_path=metadata_path,
                    archives=archive_specs,
                    dataset_record=dataset_record,
                    identity_key=identity_key,
                    identity_key_version=args.identity_key_version,
                    catalog=catalog,
                    provider=provider,
                    cache=cache,
                    journal_path=journal_path,
                    audit_output_directory=audit_output,
                    frozen_split_manifest_path=split_path,
                    frozen_split_manifest_sha256=split_sha256,
                    artifact_writer=artifact_writer,
                    bundle_path=bundle_path,
                    repository_root=repository_root,
                    protocol_snapshot_path=protocol_path,
                    trust_store_path=trust_store_path,
                )
            except (
                RemoteBCQEError,
                MammoMXRemoteError,
                MammoMXRemoteAuditError,
                MammoMXRemoteCatalogError,
                RuntimeError,
            ) as exc:
                code = getattr(exc, "code", None)
                raise RemoteBCQECommandError(
                    code if isinstance(code, str) else (
                        str(exc) if str(exc).isupper()
                        else "REMOTE_BCQE_EXECUTION_FAILED"
                    )
                ) from exc
    finally:
        # Remove the key from the short-lived context as well as the local binding.
        if isinstance(execution_context, dict):
            execution_context.pop("identity_key", None)
        del identity_key

    # Do not echo internal file paths, source-patient tokens or asset identifiers.
    safe_result = {
        key: result[key]
        for key in (
            "status",
            "experiment_id",
            "run_id",
            "results_event_sha256",
            "terminal_event_sha256",
            "manifest_sha256",
        )
        if key in result and isinstance(result[key], (str, int, float, bool, type(None)))
    }
    cache_stats = cache.stats()
    return {
        "schema_version": "1.0",
        "operation": "REMOTE_MAMMO_MX_BCQE_COHORT",
        "status": safe_result.get("status", "COMPLETED"),
        "dataset_id": "mammo-mx-17740027",
        "source_version": "1.0.0",
        "experiment_id": args.experiment_id,
        "result": safe_result,
        "full_archive_downloaded": False,
        "whole_archive_md5_verified": False,
        "test_pixel_access": "NOT_ACCESSED",
        "metadata_csv_persisted": False,
        "cache_max_bytes": args.cache_max_bytes,
        "cache_stats": {
            "used_bytes": cache_stats.used_bytes,
            "max_bytes": cache_stats.max_bytes,
            "bytes_downloaded": cache_stats.bytes_downloaded,
            "cache_hits": cache_stats.cache_hits,
            "cache_misses": cache_stats.cache_misses,
        },
        "limitations": [
            "B0/B1 are exploratory unsupervised FCM representations, not tissue truth or diagnostic outputs.",
            "TRAIN is fitted and VALIDATION receives fixed-center inference; TEST is not opened by this command.",
            "Successful execution does not establish clinical validity or an institutional deployment approval.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be greater than zero.")

    execution_values = (
        args.dataset_record,
        args.identity_key_file,
        args.identity_key_version,
        args.catalog_db,
        args.cache_root,
        args.journal_db,
        args.audit_output_dir,
        args.frozen_split_manifest,
        args.experiment_registry_db,
        args.experiment_id,
        args.run_root,
        args.bundle_path,
        args.protocol_snapshot,
        args.trust_store_path,
    )
    if args.execute_bcqe:
        _validate_execute_arguments(args, parser)
    elif any(value is not None for value in execution_values):
        parser.error("Execution paths require --execute-bcqe; no image request was made.")

    execution_context: dict[str, Any] | None = None
    execution_started = False
    remote_network_preflight_attempted = False
    provider: MammoMXRemoteZipProvider | None = None
    try:
        # Governance, frozen split, bundle, active Registry run and Git provenance
        # are local-only checks. They MUST pass before any Zenodo network request.
        if args.execute_bcqe:
            execution_context = prepare_remote_bcqe_operator_context(args)

        provider = MammoMXRemoteZipProvider(timeout_seconds=args.timeout_seconds)
        remote_network_preflight_attempted = True
        preflight, archives, metadata_bytes, metadata_sha256 = run_preflight(
            timeout_seconds=args.timeout_seconds,
            provider=provider,
        )
        if preflight.get("status") != "PASS":
            report = {
                **preflight,
                "operation": "REMOTE_MAMMO_MX_BCQE_PREFLIGHT",
                "training_started": False,
                "full_archive_downloaded": False,
            }
            _write_report(args.report_json, report)
            print(json.dumps(report, indent=2, sort_keys=True))
            return 2

        if args.execute_bcqe:
            assert execution_context is not None
            execution_started = True
            report = execute_remote_bcqe(
                args=args,
                archive_specs=archives,
                metadata_bytes=metadata_bytes,
                metadata_sha256=metadata_sha256,
                provider=provider,
                execution_context=execution_context,
            )
        else:
            report = {
                **preflight,
                "operation": "REMOTE_MAMMO_MX_BCQE_PREFLIGHT",
                "training_started": False,
                "next_step": "Run again with --execute-bcqe after an ACCEPTED DatasetRecord, completed remote audit, frozen split and active verified Experiment Registry run are available.",
            }
        _write_report(args.report_json, report)
    except (
        RemoteBCQECommandError,
        RemoteAuditCommandError,
        MammoMXRemoteError,
        MammoMXRemoteAuditError,
        MammoMXRemoteCatalogError,
        RemoteBCQEError,
        RuntimeError,
        ExperimentRegistryError,
        StreamedBCQEError,
        OSError,
        ValueError,
        TypeError,
    ) as exc:
        code = getattr(exc, "code", None)
        report = {
            "schema_version": "1.0",
            "operation": "REMOTE_MAMMO_MX_BCQE_COHORT",
            "status": "BLOCKED",
            "reason_code": code if isinstance(code, str) else (
                str(exc) if str(exc).isupper()
                else "REMOTE_BCQE_PREFLIGHT_OR_EXECUTION_FAILED"
            ),
            "training_started": execution_started,
            "durable_progress_may_exist": execution_started,
            "automatic_campaign_resume_supported": execution_started,
            "resume_granularity": (
                "INTEGRITY_VERIFIED_PER_IMAGE_TRAIN_FEATURE_AND_TRAIN_VALIDATION_INFERENCE_RECEIPTS"
                if execution_started else "NO_DURABLE_TRAINING_PROGRESS"
            ),
            "resume_requirements": [
                "Reuse the same active Experiment Registry RUN_STARTED event; do not create a second run.",
                "Reuse the identical Experiment ID, run ID, run_root, catalog, cache, audit journal and identity-key version.",
                "Keep the same dataset/audit receipts, frozen patient split, bundle, protocol snapshot, configuration and code commit/tree.",
                "Resume only artifacts whose bytes and complete execution context pass SHA-256 verification.",
                "Stop and create a new governed experiment if the Registry run is terminal or any bound identity changes."
            ] if execution_started else [],
            "operator_recovery_review_required": execution_started,
            "completed_audit_receipts_remain_reusable": bool(args.execute_bcqe),
            "remote_network_preflight_attempted": remote_network_preflight_attempted,
            "full_archive_downloaded": False,
            "test_pixel_access": "NOT_ACCESSED",
        }
        try:
            _write_report(args.report_json, report)
        except (OSError, ValueError, TypeError):
            pass
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2
    finally:
        close_provider = getattr(provider, "close", None)
        if callable(close_provider):
            try:
                close_provider()
            except (OSError, ValueError):
                pass
        if execution_context is not None:
            execution_context.pop("identity_key", None)

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report.get("status") not in {"BLOCKED", "PARTIAL"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
