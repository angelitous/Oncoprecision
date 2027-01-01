from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import zipfile

import pytest


_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kaggle" / "orchestrate.py"
_SPEC = importlib.util.spec_from_file_location("oncoprecision_kaggle_orchestrator", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_orchestrator = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_orchestrator)


def _result_package(root: Path) -> None:
    root.mkdir(parents=True)
    files = {
        "worker-report.json": b'{"schema_version":"1.0","worker_status":"COMPLETED"}\n',
        "runs/0/checkpoint.pt": b"checkpoint-bytes",
    }
    records = []
    for name, value in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        records.append({
            "path": name,
            "size_bytes": len(value),
            "sha256": hashlib.sha256(value).hexdigest(),
        })
    manifest = {
        "schema_version": "1.0",
        "result_file_count": len(records),
        "result_size_bytes": sum(item["size_bytes"] for item in records),
        "files": records,
    }
    (root / "result-package-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )





def test_worker_source_pin_accepts_exact_commit_sha_and_rejects_branch_names(tmp_path):
    source = tmp_path / "run_worker.py"
    expected = "a" * 40
    source.write_text(
        'DEFAULT_SOURCE_REF = "' + expected + '"\\n',
        encoding="utf-8",
    )
    assert _orchestrator._validate_worker_source_pin(source) == expected

    source.write_text('DEFAULT_SOURCE_REF = "feat/autonomous-training-runtime-20270101"\\n', encoding="utf-8")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="KAGGLE_WORKER_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT",
    ):
        _orchestrator._validate_worker_source_pin(source)


def test_kernel_worker_source_is_synced_atomically_before_fingerprinting(tmp_path, monkeypatch):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    metadata = kernel / "kernel-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/kernel",
        "code_file": "run_worker.py",
    }), encoding="utf-8")
    source = tmp_path / "repository" / "scripts" / "kaggle" / "run_worker.py"
    source.parent.mkdir(parents=True)
    source.write_text('DEFAULT_SOURCE_REF = "' + "a" * 40 + '"\\nprint("repository worker v1")\\n', encoding="utf-8")
    monkeypatch.setattr(_orchestrator, "_worker_source_path", lambda: source)

    code_path = _orchestrator._sync_kernel_worker_code(kernel, metadata)
    assert code_path == kernel / "run_worker.py"
    assert code_path.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
    first = _orchestrator._kernel_code_fingerprint(kernel, metadata)

    source.write_text('DEFAULT_SOURCE_REF = "' + "b" * 40 + '"\\nprint("repository worker v2")\\n', encoding="utf-8")
    second = _orchestrator._kernel_code_fingerprint(kernel, metadata)
    assert code_path.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
    assert first != second


def test_kernel_worker_sync_rejects_path_traversal_before_copy(tmp_path, monkeypatch):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    metadata = kernel / "kernel-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/kernel",
        "code_file": "../outside.py",
    }), encoding="utf-8")
    source = tmp_path / "run_worker.py"
    source.write_text('DEFAULT_SOURCE_REF = "' + "a" * 40 + '"\\nprint("safe")\\n', encoding="utf-8")
    monkeypatch.setattr(_orchestrator, "_worker_source_path", lambda: source)

    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="KAGGLE_KERNEL_CODE_FILE_PATH_INVALID",
    ):
        _orchestrator._sync_kernel_worker_code(kernel, metadata)
    assert not (tmp_path / "outside.py").exists()


def test_kernel_worker_sync_rejects_symlink_target(tmp_path, monkeypatch):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    metadata = kernel / "kernel-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/kernel",
        "code_file": "run_worker.py",
    }), encoding="utf-8")
    source = tmp_path / "source.py"
    source.write_text("print('safe')\\n", encoding="utf-8")
    monkeypatch.setattr(_orchestrator, "_worker_source_path", lambda: source)
    outside = tmp_path / "outside.py"
    outside.write_text("do not overwrite", encoding="utf-8")
    try:
        (kernel / "run_worker.py").symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="KAGGLE_KERNEL_CODE_TARGET_SYMLINK_REJECTED",
    ):
        _orchestrator._sync_kernel_worker_code(kernel, metadata)
    assert outside.read_text(encoding="utf-8") == "do not overwrite"


