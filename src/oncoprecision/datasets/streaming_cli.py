"""CLI for the persistent image catalog and bounded on-demand cache."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
from typing import Any

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    PhysioNetCLIProvider,
    SQLiteAssetRegistry,
    StreamingAssetError,
    import_vindr_annotation_catalog,
    validate_vindr_authorization,
    StreamingAssetEngine,
)
from oncoprecision.experiments.registry import ExperimentRegistry, ExperimentRegistryError
from oncoprecision.storage import (
    ArtifactArchiveError,
    LocalArtifactArchive,
    StorageAccountingError,
    measure_storage_paths,
)
from oncoprecision.training.autonomous import (
    AutonomousImageWorker, AutonomousQueue, AutonomousQueueError,
    DiskBudgetManager, ResourceBudgetExceeded,
)
from oncoprecision.training.streamed_bcqe import (
    ExperimentArtifactWriter, StreamedBCQEConfig, StreamedBCQEError,
    StreamedBCQEImageProcessor, StreamingBCQEDataLoader,
)


def _data_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    return (Path(base).expanduser() if base else Path.home() / ".local" / "share") / "OncoPrecision"


def _cache_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    return (Path(base).expanduser() if base else Path.home() / ".cache") / "OncoPrecision" / "assets"


def _add_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--registry-db", type=Path, default=_data_root() / "asset_registry.sqlite3")


def _json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))


_WORKER_CONFIG_FIELDS = {
    "schema_version", "asset_registry_db", "cache_dir", "queue_db",
    "max_cache_gb", "min_free_gb", "max_run_artifact_gb", "dataset_record",
    "dua_attestation", "physionet_executable", "experiment_registry",
    "experiment_id", "run_root", "worker_id", "stage", "model_version",
    "max_attempts", "retry_base_seconds", "lease_seconds", "processor",
}

_WORKER_CONFIG_OPTIONAL_FIELDS = {
    "cache_retention_policy", "artifact_object_root", "artifact_catalog_db",
    "source_data_root", "feature_cache_root", "software_logs_root", "backup_root",
}
_PROCESSOR_CONFIG_FIELDS = {
    "samples_per_image", "max_iterations", "inference_batch_pixels",
    "preview_side", "seed", "uncertainty_threshold",
    "require_burned_in_annotation_no", "reject_private_tags",
}


def _load_worker_config(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise AutonomousQueueError("WORKER_CONFIG_SYMLINK_REJECTED")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AutonomousQueueError("WORKER_CONFIG_INVALID") from exc
    if (
        not isinstance(value, dict)
        or not _WORKER_CONFIG_FIELDS.issubset(value)
        or set(value) - _WORKER_CONFIG_FIELDS - _WORKER_CONFIG_OPTIONAL_FIELDS
    ):
        raise AutonomousQueueError("WORKER_CONFIG_FIELDS_INVALID")
    policy = value.get("cache_retention_policy", "RETAIN_UNTIL_PRESSURE")
    if policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}:
        raise AutonomousQueueError("CACHE_RETENTION_POLICY_INVALID")
    archive_roots = {"artifact_object_root", "artifact_catalog_db"}.intersection(value)
    if archive_roots and archive_roots != {"artifact_object_root", "artifact_catalog_db"}:
        raise AutonomousQueueError("ARTIFACT_ARCHIVE_PATHS_MUST_BE_CONFIGURED_TOGETHER")
    if value.get("schema_version") != "1.0":
        raise AutonomousQueueError("WORKER_CONFIG_SCHEMA_UNSUPPORTED")
    processor = value.get("processor")
    if not isinstance(processor, dict) or set(processor) != _PROCESSOR_CONFIG_FIELDS:
        raise AutonomousQueueError("WORKER_PROCESSOR_CONFIG_INVALID")
    for key in (
        "asset_registry_db", "cache_dir", "queue_db", "dataset_record",
        "dua_attestation", "physionet_executable", "experiment_registry",
        "experiment_id", "run_root", "worker_id", "stage", "model_version",
    ):
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise AutonomousQueueError(f"WORKER_CONFIG_{key.upper()}_REQUIRED")
    for key in ("max_cache_gb", "min_free_gb", "max_run_artifact_gb",
                "max_attempts", "lease_seconds"):
        number = value.get(key)
        if (
            not isinstance(number, (int, float))
            or isinstance(number, bool)
            or not math.isfinite(float(number))
            or number <= 0
        ):
            raise AutonomousQueueError(f"WORKER_CONFIG_{key.upper()}_INVALID")
    for key in (
        "source_data_root", "feature_cache_root",
        "software_logs_root", "backup_root",
    ):
        if key in value and (
            not isinstance(value[key], str) or not value[key].strip()
        ):
            raise AutonomousQueueError(f"WORKER_CONFIG_{key.upper()}_INVALID")
    retry = value.get("retry_base_seconds")
    if not isinstance(retry, int) or isinstance(retry, bool) or retry < 0:
        raise AutonomousQueueError("WORKER_CONFIG_RETRY_BASE_SECONDS_INVALID")
    for key in ("require_burned_in_annotation_no", "reject_private_tags"):
        if not isinstance(processor.get(key), bool):
            raise AutonomousQueueError("WORKER_PROCESSOR_BOOLEAN_INVALID")
    return value


def _create_autonomous_worker(config: dict[str, Any]) -> tuple[AutonomousImageWorker, dict[str, Any]]:
    asset_registry = SQLiteAssetRegistry(config["asset_registry_db"])
    cache = BoundedAssetCache(
        config["cache_dir"], max_bytes=int(float(config["max_cache_gb"]) * 1024**3)
    )
    engine = StreamingAssetEngine(
        registry=asset_registry,
        cache=cache,
        provider=PhysioNetCLIProvider(executable=config["physionet_executable"]),
        dataset_record_path=config["dataset_record"],
        dua_attestation_path=config["dua_attestation"],
    )
    experiment_registry = ExperimentRegistry(config["experiment_registry"])
    writer = ExperimentArtifactWriter(
        registry=experiment_registry,
        experiment_id=config["experiment_id"],
        run_root=config["run_root"],
    )
    processor = StreamedBCQEImageProcessor(StreamedBCQEConfig(**config["processor"]))
    queue = AutonomousQueue(config["queue_db"])
    disk_budget = DiskBudgetManager(
        run_root=config["run_root"],
        min_free_bytes=int(float(config["min_free_gb"]) * 1024**3),
        max_run_artifact_bytes=int(float(config["max_run_artifact_gb"]) * 1024**3),
    )
    worker = AutonomousImageWorker(
        queue=queue,
        asset_registry=asset_registry,
        cache=cache,
        engine=engine,
        experiment_registry=experiment_registry,
        artifact_writer=writer,
        processor=processor,
        disk_budget=disk_budget,
        worker_id=config["worker_id"],
        lease_seconds=int(config["lease_seconds"]),
        retry_base_seconds=config["retry_base_seconds"],
        max_attempts=int(config["max_attempts"]),
        stage=config["stage"],
        model_version=config["model_version"],
        cache_retention_policy=config.get(
            "cache_retention_policy", "RETAIN_UNTIL_PRESSURE"
        ),
    )
    return worker, worker.enqueue_catalog_training_assets()




def _artifact_archive(config: dict[str, Any]) -> LocalArtifactArchive:
    object_root = config.get("artifact_object_root")
    catalog_path = config.get("artifact_catalog_db")
    if not isinstance(object_root, str) or not object_root.strip():
        raise ArtifactArchiveError("ARTIFACT_ARCHIVE_NOT_CONFIGURED")
    if not isinstance(catalog_path, str) or not catalog_path.strip():
        raise ArtifactArchiveError("ARTIFACT_ARCHIVE_NOT_CONFIGURED")
    return LocalArtifactArchive(
        object_root=object_root,
        catalog_path=catalog_path,
    )


def _storage_report(config: dict[str, Any]) -> dict[str, Any]:
    cache = BoundedAssetCache(
        config["cache_dir"],
        max_bytes=int(float(config["max_cache_gb"]) * 1024**3),
    )
    cache_stats = cache.stats()
    paths: dict[str, str | Path | list[str | Path]] = {
        "asset_pointer_catalog": config["asset_registry_db"],
        "experiment_registry": config["experiment_registry"],
        "worker_queue": config["queue_db"],
        "governance_evidence": [
            config["dataset_record"],
            config["dua_attestation"],
        ],
        "cache_index_metadata": cache.database,
        "durable_run_artifacts": config["run_root"],
    }
    optional_storage_paths = {
        "local_source_originals": "source_data_root",
        "reusable_feature_cache": "feature_cache_root",
        "software_and_logs": "software_logs_root",
        "backup_and_recovery": "backup_root",
    }
    for category, config_key in optional_storage_paths.items():
        if config_key in config:
            paths[category] = config[config_key]
    archive_stats = None
    if {"artifact_object_root", "artifact_catalog_db"}.issubset(config):
        paths["artifact_object_store"] = config["artifact_object_root"]
        paths["artifact_archive_catalog"] = config["artifact_catalog_db"]
        object_root = Path(config["artifact_object_root"]).expanduser()
        catalog_path = Path(config["artifact_catalog_db"]).expanduser()
        if object_root.is_dir() and catalog_path.is_file():
            archive_stats = _artifact_archive(config).stats().__dict__
        else:
            archive_stats = {"status": "NOT_INITIALIZED"}

    usage = measure_storage_paths(paths)
    categories = {
        item.category: {
            "exists": item.exists,
            "file_count": item.file_count,
            "byte_size": item.byte_size,
        }
        for item in usage
    }
    categories["raw_image_cache"] = {
        "exists": cache_stats.object_count > 0,
        "file_count": cache_stats.object_count,
        "byte_size": cache_stats.used_bytes,
    }
    accounted_total = sum(item["byte_size"] for item in categories.values())
    return {
        "status": "MEASURED",
        "scope": "configured_paths_only_not_total_system_disk_usage",
        "categories": categories,
        "local_total_accounted_bytes": accounted_total,
        "raw_image_cache_limit_bytes": cache_stats.max_bytes,
        "raw_image_cache_utilization": round(cache_stats.utilization, 6),
        "cache_metrics": {
            "cache_hits": cache_stats.cache_hits,
            "cache_misses": cache_stats.cache_misses,
            "bytes_downloaded": cache_stats.bytes_downloaded,
            "bytes_evicted": cache_stats.bytes_evicted,
            "eviction_count": cache_stats.eviction_count,
            "active_leases": cache_stats.active_leases,
        },
        "artifact_archive": archive_stats,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-streaming",
        description="Persistent source catalog with selective remote retrieval and bounded local cache.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="Initialize the external metadata registry and bounded cache.")
    _add_paths(init)
    init.add_argument("--cache-dir", type=Path, default=_cache_root())
    init.add_argument("--max-cache-gb", type=float, default=2.0)

    importer = commands.add_parser(
        "import-vindr",
        help="Index VinDr annotation CSVs; no DICOM image bytes are downloaded.",
    )
    _add_paths(importer)
    importer.add_argument("--breast-csv", type=Path, required=True)
    importer.add_argument("--finding-csv", type=Path, required=True)
    importer.add_argument("--dataset-record", type=Path, required=True)
    importer.add_argument("--dua-attestation", type=Path, required=True)

    catalog = commands.add_parser("catalog", help="Show dataset asset counts and source-hash coverage.")
    _add_paths(catalog)

    status = commands.add_parser("cache-status", help="Show bounded cache utilization.")
    status.add_argument("--cache-dir", type=Path, default=_cache_root())
    status.add_argument("--max-cache-gb", type=float, default=2.0)

    clean = commands.add_parser(
        "cache-clean",
        help="Preview cache eviction by default; pass --execute to delete eligible cache objects.",
    )
    clean.add_argument("--cache-dir", type=Path, default=_cache_root())
    clean.add_argument("--max-cache-gb", type=float, default=2.0)
    clean.add_argument("--target-used-gb", type=float, default=0.0)
    clean.add_argument("--execute", action="store_true")

    access = commands.add_parser(
        "check-vindr-access",
        help="Check PhysioNet authenticated/download access without downloading dataset files.",
    )
    access.add_argument("--dataset-record", type=Path, required=True)
    access.add_argument("--dua-attestation", type=Path, required=True)
    access.add_argument("--physionet-executable", default="physionet")

    def add_run_options(command: argparse.ArgumentParser, *, with_engine: bool) -> None:
        command.add_argument("--experiment-registry", type=Path,
                             default=_data_root() / "experiments.sqlite3")
        command.add_argument("--experiment-id", required=True)
        command.add_argument("--run-root", type=Path, required=True)
        if with_engine:
            _add_paths(command)
            command.add_argument("--cache-dir", type=Path, default=_cache_root())
            command.add_argument("--max-cache-gb", type=float, default=2.0)
            command.add_argument("--dataset-record", type=Path, required=True)
            command.add_argument("--dua-attestation", type=Path, required=True)
            command.add_argument("--physionet-executable", default="physionet")

    process_one = commands.add_parser(
        "process-one",
        help="Retrieve one authorized DICOM and run AIME plus exploratory BCQE B0/B1 FCM.",
    )
    add_run_options(process_one, with_engine=True)
    process_one.add_argument("--asset-id", required=True)
    process_one.add_argument("--stage", default="BCQE_FCM")
    process_one.add_argument("--model-version", default="streamed-bcqe-fcm-0.1.0")
    process_one.add_argument("--keep-cache", action="store_true")

    process_batch = commands.add_parser(
        "process-batch",
        help="Process a list of authorized image keys through the bounded streaming feature loader.",
    )
    add_run_options(process_batch, with_engine=True)
    process_batch.add_argument("--asset-ids-file", type=Path, required=True)
    process_batch.add_argument("--batch-size", type=int, default=2)
    process_batch.add_argument("--stage", default="BCQE_FCM")
    process_batch.add_argument("--model-version", default="streamed-bcqe-fcm-0.1.0")
    process_batch.add_argument("--keep-cache", action="store_true")

    finalize = commands.add_parser(
        "finalize-run",
        help="Bind streamed outputs into the frozen run artifact inventory and record verified results.",
    )
    add_run_options(finalize, with_engine=False)
    finalize.add_argument("--bundle", type=Path, required=True)
    finalize.add_argument("--repository-root", type=Path, default=Path.cwd())
    finalize.add_argument("--trust-store", type=Path)

    worker = commands.add_parser(
        "worker",
        help="Run the resumable autonomous image queue with a local disk budget guard.",
    )
    worker.add_argument("--config", type=Path, required=True)
    worker.add_argument("--once", action="store_true", help="Process at most one image and exit.")
    worker.add_argument("--max-jobs", type=int, default=0, help="Stop after N attempts; 0 runs continuously.")
    worker.add_argument("--poll-seconds", type=float, default=30.0)

    queue_status = commands.add_parser("queue-status", help="Inspect autonomous queue state.")
    queue_status.add_argument("--config", type=Path, required=True)

    storage_status = commands.add_parser(
        "storage-report",
        help="Measure configured cache, catalogs, run artifacts and checkpoint archive separately.",
    )
    storage_status.add_argument("--config", type=Path, required=True)

    archive_checkpoint = commands.add_parser(
        "archive-checkpoint",
        help="Store a selected checkpoint outside the repository with hash and selection provenance.",
    )
    archive_checkpoint.add_argument("--config", type=Path, required=True)
    archive_checkpoint.add_argument("--checkpoint", type=Path, required=True)
    archive_checkpoint.add_argument("--selection-metadata", type=Path, required=True)

    restore_artifact = commands.add_parser(
        "artifact-restore",
        help="Restore a previously archived artifact after hash and experiment binding verification.",
    )
    restore_artifact.add_argument("--config", type=Path, required=True)
    restore_artifact.add_argument("--artifact-id", required=True)
    restore_artifact.add_argument("--destination", type=Path, required=True)
    restore_artifact.add_argument("--expected-run-id")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if not (args.max_cache_gb > 0):
                raise StreamingAssetError("MAX_CACHE_GB_MUST_BE_POSITIVE")
            registry = SQLiteAssetRegistry(args.registry_db)
            cache = BoundedAssetCache(args.cache_dir, max_bytes=int(args.max_cache_gb * 1024**3))
            _json({
                "status": "INITIALIZED",
                "registry_database": str(registry.path),
                "cache_directory": str(cache.root),
                "cache_max_bytes": cache.max_bytes,
                "pixel_bytes_in_registry": 0,
            })
            return 0

        if args.command == "import-vindr":
            registry = SQLiteAssetRegistry(args.registry_db)
            result = import_vindr_annotation_catalog(
                breast_annotations_csv=args.breast_csv,
                finding_annotations_csv=args.finding_csv,
                registry=registry,
                dataset_record_path=args.dataset_record,
                dua_attestation_path=args.dua_attestation,
            )
            result["registry_database"] = str(registry.path)
            _json(result)
            return 0

        if args.command == "catalog":
            _json(SQLiteAssetRegistry(args.registry_db).catalog_summary())
            return 0

        if args.command == "cache-status":
            if not (args.max_cache_gb > 0):
                raise StreamingAssetError("MAX_CACHE_GB_MUST_BE_POSITIVE")
            cache = BoundedAssetCache(
                args.cache_dir, max_bytes=int(args.max_cache_gb * 1024**3)
            )
            stats = cache.stats()
            _json({
                "used_bytes": stats.used_bytes,
                "max_bytes": stats.max_bytes,
                "object_count": stats.object_count,
                "asset_count": stats.asset_count,
                "active_leases": stats.active_leases,
                "utilization": round(stats.utilization, 6),
                "cache_hits": stats.cache_hits,
                "cache_misses": stats.cache_misses,
                "bytes_downloaded": stats.bytes_downloaded,
                "bytes_evicted": stats.bytes_evicted,
                "eviction_count": stats.eviction_count,
            })
            return 0

        if args.command == "cache-clean":
            if not (args.max_cache_gb > 0) or args.target_used_gb < 0:
                raise StreamingAssetError("CACHE_GB_ARGUMENT_INVALID")
            max_bytes = int(args.max_cache_gb * 1024**3)
            target_bytes = min(max_bytes, int(args.target_used_gb * 1024**3))
            cache = BoundedAssetCache(args.cache_dir, max_bytes=max_bytes)
            result = cache.cleanup(target_bytes=target_bytes, execute=args.execute)
            _json(result)
            return 0

        if args.command == "check-vindr-access":
            evidence = validate_vindr_authorization(
                args.dataset_record, args.dua_attestation
            )
            provider = PhysioNetCLIProvider(executable=args.physionet_executable)
            access = provider.check_access()
            _json({
                "status": "ACCESS_VERIFIED",
                "governance": evidence,
                "provider_access": access,
                "download_invoked": False,
            })
            return 0

        if args.command in {"process-one", "process-batch"}:
            if args.max_cache_gb <= 0:
                raise StreamingAssetError("MAX_CACHE_GB_MUST_BE_POSITIVE")
            asset_registry = SQLiteAssetRegistry(args.registry_db)
            cache = BoundedAssetCache(
                args.cache_dir, max_bytes=int(args.max_cache_gb * 1024**3)
            )
            provider = PhysioNetCLIProvider(executable=args.physionet_executable)
            engine = StreamingAssetEngine(
                registry=asset_registry,
                cache=cache,
                provider=provider,
                dataset_record_path=args.dataset_record,
                dua_attestation_path=args.dua_attestation,
            )
            experiment_registry = ExperimentRegistry(args.experiment_registry)
            writer = ExperimentArtifactWriter(
                registry=experiment_registry,
                experiment_id=args.experiment_id,
                run_root=args.run_root,
            )
            processor = StreamedBCQEImageProcessor()
            if args.command == "process-one":
                processed = engine.process_asset(
                    asset_id=args.asset_id,
                    experiment_run_id=writer.run_id,
                    stage=args.stage,
                    model_version=args.model_version,
                    processor=processor,
                    persist_result=writer.persist_result,
                    evict_after_use=not args.keep_cache,
                )
                _json({
                    "status": processed.result.get("status"),
                    "experiment_id": args.experiment_id,
                    "run_id": writer.run_id,
                    "asset_key": processed.asset_id,
                    "input_sha256": processed.input_sha256,
                    "output_sha256": processed.output_sha256,
                    "result_reference": processed.result_reference,
                    "cache_retained": cache.contains(args.asset_id),
                    "artifact_manifest": str(writer.manifest_path),
                    "note": "Single-image exploratory processing; not cohort training.",
                })
                return 0

            if args.batch_size < 1 or args.asset_ids_file.is_symlink():
                raise StreamedBCQEError("DATALOADER_INPUT_INVALID")
            asset_ids = [
                line.strip()
                for line in args.asset_ids_file.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
            if not asset_ids:
                raise StreamedBCQEError("DATALOADER_ASSET_LIST_EMPTY")
            loader = StreamingBCQEDataLoader(
                engine=engine,
                processor=processor,
                artifact_writer=writer,
                asset_ids=asset_ids,
                experiment_run_id=writer.run_id,
                batch_size=args.batch_size,
                stage=args.stage,
                model_version=args.model_version,
                evict_after_use=not args.keep_cache,
                training=False,
            )
            batch_summaries = []
            for index, batch in enumerate(loader, start=1):
                batch_summaries.append({
                    "batch_index": index,
                    "asset_count": len(batch.asset_ids),
                    "b0_feature_shape": list(batch.b0_features.shape),
                    "b1_feature_shape": list(batch.b1_features.shape),
                })
            _json({
                "status": "STREAMED_FEATURE_BATCHES_COMPLETE",
                "experiment_id": args.experiment_id,
                "run_id": writer.run_id,
                "requested_asset_count": len(asset_ids),
                "batch_size": args.batch_size,
                "batches": batch_summaries,
                "training_enabled": False,
                "training_block_reason": (
                    "VinDr patient-level training remains blocked pending verified longitudinal grouping."
                ),
                "artifact_manifest": str(writer.manifest_path),
            })
            return 0

        if args.command == "finalize-run":
            experiment_registry = ExperimentRegistry(args.experiment_registry)
            writer = ExperimentArtifactWriter(
                registry=experiment_registry,
                experiment_id=args.experiment_id,
                run_root=args.run_root,
            )
            result = writer.record_completed_run(
                bundle_path=args.bundle,
                repository_root=args.repository_root,
                trust_store_path=args.trust_store,
            )
            _json(result)
            return 0

        if args.command == "worker":
            if args.max_jobs < 0 or args.poll_seconds < 0:
                raise AutonomousQueueError("WORKER_LOOP_CONFIGURATION_INVALID")
            config = _load_worker_config(args.config)
            autonomous_worker, enqueue_report = _create_autonomous_worker(config)
            result = autonomous_worker.run(
                max_jobs=1 if args.once else args.max_jobs,
                poll_seconds=args.poll_seconds,
            )
            result["enqueue"] = enqueue_report
            _json(result)
            return 2 if result["status"] == "PAUSED_RESOURCE_GUARD" else 0

        if args.command == "queue-status":
            config = _load_worker_config(args.config)
            _json(AutonomousQueue(config["queue_db"]).status())
            return 0

        if args.command == "storage-report":
            config = _load_worker_config(args.config)
            _json(_storage_report(config))
            return 0

        if args.command == "archive-checkpoint":
            config = _load_worker_config(args.config)
            if args.checkpoint.is_symlink() or args.selection_metadata.is_symlink():
                raise ArtifactArchiveError("CHECKPOINT_INPUT_SYMLINK_REJECTED")
            metadata = json.loads(args.selection_metadata.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                raise ArtifactArchiveError("CHECKPOINT_SELECTION_METADATA_INVALID")
            experiment_registry = ExperimentRegistry(config["experiment_registry"])
            active = experiment_registry.get_active_run_context(config["experiment_id"])
            run_id = active["start_receipt"].get("run_id")
            if not isinstance(run_id, str) or not run_id:
                raise ArtifactArchiveError("EXPERIMENT_ACTIVE_RUN_ID_MISSING")
            archive = _artifact_archive(config)
            record = archive.put_checkpoint(
                args.checkpoint,
                experiment_id=config["experiment_id"],
                run_id=run_id,
                model_version=config["model_version"],
                selected=True,
                metadata=metadata,
            )
            _json({
                "status": "CHECKPOINT_ARCHIVED",
                "artifact_id": record.artifact_id,
                "sha256": record.object_reference.sha256,
                "byte_size": record.object_reference.byte_size,
                "retention_class": record.retention_class,
                "experiment_id": record.experiment_id,
                "run_id": record.run_id,
            })
            return 0

        if args.command == "artifact-restore":
            config = _load_worker_config(args.config)
            archive = _artifact_archive(config)
            record = archive.restore_artifact(
                args.artifact_id,
                args.destination,
                expected_experiment_id=config["experiment_id"],
                expected_run_id=args.expected_run_id,
            )
            _json({
                "status": "ARTIFACT_RESTORED",
                "artifact_id": record.artifact_id,
                "destination": str(args.destination),
                "sha256": record.object_reference.sha256,
                "byte_size": record.object_reference.byte_size,
                "retention_class": record.retention_class,
            })
            return 0

    except (AutonomousQueueError, ResourceBudgetExceeded) as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2
    except (ArtifactArchiveError, StorageAccountingError) as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2
    except StreamedBCQEError as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2
    except ExperimentRegistryError as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2
    except StreamingAssetError as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2
    except (OSError, ValueError) as exc:
        _json({"status": "BLOCKED", "error": str(exc)})
        return 2

    parser.error("Unknown command.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
