"""Execute one synthetic-only training cycle inside a Lightning AI Job.

All files are written beneath LIGHTNING_ARTIFACTS_DIR so Lightning collects them
as durable job artifacts. The runner refuses CPU fallback: this is a GPU smoke
test, not a silent CPU substitute.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import time
from typing import Any


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _job_deadline_handler(_signum: int, _frame: Any) -> None:
    raise TimeoutError("LIGHTNING_SYNTHETIC_JOB_TIME_BUDGET_EXCEEDED")


def main() -> int:
    artifacts_value = os.environ.get("LIGHTNING_ARTIFACTS_DIR")
    if not artifacts_value:
        raise RuntimeError("LIGHTNING_ARTIFACTS_DIR_REQUIRED")
    artifacts_root = Path(artifacts_value).expanduser().resolve(strict=True)
    repo_root = Path(__file__).resolve().parents[2]
    if artifacts_root.is_relative_to(repo_root):
        raise RuntimeError("LIGHTNING_ARTIFACTS_DIR_MUST_BE_OUTSIDE_REPOSITORY")

    job_id = os.environ.get("ARTOS_JOB_ID", "artos-synthetic-smoke")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", job_id):
        raise RuntimeError("LIGHTNING_JOB_ID_INVALID")

    sys.path.insert(0, str(repo_root))
    config_path = repo_root / "examples" / "lightning-synthetic-run.config.example.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    expected_config = {
        "schema_version": "1.0",
        "config_id": "lightning-synthetic-density-cycle-v1",
        "dataset_id": "synthetic-mammo-density-cycle-v1",
        "dataset_version": "1",
        "data_classification": "SYNTHETIC_ONLY",
        "patients_per_class": 50,
        "classes": ["D1", "D2", "D3", "D4"],
        "views": ["CC", "MLO"],
        "generator_seed": 20261222,
        "dicom_image_size_px": 64,
        "model_input_size_px": 128,
        "batch_size": 24,
        "max_epochs": 4,
        "patience": 2,
        "learning_rate": 0.001,
        "weight_decay": 0.0001,
        "label_smoothing": 0.03,
        "bootstrap_draws": 100,
        "sealed_test_policy": "ONE_FINAL_EVALUATION_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE",
        "clinical_validation": False,
    }
    if config != expected_config:
        raise RuntimeError("LIGHTNING_SYNTHETIC_CONFIG_NOT_SUPPORTED_BY_RUNNER")
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("LIGHTNING_T4_GPU_NOT_AVAILABLE; refusing silent CPU fallback")
    device_name = torch.cuda.get_device_name(0)
    if not isinstance(device_name, str) or "t4" not in device_name.lower():
        raise RuntimeError("LIGHTNING_EXPECTED_T4_BUT_FOUND:" + str(device_name))

    max_seconds_raw = os.environ.get("ARTOS_JOB_MAX_SECONDS", "1800")
    try:
        max_seconds = int(max_seconds_raw)
    except ValueError as exc:
        raise RuntimeError("LIGHTNING_JOB_TIME_BUDGET_INVALID") from exc
    if not 60 <= max_seconds <= 4 * 60 * 60:
        raise RuntimeError("LIGHTNING_JOB_TIME_BUDGET_OUT_OF_RANGE")
    if not hasattr(signal, "setitimer"):
        raise RuntimeError("LIGHTNING_JOB_TIME_BUDGET_SIGNAL_UNAVAILABLE")

    from scripts.synthetic_density_cycle import run_cycle

    workdir = artifacts_root / "oncoprecision" / job_id
    started = time.time()
    previous_handler = signal.signal(signal.SIGALRM, _job_deadline_handler)
    signal.setitimer(signal.ITIMER_REAL, float(max_seconds))
    try:
        summary = run_cycle(workdir, repo_root)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
    finished = time.time()

    if summary.get("clinical_validation") is not False:
        raise RuntimeError("LIGHTNING_SYNTHETIC_CYCLE_CLINICAL_BOUNDARY_VIOLATION")
    if summary.get("status") != "SYNTHETIC_SOFTWARE_VALIDATION_ONLY":
        raise RuntimeError("LIGHTNING_SYNTHETIC_CYCLE_STATUS_INVALID")

    report = {
        "schema_version": "1.0",
        "provider": "lightning",
        "job_id": job_id,
        "status": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "device": device_name,
        "torch_version": str(torch.__version__),
        "cuda_version": str(torch.version.cuda),
        "elapsed_seconds": round(finished - started, 3),
        "synthetic_cycle": summary,
        "clinical_validation": False,
        "phi_processed": False,
    }
    report_path = workdir / "LIGHTNING_JOB_REPORT.json"
    _write_json(report_path, report)
    integrity = {
        "schema_version": "1.0",
        "path": report_path.name,
        "sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
    }
    _write_json(workdir / "LIGHTNING_JOB_REPORT_INTEGRITY.json", integrity)
    print(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