def test_kernel_code_fingerprint_changes_when_worker_source_changes(tmp_path, monkeypatch):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    metadata = kernel / "kernel-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/kernel",
        "code_file": "run_worker.py",
    }), encoding="utf-8")
    source = tmp_path / "repository" / "run_worker.py"
    source.parent.mkdir()
    source.write_text('DEFAULT_SOURCE_REF = "' + "a" * 40 + '"\\nprint("version 1")\\n', encoding="utf-8")
    monkeypatch.setattr(_orchestrator, "_worker_source_path", lambda: source)

    first = _orchestrator._kernel_code_fingerprint(kernel, metadata)
    source.write_text('DEFAULT_SOURCE_REF = "' + "b" * 40 + '"\\nprint("version 2")\\n', encoding="utf-8")
    second = _orchestrator._kernel_code_fingerprint(kernel, metadata)
    assert first != second
    assert (kernel / "run_worker.py").read_text(encoding="utf-8") == source.read_text(encoding="utf-8")

def test_kernel_code_fingerprint_rejects_path_traversal(tmp_path):
    kernel = tmp_path / "kernel"
    kernel.mkdir()
    metadata = kernel / "kernel-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/kernel",
        "code_file": "../outside.py",
    }), encoding="utf-8")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="KAGGLE_KERNEL_CODE_FILE_PATH_INVALID",
    ):
        _orchestrator._kernel_code_fingerprint(kernel, metadata)


def test_result_package_hashes_and_exact_file_set_are_verified(tmp_path):
    root = tmp_path / "result"
    _result_package(root)
    manifest, digest = _orchestrator._verify_result_package(root)
    assert manifest["result_file_count"] == 2
    assert len(digest) == 64

    (root / "runs/0/checkpoint.pt").write_bytes(b"tampered")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="RESULT_PACKAGE_FILE_SIZE_MISMATCH|RESULT_PACKAGE_FILE_HASH_MISMATCH",
    ):
        _orchestrator._verify_result_package(root)


def test_result_package_rejects_unlisted_files_and_symlinks(tmp_path):
    root = tmp_path / "result"
    _result_package(root)
    (root / "unexpected.txt").write_text("not manifested", encoding="utf-8")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="RESULT_PACKAGE_MANIFEST_FILE_SET_MISMATCH",
    ):
        _orchestrator._verify_result_package(root)

    (root / "unexpected.txt").unlink()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    try:
        (root / "escape.txt").symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="RESULT_PACKAGE_UNLISTED_SYMLINK_REJECTED",
    ):
        _orchestrator._verify_result_package(root)


def test_kernel_metadata_remains_private_and_attaches_governance_and_state_datasets(tmp_path):
    metadata_path = tmp_path / "kernel-metadata.json"
    metadata_path.write_text(json.dumps({
        "id": "owner/private-worker",
        "dataset_sources": ["owner/existing-input"],
        "is_private": False,
        "enable_gpu": False,
    }), encoding="utf-8")

    _orchestrator._update_kernel_metadata(
        metadata_path,
        kernel_id="owner/private-worker",
        governance_dataset="owner/governance",
        state_dataset="owner/artos-state",
    )
    result = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert result["is_private"] is True
    assert result["enable_gpu"] is True
    assert result["dataset_sources"] == [
        "owner/existing-input",
        "owner/governance",
        "owner/artos-state",
    ]



@pytest.mark.parametrize(
    ("status_text", "expected"),
    [
        ("Kernel Worker Status: RUNNING", "RUNNING"),
        ("Kernel Worker Status: Queued", "RUNNING"),
        ("Kernel Worker Status: Complete", "COMPLETE"),
        ("Kernel Worker Status: Error", "FAILED"),
        ("unrecognized status", "UNKNOWN"),
    ],
)
def test_kernel_status_distinguishes_success_failure_and_active(monkeypatch, status_text, expected):
    monkeypatch.setattr(
        _orchestrator,
        "_run",
        lambda command, **kwargs: status_text,
    )
    assert _orchestrator._kernel_status("owner/private-worker") == expected


