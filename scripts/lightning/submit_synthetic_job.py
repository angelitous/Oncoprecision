"""Submit one budget-bounded, interruptible synthetic T4 job to Lightning AI.

Run this script from the Lightning Studio terminal after installing the repository
extras and logging into Lightning. It refuses to launch unless the operator confirms
that no payment method is attached and enters the current promotional credit balance
shown by the Lightning account UI. It never creates a recurring schedule.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from oncoprecision.training.lightning_runtime import (
    LightningRuntimeError,
    plan_job,
    write_json_atomic,
)

T4_HOURLY_CEILING_USD = 0.55


def _synthetic_input_manifest(source_root: Path) -> dict[str, Any]:
    config_path = source_root / "examples" / "lightning-synthetic-run.config.example.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    generator = source_root / "scripts" / "synthetic_density_cycle.py"
    digest = hashlib.sha256(generator.read_bytes()).hexdigest()
    spec = {
        "config": config,
        "generator_sha256": digest,
    }
    canonical = json.dumps(
        spec,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return {
        "schema_version": "1.0",
        "dataset_id": config["dataset_id"],
        "dataset_version": config["dataset_version"],
        "approval_status": "APPROVED",
        "data_classification": "SYNTHETIC_ONLY",
        "contains_phi": False,
        "dataset_manifest_sha256": hashlib.sha256(canonical).hexdigest(),
        "source_license": "INTERNAL_SYNTHETIC",
        "authorization_reference": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "privacy_review_reference": "NOT_APPLICABLE",
    }

def _terminal_status(status: Any) -> str:
    value = str(status).strip().lower()
    if any(token in value for token in ("success", "succeed", "complete", "finished")):
        return "COMPLETED"
    if any(token in value for token in ("pending", "queued", "running", "starting")):
        return "SUBMITTED"
    return "BLOCKED"


def _find_report(root: Path, name: str) -> Path:
    matches = [path for path in root.rglob(name) if path.is_file() and not path.is_symlink()]
    if len(matches) != 1:
        raise LightningRuntimeError("LIGHTNING_EXPECTED_EXACTLY_ONE_" + name.upper())
    return matches[0]


def _verify_downloaded_artifacts(root: Path, *, expected_job_id: str) -> dict[str, Any]:
    job_report_path = _find_report(root, "LIGHTNING_JOB_REPORT.json")
    cycle_report_path = _find_report(root, "SYNTHETIC_CYCLE_REPORT.json")
    integrity_path = _find_report(root, "LIGHTNING_JOB_REPORT_INTEGRITY.json")

    job_report = json.loads(job_report_path.read_text(encoding="utf-8"))
    cycle_report = json.loads(cycle_report_path.read_text(encoding="utf-8"))
    integrity = json.loads(integrity_path.read_text(encoding="utf-8"))

    actual = hashlib.sha256(job_report_path.read_bytes()).hexdigest()
    if integrity.get("path") != job_report_path.name or integrity.get("sha256") != actual:
        raise LightningRuntimeError("LIGHTNING_JOB_REPORT_HASH_MISMATCH")
    if (
        job_report.get("provider") != "lightning"
        or job_report.get("job_id") != expected_job_id
        or job_report.get("status") != "SYNTHETIC_SOFTWARE_VALIDATION_ONLY"
        or job_report.get("clinical_validation") is not False
        or job_report.get("phi_processed") is not False
        or not str(job_report.get("device", "")).strip()
    ):
        raise LightningRuntimeError("LIGHTNING_JOB_REPORT_SCOPE_INVALID")
    if (
        cycle_report.get("status") != "SYNTHETIC_SOFTWARE_VALIDATION_ONLY"
        or cycle_report.get("clinical_validation") is not False
        or not isinstance(cycle_report.get("model_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", cycle_report["model_sha256"])
        or not isinstance(cycle_report.get("run_manifest_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", cycle_report["run_manifest_sha256"])
    ):
        raise LightningRuntimeError("LIGHTNING_SYNTHETIC_CYCLE_SCOPE_OR_HASH_INVALID")
    return {
        "job_report": str(job_report_path),
        "cycle_report": str(cycle_report_path),
        "device": job_report["device"],
        "model_sha256": cycle_report.get("model_sha256"),
        "run_manifest_sha256": cycle_report.get("run_manifest_sha256"),
        "clinical_validation": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Submit one interruptible Lightning T4 synthetic training job under free-credit controls."
    )
    parser.add_argument("--org", required=True, help="Lightning organization/owner")
    parser.add_argument("--teamspace", required=True, help="Existing Lightning Teamspace")
    parser.add_argument("--studio", required=True, help="Existing Studio containing this checked-out repository")
    parser.add_argument(
        "--repository-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--verified-free-credits-usd",
        type=float,
        required=True,
        help="Current promotional balance copied from Lightning billing UI; not a guess",
    )
    parser.add_argument("--max-job-seconds", type=int, default=1800)
    parser.add_argument("--max-cost-per-job-usd", type=float, default=0.50)
    parser.add_argument("--state-path", type=Path)
    parser.add_argument("--artifact-download-dir", type=Path)
    parser.add_argument(
        "--confirm-no-payment-method",
        action="store_true",
        required=True,
        help="Attest that this Lightning account has no payment method attached",
    )
    args = parser.parse_args(argv)

    repo = args.repository_root.expanduser().resolve(strict=True)
    if not (repo / "pyproject.toml").is_file() or not (repo / "scripts" / "synthetic_density_cycle.py").is_file():
        raise LightningRuntimeError("LIGHTNING_REPOSITORY_ROOT_INVALID")

    policy = {
        "schema_version": "1.0",
        "provider": "lightning",
        "execution_enabled": True,
        "billing_mode": "NO_PAYMENT_METHOD",
        "data_classification": "SYNTHETIC_ONLY",
        "contains_phi": False,
        "verified_free_credits_usd": args.verified_free_credits_usd,
        "t4_hourly_cost_ceiling_usd": T4_HOURLY_CEILING_USD,
        "max_job_seconds": args.max_job_seconds,
        "max_cost_per_job_usd": args.max_cost_per_job_usd,
        "max_jobs_per_event": 1,
        "max_concurrent_jobs": 1,
        "interruptible": True,
        "max_run_attempts": 1,
        "no_payment_method_confirmed": args.confirm_no_payment_method,
        "operator_approval_reference": "USER_VERIFIED_LIGHTNING_FREE_CREDIT_BALANCE",
    }
    manifest = _synthetic_input_manifest(repo)
    config_path = repo / "examples" / "lightning-synthetic-run.config.example.json"
    state_path = (
        args.state_path.expanduser().absolute()
        if args.state_path
        else Path.home() / ".oncoprecision" / "lightning-synthetic-state.json"
    )
    state: dict[str, Any] = {}
    if state_path.exists():
        if state_path.is_symlink():
            raise LightningRuntimeError("LIGHTNING_LOCAL_STATE_SYMLINK_REJECTED")
        state = json.loads(state_path.read_text(encoding="utf-8"))

    plan = plan_job(
        policy,
        manifest,
        state,
        config_path=config_path,
        source_root=repo,
    )
    if plan["action"] != "RUN_NEW":
        print(json.dumps(plan, sort_keys=True, indent=2))
        return 2 if plan["action"] == "BLOCKED" else 0

    try:
        from lightning_sdk import Job, Machine, Studio, Teamspace
    except ImportError as exc:
        raise LightningRuntimeError(
            "LIGHTNING_SDK_NOT_INSTALLED; run pip install lightning-sdk"
        ) from exc

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    job_name = f"artos-synthetic-{plan['event_sha256'][:10]}-{timestamp}"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", job_name):
        raise LightningRuntimeError("LIGHTNING_JOB_NAME_INVALID")

    state.update({
        "schema_version": "1.0",
        "event_sha256": plan["event_sha256"],
        "last_status": "SUBMITTING",
        "last_reason_code": plan["reason_code"],
        "attempts_for_event": 1,
        "job_name": job_name,
        "verified_free_credits_usd_at_submission": args.verified_free_credits_usd,
        "reserved_job_cost_usd": plan["projected_cost_usd"],
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    })
    write_json_atomic(state_path, state)

    teamspace = Teamspace(args.teamspace, org=args.org)
    studio = Studio(args.studio, teamspace=teamspace, create_ok=False)
    command = (
        f"cd {shlex.quote(str(repo))} && "
        "python scripts/lightning/run_synthetic_job.py"
    )
    try:
        job = Job.run(
            name=job_name,
            command=command,
            teamspace=teamspace,
            studio=studio,
            machine=Machine.from_str("T4"),
            interruptible=True,
            max_run_attempts=1,
            env={"ARTOS_JOB_ID": job_name, "ARTOS_JOB_MAX_SECONDS": str(args.max_job_seconds)},
        )
    except Exception as exc:
        state.update({
            "last_status": "BLOCKED",
            "last_reason_code": "LIGHTNING_SUBMISSION_FAILED:" + type(exc).__name__,
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        })
        write_json_atomic(state_path, state)
        raise LightningRuntimeError("LIGHTNING_JOB_SUBMISSION_FAILED") from exc

    state.update({
        "last_status": "SUBMITTED",
        "job_name": job.name,
        "job_url": job.link,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    })
    try:
        write_json_atomic(state_path, state)
    except Exception as exc:
        try:
            job.stop()
        except Exception:
            pass
        state.update({
            "last_status": "BLOCKED",
            "last_reason_code": "LIGHTNING_SUBMISSION_STATE_COMMIT_FAILED:" + type(exc).__name__,
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        })
        raise LightningRuntimeError("LIGHTNING_JOB_STOP_REQUESTED_AFTER_STATE_COMMIT_FAILURE") from exc

    print(json.dumps({
        "status": "SUBMITTED",
        "job_name": job.name,
        "job_url": job.link,
        "event_sha256": plan["event_sha256"],
        "projected_cost_reserve_usd": plan["projected_cost_usd"],
        "max_job_seconds": args.max_job_seconds,
        "max_run_attempts": 1,
        "interruptible": True,
        "artifacts_destination": f"/teamspace/jobs/{job.name}",
    }, sort_keys=True, indent=2))

    try:
        job.wait(
            interval=10,
            timeout=args.max_job_seconds + 300,
            stop_on_timeout=True,
        )
        status = _terminal_status(job.status)
    except Exception as exc:
        try:
            job.stop()
        except Exception:
            pass
        status = "BLOCKED"
        print(f"Lightning job wait ended and stop was requested: {type(exc).__name__}", file=sys.stderr)

    result: dict[str, Any] = {
        "job_name": job.name,
        "job_url": job.link,
        "event_sha256": plan["event_sha256"],
        "last_status": status,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }
    if status == "COMPLETED":
        destination = (
            args.artifact_download_dir.expanduser().absolute()
            if args.artifact_download_dir
            else repo / "artifacts" / "lightning" / job.name
        )
        destination.mkdir(parents=True, exist_ok=True)
        try:
            job.download_artifacts(str(destination))
            result["artifact_verification"] = _verify_downloaded_artifacts(destination, expected_job_id=job.name)
            result["last_status"] = "COMPLETED"
            result["last_reason_code"] = "SYNTHETIC_GPU_SMOKE_PASSED"
        except Exception as exc:
            result["last_status"] = "BLOCKED"
            result["last_reason_code"] = "LIGHTNING_ARTIFACT_VERIFICATION_FAILED:" + type(exc).__name__
    elif status == "SUBMITTED":
        try:
            job.stop()
        except Exception:
            pass
        result["last_status"] = "BLOCKED"
        result["last_reason_code"] = "LIGHTNING_JOB_TIMEOUT_OR_STILL_RUNNING_AFTER_WAIT"
    elif status == "BLOCKED":
        try:
            logs = job.logs
            result["log_tail"] = str(logs)[-6000:]
        except Exception:
            result["log_tail"] = "Logs were not available through the SDK."
        result["last_reason_code"] = "LIGHTNING_JOB_FAILED_OR_PREEMPTED"
    else:
        result["last_reason_code"] = "LIGHTNING_JOB_WAIT_INTERRUPTED"

    state.update(result)
    write_json_atomic(state_path, state)
    print(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False))
    return 0 if result["last_status"] == "COMPLETED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
