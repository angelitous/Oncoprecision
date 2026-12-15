"""Typed, fail-closed runtime handoffs for the OncoPrecision module graph.

Only explicitly injected adapters execute. Registry data never imports plugins,
runs commands, or creates experiment records.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.datasets.spatial import (
    SpatialDatasetError,
    canonical_sha256 as spatial_canonical_sha256,
    create_patient_grouped_detection_splits,
    validate_detection_split,
    validate_spatial_manifest_dict,
)
from oncoprecision.dicom.reader import read_dicom
from oncoprecision.dicom.representations import (
    PixelRepresentation,
    derive_modality_representation,
    stored_representation,
)
from oncoprecision.domain.profile import profile_image
from oncoprecision.experiments.registry import canonical_json
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.engine import IntakeStatus, ingest_directory
from oncoprecision.qc.engine import evaluate_image_technical_qc

CONTRACT_VERSION = "1.0.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class RuntimeIntegrationError(ValueError):
    """Stable, PHI-minimizing integration failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PortEnvelope:
    """Typed port value plus non-identifying evidence required by a dataflow edge."""

    contract_type: str
    contract_version: str
    producer_module: str
    payload: Any
    evidence: Mapping[str, str]

    def __post_init__(self) -> None:
        for _name, value in (
            ("contract_type", self.contract_type),
            ("contract_version", self.contract_version),
            ("producer_module", self.producer_module),
        ):
            if not isinstance(value, str) or not value.strip():
                raise RuntimeIntegrationError("PORT_ENVELOPE_HEADER_INVALID")
        if not isinstance(self.evidence, Mapping):
            raise RuntimeIntegrationError("PORT_ENVELOPE_EVIDENCE_INVALID")
        copied: dict[str, str] = {}
        for key, value in self.evidence.items():
            if (
                not isinstance(key, str)
                or not key.strip()
                or not isinstance(value, str)
                or not value.strip()
            ):
                raise RuntimeIntegrationError("PORT_ENVELOPE_EVIDENCE_INVALID")
            copied[key] = value
        object.__setattr__(self, "evidence", MappingProxyType(copied))


@dataclass(frozen=True)
class RuntimeContext:
    """Execution identity supplied by Experiment Intelligence, never created here."""

    run_id: str
    dataset_snapshot_sha256: str
    frozen_protocol_sha256: str
    code_commit_sha: str
    seed: int

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise RuntimeIntegrationError("RUNTIME_RUN_ID_REQUIRED")
        if not isinstance(self.dataset_snapshot_sha256, str) or not _SHA256.fullmatch(
            self.dataset_snapshot_sha256
        ):
            raise RuntimeIntegrationError("RUNTIME_DATASET_SNAPSHOT_HASH_INVALID")
        if not isinstance(self.frozen_protocol_sha256, str) or not _SHA256.fullmatch(
            self.frozen_protocol_sha256
        ):
            raise RuntimeIntegrationError("RUNTIME_FROZEN_PROTOCOL_HASH_INVALID")
        if not isinstance(self.code_commit_sha, str) or not _COMMIT.fullmatch(
            self.code_commit_sha
        ):
            raise RuntimeIntegrationError("RUNTIME_CODE_COMMIT_INVALID")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise RuntimeIntegrationError("RUNTIME_RANDOM_SEED_INVALID")

    def evidence(self) -> dict[str, str]:
        return {
            "run_id": self.run_id,
            "dataset_snapshot_sha256": self.dataset_snapshot_sha256,
            "frozen_protocol_sha256": self.frozen_protocol_sha256,
            "code_commit_sha": self.code_commit_sha,
            "random_seed": str(self.seed),
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        }


@dataclass(frozen=True)
class ImageRepresentationBundle:
    """In-memory source and modality pixel representations, without patient IDs."""

    source_asset_sha256: str
    stored_pixels: PixelRepresentation
    modality_pixels: PixelRepresentation


class ModuleAdapter(Protocol):
    """Explicitly allowlisted module adapter interface."""

    module_id: str
    input_contracts: Mapping[str, str]
    output_contracts: Mapping[str, str]

    def execute(
        self,
        inputs: Mapping[str, PortEnvelope],
        context: RuntimeContext,
    ) -> Mapping[str, PortEnvelope]: ...


@dataclass(frozen=True)
class ModuleExecution:
    module_id: str
    status: str
    reason_codes: tuple[str, ...] = ()
    output_ports: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuntimeExecution:
    outputs: Mapping[str, Mapping[str, PortEnvelope]]
    module_results: Mapping[str, ModuleExecution]
    edge_statuses: Mapping[str, str]
    context: RuntimeContext

    def summary(self) -> dict[str, Any]:
        """Metadata-only summary; pixel payloads and local paths are excluded."""
        return {
            "schema_version": "1.0",
            "run_id": self.context.run_id,
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
            "module_results": {
                module_id: {
                    "status": result.status,
                    "reason_codes": list(result.reason_codes),
                    "output_ports": list(result.output_ports),
                }
                for module_id, result in self.module_results.items()
            },
            "edge_statuses": dict(self.edge_statuses),
            "executed_module_count": sum(
                result.status == "EXECUTED" for result in self.module_results.values()
            ),
            "claims": {
                "clinical_interpretation": False,
                "diagnostic_performance_validated": False,
                "external_databases_connected": False,
                "experiment_lifecycle_owned_here": False,
            },
        }


def _port_map(module: Mapping[str, Any], field: str) -> dict[str, str]:
    raw = module.get(field)
    if not isinstance(raw, list):
        raise RuntimeIntegrationError("MODULE_PORT_DECLARATION_INVALID")
    result: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            raise RuntimeIntegrationError("MODULE_PORT_DECLARATION_INVALID")
        name, contract_type = item.get("name"), item.get("contract_type")
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(contract_type, str)
            or not contract_type
            or name in result
        ):
            raise RuntimeIntegrationError("MODULE_PORT_DECLARATION_INVALID")
        result[name] = contract_type
    return result


