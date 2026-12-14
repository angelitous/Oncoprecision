import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app_colab


class AppSmokeTests(unittest.TestCase):
    def test_synthetic_end_to_end_creates_auditable_zip(self):
        with tempfile.TemporaryDirectory(prefix="bcqe_app_test_") as tmp:
            with patch.object(app_colab, "OUTPUT_ROOT", Path(tmp)):
                image_path = app_colab.make_synthetic_sample()
                preview, editor_seed, state, metadata, instructions = app_colab.prepare_image(
                    image_path, roi_floor=0.035, closing_radius=5, invert_signal=False
                )
                self.assertEqual(preview.ndim, 2)
                self.assertEqual(state["auto_mask"].shape, preview.shape)
                self.assertGreater(int(state["auto_mask"].sum()), 100)
                outputs = app_colab.analyze_image(
                    state,
                    editor_seed,
                    method="Adaptive Fuzzy C-Means",
                    fcm_confidence=0.62,
                    smoothing_sigma=0.6,
                    manual_threshold=0.50,
                    uncertainty_band=0.025,
                    reference_label="No disponible",
                )
                self.assertEqual(len(outputs), 6)
                zip_path = Path(outputs[-1])
                self.assertTrue(zip_path.is_file())
                self.assertGreater(zip_path.stat().st_size, 1000)
                self.assertEqual(outputs[0].ndim, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
