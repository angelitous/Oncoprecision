from __future__ import annotations
import json
from pathlib import Path

from oncoprecision.integration.registry import validate_platform_registry

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "integration" / "platform_module_registry.json"


def _load() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def test_registry_declares_modules_and_type_compatible_acyclic_edges():
    report = validate_platform_registry(_load(), ROOT)
    assert report["validation_status"] == "PASS", report["errors"]
    assert report["module_count"] == 18
    assert report["connection_count"] == 33
    assert report["claims"]["database_connections_created"] is False
    assert report["runtime_adapter_count"] == 14
    assert report["runtime_connections_verified"] == 30
    assert report["consumer_connections_verified"] == 0
    assert report["blocked_connections"] == 3
    assert report["eligible_connections"] == 30
    assert report["active_connections_verified"] == 30
    assert report["all_runtime_connections_verified"] is False
    assert report["all_non_blocked_connections_verified"] is True


def test_rejects_unknown_connection_module():
    payload = _load()
    payload["connections"].append({
        "source": "missing", "target": "image_intelligence",
        "source_port": "x", "target_port": "admitted_asset",
        "contract_type": "ADMITTED_IMAGE_ASSET",
        "contract_version": "1.0.0",
        "required_evidence": ["source_identity", "content_hash"],
        "status": "CONTRACT_MAPPED_RUNTIME_WIRING_PENDING",
        "failure_semantics": "ABSTAIN_AND_EMIT_STABLE_REASON_CODE",
        "conformance_test_path": "tests/test_platform_integration_registry.py",
    })
    report = validate_platform_registry(payload, ROOT)
    assert "CONNECTION_ENDPOINT_INVALID" in {item["code"] for item in report["errors"]}


def test_rejects_contract_type_mismatch():
    payload = _load()
    payload["connections"][0]["contract_type"] = "RAW_PHI"
    report = validate_platform_registry(payload, ROOT)
    assert "PORT_CONTRACT_TYPE_MISMATCH" in {item["code"] for item in report["errors"]}


def test_rejects_cycles_in_dataflow_graph():
    payload = _load()
    payload["connections"].append({
        "source": "research_interface", "target": "data_intelligence",
        "source_port": "research_dossier", "target_port": "source_inventory",
        "contract_type": "SOURCE_INVENTORY",
        "contract_version": "1.0.0",
        "required_evidence": ["source_identity", "content_hash"],
        "status": "CONTRACT_MAPPED_RUNTIME_WIRING_PENDING",
        "failure_semantics": "ABSTAIN_AND_EMIT_STABLE_REASON_CODE",
        "conformance_test_path": "tests/test_platform_integration_registry.py",
    })
    report = validate_platform_registry(payload, ROOT)
    assert "DATAFLOW_GRAPH_CYCLE" in {item["code"] for item in report["errors"]}


def test_unconnected_storage_adapter_cannot_contain_credentials():
    payload = _load()
    payload["storage_adapters"][3]["connection_string"] = "postgresql://do-not-use"
    report = validate_platform_registry(payload, ROOT)
    assert "UNCONNECTED_ADAPTER_CREDENTIALS_FORBIDDEN" in {item["code"] for item in report["errors"]}


def test_report_never_calls_partial_platform_fully_ready():
    report = validate_platform_registry(_load(), ROOT)
    assert report["platform_readiness"] == "PARTIAL_IMPLEMENTATION_AND_EXTERNAL_ADAPTERS_DEFERRED"
    assert report["non_executable_modules"]
    assert report["external_adapters_not_connected"]


def test_every_connection_declares_version_required_evidence_failure_and_conformance():
    payload = _load()
    for edge in payload["connections"]:
        assert edge["contract_version"] == "1.0.0"
        assert edge["required_evidence"]
        assert edge["failure_semantics"]
        assert edge["status"] in {
            "CONTRACT_MAPPED_RUNTIME_WIRING_PENDING",
            "RUNTIME_CONFORMANCE_VERIFIED",
            "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED",
            "BLOCKED_BY_POLICY",
        }
        if edge["status"] in {
            "RUNTIME_CONFORMANCE_VERIFIED",
            "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED",
            "BLOCKED_BY_POLICY",
        }:
            assert edge["conformance_test_path"] == "tests/test_platform_runtime.py"
        else:
            assert edge["conformance_test_path"] == "tests/test_platform_integration_registry.py"


