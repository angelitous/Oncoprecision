"""Validate the module/port graph without opening datasets or databases."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

_ALLOWED_STATES = {
    "IMPLEMENTED", "PARTIAL", "PROTOTYPE",
    "NOT_IMPLEMENTED", "BLOCKED", "SPECIFIED_ONLY",
}
_STORAGE_STATES = {"LOCAL_ONLY", "NOT_CONNECTED"}
_CONNECTION_STATES = {
    "CONTRACT_MAPPED_RUNTIME_WIRING_PENDING",
    "RUNTIME_CONFORMANCE_VERIFIED",
    "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED",
    "BLOCKED_BY_POLICY",
}
_RUNTIME_ADAPTER_FIELDS = {
    "adapter_id", "module_id", "entrypoint", "contract_version",
    "input_ports", "output_ports", "required_output_ports", "status",
    "conformance_test_path", "limitations",
}
_REQUIRED_MODULE_FIELDS = {
    "id", "block", "name", "state", "purpose", "why",
    "paths", "inputs", "outputs", "hard_limits",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda item: (_ for _ in ()).throw(ValueError("NONFINITE_JSON_VALUE")),
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("INTEGRATION_REGISTRY_UNREADABLE_OR_INVALID") from exc
    if not isinstance(value, dict):
        raise ValueError("INTEGRATION_REGISTRY_ROOT_NOT_OBJECT")
    return value


def _ports(module: Mapping[str, Any], name: str) -> dict[str, str] | None:
    items = module.get(name)
    if not isinstance(items, list):
        return None
    result: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        port_name, contract_type = item.get("name"), item.get("contract_type")
        if not isinstance(port_name, str) or not port_name:
            return None
        if not isinstance(contract_type, str) or not contract_type or port_name in result:
            return None
        result[port_name] = contract_type
    return result


def validate_platform_registry(
    payload: Mapping[str, Any],
    repository_root: Path,
) -> dict[str, Any]:
    """Validate IDs, repository paths, port compatibility and acyclic data dependencies."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    root_fields = {
        "schema_version", "registry_id", "version", "intended_use",
        "baseline_ref", "baseline_commit", "architecture_authority",
        "principles", "modules", "connections", "runtime_adapters", "control_links",
        "storage_adapters", "deferred_external_integrations",
    }
    if set(payload) != root_fields:
        errors.append({"code": "ROOT_FIELDS_INVALID", "path": ""})
    if payload.get("schema_version") != "1.0":
        errors.append({"code": "SCHEMA_VERSION_UNSUPPORTED", "path": "/schema_version"})
    if payload.get("registry_id") != "ONCOPRECISION-PLATFORM-INTEGRATION-REGISTRY":
        errors.append({"code": "REGISTRY_ID_INVALID", "path": "/registry_id"})
    if payload.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        errors.append({"code": "INTENDED_USE_INVALID", "path": "/intended_use"})

    modules = payload.get("modules")
    if not isinstance(modules, list) or not modules:
        errors.append({"code": "MODULES_REQUIRED", "path": "/modules"})
        modules = []
    by_id: dict[str, Mapping[str, Any]] = {}
    for index, module in enumerate(modules):
        pointer = f"/modules/{index}"
        if not isinstance(module, dict) or _REQUIRED_MODULE_FIELDS - set(module):
            errors.append({"code": "MODULE_RECORD_INVALID", "path": pointer})
            continue
        module_id = module.get("id")
        if not isinstance(module_id, str) or not module_id or module_id in by_id:
            errors.append({"code": "MODULE_ID_INVALID_OR_DUPLICATE", "path": pointer + "/id"})
            continue
        by_id[module_id] = module
        if module.get("state") not in _ALLOWED_STATES:
            errors.append({"code": "MODULE_STATE_INVALID", "path": pointer + "/state"})
        for field in ("paths", "hard_limits"):
            if not isinstance(module.get(field), list):
                errors.append({"code": "MODULE_LIST_FIELD_INVALID", "path": pointer + "/" + field})
        for field in ("inputs", "outputs"):
            parsed = _ports(module, field)
            if parsed is None:
                errors.append({"code": "PORT_LIST_INVALID", "path": pointer + "/" + field})
        paths = module.get("paths", [])
        if isinstance(paths, list):
            for relative in paths:
                if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
                    errors.append({"code": "SOURCE_PATH_INVALID", "path": pointer + "/paths"})
                    continue
                candidate = repository_root / relative
                try:
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(repository_root.resolve(strict=True))
                except (OSError, ValueError):
                    errors.append({"code": "SOURCE_PATH_MISSING_OR_OUTSIDE_REPOSITORY", "path": pointer + "/paths"})
        if module.get("state") in {"NOT_IMPLEMENTED", "BLOCKED", "SPECIFIED_ONLY"} and paths:
            warnings.append({"code": "NON_EXECUTABLE_MODULE_HAS_REFERENCE_PATHS", "path": pointer})

    adjacency: dict[str, set[str]] = {key: set() for key in by_id}
    indegree: dict[str, int] = {key: 0 for key in by_id}
    edges = payload.get("connections")
    if not isinstance(edges, list):
        errors.append({"code": "CONNECTIONS_REQUIRED", "path": "/connections"})
        edges = []
    seen_edges: set[tuple[str, str, str, str, str]] = set()
    for index, edge in enumerate(edges):
        pointer = f"/connections/{index}"
        if not isinstance(edge, dict):
            errors.append({"code": "CONNECTION_INVALID", "path": pointer})
            continue
        required_edge_fields = {
            "source", "target", "source_port", "target_port", "contract_type",
            "contract_version", "required_evidence", "status",
            "failure_semantics", "conformance_test_path",
        }
        if set(edge) != required_edge_fields:
            errors.append({"code": "CONNECTION_FIELDS_INVALID", "path": pointer})
            continue
        source, target = edge.get("source"), edge.get("target")
        if (
            not isinstance(source, str) or not isinstance(target, str)
            or source not in by_id or target not in by_id or source == target
        ):
            errors.append({"code": "CONNECTION_ENDPOINT_INVALID", "path": pointer})
            continue
        if edge.get("contract_version") != "1.0.0":
            errors.append({"code": "CONTRACT_VERSION_UNSUPPORTED", "path": pointer + "/contract_version"})
        evidence = edge.get("required_evidence")
        if not isinstance(evidence, list) or not evidence or any(
            not isinstance(item, str) or not item.strip() for item in evidence
        ):
            errors.append({"code": "CONNECTION_REQUIRED_EVIDENCE_INVALID", "path": pointer + "/required_evidence"})
        if edge.get("status") not in _CONNECTION_STATES:
            errors.append({"code": "CONNECTION_STATUS_INVALID", "path": pointer + "/status"})
        if not isinstance(edge.get("failure_semantics"), str) or not edge["failure_semantics"].strip():
            errors.append({"code": "CONNECTION_FAILURE_SEMANTICS_MISSING", "path": pointer + "/failure_semantics"})
        test_path = edge.get("conformance_test_path")
        if not isinstance(test_path, str) or not test_path or not (repository_root / test_path).is_file():
            errors.append({"code": "CONNECTION_CONFORMANCE_TEST_PATH_MISSING", "path": pointer + "/conformance_test_path"})
        source_ports = _ports(by_id[source], "outputs") or {}
        target_ports = _ports(by_id[target], "inputs") or {}
        source_port, target_port = edge.get("source_port"), edge.get("target_port")
        declared_type = edge.get("contract_type")
        if source_port not in source_ports:
            errors.append({"code": "SOURCE_PORT_NOT_DECLARED", "path": pointer + "/source_port"})
        if target_port not in target_ports:
            errors.append({"code": "TARGET_PORT_NOT_DECLARED", "path": pointer + "/target_port"})
        if (
            source_ports.get(source_port) is not None
            and target_ports.get(target_port) is not None
            and not (source_ports[source_port] == target_ports[target_port] == declared_type)
        ):
            errors.append({"code": "PORT_CONTRACT_TYPE_MISMATCH", "path": pointer + "/contract_type"})
        identity = (str(source), str(target), str(source_port), str(target_port), str(declared_type))
        if identity in seen_edges:
            errors.append({"code": "DUPLICATE_CONNECTION", "path": pointer})
        seen_edges.add(identity)
        if target not in adjacency[source]:
            adjacency[source].add(target)
            indegree[target] += 1


    runtime_adapters = payload.get("runtime_adapters")
    if not isinstance(runtime_adapters, list):
        errors.append({"code": "RUNTIME_ADAPTERS_INVALID", "path": "/runtime_adapters"})
        runtime_adapters = []
    adapter_by_module: dict[str, Mapping[str, Any]] = {}
    adapter_ids: set[str] = set()
    for index, adapter in enumerate(runtime_adapters):
        pointer = f"/runtime_adapters/{index}"
        if not isinstance(adapter, dict) or set(adapter) != _RUNTIME_ADAPTER_FIELDS:
            errors.append({"code": "RUNTIME_ADAPTER_RECORD_INVALID", "path": pointer})
            continue
        adapter_id = adapter.get("adapter_id")
        module_id = adapter.get("module_id")
        if (
            not isinstance(adapter_id, str) or not adapter_id.strip()
            or adapter_id in adapter_ids
        ):
            errors.append({"code": "RUNTIME_ADAPTER_ID_INVALID_OR_DUPLICATE", "path": pointer + "/adapter_id"})
        else:
            adapter_ids.add(adapter_id)
        if (
            not isinstance(module_id, str) or module_id not in by_id
            or module_id in adapter_by_module
        ):
            errors.append({"code": "RUNTIME_ADAPTER_MODULE_INVALID_OR_DUPLICATE", "path": pointer + "/module_id"})
            continue
        adapter_by_module[module_id] = adapter
        if by_id[module_id].get("state") in {"BLOCKED", "NOT_IMPLEMENTED", "SPECIFIED_ONLY"}:
            errors.append({"code": "RUNTIME_ADAPTER_MODULE_NOT_EXECUTABLE", "path": pointer + "/module_id"})
        for field in ("entrypoint", "contract_version", "status", "conformance_test_path"):
            if not isinstance(adapter.get(field), str) or not adapter[field].strip():
                errors.append({"code": "RUNTIME_ADAPTER_FIELD_INVALID", "path": pointer + "/" + field})
        if adapter.get("contract_version") != "1.0.0":
            errors.append({"code": "RUNTIME_ADAPTER_CONTRACT_VERSION_UNSUPPORTED", "path": pointer + "/contract_version"})
        if adapter.get("status") != "RUNTIME_ENABLED":
            errors.append({"code": "RUNTIME_ADAPTER_STATUS_INVALID", "path": pointer + "/status"})
        for field, port_field in (("input_ports", "inputs"), ("output_ports", "outputs")):
            declared = adapter.get(field)
            module_ports = _ports(by_id[module_id], port_field) or {}
            if (
                not isinstance(declared, dict)
                or any(not isinstance(key, str) or not isinstance(value, str)
                       for key, value in declared.items())
                or not set(declared).issubset(module_ports)
                or any(module_ports[key] != value for key, value in declared.items())
            ):
                errors.append({"code": "RUNTIME_ADAPTER_PORT_CONTRACT_MISMATCH", "path": pointer + "/" + field})
        required_outputs = adapter.get("required_output_ports")
        output_ports = adapter.get("output_ports")
        if (
            not isinstance(required_outputs, list)
            or not required_outputs
            or len(required_outputs) != len(set(required_outputs))
            or not isinstance(output_ports, dict)
            or not set(required_outputs).issubset(output_ports)
            or any(not isinstance(item, str) or not item for item in required_outputs)
        ):
            errors.append({"code": "RUNTIME_ADAPTER_REQUIRED_OUTPUTS_INVALID", "path": pointer + "/required_output_ports"})
        test_path = adapter.get("conformance_test_path")
        if (
            not isinstance(test_path, str) or not test_path
            or Path(test_path).is_absolute()
            or not (repository_root / test_path).is_file()
        ):
            errors.append({"code": "RUNTIME_ADAPTER_TEST_PATH_INVALID", "path": pointer + "/conformance_test_path"})
        limitations = adapter.get("limitations")
        if not isinstance(limitations, list) or not limitations or any(
            not isinstance(item, str) or not item.strip() for item in limitations
        ):
            errors.append({"code": "RUNTIME_ADAPTER_LIMITATIONS_REQUIRED", "path": pointer + "/limitations"})

    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        if edge.get("status") == "RUNTIME_CONFORMANCE_VERIFIED":
            source, target = edge.get("source"), edge.get("target")
            if source not in adapter_by_module or target not in adapter_by_module:
                errors.append({
                    "code": "VERIFIED_EDGE_REQUIRES_BOTH_RUNTIME_ADAPTERS",
                    "path": f"/connections/{index}/status",
                })
            else:
                source_outputs = adapter_by_module[source].get("output_ports", {})
                target_inputs = adapter_by_module[target].get("input_ports", {})
                if (
                    edge.get("source_port") not in source_outputs
                    or edge.get("target_port") not in target_inputs
                    or source_outputs.get(edge.get("source_port")) != edge.get("contract_type")
                    or target_inputs.get(edge.get("target_port")) != edge.get("contract_type")
                ):
                    errors.append({
                        "code": "VERIFIED_EDGE_PORT_NOT_IMPLEMENTED_BY_ADAPTERS",
                        "path": f"/connections/{index}",
                    })
            if edge.get("conformance_test_path") != "tests/test_platform_runtime.py":
                errors.append({
                    "code": "VERIFIED_EDGE_RUNTIME_TEST_PATH_INVALID",
                    "path": f"/connections/{index}/conformance_test_path",
                })
        elif edge.get("status") == "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED":
            target = edge.get("target")
            target_adapter = adapter_by_module.get(target)
            target_inputs = target_adapter.get("input_ports", {}) if target_adapter else {}
            if target_adapter is None:
                errors.append({
                    "code": "CONSUMER_VERIFIED_EDGE_REQUIRES_TARGET_ADAPTER",
                    "path": f"/connections/{index}/status",
                })
            elif (
                edge.get("target_port") not in target_inputs
                or target_inputs.get(edge.get("target_port")) != edge.get("contract_type")
            ):
                errors.append({
                    "code": "CONSUMER_VERIFIED_EDGE_PORT_NOT_IMPLEMENTED",
                    "path": f"/connections/{index}",
                })
        elif edge.get("status") == "BLOCKED_BY_POLICY":
            source, target = edge.get("source"), edge.get("target")
            if (
                by_id.get(source, {}).get("state") != "BLOCKED"
                and by_id.get(target, {}).get("state") != "BLOCKED"
            ):
                errors.append({
                    "code": "POLICY_BLOCKED_EDGE_HAS_NO_BLOCKED_ENDPOINT",
                    "path": f"/connections/{index}/status",
                })
            if source == "malignancy" or target == "malignancy":
                if "malignancy" in adapter_by_module:
                    errors.append({
                        "code": "MALIGNANCY_RUNTIME_ADAPTER_FORBIDDEN",
                        "path": "/runtime_adapters",
                    })
                if edge.get("failure_semantics") != "BLOCK_MALIGNANCY_TASK_AND_EMIT_NO_VALID_LESION_LINKED_PATHOLOGY_REFERENCE":
                    errors.append({
                        "code": "MALIGNANCY_BLOCK_SEMANTICS_INVALID",
                        "path": f"/connections/{index}/failure_semantics",
                    })

    queue = [node for node, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        node = queue.pop()
        visited += 1
        for child in adjacency[node]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if visited != len(by_id):
        errors.append({"code": "DATAFLOW_GRAPH_CYCLE", "path": "/connections"})

    if "experiment_intelligence" not in by_id:
        errors.append({"code": "EXPERIMENT_CONTROL_PLANE_MISSING", "path": "/modules"})
    links = payload.get("control_links")
    if not isinstance(links, list):
        errors.append({"code": "CONTROL_LINKS_INVALID", "path": "/control_links"})
        links = []
    for index, item in enumerate(links):
        if not isinstance(item, dict) or item.get("controller") not in by_id:
            errors.append({"code": "CONTROL_LINK_INVALID", "path": f"/control_links/{index}"})
            continue
        targets = item.get("orchestrates")
        if not isinstance(targets, list) or any(target not in by_id for target in targets):
            errors.append({"code": "CONTROL_TARGET_UNKNOWN", "path": f"/control_links/{index}/orchestrates"})

    storage = payload.get("storage_adapters")
    if not isinstance(storage, list) or not storage:
        errors.append({"code": "STORAGE_ADAPTERS_REQUIRED", "path": "/storage_adapters"})
        storage = []
    for index, adapter in enumerate(storage):
        pointer = f"/storage_adapters/{index}"
        if not isinstance(adapter, dict) or not isinstance(adapter.get("adapter_id"), str):
            errors.append({"code": "STORAGE_ADAPTER_INVALID", "path": pointer})
            continue
        if adapter.get("state") not in _STORAGE_STATES:
            errors.append({"code": "STORAGE_ADAPTER_STATE_INVALID", "path": pointer + "/state"})
        if adapter.get("state") == "NOT_CONNECTED" and any(
            key in adapter for key in ("endpoint", "connection_string", "password", "token", "dsn")
        ):
            errors.append({"code": "UNCONNECTED_ADAPTER_CREDENTIALS_FORBIDDEN", "path": pointer})

    authority = payload.get("architecture_authority")
    try:
        authority_path = (repository_root / str(authority)).resolve(strict=True)
        authority_path.relative_to(repository_root.resolve(strict=True))
    except (OSError, ValueError):
        errors.append({"code": "ARCHITECTURE_AUTHORITY_MISSING", "path": "/architecture_authority"})

    incomplete = sorted(
        key for key, value in by_id.items()
        if value.get("state") in {"PARTIAL", "PROTOTYPE"}
    )
    not_executable = sorted(
        key for key, value in by_id.items()
        if value.get("state") in {"NOT_IMPLEMENTED", "BLOCKED", "SPECIFIED_ONLY"}
    )
    unconnected = sorted(
        item["adapter_id"] for item in storage
        if isinstance(item, dict) and item.get("state") == "NOT_CONNECTED"
    )
    runtime_verified_edges = sum(
        isinstance(edge, dict) and edge.get("status") == "RUNTIME_CONFORMANCE_VERIFIED"
        for edge in edges
    )
    consumer_verified_edges = sum(
        isinstance(edge, dict)
        and edge.get("status") == "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED"
        for edge in edges
    )
    blocked_edges = sum(
        isinstance(edge, dict) and edge.get("status") == "BLOCKED_BY_POLICY"
        for edge in edges
    )
    eligible_edges = len(edges) - blocked_edges
    active_edges_verified = runtime_verified_edges + consumer_verified_edges
    ok = not errors
    readiness = "INTEGRATION_FOUNDATION_VALIDATED" if ok else "INTEGRATION_FOUNDATION_INVALID"
    if ok and (incomplete or not_executable or unconnected):
        readiness = "PARTIAL_IMPLEMENTATION_AND_EXTERNAL_ADAPTERS_DEFERRED"
    return {
        "schema_version": "1.0",
        "validation_status": "PASS" if ok else "FAIL",
        "platform_readiness": readiness,
        "module_count": len(by_id),
        "connection_count": len(edges),
        "runtime_adapter_count": len(adapter_by_module),
        "runtime_connections_verified": runtime_verified_edges,
        "consumer_connections_verified": consumer_verified_edges,
        "blocked_connections": blocked_edges,
        "eligible_connections": eligible_edges,
        "active_connections_verified": active_edges_verified,
        "all_runtime_connections_verified": runtime_verified_edges == len(edges),
        "all_non_blocked_connections_verified": active_edges_verified == eligible_edges,
        "partial_modules": incomplete,
        "non_executable_modules": not_executable,
        "external_adapters_not_connected": unconnected,
        "error_count": len(errors),
        "errors": errors,
        "warnings": warnings,
        "claims": {
            "database_connections_created": False,
            "external_dicom_archives_connected": False,
            "runtime_connections_verified": runtime_verified_edges,
            "consumer_connections_verified": consumer_verified_edges,
            "blocked_connections": blocked_edges,
            "real_datasets_accessed": False,
            "scientific_performance_validated": False,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the OncoPrecision module integration registry.")
    parser.add_argument("--registry", type=Path, default=Path("docs/integration/platform_module_registry.json"))
    parser.add_argument("--root", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    try:
        root = args.root.expanduser().resolve(strict=True)
        path = args.registry.expanduser()
        if not path.is_absolute():
            path = root / path
        report = validate_platform_registry(_read_json(path), root)
    except (OSError, ValueError) as exc:
        report = {
            "schema_version": "1.0",
            "validation_status": "FAIL",
            "platform_readiness": "INTEGRATION_FOUNDATION_INVALID",
            "error_count": 1,
            "errors": [{"code": str(exc), "path": ""}],
        }
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report["validation_status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
