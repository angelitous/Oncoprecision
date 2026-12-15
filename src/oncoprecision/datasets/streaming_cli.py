"""CLI for the persistent image catalog and bounded on-demand cache."""
from __future__ import annotations

import argparse
import json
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
from oncoprecision.training.streamed_bcqe import (
    ExperimentArtifactWriter,
    StreamedBCQEError,
    StreamedBCQEImageProcessor,
    StreamingBCQEDataLoader,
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
