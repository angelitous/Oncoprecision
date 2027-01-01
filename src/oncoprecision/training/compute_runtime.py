"""Portable compute discovery and explicit CPU/CUDA policy for ARTOS workers.

This module probes accelerators lazily. Call apply_device_policy() before importing
any task trainer or PyTorch so CPU policy cannot be applied too late.
"""
from __future__ import annotations

import multiprocessing
import os
from pathlib import Path
import platform
import shutil
import sys
from typing import Any


class ComputeRuntimeError(RuntimeError):
    """Raised when the requested worker compute policy cannot be met."""


def apply_device_policy(policy: str = "auto", *, cpu_threads: int | None = None) -> None:
    """Apply device visibility before a trainer imports torch."""
    normalized = str(policy).strip().lower()
    if normalized not in {"auto", "cpu", "cuda"}:
        raise ComputeRuntimeError("COMPUTE_DEVICE_POLICY_INVALID")
    os.environ["ONCOPRECISION_ACCELERATOR_POLICY"] = normalized
    torch_loaded = "torch" in sys.modules
    if normalized == "cpu":
        if torch_loaded:
            torch = sys.modules["torch"]
            try:
                if torch.cuda.is_initialized():
                    raise ComputeRuntimeError("COMPUTE_POLICY_SET_AFTER_CUDA_INITIALIZATION")
            except AttributeError:
                pass
            if getattr(torch.cuda, "is_available", lambda: False)():
                raise ComputeRuntimeError("COMPUTE_POLICY_SET_AFTER_TORCH_IMPORT")
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
    elif normalized == "cuda":
        if torch_loaded:
            torch = sys.modules["torch"]
            if not getattr(torch.cuda, "is_available", lambda: False)():
                raise ComputeRuntimeError("CUDA_REQUESTED_BUT_UNAVAILABLE")
        else:
            try:
                import torch
            except ImportError as exc:
                raise ComputeRuntimeError("CUDA_REQUESTED_BUT_PYTORCH_MISSING") from exc
            if not torch.cuda.is_available():
                raise ComputeRuntimeError("CUDA_REQUESTED_BUT_UNAVAILABLE")
    if cpu_threads is not None:
        if isinstance(cpu_threads, bool) or not isinstance(cpu_threads, int) or cpu_threads < 1:
            raise ComputeRuntimeError("COMPUTE_CPU_THREAD_COUNT_INVALID")
        os.environ["OMP_NUM_THREADS"] = str(cpu_threads)
        os.environ["MKL_NUM_THREADS"] = str(cpu_threads)
        os.environ["OPENBLAS_NUM_THREADS"] = str(cpu_threads)


def _memory_bytes() -> int | None:
    try:
        import psutil  # type: ignore[import-not-found]
        return int(psutil.virtual_memory().total)
    except ImportError:
        pass
    if hasattr(os, "sysconf"):
        try:
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
        except (OSError, ValueError):
            return None
    return None


def probe_compute(*, workspace: str | Path | None = None) -> dict[str, Any]:
    """Return a privacy-minimized, JSON-safe description of actual compute."""
    cuda: dict[str, Any] = {"available": False, "devices": []}
    torch_info: dict[str, Any] = {"available": False, "version": None}
    try:
        import torch
        torch_info = {
            "available": True,
            "version": str(torch.__version__),
            "cuda_runtime": str(torch.version.cuda) if torch.version.cuda else None,
        }
        if torch.cuda.is_available():
            cuda["available"] = True
            for index in range(torch.cuda.device_count()):
                properties = torch.cuda.get_device_properties(index)
                cuda["devices"].append({
                    "index": index,
                    "name": str(properties.name),
                    "total_memory_bytes": int(properties.total_memory),
                    "multiprocessor_count": int(getattr(properties, "multi_processor_count", 0)),
                })
    except ImportError:
        pass
    except (RuntimeError, OSError) as exc:
        cuda["probe_error"] = type(exc).__name__

    mps_available = False
    if torch_info["available"]:
        try:
            mps_available = bool(torch.backends.mps.is_available())
        except (AttributeError, RuntimeError):
            mps_available = False

    # The current training adapters support the explicit CPU/CUDA contract.
    # MPS availability is reported separately and is not claimed as selected.
    selected = "cuda" if cuda["available"] else "cpu"
    disk = None
    if workspace is not None:
        try:
            usage = shutil.disk_usage(Path(workspace).expanduser().resolve())
            disk = {
                "total_bytes": int(usage.total),
                "free_bytes": int(usage.free),
            }
        except OSError:
            disk = {"available": False}

    return {
        "schema_version": "1.0",
        "runtime": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "host": {
            "cpu_count": multiprocessing.cpu_count(),
            "memory_bytes": _memory_bytes(),
            "disk": disk,
        },
        "pytorch": torch_info,
        "accelerators": {
            "cuda": cuda,
            "mps_available": mps_available,
        },
        "selected_default_device": selected,
        "policy": os.environ.get("ONCOPRECISION_ACCELERATOR_POLICY", "auto"),
    }


def resolve_device_policy(
    requested: str,
    profile: dict[str, Any],
    *,
    allow_cpu_fallback: bool = True,
) -> dict[str, str]:
    """Resolve requested device to the actual available device without guessing."""
    requested = str(requested).strip().lower()
    if requested not in {"auto", "cpu", "cuda"}:
        raise ComputeRuntimeError("COMPUTE_DEVICE_POLICY_INVALID")
    cuda_available = bool(profile.get("accelerators", {}).get("cuda", {}).get("available"))
    if requested == "cuda":
        if cuda_available:
            return {"requested": requested, "selected": "cuda", "reason": "CUDA_AVAILABLE"}
        if allow_cpu_fallback:
            return {"requested": requested, "selected": "cpu", "reason": "CUDA_UNAVAILABLE_CPU_FALLBACK"}
        raise ComputeRuntimeError("CUDA_REQUESTED_BUT_UNAVAILABLE")
    if requested == "cpu":
        return {"requested": requested, "selected": "cpu", "reason": "CPU_EXPLICITLY_REQUESTED"}
    return {
        "requested": requested,
        "selected": "cuda" if cuda_available else "cpu",
        "reason": "CUDA_AVAILABLE" if cuda_available else "CPU_FALLBACK_NO_CUDA",
    }
