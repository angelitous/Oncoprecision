import json
import tempfile
import unittest
from pathlib import Path

from bcqe.experiment_adapter import (
    build_experiment_event, write_outbox_event, register_with_module05,
)


def _sha(char):
    return char * 64


def make_result(root, subject_key="a" * 64):
    image_dir = root / "image_abc"
    image_dir.mkdir(parents=True)
    (image_dir / "clusters.png").write_bytes(b"cluster-map")
    (image_dir / "fcm_maps.npz").write_bytes(b"memberships")
    (image_dir / "features.csv").write_text("feature_name,value\nintensity_mean,0.2\n")
    (image_dir / "nvce_stability.json").write_text("{}")
    result = {
        "schema_version": "1.0.0",
        "contract_id": "OP-TC04",
        "run_id": "run-01",
        "task_id": "TC04-FCM-001",
        "method_id": "FCM_INTENSITY_ONLY_B0_1.1.0",
        "status": "COMPLETED",
        "identifiers": {
            "subject_key": subject_key,
            "study_key": subject_key,
            "image_key": _sha("b"),
            "laterality": "R",
            "view_position": "CC",
        },
        "dataset": {
            "dataset_id": "Mammo-MX",
            "dataset_version": "zenodo-17740027-v1.0.0",
            "image_sha256": _sha("b"),
            "split": "UNASSIGNED",
            "source_image_type": "UNKNOWN",
            "access_basis_id": None,
        },
        "input": {
            "image_qc_status": "NOT_RUN",
            "image_qc_reason_codes": ["MODULE_02_IMAGE_QC_NOT_ATTACHED_TO_THIS_RUN"],
            "breast_roi_status": "MODEL",
            "breast_roi_sha256": _sha("e"),
            "preprocessing_id": "test-preprocessing",
            "preprocessing_sha256": _sha("c"),
            "pixel_spacing": {
                "row_mm": None,
                "column_mm": None,
                "validated": False,
                "source_tag": None,
            },
            "candidate_verification_status": "NOT_APPLICABLE",
        },
        "provenance": {
            "code_commit": "abcdef1234567",
            "config_sha256": _sha("c"),
            "environment_id": "pytest-tc04",
            "model_sha256": None,
            "reference_mask_sha256": None,
            "split_manifest_sha256": _sha("d"),
            "random_seed": 42,
        },
        "artifacts": {
            "cluster_map": {
                "cluster_map_ref": "clusters.png",
                "membership_map_ref": "fcm_maps.npz",
                "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
                "n_clusters": 3,
                "config_sha256": _sha("c"),
                "cluster_reference_mapping_ref": None,
            },
            "features": {
                "feature_table_ref": "features.csv",
                "feature_table_sha256": _sha("f"),
                "feature_schema_id": "NVCE-1.0.0",
                "stability_protocol_id": "NVCE-PERTURBATION-1.0.0",
                "stability_summary_ref": "nvce_stability.json",
            },
        },
        "reference": {
            "kind": "NONE",
            "reference_id": None,
            "reader_count": None,
            "adjudication_status": "NOT_APPLICABLE",
        },
        "evaluation": {
            "scope": "EXPLORATORY_NO_REFERENCE",
            "metrics": {},
            "confidence_intervals": {},
            "denominator": 100,
            "unit_of_analysis": "IMAGE",
        },
        "warnings": [],
    }
    path = image_dir / "result.json"
    path.write_text(json.dumps(result))
    return path


