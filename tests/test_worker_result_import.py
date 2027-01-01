from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import types
from pathlib import Path
import shutil

import pytest

from oncoprecision.experiments.training_result import build_training_result_report
from oncoprecision.experiments.worker_result_import import (
    WorkerResultImportError,
    import_worker_result,
)
_TESTS_PACKAGE = types.ModuleType("tests")
_TESTS_PACKAGE.__path__ = [str(Path(__file__).resolve().parent)]
sys.modules["tests"] = _TESTS_PACKAGE

_FIXTURE_PATH = Path(__file__).with_name("test_training_result_adapter.py")
_FIXTURE_SPEC = importlib.util.spec_from_file_location(
    "tests.test_training_result_adapter", _FIXTURE_PATH
)
assert _FIXTURE_SPEC is not None and _FIXTURE_SPEC.loader is not None
_FIXTURE_MODULE = importlib.util.module_from_spec(_FIXTURE_SPEC)
sys.modules[_FIXTURE_SPEC.name] = _FIXTURE_MODULE
_FIXTURE_SPEC.loader.exec_module(_FIXTURE_MODULE)
_prepare_training_result_fixture = _FIXTURE_MODULE._prepare_training_result_fixture


def _make_worker_package(tmp_path: Path, fixture: dict) -> Path:
    active = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )
    build_training_result_report(
        run_context=active,
        bundle_path=fixture["bundle_path"],
        repository_root=fixture["repository_root"],
        run_root=fixture["run_root"],
    )
    root = tmp_path / "worker-package"
    remote_run = root / "state" / "experiment-run"
    shutil.copytree(fixture["run_root"], remote_run)

    entries = []
    total = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        size = path.stat().st_size
        total += size
        entries.append({
            "path": relative,
            "size_bytes": size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    manifest = {
        "schema_version": "1.0",
        "worker": "synthetic-test",
        "code_provenance": "test",
        "result_file_count": len(entries),
        "result_size_bytes": total,
        "files": entries,
    }
    (root / "result-package-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return root


def test_remote_result_import_is_transactional_and_idempotent(tmp_path, monkeypatch):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    package = _make_worker_package(tmp_path, fixture)
    canonical_run_root = tmp_path / "canonical-run"

    imported = import_worker_result(
        package_root=package,
        experiment_id=fixture["manifest"].experiment_id,
        registry_path=fixture["registry"].path,
        canonical_run_root=canonical_run_root,
    )
    assert imported["status"] == "IMPORTED_AND_VERIFIED"
    assert imported["evidence"]["status"] == "PASS"
    registry_state = fixture["registry"].verify(fixture["manifest"].experiment_id)
    assert registry_state["status"] == "PASS"
    assert registry_state["experiments"][0]["results_recorded"] is True
    assert registry_state["experiments"][0]["last_event_type"] == "RUN_COMPLETED"

    repeated = import_worker_result(
        package_root=package,
        experiment_id=fixture["manifest"].experiment_id,
        registry_path=fixture["registry"].path,
        canonical_run_root=canonical_run_root,
    )
    assert repeated["status"] == "ALREADY_IMPORTED"
    assert repeated["result_report_sha256"] == imported["result_report_sha256"]


def test_worker_import_rejects_tampered_package_before_registry_mutation(tmp_path, monkeypatch):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    package = _make_worker_package(tmp_path, fixture)
    checkpoint = package / "state" / "experiment-run" / "model.json"
    checkpoint.write_text('{"tampered":true}\n', encoding="utf-8")

    before = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_sha256"]
    with pytest.raises(
        WorkerResultImportError,
        match="WORKER_RESULT_PACKAGE_FILE_HASH_MISMATCH",
    ):
        import_worker_result(
            package_root=package,
            experiment_id=fixture["manifest"].experiment_id,
            registry_path=fixture["registry"].path,
            canonical_run_root=tmp_path / "canonical-run",
        )
    after = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_sha256"]
    assert after == before


def test_worker_import_rejects_conflicting_canonical_files_without_registry_write(
    tmp_path,
    monkeypatch,
):
    fixture = _prepare_training_result_fixture(tmp_path, monkeypatch)
    package = _make_worker_package(tmp_path, fixture)
    canonical = tmp_path / "canonical-run"
    canonical.mkdir()
    (canonical / "model.json").write_text("different existing bytes", encoding="utf-8")

    before = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_sha256"]
    with pytest.raises(
        WorkerResultImportError,
        match="WORKER_RESULT_CANONICAL_FILE_CONFLICT",
    ):
        import_worker_result(
            package_root=package,
            experiment_id=fixture["manifest"].experiment_id,
            registry_path=fixture["registry"].path,
            canonical_run_root=canonical,
        )
    after = fixture["registry"].get_active_run_context(
        fixture["manifest"].experiment_id
    )["last_event_sha256"]
    assert after == before
