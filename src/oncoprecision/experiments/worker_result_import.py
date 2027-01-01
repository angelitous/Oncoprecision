"""Verify a remote worker result package and append its evidence to the local canonical registry.

Never imports or replaces a remote SQLite database. The local ExperimentRegistry
remains the sole authority and records results with its existing transaction.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Any

from oncoprecision.experiments.registry import (
    ExperimentRegistry,
    ExperimentRegistryError,
)


class WorkerResultImportError(ValueError):
    """Raised when a staged worker result cannot be safely reconciled."""


def _strict_json(path: Path, code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise WorkerResultImportError(code)
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                WorkerResultImportError(code)
            ),
        )
    except WorkerResultImportError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkerResultImportError(code) from exc
    if not isinstance(value, dict):
        raise WorkerResultImportError(code)
    return value


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value: Any) -> PurePosixPath:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or "\x00" in value
    ):
        raise WorkerResultImportError("WORKER_RESULT_PATH_INVALID")
    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or tuple(value.split("/")) != relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise WorkerResultImportError("WORKER_RESULT_PATH_INVALID")
    return relative


def verify_worker_result_package(package_root: str | Path) -> dict[str, Any]:
    """Verify manifest, exact file set, byte sizes and hashes before import."""
    requested = Path(package_root).expanduser().absolute()
    if requested.is_symlink() or any(parent.is_symlink() for parent in requested.parents):
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_SYMLINK_REJECTED")
    root = requested.resolve(strict=True)
    if not root.is_dir():
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_DIRECTORY_REQUIRED")
    manifest_path = root / "result-package-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_MANIFEST_MISSING")
    manifest = _strict_json(manifest_path, "WORKER_RESULT_PACKAGE_MANIFEST_INVALID")
    if manifest.get("schema_version") != "1.0":
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_SCHEMA_UNSUPPORTED")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_LIST_INVALID")

    declared: set[str] = set()
    total_bytes = 0
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"path", "size_bytes", "sha256"}:
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_ENTRY_INVALID")
        relative = _safe_relative(item["path"])
        relative_name = relative.as_posix()
        if relative_name in declared:
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_DUPLICATE_PATH")
        declared.add(relative_name)
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_SYMLINK_REJECTED")
        file = current.resolve(strict=True)
        if not file.is_relative_to(root) or not file.is_file():
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_INVALID")
        size = file.stat().st_size
        if isinstance(item["size_bytes"], bool) or size != item["size_bytes"]:
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_SIZE_MISMATCH")
        expected = item["sha256"]
        if not isinstance(expected, str) or _sha256_file(file) != expected:
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_HASH_MISMATCH")
        total_bytes += size

    actual: set[str] = set()
    for current in root.rglob("*"):
        if current.is_symlink():
            raise WorkerResultImportError("WORKER_RESULT_PACKAGE_UNLISTED_SYMLINK")
        if current.is_file() and current != manifest_path:
            actual.add(current.relative_to(root).as_posix())
    if actual != declared:
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_SET_MISMATCH")
    if manifest.get("result_file_count") != len(entries):
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_FILE_COUNT_MISMATCH")
    if manifest.get("result_size_bytes") != total_bytes:
        raise WorkerResultImportError("WORKER_RESULT_PACKAGE_TOTAL_SIZE_MISMATCH")

    run_root = root / "state" / "experiment-run"
    if run_root.is_symlink() or not run_root.is_dir():
        raise WorkerResultImportError("WORKER_RESULT_EXPERIMENT_RUN_MISSING")
    reports = sorted(run_root.rglob("result-report.json"))
    if len(reports) != 1:
        raise WorkerResultImportError("WORKER_RESULT_EXPECTED_ONE_RESULT_REPORT")
    report = _strict_json(reports[0], "WORKER_RESULT_REPORT_INVALID")
    return {
        "package_root": root,
        "package_manifest": manifest,
        "package_manifest_sha256": _sha256_file(manifest_path),
        "remote_run_root": run_root,
        "remote_report_path": reports[0],
        "remote_report_relative": reports[0].relative_to(run_root),
        "report": report,
        "report_sha256": _sha256_file(reports[0]),
        "verified_file_count": len(entries),
        "verified_size_bytes": total_bytes,
    }


def _preflight_merge(source_root: Path, destination_root: Path) -> list[tuple[Path, Path]]:
    if source_root.is_symlink() or not source_root.is_dir():
        raise WorkerResultImportError("WORKER_RESULT_REMOTE_RUN_ROOT_INVALID")
    if destination_root.is_symlink() or any(
        parent.is_symlink() for parent in destination_root.parents
    ):
        raise WorkerResultImportError("WORKER_RESULT_CANONICAL_RUN_ROOT_SYMLINK_REJECTED")
    if source_root.resolve() == destination_root.resolve(strict=False):
        raise WorkerResultImportError("WORKER_RESULT_SOURCE_AND_DESTINATION_MUST_DIFFER")

    copy_plan: list[tuple[Path, Path]] = []
    for source in sorted(source_root.rglob("*")):
        if source.is_symlink():
            raise WorkerResultImportError("WORKER_RESULT_RUN_FILE_SYMLINK_REJECTED")
        if not source.is_file():
            continue
        relative = source.relative_to(source_root)
        target = destination_root / relative
        if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
            raise WorkerResultImportError("WORKER_RESULT_CANONICAL_PATH_SYMLINK_REJECTED")
        if target.exists():
            if not target.is_file() or _sha256_file(source) != _sha256_file(target):
                raise WorkerResultImportError("WORKER_RESULT_CANONICAL_FILE_CONFLICT")
        else:
            copy_plan.append((source, target))
    return copy_plan


def _merge_run_files(copy_plan: list[tuple[Path, Path]]) -> None:
    """Copy only missing, non-conflicting files; retries are safe after partial copies."""
    for source, target in copy_plan:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".importing", dir=target.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as output, source.open("rb") as input_stream:
                shutil.copyfileobj(input_stream, output, length=8 * 1024 * 1024)
                output.flush()
                os.fsync(output.fileno())
            if target.exists():
                if not target.is_file() or _sha256_file(target) != _sha256_file(temporary):
                    raise WorkerResultImportError("WORKER_RESULT_CANONICAL_FILE_CONFLICT")
                temporary.unlink(missing_ok=True)
            else:
                os.replace(temporary, target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        if _sha256_file(source) != _sha256_file(target):
            raise WorkerResultImportError("WORKER_RESULT_IMPORTED_FILE_HASH_MISMATCH")


def import_worker_result(
    *,
    package_root: str | Path,
    experiment_id: str,
    registry_path: str | Path,
    canonical_run_root: str | Path,
    trust_store_path: str | Path | None = None,
) -> dict[str, Any]:
    """Merge staged artifacts and record them through the local registry transaction."""
    if not isinstance(experiment_id, str) or not experiment_id.strip():
        raise WorkerResultImportError("WORKER_RESULT_EXPERIMENT_ID_REQUIRED")
    verified = verify_worker_result_package(package_root)
    report = verified["report"]
    if report.get("experiment_id") != experiment_id:
        raise WorkerResultImportError("WORKER_RESULT_EXPERIMENT_ID_MISMATCH")

    registry = ExperimentRegistry(registry_path)
    destination = Path(canonical_run_root).expanduser().absolute()
    report_relative = verified["remote_report_relative"]
    canonical_report = destination / report_relative

    verification = registry.verify(experiment_id)
    if verification.get("status") != "PASS":
        raise WorkerResultImportError("CANONICAL_EXPERIMENT_REGISTRY_NOT_VALID")
    experiment_rows = verification.get("experiments", [])
    experiment = next(
        (item for item in experiment_rows if item.get("experiment_id") == experiment_id),
        None,
    )
    if experiment is None:
        raise WorkerResultImportError("CANONICAL_EXPERIMENT_NOT_FOUND")

    if experiment.get("results_recorded"):
        if not canonical_report.is_file():
            raise WorkerResultImportError("CANONICAL_RESULT_REPORT_MISSING")
        if _sha256_file(canonical_report) != verified["report_sha256"]:
            raise WorkerResultImportError("CANONICAL_RESULT_REPORT_DIFFERS_FROM_PACKAGE")
        evidence = registry.verify_result_evidence(
            experiment_id,
            report_path=canonical_report,
            run_root=destination,
            trust_store_path=trust_store_path,
        )
        if evidence.get("status") != "PASS":
            raise WorkerResultImportError("CANONICAL_RESULT_EVIDENCE_NOT_VALID")
        return {
            "status": "ALREADY_IMPORTED",
            "experiment_id": experiment_id,
            "run_id": report.get("run_id"),
            "result_report_sha256": verified["report_sha256"],
            "package_manifest_sha256": verified["package_manifest_sha256"],
            "evidence": evidence,
        }

    try:
        active_context = registry.get_active_run_context(experiment_id)
    except (ExperimentRegistryError, ValueError) as exc:
        raise WorkerResultImportError("CANONICAL_EXPERIMENT_HAS_NO_ACTIVE_VERIFIED_RUN") from exc
    expected_run_id = active_context["start_receipt"].get("run_id")
    if report.get("run_id") != expected_run_id:
        raise WorkerResultImportError("WORKER_RESULT_RUN_ID_MISMATCH")

    copy_plan = _preflight_merge(verified["remote_run_root"], destination)
    _merge_run_files(copy_plan)
    if not canonical_report.is_file():
        raise WorkerResultImportError("CANONICAL_RESULT_REPORT_NOT_IMPORTED")
    if _sha256_file(canonical_report) != verified["report_sha256"]:
        raise WorkerResultImportError("CANONICAL_RESULT_REPORT_HASH_MISMATCH")

    receipt = registry.record_verified_results(
        experiment_id,
        report_path=canonical_report,
        run_root=destination,
        trust_store_path=trust_store_path,
    )
    evidence = registry.verify_result_evidence(
        experiment_id,
        report_path=canonical_report,
        run_root=destination,
        trust_store_path=trust_store_path,
    )
    if evidence.get("status") != "PASS":
        raise WorkerResultImportError("CANONICAL_RESULT_EVIDENCE_REVERIFICATION_FAILED")
    return {
        "status": "IMPORTED_AND_VERIFIED",
        "experiment_id": experiment_id,
        "run_id": receipt.get("run_id"),
        "result_report_sha256": receipt.get("result_report_sha256"),
        "package_manifest_sha256": verified["package_manifest_sha256"],
        "imported_file_count": len(copy_plan),
        "receipt": receipt,
        "evidence": evidence,
        "limitations": [
            "The worker's SQLite registry snapshot is intentionally ignored.",
            "The local canonical Experiment Registry appends verified result events in its own transaction.",
            "Hash/provenance verification does not establish scientific truth or clinical validity.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a verified remote worker result into the local canonical Experiment Registry."
    )
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--trust-store", type=Path)
    args = parser.parse_args(argv)
    try:
        result = import_worker_result(
            package_root=args.package,
            experiment_id=args.experiment_id,
            registry_path=args.registry,
            canonical_run_root=args.run_root,
            trust_store_path=args.trust_store,
        )
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str))
        return 0
    except (WorkerResultImportError, ExperimentRegistryError, OSError, ValueError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "reason_code": str(exc)[:240] or type(exc).__name__,
            "registry_mutated": False,
        }, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
