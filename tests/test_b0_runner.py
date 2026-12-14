import json
import unittest

from scripts.run_tc04_b0_pilot import build_aggregate_summary


class RealB0RunnerSummaryTests(unittest.TestCase):
    def make_processing(self):
        return {
            "dataset_id": "Mammo-MX",
            "dataset_version": "zenodo-17740027-v1.0.0",
            "selected_subject_count": 5,
            "selected_image_count": 5,
            "processed_image_count": 5,
            "failed_image_count": 0,
            "pipeline": "TC04_B0_RUNNER_1.0.0",
            "module05_registry_handoff": {
                "status": "PENDING_REGISTRY_HANDOFF",
                "live_registration_performed": False,
            },
        }

    def make_results(self):
        result_rows = []
        for index, ari in enumerate([0.91, 0.93, 0.92, 0.92, 0.92]):
            result_rows.append({
                "identifiers": {
                    "subject_key": f"subject-secret-{index:02d}",
                    "image_key": f"image-secret-{index:02d}",
                },
                "evaluation": {"metrics": {
                    "seed_pairwise_ari_mean": ari,
                    "perturbation_adjusted_rand_index": ari - 0.03,
                    "mean_normalized_entropy": 0.40 + index * 0.01,
                    "mean_max_membership": 0.83 - index * 0.01,
                    "fcm_converged": index not in {1, 3},
                    "fcm_iterations": 37 + index,
                    "cluster_00_intensity_rank_proportion": 0.20 + index * 0.01,
                }},
            })
        return result_rows

    def test_summary_is_aggregate_only_and_contains_no_subject_or_image_keys(self):
        processing = self.make_processing()
        results = self.make_results()
        features = [
            {"features": {"intensity_mean": value, "intensity_entropy": 0.4 + value}}
            for value in [0.2, 0.4, 0.3, 0.3, 0.3]
        ]
        summary = build_aggregate_summary(processing, results, features, "a" * 40)
        encoded = json.dumps(summary)
        self.assertEqual(summary["status"], "COMPLETED")
        self.assertEqual(summary["sample"]["selected_subject_count"], 5)
        self.assertAlmostEqual(summary["aggregate_metrics"]["seed_pairwise_ari_mean"], 0.92)
        self.assertAlmostEqual(summary["aggregate_metrics"]["fcm_convergence_rate"], 0.6)
        self.assertAlmostEqual(summary["mean_nvce_features_across_images"]["intensity_mean"], 0.3)
        self.assertNotIn("subject-secret-00", encoded)
        self.assertNotIn("image-secret-04", encoded)
        self.assertFalse(summary["privacy"]["patient_level_artifacts_uploaded"])

    def test_partial_run_is_marked_partial_not_completed(self):
        processing = self.make_processing()
        processing["failed_image_count"] = 1
        processing["selected_image_count"] = 6
        results = self.make_results()[:5]
        summary = build_aggregate_summary(processing, results)
        self.assertEqual(summary["status"], "PARTIAL")
        self.assertEqual(summary["sample"]["failed_image_count"], 1)

    def test_public_aggregate_is_blocked_below_five_distinct_patients(self):
        processing = self.make_processing()
        processing["selected_subject_count"] = 4
        with self.assertRaisesRegex(ValueError, "below five distinct patients"):
            build_aggregate_summary(processing, self.make_results())

    def test_empty_result_set_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "No valid TC04 result envelopes"):
            build_aggregate_summary(self.make_processing(), [])

    def test_patient_level_identifiers_are_never_summary_fields(self):
        summary = build_aggregate_summary(
            self.make_processing(),
            [{
                "identifiers": {"subject_key": "patient-abc", "image_key": "image-xyz"},
                "evaluation": {"metrics": {}},
            }] * 5,
        )
        self.assertNotIn("identifiers", summary)
        self.assertNotIn("results", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
