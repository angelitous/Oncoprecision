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
    assert report["module_count"] == 17
    assert report["connection_count"] >= 25
    assert report["claims"]["database_connections_created"] is False
    assert report["runtime_adapter_count"] == 3
    assert report["runtime_connections_verified"] == 3
    assert report["all_runtime_connections_verified"] is False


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
        }
        if edge["status"] == "RUNTIME_CONFORMANCE_VERIFIED":
            assert edge["conformance_test_path"] == "tests/test_platform_runtime.py"
        else:
            assert edge["conformance_test_path"] == "tests/test_platform_integration_registry.py"


def test_only_image_intelligence_to_image_qc_edges_are_runtime_verified():
    payload = _load()
    verified = [edge for edge in payload["connections"]
                if edge["status"] == "RUNTIME_CONFORMANCE_VERIFIED"
                and edge["source"] == "image_intelligence"
                and edge["target"] == "image_qc"]
    assert len(verified) == 2
    assert {(edge["source"], edge["target"], edge["contract_type"]) for edge in verified} == {
        ("image_intelligence", "image_qc", "IMAGE_REPRESENTATION"),
        ("image_intelligence", "image_qc", "IMAGE_METADATA"),
    }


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


def test_data_intelligence_adapter_declares_only_implemented_outputs():
    payload = _load()
    adapter = next(item for item in payload["runtime_adapters"]
                   if item["module_id"] == "data_intelligence")
    assert adapter["input_ports"] == {"source_inventory": "SOURCE_INVENTORY"}
    assert adapter["output_ports"] == {
        "dataset_snapshot": "DATASET_SNAPSHOT",
        "admitted_asset": "ADMITTED_IMAGE_ASSET",
    }
    assert adapter["required_output_ports"] == ["dataset_snapshot"]
    assert "annotation_set" not in adapter["output_ports"]
    assert "patient_split" not in adapter["output_ports"]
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
