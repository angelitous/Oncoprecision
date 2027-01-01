"""Finite, portable ARTOS worker entrypoint.

Workers execute only the repository's existing, allowlisted supervisor adapters.
A worker invocation is bounded by default; use a scheduler to start the next cycle.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from oncoprecision.training.compute_runtime import (
    ComputeRuntimeError,
    apply_device_policy,
    probe_compute,
    resolve_device_policy,
)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _emit(payload: dict[str, Any], output: Path | None) -> None:
    if output is not None:
        _atomic_json(output, payload)
    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))


def _classify_supervisor_result(
    command: str,
    result: dict[str, Any],
) -> tuple[str, int, list[dict[str, Any]]]:
    if command == "preflight":
        ready = result.get("status") == "PREFLIGHT_PASS"
        return ("PREFLIGHT_PASS" if ready else "BLOCKED", 0 if ready else 2, [])
    last_cycle = result.get("last_cycle")
    campaigns = last_cycle.get("campaigns") if isinstance(last_cycle, dict) else None
    if not isinstance(campaigns, list) or not campaigns:
        return ("BLOCKED", 2, [])
    accepted = {"COMPLETED", "ALREADY_COMPLETED"}
    if all(
        isinstance(item, dict) and item.get("status") == "ALREADY_COMPLETED"
        for item in campaigns
    ):
        return ("NO_WORK", 0, [])
    retryable_failures = [
        item for item in campaigns
        if (
            isinstance(item, dict)
            and item.get("status") == "FAILED"
            and item.get("retryable") is True
        )
    ]
    blocked = [
        item for item in campaigns
        if (
            not isinstance(item, dict)
            or (
                item.get("status") not in accepted
                and not (
                    item.get("status") == "FAILED"
                    and item.get("retryable") is True
                )
            )
        )
    ]
    if blocked:
        return ("BLOCKED", 2, blocked)
    if retryable_failures:
        return ("FAILED_RETRYABLE", 2, retryable_failures)
    return ("COMPLETED", 0, [])


def _run(args: argparse.Namespace) -> int:
    # Set device visibility before importing supervisor modules or task adapters.
    if args.device == "cpu":
        apply_device_policy("cpu", cpu_threads=args.cpu_threads)
    elif args.device == "cuda" and args.allow_cpu_fallback:
        preliminary = probe_compute()
        preliminary_resolution = resolve_device_policy(
            "cuda", preliminary, allow_cpu_fallback=True
        )
        apply_device_policy(preliminary_resolution["selected"], cpu_threads=args.cpu_threads)
    elif args.device == "cuda":
        apply_device_policy("cuda", cpu_threads=args.cpu_threads)
    else:
        apply_device_policy("auto", cpu_threads=args.cpu_threads)

    from oncoprecision.training.supervisor import (
        load_supervisor_config,
        preflight_supervisor,
        run_supervisor,
    )

    config = load_supervisor_config(args.config)
    profile = probe_compute(workspace=Path(config["state_db"]).parent)
    resolution = resolve_device_policy(
        args.device, profile, allow_cpu_fallback=args.allow_cpu_fallback
    )
    if resolution["selected"] != profile["selected_default_device"] and resolution["selected"] == "cuda":
        raise ComputeRuntimeError("COMPUTE_DEVICE_RESOLUTION_MISMATCH")

    if args.command == "preflight":
        result = preflight_supervisor(config)
        status, code, blocked_campaigns = _classify_supervisor_result(
            "preflight", result
        )
    elif args.command == "run":
        cycles = 1 if args.cycles is None else args.cycles
        if cycles < 1:
            raise ComputeRuntimeError("WORKER_CYCLES_MUST_BE_POSITIVE")
        result = run_supervisor(config, once=cycles == 1, max_cycles=cycles)
        status, code, blocked_campaigns = _classify_supervisor_result(
            "run", result
        )
    else:
        raise ComputeRuntimeError("WORKER_COMMAND_INVALID")

    envelope = {
        "schema_version": "1.0",
        "worker_status": status if status in {"NO_WORK", "FAILED_RETRYABLE"} else ("COMPLETED" if code == 0 else "BLOCKED"),
        "worker_reason": status,
        "blocked_campaigns": blocked_campaigns,
        "command": args.command,
        "compute": {
            **profile,
            "device_policy": resolution,
        },
        "supervisor_result": result,
        "limitations": [
            "This invocation is finite; a scheduler must start subsequent cycles.",
            "This worker does not create governance approvals or freeze research protocols.",
            "A successful worker run does not imply clinical validity or clinical authorization.",
        ],
    }
    _emit(envelope, args.report_json)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run one finite, policy-gated OncoPrecision research worker cycle."
    )
    parser.add_argument("command", choices=("probe", "preflight", "run"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--allow-cpu-fallback", action="store_true")
    parser.add_argument("--cpu-threads", type=int)
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument("--report-json", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "probe":
            if args.device == "cpu":
                apply_device_policy("cpu", cpu_threads=args.cpu_threads)
            profile = probe_compute()
            resolution = resolve_device_policy(
                args.device, profile, allow_cpu_fallback=args.allow_cpu_fallback
            )
            _emit({"compute": profile, "device_policy": resolution}, args.report_json)
            return 0
        if args.config is None:
            parser.error("--config is required for preflight and run")
        return _run(args)
    except (ComputeRuntimeError, OSError, ValueError, TypeError, RuntimeError) as exc:
        payload = {
            "schema_version": "1.0",
            "worker_status": "BLOCKED",
            "reason_code": str(exc)[:160] or type(exc).__name__,
            "training_started": False,
            "clinical_deployment": "BLOCKED",
        }
        _emit(payload, args.report_json)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
