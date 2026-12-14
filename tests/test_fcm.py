import unittest
import numpy as np

from bcqe.fcm import FCMConfig, run_fcm, fuzzy_c_means, evaluate_fcm_stability, adjusted_rand_index, build_feature_matrix


def phantom(side=192):
    y, x = np.mgrid[:side, :side]
    roi = ((x - side * .52) / (side * .40)) ** 2 + ((y - side * .50) / (side * .43)) ** 2 < 1
    signal = np.zeros((side, side), np.float32)
    signal[roi] = .20
    patch = roi & ((((x - side * .47) / (side * .16)) ** 2 + ((y - side * .45) / (side * .20)) ** 2) < 1)
    signal[patch] = .78
    signal[roi] += np.random.default_rng(9).normal(0, .015, int(roi.sum())).astype(np.float32)
    return np.clip(signal, 0, 1), roi


class FCMTests(unittest.TestCase):
    def test_reproducible_fixed_seed(self):
        signal, roi = phantom()
        config = FCMConfig(chunk_size=4096, random_state=71)
        first = run_fcm(signal, roi, config)
        second = run_fcm(signal, roi, config)
        np.testing.assert_array_equal(first.cluster_map, second.cluster_map)
        np.testing.assert_allclose(first.membership_maps, second.membership_maps, atol=1e-6)
        self.assertTrue(first.converged)

    def test_membership_rows_sum_to_one_and_roi_only(self):
        signal, roi = phantom()
        features, _, _ = build_feature_matrix(signal, roi)
        membership, centers, iterations, converged, objective = fuzzy_c_means(
            features, FCMConfig(chunk_size=1000)
        )
        self.assertTrue(np.isfinite(membership).all())
        np.testing.assert_allclose(membership.sum(1), 1, atol=1e-5)
        self.assertEqual(centers.shape, (3, 1))
        self.assertEqual(features.shape[1], 1)
        self.assertGreater(iterations, 0)
        self.assertTrue(np.isfinite(objective))
        result = run_fcm(signal, roi)
        self.assertTrue(np.all(result.cluster_map[~roi] == -1))
        self.assertEqual(result.config["semantic_status"], "UNSUPERVISED_CLUSTER_ONLY")

    def test_multifeature_b1_is_explicit_and_not_b0_default(self):
        signal, roi = phantom()
        b0_features, _, b0_meta = build_feature_matrix(signal, roi, FCMConfig())
        b1_features, _, b1_meta = build_feature_matrix(
            signal, roi, FCMConfig(feature_profile="MULTIFEATURE_B1_EXPLORATORY")
        )
        self.assertEqual(b0_features.shape[1], 1)
        self.assertEqual(b0_meta["feature_profile"], "INTENSITY_ONLY_B0")
        self.assertEqual(b1_features.shape[1], 4)
        self.assertEqual(b1_meta["feature_profile"], "MULTIFEATURE_B1_EXPLORATORY")
        self.assertEqual(b1_meta["experimental_status"], "NOT_ENABLED_IN_B0_RUNNER")

    def test_stability_reports_non_anatomical_evidence(self):
        signal, roi = phantom()
        result, metrics = evaluate_fcm_stability(
            signal, roi, FCMConfig(chunk_size=4096), seeds=(42, 43, 44)
        )
        self.assertGreaterEqual(metrics["seed_pairwise_ari_min"], -1)
        self.assertLessEqual(metrics["seed_pairwise_ari_max"], 1)
        self.assertEqual(metrics["evaluation_scope"], "EXPLORATORY_NO_REFERENCE")
        self.assertIn("anatomical validity", metrics["warning"])
        self.assertEqual(result.config["semantic_status"], "UNSUPERVISED_CLUSTER_ONLY")

    def test_ari_is_permutation_invariant(self):
        a = np.array([0, 0, 1, 1, 2, 2, -1])
        b = np.array([2, 2, 0, 0, 1, 1, -1])
        self.assertAlmostEqual(adjusted_rand_index(a, b), 1.0, places=8)

    def test_bad_roi_and_bad_config_rejected(self):
        signal, roi = phantom()
        with self.assertRaises(ValueError):
            build_feature_matrix(signal, np.zeros_like(roi))
        with self.assertRaises(ValueError):
            FCMConfig(fuzzifier=1.0).validate()


if __name__ == "__main__":
    unittest.main(verbosity=2)
