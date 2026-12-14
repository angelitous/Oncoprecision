"""Idempotent Module 04 -> Module 05 experiment-registry outbox adapter.

This module creates a verifiable local event. A live Module 05 registry client
must explicitly implement register_experiment(event); no network client is
invented or silently assumed here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from bcqe.schema_validation import validate_contract

EXPERIMENT_EVENT_SCHEMA = "OP-EXPERIMENT-INGEST-1.0.0"
VALID_TASK_IDS = {
    "TC04-BCQE-001", "TC04-FCM-001", "TC04-TSEG-001",
    "TC04-DENS-001", "TC04-NVCE-001", "TC04-MLLE-001",
}


class Module05RegistryClient(Protocol):
    privacy_scope: str

    def register_experiment(self, event: dict[str, Any]) -> dict[str, Any]:
        """Register an immutable event in a local restricted registry."""
        ...


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical_hash(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return _sha256_bytes(raw)


def _read_result(path: Path) -> tuple[dict[str, Any], str]:
    if not path.is_file():
        raise FileNotFoundError(f"TC04 result not found: {path}")
    raw = path.read_bytes()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid result JSON: {path.name}") from exc

    # Enforce the same result contract at the Module 05 boundary that the
    # producing module advertises. This prevents partial/legacy envelopes
    # from silently entering an experiment event.
    validate_contract(obj, "tissue-characterization-result.schema.json")

    required = {"contract_id", "task_id", "run_id", "status", "dataset", "provenance", "artifacts"}
    missing = required - set(obj)
    if missing:
        raise ValueError(f"Result missing fields {sorted(missing)}: {path.name}")
    if obj["contract_id"] != "OP-TC04" or obj["task_id"] not in VALID_TASK_IDS:
        raise ValueError(f"Unexpected contract/task in {path.name}")
    if not obj.get("provenance", {}).get("code_commit") or not obj.get("provenance", {}).get("config_sha256"):
        raise ValueError(f"Missing code/config provenance in {path.name}")
    subject = obj.get("identifiers", {}).get("subject_key", "")
    if not isinstance(subject, str) or not subject or re.fullmatch(r"\d{6}", subject):
        raise ValueError(f"Subject key is absent or resembles a direct Mammo-MX identifier in {path.name}")
    return obj, _sha256_bytes(raw)


def build_experiment_event(result_paths: list[str | Path],
                           run_context: dict[str, Any]) -> dict[str, Any]:
    """Build a content-addressed, idempotent event from one or more TC04 task results."""
    if not result_paths:
        raise ValueError("At least one result.json path is required.")
    required_context = {"dataset_id", "dataset_version", "code_commit", "environment_id", "split_manifest_sha256"}
    missing = required_context - set(run_context)
    if missing:
        raise ValueError(f"run_context missing {sorted(missing)}")

    rows = []
    for p in result_paths:
        path = Path(p)
        result, result_sha = _read_result(path)
        if result["dataset"]["dataset_id"] != run_context["dataset_id"]:
            raise ValueError("Mixed dataset_id values within a single experiment event.")
        if result["dataset"]["dataset_version"] != run_context["dataset_version"]:
            raise ValueError("Mixed dataset_version values within a single experiment event.")
        if result["provenance"]["code_commit"] != run_context["code_commit"]:
            raise ValueError("Mixed code commits within a single experiment event.")
        artifacts = {}
        for name, value in result.get("artifacts", {}).items():
            if not isinstance(value, dict):
                continue
            for key, ref in value.items():
                if key.endswith("_ref") and isinstance(ref, str):
                    target = path.parent / ref
                    if not target.is_file():
                        raise FileNotFoundError(f"Referenced artifact missing: {target.name}")
                    artifacts[f"{name}.{key}"] = {
                        "path": str(target.relative_to(path.parent)),
                        "sha256": _sha256_bytes(target.read_bytes()),
                    }
        rows.append({
            "task_id": result["task_id"],
            "method_id": result.get("method_id"),
            "run_id": result["run_id"],
            "status": result["status"],
            "image_key": result.get("identifiers", {}).get("image_key"),
            "subject_key": result.get("identifiers", {}).get("subject_key"),
            "result_ref": path.name,
            "result_sha256": result_sha,
            "config_sha256": result["provenance"]["config_sha256"],
            "model_sha256": result["provenance"].get("model_sha256"),
            "dataset_split": result.get("dataset", {}).get("split"),
            "reference_kind": result.get("reference", {}).get("kind"),
            "evaluation_scope": result.get("evaluation", {}).get("scope"),
            "artifacts": artifacts,
        })
    rows.sort(key=lambda x: (x["task_id"], str(x["subject_key"]), str(x["image_key"]), x["result_sha256"]))
    identity_payload = {
        "event_schema": EXPERIMENT_EVENT_SCHEMA,
        "source_module": "04",
        "target_module": "05",
        "dataset_id": run_context["dataset_id"],
        "dataset_version": run_context["dataset_version"],
        "code_commit": run_context["code_commit"],
        "environment_id": run_context["environment_id"],
        "split_manifest_sha256": run_context["split_manifest_sha256"],
        "task_results": rows,
    }
    identity_hash = _canonical_hash(identity_payload)
    event = {
        "event_schema": EXPERIMENT_EVENT_SCHEMA,
        "event_type": "experiment.run.completed",
        "source_module": "04",
        "target_module": "05",
        "idempotency_key": identity_hash,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "payload": {
            "experiment_id": f"OP-TC04-{identity_hash[:20]}",
            "contract_id": "OP-TC04",
            "contract_version": "0.1.0",
            "dataset_id": run_context["dataset_id"],
            "dataset_version": run_context["dataset_version"],
            "code_commit": run_context["code_commit"],
            "environment_id": run_context["environment_id"],
            "split_manifest_sha256": run_context["split_manifest_sha256"],
            "task_ids": sorted({x["task_id"] for x in rows}),
            "result_count": len(rows),
            "task_results": rows,
        },
    }
    validate_contract(event, "experiment-registry-ingest.v1.schema.json")
    return event


def write_outbox_event(event: dict[str, Any], output_root: str | Path) -> Path:
    """Validate and atomically persist one content-addressed registry event."""
    validate_contract(event, "experiment-registry-ingest.v1.schema.json")
    outbox = Path(output_root) / "module05_outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    key = str(event.get("idempotency_key", ""))
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("Event idempotency_key must be SHA-256.")
    target = outbox / f"{key}.json"
    encoded = json.dumps(event, indent=2, ensure_ascii=False).encode("utf-8")
    if target.exists():
        existing = json.loads(target.read_text(encoding="utf-8"))
        if existing.get("idempotency_key") != key:
            raise RuntimeError("Outbox collision: existing event has a different idempotency key.")
        return target
    temp = target.with_suffix(".json.tmp")
    temp.write_bytes(encoded)
    os.replace(temp, target)
    return target


def register_with_module05(event: dict[str, Any],
                           registry_client: Module05RegistryClient) -> dict[str, Any]:
    """Register through an explicitly local-restricted Module 05 client.

    Events contain stable pseudonymous subject/image keys and artifact hashes.
    They must not be forwarded to a central/cloud registry by this adapter.
    A future central aggregate API needs a separate aggregate-only event contract.
    """
    validate_contract(event, "experiment-registry-ingest.v1.schema.json")
    if getattr(registry_client, "privacy_scope", None) != "LOCAL_RESTRICTED":
        raise PermissionError(
            "Module 05 registration blocked: patient-linked experiment events require "
            "a client declaring privacy_scope='LOCAL_RESTRICTED'."
        )
    register = getattr(registry_client, "register_experiment", None)
    if not callable(register):
        raise TypeError("Module 05 client must implement register_experiment(event).")
    response = register(event)
    if not isinstance(response, dict):
        raise TypeError("Module 05 register_experiment must return a receipt object.")
    validate_contract(response, "tc04-module05-registry-receipt.v1.schema.json")
    if response["idempotency_key"] != event["idempotency_key"]:
        raise ValueError("Module 05 receipt idempotency_key does not match the submitted event.")
    if response["experiment_id"] != event["payload"]["experiment_id"]:
        raise ValueError("Module 05 receipt experiment_id does not match the submitted event.")
    return response
