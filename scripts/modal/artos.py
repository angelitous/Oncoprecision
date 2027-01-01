"""Optional Modal GPU backend for ARTOS.

Deploy only after Modal credits and enforceable spend controls are approved.
The default policy disables GPU execution. This adapter rejects PHI and the
AIME/remote-BCQE path; those require a separate institutional security design.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import time
from pathlib import Path
from typing import Any

import modal

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
REMOTE_REPOSITORY_ROOT = Path("/opt/oncoprecision")
VOLUME_ROOT = Path("/mnt/oncoprecision")
POLICY_PATH = VOLUME_ROOT / "governance" / "modal-execution-policy.json"
INPUT_MANIFEST_PATH = VOLUME_ROOT / "governance" / "modal-input-manifest.json"
SUPERVISOR_CONFIG_PATH = VOLUME_ROOT / "config" / "modal-supervisor.json"
SCHEDULER_STATE_PATH = VOLUME_ROOT / "state" / "modal-scheduler-state.json"
REPORT_ROOT = VOLUME_ROOT / "reports"
VOLUME_NAME = "oncoprecision-artos-state"
MAX_GPU_TIMEOUT_SECONDS = 8 * 60 * 60 + 30 * 60

sys.path.insert(0, str(REPOSITORY_ROOT / "src"))

from oncoprecision.training.modal_runtime import (  # noqa: E402
    ModalRuntimeError,
    build_research_event_fingerprint,
    decide_modal_cycle,
    load_json_object,
    validate_modal_execution_policy,
    validate_research_input_manifest,
    write_json_atomic,
)

app = modal.App("oncoprecision-artos")
STATE_VOLUME = modal.Volume.from_name(VOLUME_NAME)

CORE_IMAGE = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git")
    .pip_install(
        "numpy>=1.26,<3",
        "scipy>=1.11,<2",
        "pydicom>=3,<4",
        "cryptography>=45,<52",
        "jsonschema>=4.23,<5",
    )
    .add_local_dir(
        REPOSITORY_ROOT,
        remote_path=str(REMOTE_REPOSITORY_ROOT),
        copy=True,
        ignore=[
            ".venv",
            "venv",
            ".oncoprecision",
            ".env",
            ".env.*",
            "secrets",
            ".secrets",
            "node_modules",
            "**/.env",
            "**/.env.*",
            "**/*.key",
            "**/*.pem",
            "**/secrets/**",
            "**/.secrets/**",
            "data",
            "datasets",
            "artifacts",
            "outputs",
            "cache",
            "target",
            "dist",
            "**/__pycache__",
            "**/.pytest_cache",
            "**/.mypy_cache",
            "**/.ruff_cache",
            "**/*.dcm",
            "**/*.dicom",
            "**/*.nii",
            "**/*.nii.gz",
            "**/*.zip",
            "**/*.tar",
            "**/*.tar.gz",
            "**/*.pt",
            "**/*.pth",
            "**/*.pkl",
            "**/*.h5",
            "**/*.hdf5",
            "**/*.png",
            "**/*.jpg",
            "**/*.jpeg",
            "**/*.tif",
            "**/*.tiff",
        ],
    )
)
GPU_IMAGE = CORE_IMAGE.pip_install("torch==2.5.1", "torchvision==0.20.1")


def _under_volume(path_value: Any, field: str) -> Path:
    if not isinstance(path_value, str) or not path_value.strip():
        raise ModalRuntimeError("MODAL_CONFIG_" + field.upper() + "_INVALID")
    path = Path(path_value).expanduser().absolute()
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ModalRuntimeError("MODAL_CONFIG_" + field.upper() + "_SYMLINK_REJECTED")
    root = VOLUME_ROOT.resolve(strict=True)
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ModalRuntimeError("MODAL_CONFIG_" + field.upper() + "_MUST_BE_IN_VOLUME") from exc
    if path.is_symlink() or not resolved.exists():
        raise ModalRuntimeError("MODAL_CONFIG_" + field.upper() + "_INVALID")
    return resolved


def _prepare_supervisor_config() -> Path:
    config = load_json_object(SUPERVISOR_CONFIG_PATH, "MODAL_SUPERVISOR_CONFIG")
    if not isinstance(config.get("datasets"), list) or not config["datasets"]:
        raise ModalRuntimeError("MODAL_SUPERVISOR_DATASETS_REQUIRED")

    config["repository_root"] = str(REMOTE_REPOSITORY_ROOT)
    config["state_db"] = str(VOLUME_ROOT / "state" / "campaign-ledger.sqlite3")
    Path(config["state_db"]).parent.mkdir(parents=True, exist_ok=True)

    for dataset in config["datasets"]:
        if not isinstance(dataset, dict):
            raise ModalRuntimeError("MODAL_SUPERVISOR_DATASET_INVALID")
        dataset["data_root"] = str(_under_volume(dataset.get("data_root"), "data_root"))
        dataset["dataset_record_path"] = str(
            _under_volume(dataset.get("dataset_record_path"), "dataset_record_path")
        )
        dataset["evidence_path"] = str(
            _under_volume(dataset.get("evidence_path"), "evidence_path")
        )
        tasks = dataset.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            raise ModalRuntimeError("MODAL_SUPERVISOR_TASKS_REQUIRED")

        for task in tasks:
            if not isinstance(task, dict):
                raise ModalRuntimeError("MODAL_SUPERVISOR_TASK_INVALID")
            parameters = task.get("training_parameters", {})
            if not isinstance(parameters, dict):
                raise ModalRuntimeError("MODAL_TRAINING_PARAMETERS_INVALID")
            if task.get("auto_audit_mammo_mx") is True:
                raise ModalRuntimeError("MODAL_AIME_AUDIT_PATH_NOT_ENABLED_IN_STARTER_BACKEND")
            if parameters.get("remote_execution") is not None:
                raise ModalRuntimeError("MODAL_REMOTE_BCQE_PATH_REQUIRES_SEPARATE_SECURITY_ADAPTER")
            for field in ("manifest_path", "split_manifest_path"):
                task[field] = str(_under_volume(task.get(field), field))
            if task.get("protocol_path") is not None:
                task["protocol_path"] = str(_under_volume(task["protocol_path"], "protocol_path"))
            output = VOLUME_ROOT / "runs" / dataset["dataset_id"] / str(task.get("task_id", "task"))
            output.mkdir(parents=True, exist_ok=True)
            task["output_root"] = str(output)

    prepared = VOLUME_ROOT / "config" / "modal-worker-config.json"
    write_json_atomic(prepared, config)
    return prepared


def _capture_worker(command: str, config_path: Path, report_path: Path) -> tuple[int, dict[str, Any]]:
    from oncoprecision.training.worker import main as worker_main

    stdout = io.StringIO()
    argv = [
        command,
        "--config",
        str(config_path),
        "--device",
        "cuda",
        "--cycles",
        "1",
        "--report-json",
        str(report_path),
    ]
    with contextlib.redirect_stdout(stdout):
        exit_code = worker_main(argv)
    if not report_path.is_file():
        raise ModalRuntimeError("MODAL_WORKER_REPORT_MISSING")
    report = load_json_object(report_path, "MODAL_WORKER_REPORT")
    return exit_code, report


def _run_gpu_worker(event_sha256: str, report_name: str) -> dict[str, Any]:
    STATE_VOLUME.reload()
    policy = validate_modal_execution_policy(
        load_json_object(POLICY_PATH, "MODAL_EXECUTION_POLICY")
    )
    validate_research_input_manifest(
        load_json_object(INPUT_MANIFEST_PATH, "MODAL_INPUT_MANIFEST")
    )
    if not policy["execution_enabled"]:
        return {"worker_status": "BLOCKED", "reason_code": "MODAL_GPU_EXECUTION_DISABLED"}

    computed_event = build_research_event_fingerprint(
        manifest,
        config_path=SUPERVISOR_CONFIG_PATH,
        source_root=REMOTE_REPOSITORY_ROOT,
    )
    if computed_event != event_sha256:
        return {"worker_status": "BLOCKED", "reason_code": "MODAL_EVENT_FINGERPRINT_MISMATCH"}
    report_path = REPORT_ROOT / report_name
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    config_path = _prepare_supervisor_config()
    from oncoprecision.training.training_checkpoint import set_checkpoint_persistence_callback

    set_checkpoint_persistence_callback(lambda _path: STATE_VOLUME.commit())
    try:
        preflight_path = REPORT_ROOT / (Path(report_name).stem + "-preflight.json")
        preflight_code, preflight = _capture_worker("preflight", config_path, preflight_path)
        if preflight_code != 0 or preflight.get("worker_status") != "PREFLIGHT_PASS":
            STATE_VOLUME.commit()
            return {
                "worker_status": "BLOCKED",
                "reason_code": preflight.get("worker_reason") or preflight.get("reason_code") or "MODAL_PREFLIGHT_BLOCKED",
                "report_path": str(preflight_path),
            }

        run_code, report = _capture_worker("run", config_path, report_path)
        STATE_VOLUME.commit()
        status = report.get("worker_status", "BLOCKED")
        if status not in {"COMPLETED", "NO_WORK", "FAILED_RETRYABLE", "BLOCKED"}:
            status = "BLOCKED"
        return {
            "worker_status": status,
            "worker_exit_code": run_code,
            "reason_code": report.get("worker_reason") or report.get("reason_code"),
            "report_path": str(report_path),
            "report_sha256": __import__("hashlib").sha256(report_path.read_bytes()).hexdigest(),
            "clinical_validation": False,
        }
    finally:
        set_checkpoint_persistence_callback(None)
        STATE_VOLUME.commit()


@app.function(
    image=GPU_IMAGE,
    gpu="T4",
    volumes={str(VOLUME_ROOT): STATE_VOLUME},
    max_containers=1,
    serialized=True,
    timeout=MAX_GPU_TIMEOUT_SECONDS,
    retries=0,
    env={"PYTHONPATH": str(REMOTE_REPOSITORY_ROOT / "src")},
)
def gpu_worker(event_sha256: str, report_name: str) -> dict[str, Any]:
    return _run_gpu_worker(event_sha256, report_name)


@app.function(
    image=CORE_IMAGE,
    schedule=modal.Period(minutes=30),
    volumes={str(VOLUME_ROOT): STATE_VOLUME},
    max_containers=1,
    serialized=True,
    timeout=MAX_GPU_TIMEOUT_SECONDS + 900,
    retries=0,
    env={"PYTHONPATH": str(REMOTE_REPOSITORY_ROOT / "src")},
)
def scheduled_cycle() -> dict[str, Any]:
    STATE_VOLUME.reload()
    policy = load_json_object(POLICY_PATH, "MODAL_EXECUTION_POLICY")
    manifest = load_json_object(INPUT_MANIFEST_PATH, "MODAL_INPUT_MANIFEST")
    state: dict[str, Any] = {}
    if SCHEDULER_STATE_PATH.is_file():
        state = load_json_object(SCHEDULER_STATE_PATH, "MODAL_SCHEDULER_STATE")

    try:
        decision = decide_modal_cycle(
            policy,
            manifest,
            state,
            config_path=SUPERVISOR_CONFIG_PATH,
            source_root=REMOTE_REPOSITORY_ROOT,
        )
    except ModalRuntimeError as exc:
        payload = {
            "schema_version": "1.0",
            "last_status": "BLOCKED",
            "last_reason_code": str(exc),
            "updated_epoch": int(time.time()),
        }
        write_json_atomic(SCHEDULER_STATE_PATH, payload)
        STATE_VOLUME.commit()
        return {"action": "BLOCKED", "reason_code": str(exc)}

    action = decision["action"]
    if action in {"NOOP", "WAIT", "BLOCKED"}:
        payload = {
            **state,
            "schema_version": "1.0",
            "event_sha256": decision["event_sha256"],
            "last_status": "NO_WORK" if action == "NOOP" else (
                "BLOCKED" if action == "BLOCKED" else state.get("last_status", "WAIT")
            ),
            "last_reason_code": decision["reason_code"],
            "updated_epoch": int(time.time()),
        }
        write_json_atomic(SCHEDULER_STATE_PATH, payload)
        STATE_VOLUME.commit()
        return decision

    attempts = int(state.get("attempts_for_event", 0)) if state.get("event_sha256") == decision["event_sha256"] else 0
    projected_cost = float(decision["projected_job_cost_usd"])
    estimated_spend = float(state.get("estimated_spend_usd", 0.0))
    attempt_number = attempts + 1
    report_name = f"modal-worker-{decision['event_sha256'][:12]}-{attempt_number}.json"
    running_state = {
        "schema_version": "1.0",
        "event_sha256": decision["event_sha256"],
        "last_status": "RUNNING",
        "last_reason_code": decision["reason_code"],
        "attempts_for_event": attempt_number,
        "estimated_spend_usd": estimated_spend + projected_cost,
        "updated_epoch": int(time.time()),
    }
    write_json_atomic(SCHEDULER_STATE_PATH, running_state)
    STATE_VOLUME.commit()

    try:
        result = gpu_worker.with_options(
            timeout=int(policy["max_gpu_seconds_per_job"]),
        ).remote(decision["event_sha256"], report_name)
        worker_status = result.get("worker_status", "BLOCKED")
        reason_code = result.get("reason_code")
    except Exception as exc:
        STATE_VOLUME.reload()
        worker_status = "RECOVERABLE"
        reason_code = "MODAL_WORKER_INTERRUPTED:" + type(exc).__name__

    STATE_VOLUME.reload()
    final_state = {
        **running_state,
        "last_status": worker_status,
        "last_reason_code": reason_code,
        "updated_epoch": int(time.time()),
    }
    write_json_atomic(SCHEDULER_STATE_PATH, final_state)
    STATE_VOLUME.commit()
    return {
        "action": "WORKER_FINISHED",
        "worker_status": worker_status,
        "reason_code": reason_code,
        "event_sha256": decision["event_sha256"],
        "attempt_number": attempt_number,
        "estimated_spend_usd": projected_cost,
    }


@app.local_entrypoint()
def run_once() -> None:
    """Run one governed scheduler pass without starting a separate daemon."""
    result = scheduled_cycle.remote()
    print(json.dumps(result, indent=2, ensure_ascii=False))
