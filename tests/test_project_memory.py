import json
from pathlib import Path

import pytest

from oncoprecision.project_memory import (
    ProjectMemoryError,
    checkpoint,
    context,
    refresh_index,
    search,
    show,
    verify_memory,
)


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs" / "decisions").mkdir(parents=True)
    (root / "docs" / "research" / "registry").mkdir(parents=True)
    (root / "src" / "oncoprecision" / "datasets").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "contracts").mkdir()
    (root / "examples").mkdir()
    (root / "solutions").mkdir()
    (root / "reports" / "research" / "mammo_mx").mkdir(parents=True)
    (root / "datasets" / "raw").mkdir(parents=True)
    (root / "models").mkdir()
    (root / "docs" / "decisions" / "ADR-0001.md").write_text(
        "# Selective source retrieval\n\nUse bounded cache leases and stable locators.\n\nSelective HTTP retrieval must preserve content-addressed source rehydration provenance.\n",
        encoding="utf-8",
    )
    (root / "docs" / "research" / "registry" / "datasets.json").write_text(
        json.dumps({"registry_id": "DATASET-SOURCE-REGISTRY", "status": "PENDING"}),
        encoding="utf-8",
    )
    (root / "src" / "oncoprecision" / "datasets" / "provider.py").write_text(
        '"""A source adapter for selective DICOM retrieval."""\n',
        encoding="utf-8",
    )
    (root / "tests" / "test_provider.py").write_text("def test_provider():\n    assert True\n",
                                                        encoding="utf-8")
    (root / "contracts" / "dataset.v1.json").write_text(json.dumps({"contract_id": "DATASET-V1"}), encoding="utf-8")
    (root / "examples" / "campaign.example.json").write_text(json.dumps({"campaign_id": "EXAMPLE-CAMPAIGN"}), encoding="utf-8")
    (root / "solutions" / "integration-checkpoint.json").write_text(json.dumps({"repository": "OncoPrecision"}), encoding="utf-8")
    (root / "datasets" / "raw" / "patient.dcm").write_bytes(b"private-image-payload")
    (root / "models" / "weights.pt").write_bytes(b"model-payload")
    (root / "reports" / "research" / "mammo_mx" / "privacy-audit.json").write_text(json.dumps({"sop_instance_uid": "1.2.840.113619.UID"}), encoding="utf-8")
    active = {
        "schema_version": "1.0",
        "project_id": "ONCOPRECISION",
        "project_status": "RESEARCH_ONLY",
        "active_workstream": "selective source retrieval",
        "current_summary": "Implement and verify the memory layer.",
        "active_analysis": {
            "analysis_id": "MEMORY-TEST",
            "title": "Project memory tests",
            "research_question": "Can project context be retrieved without loading all files?",
            "objective": "Verify bounded metadata retrieval.",
            "status": "TEST_FIXTURE",
            "verified_findings": [],
            "hypotheses": [],
            "open_questions": [],
            "evidence_refs": [],
            "limitations": [],
        },
        "completed": [],
        "decisions": [],
        "blockers": [],
        "next_actions": ["Run targeted tests."],
        "canonical_sources": ["docs/decisions/ADR-0001.md"],
    }
    memory = root / "docs" / "memory"
    memory.mkdir()
    (memory / "ACTIVE_CONTEXT.json").write_text(
        json.dumps(active), encoding="utf-8"
    )
    return root


def test_refresh_index_includes_source_adapters_but_excludes_raw_payloads(tmp_path):
    root = _workspace(tmp_path)
    report = refresh_index(root)

    catalog = json.loads((root / "docs/memory/catalog.json").read_text(encoding="utf-8"))
    indexed_paths = {record["path"] for record in catalog["records"]}

    assert report["status"] == "PASS"
    assert report["record_count"] == len(catalog["records"])
    assert "docs/decisions/ADR-0001.md" in indexed_paths
    assert "src/oncoprecision/datasets/provider.py" in indexed_paths
    assert "contracts/dataset.v1.json" in indexed_paths
    assert "examples/campaign.example.json" in indexed_paths
    assert "solutions/integration-checkpoint.json" in indexed_paths
    assert "datasets/raw/patient.dcm" not in indexed_paths
    assert "models/weights.pt" not in indexed_paths
    assert "reports/research/mammo_mx/privacy-audit.json" not in indexed_paths
    assert "docs/memory/ACTIVE_CONTEXT.json" not in indexed_paths


