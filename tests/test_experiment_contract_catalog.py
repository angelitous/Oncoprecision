"""Offline structural tests for the OncoPrecision contract catalog.

These tests check parseability, local reference existence, fixture graph invariants,
and API surface declarations. They are not a substitute for end-to-end runtime tests.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
SCHEMAS = CONTRACTS / "v1"
EXAMPLE = CONTRACTS / "examples" / "experiment-multimodel-independent.v1.json"
DRAFT = "https://json-schema.org/draft/2020-12/schema"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_refs(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str):
                yield item
            else:
                yield from local_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from local_refs(item)


def assert_acyclic(pathways):
    graph = {item["pathway_id"]: set(item.get("depends_on", [])) for item in pathways}
    if len(graph) != len(pathways):
        raise AssertionError("pathway_id values must be unique")
    visiting, visited = set(), set()

    def visit(node):
        if node in visiting:
            raise AssertionError(f"cycle detected at {node}")
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph[node]:
            if dependency not in graph:
                raise AssertionError(f"unknown dependency {dependency}")
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)


class ContractCatalogTests(unittest.TestCase):
    def test_all_json_schemas_parse_as_draft_2020_12(self):
        schemas = sorted(SCHEMAS.glob("*.schema.json"))
        self.assertGreaterEqual(len(schemas), 7)
        for path in schemas:
            with self.subTest(path=path.name):
                schema = load_json(path)
                self.assertEqual(schema.get("$schema"), DRAFT)
                self.assertEqual(schema.get("type"), "object")
                self.assertIsInstance(schema.get("title"), str)

    def test_all_local_schema_references_resolve_to_files(self):
        for path in SCHEMAS.glob("*.schema.json"):
            schema = load_json(path)
            for reference in local_refs(schema):
                if reference.startswith("#"):
                    continue
                self.assertTrue(reference.startswith("./"), f"unexpected external ref: {reference}")
                target_name = reference[2:].split("#", 1)[0]
                self.assertTrue((path.parent / target_name).resolve().is_file(),
                                f"{path.name}: unresolved ref {reference}")

    def test_example_declares_valid_independent_and_dependent_pathways(self):
        manifest = load_json(EXAMPLE)
        self.assertEqual(manifest["contract_id"], "oncoprecision.experiment-manifest")
        self.assertEqual(manifest["lifecycle"], "SEALED")
        dataset_ids = {item["dataset_id"] for item in manifest["datasets"]}
        pathway_map = {item["pathway_id"]: item for item in manifest["pathways"]}
        self.assertEqual(len(pathway_map), len(manifest["pathways"]))
        assert_acyclic(manifest["pathways"])

        for pathway in manifest["pathways"]:
            for binding in pathway["inputs"]:
                if binding["kind"] == "dataset":
                    self.assertIn(binding["dataset_id"], dataset_ids)
                elif binding["kind"] == "pathway_output":
                    source = pathway_map[binding["source_pathway_id"]]
                    self.assertIn(binding["source_pathway_id"], pathway["depends_on"])
                    self.assertIn(binding["source_output"], source["outputs"])
                else:
                    self.fail(f"unsupported input binding kind: {binding['kind']}")

        engines = {p["engine"] for p in manifest["pathways"]}
        self.assertTrue({"image_intelligence", "detection", "characterization"}.issubset(engines))
        direct_engines = {
            p["engine"] for p in manifest["pathways"]
            if any(b["kind"] == "dataset" for b in p["inputs"]) and not p["depends_on"]
        }
        self.assertIn("detection", direct_engines)
        self.assertIn("characterization", direct_engines)

    def test_fixture_never_claims_clinical_validation_or_raw_identifiers(self):
        manifest = load_json(EXAMPLE)
        self.assertIs(manifest["privacy"]["raw_patient_identifiers_present"], False)
        self.assertIs(manifest["privacy"]["restricted_artifact_storage"], True)
        self.assertEqual(manifest["reproducibility"]["canonicalization"], "RFC8785")
        self.assertEqual(manifest["reproducibility"]["hash_algorithm"], "SHA-256")

    def test_openapi_references_and_required_operations_exist(self):
        openapi = (SCHEMAS / "openapi.yaml").read_text(encoding="utf-8")
        self.assertIn("openapi: 3.1.0", openapi)
        for operation in (
            "createExperimentDraft", "sealExperimentManifest", "enqueueExperimentRun",
            "listPathwayRunEvents", "listExperimentResults", "createReplication",
            "getEvaluationReport", "requestArtifactAccess"
        ):
            with self.subTest(operation=operation):
                self.assertIn(f"operationId: {operation}", openapi)
        for name in (
            "common.schema.json", "experiment-manifest.schema.json", "pathway-run.schema.json",
            "run-event.schema.json", "result-envelope.schema.json", "artifact-manifest.schema.json",
            "evaluation-report.schema.json"
        ):
            self.assertTrue((SCHEMAS / name).is_file(), f"missing schema file {name}")
            self.assertIn(f"./{name}", openapi)


if __name__ == "__main__":
    unittest.main()