def test_active_kernel_status_prevents_overlapping_submission(monkeypatch):
    monkeypatch.setattr(
        _orchestrator,
        "_run",
        lambda command, **kwargs: "Kernel Worker Status: RUNNING",
    )
    assert _orchestrator._kernel_status("owner/private-worker") == "RUNNING"


def test_dataset_version_reads_current_version_number_from_kaggle_cli(monkeypatch):
    monkeypatch.setattr(
        _orchestrator,
        "_run",
        lambda command, **kwargs: '{"current_version_number":7}',
    )
    assert _orchestrator._dataset_version("owner/governance") == 7


def test_dataset_version_rejects_non_integer_or_missing_value(monkeypatch):
    monkeypatch.setattr(
        _orchestrator,
        "_run",
        lambda command, **kwargs: '{"status":"complete"}',
    )
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="KAGGLE_GOVERNANCE_DATASET_VERSION_INVALID",
    ):
        _orchestrator._dataset_version("owner/governance")



def test_scheduler_event_is_noop_for_same_dataset_and_worker_fingerprint():
    result = _orchestrator._research_event_state(
        {
            "governance_dataset_version": 4,
            "kernel_code_sha256": "a" * 64,
        },
        governance_version=4,
        kernel_code_sha256="a" * 64,
    )
    assert result == {
        "new_dataset_version": False,
        "new_worker_code": False,
        "new_research_event": False,
    }


def test_scheduler_event_triggers_for_new_governance_dataset_version():
    result = _orchestrator._research_event_state(
        {
            "governance_dataset_version": 4,
            "kernel_code_sha256": "a" * 64,
        },
        governance_version=5,
        kernel_code_sha256="a" * 64,
    )
    assert result["new_dataset_version"] is True
    assert result["new_worker_code"] is False
    assert result["new_research_event"] is True


def test_scheduler_event_triggers_for_changed_worker_code():
    result = _orchestrator._research_event_state(
        {
            "governance_dataset_version": 4,
            "kernel_code_sha256": "a" * 64,
        },
        governance_version=4,
        kernel_code_sha256="b" * 64,
    )
    assert result["new_dataset_version"] is False
    assert result["new_worker_code"] is True
    assert result["new_research_event"] is True


def test_scheduler_event_rejects_governance_dataset_version_rollback():
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="ORCHESTRATOR_GOVERNANCE_DATASET_VERSION_ROLLBACK",
    ):
        _orchestrator._research_event_state(
            {
                "governance_dataset_version": 5,
                "kernel_code_sha256": "a" * 64,
            },
            governance_version=4,
            kernel_code_sha256="a" * 64,
        )



@pytest.mark.parametrize("status", ["NO_WORK", "BLOCKED", "COMPLETED"])
def test_terminal_worker_result_is_noop_when_dataset_and_code_are_unchanged(status):
    state = {
        "last_worker_status": status,
        "last_result_manifest_sha256": "a" * 64,
    }
    assert _orchestrator._terminal_worker_noop(
        state,
        new_research_event=False,
        force_new_cycle=False,
        import_requested=False,
    ) is True


def test_terminal_worker_result_allows_import_after_completion():
    state = {
        "last_worker_status": "COMPLETED",
        "last_result_manifest_sha256": "a" * 64,
    }
    assert _orchestrator._terminal_worker_noop(
        state,
        new_research_event=False,
        force_new_cycle=False,
        import_requested=True,
    ) is False


