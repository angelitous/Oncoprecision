"""Runtime tests for validation, RFC 8785 sealing, and immutable SQLite storage."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from oncoprecision.experiment_intelligence import (
    ContractValidationError,
    ExperimentRegistry,
    RegistryConflictError,
    RegistryNotFoundError,
    RegistryStateError,
    canonicalize_json,
    digest_json,
    resolve_pathway_selection,
    validate_experiment_manifest,
)
from oncoprecision.experiment_intelligence.canonical import sha256_bytes


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "contracts" / "examples" / "experiment-multimodel-independent.v1.json"


def load_fixture() -> dict:
    manifest = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    manifest["lifecycle"] = "DRAFT"
    return manifest


class CanonicalizationTests(unittest.TestCase):
    def test_rfc8785_uses_canonical_key_order_and_utf8(self):
        result = canonicalize_json({"b": 2, "a": "é"})
        self.assertEqual(result, '{"a":"é","b":2}'.encode("utf-8"))

    def test_rfc8785_ecmascript_number_serialization(self):
        result = canonicalize_json({
            "numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 1e-27],
        })
        self.assertEqual(
            result,
            b'{"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27]}',
        )

    def test_digest_is_over_canonical_bytes(self):
        value = {"z": 1, "a": [True, None]}
        self.assertEqual(
            digest_json(value)["value"],
            hashlib.sha256(canonicalize_json(value)).hexdigest(),
        )

    def test_unsafe_integer_is_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_json({"unsafe": 9007199254740993})


class SemanticValidationTests(unittest.TestCase):
    def test_multimodel_fixture_is_valid(self):
        manifest = load_fixture()
        validate_experiment_manifest(manifest)

    def test_dag_selection_adds_only_declared_dependency_closure(self):
        manifest = load_fixture()
        selected = resolve_pathway_selection(manifest, ["detection-qc-informed"])
        self.assertEqual(selected, ("image-qc", "detection-qc-informed"))

    def test_detection_and_characterization_can_consume_data_directly(self):
        manifest = load_fixture()
        selected = resolve_pathway_selection(
            manifest,
            ["detection-direct", "characterization-direct"],
        )
        self.assertEqual(set(selected), {"detection-direct", "characterization-direct"})

    def test_unknown_dataset_snapshot_is_rejected(self):
        manifest = load_fixture()
        manifest["pathways"][1]["inputs"][0]["dataset_version"] = "missing-version"
        with self.assertRaises(ContractValidationError):
            validate_experiment_manifest(manifest)

    def test_undeclared_pathway_output_is_rejected(self):
        manifest = load_fixture()
        manifest["pathways"][3]["inputs"][1]["source_output"] = "not-an-output"
        with self.assertRaises(ContractValidationError):
            validate_experiment_manifest(manifest)

    def test_undeclared_dependency_is_rejected(self):
        manifest = load_fixture()
        manifest["pathways"][1]["depends_on"] = ["missing-pathway"]
        with self.assertRaises(ContractValidationError) as caught:
            validate_experiment_manifest(manifest)
        self.assertTrue(any("undeclared pathway" in item for item in caught.exception.issues))

    def test_dependency_cycle_is_rejected(self):
        manifest = load_fixture()
        manifest["pathways"][0]["depends_on"] = ["detection-qc-informed"]
        with self.assertRaises(ContractValidationError) as caught:
            validate_experiment_manifest(manifest)
        self.assertTrue(any("cycle" in item for item in caught.exception.issues))

    def test_raw_patient_identifier_field_is_rejected(self):
        manifest = load_fixture()
        manifest["patient_id"] = "not-allowed"
        with self.assertRaises(ContractValidationError):
            validate_experiment_manifest(manifest)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "registry.sqlite3"
        self.registry = ExperimentRegistry(self.database)
        self.manifest = load_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_update_and_seal_are_persisted_and_immutable(self):
        created = self.registry.create_draft(self.manifest)
        self.assertEqual(created["lifecycle"], "DRAFT")
        self.assertEqual(created["revision"], 1)

        changed = copy.deepcopy(self.manifest)
        changed["description"] = "A distinct immutable revision."
        updated = self.registry.update_draft(
            self.manifest["experiment_id"],
            changed,
            expected_revision=1,
        )
        self.assertEqual(updated["revision"], 2)
        self.assertNotEqual(updated["manifest_digest"], created["manifest_digest"])
        self.assertEqual(self.registry.get_revision(self.manifest["experiment_id"], 1)["manifest"]["description"],
                         self.manifest["description"])

        seal = self.registry.seal_experiment(
            self.manifest["experiment_id"],
            expected_revision=2,
            sealed_by="researcher:test",
        )
        current = self.registry.get_experiment(self.manifest["experiment_id"])
        self.assertEqual(current["lifecycle"], "SEALED")
        self.assertEqual(current["manifest"]["lifecycle"], "SEALED")
        self.assertEqual(current["revision"], 3)
        self.assertEqual(current["manifest_digest"], seal["manifest_digest"])
        self.assertEqual(
            sha256_bytes(canonicalize_json(current["manifest"])),
            seal["manifest_digest"],
        )
        self.assertEqual(self.registry.seal_experiment(
            self.manifest["experiment_id"], expected_revision=3, sealed_by="researcher:test"
        )["manifest_digest"], seal["manifest_digest"])

        with self.assertRaises(RegistryStateError):
            self.registry.update_draft(
                self.manifest["experiment_id"],
                changed,
                expected_revision=2,
            )

    def test_stale_revision_cannot_overwrite_draft(self):
        self.registry.create_draft(self.manifest)
        changed = copy.deepcopy(self.manifest)
        changed["description"] = "New description."
        self.registry.update_draft(
            self.manifest["experiment_id"], changed, expected_revision=1
        )
        with self.assertRaises(RegistryConflictError):
            self.registry.update_draft(
                self.manifest["experiment_id"], self.manifest, expected_revision=1
            )

    def test_reopened_registry_reads_same_sealed_manifest(self):
        self.registry.create_draft(self.manifest)
        self.registry.seal_experiment(
            self.manifest["experiment_id"], expected_revision=1, sealed_by="researcher:test"
        )
        reopened = ExperimentRegistry(self.database)
        loaded = reopened.get_experiment(self.manifest["experiment_id"])
        self.assertEqual(loaded["lifecycle"], "SEALED")
        self.assertEqual(loaded["manifest_digest"], self.registry.get_seal_record(
            self.manifest["experiment_id"]
        )["manifest_digest"])

    def test_unknown_experiment_raises_not_found(self):
        with self.assertRaises(RegistryNotFoundError):
            self.registry.get_experiment("99999999-9999-4999-8999-999999999999")

    def test_revision_and_seal_records_are_append_only_at_sqlite_level(self):
        self.registry.create_draft(self.manifest)
        self.registry.seal_experiment(
            self.manifest["experiment_id"], expected_revision=1, sealed_by="researcher:test"
        )
        import sqlite3

        connection = sqlite3.connect(self.database)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE experiment_revisions SET manifest_digest = ? WHERE experiment_id = ? AND revision = 1",
                    ("0" * 64, self.manifest["experiment_id"]),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "DELETE FROM seal_records WHERE experiment_id = ?",
                    (self.manifest["experiment_id"],),
                )
        finally:
            connection.close()

    def test_database_file_is_private_on_posix(self):
        import os
        import stat

        if os.name == "nt":
            self.skipTest("Windows file permissions are managed by ACLs")
        mode = stat.S_IMODE(self.database.stat().st_mode)
        self.assertEqual(mode & 0o077, 0)

    def test_artifact_bytes_are_verified_before_registration(self):
        self.registry.create_draft(self.manifest)
        content = b"example-research-report"
        digest = sha256_bytes(content)
        artifact_id = "44444444-4444-4444-8444-444444444444"
        manifest = {
            "contract_id": "oncoprecision.artifact-manifest",
            "schema_version": "1.0.0",
            "artifact_id": artifact_id,
            "digest": {"algorithm": "sha256", "value": digest},
            "size_bytes": len(content),
            "media_type": "application/octet-stream",
            "artifact_type": "other",
            "storage": {
                "bucket_alias": "reports",
                "object_key": "artifact-opaque-0001",
                "encryption_profile": "research-encryption-v1",
                "immutable_retention": True,
            },
            "sensitivity": "deidentified",
            "created_at": "2026-12-14T08:00:00Z",
            "created_by": "researcher:test",
            "provenance": {
                "experiment_id": self.manifest["experiment_id"],
                "parent_artifact_ids": [],
            },
            "integrity_state": "verified",
        }
        saved = self.registry.register_artifact(manifest, content=content)
        self.assertEqual(saved["artifact_id"], artifact_id)
        self.assertEqual(self.registry.get_artifact(artifact_id)["digest"]["value"], digest)

    def test_artifact_mismatched_bytes_are_rejected(self):
        self.registry.create_draft(self.manifest)
        content = b"good"
        manifest = {
            "contract_id": "oncoprecision.artifact-manifest",
            "schema_version": "1.0.0",
            "artifact_id": "55555555-5555-4555-8555-555555555555",
            "digest": {"algorithm": "sha256", "value": sha256_bytes(b"bad")},
            "size_bytes": len(content),
            "media_type": "application/octet-stream",
            "artifact_type": "other",
            "storage": {
                "bucket_alias": "reports",
                "object_key": "artifact-opaque-0002",
                "encryption_profile": "research-encryption-v1",
            },
            "sensitivity": "deidentified",
            "created_at": "2026-12-14T08:00:00Z",
            "created_by": "researcher:test",
            "provenance": {
                "experiment_id": self.manifest["experiment_id"],
                "parent_artifact_ids": [],
            },
            "integrity_state": "verified",
        }
        with self.assertRaises(RegistryConflictError):
            self.registry.register_artifact(manifest, content=content)


if __name__ == "__main__":
    unittest.main()
