"""External Kaggle scheduler for serialized ARTOS batch workers.

Run this script on the operator's local Windows/Linux coordinator using the Kaggle
CLI credentials. It never uploads source data: it only verifies the previous private
worker output, publishes that continuation state as a private Kaggle dataset version,
and starts one finite worker job. Repeated OS scheduling provides continuity.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import zipfile
from typing import Any

from oncoprecision.experiments.worker_result_import import (
    import_worker_result,
)


MAX_PACKAGE_BYTES = 18 * 1024**3
ACTIVE_STATUSES = ("RUNNING", "QUEUED", "PENDING", "SUBMITTED", "STARTING")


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
        detail = (exc.stderr or exc.stdout or "")[-2000:]
        raise OrchestratorError(
            f"KAGGLE_CLI_FAILED:{Path(command[1]).name if len(command)>1 else 'COMMAND'}:{detail}"
        ) from exc
    return (result.stdout or "").strip()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_result_package(root: Path) -> tuple[dict[str, Any], str]:
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir() or root.is_symlink():
        raise OrchestratorError("RESULT_PACKAGE_DIRECTORY_INVALID")
    manifest_path = root / "result-package-manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise OrchestratorError("RESULT_PACKAGE_MANIFEST_MISSING")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OrchestratorError("RESULT_PACKAGE_MANIFEST_INVALID") from exc
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise OrchestratorError("RESULT_PACKAGE_FILE_LIST_INVALID")

    declared: set[str] = set()
    total = 0
    for item in entries:
        relative = Path(str(item.get("path", "")))
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise OrchestratorError("RESULT_PACKAGE_PATH_TRAVERSAL_REJECTED")
        if relative.as_posix() in declared:
            raise OrchestratorError("RESULT_PACKAGE_DUPLICATE_PATH")
        declared.add(relative.as_posix())
        candidate = root / relative
        if candidate.is_symlink():
            raise OrchestratorError("RESULT_PACKAGE_SYMLINK_REJECTED")
        file = candidate.resolve(strict=True)
        if not file.is_relative_to(root) or not file.is_file():
            raise OrchestratorError("RESULT_PACKAGE_FILE_INVALID")
        size = file.stat().st_size
        if size != int(item.get("size_bytes", -1)):
            raise OrchestratorError("RESULT_PACKAGE_FILE_SIZE_MISMATCH")
        if _sha256(file) != item.get("sha256"):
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

    report_path = root / "worker-report.json"
    if not report_path.is_file():
        raise OrchestratorError("WORKER_REPORT_MISSING")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("schema_version") != "1.0":
        raise OrchestratorError("WORKER_REPORT_SCHEMA_UNSUPPORTED")
    return manifest, hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()


def _download_previous_output(kernel_id: str, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    _run(["kaggle", "kernels", "output", kernel_id, "--path", str(destination)], timeout=3600)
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
    metadata_source = metadata_source.expanduser().resolve(strict=True)
    if metadata_source.name != "dataset-metadata.json" or not metadata_source.is_file():
        raise OrchestratorError("KAGGLE_STATE_DATASET_METADATA_REQUIRED")
    metadata = json.loads(metadata_source.read_text(encoding="utf-8"))
    if metadata.get("id") != state_dataset:
        raise OrchestratorError("KAGGLE_STATE_DATASET_METADATA_ID_MISMATCH")
    if metadata.get("is_private", True) is False or metadata.get("public") is True:
        raise OrchestratorError("KAGGLE_STATE_DATASET_MUST_REMAIN_PRIVATE")

    if stage_root.exists():
        shutil.rmtree(stage_root)
    stage_root.mkdir(parents=True)
    shutil.copy2(metadata_source, stage_root / "dataset-metadata.json")

    archive_path = stage_root / "artos-prior-result.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for item in sorted(result_root.rglob("*")):
            if item.is_symlink():
                raise OrchestratorError("RESULT_PACKAGE_SYMLINK_REJECTED")
            if item.is_file():
                archive.write(item, item.relative_to(result_root).as_posix())
                if archive_path.stat().st_size > MAX_PACKAGE_BYTES:
                    raise OrchestratorError("STATE_DATASET_ARCHIVE_EXCEEDS_UPLOAD_BUDGET")

    state_digest = _sha256(archive_path)
    note = f"ARTOS continuation state from {kernel_id}; package sha256 {state_digest}"
    _run([
        "kaggle", "datasets", "version",
        "--path", str(stage_root),
        "--message", note[:100],
        "--keep-tabular",
        "--dir-mode", "skip",
    ], timeout=7200)
    return archive_path, state_digest


def _update_kernel_metadata(
    metadata_path: Path,
    *,
    kernel_id: str,
    governance_dataset: str,
    state_dataset: str,
) -> None:
    if not metadata_path.is_file():
        raise OrchestratorError("KAGGLE_KERNEL_METADATA_MISSING")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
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
    metadata_path.write_text(
        json.dumps(metadata, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _kernel_status(kernel_id: str) -> str:
    output = _run(["kaggle", "kernels", "status", kernel_id], timeout=300).upper()
    if any(token in output for token in ACTIVE_STATUSES):
        return "RUNNING"
    if "COMPLETE" in output or "SUCCESS" in output:
        return "COMPLETE"
    if any(token in output for token in ("ERROR", "FAILED", "CANCELLED", "CANCELED")):
        return "FAILED"
    return "UNKNOWN"


def _kernel_active(kernel_id: str) -> bool:
    return _kernel_status(kernel_id) == "RUNNING"


def _acquire_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise OrchestratorError("ARTOS_KAGGLE_ORCHESTRATOR_ALREADY_RUNNING") from exc
    os.write(descriptor, f"pid={os.getpid()} utc={int(time.time())}\n".encode("ascii"))
    os.close(descriptor)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify previous Kaggle ARTOS output, publish private state, and start one finite worker cycle."
    )
    parser.add_argument("--kernel-id", required=True, help="owner/kernel-slug")
    parser.add_argument("--governance-dataset", required=True, help="owner/private-governance-dataset")
    parser.add_argument("--state-dataset", required=True, help="owner/private-artos-state-dataset")
    parser.add_argument("--kernel-directory", type=Path, required=True)
    parser.add_argument("--state-dataset-metadata", type=Path, required=True)
    parser.add_argument("--work-directory", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=43200)
    parser.add_argument("--accelerator", default="NvidiaTeslaT4")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="cuda")
    parser.add_argument("--import-experiment-id")
    parser.add_argument("--canonical-registry", type=Path)
    parser.add_argument("--canonical-run-root", type=Path)
    parser.add_argument("--trust-store", type=Path)
    parser.add_argument("--bootstrap", action="store_true", help="Submit the first job without a previous output package.")
    parser.add_argument("--no-submit", action="store_true", help="Verify and publish prior state without starting the next job.")
    args = parser.parse_args(argv)

    kernel_dir = args.kernel_directory.expanduser().resolve(strict=True)
    metadata_path = kernel_dir / "kernel-metadata.json"
    work_dir = args.work_directory.expanduser().absolute()
    lock_path = work_dir / ".orchestrator.lock"
    _acquire_lock(lock_path)

    try:
        if args.timeout_seconds < 60 or args.timeout_seconds > 43200:
            raise OrchestratorError("KAGGLE_TIMEOUT_MUST_BE_BETWEEN_60_AND_43200_SECONDS")

        try:
            kernel_status = _kernel_status(args.kernel_id)
        except OrchestratorError:
            if not args.bootstrap:
                raise
            kernel_status = "UNKNOWN"
        if kernel_status == "RUNNING":
            print(json.dumps({
                "status": "KERNEL_ALREADY_ACTIVE",
                "kernel_id": args.kernel_id,
                "next_action": "NO_OVERLAPPING_SUBMISSION",
            }, indent=2))
            return 0
        if args.bootstrap and kernel_status in {"COMPLETE", "FAILED"}:
            raise OrchestratorError("BOOTSTRAP_KERNEL_ALREADY_HAS_TERMINAL_RUN; inspect status and use normal continuation")
        if not args.bootstrap and kernel_status != "COMPLETE":
            raise OrchestratorError(
                f"PREVIOUS_KAGGLE_RUN_NOT_SUCCESSFUL:{kernel_status}; stale output will not be reused"
            )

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

        if args.bootstrap:
            if args.import_experiment_id is not None:
                raise OrchestratorError("BOOTSTRAP_CANNOT_IMPORT_A_PRIOR_RESULT")
            _update_kernel_metadata(
                metadata_path,
                kernel_id=args.kernel_id,
                governance_dataset=args.governance_dataset,
                state_dataset=args.state_dataset,
            )
            if args.no_submit:
                raise OrchestratorError("BOOTSTRAP_CANNOT_USE_NO_SUBMIT")
            output = _run([
                "kaggle", "kernels", "push",
                "--path", str(kernel_dir),
                "--timeout", str(args.timeout_seconds),
                "--accelerator", args.accelerator,
            ], cwd=kernel_dir, timeout=900)
            print(json.dumps({
                "status": "BOOTSTRAP_SUBMITTED",
                "kernel_id": args.kernel_id,
                "cli_output": output[-1000:],
            }, indent=2))
            return 0

        output_root = work_dir / "previous-output"
        if output_root.exists():
            shutil.rmtree(output_root)
        result_root = _download_previous_output(args.kernel_id, output_root)
        manifest, manifest_digest = _verify_result_package(result_root)
        import_receipt = None
        if args.import_experiment_id is not None:
            import_receipt = import_worker_result(
                package_root=result_root,
                experiment_id=args.import_experiment_id,
                registry_path=args.canonical_registry,
                canonical_run_root=args.canonical_run_root,
                trust_store_path=args.trust_store,
            )

        _create_state_dataset_version(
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

        if args.no_submit:
            print(json.dumps({
                "status": "PRIOR_RESULT_VERIFIED_AND_PUBLISHED",
                "kernel_id": args.kernel_id,
                "result_manifest_sha256": manifest_digest,
                "result_files": int(manifest["result_file_count"]),
                "canonical_import": import_receipt,
                "next_action": "RUN_BOOTSTRAP_OR_SCHEDULE_NEXT_FINITE_CYCLE",
            }, indent=2))
            return 0

        output = _run([
            "kaggle", "kernels", "push",
            "--path", str(kernel_dir),
            "--timeout", str(args.timeout_seconds),
            "--accelerator", args.accelerator,
        ], cwd=kernel_dir, timeout=900)
        print(json.dumps({
            "status": "NEXT_CYCLE_SUBMITTED",
            "kernel_id": args.kernel_id,
            "previous_result_manifest_sha256": manifest_digest,
            "canonical_import": import_receipt,
            "cli_output": output[-1000:],
            "next_action": "SCHEDULE_THIS_COORDINATOR_AGAIN_AFTER_THE_FINITE_KAGGLE_RUN",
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
        lock_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
