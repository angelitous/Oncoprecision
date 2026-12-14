"""Ed25519 execution attestations and explicit executor trust policy.

Private signing keys remain external to the repository and run directory. The local
trust store is an administrator-managed trust anchor, not self-enrollment. Attestations
bind a verified run-start event, immutable input snapshot, runner identity and report
payload; verification also checks current revocation state.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from oncoprecision.experiments.registry import canonical_json, canonical_sha256


TRUST_STORE_SCHEMA_VERSION = "1.0"
ATTESTATION_SCHEMA_VERSION = "1.0"
ATTESTATION_ALGORITHM = "Ed25519"
TRUST_STORE_FILENAME = "provenance-trust-store.json"
ATTESTATION_FILENAME = "execution-attestation.json"
TRUST_STORE_ARTIFACT_ID = "provenance-trust-store"
ATTESTATION_ARTIFACT_ID = "execution-attestation"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TRUST_STORE_FIELDS = {"schema_version", "keys"}
_KEY_FIELDS = {
    "key_id", "executor_id", "public_key_pem", "status",
    "not_before_utc", "not_after_utc", "allowed_runner_ids",
}
_ATTESTATION_FIELDS = {
    "schema_version", "algorithm", "key_id", "statement",
    "statement_sha256", "signature_base64",
}
_STATEMENT_FIELDS = {
    "schema_version", "experiment_id", "run_id", "manifest_sha256",
    "bundle_sha256", "execution_context_sha256", "start_event_sha256",
    "input_snapshot_sha256", "executor_id", "executor_key_id",
    "trust_store_sha256", "provenance_nonce", "runner_id", "runner_version",
    "host_class", "runtime", "random_seeds", "started_utc", "finished_utc",
    "attested_utc", "result_report_payload_sha256",
    "output_artifact_set_sha256",
}


class ExecutionProvenanceError(ValueError):
    """Raised when executor identity, trust policy or a signature is invalid."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class ExecutionProvenanceSigner:
    """Loaded Ed25519 signer bound to an explicit trusted executor identity."""

    executor_id: str
    key_id: str
    trust_store_sha256: str
    private_key: Ed25519PrivateKey


def _aware_timestamp(value: Any, reason: str) -> datetime:
    if not isinstance(value, str):
        raise ExecutionProvenanceError(reason)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExecutionProvenanceError(reason) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ExecutionProvenanceError(reason)
    return parsed.astimezone(timezone.utc)


