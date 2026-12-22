from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from oncoprecision.experiments.input_snapshot import (
    InputSnapshotError,
    assert_snapshot_matches_sources,
    capture_input_snapshot,
    verify_input_snapshot,
)
from oncoprecision.experiments.pathway_runner import (
    bind_pathway_plan_to_snapshot,
    ensure_run_root_available,
    execute_pathway_runner,
    prepare_pathway_runner,
)
from oncoprecision.experiments.registry import ExperimentRegistry
from tests.test_experiment_bundle import _make_bundle_fixture


def test_windows_stat_signature_uses_birthtime_when_available(monkeypatch):
    from oncoprecision.experiments import input_snapshot

    monkeypatch.setattr(input_snapshot.os, "name", "nt")
    path_stat = SimpleNamespace(
        st_dev=1, st_ino=2, st_size=3, st_mtime_ns=4,
        st_ctime_ns=100, st_birthtime_ns=10,
    )
    descriptor_stat = SimpleNamespace(
        st_dev=1, st_ino=2, st_size=3, st_mtime_ns=4,
        st_ctime_ns=999, st_birthtime_ns=10,
    )

    assert input_snapshot._stat_signature(path_stat) == (
        input_snapshot._stat_signature(descriptor_stat)
    )


def test_snapshot_cleanup_removes_read_only_files_and_directories(tmp_path):
    from oncoprecision.experiments.input_snapshot import _remove_snapshot_tree

    snapshot_root = tmp_path / "partial-snapshot"
    nested = snapshot_root / "workspace" / "source"
    nested.mkdir(parents=True)
    (snapshot_root / "blobs").mkdir()
    (nested / "input.dcm").write_bytes(b"synthetic-dicom")
    (snapshot_root / "blobs" / "content-addressed-blob").write_bytes(b"blob")

    # Snapshot artifacts and all enclosing workspace directories are
    # intentionally read-only while a run is active. POSIX needs the parent
    # directory writable to unlink a child; Windows also needs the file
    # read-only attribute cleared.
    for path in (
        nested / "input.dcm",
        snapshot_root / "blobs" / "content-addressed-blob",
    ):
        path.chmod(0o400)
    nested.chmod(0o500)
    (snapshot_root / "blobs").chmod(0o500)
    (snapshot_root / "workspace").chmod(0o500)
    snapshot_root.chmod(0o500)

    _remove_snapshot_tree(snapshot_root)

    assert not snapshot_root.exists()
    assert not nested.exists()


