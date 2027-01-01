"""Kaggle batch adapter for the OncoPrecision ARTOS portable worker.

A Kaggle session is ephemeral. This script runs one finite cycle and stages a
hash-manifested result package under /kaggle/working/ARTOS/result-package.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import zipfile
from typing import Any

REPOSITORY_URL = "https://github.com/angelitous/Oncoprecision.git"
DEFAULT_SOURCE_REF = "68f61f58d4ed8fb729dce174994b3fee03e919ab"
WORK_ROOT = Path("/kaggle/working/ARTOS")
PROJECT_ROOT = Path("/kaggle/working/oncoprecision-source")
RESULT_ROOT = WORK_ROOT / "result-package"
MAX_RESULT_BYTES = 18 * 1024**3


class KaggleWorkerError(RuntimeError):
    pass


def _validate_source_ref(source_ref: str) -> str:
    if (
        not isinstance(source_ref, str)
        or len(source_ref) != 40
        or any(character not in "0123456789abcdef" for character in source_ref)
    ):
        raise KaggleWorkerError("KAGGLE_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT")
    return source_ref


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: int | None = None,
) -> str:
    completed = subprocess.run(
        command,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    return completed.stdout.strip()


def _discover_config(explicit: Path | None) -> Path:
    if explicit is not None:
        candidate = explicit.expanduser().resolve(strict=True)
    else:
        matches = list(Path("/kaggle/input").rglob("local-training-supervisor.json"))
        if len(matches) != 1:
            raise KaggleWorkerError(
                "EXPECTED_EXACTLY_ONE_LOCAL_TRAINING_SUPERVISOR_JSON_IN_KAGGLE_INPUT"
            )
        candidate = matches[0].resolve(strict=True)
    if not candidate.is_file() or not str(candidate).startswith("/kaggle/input/"):
        raise KaggleWorkerError("KAGGLE_CONFIG_MUST_BE_AN_INPUT_FILE")
    return candidate


def _get_identity_secret() -> str:
    """Return the exact original UTF-8 AIME key representation.

    The canonical supervisor's existing local audit path reads this key from an
    environment variable and encodes it as UTF-8. The remote adapter reads the
    same bytes from a protected file; both paths must receive identical bytes.
    """
    try:
        from kaggle_secrets import UserSecretsClient
    except ImportError as exc:
        raise KaggleWorkerError("KAGGLE_SECRETS_CLIENT_UNAVAILABLE") from exc
    try:
        value = UserSecretsClient().get_secret("ONCOPRECISION_IDENTITY_KEY")
    except Exception as exc:
        raise KaggleWorkerError("KAGGLE_IDENTITY_SECRET_NOT_CONFIGURED") from exc
    if not isinstance(value, str) or not value:
        raise KaggleWorkerError("KAGGLE_IDENTITY_SECRET_INVALID")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as exc:
        raise KaggleWorkerError("KAGGLE_IDENTITY_SECRET_ENCODING_INVALID") from exc
    if len(encoded) < 32:
        raise KaggleWorkerError("KAGGLE_IDENTITY_SECRET_TOO_SHORT")
    return value


def _identity_required_dataset_indexes(config: dict[str, Any]) -> list[int]:
    datasets = config.get("datasets")
    if not isinstance(datasets, list) or not datasets:
        raise KaggleWorkerError("SUPERVISOR_DATASETS_REQUIRED")
    required: list[int] = []
    for index, dataset in enumerate(datasets):
        if not isinstance(dataset, dict):
            raise KaggleWorkerError("SUPERVISOR_DATASET_CONFIG_INVALID")
        tasks = dataset.get("tasks", [])
        if not isinstance(tasks, list):
            raise KaggleWorkerError("SUPERVISOR_TASKS_CONFIG_INVALID")
        needs_identity = False
        for task in tasks:
            if not isinstance(task, dict):
                raise KaggleWorkerError("SUPERVISOR_TASK_CONFIG_INVALID")
            parameters = task.get("training_parameters", {})
            if parameters is not None and not isinstance(parameters, dict):
                raise KaggleWorkerError("SUPERVISOR_TRAINING_PARAMETERS_INVALID")
            if (
                task.get("auto_audit_mammo_mx") is True
                or (
                    isinstance(parameters, dict)
                    and parameters.get("remote_execution") is not None
                )
            ):
                needs_identity = True
                break
        if needs_identity:
            required.append(index)
    return required


def _inject_identity_secret_environment(
    config: dict[str, Any],
    secret: str,
) -> list[str]:
    """Expose the exact existing identity string only to pathways that require AIME."""
    names: set[str] = set()
    for index in _identity_required_dataset_indexes(config):
        dataset = config["datasets"][index]
        name = dataset.get("identity_key_env")
        if not isinstance(name, str) or not name.strip():
            raise KaggleWorkerError("SUPERVISOR_IDENTITY_KEY_ENV_INVALID")
        names.add(name)
    for name in names:
        os.environ[name] = secret
    return sorted(names)


def _copy_required_file(source_value: str, destination: Path, *, label: str) -> None:
    requested = Path(source_value).expanduser()
    if requested.is_symlink():
        raise KaggleWorkerError(f"{label}_SYMLINK_REJECTED")
    source = requested.resolve(strict=True)
    if not source.is_file() or not str(source).startswith("/kaggle/input/"):
        raise KaggleWorkerError(f"{label}_MUST_BE_A_READ_ONLY_KAGGLE_INPUT_FILE")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _copy_required_directory(source_value: str, destination: Path, *, label: str) -> None:
    requested = Path(source_value).expanduser()
    if requested.is_symlink():
        raise KaggleWorkerError(f"{label}_SYMLINK_REJECTED")
    source = requested.resolve(strict=True)
    if not source.is_dir() or not str(source).startswith("/kaggle/input/"):
        raise KaggleWorkerError(f"{label}_MUST_BE_A_READ_ONLY_KAGGLE_INPUT_DIRECTORY")
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)


def _prepare_repository(source_ref: str) -> str:
    if PROJECT_ROOT.exists():
        shutil.rmtree(PROJECT_ROOT)
    PROJECT_ROOT.parent.mkdir(parents=True, exist_ok=True)
    _run(["git", "clone", "--filter=blob:none", "--no-checkout", REPOSITORY_URL, str(PROJECT_ROOT)])
    _run(["git", "fetch", "--depth=1", "origin", source_ref], cwd=PROJECT_ROOT)
    _run(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=PROJECT_ROOT)
    commit = _run(["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT)
    tree = _run(["git", "rev-parse", "HEAD^{tree}"], cwd=PROJECT_ROOT)
    _run([sys.executable, "-m", "pip", "install", "-e", ".[training,detection]"], cwd=PROJECT_ROOT, timeout=3600)
    return commit + ":" + tree


def _verify_prior_result(
    prior_root: Path,
    *,
    allowed_input_root: str | Path = "/kaggle/input",
) -> Path:
    requested_root = prior_root.expanduser()
    if requested_root.is_symlink():
        raise KaggleWorkerError("PRIOR_RESULT_DIRECTORY_SYMLINK_REJECTED")
    root = requested_root.resolve(strict=True)
    allowed_root = Path(allowed_input_root).expanduser().resolve(strict=True)
    if not root.is_relative_to(allowed_root) or root == allowed_root or not root.is_dir():
        raise KaggleWorkerError("PRIOR_RESULT_MUST_BE_A_READ_ONLY_KAGGLE_INPUT_DIRECTORY")
    manifest_path = root / "result-package-manifest.json"
    if not manifest_path.is_file():
        raise KaggleWorkerError("PRIOR_RESULT_MANIFEST_MISSING")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise KaggleWorkerError("PRIOR_RESULT_MANIFEST_INVALID")
    listed_paths: set[str] = set()
    for item in entries:
        relative = Path(str(item.get("path", "")))
        if relative.is_absolute() or ".." in relative.parts:
            raise KaggleWorkerError("PRIOR_RESULT_PATH_TRAVERSAL_REJECTED")
        candidate = root / relative
        if candidate.is_symlink():
            raise KaggleWorkerError("PRIOR_RESULT_SYMLINK_REJECTED")
        file = candidate.resolve(strict=True)
        if not str(file).startswith(str(root) + os.sep) or not file.is_file():
            raise KaggleWorkerError("PRIOR_RESULT_FILE_PATH_INVALID")
        listed_paths.add(relative.as_posix())
        if file.stat().st_size != int(item["size_bytes"]) or _sha256(file) != item["sha256"]:
            raise KaggleWorkerError("PRIOR_RESULT_FILE_HASH_MISMATCH")
    actual_paths: set[str] = set()
    for candidate in root.rglob("*"):
        if candidate == manifest_path:
            continue
        if candidate.is_symlink():
            raise KaggleWorkerError("PRIOR_RESULT_UNLISTED_SYMLINK_REJECTED")
        if candidate.is_file():
            actual_paths.add(candidate.relative_to(root).as_posix())
    if actual_paths != listed_paths:
        raise KaggleWorkerError("PRIOR_RESULT_MANIFEST_FILE_SET_MISMATCH")
    return root


def _extract_prior_result_archive(archive: Path, extraction_root: Path) -> Path:
    archive = archive.expanduser().resolve(strict=True)
    if not archive.is_file() or archive.is_symlink():
        raise KaggleWorkerError("PRIOR_RESULT_ARCHIVE_INVALID")
    if extraction_root.exists():
        shutil.rmtree(extraction_root)
    extraction_root.mkdir(parents=True, exist_ok=True)
    total_uncompressed = 0
    declared_names: set[str] = set()
    try:
        with zipfile.ZipFile(archive, "r") as package:
            for info in package.infolist():
                member_name = info.filename
                member = Path(member_name)
                mode = info.external_attr >> 16
                if (
                    not member_name
                    or "\\\\" in member_name
                    or member.is_absolute()
                    or ".." in member.parts
                    or stat.S_ISLNK(mode)
                    or member_name in declared_names
                ):
                    raise KaggleWorkerError("PRIOR_RESULT_ARCHIVE_PATH_REJECTED")
                declared_names.add(member_name)
                total_uncompressed += int(info.file_size)
                if total_uncompressed > MAX_RESULT_BYTES:
                    raise KaggleWorkerError("PRIOR_RESULT_ARCHIVE_EXCEEDS_OUTPUT_BUDGET")
                target = (extraction_root / member).resolve()
                if not target.is_relative_to(extraction_root.resolve()):
                    raise KaggleWorkerError("PRIOR_RESULT_ARCHIVE_PATH_TRAVERSAL_REJECTED")
            package.extractall(extraction_root)
    except KaggleWorkerError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise KaggleWorkerError("PRIOR_RESULT_ARCHIVE_EXTRACTION_FAILED") from exc
    return _verify_prior_result(
        extraction_root, allowed_input_root=extraction_root.parent
    )


def _discover_prior_result() -> Path | None:
    direct = [
        candidate.parent
        for candidate in Path("/kaggle/input").glob("*/result-package-manifest.json")
    ]
    archives = list(Path("/kaggle/input").glob("*/artos-prior-result.zip"))
    if len(direct) + len(archives) > 1:
        raise KaggleWorkerError("MULTIPLE_PRIOR_RESULTS_REQUIRE_EXPLICIT_SELECTION")
    if direct:
        return _verify_prior_result(direct[0], allowed_input_root="/kaggle/input")
    if not archives:
        return None
    return _extract_prior_result_archive(
        archives[0], WORK_ROOT / "prior-result"
    )


def _apply_kaggle_lease_policy(config: dict[str, Any]) -> dict[str, int]:
    """Use a short campaign lease so a preempted notebook can be reclaimed safely."""
    previous_poll = config.get("poll_seconds", 60)
    previous_lease = config.get("lease_seconds", 60)
    config["poll_seconds"] = 30
    config["lease_seconds"] = 15 * 60
    return {
        "poll_seconds": int(previous_poll) if isinstance(previous_poll, int) and not isinstance(previous_poll, bool) else 0,
        "lease_seconds": int(previous_lease) if isinstance(previous_lease, int) and not isinstance(previous_lease, bool) else 0,
    }


def _apply_kaggle_attempt_policy(config: dict[str, Any]) -> int:
    """Keep retries bounded: preserve the configured default, cap hosted attempts at five."""
    attempts = config.get("max_attempts", 3)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        raise KaggleWorkerError("SUPERVISOR_MAX_ATTEMPTS_INVALID")
    config["max_attempts"] = min(attempts, 5)
    return config["max_attempts"]


def _prepare_worker_config(
    config_path: Path,
    prior_result: Path | None = None,
) -> tuple[Path, list[Path], Path]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("datasets"), list):
        raise KaggleWorkerError("SUPERVISOR_CONFIG_INVALID")
    identity_dataset_indexes = _identity_required_dataset_indexes(config)
    secret = _get_identity_secret() if identity_dataset_indexes else None
    if secret is not None:
        _inject_identity_secret_environment(config, secret)

    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    state_root = WORK_ROOT / "state"
    state_root.mkdir(parents=True, exist_ok=True)
    prior_root = None
    if prior_result is not None:
        allowed_root = (
            Path("/kaggle/input")
            if prior_result.resolve().is_relative_to(Path("/kaggle/input"))
            else WORK_ROOT
        )
        prior_root = _verify_prior_result(prior_result, allowed_input_root=allowed_root)
    if prior_root is not None:
        prior_state = prior_root / "state"
        if prior_state.is_dir():
            shutil.copytree(prior_state, state_root, dirs_exist_ok=True)
    secret_path: Path | None = None
    if secret is not None:
        secret_root = WORK_ROOT / ".secrets"
        secret_root.mkdir(parents=True, exist_ok=True)
        secret_path = secret_root / "identity-key.bin"
        secret_path.write_bytes(secret.encode("utf-8"))
        try:
            os.chmod(secret_path, 0o600)
        except OSError:
            pass

    config["repository_root"] = str(PROJECT_ROOT)
    config["state_db"] = str(state_root / "campaign-ledger.sqlite3")
    _apply_kaggle_lease_policy(config)
    _apply_kaggle_attempt_policy(config)
    configured_outputs: list[Path] = []

    for dataset_index, dataset in enumerate(config["datasets"]):
        tasks = dataset.get("tasks", [])
        remote_only = bool(tasks) and all(
            task.get("training_parameters", {}).get("remote_execution") is not None
            for task in tasks
        )
        if remote_only:
            dataset["data_root"] = str(WORK_ROOT / f"remote-source-placeholder-{dataset_index}")
            Path(dataset["data_root"]).mkdir(parents=True, exist_ok=True)

        for task_index, task in enumerate(tasks):
            output_root = WORK_ROOT / "runs" / str(dataset_index) / str(task.get("task_id", task_index))
            output_root.mkdir(parents=True, exist_ok=True)
            task["output_root"] = str(output_root)
            configured_outputs.append(output_root)

            remote = task.get("training_parameters", {}).get("remote_execution")
            if remote is None:
                continue

            # Writable registry/journal/run state is copied from a versioned,
            # read-only Kaggle input. Missing prior state is a hard blocker.
            for field, filename in (
                ("catalog_db", "catalog.sqlite3"),
                ("journal_db", "audit-journal.sqlite3"),
                ("experiment_registry_db", "experiment-registry.sqlite3"),
            ):
                target = state_root / filename
                if not target.is_file():
                    _copy_required_file(remote[field], target, label=field.upper())
                remote[field] = str(target)

            audit_copy = state_root / "audit-output"
            if not audit_copy.is_dir():
                _copy_required_directory(remote["audit_output_dir"], audit_copy, label="AUDIT_OUTPUT")
            remote["audit_output_dir"] = str(audit_copy)

            run_copy = state_root / "experiment-run"
            if not run_copy.is_dir():
                _copy_required_directory(remote["run_root"], run_copy, label="EXPERIMENT_RUN")
            remote["run_root"] = str(run_copy)

            if secret_path is None:
                raise KaggleWorkerError("REMOTE_BCQE_REQUIRES_AIME_IDENTITY_SECRET")
            remote["identity_key_file"] = str(secret_path)
            remote["cache_root"] = str(WORK_ROOT / "cache" / f"dataset-{dataset_index}")
            Path(remote["cache_root"]).mkdir(parents=True, exist_ok=True)

            for field in ("bundle_path", "protocol_snapshot"):
                candidate = Path(remote[field])
                if not candidate.is_absolute():
                    remote[field] = str((PROJECT_ROOT / candidate).resolve(strict=True))

            split = Path(remote["frozen_split_manifest"]).expanduser().resolve(strict=True)
            if not str(split).startswith("/kaggle/input/"):
                raise KaggleWorkerError("FROZEN_SPLIT_MUST_BE_READ_ONLY_KAGGLE_INPUT")
            remote["frozen_split_manifest"] = str(split)

    if not configured_outputs:
        raise KaggleWorkerError("NO_CONFIGURED_TASKS")
    if prior_root is not None:
        previous_runs = prior_root / "runs"
        for index, output_root in enumerate(configured_outputs):
            previous = previous_runs / str(index)
            if previous.is_dir():
                output_root.mkdir(parents=True, exist_ok=True)
                shutil.copytree(previous, output_root, dirs_exist_ok=True)

    prepared = WORK_ROOT / "worker-config.json"
    prepared.write_text(
        json.dumps(config, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return prepared, configured_outputs, state_root


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reject_symlinks(root: Path) -> None:
    if root.is_symlink():
        raise KaggleWorkerError("SYMLINK_IN_RESULT_PACKAGE_REJECTED")
    if root.is_dir():
        for candidate in root.rglob("*"):
            if candidate.is_symlink():
                raise KaggleWorkerError("SYMLINK_IN_RESULT_PACKAGE_REJECTED")


def _find_identity_bound_resume_checkpoints(
    outputs: list[Path],
    state_root: Path | None = None,
) -> list[dict[str, str]]:
    """Find full-state neural checkpoints and canonical remote-BCQE recovery state."""
    found: list[dict[str, str]] = []
    try:
        import torch
    except ImportError:
        torch = None

    if torch is not None:
        for output_root in outputs:
            checkpoint_root = output_root / ".checkpoints"
            if not checkpoint_root.is_dir() or checkpoint_root.is_symlink():
                continue
            for path in checkpoint_root.rglob("*.pt"):
                if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
                    continue
                try:
                    payload = torch.load(path, map_location="cpu", weights_only=True)
                except Exception:
                    continue
                if (
                    isinstance(payload, dict)
                    and payload.get("checkpoint_contract") == "oncoprecision-full-state-checkpoint-v1"
                    and payload.get("schema_version") == "1.0"
                    and isinstance(payload.get("identity_sha256"), str)
                    and isinstance(payload.get("model_state_dict"), dict)
                    and isinstance(payload.get("optimizer_state_dict"), dict)
                ):
                    found.append({
                        "kind": "PYTORCH_FULL_STATE",
                        "path": path.relative_to(output_root).as_posix(),
                        "sha256": _sha256(path),
                        "identity_sha256": payload["identity_sha256"],
                    })

    if state_root is not None:
        remote_state = state_root / "experiment-run" / "remote_bcqe" / "campaign_state.json"
        if remote_state.is_symlink() or any(parent.is_symlink() for parent in remote_state.parents):
            raise KaggleWorkerError("REMOTE_BCQE_RECOVERY_STATE_SYMLINK_REJECTED")
        if remote_state.is_file():
            try:
                payload = json.loads(remote_state.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError) as exc:
                raise KaggleWorkerError("REMOTE_BCQE_RECOVERY_STATE_INVALID") from exc
            identity = payload.get("campaign_identity") if isinstance(payload, dict) else None
            if (
                isinstance(payload, dict)
                and payload.get("schema_version") == "1.0"
                and payload.get("status") in {"IN_PROGRESS", "READY_TO_REGISTER"}
                and isinstance(identity, dict)
            ):
                encoded = json.dumps(
                    identity,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ).encode("utf-8")
                identity_sha256 = hashlib.sha256(encoded).hexdigest()
                sha256_fields = (
                    "dataset_manifest_sha256",
                    "remote_audit_code_manifest_sha256",
                    "remote_audit_execution_config_sha256",
                    "remote_catalog_sha256",
                    "metadata_csv_sha256",
                    "protocol_sha256",
                    "protocol_file_sha256",
                    "split_manifest_sha256",
                    "split_audit_sha256",
                    "preprocessing_sha256",
                    "config_sha256",
                    "statistical_analysis_plan_sha256",
                )
                git_fields = ("code_commit_sha", "code_tree_sha")
                string_fields = (
                    "experiment_id", "run_id", "dataset_id", "dataset_version",
                    "remote_audit_run_id", "protocol_id",
                )
                if (
                    payload.get("campaign_identity_sha256") != identity_sha256
                    or any(
                        not isinstance(identity.get(field), str) or not identity[field]
                        for field in string_fields
                    )
                    or any(
                        not isinstance(identity.get(field), str)
                        or len(identity[field]) != 64
                        or any(character not in "0123456789abcdef" for character in identity[field])
                        for field in sha256_fields
                    )
                    or any(
                        not isinstance(identity.get(field), str)
                        or len(identity[field]) not in {40, 64}
                        or any(character not in "0123456789abcdef" for character in identity[field])
                        for field in git_fields
                    )
                    or (
                        identity.get("freeze_record_sha256") is not None
                        and (
                            not isinstance(identity["freeze_record_sha256"], str)
                            or len(identity["freeze_record_sha256"]) != 64
                            or any(
                                character not in "0123456789abcdef"
                                for character in identity["freeze_record_sha256"]
                            )
                        )
                    )
                    or isinstance(identity.get("remote_audit_receipt_count"), bool)
                    or not isinstance(identity.get("remote_audit_receipt_count"), int)
                    or identity["remote_audit_receipt_count"] < 1
                    or not isinstance(identity.get("random_seeds"), dict)
                    or not isinstance(identity.get("configuration"), dict)
                    or not isinstance(identity.get("patient_counts_by_split"), dict)
                    or not isinstance(identity.get("image_counts_by_split"), dict)
                ):
                    raise KaggleWorkerError("REMOTE_BCQE_RECOVERY_IDENTITY_INVALID")
                found.append({
                    "kind": "REMOTE_BCQE_CAMPAIGN_STATE",
                    "path": remote_state.relative_to(state_root).as_posix(),
                    "sha256": _sha256(remote_state),
                    "identity_sha256": identity_sha256,
                    "run_id": identity["run_id"],
                    "experiment_id": identity["experiment_id"],
                })
    return found


def _normalize_worker_report(
    report_path: Path,
    outputs: list[Path],
    *,
    process_exit_code: int,
    timed_out: bool,
    state_root: Path | None = None,
) -> dict[str, Any]:
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KaggleWorkerError("WORKER_REPORT_INVALID_AFTER_EXECUTION") from exc
        if not isinstance(report, dict) or report.get("schema_version") != "1.0":
            raise KaggleWorkerError("WORKER_REPORT_SCHEMA_INVALID_AFTER_EXECUTION")
    else:
        report = {
            "schema_version": "1.0",
            "worker_status": "INTERRUPTED",
            "worker_reason": "WORKER_PROCESS_EXITED_WITHOUT_REPORT",
            "training_started": True,
        }

    checkpoints = _find_identity_bound_resume_checkpoints(outputs, state_root)
    report["execution_exit_code"] = int(process_exit_code)
    report["resumable_checkpoint_count"] = len(checkpoints)
    report["resumable_checkpoints"] = checkpoints

    current_status = report.get("worker_status")
    timed_out = timed_out or process_exit_code == 124
    retryable_failure = current_status == "FAILED_RETRYABLE"
    interrupted = timed_out or current_status == "INTERRUPTED"
    failed_process = process_exit_code != 0
    if interrupted or (failed_process and retryable_failure):
        if checkpoints:
            report["worker_status"] = "RECOVERABLE"
            report["worker_reason"] = "RETRYABLE_ATTEMPT_WITH_IDENTITY_BOUND_CHECKPOINT"
        else:
            report["worker_status"] = "BLOCKED"
            report["worker_reason"] = (
                "INTERRUPTED_WITHOUT_IDENTITY_BOUND_CHECKPOINT"
                if interrupted
                else "FAILED_WITHOUT_IDENTITY_BOUND_CHECKPOINT"
            )
    elif failed_process or current_status == "FAILED_RETRYABLE":
        report["worker_status"] = "BLOCKED"
        report["worker_reason"] = "FAILED_WITHOUT_VERIFIED_RESUME_STATE"
    elif current_status not in {"COMPLETED", "NO_WORK"}:
        report["worker_status"] = "BLOCKED"
        report["worker_reason"] = report.get("worker_reason") or "WORKER_DID_NOT_COMPLETE_CAMPAIGNS"

    return report


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise KaggleWorkerError("SQLITE_STATE_SOURCE_INVALID")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_db = sqlite3.connect(source)
    target_db = sqlite3.connect(destination)
    try:
        source_db.backup(target_db)
        target_db.commit()
    finally:
        target_db.close()
        source_db.close()


def _stage_outputs(
    outputs: list[Path],
    state_root: Path,
    provenance: str,
    report_path: Path,
) -> Path:
    for source_root in outputs:
        _reject_symlinks(source_root)
    _reject_symlinks(state_root)
    _reject_symlinks(report_path)
    if RESULT_ROOT.exists():
        _reject_symlinks(RESULT_ROOT)
        shutil.rmtree(RESULT_ROOT)
    RESULT_ROOT.mkdir(parents=True)
    for index, source_root in enumerate(outputs):
        if source_root.exists():
            target = RESULT_ROOT / "runs" / str(index)
            shutil.copytree(source_root, target, dirs_exist_ok=True)

    for name in (
        "campaign-ledger.sqlite3", "catalog.sqlite3",
        "audit-journal.sqlite3", "experiment-registry.sqlite3",
    ):
        source = state_root / name
        if source.is_file():
            target = RESULT_ROOT / "state" / name
            _snapshot_sqlite(source, target)

    for name in ("audit-output", "experiment-run"):
        source = state_root / name
        if source.is_dir():
            target = RESULT_ROOT / "state" / name
            shutil.copytree(source, target, dirs_exist_ok=True)

    shutil.copy2(report_path, RESULT_ROOT / "worker-report.json")
    (RESULT_ROOT / "code-provenance.txt").write_text(provenance + "\n", encoding="utf-8")

    files: list[dict[str, Any]] = []
    total = 0
    for file in RESULT_ROOT.rglob("*"):
        if file.is_symlink():
            raise KaggleWorkerError("SYMLINK_IN_RESULT_PACKAGE_REJECTED")
        if not file.is_file():
            continue
        if file.name == "result-package-manifest.json":
            continue
        size = file.stat().st_size
        total += size
        if total > MAX_RESULT_BYTES:
            raise KaggleWorkerError("RESULT_PACKAGE_EXCEEDS_KAGGLE_OUTPUT_BUDGET")
        files.append({
            "path": file.relative_to(RESULT_ROOT).as_posix(),
            "size_bytes": size,
            "sha256": _sha256(file),
        })

    manifest = {
        "schema_version": "1.0",
        "worker": "kaggle-batch",
        "code_provenance": provenance,
        "result_file_count": len(files),
        "result_size_bytes": total,
        "files": sorted(files, key=lambda item: item["path"]),
        "security_exclusions": [
            "No /kaggle/input source DICOM or metadata files copied.",
            "No remote acquisition cache copied.",
            "No identity key or Kaggle secret copied.",
        ],
        "import_policy": "VERIFY_HASHES_AND_RUN_IDENTITY_BEFORE_CANONICAL_REGISTRY_IMPORT",
    }
    (RESULT_ROOT / "result-package-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return RESULT_ROOT


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument(
        "--source-ref",
        default=os.environ.get("ONCOPRECISION_SOURCE_REF", DEFAULT_SOURCE_REF),
    )
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="cuda")
    parser.add_argument("--prior-result", type=Path)
    args = parser.parse_args()

    try:
        source_ref = _validate_source_ref(args.source_ref)
        provenance = _prepare_repository(source_ref)
        config_path = _discover_config(args.config)
        prior_result = args.prior_result or _discover_prior_result()
        prepared_config, outputs, state_root = _prepare_worker_config(config_path, prior_result)
        report_path = WORK_ROOT / "worker-report.json"
        worker_exit_code = 0
        timed_out = False
        try:
            _run([
                sys.executable, "-m", "oncoprecision.training.worker",
                "run", "--config", str(prepared_config),
                "--device", args.device, "--cycles", "1",
                "--report-json", str(report_path),
            ], cwd=PROJECT_ROOT, timeout=8 * 60 * 60 + 30 * 60)
        except subprocess.CalledProcessError as exc:
            worker_exit_code = int(exc.returncode or 2)
        except subprocess.TimeoutExpired:
            worker_exit_code = 124
            timed_out = True

        normalized_report = _normalize_worker_report(
            report_path,
            outputs,
            process_exit_code=worker_exit_code,
            timed_out=timed_out,
            state_root=state_root,
        )
        report_path.write_text(
            json.dumps(
                normalized_report,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ) + "\\n",
            encoding="utf-8",
        )
        (WORK_ROOT / "code-provenance.txt").write_text(provenance + "\\n", encoding="utf-8")
        _stage_outputs(outputs, state_root, provenance, report_path)
        print(json.dumps({
            "status": normalized_report["worker_status"],
            "worker_exit_code": worker_exit_code,
            "resumable_checkpoint_count": normalized_report["resumable_checkpoint_count"],
            "code_provenance": provenance,
            "result_directory": str(RESULT_ROOT),
            "next_action": (
                "VERIFY_AND_RESUME_ONLY_FROM_HASH_VALIDATED_PACKAGE"
                if normalized_report["worker_status"] == "RECOVERABLE"
                else "OPERATOR_REVIEW_REQUIRED"
                if normalized_report["worker_status"] == "BLOCKED"
                else "NO_NEW_CAMPAIGN"
                if normalized_report["worker_status"] == "NO_WORK"
                else "VERIFY_AND_IMPORT_COMPLETED_RESULT"
            ),
        }, indent=2))
        # A controlled BLOCKED/RECOVERABLE result must still exit normally so
        # Kaggle persists the output package. The next coordinator reads the
        # signed-by-hash worker report and decides whether continuation is allowed.
        return 0
    except Exception as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc)[:180] or type(exc).__name__,
            "training_started": False,
        }, indent=2))
        raise


if __name__ == "__main__":
    raise SystemExit(main())