def _strict_object(raw: bytes, reason: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ExecutionProvenanceError(reason)
            result[key] = value
        return result

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ExecutionProvenanceError(reason)
            ),
        )
    except ExecutionProvenanceError:
        raise
    except (UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ExecutionProvenanceError(reason) from exc
    if not isinstance(value, dict):
        raise ExecutionProvenanceError(reason)
    return value


def _read_regular_file(path: str | Path, reason: str) -> tuple[Path, bytes]:
    candidate = Path(path).expanduser().absolute()
    if any(part.is_symlink() for part in (candidate, *candidate.parents)):
        raise ExecutionProvenanceError(reason)
    try:
        resolved = candidate.resolve(strict=True)
        metadata = resolved.stat(follow_symlinks=False)
        if not stat.S_ISREG(metadata.st_mode):
            raise ExecutionProvenanceError(reason)
        return resolved, resolved.read_bytes()
    except ExecutionProvenanceError:
        raise
    except OSError as exc:
        raise ExecutionProvenanceError(reason) from exc



def _ensure_trust_store_permissions(path: Path) -> None:
    """The public trust anchor must not be writable by group or other POSIX users."""
    if os.name == "posix":
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError as exc:
            raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_FILE_INVALID") from exc
        if mode & 0o022:
            raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_PERMISSIONS_INVALID")


def _raw_public_key(public_key: Ed25519PublicKey) -> bytes:
    return public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def _public_key_id(public_key: Ed25519PublicKey) -> str:
    return hashlib.sha256(_raw_public_key(public_key)).hexdigest()


def _load_public_key(pem_value: Any) -> Ed25519PublicKey:
    if not isinstance(pem_value, str) or not pem_value:
        raise ExecutionProvenanceError("PROVENANCE_PUBLIC_KEY_INVALID")
    try:
        loaded = serialization.load_pem_public_key(pem_value.encode("ascii"))
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ExecutionProvenanceError("PROVENANCE_PUBLIC_KEY_INVALID") from exc
    if not isinstance(loaded, Ed25519PublicKey):
        raise ExecutionProvenanceError("PROVENANCE_PUBLIC_KEY_ALGORITHM_INVALID")
    return loaded


def _validate_key_record(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict) or set(record) != _KEY_FIELDS:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_SCHEMA_INVALID")
    key_id = record["key_id"]
    executor_id = record["executor_id"]
    status = record["status"]
    allowed = record["allowed_runner_ids"]
    if (
        not isinstance(key_id, str) or not _SHA256_RE.fullmatch(key_id)
        or not isinstance(executor_id, str) or not _SLUG_RE.fullmatch(executor_id)
        or not isinstance(status, str) or status not in {"TRUSTED", "REVOKED"}
        or not isinstance(allowed, list) or not allowed
        or any(not isinstance(item, str) or not _SLUG_RE.fullmatch(item) for item in allowed)
        or len(allowed) != len(set(allowed))
    ):
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_SCHEMA_INVALID")
    public_key = _load_public_key(record["public_key_pem"])
    if _public_key_id(public_key) != key_id:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_FINGERPRINT_MISMATCH")
    not_before = _aware_timestamp(record["not_before_utc"], "PROVENANCE_TRUST_KEY_VALIDITY_INVALID")
    not_after_raw = record["not_after_utc"]
    not_after = (
        None if not_after_raw is None
        else _aware_timestamp(not_after_raw, "PROVENANCE_TRUST_KEY_VALIDITY_INVALID")
    )
    if not_after is not None and not_after <= not_before:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_VALIDITY_INVALID")
    return {
        **record,
        "_public_key": public_key,
        "_not_before": not_before,
        "_not_after": not_after,
    }


def _parse_trust_store(raw: bytes) -> dict[str, Any]:
    value = _strict_object(raw, "PROVENANCE_TRUST_STORE_JSON_INVALID")
    if set(value) != _TRUST_STORE_FIELDS or value.get("schema_version") != TRUST_STORE_SCHEMA_VERSION:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_SCHEMA_INVALID")
    keys = value.get("keys")
    if not isinstance(keys, list):
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_SCHEMA_INVALID")
    validated: dict[str, dict[str, Any]] = {}
    previous_id: str | None = None
    for item in keys:
        record = _validate_key_record(item)
        key_id = record["key_id"]
        if key_id in validated or previous_id is not None and key_id <= previous_id:
            raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_KEY_ORDER_INVALID")
        validated[key_id] = record
        previous_id = key_id
    return {"schema_version": TRUST_STORE_SCHEMA_VERSION, "keys": validated}


def _write_json_exclusive(path: Path, payload: dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    descriptor = -1
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        if os.name == "posix":
            os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() or path.is_symlink():
            raise ExecutionProvenanceError("PROVENANCE_OUTPUT_ALREADY_EXISTS")
        os.replace(temporary, path)
        temporary = None
        if os.name == "posix":
            path.chmod(mode)
    except ExecutionProvenanceError:
        raise
    except OSError as exc:
        raise ExecutionProvenanceError("PROVENANCE_OUTPUT_WRITE_FAILED") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def generate_executor_keypair(
    *,
    private_key_path: str | Path,
    public_key_path: str | Path,
    passphrase: str | None = None,
) -> dict[str, str]:
    """Generate Ed25519 keys without overwriting files; private key is owner-only on POSIX."""
    private_path = Path(private_key_path).expanduser().absolute()
    public_path = Path(public_key_path).expanduser().absolute()
    if (
        private_path == public_path
        or private_path.exists() or private_path.is_symlink()
        or public_path.exists() or public_path.is_symlink()
    ):
        raise ExecutionProvenanceError("PROVENANCE_KEY_OUTPUT_ALREADY_EXISTS")
    if passphrase is not None and (not isinstance(passphrase, str) or len(passphrase) < 12):
        raise ExecutionProvenanceError("PROVENANCE_KEY_PASSPHRASE_TOO_SHORT")
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    encryption = (
        serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
        if passphrase is not None else serialization.NoEncryption()
    )
    private_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=encryption,
    )
    public_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_created = False
    public_created = False
    try:
        private_path.parent.mkdir(parents=True, exist_ok=True)
        public_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        descriptor = os.open(private_path, flags, 0o600)
        private_created = True
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(private_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix":
            private_path.chmod(0o600)
        descriptor = os.open(public_path, flags, 0o644)
        public_created = True
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(public_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix":
            public_path.chmod(0o644)
    except OSError as exc:
        if private_created:
            private_path.unlink(missing_ok=True)
        if public_created:
            public_path.unlink(missing_ok=True)
        raise ExecutionProvenanceError("PROVENANCE_KEY_OUTPUT_WRITE_FAILED") from exc
    return {
        "key_id": _public_key_id(public_key),
        "algorithm": ATTESTATION_ALGORITHM,
        "private_key_file": private_path.name,
        "public_key_file": public_path.name,
        "private_key_encrypted": "true" if passphrase is not None else "false",
    }


def trust_executor_key(
    *,
    public_key_path: str | Path,
    trust_store_path: str | Path,
    executor_id: str,
    allowed_runner_ids: list[str],
    not_before_utc: str | None = None,
    not_after_utc: str | None = None,
) -> dict[str, str]:
    """Add one public key to an explicitly administered local trust store."""
    if not isinstance(executor_id, str) or not _SLUG_RE.fullmatch(executor_id):
        raise ExecutionProvenanceError("PROVENANCE_EXECUTOR_ID_INVALID")
    if (
        not isinstance(allowed_runner_ids, list) or not allowed_runner_ids
        or any(not isinstance(item, str) or not _SLUG_RE.fullmatch(item) for item in allowed_runner_ids)
        or len(allowed_runner_ids) != len(set(allowed_runner_ids))
    ):
        raise ExecutionProvenanceError("PROVENANCE_ALLOWED_RUNNERS_INVALID")
    _, public_bytes = _read_regular_file(public_key_path, "PROVENANCE_PUBLIC_KEY_FILE_INVALID")
    try:
        public_key = serialization.load_pem_public_key(public_bytes)
    except (ValueError, TypeError) as exc:
        raise ExecutionProvenanceError("PROVENANCE_PUBLIC_KEY_INVALID") from exc
    if not isinstance(public_key, Ed25519PublicKey):
        raise ExecutionProvenanceError("PROVENANCE_PUBLIC_KEY_ALGORITHM_INVALID")
    key_id = _public_key_id(public_key)
    pem_value = public_bytes.decode("ascii")
    now = datetime.now(timezone.utc).isoformat()
    not_before = not_before_utc or now
    before_dt = _aware_timestamp(not_before, "PROVENANCE_TRUST_KEY_VALIDITY_INVALID")
    not_after_dt = (
        None if not_after_utc is None
        else _aware_timestamp(not_after_utc, "PROVENANCE_TRUST_KEY_VALIDITY_INVALID")
    )
    if not_after_dt is not None and not_after_dt <= before_dt:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_VALIDITY_INVALID")

    store_path = Path(trust_store_path).expanduser().absolute()
    if store_path.is_symlink():
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_FILE_INVALID")
    if store_path.exists():
        store_path, raw = _read_regular_file(store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID")
        _ensure_trust_store_permissions(store_path)
        store = _parse_trust_store(raw)
    else:
        store = {"schema_version": TRUST_STORE_SCHEMA_VERSION, "keys": {}}
    if key_id in store["keys"]:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_ALREADY_EXISTS")
    record = {
        "key_id": key_id,
        "executor_id": executor_id,
        "public_key_pem": pem_value,
        "status": "TRUSTED",
        "not_before_utc": before_dt.isoformat(),
        "not_after_utc": None if not_after_dt is None else not_after_dt.isoformat(),
        "allowed_runner_ids": sorted(allowed_runner_ids),
    }
    _validate_key_record(record)
    records = [
        {key: value for key, value in item.items() if not key.startswith("_")}
        for item in store["keys"].values()
    ]
    records.append(record)
    records.sort(key=lambda item: item["key_id"])
    output = {"schema_version": TRUST_STORE_SCHEMA_VERSION, "keys": records}
    if store_path.exists():
        _write_json_replace(store_path, output)
    else:
        _write_json_exclusive(store_path, output)
    _, written = _read_regular_file(store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID")
    return {"key_id": key_id, "trust_store_sha256": hashlib.sha256(written).hexdigest()}


def revoke_executor_key(
    *,
    trust_store_path: str | Path,
    key_id: str,
) -> dict[str, str]:
    """Mark a trusted executor key as revoked; revoked keys fail current verification."""
    if not isinstance(key_id, str) or not _SHA256_RE.fullmatch(key_id):
        raise ExecutionProvenanceError("PROVENANCE_KEY_ID_INVALID")
    store_path, raw = _read_regular_file(
        trust_store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID"
    )
    _ensure_trust_store_permissions(store_path)
    store = _parse_trust_store(raw)
    record = store["keys"].get(key_id)
    if record is None:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_KEY_NOT_FOUND")
    serialized = [
        {
            key: value
            for key, value in item.items()
            if not key.startswith("_")
        }
        for item in store["keys"].values()
    ]
    for item in serialized:
        if item["key_id"] == key_id:
            item["status"] = "REVOKED"
    serialized.sort(key=lambda item: item["key_id"])
    _write_json_replace(
        store_path,
        {"schema_version": TRUST_STORE_SCHEMA_VERSION, "keys": serialized},
    )
    _, written = _read_regular_file(store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID")
    return {"key_id": key_id, "trust_store_sha256": hashlib.sha256(written).hexdigest()}


def _write_json_replace(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    descriptor = -1
    temporary: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        if os.name == "posix":
            path.chmod(0o600)
    except OSError as exc:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_WRITE_FAILED") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_execution_signer(
    *,
    private_key_path: str | Path,
    trust_store_path: str | Path,
    executor_id: str,
    runner_id: str,
    passphrase: str | None = None,
) -> ExecutionProvenanceSigner:
    """Load a key only when its public fingerprint is trusted for this executor/runner."""
    if not isinstance(executor_id, str) or not _SLUG_RE.fullmatch(executor_id):
        raise ExecutionProvenanceError("PROVENANCE_EXECUTOR_ID_INVALID")
    if not isinstance(runner_id, str) or not _SLUG_RE.fullmatch(runner_id):
        raise ExecutionProvenanceError("PROVENANCE_RUNNER_ID_INVALID")
    private_path, private_bytes = _read_regular_file(
        private_key_path, "PROVENANCE_PRIVATE_KEY_FILE_INVALID"
    )
    if os.name == "posix":
        mode = stat.S_IMODE(private_path.stat().st_mode)
        if mode & 0o077:
            raise ExecutionProvenanceError("PROVENANCE_PRIVATE_KEY_PERMISSIONS_INVALID")
    try:
        password = None if passphrase is None else passphrase.encode("utf-8")
        private_key = serialization.load_pem_private_key(private_bytes, password=password)
    except (ValueError, TypeError) as exc:
        raise ExecutionProvenanceError("PROVENANCE_PRIVATE_KEY_INVALID") from exc
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ExecutionProvenanceError("PROVENANCE_PRIVATE_KEY_ALGORITHM_INVALID")
    key_id = _public_key_id(private_key.public_key())
    store_path, store_bytes = _read_regular_file(
        trust_store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID"
    )
    _ensure_trust_store_permissions(store_path)
    store = _parse_trust_store(store_bytes)
    record = store["keys"].get(key_id)
    if record is None:
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_KEY_NOT_TRUSTED")
    if record["status"] != "TRUSTED":
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_KEY_REVOKED")
    if record["executor_id"] != executor_id or runner_id not in record["allowed_runner_ids"]:
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_IDENTITY_MISMATCH")
    now = datetime.now(timezone.utc)
    if now < record["_not_before"] or (
        record["_not_after"] is not None and now >= record["_not_after"]
    ):
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_KEY_OUTSIDE_VALIDITY")
    if _raw_public_key(record["_public_key"]) != _raw_public_key(private_key.public_key()):
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_KEY_FINGERPRINT_MISMATCH")
    return ExecutionProvenanceSigner(
        executor_id=executor_id,
        key_id=key_id,
        trust_store_sha256=hashlib.sha256(store_bytes).hexdigest(),
        private_key=private_key,
    )


def _write_bytes_exclusive(path: Path, raw: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = -1
    temporary: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        if os.name == "posix":
            os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() or path.is_symlink():
            raise ExecutionProvenanceError("PROVENANCE_OUTPUT_ALREADY_EXISTS")
        os.replace(temporary, path)
        temporary = None
        if os.name == "posix":
            path.chmod(mode)
    except ExecutionProvenanceError:
        raise
    except OSError as exc:
        raise ExecutionProvenanceError("PROVENANCE_OUTPUT_WRITE_FAILED") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def snapshot_trust_store(
    *,
    trust_store_path: str | Path,
    signer: ExecutionProvenanceSigner,
    destination: str | Path,
) -> dict[str, str]:
    """Copy the exact public trust policy used to authorize the signing key into the run."""
    trust_store_file, raw = _read_regular_file(
        trust_store_path, "PROVENANCE_TRUST_STORE_FILE_INVALID"
    )
    _ensure_trust_store_permissions(trust_store_file)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != signer.trust_store_sha256:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_CHANGED_BEFORE_START")
    payload = _parse_trust_store(raw)
    record = payload["keys"].get(signer.key_id)
    if record is None or record["status"] != "TRUSTED":
        raise ExecutionProvenanceError("PROVENANCE_SIGNING_KEY_REVOKED")
    destination_path = Path(destination).expanduser().absolute()
    _write_bytes_exclusive(destination_path, raw)
    _, copied = _read_regular_file(destination_path, "PROVENANCE_TRUST_STORE_FILE_INVALID")
    copied_digest = hashlib.sha256(copied).hexdigest()
    if copied_digest != digest:
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_SNAPSHOT_MISMATCH")
    return {"trust_store_sha256": digest, "byte_size": str(len(copied))}


def _artifact_set_sha256(artifacts: list[dict[str, Any]]) -> str:
    return canonical_sha256(artifacts)


def create_execution_attestation(
    *,
    signer: ExecutionProvenanceSigner,
    manifest: Any,
    bundle_receipt: dict[str, Any],
    start_receipt: dict[str, Any],
    start_event_sha256: str,
    runner_id: str,
    runner_version: str,
    report_payload: dict[str, Any],
    output_artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Sign the canonical report payload and artifact set, excluding the detached envelope."""
    if (
        signer.executor_id != start_receipt.get("executor_id")
        or signer.key_id != start_receipt.get("executor_key_id")
        or signer.trust_store_sha256 != start_receipt.get("trust_store_sha256")
    ):
        raise ExecutionProvenanceError("PROVENANCE_SIGNER_START_RECEIPT_MISMATCH")
    if not isinstance(start_event_sha256, str) or not _SHA256_RE.fullmatch(start_event_sha256):
        raise ExecutionProvenanceError("PROVENANCE_START_EVENT_HASH_INVALID")
    _aware_timestamp(report_payload.get("finished_utc"), "PROVENANCE_FINISHED_TIMESTAMP_INVALID")
    statement = {
        "schema_version": ATTESTATION_SCHEMA_VERSION,
        "experiment_id": manifest.experiment_id,
        "run_id": start_receipt["run_id"],
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": bundle_receipt["bundle_sha256"],
        "execution_context_sha256": start_receipt["execution_context_sha256"],
        "start_event_sha256": start_event_sha256,
        "input_snapshot_sha256": start_receipt["input_snapshot_sha256"],
        "executor_id": signer.executor_id,
        "executor_key_id": signer.key_id,
        "trust_store_sha256": signer.trust_store_sha256,
        "provenance_nonce": start_receipt["provenance_nonce"],
        "runner_id": runner_id,
        "runner_version": runner_version,
        "host_class": start_receipt["host_class"],
        "runtime": manifest.payload["environment"],
        "random_seeds": manifest.payload["random_seeds"],
        "started_utc": start_receipt["started_utc"],
        "finished_utc": report_payload["finished_utc"],
        "attested_utc": datetime.now(timezone.utc).isoformat(),
        "result_report_payload_sha256": canonical_sha256(report_payload),
        "output_artifact_set_sha256": _artifact_set_sha256(output_artifacts),
    }
    if set(statement) != _STATEMENT_FIELDS:
        raise ExecutionProvenanceError("PROVENANCE_STATEMENT_SCHEMA_INVALID")
    statement_digest = canonical_sha256(statement)
    try:
        signature = signer.private_key.sign(canonical_json(statement).encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise ExecutionProvenanceError("PROVENANCE_SIGNATURE_CREATION_FAILED") from exc
    return {
        "schema_version": ATTESTATION_SCHEMA_VERSION,
        "algorithm": ATTESTATION_ALGORITHM,
        "key_id": signer.key_id,
        "statement": statement,
        "statement_sha256": statement_digest,
        "signature_base64": base64.b64encode(signature).decode("ascii"),
    }


def verify_execution_attestation(
    *,
    attestation_path: str | Path,
    trust_store_path: str | Path,
    run_root: str | Path,
    report: dict[str, Any],
    manifest: Any,
    bundle_receipt: dict[str, Any],
    start_receipt: dict[str, Any],
    start_event_sha256: str,
) -> dict[str, str]:
    """Verify report binding, captured trust policy, current revocation and Ed25519 signature."""
    root = Path(run_root).resolve(strict=True)
    attestation_file, raw_envelope = _read_regular_file(
        attestation_path, "PROVENANCE_ATTESTATION_FILE_INVALID"
    )
    try:
        attestation_file.relative_to(root)
    except ValueError as exc:
        raise ExecutionProvenanceError("PROVENANCE_ATTESTATION_OUTSIDE_RUN_ROOT") from exc
    envelope = _strict_object(raw_envelope, "PROVENANCE_ATTESTATION_JSON_INVALID")
    if set(envelope) != _ATTESTATION_FIELDS:
        raise ExecutionProvenanceError("PROVENANCE_ATTESTATION_SCHEMA_INVALID")
    if (
        envelope["schema_version"] != ATTESTATION_SCHEMA_VERSION
        or envelope["algorithm"] != ATTESTATION_ALGORITHM
        or not isinstance(envelope["key_id"], str)
        or not _SHA256_RE.fullmatch(envelope["key_id"])
    ):
        raise ExecutionProvenanceError("PROVENANCE_ATTESTATION_SCHEMA_INVALID")
    statement = envelope["statement"]
    if not isinstance(statement, dict) or set(statement) != _STATEMENT_FIELDS:
        raise ExecutionProvenanceError("PROVENANCE_STATEMENT_SCHEMA_INVALID")
    statement_digest = canonical_sha256(statement)
    if (
        envelope["statement_sha256"] != statement_digest
        or envelope["key_id"] != statement["executor_key_id"]
    ):
        raise ExecutionProvenanceError("PROVENANCE_STATEMENT_HASH_MISMATCH")

    attestation_records = [
        item for item in report.get("artifacts", [])
        if isinstance(item, dict) and item.get("artifact_id") == ATTESTATION_ARTIFACT_ID
    ]
    trust_records = [
        item for item in report.get("artifacts", [])
        if isinstance(item, dict) and item.get("artifact_id") == TRUST_STORE_ARTIFACT_ID
    ]
    if (
        len(attestation_records) != 1
        or attestation_records[0].get("path") != ATTESTATION_FILENAME
        or attestation_records[0].get("sha256") != hashlib.sha256(raw_envelope).hexdigest()
        or len(trust_records) != 1
        or trust_records[0].get("path") != TRUST_STORE_FILENAME
    ):
        raise ExecutionProvenanceError("PROVENANCE_REPORT_ARTIFACT_BINDING_INVALID")
    unsigned_report = dict(report)
    unsigned_report["artifacts"] = [
        item for item in report["artifacts"]
        if item.get("artifact_id") != ATTESTATION_ARTIFACT_ID
    ]
    unsigned_artifacts = unsigned_report["artifacts"]
    if (
        statement["result_report_payload_sha256"] != canonical_sha256(unsigned_report)
        or statement["output_artifact_set_sha256"] != _artifact_set_sha256(unsigned_artifacts)
    ):
        raise ExecutionProvenanceError("PROVENANCE_REPORT_PAYLOAD_MISMATCH")

    trust_snapshot_file = root / TRUST_STORE_FILENAME
    _, trust_snapshot_raw = _read_regular_file(
        trust_snapshot_file, "PROVENANCE_TRUST_STORE_SNAPSHOT_INVALID"
    )
    snapshot_hash = hashlib.sha256(trust_snapshot_raw).hexdigest()
    if (
        snapshot_hash != start_receipt.get("trust_store_sha256")
        or trust_records[0].get("sha256") != snapshot_hash
        or trust_records[0].get("byte_size") != len(trust_snapshot_raw)
    ):
        raise ExecutionProvenanceError("PROVENANCE_TRUST_STORE_SNAPSHOT_MISMATCH")
    historical_store = _parse_trust_store(trust_snapshot_raw)
    historical_key = historical_store["keys"].get(envelope["key_id"])
    if historical_key is None or historical_key["status"] != "TRUSTED":
        raise ExecutionProvenanceError("PROVENANCE_HISTORICAL_KEY_NOT_TRUSTED")

    current_store_path, current_store_raw = _read_regular_file(
        trust_store_path, "PROVENANCE_CURRENT_TRUST_STORE_INVALID"
    )
    try:
        current_store_path.relative_to(root)
    except ValueError:
        pass
    else:
        raise ExecutionProvenanceError("PROVENANCE_CURRENT_TRUST_STORE_INSIDE_RUN_ROOT")
    _ensure_trust_store_permissions(current_store_path)
    current_store = _parse_trust_store(current_store_raw)
    current_key = current_store["keys"].get(envelope["key_id"])
    if current_key is None or current_key["status"] != "TRUSTED":
        raise ExecutionProvenanceError("PROVENANCE_KEY_REVOKED_OR_UNTRUSTED")
    if (
        current_key["executor_id"] != historical_key["executor_id"]
        or _raw_public_key(current_key["_public_key"])
        != _raw_public_key(historical_key["_public_key"])
    ):
        raise ExecutionProvenanceError("PROVENANCE_CURRENT_TRUST_KEY_MISMATCH")

    signed_at = _aware_timestamp(statement["attested_utc"], "PROVENANCE_ATTESTATION_TIMESTAMP_INVALID")
    if (
        signed_at < historical_key["_not_before"]
        or historical_key["_not_after"] is not None and signed_at >= historical_key["_not_after"]
        or historical_key["executor_id"] != statement["executor_id"]
        or statement["runner_id"] not in historical_key["allowed_runner_ids"]
        or statement["runner_id"] not in current_key["allowed_runner_ids"]
        or signed_at < current_key["_not_before"]
        or current_key["_not_after"] is not None and signed_at >= current_key["_not_after"]
    ):
        raise ExecutionProvenanceError("PROVENANCE_TRUST_POLICY_REJECTED")

    expected = {
        "schema_version": ATTESTATION_SCHEMA_VERSION,
        "experiment_id": manifest.experiment_id,
        "run_id": start_receipt.get("run_id"),
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": bundle_receipt.get("bundle_sha256"),
        "execution_context_sha256": start_receipt.get("execution_context_sha256"),
        "start_event_sha256": start_event_sha256,
        "input_snapshot_sha256": start_receipt.get("input_snapshot_sha256"),
        "executor_id": start_receipt.get("executor_id"),
        "executor_key_id": start_receipt.get("executor_key_id"),
        "trust_store_sha256": start_receipt.get("trust_store_sha256"),
        "provenance_nonce": start_receipt.get("provenance_nonce"),
        "runner_id": start_receipt.get("runner"),
        "host_class": start_receipt.get("host_class"),
        "runtime": manifest.payload["environment"],
        "random_seeds": manifest.payload["random_seeds"],
        "started_utc": start_receipt.get("started_utc"),
        "finished_utc": report.get("finished_utc"),
    }
    if any(statement.get(key) != value for key, value in expected.items()):
        raise ExecutionProvenanceError("PROVENANCE_RUN_CONTEXT_MISMATCH")
    if not isinstance(statement["runner_version"], str) or not statement["runner_version"].strip():
        raise ExecutionProvenanceError("PROVENANCE_RUNNER_VERSION_INVALID")
    summary_records = [
        item for item in unsigned_artifacts
        if isinstance(item, dict) and item.get("artifact_id") == "runner-summary"
    ]
    if len(summary_records) != 1 or summary_records[0].get("path") != "runner-summary.json":
        raise ExecutionProvenanceError("PROVENANCE_RUNNER_SUMMARY_MISSING")
    summary_path = root / "runner-summary.json"
    _, summary_raw = _read_regular_file(summary_path, "PROVENANCE_RUNNER_SUMMARY_INVALID")
    if (
        hashlib.sha256(summary_raw).hexdigest() != summary_records[0].get("sha256")
        or len(summary_raw) != summary_records[0].get("byte_size")
    ):
        raise ExecutionProvenanceError("PROVENANCE_RUNNER_SUMMARY_HASH_MISMATCH")
    summary = _strict_object(summary_raw, "PROVENANCE_RUNNER_SUMMARY_INVALID")
    if (
        summary.get("runner_id") != statement["runner_id"]
        or summary.get("runner_version") != statement["runner_version"]
        or summary.get("manifest_sha256") != manifest.sha256
        or summary.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
        or summary.get("input_snapshot_sha256") != start_receipt.get("input_snapshot_sha256")
    ):
        raise ExecutionProvenanceError("PROVENANCE_RUNNER_SUMMARY_BINDING_MISMATCH")
    _aware_timestamp(statement["started_utc"], "PROVENANCE_RUN_TIMESTAMP_INVALID")
    _aware_timestamp(statement["finished_utc"], "PROVENANCE_RUN_TIMESTAMP_INVALID")
    if signed_at < _aware_timestamp(statement["started_utc"], "PROVENANCE_RUN_TIMESTAMP_INVALID"):
        raise ExecutionProvenanceError("PROVENANCE_ATTESTATION_TIME_ORDER_INVALID")
    try:
        signature = base64.b64decode(envelope["signature_base64"], validate=True)
        historical_key["_public_key"].verify(
            signature, canonical_json(statement).encode("utf-8")
        )
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise ExecutionProvenanceError("PROVENANCE_SIGNATURE_INVALID") from exc

    return {
        "attestation_sha256": hashlib.sha256(raw_envelope).hexdigest(),
        "statement_sha256": statement_digest,
        "executor_id": statement["executor_id"],
        "executor_key_id": statement["executor_key_id"],
        "trust_store_sha256": statement["trust_store_sha256"],
        "runner_id": statement["runner_id"],
        "runner_version": statement["runner_version"],
    }
