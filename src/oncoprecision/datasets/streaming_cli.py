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
