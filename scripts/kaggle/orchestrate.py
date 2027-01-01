"""Event-driven, serialized Kaggle scheduler for ARTOS.

The local coordinator owns scheduling and the canonical Experiment Registry.
Kaggle jobs are finite workers; only private, hash-verified continuation artifacts
are transferred. A new governance-dataset version is the event that starts new
research work after the current campaign queue reaches NO_WORK.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from typing import Any

from oncoprecision.experiments.worker_result_import import import_worker_result


MAX_PACKAGE_BYTES = 18 * 1024**3
DEFAULT_ACCELERATOR = "NvidiaTeslaT4"
DEFAULT_TIMEOUT_SECONDS = 8 * 60 * 60 + 30 * 60
ALLOWED_WORKER_STATUSES = {"COMPLETED", "RECOVERABLE", "NO_WORK", "BLOCKED"}


class OrchestratorError(RuntimeError):
    pass


def _run(command: list[str], *, cwd: Path | None = None, timeout: int = 1800) -> str:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            check=True,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise OrchestratorError("KAGGLE_CLI_NOT_INSTALLED_OR_NOT_ON_PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise OrchestratorError("KAGGLE_CLI_COMMAND_TIMEOUT") from exc
    except subprocess.CalledProcessError as exc:
        command_name = Path(command[1]).name if len(command) > 1 else "COMMAND"
        raise OrchestratorError(
            f"KAGGLE_CLI_FAILED:{command_name}:EXIT_{exc.returncode}"
        ) from exc
    return (result.stdout or "").strip()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _strict_json(path: Path, reason: str) -> dict[str, Any]:
    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        output: dict[str, Any] = {}
        for key, value in pairs:
            if key in output:
                raise OrchestratorError(reason)
            output[key] = value
        return output

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=object_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(OrchestratorError(reason)),
        )
    except OrchestratorError:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise OrchestratorError(reason) from exc
    if not isinstance(value, dict):
        raise OrchestratorError(reason)
    return value


def _verify_result_package(root: Path) -> tuple[dict[str, Any], str]:
    requested = root.expanduser().absolute()
    if requested.is_symlink() or any(parent.is_symlink() for parent in requested.parents):
        raise OrchestratorError("RESULT_PACKAGE_DIRECTORY_SYMLINK_REJECTED")
    root = requested.resolve(strict=True)
    if not root.is_dir():
        raise OrchestratorError("RESULT_PACKAGE_DIRECTORY_INVALID")
    manifest_path = root / "result-package-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise OrchestratorError("RESULT_PACKAGE_MANIFEST_MISSING")
    manifest = _strict_json(manifest_path, "RESULT_PACKAGE_MANIFEST_INVALID")
    if manifest.get("schema_version") != "1.0":
        raise OrchestratorError("RESULT_PACKAGE_SCHEMA_UNSUPPORTED")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise OrchestratorError("RESULT_PACKAGE_FILE_LIST_INVALID")

    declared: set[str] = set()
    total = 0
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"path", "size_bytes", "sha256"}:
            raise OrchestratorError("RESULT_PACKAGE_FILE_ENTRY_INVALID")
        name = item["path"]
        if (
            not isinstance(name, str)
            or not name
            or "\\" in name
            or "\\x00" in name
        ):
            raise OrchestratorError("RESULT_PACKAGE_PATH_INVALID")
        relative = PurePosixPath(name)
        if (
            relative.is_absolute()
            or not relative.parts
            or tuple(name.split("/")) != relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise OrchestratorError("RESULT_PACKAGE_PATH_TRAVERSAL_REJECTED")
        normalized = relative.as_posix()
        if normalized in declared:
            raise OrchestratorError("RESULT_PACKAGE_DUPLICATE_PATH")
        declared.add(normalized)

        candidate = root
        for part in relative.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise OrchestratorError("RESULT_PACKAGE_FILE_SYMLINK_REJECTED")
        file = candidate.resolve(strict=True)
        if not file.is_relative_to(root) or not file.is_file():
            raise OrchestratorError("RESULT_PACKAGE_FILE_INVALID")
        size = file.stat().st_size
        if isinstance(item["size_bytes"], bool) or size != item["size_bytes"]:
            raise OrchestratorError("RESULT_PACKAGE_FILE_SIZE_MISMATCH")
        digest = item["sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise OrchestratorError("RESULT_PACKAGE_FILE_HASH_INVALID")
        if _sha256(file) != digest:
            raise OrchestratorError("RESULT_PACKAGE_FILE_HASH_MISMATCH")
        total += size
        if total > MAX_PACKAGE_BYTES:
            raise OrchestratorError("RESULT_PACKAGE_EXCEEDS_KAGGLE_OUTPUT_BUDGET")

    actual: set[str] = set()
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise OrchestratorError("RESULT_PACKAGE_UNLISTED_SYMLINK_REJECTED")
        if candidate.is_file() and candidate != manifest_path:
            actual.add(candidate.relative_to(root).as_posix())
    if actual != declared:
        raise OrchestratorError("RESULT_PACKAGE_MANIFEST_FILE_SET_MISMATCH")
    if manifest.get("result_file_count") != len(entries):
        raise OrchestratorError("RESULT_PACKAGE_FILE_COUNT_MISMATCH")
    if manifest.get("result_size_bytes") != total:
        raise OrchestratorError("RESULT_PACKAGE_TOTAL_SIZE_MISMATCH")

    report_path = root / "worker-report.json"
    if report_path.is_symlink() or not report_path.is_file():
        raise OrchestratorError("WORKER_REPORT_MISSING")
    report = _strict_json(report_path, "WORKER_REPORT_INVALID")
    if report.get("schema_version") != "1.0":
        raise OrchestratorError("WORKER_REPORT_SCHEMA_UNSUPPORTED")
    status = report.get("worker_status")
    if status not in ALLOWED_WORKER_STATUSES:
        raise OrchestratorError("WORKER_REPORT_STATUS_INVALID")
    if status == "RECOVERABLE":
        checkpoints = report.get("resumable_checkpoints")
        count = report.get("resumable_checkpoint_count")
        if (
            not isinstance(checkpoints, list)
            or not checkpoints
            or isinstance(count, bool)
            or count != len(checkpoints)
        ):
            raise OrchestratorError("RECOVERABLE_REPORT_WITHOUT_VERIFIED_CHECKPOINTS")
    return manifest, _sha256(manifest_path)


def _read_worker_report(root: Path) -> dict[str, Any]:
    report_path = root / "worker-report.json"
    if report_path.is_symlink() or not report_path.is_file():
        raise OrchestratorError("WORKER_REPORT_MISSING")
    return _strict_json(report_path, "WORKER_REPORT_INVALID")


def _download_previous_output(kernel_id: str, destination: Path) -> Path:
    if destination.exists():
        if destination.is_symlink():
            raise OrchestratorError("OUTPUT_DOWNLOAD_DIRECTORY_SYMLINK_REJECTED")
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    _run(
        ["kaggle", "kernels", "output", kernel_id, "--path", str(destination)],
        timeout=3600,
    )
    candidates = list(destination.rglob("result-package-manifest.json"))
    if len(candidates) != 1:
        raise OrchestratorError("EXPECTED_EXACTLY_ONE_PREVIOUS_RESULT_PACKAGE")
    root = candidates[0].parent
    _verify_result_package(root)
    return root


def _create_state_dataset_version(
    *,
    result_root: Path,
    metadata_source: Path,
    state_dataset: str,
    stage_root: Path,
    kernel_id: str,
) -> tuple[Path, str]:
    metadata_path = metadata_source.expanduser().absolute()
    if metadata_path.is_symlink():
        raise OrchestratorError("KAGGLE_STATE_DATASET_METADATA_SYMLINK_REJECTED")
    metadata_path = metadata_path.resolve(strict=True)
    if metadata_path.name != "dataset-metadata.json" or not metadata_path.is_file():
        raise OrchestratorError("KAGGLE_STATE_DATASET_METADATA_REQUIRED")
    metadata = _strict_json(metadata_path, "KAGGLE_STATE_DATASET_METADATA_INVALID")
    if metadata.get("id") != state_dataset:
        raise OrchestratorError("KAGGLE_STATE_DATASET_METADATA_ID_MISMATCH")
    if metadata.get("is_private", True) is False or metadata.get("public") is True:
        raise OrchestratorError("KAGGLE_STATE_DATASET_MUST_REMAIN_PRIVATE")

    if stage_root.exists():
        if stage_root.is_symlink():
            raise OrchestratorError("KAGGLE_STATE_STAGE_SYMLINK_REJECTED")
        shutil.rmtree(stage_root)
    stage_root.mkdir(parents=True)
    shutil.copy2(metadata_path, stage_root / "dataset-metadata.json")

    archive_path = stage_root / "artos-prior-result.zip"
    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_STORED,
        allowZip64=True,
    ) as archive:
        for item in sorted(result_root.rglob("*")):
            if item.is_symlink():
                raise OrchestratorError("RESULT_PACKAGE_SYMLINK_REJECTED")
            if item.is_file():
                archive.write(item, item.relative_to(result_root).as_posix())
                if archive_path.stat().st_size > MAX_PACKAGE_BYTES:
                    raise OrchestratorError("STATE_DATASET_ARCHIVE_EXCEEDS_UPLOAD_BUDGET")

    state_digest = _sha256(archive_path)
    note = f"ARTOS continuation state from {kernel_id}; package sha256 {state_digest}"
    _run(
        [
            "kaggle", "datasets", "version",
            "--path", str(stage_root),
            "--message", note[:100],
            "--keep-tabular",
            "--dir-mode", "skip",
        ],
        timeout=7200,
    )
    return archive_path, state_digest


def _update_kernel_metadata(
    metadata_path: Path,
    *,
    kernel_id: str,
    governance_dataset: str,
    state_dataset: str,
) -> None:
    if metadata_path.is_symlink() or not metadata_path.is_file():
        raise OrchestratorError("KAGGLE_KERNEL_METADATA_MISSING_OR_SYMLINK")
    metadata = _strict_json(metadata_path, "KAGGLE_KERNEL_METADATA_INVALID")
    if metadata.get("id") != kernel_id:
        raise OrchestratorError("KAGGLE_KERNEL_METADATA_ID_MISMATCH")
    sources = metadata.get("dataset_sources", [])
    if not isinstance(sources, list):
        raise OrchestratorError("KAGGLE_KERNEL_DATASET_SOURCES_INVALID")
    metadata["dataset_sources"] = list(dict.fromkeys(
        [*sources, governance_dataset, state_dataset]
    ))
    metadata["is_private"] = True
    metadata["enable_gpu"] = True
    metadata["enable_internet"] = True
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".kernel-metadata.", suffix=".tmp", dir=metadata_path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(metadata, stream, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, metadata_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _kernel_status(kernel_id: str) -> str:
    output = _run(["kaggle", "kernels", "status", kernel_id], timeout=300).upper()
    if any(token in output for token in ("RUNNING", "QUEUED", "PENDING", "SUBMITTED", "STARTING")):
        return "RUNNING"
    if re.search(r"\b(COMPLETE|SUCCESS)\b", output):
        return "COMPLETE"
    if re.search(r"\b(ERROR|FAILED|CANCELLED|CANCELED)\b", output):
        return "FAILED"
    return "UNKNOWN"


def _dataset_version(dataset_id: str) -> int:
    output = _run(
        [
            "kaggle", "datasets", "status", dataset_id,
            "--format", "json(current_version_number)",
        ],
        timeout=300,
    )
    try:
        value: Any = json.loads(output)
    except ValueError as exc:
        raise OrchestratorError("KAGGLE_GOVERNANCE_DATASET_VERSION_INVALID") from exc
    if isinstance(value, dict):
        value = value.get("current_version_number", value.get("currentVersionNumber"))
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if isinstance(value, dict):
        value = next(iter(value.values()), None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise OrchestratorError("KAGGLE_GOVERNANCE_DATASET_VERSION_INVALID")
    return value


def _validate_worker_source_pin(source: Path) -> str:
    if source.is_symlink() or not source.is_file():
        raise OrchestratorError("LOCAL_KAGGLE_WORKER_SOURCE_MISSING")
    try:
        content = source.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise OrchestratorError("LOCAL_KAGGLE_WORKER_SOURCE_UNREADABLE") from exc
    declarations = [
        line for line in content.splitlines()
        if line.strip().startswith("DEFAULT_SOURCE_REF")
    ]
    if len(declarations) != 1:
        raise OrchestratorError("KAGGLE_WORKER_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT")
    key, separator, value = declarations[0].partition("=")
    if key.strip() != "DEFAULT_SOURCE_REF" or not separator:
        raise OrchestratorError("KAGGLE_WORKER_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT")
    reference = value.strip()
    if (
        len(reference) != 42
        or reference[0] not in {"'", '"'}
        or reference[-1] != reference[0]
    ):
        raise OrchestratorError("KAGGLE_WORKER_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT")
    commit_sha = reference[1:-1]
    if len(commit_sha) != 40 or any(character not in "0123456789abcdef" for character in commit_sha):
        raise OrchestratorError("KAGGLE_WORKER_SOURCE_REF_MUST_BE_PINNED_40_CHAR_COMMIT")
    return commit_sha


def _worker_source_path() -> Path:
    """Resolve the worker source next to this checked-out coordinator."""
    return Path(__file__).resolve().with_name("run_worker.py")


def _sync_kernel_worker_code(kernel_dir: Path, metadata_path: Path) -> Path:
    """Atomically copy the checked-out worker into the notebook's configured code_file."""
    root = kernel_dir.resolve(strict=True)
    if metadata_path.is_symlink() or any(parent.is_symlink() for parent in metadata_path.parents):
        raise OrchestratorError("KAGGLE_KERNEL_METADATA_SYMLINK_REJECTED")
    metadata = _strict_json(metadata_path, "KAGGLE_KERNEL_METADATA_INVALID")
    code_file = metadata.get("code_file")
    if not isinstance(code_file, str) or not code_file or "\\\\" in code_file or "\\x00" in code_file:
        raise OrchestratorError("KAGGLE_KERNEL_CODE_FILE_INVALID")
    relative = PurePosixPath(code_file)
    if (
        relative.is_absolute()
        or not relative.parts
        or tuple(code_file.split("/")) != relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise OrchestratorError("KAGGLE_KERNEL_CODE_FILE_PATH_INVALID")

    source = _worker_source_path()
    _validate_worker_source_pin(source)
    target = root.joinpath(*relative.parts)
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
        raise OrchestratorError("KAGGLE_KERNEL_CODE_TARGET_SYMLINK_REJECTED")
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved_target = target.resolve(strict=False)
    if not resolved_target.is_relative_to(root):
        raise OrchestratorError("KAGGLE_KERNEL_CODE_TARGET_ESCAPES_DIRECTORY")

    source_bytes = source.read_bytes()
    if target.is_file() and target.read_bytes() == source_bytes:
        return target

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".syncing", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(source_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


def _kernel_code_fingerprint(kernel_dir: Path, metadata_path: Path) -> str:
    code_path = _sync_kernel_worker_code(kernel_dir, metadata_path)
    metadata = _strict_json(metadata_path, "KAGGLE_KERNEL_METADATA_INVALID")
    code_file = metadata.get("code_file")
    if not isinstance(code_file, str) or not code_file:
        raise OrchestratorError("KAGGLE_KERNEL_CODE_FILE_INVALID")
    relative = PurePosixPath(code_file)
    if (
        relative.is_absolute()
        or not relative.parts
        or tuple(code_file.split("/")) != relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise OrchestratorError("KAGGLE_KERNEL_CODE_FILE_PATH_INVALID")
    files = (metadata_path, code_path)
    digest = hashlib.sha256()
    for path in files:
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            raise OrchestratorError("KAGGLE_KERNEL_SOURCE_SYMLINK_REJECTED")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(kernel_dir) or not resolved.is_file():
            raise OrchestratorError("KAGGLE_KERNEL_SOURCE_FILE_INVALID")
        name = resolved.relative_to(kernel_dir).as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        size = resolved.stat().st_size
        digest.update(size.to_bytes(8, "big"))
        with resolved.open("rb") as stream:
            for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _load_local_state(path: Path, *, kernel_id: str, governance_dataset: str) -> dict[str, Any]:
    if path.is_symlink():
        raise OrchestratorError("ORCHESTRATOR_STATE_SYMLINK_REJECTED")
    if not path.exists():
        return {}
    state = _strict_json(path, "ORCHESTRATOR_STATE_INVALID")
    if state.get("kernel_id") != kernel_id or state.get("governance_dataset") != governance_dataset:
        raise OrchestratorError("ORCHESTRATOR_STATE_IDENTITY_MISMATCH")
    return state


def _research_event_state(
    local_state: dict[str, Any],
    *,
    governance_version: int,
    kernel_code_sha256: str,
) -> dict[str, bool]:
    previous_version = local_state.get("governance_dataset_version")
    if previous_version is not None:
        if (
            isinstance(previous_version, bool)
            or not isinstance(previous_version, int)
            or previous_version < 1
        ):
            raise OrchestratorError("ORCHESTRATOR_GOVERNANCE_VERSION_STATE_INVALID")
        if governance_version < previous_version:
            raise OrchestratorError("ORCHESTRATOR_GOVERNANCE_DATASET_VERSION_ROLLBACK")
    new_dataset_version = (
        isinstance(previous_version, int)
        and governance_version > previous_version
    )
    previous_code_sha256 = local_state.get("kernel_code_sha256")
    new_worker_code = (
        isinstance(previous_code_sha256, str)
        and previous_code_sha256 != kernel_code_sha256
    )
    return {
        "new_dataset_version": new_dataset_version,
        "new_worker_code": new_worker_code,
        "new_research_event": new_dataset_version or new_worker_code,
    }


def _write_local_state(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _terminal_worker_noop(
    local_state: dict[str, Any],
    *,
    new_research_event: bool,
    force_new_cycle: bool,
    import_requested: bool,
) -> bool:
    previous_status = local_state.get("last_worker_status")
    previous_manifest = local_state.get("last_result_manifest_sha256")
    terminal_statuses = {"NO_WORK", "BLOCKED", "COMPLETED"}
    return (
        previous_status in terminal_statuses
        and isinstance(previous_manifest, str)
        and bool(previous_manifest)
        and not new_research_event
        and not force_new_cycle
        and not import_requested
    )


def _recovery_retry_is_due(
    local_state: dict[str, Any],
    *,
    now_epoch: int | None = None,
) -> bool:
    if local_state.get("last_worker_status") != "RECOVERABLE_STAGED":
        return True
    retry_after = local_state.get("retry_not_before_epoch")
    if isinstance(retry_after, bool) or not isinstance(retry_after, int):
        raise OrchestratorError("RECOVERY_RETRY_DEADLINE_INVALID")
    return int(time.time()) if now_epoch is None else now_epoch >= retry_after


def _record_result_state(
    path: Path,
    *,
    kernel_id: str,
    governance_dataset: str,
    governance_version: int,
    manifest_sha256: str | None,
    worker_status: str,
    kernel_code_sha256: str | None = None,
    state_archive_sha256: str | None = None,
    retry_not_before_epoch: int | None = None,
) -> None:
    _write_local_state(
        path,
        {
            "schema_version": "1.0",
            "kernel_id": kernel_id,
            "governance_dataset": governance_dataset,
            "governance_dataset_version": governance_version,
            "last_result_manifest_sha256": manifest_sha256,
            "last_worker_status": worker_status,
            "kernel_code_sha256": kernel_code_sha256,
            "state_archive_sha256": state_archive_sha256,
            "retry_not_before_epoch": retry_not_before_epoch,
            "updated_utc_epoch": int(time.time()),
        },
    )


def _acquire_lock(lock_path: Path) -> str:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    token = f"{os.getpid()}:{time.time_ns()}"
    for attempt in range(2):
        try:
            descriptor = os.open(
                str(lock_path),
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError as exc:
            if attempt == 1:
                raise OrchestratorError("ARTOS_KAGGLE_ORCHESTRATOR_ALREADY_RUNNING") from exc
            try:
                existing = _strict_json(lock_path, "ORCHESTRATOR_LOCK_INVALID")
                pid = existing.get("pid")
                if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
                    raise OrchestratorError("ORCHESTRATOR_LOCK_INVALID")
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    lock_path.unlink(missing_ok=True)
                    continue
                except PermissionError:
                    raise OrchestratorError("ARTOS_KAGGLE_ORCHESTRATOR_ALREADY_RUNNING") from None
                raise OrchestratorError("ARTOS_KAGGLE_ORCHESTRATOR_ALREADY_RUNNING")
            except FileNotFoundError:
                continue
        else:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump({"pid": os.getpid(), "token": token, "created_epoch": time.time()}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            return token
    raise OrchestratorError("ARTOS_KAGGLE_ORCHESTRATOR_LOCK_ACQUISITION_FAILED")


def _release_lock(lock_path: Path, token: str) -> None:
    try:
        state = _strict_json(lock_path, "ORCHESTRATOR_LOCK_INVALID")
        if state.get("token") == token:
            lock_path.unlink(missing_ok=True)
    except (FileNotFoundError, OrchestratorError):
        return


def _submit_kernel(
    *,
    kernel_dir: Path,
    timeout_seconds: int,
    accelerator: str,
) -> str:
    return _run(
        [
            "kaggle", "kernels", "push",
            "--path", str(kernel_dir),
            "--timeout", str(timeout_seconds),
            "--accelerator", accelerator,
        ],
        cwd=kernel_dir,
        timeout=900,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Event-driven Kaggle ARTOS coordinator. A new governance dataset version or kernel code bundle starts new work after NO_WORK."
    )
    parser.add_argument("--kernel-id", required=True, help="owner/kernel-slug")
    parser.add_argument("--governance-dataset", required=True, help="owner/private-governance-dataset")
    parser.add_argument("--state-dataset", required=True, help="owner/private-artos-state-dataset")
    parser.add_argument("--kernel-directory", type=Path, required=True)
    parser.add_argument("--state-dataset-metadata", type=Path, required=True)
    parser.add_argument("--work-directory", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--accelerator", default=DEFAULT_ACCELERATOR)
    parser.add_argument("--import-experiment-id")
    parser.add_argument("--canonical-registry", type=Path)
    parser.add_argument("--canonical-run-root", type=Path)
    parser.add_argument("--trust-store", type=Path)
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--force-new-cycle", action="store_true", help="Re-run a NO_WORK/BLOCKED/FAILED kernel after the inputs or code have been reviewed and updated.")
    parser.add_argument("--no-submit", action="store_true")
    args = parser.parse_args(argv)

    kernel_dir = args.kernel_directory.expanduser().absolute()
    if kernel_dir.is_symlink() or not kernel_dir.is_dir():
        raise OrchestratorError("KAGGLE_KERNEL_DIRECTORY_INVALID")
    kernel_dir = kernel_dir.resolve(strict=True)
    metadata_path = kernel_dir / "kernel-metadata.json"
    work_dir = args.work_directory.expanduser().absolute()
    if work_dir.is_symlink():
        raise OrchestratorError("ORCHESTRATOR_WORK_DIRECTORY_SYMLINK_REJECTED")
    lock_path = work_dir / ".orchestrator.lock"
    lock_token = _acquire_lock(lock_path)

    try:
        if args.timeout_seconds < 60 or args.timeout_seconds > 8 * 60 * 60 + 45 * 60:
            raise OrchestratorError("KAGGLE_TIMEOUT_MUST_BE_BETWEEN_60_AND_31500_SECONDS")
        governance_version = _dataset_version(args.governance_dataset)
        local_state_path = work_dir / "orchestrator-state.json"
        local_state = _load_local_state(
            local_state_path,
            kernel_id=args.kernel_id,
            governance_dataset=args.governance_dataset,
        )
        current_kernel_code_sha256 = _kernel_code_fingerprint(
            kernel_dir, metadata_path
        )
        events = _research_event_state(
            local_state,
            governance_version=governance_version,
            kernel_code_sha256=current_kernel_code_sha256,
        )
        new_research_event = events["new_research_event"]

        if args.bootstrap:
            if args.force_new_cycle or args.no_submit or args.import_experiment_id is not None:
                raise OrchestratorError("BOOTSTRAP_OPTIONS_COMBINATION_INVALID")
            metadata = _strict_json(metadata_path, "KAGGLE_KERNEL_METADATA_INVALID")
            if metadata.get("id") != args.kernel_id:
                raise OrchestratorError("KAGGLE_KERNEL_METADATA_ID_MISMATCH")
            _update_kernel_metadata(
                metadata_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                state_dataset=args.state_dataset,
            )
            output = _submit_kernel(
                kernel_dir=kernel_dir,
                timeout_seconds=args.timeout_seconds,
                accelerator=args.accelerator,
            )
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=None,
                worker_status="BOOTSTRAP_SUBMITTED",
            )
            print(json.dumps({
                "status": "BOOTSTRAP_SUBMITTED",
                "kernel_id": args.kernel_id,
                "governance_dataset_version": governance_version,
                "cli_output": output[-1000:],
            }, indent=2))
            return 0

        try:
            kernel_status = _kernel_status(args.kernel_id)
        except OrchestratorError:
            raise OrchestratorError("KAGGLE_KERNEL_STATUS_UNAVAILABLE") from None

        if kernel_status == "RUNNING":
            print(json.dumps({
                "status": "KERNEL_ALREADY_ACTIVE",
                "kernel_id": args.kernel_id,
                "next_action": "NO_OVERLAPPING_SUBMISSION",
            }, indent=2))
            return 0

        if (
            kernel_status == "COMPLETE"
            and local_state.get("last_worker_status") == "RECOVERABLE_STAGED"
            and not _recovery_retry_is_due(local_state)
        ):
            print(json.dumps({
                "status": "RECOVERY_WAITING_FOR_LEASE_EXPIRY",
                "kernel_id": args.kernel_id,
                "retry_not_before_epoch": local_state.get("retry_not_before_epoch"),
                "next_action": "KEEP_THE_LOCAL_TIMER_ENABLED; DO_NOT_FORCE_AN_ACTIVE_LEASE",
            }, indent=2))
            return 0

        if kernel_status == "FAILED":
            if (
                local_state.get("last_worker_status") == "FAILED_REQUIRES_REVIEW"
                and not (args.force_new_cycle or new_research_event)
            ):
                print(json.dumps({
                    "status": "FAILED_REQUIRES_REVIEW",
                    "next_action": "FIX_THE_BLOCKER_OR_PUBLISH_A_NEW_GOVERNANCE_DATASET_VERSION",
                }, indent=2))
                return 0
            if not (args.force_new_cycle or new_research_event):
                _record_result_state(
                    local_state_path,
                    kernel_id=args.kernel_id,
                    governance_dataset=args.governance_dataset,
                    governance_version=governance_version,
                    kernel_code_sha256=current_kernel_code_sha256,
                    manifest_sha256=local_state.get("last_result_manifest_sha256"),
                    worker_status="FAILED_REQUIRES_REVIEW",
                )
                print(json.dumps({
                    "status": "FAILED_REQUIRES_REVIEW",
                    "next_action": "FIX_THE_BLOCKER_OR_PUBLISH_A_NEW_GOVERNANCE_DATASET_VERSION",
                }, indent=2))
                return 0
            if args.import_experiment_id is not None:
                raise OrchestratorError("FAILED_KERNEL_OUTPUT_CANNOT_BE_IMPORTED")
            if args.no_submit:
                raise OrchestratorError("FAILED_KERNEL_CANNOT_USE_NO_SUBMIT")
            _update_kernel_metadata(
                metadata_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                state_dataset=args.state_dataset,
            )
            output = _submit_kernel(
                kernel_dir=kernel_dir,
                timeout_seconds=args.timeout_seconds,
                accelerator=args.accelerator,
            )
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=local_state.get("last_result_manifest_sha256"),
                worker_status="RETRY_SUBMITTED",
                state_archive_sha256=local_state.get("state_archive_sha256"),
            )
            print(json.dumps({
                "status": "RETRY_SUBMITTED_FROM_LAST_VERIFIED_STATE",
                "kernel_id": args.kernel_id,
                "governance_dataset_version": governance_version,
                "cli_output": output[-1000:],
            }, indent=2))
            return 0

        if kernel_status != "COMPLETE":
            raise OrchestratorError(f"KAGGLE_KERNEL_STATUS_NOT_TERMINAL:{kernel_status}")

        previous_worker_status = local_state.get("last_worker_status")
        previous_manifest = local_state.get("last_result_manifest_sha256")
        if _terminal_worker_noop(
            local_state,
            new_research_event=new_research_event,
            force_new_cycle=args.force_new_cycle,
            import_requested=args.import_experiment_id is not None,
        ):
            print(json.dumps({
                "status": "NO_NEW_GOVERNED_INPUT",
                "kernel_id": args.kernel_id,
                "governance_dataset_version": governance_version,
                "last_worker_status": previous_worker_status,
                "last_result_manifest_sha256": previous_manifest,
                "next_action": (
                    "PUBLISH_A_NEW_GOVERNANCE_DATASET_VERSION_OR_WORKER_CODE_CHANGE"
                    if previous_worker_status == "COMPLETED"
                    else "PUBLISH_A_NEW_GOVERNANCE_DATASET_VERSION_OR_EXPLICITLY_FORCE_AFTER_REVIEW"
                ),
            }, indent=2))
            return 0

        import_values = (
            args.import_experiment_id,
            args.canonical_registry,
            args.canonical_run_root,
        )
        if any(value is not None for value in import_values) and not all(
            value is not None for value in import_values
        ):
            raise OrchestratorError(
                "IMPORT_REQUIRES_EXPERIMENT_ID_CANONICAL_REGISTRY_AND_CANONICAL_RUN_ROOT"
            )

        output_root = work_dir / "previous-output"
        result_root = _download_previous_output(args.kernel_id, output_root)
        manifest, manifest_digest = _verify_result_package(result_root)
        worker_report = _read_worker_report(result_root)
        worker_status = worker_report["worker_status"]

        if worker_status in {"NO_WORK", "BLOCKED"}:
            _, state_digest = _create_state_dataset_version(
                result_root=result_root,
                metadata_source=args.state_dataset_metadata,
                state_dataset=args.state_dataset,
                stage_root=work_dir / "state-dataset-version",
                kernel_id=args.kernel_id,
            )
            if new_research_event or args.force_new_cycle:
                _update_kernel_metadata(
                    metadata_path,
                    kernel_id=args.kernel_id,
                    governance_dataset=args.governance_dataset,
                    state_dataset=args.state_dataset,
                )
                output = _submit_kernel(
                    kernel_dir=kernel_dir,
                    timeout_seconds=args.timeout_seconds,
                    accelerator=args.accelerator,
                )
                _record_result_state(
                    local_state_path,
                    kernel_id=args.kernel_id,
                    governance_dataset=args.governance_dataset,
                    governance_version=governance_version,
                    kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                    manifest_sha256=manifest_digest,
                    worker_status="NEW_INPUT_CYCLE_SUBMITTED",
                    state_archive_sha256=state_digest,
                )
                print(json.dumps({
                    "status": "NEW_INPUT_CYCLE_SUBMITTED",
                    "kernel_id": args.kernel_id,
                    "governance_dataset_version": governance_version,
                    "previous_result_manifest_sha256": manifest_digest,
                    "cli_output": output[-1000:],
                }, indent=2))
                return 0
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=manifest_digest,
                worker_status=worker_status,
                state_archive_sha256=state_digest,
            )
            print(json.dumps({
                "status": "WORKER_BLOCKED" if worker_status == "BLOCKED" else "NO_WORK",
                "kernel_id": args.kernel_id,
                "governance_dataset_version": governance_version,
                "worker_reason": worker_report.get("worker_reason"),
                "next_action": (
                    "OPERATOR_REVIEW_REQUIRED"
                    if worker_status == "BLOCKED"
                    else "WAIT_FOR_A_NEW_GOVERNED_DATASET_VERSION"
                ),
            }, indent=2))
            return 0

        if worker_status not in {"COMPLETED", "RECOVERABLE"}:
            raise OrchestratorError("WORKER_STATUS_NOT_CONTINUABLE")

        import_receipt = None
        if worker_status == "COMPLETED" and args.import_experiment_id is not None:
            import_receipt = import_worker_result(
                package_root=result_root,
                experiment_id=args.import_experiment_id,
                registry_path=args.canonical_registry,
                canonical_run_root=args.canonical_run_root,
                trust_store_path=args.trust_store,
            )

        if worker_status == "RECOVERABLE" and args.import_experiment_id is not None:
            import_receipt = {"status": "DEFERRED_UNTIL_COMPLETED_RUN"}

        _, state_digest = _create_state_dataset_version(
            result_root=result_root,
            metadata_source=args.state_dataset_metadata,
            state_dataset=args.state_dataset,
            stage_root=work_dir / "state-dataset-version",
            kernel_id=args.kernel_id,
        )
        _update_kernel_metadata(
            metadata_path,
            kernel_id=args.kernel_id,
            governance_dataset=args.governance_dataset,
            state_dataset=args.state_dataset,
        )

        if worker_status == "RECOVERABLE":
            if (
                local_state.get("last_worker_status") == "RECOVERABLE_STAGED"
                and not args.no_submit
            ):
                output = _submit_kernel(
                    kernel_dir=kernel_dir,
                    timeout_seconds=args.timeout_seconds,
                    accelerator=args.accelerator,
                )
                _record_result_state(
                    local_state_path,
                    kernel_id=args.kernel_id,
                    governance_dataset=args.governance_dataset,
                    governance_version=governance_version,
                    kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                    manifest_sha256=manifest_digest,
                    worker_status="RECOVERY_SUBMITTED",
                    state_archive_sha256=state_digest,
                )
                print(json.dumps({
                    "status": "RECOVERY_SUBMITTED_AFTER_LEASE_EXPIRY",
                    "kernel_id": args.kernel_id,
                    "previous_result_manifest_sha256": manifest_digest,
                    "cli_output": output[-1000:],
                }, indent=2))
                return 0

            retry_not_before = int(time.time()) + 20 * 60
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=manifest_digest,
                worker_status="RECOVERABLE_STAGED",
                state_archive_sha256=state_digest,
                retry_not_before_epoch=retry_not_before,
            )
            print(json.dumps({
                "status": "RECOVERABLE_STATE_STAGED",
                "kernel_id": args.kernel_id,
                "retry_not_before_epoch": retry_not_before,
                "next_action": "WAIT_FOR_LEASE_EXPIRY_BEFORE_SUBMITTING_RECOVERY",
            }, indent=2))
            return 0

        if args.no_submit:
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=manifest_digest,
                worker_status=worker_status,
                state_archive_sha256=state_digest,
            )
            print(json.dumps({
                "status": "PRIOR_RESULT_VERIFIED_AND_PUBLISHED",
                "kernel_id": args.kernel_id,
                "result_manifest_sha256": manifest_digest,
                "result_files": int(manifest["result_file_count"]),
                "worker_status": worker_status,
                "canonical_import": import_receipt,
            }, indent=2))
            return 0

        if worker_status == "COMPLETED" and not new_research_event and not args.force_new_cycle:
            _record_result_state(
                local_state_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                governance_version=governance_version,
                kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
                manifest_sha256=manifest_digest,
                worker_status="COMPLETED",
                state_archive_sha256=state_digest,
            )
            print(json.dumps({
                "status": "COMPLETED_NO_FOLLOWUP_EVENT",
                "kernel_id": args.kernel_id,
                "previous_result_manifest_sha256": manifest_digest,
                "canonical_import": import_receipt,
                "next_action": "WAIT_FOR_A_NEW_GOVERNANCE_VERSION_OR_WORKER_CODE_FINGERPRINT",
            }, indent=2))
            return 0

        output = _submit_kernel(
            kernel_dir=kernel_dir,
            timeout_seconds=args.timeout_seconds,
            accelerator=args.accelerator,
        )
        _record_result_state(
            local_state_path,
            kernel_id=args.kernel_id,
            governance_dataset=args.governance_dataset,
            governance_version=governance_version,
            kernel_code_sha256=_kernel_code_fingerprint(kernel_dir, metadata_path),
            manifest_sha256=manifest_digest,
            worker_status=worker_status,
            state_archive_sha256=state_digest,
        )
        print(json.dumps({
            "status": "NEXT_CYCLE_SUBMITTED",
            "kernel_id": args.kernel_id,
            "governance_dataset_version": governance_version,
            "previous_result_manifest_sha256": manifest_digest,
            "worker_status": worker_status,
            "canonical_import": import_receipt,
            "cli_output": output[-1000:],
        }, indent=2))
        return 0
    except (OrchestratorError, OSError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc)[:240] or type(exc).__name__,
            "new_worker_submitted": False,
        }, indent=2))
        return 2
    finally:
        _release_lock(lock_path, lock_token)


if __name__ == "__main__":
    raise SystemExit(main())
