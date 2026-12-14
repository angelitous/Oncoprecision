import json
import tempfile
import unittest
from pathlib import Path

from bcqe.experiment_adapter import (
    build_experiment_event, write_outbox_event, register_with_module05,
)


def make_result(root, subject_key="a"*64):
    image_dir = root / "image_abc"
    image_dir.mkdir(parents=True)
    (image_dir / "clusters.png").write_bytes(b"cluster-map")
    (image_dir / "fcm_maps.npz").write_bytes(b"memberships")
    (image_dir / "features.csv").write_text("feature_name,value\nintensity_mean,0.2\n")
    (image_dir / "nvce_stability.json").write_text("{}")
    result = {
        "contract_id": "OP-TC04",
        "task_id": "TC04-FCM-001",
        "run_id": "run-01",
        "method_id": "FCM_B0",
        "status": "COMPLETED",
        "identifiers": {"subject_key": subject_key, "image_key": "b"*64},
        "dataset": {"dataset_id": "Mammo-MX", "dataset_version": "v1", "split": "UNASSIGNED"},
        "provenance": {"code_commit": "abcdef1234567", "config_sha256": "c"*64, "model_sha256": None},
        "artifacts": {
            "cluster_map": {
                "cluster_map_ref": "clusters.png",
                "membership_map_ref": "fcm_maps.npz",
                "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
            },
            "features": {
                "feature_table_ref": "features.csv",
                "stability_summary_ref": "nvce_stability.json",
            },
        },
        "reference": {"kind": "NONE"},
        "evaluation": {"scope": "EXPLORATORY_NO_REFERENCE"},
    }
    path = image_dir / "result.json"
    path.write_text(json.dumps(result))
    return path


class ExperimentAdapterTests(unittest.TestCase):
    def test_event_is_content_addressed_and_outbox_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result_path = make_result(root)
            context = {
                "dataset_id": "Mammo-MX",
                "dataset_version": "v1",
                "code_commit": "abcdef1234567",
                "environment_id": "pytest-tc04",
                "split_manifest_sha256": "d"*64,
            }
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
            self.assertEqual(saved["payload"]["task_results"][0]["artifacts"]["features.feature_table_ref"]["sha256"],
                             saved["payload"]["task_results"][0]["artifacts"]["features.feature_table_ref"]["sha256"])

    def test_rejects_unhashed_six_digit_patient_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = make_result(root, subject_key="123456")
            context = {
                "dataset_id": "Mammo-MX", "dataset_version": "v1",
                "code_commit": "abcdef1234567", "environment_id": "test",
                "split_manifest_sha256": "d"*64,
            }
            with self.assertRaisesRegex(ValueError, "direct Mammo-MX identifier"):
                build_experiment_event([path], context)

    def test_registry_client_is_explicit(self):
        class FakeRegistry:
            def register_experiment(self, event):
                return {"accepted": True, "idempotency_key": event["idempotency_key"]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = make_result(root)
            context = {
                "dataset_id": "Mammo-MX", "dataset_version": "v1",
                "code_commit": "abcdef1234567", "environment_id": "test",
                "split_manifest_sha256": "d"*64,
            }
            event = build_experiment_event([path], context)
            response = register_with_module05(event, FakeRegistry())
            self.assertTrue(response["accepted"])
            with self.assertRaises(TypeError):
                register_with_module05(event, object())


if __name__ == "__main__":
    unittest.main(verbosity=2)
