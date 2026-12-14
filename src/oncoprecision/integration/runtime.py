"""Typed, fail-closed runtime handoffs for the OncoPrecision module graph.

Only explicitly injected adapters execute. Registry data never imports plugins,
runs commands, or creates experiment records.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from oncoprecision.contracts import ImageMetadata, QCStatus
from oncoprecision.dicom.reader import read_dicom
from oncoprecision.dicom.representations import (
    PixelRepresentation,
    derive_modality_representation,
    stored_representation,
)
from oncoprecision.domain.profile import profile_image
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
            if dict(adapter.input_contracts) != _port_map(module, "inputs"):
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_INPUT_CONTRACT_MISMATCH")
            if dict(adapter.output_contracts) != _port_map(module, "outputs"):
                raise RuntimeIntegrationError("RUNTIME_ADAPTER_OUTPUT_CONTRACT_MISMATCH")
        for edge in self.edges:
            if not isinstance(edge, Mapping) or edge.get("contract_version") != CONTRACT_VERSION:
                raise RuntimeIntegrationError("RUNTIME_EDGE_CONTRACT_VERSION_UNSUPPORTED")

    def execute(
        self,
        initial_outputs: Mapping[str, Mapping[str, PortEnvelope]],
        context: RuntimeContext,
    ) -> RuntimeExecution:
        outputs: dict[str, dict[str, PortEnvelope]] = {}
        module_results: dict[str, ModuleExecution] = {}
        edge_statuses = {edge_key(edge): "NOT_REACHED" for edge in self.edges}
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

        for module_id in self.order:
            adapter = self.adapters.get(module_id)
            incoming = [edge for edge in self.edges if edge.get("target") == module_id]
            if adapter is None:
                for edge in incoming:
                    edge_statuses[edge_key(edge)] = "ADAPTER_NOT_REGISTERED"
                continue
            if not incoming:
                module_results[module_id] = ModuleExecution(
                    module_id, "NOT_EXECUTED", ("RUNTIME_INPUT_EDGES_MISSING",)
                )
                continue

            input_values: dict[str, PortEnvelope] = {}
            failure: str | None = None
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
                if not isinstance(produced, Mapping) or set(produced) != set(
                    adapter.output_contracts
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
                outputs[module_id] = normalized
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
                edge_statuses[edge_key(edge)] = (
                    "RUNTIME_CONFORMANCE_VERIFIED"
                    if source in executed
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
        evidence = {
            **dict(inputs["image_representation"].evidence),
            **context.evidence(),
            "qc_ruleset_version": report.ruleset_version,
            "qc_status": report.status.value,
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
