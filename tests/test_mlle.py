import unittest
import numpy as np

from oncoprecision.measurements.mlle import (
    measure_mask_2d, measure_bounding_box_2d, rectangle_phantom,
    ellipse_phantom, MLLE_SCHEMA_ID, lesion_mask_metrics,
)


class MLLETests(unittest.TestCase):
    def test_rectangle_phantom_mask_area_and_anisotropic_spacing(self):
        phantom = rectangle_phantom(shape=(128,160), bounds=(20,30,60,90))
        result = measure_mask_2d(
            phantom["mask"],
            pixel_spacing_mm=[0.5,0.25],
            pixel_spacing_validated=True,
            scale_y=2.0,
            scale_x=4.0,
            measurement_source_type="SYNTHETIC_PHANTOM",
            geometry_ref="rectangle-40x60",
        )
        component = result["components"][0]
        self.assertEqual(result["schema_id"], MLLE_SCHEMA_ID)
        self.assertEqual(component["area_px"], phantom["expected_area_px"])
        self.assertEqual(component["bbox_width_px"], phantom["expected_width_px"])
        self.assertEqual(component["bbox_height_px"], phantom["expected_height_px"])
        # Effective spacing is 1 mm per row/column after processing-scale correction.
        self.assertAlmostEqual(component["area_mm2"], 2400.0, places=6)
        self.assertAlmostEqual(component["width_mm"], 40.0, places=6)
        self.assertAlmostEqual(component["height_mm"], 60.0, places=6)
        self.assertTrue(component["physical_units_valid"])
        self.assertEqual(component["measurement_source_type"], "SYNTHETIC_PHANTOM")
        self.assertEqual(component["measurement_scope"], "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE")

    def test_spacing_is_not_used_without_validation_flag(self):
        phantom = rectangle_phantom()
        result = measure_mask_2d(
            phantom["mask"], pixel_spacing_mm=[0.2,0.3],
            pixel_spacing_validated=False,
            measurement_source_type="SYNTHETIC_PHANTOM",
        )
        self.assertFalse(result["physical_units_valid"])
        self.assertIsNone(result["components"][0]["area_mm2"])
        self.assertEqual(result["components"][0]["calibration_status"], "PIXELS_ONLY_NO_VALIDATED_SPACING")

    def test_bbox_is_not_reported_as_lesion_contour_area(self):
        bbox = measure_bounding_box_2d(
            [10,20,40,70], image_shape=(100,100),
            pixel_spacing_mm=[0.5,0.2], pixel_spacing_validated=True,
        )
        self.assertEqual(bbox["measurement_geometry"], "BOUNDING_BOX")
        self.assertEqual(bbox["width_px"], 30)
        self.assertEqual(bbox["height_px"], 50)
        self.assertEqual(bbox["bounding_box_area_px2"], 1500)
        self.assertIsNone(bbox["lesion_contour_area_px2"])
        self.assertAlmostEqual(bbox["bounding_box_area_mm2"], 150.0)
        self.assertTrue(bbox["physical_units_valid"])

    def test_bbox_missing_spacing_stays_in_pixels(self):
        bbox = measure_bounding_box_2d([1,2,8,12], image_shape=(20,20))
        self.assertFalse(bbox["physical_units_valid"])
        self.assertIsNone(bbox["width_mm"])
        self.assertEqual(bbox["measurement_source_type"], "BOUNDING_BOX")

    def test_bbox_outside_image_rejected(self):
        with self.assertRaises(ValueError):
            measure_bounding_box_2d([1,2,8,12], image_shape=(10,10))

    def test_ellipse_phantom_is_nonempty_and_has_known_area_reference(self):
        phantom = ellipse_phantom()
        self.assertGreater(int(phantom["mask"].sum()), 0)
        self.assertGreater(phantom["expected_area_continuous_px2"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)



class CanonicalMLLEComponentTests(unittest.TestCase):
    def test_default_mask_source_type_is_supported_and_stays_unverified(self):
        mask = np.zeros((12, 12), dtype=bool)
        mask[2:6, 3:8] = True
        result = measure_mask_2d(mask)
        self.assertEqual(result["component_count"], 1)
        component = result["components"][0]
        self.assertEqual(component["measurement_source_type"], "UNVERIFIED_MODEL_CANDIDATE_MASK")
        self.assertFalse(component["physical_units_valid"])
        self.assertIsNone(component["area_mm2"])

    def test_eight_connected_components_match_canonical_pixel_geometry(self):
        mask = np.zeros((8, 8), dtype=bool)
        mask[1, 1] = True
        mask[2, 2] = True
        result = measure_mask_2d(
            mask,
            measurement_source_type="SYNTHETIC_PHANTOM",
            min_area_px=1,
        )
        self.assertEqual(result["component_count"], 1)
        self.assertEqual(result["components"][0]["area_px"], 2)
        self.assertEqual(result["components"][0]["bbox_width_px"], 2)
        self.assertEqual(result["components"][0]["bbox_height_px"], 2)

    def test_mask_metrics_report_only_same_grid_overlap(self):
        reference = np.zeros((10, 10), dtype=bool)
        prediction = np.zeros_like(reference)
        reference[2:6, 2:6] = True
        prediction[2:6, 3:7] = True
        metrics = lesion_mask_metrics(prediction, reference)
        self.assertAlmostEqual(metrics["dice"], 0.75)
        self.assertAlmostEqual(metrics["iou"], 0.6)
        with self.assertRaises(ValueError):
            lesion_mask_metrics(prediction, np.zeros((9, 9), dtype=bool))