def edge_key(edge: Mapping[str, Any]) -> str:
    """Stable identifier for a declared dataflow edge."""
    return (
        f"{edge.get('source')}:{edge.get('source_port')}->"
        f"{edge.get('target')}:{edge.get('target_port')}:"
        f"{edge.get('contract_type')}"
    )


def _topological_order(
    module_ids: Sequence[str],
    edges: Sequence[Mapping[str, Any]],
) -> tuple[str, ...]:
    adjacency = {module_id: set() for module_id in module_ids}
    indegree = {module_id: 0 for module_id in module_ids}
    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        if source not in adjacency or target not in adjacency or source == target:
            raise RuntimeIntegrationError("RUNTIME_GRAPH_ENDPOINT_INVALID")
        if target not in adjacency[source]:
            adjacency[source].add(target)
            indegree[target] += 1
    ready = sorted(module_id for module_id, degree in indegree.items() if degree == 0)
    ordered: list[str] = []
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for child in sorted(adjacency[current]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if len(ordered) != len(module_ids):
        raise RuntimeIntegrationError("RUNTIME_GRAPH_CYCLE")
    return tuple(ordered)


class IntegrationRuntime:
    """Execute a registry DAG using explicit, contract-checked adapters only."""

    def __init__(
        self,
        registry: Mapping[str, Any],
        adapters: Mapping[str, ModuleAdapter],
    ) -> None:
        raw_modules = registry.get("modules")
        raw_edges = registry.get("connections")
        if not isinstance(raw_modules, list) or not isinstance(raw_edges, list):
            raise RuntimeIntegrationError("RUNTIME_REGISTRY_INVALID")
        self.modules: dict[str, Mapping[str, Any]] = {}
        for module in raw_modules:
            if not isinstance(module, Mapping):
                raise RuntimeIntegrationError("RUNTIME_MODULE_INVALID")
            module_id = module.get("id")
            if not isinstance(module_id, str) or not module_id or module_id in self.modules:
                raise RuntimeIntegrationError("RUNTIME_MODULE_ID_INVALID")
            self.modules[module_id] = module
        self.edges = tuple(raw_edges)
        self.order = _topological_order(tuple(self.modules), self.edges)
        self.adapters = dict(adapters)
        self._validate_adapters()

    def _validate_adapters(self) -> None:
        for module_id, adapter in self.adapters.items():
            module = self.modules.get(module_id)
            if module is None or getattr(adapter, "module_id", None) != module_id:
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_MODULE_NOT_ALLOWLISTED")
            if module.get("state") in {"BLOCKED", "NOT_IMPLEMENTED", "SPECIFIED_ONLY"}:
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_MODULE_NOT_EXECUTABLE")
            declared_inputs = _port_map(module, "inputs")
            declared_outputs = _port_map(module, "outputs")
            adapter_inputs = dict(adapter.input_contracts)
            adapter_outputs = dict(adapter.output_contracts)
            if (
                not set(adapter_inputs).issubset(declared_inputs)
                or any(declared_inputs[key] != value for key, value in adapter_inputs.items())
            ):
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_INPUT_CONTRACT_MISMATCH")
            if (
                not set(adapter_outputs).issubset(declared_outputs)
                or any(declared_outputs[key] != value for key, value in adapter_outputs.items())
            ):
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_OUTPUT_CONTRACT_MISMATCH")
            required_outputs = set(
                getattr(adapter, "required_output_ports", adapter_outputs)
            )
            if not required_outputs or not required_outputs.issubset(adapter_outputs):
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_REQUIRED_OUTPUTS_INVALID")
        for edge in self.edges:
            if not isinstance(edge, Mapping) or edge.get("contract_version") != CONTRACT_VERSION:
                raise RuntimeIntegrationError("RUNTIME_EDGE_CONTRACT_VERSION_UNSUPPORTED")

    def execute(
        self,
        initial_outputs: Mapping[str, Mapping[str, PortEnvelope]],
        context: RuntimeContext,
        initial_inputs: Mapping[str, Mapping[str, PortEnvelope]] | None = None,
    ) -> RuntimeExecution:
        outputs: dict[str, dict[str, PortEnvelope]] = {}
        module_results: dict[str, ModuleExecution] = {}
        edge_statuses = {
            edge_key(edge): (
                "BLOCKED_BY_POLICY"
                if edge.get("status") == "BLOCKED_BY_POLICY"
                else "NOT_REACHED"
            )
            for edge in self.edges
        }
        executed: set[str] = set()

        for module_id, ports in initial_outputs.items():
            if module_id not in self.modules or not isinstance(ports, Mapping):
                raise RuntimeIntegrationError("RUNTIME_INITIAL_SOURCE_INVALID")
            declared = _port_map(self.modules[module_id], "outputs")
            outputs[module_id] = {}
            for port_name, envelope in ports.items():
                if (
                    port_name not in declared
                    or not isinstance(envelope, PortEnvelope)
                    or envelope.producer_module != module_id
                    or envelope.contract_type != declared[port_name]
                    or envelope.contract_version != CONTRACT_VERSION
                ):
                    raise RuntimeIntegrationError("RUNTIME_INITIAL_PORT_INVALID")
                outputs[module_id][port_name] = envelope

        supplied_inputs = initial_inputs or {}
        validated_external_inputs: dict[str, dict[str, PortEnvelope]] = {}
        for module_id, ports in supplied_inputs.items():
            if module_id not in self.modules or not isinstance(ports, Mapping):
                raise RuntimeIntegrationError("RUNTIME_INITIAL_INPUT_TARGET_INVALID")
            declared_inputs = _port_map(self.modules[module_id], "inputs")
            validated_external_inputs[module_id] = {}
            for port_name, envelope in ports.items():
                if (
                    port_name not in declared_inputs
                    or not isinstance(envelope, PortEnvelope)
                    or envelope.producer_module != "external_input"
                    or envelope.contract_type != declared_inputs[port_name]
                    or envelope.contract_version != CONTRACT_VERSION
                ):
                    raise RuntimeIntegrationError("RUNTIME_INITIAL_INPUT_PORT_INVALID")
                validated_external_inputs[module_id][port_name] = envelope

        for module_id in self.order:
            module = self.modules[module_id]
            adapter = self.adapters.get(module_id)
            incoming = [
                edge for edge in self.edges
                if edge.get("target") == module_id
                and edge.get("status") != "BLOCKED_BY_POLICY"
            ]
            if module.get("state") == "BLOCKED":
                module_results[module_id] = ModuleExecution(
                    module_id, "BLOCKED", ("BLOCKED_BY_POLICY",)
                )
                continue
            if adapter is None:
                for edge in incoming:
                    edge_statuses[edge_key(edge)] = "ADAPTER_NOT_REGISTERED"
                continue

            input_values: dict[str, PortEnvelope] = dict(
                validated_external_inputs.get(module_id, {})
            )
            failure: str | None = None
            if not incoming and not input_values:
                module_results[module_id] = ModuleExecution(
                    module_id, "NOT_EXECUTED", ("RUNTIME_INPUT_EDGES_MISSING",)
                )
                continue
            for edge in incoming:
                key = edge_key(edge)
                source = str(edge["source"])
                source_port = str(edge["source_port"])
                value = outputs.get(source, {}).get(source_port)
                if value is None:
                    edge_statuses[key] = "UPSTREAM_OUTPUT_MISSING"
                    failure = failure or "UPSTREAM_OUTPUT_MISSING"
                    continue
                if (
                    value.producer_module != source
                    or value.contract_type != edge.get("contract_type")
                    or value.contract_version != edge.get("contract_version")
                ):
                    edge_statuses[key] = "ABSTAIN"
                    failure = failure or "EDGE_CONTRACT_MISMATCH"
                    continue
                required = edge.get("required_evidence")
                if not isinstance(required, list) or any(
                    item not in value.evidence for item in required
                ):
                    edge_statuses[key] = "ABSTAIN"
                    failure = failure or "EDGE_REQUIRED_EVIDENCE_MISSING"
                    continue
                target_port = str(edge["target_port"])
                if target_port in input_values:
                    edge_statuses[key] = "ABSTAIN"
                    failure = failure or "RUNTIME_INPUT_PORT_COLLISION"
                    continue
                input_values[target_port] = value

            if failure is not None or set(input_values) != set(adapter.input_contracts):
                reason = failure or "RUNTIME_INPUT_SET_INCOMPLETE"
                module_results[module_id] = ModuleExecution(module_id, "ABSTAIN", (reason,))
                continue

            try:
                produced = adapter.execute(input_values, context)
                required_outputs = set(
                    getattr(adapter, "required_output_ports", adapter.output_contracts)
                )
                if (
                    not isinstance(produced, Mapping)
                    or not required_outputs.issubset(produced)
                    or not set(produced).issubset(adapter.output_contracts)
                ):
                    raise RuntimeIntegrationError("RUNTIME_OUTPUT_SET_INVALID")
                normalized: dict[str, PortEnvelope] = {}
                for port_name, envelope in produced.items():
                    expected_type = adapter.output_contracts[port_name]
                    if (
                        not isinstance(envelope, PortEnvelope)
                        or envelope.producer_module != module_id
                        or envelope.contract_type != expected_type
                        or envelope.contract_version != CONTRACT_VERSION
                    ):
                        raise RuntimeIntegrationError("RUNTIME_OUTPUT_CONTRACT_INVALID")
                    normalized[port_name] = envelope
                existing_ports = outputs.get(module_id, {})
                if set(existing_ports).intersection(normalized):
                    raise RuntimeIntegrationError("RUNTIME_OUTPUT_PORT_COLLISION")
                outputs[module_id] = {**existing_ports, **normalized}
            except RuntimeIntegrationError as exc:
                module_results[module_id] = ModuleExecution(
                    module_id, "ABSTAIN", (exc.code,)
                )
                for edge in incoming:
                    edge_statuses[edge_key(edge)] = "ABSTAIN"
                continue
            except Exception as exc:  # noqa: BLE001 - adapter errors become stable reason codes.
                code = getattr(exc, "code", None)
                reason = code if isinstance(code, str) and code else "ADAPTER_EXECUTION_FAILED"
                module_results[module_id] = ModuleExecution(module_id, "ABSTAIN", (reason,))
                for edge in incoming:
                    edge_statuses[edge_key(edge)] = "ABSTAIN"
                continue

            executed.add(module_id)
            module_results[module_id] = ModuleExecution(
                module_id, "EXECUTED", (), tuple(sorted(normalized))
            )
            for edge in incoming:
                source = str(edge["source"])
                source_port = str(edge["source_port"])
                source_adapter = self.adapters.get(source)
                producer_declares_port = (
                    source_adapter is not None
                    and source_port in source_adapter.output_contracts
                )
                edge_statuses[edge_key(edge)] = (
                    "RUNTIME_CONFORMANCE_VERIFIED"
                    if source in executed and producer_declares_port
                    else "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED"
                )

        return RuntimeExecution(
            outputs=outputs,
            module_results=module_results,
            edge_statuses=edge_statuses,
            context=context,
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()




@dataclass(frozen=True)
class SourceInventoryRequest:
    """One dataset inventory plus one explicitly selected image asset.

    identity_key is an ephemeral secret and is never serialized or copied to evidence.
    """

    dataset_root: str
    dataset_record: DatasetRecord
    identity_key: bytes
    selected_asset_sha256: str
    privacy_review_attestation: Mapping[str, Any] | None = None
    spatial_manifest: PortEnvelope | None = None


@dataclass(frozen=True)
class TrustedPrivacyReviewer:
    """Institutionally provisioned trust anchor; public key only."""

    reviewer_id: str
    authority_id: str
    public_key_raw: bytes
    status: str = "ACTIVE"


_PRIVACY_ATTESTATION_FIELDS = {
    "schema_version", "algorithm", "key_id", "statement",
    "statement_sha256", "signature_base64",
}
_PRIVACY_STATEMENT_FIELDS = {
    "schema_version", "reviewer_id", "authority_id", "dataset_id",
    "dataset_manifest_sha256", "source_asset_sha256",
    "review_artifact_sha256", "review_artifact_reference",
    "review_scope", "direct_identifier_review_status",
    "private_tag_review_status", "burned_in_text_review_status", "decision",
    "issued_at_utc", "expires_at_utc",
}
_PRIVACY_REVIEW_SCOPE = (
    "DICOM_DIRECT_IDENTIFIERS_PRIVATE_TAGS_PIXEL_OVERLAYS_BURNED_IN_TEXT"
)


def _parse_utc_datetime(value: Any, error_code: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeIntegrationError(error_code)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeIntegrationError(error_code) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RuntimeIntegrationError(error_code)
    return parsed.astimezone(timezone.utc)


class DataIntelligenceAdapter:
    """Existing dataset intake plus a signed, asset-scoped privacy authorization.

    Intake's own privacy report remains REVIEW_REQUIRED. This adapter only emits an
    ADMITTED_IMAGE_ASSET when an administrator-provisioned reviewer key signs a
    decision bound to the exact manifest and exact source-object SHA-256.
    """

    module_id = "data_intelligence"
    input_contracts = {"source_inventory": "SOURCE_INVENTORY"}
    output_contracts = {
        "dataset_snapshot": "DATASET_SNAPSHOT",
        "admitted_asset": "ADMITTED_IMAGE_ASSET",
        "annotation_set": "ANNOTATION_SET",
        "patient_split": "PATIENT_SPLIT",
    }
    required_output_ports = frozenset({"dataset_snapshot"})

    def __init__(
        self,
        allowed_dataset_roots: Sequence[str | Path],
        trusted_reviewers: Mapping[str, TrustedPrivacyReviewer],
    ) -> None:
        roots: list[Path] = []
        for item in allowed_dataset_roots:
            candidate = Path(item).expanduser()
            if candidate.is_symlink():
                raise RuntimeIntegrationError("DATASET_ROOT_SYMLINK_REJECTED")
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise RuntimeIntegrationError("DATASET_ROOT_UNAVAILABLE") from exc
            if not resolved.is_dir():
                raise RuntimeIntegrationError("DATASET_ROOT_NOT_DIRECTORY")
            roots.append(resolved)
        if not roots:
            raise RuntimeIntegrationError("ALLOWED_DATASET_ROOT_REQUIRED")
        self.allowed_dataset_roots = tuple(roots)
        self.trusted_reviewers: dict[str, TrustedPrivacyReviewer] = {}
        for key_id, reviewer in trusted_reviewers.items():
            if (
                not isinstance(key_id, str)
                or not _SHA256.fullmatch(key_id)
                or not isinstance(reviewer, TrustedPrivacyReviewer)
                or len(reviewer.public_key_raw) != 32
                or hashlib.sha256(reviewer.public_key_raw).hexdigest() != key_id
                or reviewer.status != "ACTIVE"
                or not reviewer.reviewer_id.strip()
                or not reviewer.authority_id.strip()
            ):
                raise RuntimeIntegrationError("PRIVACY_REVIEW_TRUST_POLICY_INVALID")
            self.trusted_reviewers[key_id] = reviewer

    def _guarded_dataset_root(self, raw_path: Any) -> Path:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise RuntimeIntegrationError("DATASET_ROOT_INVALID")
        candidate = Path(raw_path).expanduser()
        if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
            raise RuntimeIntegrationError("DATASET_ROOT_SYMLINK_REJECTED")
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise RuntimeIntegrationError("DATASET_ROOT_UNAVAILABLE") from exc
        if not resolved.is_dir():
            raise RuntimeIntegrationError("DATASET_ROOT_NOT_DIRECTORY")
        if not any(
            resolved.is_relative_to(root) for root in self.allowed_dataset_roots
        ):
            raise RuntimeIntegrationError("DATASET_ROOT_OUTSIDE_ALLOWED_ROOT")
        return resolved

    def _verify_privacy_attestation(
        self,
        attestation: Mapping[str, Any] | None,
        dataset: DatasetRecord,
        manifest_sha256: str,
        asset_sha256: str,
    ) -> tuple[bool, str]:
        if not isinstance(attestation, Mapping):
            return False, "PRIVACY_REVIEW_ATTESTATION_MISSING"
        if set(attestation) != _PRIVACY_ATTESTATION_FIELDS:
            return False, "PRIVACY_REVIEW_ATTESTATION_SCHEMA_INVALID"
        statement = attestation.get("statement")
        if not isinstance(statement, Mapping) or set(statement) != _PRIVACY_STATEMENT_FIELDS:
            return False, "PRIVACY_REVIEW_STATEMENT_SCHEMA_INVALID"
        key_id = attestation.get("key_id")
        reviewer = self.trusted_reviewers.get(key_id) if isinstance(key_id, str) else None
        if reviewer is None:
            return False, "PRIVACY_REVIEW_SIGNER_NOT_TRUSTED"
        if attestation.get("schema_version") != "1.0" or attestation.get("algorithm") != "Ed25519":
            return False, "PRIVACY_REVIEW_ATTESTATION_VERSION_UNSUPPORTED"
        if statement.get("schema_version") != "1.0":
            return False, "PRIVACY_REVIEW_STATEMENT_VERSION_UNSUPPORTED"
        if (
            statement.get("reviewer_id") != reviewer.reviewer_id
            or statement.get("authority_id") != reviewer.authority_id
        ):
            return False, "PRIVACY_REVIEW_SIGNER_IDENTITY_MISMATCH"
        if (
            statement.get("dataset_id") != dataset.dataset_id
            or statement.get("dataset_manifest_sha256") != manifest_sha256
            or statement.get("source_asset_sha256") != asset_sha256
        ):
            return False, "PRIVACY_REVIEW_SCOPE_HASH_MISMATCH"
        if (
            statement.get("review_scope") != _PRIVACY_REVIEW_SCOPE
            or statement.get("direct_identifier_review_status") != "REMOVED_OR_POLICY_APPROVED_PSEUDONYMIZED"
            or statement.get("private_tag_review_status") != "ABSENT_OR_REVIEWED_SAFE"
            or statement.get("burned_in_text_review_status") != "NO_PHI_DETECTED"
            or statement.get("decision") != "APPROVED_FOR_RETROSPECTIVE_RESEARCH"
        ):
            return False, "PRIVACY_REVIEW_SCOPE_OR_DECISION_INVALID"
        review_digest = statement.get("review_artifact_sha256")
        review_reference = statement.get("review_artifact_reference")
        if (
            not isinstance(review_digest, str)
            or not _SHA256.fullmatch(review_digest)
            or not isinstance(review_reference, str)
            or not review_reference.strip()
        ):
            return False, "PRIVACY_REVIEW_ARTIFACT_REFERENCE_INVALID"
        issued = _parse_utc_datetime(
            statement.get("issued_at_utc"), "PRIVACY_REVIEW_ISSUED_AT_INVALID"
        )
        expires = _parse_utc_datetime(
            statement.get("expires_at_utc"), "PRIVACY_REVIEW_EXPIRES_AT_INVALID"
        )
        now = datetime.now(timezone.utc)
        if expires <= issued or expires <= now or issued > now.replace(microsecond=0):
            return False, "PRIVACY_REVIEW_ATTESTATION_EXPIRED_OR_NOT_YET_VALID"
        statement_digest = hashlib.sha256(
            canonical_json(dict(statement)).encode("utf-8")
        ).hexdigest()
        if attestation.get("statement_sha256") != statement_digest:
            return False, "PRIVACY_REVIEW_STATEMENT_HASH_MISMATCH"
        signature_value = attestation.get("signature_base64")
        if not isinstance(signature_value, str):
            return False, "PRIVACY_REVIEW_SIGNATURE_INVALID"
        try:
            signature = base64.b64decode(signature_value, validate=True)
            public_key = Ed25519PublicKey.from_public_bytes(reviewer.public_key_raw)
            public_key.verify(
                signature, canonical_json(dict(statement)).encode("utf-8")
            )
        except (ValueError, InvalidSignature):
            return False, "PRIVACY_REVIEW_SIGNATURE_INVALID"
        return True, "PRIVACY_REVIEW_SIGNATURE_VERIFIED"

    def execute(
        self,
        inputs: Mapping[str, PortEnvelope],
        context: RuntimeContext,
    ) -> Mapping[str, PortEnvelope]:
        source_envelope = inputs["source_inventory"]
        request = source_envelope.payload
        if not isinstance(request, SourceInventoryRequest):
            raise RuntimeIntegrationError("SOURCE_INVENTORY_PAYLOAD_INVALID")
        if not isinstance(request.dataset_record, DatasetRecord):
            raise RuntimeIntegrationError("DATASET_RECORD_INVALID")
        if not isinstance(request.identity_key, bytes) or len(request.identity_key) < 32:
            raise RuntimeIntegrationError("DATASET_IDENTITY_KEY_INVALID")
        if not isinstance(request.selected_asset_sha256, str) or not _SHA256.fullmatch(
            request.selected_asset_sha256
        ):
            raise RuntimeIntegrationError("DATASET_SELECTED_ASSET_HASH_INVALID")
        try:
            request.dataset_record.validate()
        except ValueError as exc:
            raise RuntimeIntegrationError("DATASET_RECORD_INVALID") from exc
        root = self._guarded_dataset_root(request.dataset_root)
        intake = ingest_directory(root, request.dataset_record, request.identity_key)
        selected = next(
            (
                item for item in intake.manifest.entries
                if item.file_sha256 == request.selected_asset_sha256
            ),
            None,
        )
        reason_codes: list[str] = []
        rights_pass = (
            request.dataset_record.admission_status.value == "ACCEPTED"
            and intake.validation.license_gate == "PASS"
            and intake.validation.admission_status == "ACCEPTED"
        )
        if not rights_pass:
            reason_codes.append("DATASET_RIGHTS_GATE_NOT_PASSED")
        if selected is None:
            reason_codes.append("DATASET_SELECTED_ASSET_NOT_IN_MANIFEST")
        elif selected.status is not IntakeStatus.VALID:
            reason_codes.append("DATASET_SELECTED_ASSET_NOT_VALID")
        path = intake.paths_by_sha256.get(request.selected_asset_sha256)
        if path is None:
            reason_codes.append("DATASET_SELECTED_ASSET_PATH_NOT_AVAILABLE")

        privacy_verified = False
        privacy_reason = "PRIVACY_REVIEW_NOT_EVALUATED"
        if rights_pass and selected is not None and selected.status is IntakeStatus.VALID and path:
            privacy_verified, privacy_reason = self._verify_privacy_attestation(
                request.privacy_review_attestation,
                request.dataset_record,
                intake.manifest.manifest_sha256,
                request.selected_asset_sha256,
            )
            if not privacy_verified:
                reason_codes.append(privacy_reason)

        snapshot = {
            "schema_version": "1.0",
            "dataset_id": request.dataset_record.dataset_id,
            "dataset_version": request.dataset_record.version,
            "dataset_record_version_hash": request.dataset_record.version_hash,
            "dataset_manifest_sha256": intake.manifest.manifest_sha256,
            "source_content_sha256": intake.manifest.source_content_sha256,
            "file_count": intake.manifest.file_count,
            "unique_content_count": intake.manifest.unique_content_count,
            "valid_2d_count": intake.validation.valid_2d_count,
            "incomplete_count": intake.validation.incomplete_count,
            "invalid_count": intake.validation.invalid_count,
            "unsupported_count": intake.validation.unsupported_count,
            "duplicate_file_count": intake.validation.duplicate_file_count,
            "rights_gate": intake.validation.license_gate,
            "admission_status": intake.validation.admission_status,
            "intake_privacy_report_status": intake.governance.status.value,
            "dataset_level_deidentification_verified": intake.governance.deidentification_verified,
            "selected_asset_sha256": request.selected_asset_sha256,
            "selected_asset_intake_status": None if selected is None else selected.status.value,
            "selected_asset_admission_decision": (
                "ACCEPTED" if privacy_verified and rights_pass else "REQUIRES_REVIEW"
            ),
            "selected_asset_privacy_reason": privacy_reason,
            "reason_codes": sorted(set(reason_codes)),
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        }
        snapshot_evidence = {
            "dataset_record_id": request.dataset_record.dataset_id,
            "dataset_manifest_sha256": intake.manifest.manifest_sha256,
            "source_content_sha256": intake.manifest.source_content_sha256,
            "rights_gate": intake.validation.license_gate,
            **context.evidence(),
        }
        produced: dict[str, PortEnvelope] = {
            "dataset_snapshot": PortEnvelope(
                "DATASET_SNAPSHOT",
                CONTRACT_VERSION,
                self.module_id,
                snapshot,
                snapshot_evidence,
            )
        }
        if request.spatial_manifest is not None:
            spatial_envelope = request.spatial_manifest
            if (
                not isinstance(spatial_envelope, PortEnvelope)
                or spatial_envelope.contract_type != "SPATIAL_MANIFEST"
                or spatial_envelope.contract_version != CONTRACT_VERSION
            ):
                raise RuntimeIntegrationError("SPATIAL_MANIFEST_ENVELOPE_INVALID")
            spatial = spatial_envelope.payload
            if not isinstance(spatial, Mapping):
                raise RuntimeIntegrationError("SPATIAL_MANIFEST_PAYLOAD_INVALID")
            spatial_data = dict(spatial)
            if validate_spatial_manifest_dict(spatial_data):
                raise RuntimeIntegrationError("SPATIAL_MANIFEST_VALIDATION_FAILED")
            if (
                spatial_data["dataset_id"] != request.dataset_record.dataset_id
                or spatial_data["dataset_version"] != request.dataset_record.version
                or not isinstance(request.dataset_record.version_hash, str)
                or spatial_data["aime_record_sha256"] != request.dataset_record.version_hash
            ):
                raise RuntimeIntegrationError("SPATIAL_MANIFEST_AIME_DATASET_BINDING_MISMATCH")
            spatial_evidence_fields = (
                "spatial_manifest_sha256",
                "aime_record_sha256",
                "rights_evidence_sha256",
                "source_manifest_sha256",
                "annotation_manifest_sha256",
                "patient_linkage_evidence_sha256",
                "coordinate_semantics_evidence_sha256",
                "negative_policy_evidence_sha256",
            )
            for field in spatial_evidence_fields:
                manifest_field = "manifest_sha256" if field == "spatial_manifest_sha256" else field
                if spatial_envelope.evidence.get(field) != spatial_data.get(manifest_field):
                    raise RuntimeIntegrationError("SPATIAL_MANIFEST_EVIDENCE_BINDING_MISMATCH")
            if not (rights_pass and privacy_verified and selected is not None and path is not None):
                raise RuntimeIntegrationError("SPATIAL_MANIFEST_REQUIRES_ADMITTED_DATASET_AND_SIGNED_ASSET_REVIEW")
            try:
                split_manifest = create_patient_grouped_detection_splits(
                    spatial_data,
                    seed=context.seed,
                )
            except SpatialDatasetError as exc:
                raise RuntimeIntegrationError("SPATIAL_PATIENT_SPLIT_BLOCKED") from exc
            if validate_detection_split(split_manifest, spatial_data):
                raise RuntimeIntegrationError("SPATIAL_PATIENT_SPLIT_VALIDATION_FAILED")

            label_map_digest = spatial_canonical_sha256(spatial_data["label_map"])
            annotation_images = [
                {
                    key: image[key]
                    for key in (
                        "image_uid",
                        "patient_group_hmac_sha256",
                        "image_sha256",
                        "pixel_sha256",
                        "width",
                        "height",
                        "annotation_state",
                        "boxes",
                        "negative_evidence",
                    )
                }
                for image in spatial_data["images"]
            ]
            annotation_payload = {
                "schema_version": spatial_data["schema_version"],
                "task_id": "detection-lesion-localization",
                "dataset_id": spatial_data["dataset_id"],
                "dataset_version": spatial_data["dataset_version"],
                "dataset_manifest_sha256": spatial_data["manifest_sha256"],
                "annotation_manifest_sha256": spatial_data["annotation_manifest_sha256"],
                "label_map": dict(spatial_data["label_map"]),
                "images": annotation_images,
                "annotation_semantics": (
                    "POSITIVE_READER_ADJUDICATED_BOX;"
                    "KNOWN_NEGATIVE_EXPLICIT_SOURCE_POLICY;"
                    "UNKNOWN_EXCLUDED_FROM_SUPERVISED_REFERENCE"
                ),
                "unknown_images_excluded_from_loss_and_metrics": True,
                "pathology_reference_established": False,
                "patient_identifiers_included": False,
                "source_paths_included": False,
                "dataset_level_privacy_status": (
                    "INTAKE_REPORT_REVIEW_REQUIRED;SELECTED_ASSET_SIGNED_REVIEW_VERIFIED"
                ),
                "pixel_access_scope": "ONLY_SEPARATELY_ADMITTED_ASSETS",
            }
            annotation_evidence = {
                **context.evidence(),
                "native_annotation_sha256": spatial_data["annotation_manifest_sha256"],
                "ontology_version": f"SPATIAL_LABEL_MAP_SHA256:{label_map_digest}",
                "annotation_semantics": annotation_payload["annotation_semantics"],
                "reference_standard": "SOURCE_SPATIAL_MANIFEST_NOT_PATHOLOGY",
                "spatial_manifest_sha256": spatial_data["manifest_sha256"],
                "patient_linkage_evidence_sha256": spatial_data["patient_linkage_evidence_sha256"],
                "coordinate_semantics_evidence_sha256": spatial_data["coordinate_semantics_evidence_sha256"],
                "negative_policy_evidence_sha256": spatial_data["negative_policy_evidence_sha256"],
            }
            split_evidence = {
                **context.evidence(),
                "patient_linkage_evidence_sha256": spatial_data["patient_linkage_evidence_sha256"],
                "split_manifest_sha256": split_manifest["split_manifest_sha256"],
                "patient_disjointness_check": "PASS_CANONICAL_SPATIAL_SPLIT_VALIDATOR",
                "dataset_manifest_sha256": spatial_data["manifest_sha256"],
                "split_unit": "PATIENT",
            }
            produced["annotation_set"] = PortEnvelope(
                "ANNOTATION_SET", CONTRACT_VERSION, self.module_id,
                annotation_payload, annotation_evidence,
            )
            produced["patient_split"] = PortEnvelope(
                "PATIENT_SPLIT", CONTRACT_VERSION, self.module_id,
                split_manifest, split_evidence,
            )

        if privacy_verified and rights_pass and selected is not None and path is not None:
            rights_reference = (
                request.dataset_record.authorization_evidence_reference
                or request.dataset_record.license_reference
            )
            if not isinstance(rights_reference, str) or not rights_reference.strip():
                raise RuntimeIntegrationError("DATASET_RIGHTS_EVIDENCE_REFERENCE_MISSING")
            asset_payload = {
                "asset_id": f"{request.dataset_record.dataset_id}:{request.selected_asset_sha256}",
                "dataset_record_id": request.dataset_record.dataset_id,
                "local_path": str(path),
                "source_asset_sha256": request.selected_asset_sha256,
                "rights_evidence_reference": rights_reference,
                "privacy_review_status": "VERIFIED",
                "admission_status": "ACCEPTED",
                "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
            }
            asset_evidence = {
                "dataset_record_id": request.dataset_record.dataset_id,
                "source_asset_sha256": request.selected_asset_sha256,
                "rights_evidence_reference": rights_reference,
                "privacy_review_status": "VERIFIED",
                "privacy_attestation_statement_sha256": str(
                    request.privacy_review_attestation["statement_sha256"]
                ),
            }
            produced["admitted_asset"] = PortEnvelope(
                "ADMITTED_IMAGE_ASSET",
                CONTRACT_VERSION,
                self.module_id,
                asset_payload,
                asset_evidence,
            )
        return produced


class ImageIntelligenceAdapter:
    """Verified local DICOM file to immutable in-memory pixel representations."""

    module_id = "image_intelligence"
    input_contracts = {"admitted_asset": "ADMITTED_IMAGE_ASSET"}
    output_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "image_metadata": "IMAGE_METADATA",
        "image_provenance": "IMAGE_PROVENANCE",
    }

    def __init__(self, allowed_data_roots: Sequence[str | Path]) -> None:
        roots: list[Path] = []
        for item in allowed_data_roots:
            candidate = Path(item).expanduser()
            if candidate.is_symlink():
                raise RuntimeIntegrationError("ALLOWED_DATA_ROOT_SYMLINK_REJECTED")
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise RuntimeIntegrationError("ALLOWED_DATA_ROOT_UNAVAILABLE") from exc
            if not resolved.is_dir():
                raise RuntimeIntegrationError("ALLOWED_DATA_ROOT_NOT_DIRECTORY")
            roots.append(resolved)
        if not roots:
            raise RuntimeIntegrationError("ALLOWED_DATA_ROOT_REQUIRED")
        self.allowed_data_roots = tuple(roots)

    def _guarded_path(self, raw_path: Any) -> Path:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise RuntimeIntegrationError("ADMITTED_ASSET_LOCAL_PATH_INVALID")
        candidate = Path(raw_path).expanduser()
        if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
            raise RuntimeIntegrationError("ADMITTED_ASSET_SYMLINK_REJECTED")
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise RuntimeIntegrationError("ADMITTED_ASSET_FILE_UNAVAILABLE") from exc
        if not resolved.is_file():
            raise RuntimeIntegrationError("ADMITTED_ASSET_NOT_FILE")
        if not any(resolved.is_relative_to(root) for root in self.allowed_data_roots):
            raise RuntimeIntegrationError("ADMITTED_ASSET_OUTSIDE_ALLOWED_ROOT")
        return resolved

    def execute(
        self,
        inputs: Mapping[str, PortEnvelope],
        context: RuntimeContext,
    ) -> Mapping[str, PortEnvelope]:
        admitted = inputs["admitted_asset"]
        if not isinstance(admitted.payload, Mapping):
            raise RuntimeIntegrationError("ADMITTED_ASSET_PAYLOAD_INVALID")
        asset = admitted.payload
        required_fields = (
            "asset_id",
            "dataset_record_id",
            "local_path",
            "source_asset_sha256",
            "rights_evidence_reference",
            "privacy_review_status",
            "admission_status",
            "intended_use",
        )
        if any(
            not isinstance(asset.get(key), str) or not asset[key].strip()
            for key in required_fields
        ):
            raise RuntimeIntegrationError("ADMITTED_ASSET_FIELDS_INCOMPLETE")
        if (
            asset["admission_status"] != "ACCEPTED"
            or asset["privacy_review_status"] != "VERIFIED"
            or asset["intended_use"] != "RETROSPECTIVE_RESEARCH_ONLY"
        ):
            raise RuntimeIntegrationError("ADMITTED_ASSET_GOVERNANCE_GATE_NOT_PASSED")
        for key in (
            "dataset_record_id",
            "source_asset_sha256",
            "rights_evidence_reference",
            "privacy_review_status",
        ):
            if admitted.evidence.get(key) != asset[key]:
                raise RuntimeIntegrationError("ADMITTED_ASSET_EVIDENCE_PAYLOAD_MISMATCH")
        expected_hash = asset["source_asset_sha256"]
        if not _SHA256.fullmatch(expected_hash):
            raise RuntimeIntegrationError("ADMITTED_ASSET_HASH_INVALID")
        path = self._guarded_path(asset["local_path"])
        observed_hash = _sha256_file(path)
        if observed_hash != expected_hash:
            raise RuntimeIntegrationError("SOURCE_ASSET_HASH_MISMATCH")

        dicom = read_dicom(path, require_mammography=True)
        if dicom.source_file_sha256 != observed_hash:
            raise RuntimeIntegrationError("DICOM_READER_SOURCE_HASH_MISMATCH")
        stored = stored_representation(dicom)
        modality = derive_modality_representation(dicom)
        bundle = ImageRepresentationBundle(observed_hash, stored, modality)

        base_evidence = {**dict(admitted.evidence), **context.evidence()}
        representation_evidence = {
            **base_evidence,
            "representation_id": stored.representation_id,
            "source_or_parent_sha256": observed_hash,
            "pixel_semantics": "DICOM_STORED_AND_MODALITY_VALUES",
            "geometry": f"{stored.shape[0]}x{stored.shape[1]}",
            "transform_chain": f"{stored.transform_name}->{modality.transform_name}",
        }
        metadata = dicom.metadata
        metadata_evidence = {
            **base_evidence,
            "source_tag_provenance": "ONCOPRECISION_DICOM_READER",
            "units_or_unknown_state": (
                "PIXEL_SPACING_MM_KNOWN"
                if metadata.pixel_spacing_mm is not None
                else "UNKNOWN"
            ),
            "image_identity_reference": f"sha256:{observed_hash}",
        }
        provenance = {
            "source_asset_sha256": observed_hash,
            "stored_representation_id": stored.representation_id,
            "stored_pixel_sha256": stored.pixel_sha256,
            "modality_representation_id": modality.representation_id,
            "modality_pixel_sha256": modality.pixel_sha256,
            "stored_transform": stored.transform_name,
            "modality_transform": modality.transform_name,
            "stored_algorithm_version": stored.algorithm_version,
            "modality_algorithm_version": modality.algorithm_version,
            "geometry": list(stored.shape),
            "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        }
        provenance_evidence = {
            **base_evidence,
            "source_or_parent_sha256": observed_hash,
            "representation_sha256": stored.pixel_sha256,
        }
        return {
            "image_representation": PortEnvelope(
                "IMAGE_REPRESENTATION",
                CONTRACT_VERSION,
                self.module_id,
                bundle,
                representation_evidence,
            ),
            "image_metadata": PortEnvelope(
                "IMAGE_METADATA",
                CONTRACT_VERSION,
                self.module_id,
                metadata,
                metadata_evidence,
            ),
            "image_provenance": PortEnvelope(
                "IMAGE_PROVENANCE",
                CONTRACT_VERSION,
                self.module_id,
                provenance,
                provenance_evidence,
            ),
        }


class ImageQCAdapter:
    """Run deterministic technical QC without making a diagnostic claim."""

    module_id = "image_qc"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "image_metadata": "IMAGE_METADATA",
    }
    output_contracts = {
        "image_qc_report": "QC_REPORT",
        "image_qc_decision": "QC_DECISION",
    }

    def execute(
        self,
        inputs: Mapping[str, PortEnvelope],
        context: RuntimeContext,
    ) -> Mapping[str, PortEnvelope]:
        bundle = inputs["image_representation"].payload
        metadata = inputs["image_metadata"].payload
        if not isinstance(bundle, ImageRepresentationBundle):
            raise RuntimeIntegrationError("IMAGE_REPRESENTATION_PAYLOAD_INVALID")
        if not isinstance(metadata, ImageMetadata):
            raise RuntimeIntegrationError("IMAGE_METADATA_PAYLOAD_INVALID")
        source_hash = bundle.source_asset_sha256
        if (
            source_hash != inputs["image_metadata"].evidence.get("source_asset_sha256")
            or source_hash
            != inputs["image_representation"].evidence.get("source_asset_sha256")
        ):
            raise RuntimeIntegrationError("IMAGE_SOURCE_LINEAGE_MISMATCH")
        try:
            profile = profile_image(bundle.stored_pixels.pixels, metadata)
            report = evaluate_image_technical_qc(
                bundle.stored_pixels.pixels,
                metadata,
                profile,
            )
        except (TypeError, ValueError, FloatingPointError) as exc:
            raise RuntimeIntegrationError("IMAGE_TECHNICAL_QC_INPUT_INVALID") from exc

        if report.status is QCStatus.ABSTAIN:
            decision = "ABSTAIN"
        elif report.status is QCStatus.REVIEW_REQUIRED:
            decision = "REVIEW_REQUIRED"
        elif report.status is QCStatus.WARNING:
            decision = "CONTINUE_WITH_WARNINGS"
        else:
            decision = "PASS"
        reasons = [
            check.rule_id or check.name
            for check in report.checks
            if check.status in {QCStatus.ABSTAIN, QCStatus.REVIEW_REQUIRED}
        ]
        report_payload = report.to_dict()
        reason_codes = [
            check.rule_id or check.name
            for check in report.checks
            if check.status in {QCStatus.ABSTAIN, QCStatus.REVIEW_REQUIRED}
        ]
        evidence = {
            **dict(inputs["image_representation"].evidence),
            **context.evidence(),
            "qc_ruleset_id": "ONCOPRECISION_TECHNICAL_QC",
            "qc_ruleset_version": report.ruleset_version,
            "qc_status": report.status.value,
            "ruleset_id": "ONCOPRECISION_TECHNICAL_QC",
            "ruleset_version": report.ruleset_version,
            "rule_results": hashlib.sha256(
                json.dumps(report_payload, sort_keys=True, separators=(",", ":"), default=str)
                .encode("utf-8")
            ).hexdigest(),
            "decision_and_reason_codes": json.dumps(
                {"decision": report.status.value, "reason_codes": reason_codes},
                sort_keys=True,
                separators=(",", ":"),
            ),
        }
        decision_payload = {
            "decision": decision,
            "reason_codes": reasons,
            "clinical_adequacy_assessed": False,
            "diagnostic_interpretation": False,
        }
        return {
            "image_qc_report": PortEnvelope(
                "QC_REPORT", CONTRACT_VERSION, self.module_id, report, evidence
            ),
            "image_qc_decision": PortEnvelope(
                "QC_DECISION", CONTRACT_VERSION, self.module_id, decision_payload, evidence
            ),
        }
