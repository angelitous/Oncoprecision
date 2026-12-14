import unittest
import numpy as np

from bcqe.core import (
    auto_breast_mask,
    tissue_segmentation,
    quantify_composition,
    regional_density_map,
    _fuzzy_c_means,
)


def synthetic_mammogram(side=256, noise=0.025, fat_level=0.25, dense_level=0.78):
    y, x = np.mgrid[:side, :side]
    breast = ((x - side * 0.37) / (side * 0.305)) ** 2 + ((y - side * 0.51) / (side * 0.41)) ** 2 < 1
    image = np.zeros((side, side), dtype=np.float32)
    image[breast] = fat_level
    gland = breast & (((x - side * 0.45) / (side * 0.15)) ** 2 + ((y - side * 0.43) / (side * 0.195)) ** 2 < 1)
    image[gland] = dense_level
    rng = np.random.default_rng(7)
    image[breast] += rng.normal(0, noise, size=int(breast.sum())).astype(np.float32)
    return np.clip(image, 0, 1), breast, gland


class CoreTests(unittest.TestCase):
    def test_roi_detection_finds_foreground(self):
        img, breast, _ = synthetic_mammogram()
        mask = auto_breast_mask(img, threshold_floor=0.035, closing_radius=3)
        recall = (mask & breast).sum() / breast.sum()
        self.assertGreater(recall, 0.65)
        self.assertLess(mask.mean(), 0.98)

    def test_fcm_masks_are_disjoint_and_cover_roi(self):
        img, breast, _ = synthetic_mammogram()
        fat, fg, uncertain, threshold, details = tissue_segmentation(
            img, breast, method="Adaptive Fuzzy C-Means", fcm_confidence=0.60, smoothing_sigma=0.0
        )
        self.assertIsNone(threshold)
        self.assertEqual(details["membership_maps"].shape, (*img.shape, 3))
        self.assertFalse(np.any(fat & fg))
        self.assertFalse(np.any(fat & uncertain))
        self.assertFalse(np.any(fg & uncertain))
        self.assertTrue(np.array_equal((fat | fg | uncertain)[breast], np.ones(int(breast.sum()), dtype=bool)))

    def test_quantification_math(self):
        roi = np.ones((10, 10), dtype=bool)
        fat = np.zeros_like(roi); fat.flat[:60] = True
        fg = np.zeros_like(roi); fg.flat[60:90] = True
        uncertain = ~(fat | fg)
        q = quantify_composition(fat, fg, uncertain, roi, None, None, None, "B")
        self.assertEqual(q.roi_area_px, 100)
        self.assertAlmostEqual(q.fibroglandular_area_percent_classified, 33.333333, places=4)
        self.assertAlmostEqual(q.classification_coverage_percent, 90.0, places=5)

    def test_pixel_spacing_area_conversion(self):
        roi = np.ones((10, 10), dtype=bool)
        fat = np.zeros_like(roi); fat.flat[:60] = True
        fg = np.zeros_like(roi); fg.flat[60:90] = True
        uncertain = ~(fat | fg)
        q = quantify_composition(fat, fg, uncertain, roi, [0.1, 0.1], None, None, None,
                                 pixel_spacing_validated=True)
        self.assertAlmostEqual(q.roi_area_cm2, 0.01, places=8)
        self.assertAlmostEqual(q.fat_area_cm2, 0.006, places=8)
        self.assertAlmostEqual(q.fibroglandular_area_cm2, 0.003, places=8)

    def test_fcm_is_deterministic(self):
        img, breast, _ = synthetic_mammogram()
        a = tissue_segmentation(img, breast, fcm_confidence=0.60, smoothing_sigma=0.0)
        b = tissue_segmentation(img, breast, fcm_confidence=0.60, smoothing_sigma=0.0)
        self.assertTrue(np.array_equal(a[0], b[0]))
        self.assertTrue(np.array_equal(a[1], b[1]))
        self.assertTrue(np.array_equal(a[2], b[2]))

    def test_synthetic_ground_truth_precision_and_dice(self):
        img, breast, truth_fg = synthetic_mammogram(side=512, noise=0.02)
        fat, predicted_fg, uncertain, _, _ = tissue_segmentation(
            img, breast, fcm_confidence=0.62, smoothing_sigma=0.6,
            feature_profile="MULTIFEATURE_B1_EXPLORATORY"
        )
        tp = int((predicted_fg & truth_fg).sum())
        fp = int((predicted_fg & ~truth_fg).sum())
        fn = int((truth_fg & ~predicted_fg).sum())
        precision = tp / max(tp + fp, 1)
        recall = tp / max(tp + fn, 1)
        dice = 2 * tp / max(2 * tp + fp + fn, 1)
        # B1 synthetic phantom regression only; this is not B0 performance or anatomical validation.
        self.assertGreaterEqual(precision, 0.90)
        self.assertGreaterEqual(recall, 0.80)
        self.assertGreaterEqual(dice, 0.85)

    def test_fcm_crosses_memory_chunk_boundary(self):
        rng = np.random.default_rng(19)
        features = rng.normal(size=(120_500, 4)).astype(np.float32)
        features[60_000:, 0] += 1.25
        membership, centers, iterations = _fuzzy_c_means(features, max_iter=25, chunk_size=120_000)
        self.assertEqual(membership.shape, (120_500, 3))
        self.assertEqual(centers.shape, (3, 4))
        self.assertTrue(np.isfinite(membership).all())
        self.assertTrue(np.allclose(membership.sum(axis=1), 1.0, atol=1e-5))
        self.assertLessEqual(iterations, 25)

    def test_pixel_spacing_is_not_used_without_upstream_validation(self):
        roi = np.ones((10, 10), dtype=bool)
        fat = np.zeros_like(roi); fat.flat[:60] = True
        fg = np.zeros_like(roi); fg.flat[60:90] = True
        uncertain = ~(fat | fg)
        q = quantify_composition(fat, fg, uncertain, roi, [0.1, 0.1], None, None, None)
        self.assertIsNone(q.roi_area_cm2)
        self.assertIsNone(q.fat_area_cm2)
        self.assertIsNone(q.fibroglandular_area_cm2)

    def test_threshold_baseline(self):
        img, breast, _ = synthetic_mammogram()
        fat, fg, uncertain, threshold, details = tissue_segmentation(
            img, breast, method="Otsu", uncertainty_band=0.01
        )
        self.assertIsNotNone(threshold)
        self.assertEqual(details["method"], "Otsu")
        self.assertFalse(np.any(fat & fg))
        self.assertFalse(np.any(fat & uncertain))
        self.assertFalse(np.any(fg & uncertain))

    def test_regional_map_shape(self):
        img, breast, gland = synthetic_mammogram()
        result = regional_density_map(gland, breast, rows=6, cols=6)
        self.assertEqual(result.shape, (6, 6))

    def test_empty_roi_rejected(self):
        img, _, _ = synthetic_mammogram()
        with self.assertRaises(ValueError):
            tissue_segmentation(img, np.zeros_like(img, dtype=bool))


if __name__ == "__main__":
    unittest.main(verbosity=2)