@pytest.mark.parametrize(
    ("new_event", "force", "expected"),
    [(True, False, False), (False, True, False), (False, False, True)],
)
def test_terminal_worker_noop_only_stops_unchanged_non_import_poll(
    new_event,
    force,
    expected,
):
    state = {
        "last_worker_status": "COMPLETED",
        "last_result_manifest_sha256": "a" * 64,
    }
    assert _orchestrator._terminal_worker_noop(
        state,
        new_research_event=new_event,
        force_new_cycle=force,
        import_requested=False,
    ) is expected



def test_recovery_retry_waits_for_campaign_lease_expiry():
    staged = {
        "last_worker_status": "RECOVERABLE_STAGED",
        "retry_not_before_epoch": 2000,
    }
    assert _orchestrator._recovery_retry_is_due(staged, now_epoch=1999) is False
    assert _orchestrator._recovery_retry_is_due(staged, now_epoch=2000) is True
    assert _orchestrator._recovery_retry_is_due(staged, now_epoch=2001) is True


def test_recovery_retry_rejects_missing_or_invalid_deadline():
    with pytest.raises(_orchestrator.OrchestratorError, match="RECOVERY_RETRY_DEADLINE_INVALID"):
        _orchestrator._recovery_retry_is_due({"last_worker_status": "RECOVERABLE_STAGED"})
    with pytest.raises(_orchestrator.OrchestratorError, match="RECOVERY_RETRY_DEADLINE_INVALID"):
        _orchestrator._recovery_retry_is_due({
            "last_worker_status": "RECOVERABLE_STAGED",
            "retry_not_before_epoch": "tomorrow",
        })



def test_local_state_round_trip_binds_kernel_and_governance_dataset(tmp_path):
    path = tmp_path / "orchestrator-state.json"
    _orchestrator._record_result_state(
        path,
        kernel_id="owner/private-worker",
        governance_dataset="owner/governance",
        governance_version=4,
        manifest_sha256="a" * 64,
        worker_status="NO_WORK",
        kernel_code_sha256="c" * 64,
        state_archive_sha256="b" * 64,
    )
    loaded = _orchestrator._load_local_state(
        path,
        kernel_id="owner/private-worker",
        governance_dataset="owner/governance",
    )
    assert loaded["governance_dataset_version"] == 4
    assert loaded["last_worker_status"] == "NO_WORK"
    assert loaded["kernel_code_sha256"] == "c" * 64
    with pytest.raises(_orchestrator.OrchestratorError, match="ORCHESTRATOR_STATE_IDENTITY_MISMATCH"):
        _orchestrator._load_local_state(
            path,
            kernel_id="owner/another-worker",
            governance_dataset="owner/governance",
        )


def test_local_state_rejects_dangling_symlink(tmp_path):
    path = tmp_path / "orchestrator-state.json"
    try:
        path.symlink_to(tmp_path / "missing-target.json")
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(
        _orchestrator.OrchestratorError,
        match="ORCHESTRATOR_STATE_SYMLINK_REJECTED",
    ):
        _orchestrator._load_local_state(
            path,
            kernel_id="owner/private-worker",
            governance_dataset="owner/governance",
        )


def test_state_dataset_metadata_must_match_and_be_private(tmp_path, monkeypatch):
    monkeypatch.setattr(_orchestrator, "_run", lambda command, **kwargs: "state version created")
    metadata = tmp_path / "dataset-metadata.json"
    metadata.write_text(json.dumps({
        "id": "owner/artos-state",
        "title": "OncoPrecision ARTOS State",
        "licenses": [{"name": "other"}],
    }), encoding="utf-8")
    result = tmp_path / "result"
    _result_package(result)
    archive_stage = tmp_path / "stage"
    archive_stage.mkdir()

    _, digest = _orchestrator._create_state_dataset_version(
        result_root=result,
        metadata_source=metadata,
        state_dataset="owner/artos-state",
        stage_root=archive_stage,
        kernel_id="owner/private-worker",
    )
    archive = archive_stage / "artos-prior-result.zip"
    assert archive.is_file()
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    with zipfile.ZipFile(archive) as package:
        assert "result-package-manifest.json" in package.namelist()
        assert "runs/0/checkpoint.pt" in package.namelist()
