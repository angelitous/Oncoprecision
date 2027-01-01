from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kaggle" / "run_worker.py"
_SPEC = importlib.util.spec_from_file_location("oncoprecision_kaggle_worker", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_kaggle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_kaggle)


def _write_result(root: Path, *, name: str = "runs/0/checkpoint.pt", payload: bytes = b"weights") -> None:
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(payload)
    manifest = {
        "schema_version": "1.0",
        "files": [{
            "path": name,
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }],
    }
    (root / "result-package-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )






def test_kaggle_attempt_policy_preserves_default_and_caps_at_five():
    default_config = {}
    assert _kaggle._apply_kaggle_attempt_policy(default_config) == 3
    assert default_config["max_attempts"] == 3

    low_config = {"max_attempts": 1}
    assert _kaggle._apply_kaggle_attempt_policy(low_config) == 1

    high_config = {"max_attempts": 12}
    assert _kaggle._apply_kaggle_attempt_policy(high_config) == 5


@pytest.mark.parametrize("invalid", [0, -1, True, 2.5, "3"])
def test_kaggle_attempt_policy_rejects_invalid_values(invalid):
    with pytest.raises(_kaggle.KaggleWorkerError, match="SUPERVISOR_MAX_ATTEMPTS_INVALID"):
        _kaggle._apply_kaggle_attempt_policy({"max_attempts": invalid})


def test_kaggle_worker_uses_short_lease_for_preemption_reclamation():
    config = {"poll_seconds": 900, "lease_seconds": 46800}
    previous = _kaggle._apply_kaggle_lease_policy(config)
    assert config["poll_seconds"] == 30
    assert config["lease_seconds"] == 900
    assert previous == {"poll_seconds": 900, "lease_seconds": 46800}




def test_kaggle_repository_bootstrap_installs_declared_training_extras(tmp_path, monkeypatch):
    calls = []
    project_root = tmp_path / "project"

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[1:3] == ["rev-parse", "HEAD"]:
            return "a" * 40
        if command[1:3] == ["rev-parse", "HEAD^{tree}"]:
            return "b" * 40
        return ""

    monkeypatch.setattr(_kaggle, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(_kaggle, "_run", fake_run)

    provenance = _kaggle._prepare_repository("c" * 40)
    assert provenance == ("a" * 40 + ":" + "b" * 40)
    install_command, install_kwargs = calls[-1]
    assert install_command[-3:] == [
        "-m",
        "pip",
        "install",
    ] or install_command[-2:] == ["install", "-e"]
    assert "-e" in install_command
    assert ".[training,detection]" in install_command
    assert install_kwargs["timeout"] == 3600


def test_kaggle_worker_requires_an_exact_immutable_source_commit():
    expected = "a" * 40
    assert _kaggle._validate_source_ref(expected) == expected
    with pytest.raises(
        _kaggle.KaggleWorkerError,
        match="KAGGLE_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT",
    ):
        _kaggle._validate_source_ref("feat/autonomous-training-runtime-20270101")
    with pytest.raises(
        _kaggle.KaggleWorkerError,
        match="KAGGLE_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT",
    ):
        _kaggle._validate_source_ref("g" * 40)


def test_worker_subprocess_receives_explicit_timeout(monkeypatch):
    captured = {}
    class Result:
        stdout = "finished"

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return Result()

    monkeypatch.setattr(_kaggle.subprocess, "run", fake_run)
    result = _kaggle._run(["python", "--version"], timeout=123)
    assert result == "finished"
    assert captured["timeout"] == 123
    assert captured["check"] is True

def test_kaggle_identity_secret_preserves_exact_utf8_key(monkeypatch):
    from types import SimpleNamespace
    import sys

    expected = "the-exact-existing-local-aime-key-0123456789"
    client = SimpleNamespace(get_secret=lambda name: expected)
    monkeypatch.setitem(
        sys.modules,
        "kaggle_secrets",
        SimpleNamespace(UserSecretsClient=lambda: client),
    )
    assert _kaggle._get_identity_secret() == expected
    assert _kaggle._get_identity_secret().encode("utf-8") == expected.encode("utf-8")


def test_kaggle_identity_secret_rejects_short_key(monkeypatch):
    from types import SimpleNamespace
    import sys

    client = SimpleNamespace(get_secret=lambda name: "short")
    monkeypatch.setitem(
        sys.modules,
        "kaggle_secrets",
        SimpleNamespace(UserSecretsClient=lambda: client),
    )
    with pytest.raises(_kaggle.KaggleWorkerError, match="KAGGLE_IDENTITY_SECRET_TOO_SHORT"):
        _kaggle._get_identity_secret()




def test_non_aime_kaggle_tasks_do_not_require_identity_secret():
    config = {
        "datasets": [
            {"identity_key_env": "UNUSED_KEY", "tasks": [{
                "task_id": "detection-synthetic",
                "training_parameters": {},
            }]},
        ]
    }
    assert _kaggle._identity_required_dataset_indexes(config) == []


def test_remote_bcqe_and_mammo_audit_require_aime_identity_secret():
    config = {
        "datasets": [
            {"identity_key_env": "KEY_A", "tasks": [{
                "auto_audit_mammo_mx": True,
                "training_parameters": {},
            }]},
            {"identity_key_env": "KEY_B", "tasks": [{
                "training_parameters": {
                    "remote_execution": {"mode": "REMOTE_MAMMO_MX_STREAMED"},
                },
            }]},
            {"identity_key_env": "UNUSED", "tasks": [{
                "training_parameters": {},
            }]},
        ]
    }
    assert _kaggle._identity_required_dataset_indexes(config) == [0, 1]


def test_identity_secret_is_injected_into_each_supervisor_environment_name(monkeypatch):
    monkeypatch.delenv("ONCOPRECISION_IDENTITY_KEY", raising=False)
    monkeypatch.delenv("AIME_KEY_ALIAS", raising=False)
    config = {
        "datasets": [
            {
                "identity_key_env": "ONCOPRECISION_IDENTITY_KEY",
                "tasks": [{
                    "auto_audit_mammo_mx": True,
                    "training_parameters": {},
                }],
            },
            {
                "identity_key_env": "AIME_KEY_ALIAS",
                "tasks": [{
                    "training_parameters": {
                        "remote_execution": {"mode": "REMOTE_MAMMO_MX_STREAMED"},
                    },
                }],
            },
        ]
    }
    names = _kaggle._inject_identity_secret_environment(
        config,
        "same-existing-key-bytes-012345678901234567",
    )
    assert names == ["AIME_KEY_ALIAS", "ONCOPRECISION_IDENTITY_KEY"]
    assert __import__("os").environ["ONCOPRECISION_IDENTITY_KEY"] == __import__("os").environ["AIME_KEY_ALIAS"]
    assert __import__("os").environ["ONCOPRECISION_IDENTITY_KEY"].encode("utf-8") == b"same-existing-key-bytes-012345678901234567"


def test_identity_secret_injection_rejects_missing_configured_environment_name():
    with pytest.raises(_kaggle.KaggleWorkerError, match="SUPERVISOR_IDENTITY_KEY_ENV_INVALID"):
        _kaggle._inject_identity_secret_environment(
            {"datasets": [{"identity_key_env": "", "tasks": [{"auto_audit_mammo_mx": True}]}]},
            "a-key-that-should-not-be-injected",
        )

def test_prior_result_accepts_matching_manifest(tmp_path):
    root = tmp_path / "prior"
    root.mkdir()
    _write_result(root)
    assert _kaggle._verify_prior_result(
        root, allowed_input_root=tmp_path
    ) == root.resolve()


def test_prior_result_rejects_changed_file_and_unlisted_file(tmp_path):
    root = tmp_path / "prior"
    root.mkdir()
    _write_result(root)
    (root / "runs/0/checkpoint.pt").write_bytes(b"tampered")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_FILE_HASH_MISMATCH"):
        _kaggle._verify_prior_result(root, allowed_input_root=tmp_path)

    (root / "runs/0/checkpoint.pt").write_bytes(b"weights")
    (root / "unexpected.txt").write_text("unlisted", encoding="utf-8")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_MANIFEST_FILE_SET_MISMATCH"):
        _kaggle._verify_prior_result(root, allowed_input_root=tmp_path)



def test_prior_result_zip_extracts_verified_package_and_rejects_path_traversal(tmp_path):
    import zipfile

    package_root = tmp_path / "package"
    package_root.mkdir()
    _write_result(package_root)
    archive = tmp_path / "artos-prior-result.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for file in package_root.rglob("*"):
            if file.is_file():
                output.write(file, file.relative_to(package_root).as_posix())

    extracted = _kaggle._extract_prior_result_archive(
        archive, tmp_path / "restored"
    )
    assert (extracted / "runs/0/checkpoint.pt").read_bytes() == b"weights"

    traversal = tmp_path / "bad.zip"
    with zipfile.ZipFile(traversal, "w") as output:
        output.writestr("../outside.txt", b"escape")
    with pytest.raises(_kaggle.KaggleWorkerError, match="PRIOR_RESULT_ARCHIVE_PATH_REJECTED"):
        _kaggle._extract_prior_result_archive(traversal, tmp_path / "bad-restored")


def test_normalize_worker_report_blocks_failed_execution_without_resume_checkpoint(tmp_path):
    report = tmp_path / "worker-report.json"
    report.write_text(json.dumps({
        "schema_version": "1.0",
        "worker_status": "BLOCKED",
        "worker_reason": "BLOCKED",
    }), encoding="utf-8")

    normalized = _kaggle._normalize_worker_report(
        report,
        [tmp_path / "outputs"],
        process_exit_code=2,
        timed_out=False,
    )
    assert normalized["worker_status"] == "BLOCKED"
    assert normalized["resumable_checkpoint_count"] == 0
    assert normalized["execution_exit_code"] == 2


def test_normalize_worker_report_marks_only_full_state_checkpoint_as_recoverable(tmp_path):
    torch = pytest.importorskip("torch")
    output = tmp_path / "outputs"
    checkpoint = output / ".checkpoints" / "density" / "campaign.pt"
    checkpoint.parent.mkdir(parents=True)
    torch.save({
        "checkpoint_contract": "oncoprecision-full-state-checkpoint-v1",
        "schema_version": "1.0",
        "identity_sha256": "a" * 64,
        "model_state_dict": {"weight": torch.ones(1)},
        "optimizer_state_dict": {"state": {}, "param_groups": []},
    }, checkpoint)
    report = tmp_path / "worker-report.json"
    report.write_text(json.dumps({
        "schema_version": "1.0",
        "worker_status": "FAILED_RETRYABLE",
        "worker_reason": "TRAINING_ATTEMPT_FAILED",
    }), encoding="utf-8")

    normalized = _kaggle._normalize_worker_report(
        report,
        [output],
        process_exit_code=2,
        timed_out=False,
    )
    assert normalized["worker_status"] == "RECOVERABLE"
    assert normalized["resumable_checkpoint_count"] == 1
    assert normalized["resumable_checkpoints"][0]["sha256"]



def test_normalize_worker_report_never_retries_governance_block_even_with_old_checkpoint(tmp_path):
    torch = pytest.importorskip("torch")
    output = tmp_path / "outputs"
    checkpoint = output / ".checkpoints" / "density" / "campaign.pt"
    checkpoint.parent.mkdir(parents=True)
    torch.save({
        "checkpoint_contract": "oncoprecision-full-state-checkpoint-v1",
        "schema_version": "1.0",
        "identity_sha256": "a" * 64,
        "model_state_dict": {"weight": torch.ones(1)},
        "optimizer_state_dict": {"state": {}, "param_groups": []},
    }, checkpoint)
    report = tmp_path / "worker-report.json"
    report.write_text(json.dumps({
        "schema_version": "1.0",
        "worker_status": "BLOCKED",
        "worker_reason": "DATASET_GOVERNANCE_NOT_ACCEPTED",
    }), encoding="utf-8")

    normalized = _kaggle._normalize_worker_report(
        report, [output], process_exit_code=2, timed_out=False
    )
    assert normalized["worker_status"] == "BLOCKED"
    assert normalized["resumable_checkpoint_count"] == 1



def _make_remote_bcqe_recovery_state(state_root: Path, *, status: str = "IN_PROGRESS") -> Path:
    state_file = state_root / "experiment-run" / "remote_bcqe" / "campaign_state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    identity = {
        "schema_version": "1.0",
        "experiment_id": "experiment-123",
        "run_id": "run-456",
        "dataset_id": "mammo-mx-17740027",
        "dataset_version": "1.0",
        "dataset_manifest_sha256": "a" * 64,
        "remote_audit_run_id": "audit-123",
        "remote_audit_receipt_count": 1,
        "remote_audit_code_manifest_sha256": "e" * 64,
        "remote_audit_execution_config_sha256": "f" * 64,
        "remote_catalog_sha256": "1" * 64,
        "metadata_csv_sha256": "2" * 64,
        "protocol_id": "bcqe-fcm-v1",
        "protocol_sha256": "3" * 64,
        "protocol_file_sha256": "4" * 64,
        "freeze_record_sha256": "5" * 64,
        "split_manifest_sha256": "b" * 64,
        "split_audit_sha256": "6" * 64,
        "preprocessing_sha256": "7" * 64,
        "config_sha256": "8" * 64,
        "statistical_analysis_plan_sha256": "9" * 64,
        "code_commit_sha": "c" * 40,
        "code_tree_sha": "d" * 40,
        "random_seeds": {"B0": 11, "B1": 1011},
        "configuration": {"feature_version": "remote-bcqe-b0-b1-features-1.0"},
        "patient_counts_by_split": {"TRAIN": 5, "VALIDATION": 2, "TEST": 1},
        "image_counts_by_split": {"TRAIN": 10, "VALIDATION": 4, "TEST": 2},
    }
    digest = hashlib.sha256(json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")).hexdigest()
    state_file.write_text(json.dumps({
        "schema_version": "1.0",
        "status": status,
        "campaign_identity_sha256": digest,
        "campaign_identity": identity,
    }, sort_keys=True, indent=2), encoding="utf-8")
    return state_file


def test_remote_bcqe_campaign_state_is_a_recovery_artifact_after_preemption(tmp_path):
    state_root = tmp_path / "state"
    state_file = _make_remote_bcqe_recovery_state(state_root, status="IN_PROGRESS")
    artifacts = _kaggle._find_identity_bound_resume_checkpoints([], state_root)
    assert len(artifacts) == 1
    assert artifacts[0]["kind"] == "REMOTE_BCQE_CAMPAIGN_STATE"
    assert artifacts[0]["run_id"] == "run-456"
    assert artifacts[0]["sha256"] == hashlib.sha256(state_file.read_bytes()).hexdigest()


def test_remote_bcqe_campaign_state_rejects_identity_hash_drift(tmp_path):
    state_root = tmp_path / "state"
    state_file = _make_remote_bcqe_recovery_state(state_root, status="IN_PROGRESS")
    payload = json.loads(state_file.read_text(encoding="utf-8"))
    payload["campaign_identity"]["dataset_manifest_sha256"] = "f" * 64
    state_file.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(
        _kaggle.KaggleWorkerError,
        match="REMOTE_BCQE_RECOVERY_IDENTITY_INVALID",
    ):
        _kaggle._find_identity_bound_resume_checkpoints([], state_root)


def test_remote_bcqe_campaign_state_turns_timeout_into_recoverable_worker(tmp_path):
    state_root = tmp_path / "state"
    _make_remote_bcqe_recovery_state(state_root, status="IN_PROGRESS")
    report_path = tmp_path / "worker-report.json"
    report_path.write_text(json.dumps({
        "schema_version": "1.0",
        "worker_status": "INTERRUPTED",
        "worker_reason": "WORKER_PROCESS_TIMEOUT",
    }), encoding="utf-8")
    normalized = _kaggle._normalize_worker_report(
        report_path,
        [],
        process_exit_code=124,
        timed_out=True,
        state_root=state_root,
    )
    assert normalized["worker_status"] == "RECOVERABLE"
    assert normalized["resumable_checkpoint_count"] == 1
    assert normalized["resumable_checkpoints"][0]["kind"] == "REMOTE_BCQE_CAMPAIGN_STATE"


def test_normalize_worker_report_preserves_no_work_status(tmp_path):
    report = tmp_path / "worker-report.json"
    report.write_text(json.dumps({
        "schema_version": "1.0",
        "worker_status": "NO_WORK",
        "worker_reason": "NO_WORK",
    }), encoding="utf-8")
    normalized = _kaggle._normalize_worker_report(
        report,
        [],
        process_exit_code=0,
        timed_out=False,
    )
    assert normalized["worker_status"] == "NO_WORK"

def test_result_staging_creates_manifest_with_hashes(tmp_path, monkeypatch):
    source = tmp_path / "attempt-1"
    source.mkdir()
    (source / "checkpoint.pt").write_bytes(b"model-checkpoint")
    state = tmp_path / "state"
    state.mkdir()
    report = tmp_path / "worker-report.json"
    report.write_text('{"worker_status":"COMPLETED"}\n', encoding="utf-8")
    output = tmp_path / "result-package"
    monkeypatch.setattr(_kaggle, "RESULT_ROOT", output)

    result = _kaggle._stage_outputs([source], state, "a" * 40 + ":" + "b" * 40, report)
    manifest = json.loads((result / "result-package-manifest.json").read_text(encoding="utf-8"))
    records = {item["path"]: item for item in manifest["files"]}
    assert "runs/0/checkpoint.pt" in records
    assert "worker-report.json" in records
    assert records["runs/0/checkpoint.pt"]["sha256"] == hashlib.sha256(
        (result / "runs/0/checkpoint.pt").read_bytes()
    ).hexdigest()
    assert not any(".secrets" in path for path in records)


def test_result_staging_rejects_symlinks(tmp_path, monkeypatch):
    source = tmp_path / "attempt-1"
    source.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("not part of the run", encoding="utf-8")
    link = source / "escape.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable on this filesystem")
    state = tmp_path / "state"
    state.mkdir()
    report = tmp_path / "worker-report.json"
    report.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(_kaggle, "RESULT_ROOT", tmp_path / "result-package")

    with pytest.raises(_kaggle.KaggleWorkerError, match="SYMLINK_IN_RESULT_PACKAGE_REJECTED"):
        _kaggle._stage_outputs([source], state, "commit:tree", report)
