import unittest
import numpy as np

from oncoprecision.features.nvce import (
    NVCE_SCHEMA_ID, catalog_payload, extract_nvce_features,
    evaluate_nvce_perturbation_stability, icc_absolute_agreement_two_way_random,
)


def phantom():
    yy, xx = np.mgrid[:80, :96]
    roi = ((xx-48)/38)**2 + ((yy-40)/31)**2 <= 1
    image = np.zeros((80, 96), np.float32)
    image[roi] = 0.2 + 0.08*np.sin(xx[roi]/5) + 0.05*np.cos(yy[roi]/7)
    image = np.clip(image, 0, 1)
    clusters = np.full(image.shape, -1, dtype=np.int16)
    clusters[roi & (image < .2)] = 0
    clusters[roi & (image >= .2) & (image < .25)] = 1
    clusters[roi & (image >= .25)] = 2
    return image, roi, clusters


class NVCETests(unittest.TestCase):
    def test_catalog_is_versioned_and_has_exact_feature_definitions(self):
        catalog = catalog_payload()
        self.assertEqual(catalog["schema_id"], NVCE_SCHEMA_ID)
        self.assertGreater(catalog["feature_count"], 40)
        ids = [x["feature_id"] for x in catalog["definitions"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("intensity_entropy", ids)
        self.assertIn("fcm_cluster_02_fraction_grid_r6_c6", ids)
        self.assertTrue(catalog["catalog_sha256"])

    def test_extraction_deterministic_and_semantically_bounded(self):
        image, roi, clusters = phantom()
        a = extract_nvce_features(image, roi, clusters)
        b = extract_nvce_features(image, roi, clusters)
        np.testing.assert_array_equal(a["feature_vector"], b["feature_vector"])
        self.assertEqual(a["feature_schema_id"], NVCE_SCHEMA_ID)
        self.assertEqual(a["features"]["fcm_cluster_00_intensity_rank_fraction"] +
                         a["features"]["fcm_cluster_01_intensity_rank_fraction"] +
                         a["features"]["fcm_cluster_02_intensity_rank_fraction"], 1.0)
        self.assertIn("not anatomical", a["feature_semantics"])

    def test_stability_reports_roi_dilation_cluster_feature_as_not_evaluated(self):
        image, roi, clusters = phantom()
        result = evaluate_nvce_perturbation_stability(
            image, roi, clusters, noise_levels=(0.001, 0.003), random_state=29
        )
        self.assertTrue(result["not_test_retest"])
        self.assertEqual(result["evidence_type"], "SINGLE_IMAGE_CONTROLLED_PERTURBATION_ONLY")
        self.assertEqual(
            result["feature_stability"]["fcm_cluster_02_intensity_rank_fraction"]["status"],
            "NOT_EVALUATED_REQUIRES_RESEGMENTATION",
        )
        self.assertTrue(result["warning"].startswith("Single-image"))

    def test_icc_absolute_agreement_known_stable_matrix(self):
        x = np.array([[1.0, 1.01, 0.99], [2.0, 2.01, 1.99], [3.0, 3.01, 2.99], [4.0, 4.01, 3.99]])
        result = icc_absolute_agreement_two_way_random(x)
        self.assertGreater(result["icc"], 0.99)
        self.assertEqual(result["metric"], "ICC(2,1)_absolute_agreement")

    def test_icc_rejects_non_subject_by_repeat_matrix(self):
        with self.assertRaises(ValueError):
            icc_absolute_agreement_two_way_random(np.ones((2, 2)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