class ExperimentAdapterTests(unittest.TestCase):
    def make_context(self):
        return {
            "dataset_id": "Mammo-MX",
            "dataset_version": "zenodo-17740027-v1.0.0",
            "code_commit": "abcdef1234567",
            "environment_id": "pytest-tc04",
            "split_manifest_sha256": _sha("d"),
        }

    def test_event_is_content_addressed_schema_valid_and_outbox_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result_path = make_result(root)
            context = self.make_context()
            first = build_experiment_event([result_path], context)
            second = build_experiment_event([result_path], context)
            self.assertEqual(first["idempotency_key"], second["idempotency_key"])
            self.assertEqual(first["payload"]["experiment_id"], second["payload"]["experiment_id"])
            outbox_a = write_outbox_event(first, root)
            outbox_b = write_outbox_event(second, root)
            self.assertEqual(outbox_a, outbox_b)
            saved = json.loads(outbox_a.read_text())
            self.assertEqual(saved["target_module"], "05")
            self.assertEqual(saved["payload"]["task_ids"], ["TC04-FCM-001"])
            self.assertEqual(saved["payload"]["result_count"], 1)
            artifact = saved["payload"]["task_results"][0]["artifacts"]["features.feature_table_ref"]
            self.assertEqual(artifact["path"], "features.csv")
            self.assertEqual(len(artifact["sha256"]), 64)

    def test_rejects_unhashed_six_digit_patient_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = make_result(root, subject_key="123456")
            with self.assertRaisesRegex(ValueError, "validation failed|direct Mammo-MX identifier"):
                build_experiment_event([path], self.make_context())

    def test_rejects_incomplete_result_envelope_before_event_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = make_result(root)
            result = json.loads(path.read_text())
            del result["input"]
            path.write_text(json.dumps(result))
            with self.assertRaisesRegex(ValueError, "tissue-characterization-result.schema.json validation failed"):
                build_experiment_event([path], self.make_context())

    def test_registry_client_is_explicit_and_receives_validated_event(self):
        class FakeRegistry:
            privacy_scope = "LOCAL_RESTRICTED"

            def register_experiment(self, event):
                return {
                    "receipt_schema": "OP-EXPERIMENT-REGISTRY-RECEIPT-1.0.0",
                    "accepted": True,
                    "status": "REGISTERED",
                    "idempotency_key": event["idempotency_key"],
                    "experiment_id": event["payload"]["experiment_id"],
                    "registry_id": "local-registry",
                    "registry_revision": "rev-001",
                    "privacy_scope": "LOCAL_RESTRICTED",
                    "created_utc": "2026-12-14T00:00:00Z",
                }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = make_result(root)
            event = build_experiment_event([path], self.make_context())
            response = register_with_module05(event, FakeRegistry())
            self.assertTrue(response["accepted"])
            self.assertEqual(response["idempotency_key"], event["idempotency_key"])
            with self.assertRaises(PermissionError):
                register_with_module05(event, object())

    def test_registry_rejects_clients_without_local_restricted_scope(self):
        class CentralRegistry:
            privacy_scope = "CENTRAL_AGGREGATE"

            def register_experiment(self, event):
                raise AssertionError("must not send patient-linked event to central registry")

        with tempfile.TemporaryDirectory() as tmp:
            path = make_result(Path(tmp))
            event = build_experiment_event([path], self.make_context())
            with self.assertRaisesRegex(PermissionError, "LOCAL_RESTRICTED"):
                register_with_module05(event, CentralRegistry())

    def test_registry_receipt_must_match_event_idempotency_key(self):
        class MismatchedRegistry:
            privacy_scope = "LOCAL_RESTRICTED"

            def register_experiment(self, event):
                return {
                    "receipt_schema": "OP-EXPERIMENT-REGISTRY-RECEIPT-1.0.0",
                    "accepted": True, "status": "REGISTERED",
                    "idempotency_key": "f" * 64,
                    "experiment_id": event["payload"]["experiment_id"],
                    "registry_id": "local-registry", "registry_revision": "rev-002",
                    "privacy_scope": "LOCAL_RESTRICTED",
                    "created_utc": "2026-12-14T00:00:00Z",
                }

        with tempfile.TemporaryDirectory() as tmp:
            path = make_result(Path(tmp))
            event = build_experiment_event([path], self.make_context())
            with self.assertRaisesRegex(ValueError, "idempotency_key does not match"):
                register_with_module05(event, MismatchedRegistry())


if __name__ == "__main__":
    unittest.main(verbosity=2)