def test_all_eligible_edges_are_verified_and_malignancy_edges_are_blocked():
    payload = _load()
    active = [edge for edge in payload["connections"] if edge["status"] != "BLOCKED_BY_POLICY"]
    blocked = [edge for edge in payload["connections"] if edge["status"] == "BLOCKED_BY_POLICY"]
    assert len(payload["connections"]) == 33
    assert len(active) == 30
    assert len([edge for edge in active if edge["status"] == "RUNTIME_CONFORMANCE_VERIFIED"]) == 30
    assert len([edge for edge in active if edge["status"] == "RUNTIME_INPUT_CONSUMER_CONFORMANCE_VERIFIED"]) == 0
    assert len(blocked) == 3
    assert all(edge["source"] == "malignancy" or edge["target"] == "malignancy" for edge in blocked)


def test_research_space_infrastructure_is_separate_from_dataflow():
    payload = _load()
    module = next(item for item in payload["modules"] if item["id"] == "research_space_infrastructure")
    assert module["state"] == "SPECIFIED_ONLY"
    assert module["inputs"] == [] and module["outputs"] == []
    assert not any(edge["source"] == module["id"] or edge["target"] == module["id"] for edge in payload["connections"])


def test_malignancy_has_no_runtime_adapter_and_remains_blocked():
    payload = _load()
    assert next(item for item in payload["modules"] if item["id"] == "malignancy")["state"] == "BLOCKED"
    assert all(item["module_id"] != "malignancy" for item in payload["runtime_adapters"])


def test_verified_edge_requires_registered_adapters_on_both_sides():
    payload = _load()
    payload["runtime_adapters"] = [
        adapter for adapter in payload["runtime_adapters"]
        if adapter["module_id"] != "image_qc"
    ]
    report = validate_platform_registry(payload, ROOT)
    assert "VERIFIED_EDGE_REQUIRES_BOTH_RUNTIME_ADAPTERS" in {
        item["code"] for item in report["errors"]
    }


def test_runtime_adapter_ports_must_match_canonical_module_ports():
    payload = _load()
    payload["runtime_adapters"][0]["input_ports"]["admitted_asset"] = "RAW_DICOM"
    report = validate_platform_registry(payload, ROOT)
    assert "RUNTIME_ADAPTER_PORT_CONTRACT_MISMATCH" in {
        item["code"] for item in report["errors"]
    }


def test_rejects_connection_without_required_evidence():
    payload = _load()
    payload["connections"][0]["required_evidence"] = []
    report = validate_platform_registry(payload, ROOT)
    assert "CONNECTION_REQUIRED_EVIDENCE_INVALID" in {item["code"] for item in report["errors"]}


def test_data_intelligence_adapter_declares_governed_and_optional_spatial_outputs():
    payload = _load()
    adapter = next(item for item in payload["runtime_adapters"]
                   if item["module_id"] == "data_intelligence")
    assert adapter["input_ports"] == {"source_inventory": "SOURCE_INVENTORY"}
    assert adapter["output_ports"] == {
        "dataset_snapshot": "DATASET_SNAPSHOT",
        "admitted_asset": "ADMITTED_IMAGE_ASSET",
        "annotation_set": "ANNOTATION_SET",
        "patient_split": "PATIENT_SPLIT",
    }
    # Spatial outputs are optional until a source manifest passes all admission gates.
    assert adapter["required_output_ports"] == ["dataset_snapshot"]
    assert "pathology_linkage" not in adapter["output_ports"]
    assert "pathology_linkage" not in adapter["output_ports"]


def test_data_to_image_edge_requires_the_implemented_admitted_asset_port():
    payload = _load()
    edge = next(item for item in payload["connections"]
                if item["source"] == "data_intelligence"
                and item["target"] == "image_intelligence"
                and item["contract_type"] == "ADMITTED_IMAGE_ASSET")
    assert edge["status"] == "RUNTIME_CONFORMANCE_VERIFIED"
    assert edge["conformance_test_path"] == "tests/test_platform_runtime.py"


def test_verified_edge_rejects_optional_output_not_declared_by_adapter():
    payload = _load()
    adapter = next(item for item in payload["runtime_adapters"]
                   if item["module_id"] == "data_intelligence")
    adapter["output_ports"].pop("admitted_asset")
    report = validate_platform_registry(payload, ROOT)
    assert "VERIFIED_EDGE_PORT_NOT_IMPLEMENTED_BY_ADAPTERS" in {
        item["code"] for item in report["errors"]
    }


def test_blocked_malignancy_edges_are_policy_blocked_not_executable():
    report = validate_platform_registry(_load(), ROOT)
    assert report["blocked_connections"] == 3
    assert report["all_non_blocked_connections_verified"] is True
