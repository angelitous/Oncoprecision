import json
import unittest

from scripts.run_tc04_b0_pilot import build_aggregate_summary


class RealB0RunnerSummaryTests(unittest.TestCase):
    def make_processing(self):
        return {
            "dataset_id": "Mammo-MX",
            "dataset_version": "zenodo-17740027-v1.0.0",
            "selected_subject_count": 2,
            "selected_image_count": 4,
            "processed_image_count": 4,
            "failed_image_count": 0,
            "pipeline": "TC04_B0_RUNNER_1.0.0",
            "module05_registry_handoff": {
                "status": "PENDING_REGISTRY_HANDOFF",
                "live_registration_performed": False,
            },
        }

    def test_summary_is_aggregate_only_and_contains_no_subject_or_image_keys(self):
        processing = self.make_processing()
        results = [
            {
                "identifiers": {"subject_key": "subject-secret-01", "image_key": "image-secret-01"},
                "evaluation": {"metrics": {
                    "seed_pairwise_ari_mean": 0.91,
                    "perturbation_adjusted_rand_index": 0.88,
                    "mean_normalized_entropy": 0.42,
                    "mean_max_membership": 0.81,
                    "fcm_converged": True,
                    "fcm_iterations": 37,
                    "cluster_00_intensity_rank_proportion": 0.2,
                }},
            },
            {
                "identifiers": {"subject_key": "subject-secret-02", "image_key": "image-secret-02"},
                "evaluation": {"metrics": {
                    "seed_pairwise_ari_mean": 0.93,
                    "perturbation_adjusted_rand_index": 0.90,
                    "mean_normalized_entropy": 0.40,
                    "mean_max_membership": 0.83,
                    "fcm_converged": False,
                    "fcm_iterations": 39,
                    "cluster_00_intensity_rank_proportion": 0.3,
                }},
            },
        ]
        features = [
            {"features": {"intensity_mean": 0.2, "intensity_entropy": 0.4}},
            {"features": {"intensity_mean": 0.4, "intensity_entropy": 0.6}},
        ]
        summary = build_aggregate_summary(processing, results, features, "a" * 40)
        encoded = json.dumps(summary)
        self.assertEqual(summary["status"], "COMPLETED")
        self.assertEqual(summary["sample"]["selected_subject_count"], 2)
        self.assertAlmostEqual(summary["aggregate_metrics"]["seed_pairwise_ari_mean"], 0.92)
        self.assertAlmostEqual(summary["aggregate_metrics"]["fcm_convergence_rate"], 0.5)
        self.assertAlmostEqual(summary["mean_nvce_features_across_images"]["intensity_mean"], 0.3)
        self.assertNotIn("subject-secret-01", encoded)
        self.assertNotIn("image-secret-02", encoded)
        self.assertFalse(summary["privacy"]["patient_level_artifacts_uploaded"])

    def test_partial_run_is_marked_partial_not_completed(self):
        processing = self.make_processing()
        processing["failed_image_count"] = 1
        results = [{
            "identifiers": {"subject_key": "pseudonymous", "image_key": "f" * 64},
            "evaluation": {"metrics": {"fcm_converged": True}},
        }]
        summary = build_aggregate_summary(processing, results)
        self.assertEqual(summary["status"], "PARTIAL")
        self.assertEqual(summary["sample"]["failed_image_count"], 1)

    def test_empty_result_set_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "No valid TC04 result envelopes"):
            build_aggregate_summary(self.make_processing(), [])

    def test_patient_level_identifiers_are_never_summary_fields(self):
        summary = build_aggregate_summary(
            self.make_processing(),
            [{
                "identifiers": {"subject_key": "patient-abc", "image_key": "image-xyz"},
                "evaluation": {"metrics": {}},
            }],
        )
        self.assertNotIn("identifiers", summary)
        self.assertNotIn("results", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