def test_search_returns_hash_linked_excerpt_with_bounded_payload(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)

    report = search(root, "selective source retrieval", max_tokens=1000)
    assert report["status"] == "PASS"
    assert report["result_count"] >= 1
    assert report["estimated_tokens"] <= 1000
    assert report["results"][0]["path"] == "docs/decisions/ADR-0001.md"
    assert report["results"][0]["sha256"]
    assert report["results"][0]["line_start"] >= 1


def test_context_loads_only_active_capsule_and_targeted_evidence(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)

    report = context(root, query="bounded cache leases", max_tokens=1200)
    assert report["status"] == "PASS"
    assert report["active_workstream"] == "selective source retrieval"
    assert report["active_analysis"]["analysis_id"] == "MEMORY-TEST"
    assert report["memory_integrity"]["status"] == "PASS"
    assert report["estimated_tokens"] <= 1200
    assert report["retrieved_evidence"]


def test_checkpoint_is_append_only_hash_chained_and_updates_active_context(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)
    payload_path = tmp_path / "checkpoint-input.json"
    payload_path.write_text(json.dumps({
        "summary": "The metadata index and context retrieval tests passed.",
        "completed": ["Metadata-only catalog generation."],
        "decisions": ["Keep the active capsule outside its own catalog hash."],
        "blockers": [],
        "next_actions": ["Run exact-head CI."],
        "source_refs": ["docs/decisions/ADR-0001.md"],
        "active_analysis": {
            "analysis_id": "MEMORY-TEST-UPDATED",
            "title": "Updated analysis state",
            "research_question": "Did the bounded project-memory workflow pass its synthetic checks?",
            "objective": "Preserve the current analysis position.",
            "status": "SYNTHETIC_TESTS_PASSED_CI_PENDING",
            "verified_findings": ["The checkpoint chain is integrity checked."],
            "hypotheses": [],
            "open_questions": ["Exact-head CI."],
            "evidence_refs": ["tests/test_project_memory.py"],
            "limitations": ["No real-world data validation."],
        },
    }), encoding="utf-8")

    result = checkpoint(root, payload_path)
    integrity = verify_memory(root)
    active = json.loads((root / "docs/memory/ACTIVE_CONTEXT.json").read_text(encoding="utf-8"))

    assert result["status"] == "PASS"
    assert result["checkpoint_count"] == 1
    assert integrity["status"] == "PASS"
    assert integrity["checkpoint_chain"]["count"] == 1
    assert active["last_checkpoint"] == result["checkpoint_id"]
    assert active["current_summary"] == "The metadata index and context retrieval tests passed."
    assert active["active_analysis"]["analysis_id"] == "MEMORY-TEST-UPDATED"


def test_modified_source_marks_catalog_stale_and_show_rejects_unknown_ids(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)
    (root / "docs/decisions/ADR-0001.md").write_text("# Changed\n\nNew source state.\n",
                                                       encoding="utf-8")

    report = verify_memory(root)
    assert report["status"] == "STALE"
    assert report["stale_count"] == 1
    with pytest.raises(ProjectMemoryError, match="MEMORY_CATALOG_STALE_REFRESH_REQUIRED"):
        search(root, "selective source retrieval")

    with pytest.raises(ProjectMemoryError, match="MEMORY_RECORD_NOT_FOUND"):
        show(root, "missing:record")


