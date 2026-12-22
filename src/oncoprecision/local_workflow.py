"""Local-first, one-command supervisor for the canonical dataset-intake pipeline.

This module orchestrates existing intake and verification commands. It does not
implement a second DICOM reader, dataset registry, cache, QC engine or experiment
registry, and it never starts model training or bypasses admission gates.
"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Callable


class LocalWorkflowError(ValueError):
    """Preflight failed before any DICOM pixel processing was started."""


@dataclass(frozen=True)
class LocalWorkflowPlan:
    input_dir: Path
    dataset_record_path: Path
    registry_path: Path
    output_dir: Path
    workflow_report_path: Path
    repo_root: Path
    identity_key_env: str
    identity_key_version: str
    emit_contracts: bool
    contract_evidence_path: Path | None
    dataset_id: str
    admission_status: str
    research_use_gate: str
    dataset_record_sha256: str
    source_file_count: int


def _absolute(path: str | Path) -> Path:
    return Path(path).expanduser().absolute()


def _reject_symlink_components(path: Path, code: str) -> None:
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise LocalWorkflowError(code)


def _resolve_existing_file(path: str | Path, code: str) -> Path:
    candidate = _absolute(path)
    _reject_symlink_components(candidate, code)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise LocalWorkflowError(code) from exc
    if not resolved.is_file():
        raise LocalWorkflowError(code)
    return resolved


def _resolve_existing_directory(path: str | Path, code: str) -> Path:
    candidate = _absolute(path)
    _reject_symlink_components(candidate, code)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise LocalWorkflowError(code) from exc
    if not resolved.is_dir():
        raise LocalWorkflowError(code)
    return resolved


def _overlaps(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents


def prepare_local_workflow(
    *,
    input_dir: str | Path,
    dataset_record_path: str | Path,
    registry_path: str | Path,
    output_dir: str | Path,
    identity_key_env: str,
    identity_key_version: str = "LOCAL_V1",
    emit_contracts: bool = False,
    contract_evidence_path: str | Path | None = None,
    workflow_report_path: str | Path | None = None,
    repo_root: str | Path = ".",
) -> LocalWorkflowPlan:
    """Validate local paths, governance metadata and key presence without decoding pixels."""
    from oncoprecision.governance.contracts import DatasetRecord

    source = _resolve_existing_directory(input_dir, "LOCAL_INPUT_DIRECTORY_INVALID")
    record_path = _resolve_existing_file(
        dataset_record_path, "LOCAL_DATASET_RECORD_INVALID"
    )
    repository = _resolve_existing_directory(repo_root, "LOCAL_REPOSITORY_ROOT_INVALID")

    if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", identity_key_env or ""):
        raise LocalWorkflowError("LOCAL_IDENTITY_KEY_ENV_NAME_INVALID")
    identity_key = os.environ.get(identity_key_env)
    if identity_key is None or len(identity_key.encode("utf-8")) < 32:
        raise LocalWorkflowError("LOCAL_IDENTITY_KEY_MISSING_OR_TOO_SHORT")
    if not identity_key_version.strip():
        raise LocalWorkflowError("LOCAL_IDENTITY_KEY_VERSION_REQUIRED")

    try:
        raw_record = record_path.read_bytes()
        record_payload = json.loads(raw_record.decode("utf-8"))
        if not isinstance(record_payload, dict):
            raise ValueError("dataset record root must be an object")
        record = DatasetRecord.from_dict(record_payload)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise LocalWorkflowError("LOCAL_DATASET_RECORD_INVALID") from exc

    source_files = []
    for item in source.rglob("*"):
        if item.is_symlink():
            raise LocalWorkflowError("LOCAL_INPUT_SYMLINK_REJECTED")
        if item.is_file():
            source_files.append(item)
    if not source_files:
        raise LocalWorkflowError("LOCAL_INPUT_DIRECTORY_EMPTY")

    output_candidate = _absolute(output_dir)
    _reject_symlink_components(output_candidate, "LOCAL_OUTPUT_PATH_SYMLINK_REJECTED")
    parent = output_candidate.parent
    if not parent.is_dir():
        raise LocalWorkflowError("LOCAL_OUTPUT_PARENT_MISSING")
    if output_candidate.exists():
        if not output_candidate.is_dir() or any(output_candidate.iterdir()):
            raise LocalWorkflowError("LOCAL_OUTPUT_DIRECTORY_NOT_EMPTY")
    output = output_candidate.resolve(strict=False)

    registry_candidate = _absolute(registry_path)
    _reject_symlink_components(registry_candidate, "LOCAL_REGISTRY_PATH_SYMLINK_REJECTED")
    if registry_candidate.exists() and not registry_candidate.is_file():
        raise LocalWorkflowError("LOCAL_REGISTRY_PATH_NOT_A_FILE")
    registry = registry_candidate.resolve(strict=False)

    if _overlaps(source, output):
        raise LocalWorkflowError("LOCAL_OUTPUT_OVERLAPS_SOURCE")
    if _overlaps(source, registry) or _overlaps(output, registry):
        raise LocalWorkflowError("LOCAL_REGISTRY_PATH_COLLISION")
    if source in record_path.parents:
        raise LocalWorkflowError("LOCAL_DATASET_RECORD_INSIDE_SOURCE")

    # Raw medical data and run artifacts must never be written into the source tree
    # or the software repository. The SQLite governance registry may live in-repo.
    if repository == output or repository in output.parents:
        raise LocalWorkflowError("LOCAL_OUTPUT_INSIDE_REPOSITORY")

    report_candidate = (
        _absolute(workflow_report_path)
        if workflow_report_path is not None
        else output.parent / f"{output.name}.workflow.json"
    )
    _reject_symlink_components(report_candidate, "LOCAL_WORKFLOW_REPORT_SYMLINK_REJECTED")
    if not report_candidate.parent.is_dir():
        raise LocalWorkflowError("LOCAL_WORKFLOW_REPORT_PARENT_MISSING")
    if report_candidate.exists():
        raise LocalWorkflowError("LOCAL_WORKFLOW_REPORT_ALREADY_EXISTS")
    report_path = report_candidate.resolve(strict=False)
    for protected in (source, output, registry, repository):
        if _overlaps(report_path, protected):
            raise LocalWorkflowError("LOCAL_WORKFLOW_REPORT_PATH_COLLISION")

    evidence_path = None
    if contract_evidence_path is not None:
        evidence_path = _resolve_existing_file(
            contract_evidence_path, "LOCAL_CONTRACT_EVIDENCE_INVALID"
        )
        for protected in (source, output, registry, report_path):
            if _overlaps(evidence_path, protected):
                raise LocalWorkflowError("LOCAL_CONTRACT_EVIDENCE_PATH_COLLISION")

    if emit_contracts and evidence_path is not None:
        try:
            evidence_payload = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise LocalWorkflowError("LOCAL_CONTRACT_EVIDENCE_INVALID") from exc
        if not isinstance(evidence_payload, dict):
            raise LocalWorkflowError("LOCAL_CONTRACT_EVIDENCE_INVALID")

    return LocalWorkflowPlan(
        input_dir=source,
        dataset_record_path=record_path,
        registry_path=registry,
        output_dir=output,
        workflow_report_path=report_path,
        repo_root=repository,
        identity_key_env=identity_key_env,
        identity_key_version=identity_key_version,
        emit_contracts=emit_contracts,
        contract_evidence_path=evidence_path,
        dataset_id=record.dataset_id,
        admission_status=record.admission_status.value,
        research_use_gate=record.academic_research_use_gate,
        dataset_record_sha256=hashlib.sha256(raw_record).hexdigest(),
        source_file_count=len(source_files),
    )


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=False, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _invoke(command_runner: Callable[[list[str]], int], arguments: list[str]) -> int:
    """Invoke an existing CLI command in-process, suppressing intermediate PHI-bearing output."""
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            result = command_runner(arguments)
    except SystemExit as exc:
        result = exc.code
    if result is None:
        return 0
    if isinstance(result, bool) or not isinstance(result, int):
        return 1
    return result


def _workflow_report_base(plan: LocalWorkflowPlan, started_utc: str) -> dict:
    return {
        "schema_version": "1.0",
        "workflow": "local-dataset-intake-and-independent-verification",
        "execution_mode": "LOCAL_ONLY",
        "network_access": "NOT_USED",
        "clinical_interpretation": False,
        "dataset_id": plan.dataset_id,
        "dataset_record_sha256": plan.dataset_record_sha256,
        "admission_status": plan.admission_status,
        "research_use_gate": plan.research_use_gate,
        "source_file_count_preflight": plan.source_file_count,
        "run_directory_name": plan.output_dir.name,
        "workflow_report_name": plan.workflow_report_path.name,
        "started_utc": started_utc,
        "limitations": [
            "A verified intake is technical provenance, not clinical validation.",
            "The workflow does not authenticate ethics, consent, license or authorization documents.",
            "No training, detection benchmark, pathology labeling or malignancy classification is started.",
            "ROI candidates require a separately declared foreground policy and expert anatomical review.",
            "The canonical experiment registry and pathway-specific frozen bundles remain mandatory for model experiments.",
        ],
    }


def run_local_workflow(
    *,
    input_dir: str | Path,
    dataset_record_path: str | Path,
    registry_path: str | Path,
    output_dir: str | Path,
    identity_key_env: str = "ONCOPRECISION_IDENTITY_KEY",
    identity_key_version: str = "LOCAL_V1",
    emit_contracts: bool = False,
    contract_evidence_path: str | Path | None = None,
    workflow_report_path: str | Path | None = None,
    repo_root: str | Path = ".",
    preflight_only: bool = False,
    command_runner: Callable[[list[str]], int],
) -> dict:
    """Run canonical intake then independently verify the resulting local run."""
    plan = prepare_local_workflow(
        input_dir=input_dir,
        dataset_record_path=dataset_record_path,
        registry_path=registry_path,
        output_dir=output_dir,
        identity_key_env=identity_key_env,
        identity_key_version=identity_key_version,
        emit_contracts=emit_contracts,
        contract_evidence_path=contract_evidence_path,
        workflow_report_path=workflow_report_path,
        repo_root=repo_root,
    )
    started = datetime.now(timezone.utc).isoformat()
    base = _workflow_report_base(plan, started)
    if preflight_only:
        return {
            **base,
            "workflow_status": "PREFLIGHT_PASS",
            "stages": [{"stage": "preflight", "status": "PASS"}],
            "pixel_data_decoded": False,
            "write_performed": False,
            "exit_code": 0,
        }

    intake_arguments = [
        "intake",
        "--input-dir", str(plan.input_dir),
        "--dataset-record", str(plan.dataset_record_path),
        "--registry", str(plan.registry_path),
        "--output-dir", str(plan.output_dir),
        "--identity-key-env", plan.identity_key_env,
        "--identity-key-version", plan.identity_key_version,
    ]
    if plan.emit_contracts:
        intake_arguments.append("--emit-contracts")
    if plan.contract_evidence_path is not None:
        intake_arguments.extend(["--contract-evidence-json", str(plan.contract_evidence_path)])

    intake_exit_code = _invoke(command_runner, intake_arguments)
    intake_report_path = plan.output_dir / "intake_report.json"
    if intake_exit_code not in (0, 2) or not intake_report_path.is_file():
        report = {
            **base,
            "workflow_status": "FAILED",
            "failure_code": "LOCAL_INTAKE_FAILED_OR_FINAL_REPORT_MISSING",
            "intake_exit_code": intake_exit_code,
            "stages": [
                {"stage": "preflight", "status": "PASS"},
                {"stage": "canonical_intake", "status": "FAILED"},
                {"stage": "independent_verification", "status": "NOT_RUN"},
            ],
            "exit_code": 1,
        }
        _atomic_json(plan.workflow_report_path, report)
        return report

    try:
        intake_report = json.loads(intake_report_path.read_text(encoding="utf-8"))
        if not isinstance(intake_report, dict):
            raise ValueError("intake report root is not an object")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        report = {
            **base,
            "workflow_status": "FAILED",
            "failure_code": "LOCAL_INTAKE_REPORT_INVALID",
            "intake_exit_code": intake_exit_code,
            "stages": [
                {"stage": "preflight", "status": "PASS"},
                {"stage": "canonical_intake", "status": "FAILED"},
                {"stage": "independent_verification", "status": "NOT_RUN"},
            ],
            "exit_code": 1,
        }
        _atomic_json(plan.workflow_report_path, report)
        return report

    with tempfile.TemporaryDirectory(
        prefix="oncoprecision-local-verify-", dir=str(plan.workflow_report_path.parent)
    ) as temporary_directory:
        verification_path = Path(temporary_directory) / "verification.json"
        verification_arguments = [
            "intake", "verify-run",
            "--run-dir", str(plan.output_dir),
            "--source-dir", str(plan.input_dir),
            "--output-json", str(verification_path),
        ]
        verification_exit_code = _invoke(command_runner, verification_arguments)
        try:
            verification_report = json.loads(verification_path.read_text(encoding="utf-8"))
            if not isinstance(verification_report, dict):
                raise ValueError("verification report root is not an object")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            verification_report = {"verification_status": "NOT_VERIFIED"}

    verification_status = verification_report.get("verification_status", "UNKNOWN")
    verification_passed = (
        verification_exit_code == 0
        and verification_status in {"VERIFIED", "VERIFIED_WITH_WARNINGS"}
    )
    admission_status = intake_report.get("admission_status", "UNKNOWN")
    research_use_gate = intake_report.get("research_use_gate", "UNKNOWN")
    run_status = intake_report.get("run_status", "UNKNOWN")
    contract_bundle = intake_report.get("contract_bundle")
    contract_status = (
        contract_bundle.get("status")
        if isinstance(contract_bundle, dict)
        else None
    )

    if not verification_passed or intake_exit_code not in (0, 2):
        workflow_status, exit_code = "FAILED", 1
    elif research_use_gate != "PASS" or admission_status != "ACCEPTED":
        workflow_status, exit_code = "VERIFIED_GOVERNANCE_BLOCKED", 2
    elif intake_exit_code == 2 or contract_status == "FAIL":
        workflow_status, exit_code = "VERIFIED_WITH_WARNINGS", 2
    elif run_status != "COMPLETED" or verification_status == "VERIFIED_WITH_WARNINGS":
        workflow_status, exit_code = "VERIFIED_WITH_REVIEW", 2
    else:
        workflow_status, exit_code = "VERIFIED", 0

    report = {
        **base,
        "workflow_status": workflow_status,
        "intake_exit_code": intake_exit_code,
        "verification_exit_code": verification_exit_code,
        "admission_status": admission_status,
        "research_use_gate": research_use_gate,
        "run_status": run_status,
        "file_count": intake_report.get("file_count"),
        "unique_content_count": intake_report.get("unique_content_count"),
        "aime_decoded_image_count": intake_report.get("aime_decoded_image_count"),
        "processing_status_counts": intake_report.get("file_processing_status_counts", {}),
        "qc_status": (
            intake_report.get("qc", {}).get("status")
            if isinstance(intake_report.get("qc"), dict)
            else None
        ),
        "contract_bundle_status": contract_status,
        "verification_status": verification_status,
        "verification_check_counts": verification_report.get("check_counts", {}),
        "pixel_data_decoded": bool(intake_report.get("aime_decoded_image_count", 0)),
        "stages": [
            {"stage": "preflight", "status": "PASS"},
            {"stage": "canonical_intake", "status": "PASS" if intake_exit_code == 0 else "WARNING"},
            {"stage": "independent_verification", "status": "PASS" if verification_passed else "FAILED"},
        ],
        "exit_code": exit_code,
    }
    _atomic_json(plan.workflow_report_path, report)
    return report
