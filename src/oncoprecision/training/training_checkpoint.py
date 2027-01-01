"""Atomic, identity-bound full-state checkpoints for preemptible PyTorch runs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import random
import tempfile
from typing import Any, Callable, Mapping

import numpy as np


CHECKPOINT_SCHEMA_VERSION = "1.0"
CHECKPOINT_CONTRACT = "oncoprecision-full-state-checkpoint-v1"


class TrainingCheckpointError(ValueError):
    """Checkpoint cannot be safely resumed."""


_CHECKPOINT_PERSISTENCE_CALLBACK: Callable[[Path], None] | None = None


def set_checkpoint_persistence_callback(
    callback: Callable[[Path], None] | None,
) -> None:
    """Register a backend callback invoked after each atomic checkpoint write.

    Cloud adapters may use this hook to explicitly commit durable storage after
    a checkpoint is closed and fsynced. Passing None disables the callback.
    """
    global _CHECKPOINT_PERSISTENCE_CALLBACK
    if callback is not None and not callable(callback):
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_PERSISTENCE_CALLBACK_INVALID")
    _CHECKPOINT_PERSISTENCE_CALLBACK = callback


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_identity_sha256(identity: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(identity), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_IDENTITY_INVALID") from exc
    return hashlib.sha256(encoded).hexdigest()


def _tuple_tree(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_tuple_tree(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_tuple_tree(item) for item in value)
    return value


def _rng_payload(torch: Any, sampler_generator: Any | None) -> dict[str, Any]:
    numpy_state = np.random.get_state()
    payload: dict[str, Any] = {
        "python": random.getstate(),
        "numpy": {
            "bit_generator": str(numpy_state[0]),
            "state": [int(value) for value in numpy_state[1].tolist()],
            "position": int(numpy_state[2]),
            "has_gauss": int(numpy_state[3]),
            "cached_gaussian": float(numpy_state[4]),
        },
        "torch_cpu": torch.get_rng_state(),
        "torch_cuda": (
            torch.cuda.get_rng_state_all()
            if torch.cuda.is_available() else []
        ),
    }
    if sampler_generator is not None:
        payload["sampler_generator"] = sampler_generator.get_state()
    return payload


def save_training_checkpoint(
    path: str | Path,
    *,
    torch: Any,
    identity: Mapping[str, Any],
    model: Any,
    optimizer: Any,
    scheduler: Any | None,
    completed_epoch: int,
    global_step: int,
    best_metric: float,
    best_epoch: int,
    stale_epochs: int,
    history: list[dict[str, Any]],
    best_model_state: Mapping[str, Any] | None = None,
    sampler_generator: Any | None = None,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """Persist a full continuation snapshot using temp-write/fsync/atomic replace."""
    if completed_epoch < 0 or global_step < 0 or best_epoch < 0 or stale_epochs < 0:
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_COUNTER_INVALID")
    destination = Path(path).expanduser().absolute()
    if destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents):
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_PATH_SYMLINK_REJECTED")
    destination.parent.mkdir(parents=True, exist_ok=True)
    identity_payload = dict(identity)
    identity_sha256 = canonical_identity_sha256(identity_payload)
    payload = {
        "checkpoint_contract": CHECKPOINT_CONTRACT,
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "identity": identity_payload,
        "identity_sha256": identity_sha256,
        "completed_epoch": int(completed_epoch),
        "global_step": int(global_step),
        "best_metric": float(best_metric),
        "best_epoch": int(best_epoch),
        "stale_epochs": int(stale_epochs),
        "history": list(history),
        "model_state_dict": model.state_dict(),
        "optimizer_state_dict": optimizer.state_dict(),
        "scheduler_state_dict": scheduler.state_dict() if scheduler is not None else None,
        "best_model_state_dict": dict(best_model_state) if best_model_state is not None else None,
        "rng_state": _rng_payload(torch, sampler_generator),
        "extra": dict(extra or {}),
    }
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            torch.save(payload, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        try:
            directory_fd = os.open(destination.parent, getattr(os, "O_DIRECTORY", 0) | os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except (OSError, AttributeError):
            # Windows does not expose O_DIRECTORY; the file itself is already fsynced.
            pass
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    digest = _sha256_file(destination)
    callback = _CHECKPOINT_PERSISTENCE_CALLBACK
    if callback is not None:
        try:
            callback(destination)
        except Exception as exc:
            raise TrainingCheckpointError(
                "TRAINING_CHECKPOINT_PERSISTENCE_CALLBACK_FAILED"
            ) from exc
    return digest


def restore_training_checkpoint(
    path: str | Path,
    *,
    torch: Any,
    expected_identity: Mapping[str, Any],
    model: Any,
    optimizer: Any,
    scheduler: Any | None,
    sampler_generator: Any | None = None,
) -> dict[str, Any]:
    """Restore only after the serialized identity exactly matches the new run."""
    requested_source = Path(path).expanduser().absolute()
    if requested_source.is_symlink() or any(parent.is_symlink() for parent in requested_source.parents):
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_PATH_SYMLINK_REJECTED")
    source = requested_source.resolve(strict=True)
    if not source.is_file():
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_FILE_INVALID")
    try:
        checkpoint = torch.load(source, map_location="cpu", weights_only=True)
    except Exception as exc:
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_DESERIALIZATION_FAILED") from exc
    if (
        not isinstance(checkpoint, dict)
        or checkpoint.get("checkpoint_contract") != CHECKPOINT_CONTRACT
        or checkpoint.get("schema_version") != CHECKPOINT_SCHEMA_VERSION
    ):
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_SCHEMA_UNSUPPORTED")
    actual_digest = canonical_identity_sha256(checkpoint.get("identity", {}))
    expected_digest = canonical_identity_sha256(expected_identity)
    if actual_digest != checkpoint.get("identity_sha256") or actual_digest != expected_digest:
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_IDENTITY_MISMATCH")

    required = (
        "completed_epoch", "global_step", "best_metric", "best_epoch",
        "stale_epochs", "history", "model_state_dict", "optimizer_state_dict", "rng_state",
    )
    if any(name not in checkpoint for name in required):
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_FIELDS_MISSING")
    model.load_state_dict(checkpoint["model_state_dict"])
    optimizer.load_state_dict(checkpoint["optimizer_state_dict"])
    if scheduler is not None:
        scheduler_state = checkpoint.get("scheduler_state_dict")
        if scheduler_state is None:
            raise TrainingCheckpointError("TRAINING_CHECKPOINT_SCHEDULER_STATE_MISSING")
        scheduler.load_state_dict(scheduler_state)

    rng_state = checkpoint["rng_state"]
    try:
        random.setstate(_tuple_tree(rng_state["python"]))
        numpy_state = rng_state["numpy"]
        np.random.set_state((
            str(numpy_state["bit_generator"]),
            np.asarray(numpy_state["state"], dtype=np.uint32),
            int(numpy_state["position"]),
            int(numpy_state["has_gauss"]),
            float(numpy_state["cached_gaussian"]),
        ))
        torch.set_rng_state(rng_state["torch_cpu"])
        cuda_states = rng_state.get("torch_cuda", [])
        if torch.cuda.is_available() and cuda_states:
            if len(cuda_states) == torch.cuda.device_count():
                torch.cuda.set_rng_state_all(cuda_states)
        if sampler_generator is not None and "sampler_generator" in rng_state:
            sampler_generator.set_state(rng_state["sampler_generator"])
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        raise TrainingCheckpointError("TRAINING_CHECKPOINT_RNG_STATE_INVALID") from exc

    return {
        "completed_epoch": int(checkpoint["completed_epoch"]),
        "global_step": int(checkpoint["global_step"]),
        "best_metric": float(checkpoint["best_metric"]),
        "best_epoch": int(checkpoint["best_epoch"]),
        "stale_epochs": int(checkpoint["stale_epochs"]),
        "history": list(checkpoint["history"]),
        "best_model_state_dict": checkpoint.get("best_model_state_dict"),
        "extra": dict(checkpoint.get("extra") or {}),
        "checkpoint_sha256": _sha256_file(source),
    }