def _capture_snapshot(tmp_path, monkeypatch, *, run_id: str = "snapshot-run-001"):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    plan = prepare_pathway_runner(
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    run_root = ensure_run_root_available(tmp_path / "runs" / run_id)
    snapshot = capture_input_snapshot(
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
        snapshot_root=run_root / "input-snapshot",
        experiment_id=manifest.experiment_id,
        run_id=run_id,
    )
    assert_snapshot_matches_sources(
        snapshot,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    return (
        root, source, intake_run, bundle_path, manifest, manifest_path,
        plan, run_root, snapshot,
    )


def test_snapshot_manifest_is_path_minimized_and_content_addressed(
    tmp_path, monkeypatch
):
    root, source, intake_run, bundle_path, _, manifest_path, _, _, snapshot = (
        _capture_snapshot(tmp_path, monkeypatch)
    )

    payload = json.loads(snapshot.manifest_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "1.0"
    assert payload["snapshot_sha256"] == snapshot.sha256
    assert payload["file_count"] == snapshot.file_count
    assert payload["total_bytes"] == snapshot.total_bytes
    assert payload["capture_policy"] == "regular-files-only-no-symlinks-content-addressed-v1"
    assert {item["scope"] for item in payload["entries"]} == {
        "repository", "intake", "source"
    }
    assert all(set(item) == {"input_id", "scope", "sha256", "byte_size"} for item in payload["entries"])
    assert all(len(item["input_id"]) == 64 and len(item["sha256"]) == 64 for item in payload["entries"])
    serialized = snapshot.manifest_path.read_text(encoding="utf-8")
    assert str(root) not in serialized
    assert str(source) not in serialized
    assert str(intake_run) not in serialized
    assert bundle_path.name not in serialized
    assert manifest_path.name not in serialized
    assert verify_input_snapshot(snapshot.root, expected_sha256=snapshot.sha256).sha256 == snapshot.sha256


def test_snapshot_rejects_source_drift_after_capture(tmp_path, monkeypatch):
    (
        _, source, intake_run, bundle_path, _, manifest_path, _, _, snapshot,
    ) = _capture_snapshot(tmp_path, monkeypatch)

    source_file = next(path for path in source.rglob("*") if path.is_file())
    source_file.write_bytes(source_file.read_bytes() + b"post-capture-change")

    with pytest.raises(InputSnapshotError, match="SNAPSHOT_SOURCE_DRIFT_DETECTED"):
        assert_snapshot_matches_sources(
            snapshot,
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run,
            source_dir=source,
            repository_root=manifest_path.parent.parent,
        )


def test_snapshot_verifier_rejects_changed_workspace_bytes(tmp_path, monkeypatch):
    *_, snapshot = _capture_snapshot(tmp_path, monkeypatch)
    workspace_source = next(
        path
        for path in (snapshot.workspace_root / "source").rglob("*")
        if path.is_file()
    )
    workspace_source.chmod(0o600)
    workspace_source.write_bytes(workspace_source.read_bytes() + b"tampered")

    with pytest.raises(InputSnapshotError, match="SNAPSHOT_WORKSPACE_BYTE_MISMATCH"):
        verify_input_snapshot(snapshot.root, expected_sha256=snapshot.sha256)


def test_snapshot_hash_is_bound_to_run_and_runner_consumes_snapshot_not_live_files(
    tmp_path, monkeypatch
):
    (
        root, source, intake_run, bundle_path, manifest, manifest_path,
        plan, run_root, snapshot,
    ) = _capture_snapshot(tmp_path, monkeypatch, run_id="snapshot-bound-run")

    registry = ExperimentRegistry(tmp_path / "registry" / "snapshot.sqlite3")
    registered = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    assert registered["status"] == "REGISTERED"

    started = registry.start_verified_run(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
        run_id="snapshot-bound-run",
        runner=plan.runner_id,
        host_class="pytest-linux",
        input_snapshot_sha256=snapshot.sha256,
    )
    assert started["payload"]["input_snapshot_sha256"] == snapshot.sha256

    # The live source is intentionally changed after the verified run start.
    # The adapter must execute from the isolated snapshot workspace only.
    original_source_file = next(path for path in source.rglob("*") if path.is_file())
    original_source_file.write_bytes(original_source_file.read_bytes() + b"live-source-drift")

    snapshot_plan = bind_pathway_plan_to_snapshot(plan, snapshot)
    assert snapshot_plan.source_dir == snapshot.source_dir
    assert snapshot_plan.intake_run_dir == snapshot.intake_run_dir
    assert snapshot_plan.repository_root == snapshot.repository_root

    execution = execute_pathway_runner(
        snapshot_plan,
        start_receipt=started["payload"],
        run_root=run_root,
    )
    assert execution["status"] == "RUNNER_COMPLETED"
    assert execution["input_snapshot_sha256"] == snapshot.sha256
    assert execution["outcome"] == "ALL_ASSERTIONS_PASS"

    recorded = registry.record_verified_results(
        manifest.experiment_id,
        report_path=execution["report_path"],
        run_root=run_root,
    )
    assert recorded["status"] == "RECORDED"
    assert recorded["input_snapshot_sha256"] == snapshot.sha256
    assert any(
        item["artifact_id"] == "input-snapshot-manifest"
        for item in recorded["artifact_records"]
    )

    reverification = registry.verify_result_evidence(
        manifest.experiment_id,
        report_path=execution["report_path"],
        run_root=run_root,
    )
    assert reverification["status"] == "PASS"
    assert reverification["input_snapshot_sha256"] == snapshot.sha256


def test_snapshot_byte_limit_aborts_capture_without_leaving_partial_snapshot(
    tmp_path, monkeypatch
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments" / "synthetic-intake-bundle.manifest.json"
    snapshot_root = tmp_path / "snapshots" / "too-large"
    snapshot_root.parent.mkdir(parents=True)
    with pytest.raises(InputSnapshotError, match="SNAPSHOT_MAX_BYTES_EXCEEDED"):
        capture_input_snapshot(
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run,
            source_dir=source,
            repository_root=root,
            snapshot_root=snapshot_root,
            experiment_id=manifest.experiment_id,
            run_id="too-large",
            max_total_bytes=1,
        )
    assert not snapshot_root.exists()