def test_checkpoint_hash_chain_detects_tampering(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)
    payload_path = tmp_path / "checkpoint-input.json"
    payload_path.write_text(json.dumps({
        "summary": "Checkpoint for tamper test.",
        "completed": [],
        "decisions": [],
        "blockers": [],
        "next_actions": [],
        "source_refs": [],
    }), encoding="utf-8")
    checkpoint(root, payload_path)

    log = root / "docs/memory/CHECKPOINTS.jsonl"
    record = json.loads(log.read_text(encoding="utf-8"))
    record["summary"] = "Tampered."
    log.write_text(json.dumps(record) + "\n", encoding="utf-8")

    with pytest.raises(ProjectMemoryError, match="MEMORY_CHECKPOINT_CHAIN_INVALID"):
        verify_memory(root)



def test_context_bootstraps_catalog_when_missing(tmp_path):
    root = _workspace(tmp_path)
    assert not (root / "docs/memory/catalog.json").exists()

    report = context(root, max_tokens=1200)

    assert report["status"] == "PASS"
    assert (root / "docs/memory/catalog.json").is_file()
    assert report["memory_integrity"]["status"] == "PASS"


def test_top_level_cli_routes_memory_context(tmp_path, monkeypatch, capsys):
    import sys

    from oncoprecision.cli import main as cli_main

    root = _workspace(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(sys, "argv", ["oncoprecision", "memory", "context"])
    assert cli_main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["project_id"] == "ONCOPRECISION"
    assert output["memory_integrity"]["status"] == "PASS"



def test_search_indexes_body_keywords_not_only_titles_and_headings(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)

    report = search(root, "content-addressed source rehydration", max_tokens=1000)

    assert report["result_count"] >= 1
    assert report["results"][0]["path"] == "docs/decisions/ADR-0001.md"
    assert "content-addressed source rehydration" in report["results"][0]["excerpt"]



def test_active_capsule_must_point_to_the_latest_checkpoint_hash(tmp_path):
    root = _workspace(tmp_path)
    refresh_index(root)
    payload_path = tmp_path / "checkpoint-input.json"
    payload_path.write_text(json.dumps({
        "summary": "A valid checkpoint.",
        "completed": [],
        "decisions": [],
        "blockers": [],
        "next_actions": [],
        "source_refs": [],
    }), encoding="utf-8")
    checkpoint(root, payload_path)

    active_path = root / "docs/memory/ACTIVE_CONTEXT.json"
    active = json.loads(active_path.read_text(encoding="utf-8"))
    active["last_checkpoint_sha256"] = "0" * 64
    active_path.write_text(json.dumps(active), encoding="utf-8")

    with pytest.raises(ProjectMemoryError, match="MEMORY_ACTIVE_CHECKPOINT_POINTER_MISMATCH"):
        verify_memory(root)



def test_context_compresses_long_active_analysis_to_requested_budget(tmp_path):
    root = _workspace(tmp_path)
    active_path = root / "docs/memory/ACTIVE_CONTEXT.json"
    active = json.loads(active_path.read_text(encoding="utf-8"))
    analysis = active["active_analysis"]
    analysis["research_question"] = "Research question " * 100
    analysis["objective"] = "Objective " * 100
    analysis["verified_findings"] = ["Verified evidence statement " * 20 for _ in range(20)]
    analysis["hypotheses"] = ["Hypothesis under review " * 20 for _ in range(20)]
    analysis["open_questions"] = ["Open research question " * 20 for _ in range(20)]
    analysis["evidence_refs"] = ["docs/decisions/ADR-0001.md"] * 20
    analysis["limitations"] = ["Known limitation " * 20 for _ in range(20)]
    active_path.write_text(json.dumps(active), encoding="utf-8")

    report = context(root, query="bounded cache leases", max_tokens=1200)

    assert report["estimated_tokens"] <= 1200
    assert len(report["active_analysis"]["verified_findings"]) <= 3
    assert len(report["active_analysis"]["open_questions"]) <= 5
