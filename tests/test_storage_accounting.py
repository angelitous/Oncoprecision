from __future__ import annotations

from pathlib import Path

import pytest

from oncoprecision.storage.accounting import (
    StorageAccountingError,
    measure_storage_paths,
)


def test_storage_accounting_measures_separate_roots(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    catalog.write_bytes(b"metadata")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "object.dcm").write_bytes(b"x" * 17)
    run = tmp_path / "run"
    run.mkdir()
    (run / "metrics.json").write_bytes(b"12345")

    report = dict((item.category, item) for item in measure_storage_paths({
        "pointer_catalog": catalog,
        "durable_run_artifacts": run,
        "raw_cache_objects": cache,
    }))

    assert report["pointer_catalog"].byte_size == len(b"metadata")
    assert report["durable_run_artifacts"].byte_size == 5
    assert report["raw_cache_objects"].byte_size == 17


def test_storage_accounting_includes_sqlite_wal_sidecars(tmp_path):
    database = tmp_path / "catalog.sqlite3"
    database.write_bytes(b"db")
    Path(str(database) + "-wal").write_bytes(b"wal")
    usage = measure_storage_paths({"catalog": database})[0]
    assert usage.file_count == 2
    assert usage.byte_size == 5


def test_storage_accounting_rejects_overlapping_roots(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "index.sqlite3").write_bytes(b"x")
    with pytest.raises(StorageAccountingError, match="STORAGE_PATHS_OVERLAP"):
        measure_storage_paths({
            "cache_root": root,
            "cache_index": root / "index.sqlite3",
        })


def test_storage_accounting_rejects_symlinks(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"safe")
    link = tmp_path / "linked"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable in this environment.")
    with pytest.raises(StorageAccountingError, match="SYMLINK_REJECTED"):
        measure_storage_paths({"catalog": link})


def test_storage_report_includes_optional_local_source_originals(tmp_path):
    from oncoprecision.datasets.streaming_cli import _storage_report

    cache_dir = tmp_path / "cache"
    source_root = tmp_path / "local-source-data"
    source_root.mkdir()
    source_file = source_root / "image.dcm"
    source_file.write_bytes(b"synthetic source image")
    run_root = tmp_path / "run"
    run_root.mkdir()
    dataset_record = tmp_path / "dataset-record.json"
    dataset_record.write_text("{}", encoding="utf-8")
    dua = tmp_path / "dua-attestation.json"
    dua.write_text("{}", encoding="utf-8")

    report = _storage_report({
        "asset_registry_db": str(tmp_path / "catalog.sqlite3"),
        "cache_dir": str(cache_dir),
        "queue_db": str(tmp_path / "queue.sqlite3"),
        "max_cache_gb": 0.01,
        "dataset_record": str(dataset_record),
        "dua_attestation": str(dua),
        "experiment_registry": str(tmp_path / "experiments.sqlite3"),
        "run_root": str(run_root),
        "source_data_root": str(source_root),
    })

    source_usage = report["categories"]["local_source_originals"]
    assert source_usage["byte_size"] == source_file.stat().st_size
    assert report["scope"] == "configured_paths_only_not_total_system_disk_usage"
    assert report["local_total_accounted_bytes"] >= source_file.stat().st_size
