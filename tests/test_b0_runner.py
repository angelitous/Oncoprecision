import json
import unittest

from scripts.run_tc04_b0_pilot import build_aggregate_summary, run_pilot, prepare_aime_runtime
from bcqe.schema_validation import ContractValidationError, validate_contract
from unittest.mock import patch
import os
import tempfile
from types import SimpleNamespace
from pathlib import Path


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
                "status": "COMPLETED",
                "identifiers": {
                    "subject_key": f"{index + 1:064x}",
                    "image_key": f"{index + 101:064x}",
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
        validate_contract(summary, "tc04-b0-aggregate-summary.v1.schema.json")
        encoded = json.dumps(summary)
        self.assertEqual(summary["status"], "COMPLETED")
        self.assertEqual(summary["sample"]["selected_subject_count"], 5)
        self.assertEqual(summary["sample"]["processed_subject_count"], 5)
        self.assertAlmostEqual(summary["aggregate_metrics"]["seed_pairwise_ari_mean"], 0.92)
        self.assertAlmostEqual(summary["aggregate_metrics"]["fcm_convergence_rate"], 0.6)
        self.assertAlmostEqual(summary["mean_nvce_features_across_images"]["intensity_mean"], 0.3)
        self.assertNotIn(results[0]["identifiers"]["subject_key"], encoded)
        self.assertNotIn(results[-1]["identifiers"]["image_key"], encoded)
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
        with self.assertRaisesRegex(ValueError, "below five selected distinct patients"):
            build_aggregate_summary(processing, self.make_results())

    def test_public_aggregate_is_blocked_when_fewer_than_five_subjects_were_processed(self):
        results = self.make_results()
        for result in results:
            result["identifiers"]["subject_key"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "five successfully processed distinct patients"):
            build_aggregate_summary(self.make_processing(), results)

    def test_runner_rejects_non_hmac_subject_keys(self):
        results = self.make_results()
        results[0]["identifiers"]["subject_key"] = "patient-abc"
        with self.assertRaisesRegex(ValueError, "HMAC-SHA256 subject keys"):
            build_aggregate_summary(self.make_processing(), results)

    def test_runner_rejects_duplicate_image_keys(self):
        results = self.make_results()
        results[1]["identifiers"]["image_key"] = results[0]["identifiers"]["image_key"]
        with self.assertRaisesRegex(ValueError, "Duplicate image_key"):
            build_aggregate_summary(self.make_processing(), results)

    def test_runner_rejects_non_completed_result_envelopes(self):
        results = self.make_results()
        results[0]["status"] = "PARTIAL"
        with self.assertRaisesRegex(ValueError, "Only COMPLETED TC04 image results"):
            build_aggregate_summary(self.make_processing(), results)

    def test_runner_rejects_processed_count_mismatch(self):
        processing = self.make_processing()
        processing["processed_image_count"] = 4
        with self.assertRaisesRegex(ValueError, "processed_image_count does not match"):
            build_aggregate_summary(processing, self.make_results())

    def test_aggregate_schema_rejects_privacy_boundary_violation(self):
        summary = build_aggregate_summary(self.make_processing(), self.make_results())
        summary["privacy"]["patient_level_artifacts_uploaded"] = True
        with self.assertRaises(ContractValidationError):
            validate_contract(summary, "tc04-b0-aggregate-summary.v1.schema.json")

    def test_aime_runtime_bootstrap_stages_downloader(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = SimpleNamespace(AIME_ROOT=Path(directory) / "aime")
            staged = prepare_aime_runtime(runtime)
            self.assertTrue(staged.is_file())
            self.assertEqual(staged.name, "oncoprecision_redownload_mammo_mx.py")
            self.assertGreater(staged.stat().st_size, 1000)

    def test_runner_rejects_missing_hmac_secret_before_any_download(self):
        with patch.dict(os.environ, {"OP_SUBJECT_HMAC_KEY": "too-short"}, clear=True):
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(RuntimeError, "Missing GitHub Actions secret"):
                    run_pilot(5, directory)
                self.assertEqual(os.listdir(directory), [])

    def test_empty_result_set_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "No valid TC04 result envelopes"):
            build_aggregate_summary(self.make_processing(), [])

    def test_patient_level_identifiers_are_never_summary_fields(self):
        summary = build_aggregate_summary(self.make_processing(), self.make_results())
        self.assertNotIn("identifiers", summary)
        self.assertNotIn("results", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
