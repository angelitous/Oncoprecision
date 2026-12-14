import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from bcqe.b0_pipeline import run_b0_cohort


def make_image(path, seed):
    y, x = np.mgrid[:160, :200]
    roi = ((x - 106) / 78) ** 2 + ((y - 80) / 68) ** 2 < 1
    arr = np.zeros((160, 200), np.float32)
    arr[roi] = 0.22
    patch = roi & ((((x - 115) / 28) ** 2 + ((y - 72) / 32) ** 2) < 1)
    arr[patch] = 0.76
    arr[roi] += np.random.default_rng(seed).normal(0, 0.01, int(roi.sum()))
    Image.fromarray(np.uint8(np.clip(arr, 0, 1) * 255)).save(path)


class B0PipelineTests(unittest.TestCase):
    def make_cohort(self, root):
        rows, files = [], []
        cases = [
            ("123456", "R", "CC", "D1", 11),
            ("123456", "R", "MLO", "D1", 12),
            ("654321", "L", "CC", "D3", 13),
            ("654321", "L", "MLO", "D3", 14),
        ]
        for subject, side, view, density, seed in cases:
            name = f"{subject}{side}{view}B0{density}.png"
            path = root / name
            make_image(path, seed)
            files.append(path)
            rows.append({"ImageID": path.stem, "BIRADS": "B0", "Breast Density": density, "Age": "54"})
        metadata = root / "Metadata.csv"
        with metadata.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        return files, metadata

    def test_patient_level_deterministic_selection_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, metadata = self.make_cohort(root)
            report = run_b0_cohort(
                files, metadata, root / "out", pseudonymization_key="x" * 48,
                max_patients=1, stability_seeds=(42, 43), require_dicom=False,
                verify_metadata_checksum=False,
            )
            self.assertEqual(report["selected_subject_count"], 1)
            self.assertEqual(report["selected_image_count"], 2)
            self.assertEqual(report["processed_image_count"], 2)
            self.assertFalse(report["privacy"]["raw_patient_id_exported"])
            self.assertEqual(report["module05_registry_handoff"]["status"], "PENDING_REGISTRY_HANDOFF")
            self.assertFalse(report["module05_registry_handoff"]["live_registration_performed"])
            run_dir = root / "out" / report["run_id"]
            outbox = run_dir / "module05_outbox" / f'{report["module05_registry_handoff"]["idempotency_key"]}.json'
            self.assertTrue(outbox.is_file())
            event = json.loads(outbox.read_text())
            self.assertEqual(event["target_module"], "05")
            self.assertIn("TC04-FCM-001", event["payload"]["task_ids"])
            report_text = (run_dir / "run_report.json").read_text()
            self.assertNotIn("123456", report_text)
            self.assertNotIn("654321", report_text)
            annotation_text = (run_dir / "source_labels_separate_not_used_by_fcm.csv").read_text()
            self.assertNotIn("123456", annotation_text)
            self.assertNotIn("654321", annotation_text)
            result_files = list(run_dir.glob("image_*/result.json"))
            self.assertEqual(len(result_files), 2)
            for path in result_files:
                result = json.loads(path.read_text())
                self.assertEqual(result["task_id"], "TC04-FCM-001")
                self.assertEqual(result["artifacts"]["cluster_map"]["semantic_status"], "UNSUPERVISED_CLUSTER_ONLY")
                self.assertEqual(result["reference"]["kind"], "NONE")
                self.assertEqual(result["evaluation"]["scope"], "EXPLORATORY_NO_REFERENCE")
                self.assertIn("features", result["artifacts"])
                self.assertTrue((path.parent / "features.csv").is_file())
                self.assertTrue((path.parent / "nvce_stability.json").is_file())

    def test_run_resumes_from_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, metadata = self.make_cohort(root)
            first = run_b0_cohort(
                files, metadata, root / "out", pseudonymization_key="y" * 48,
                max_patients=1, stability_seeds=(42, 43), require_dicom=False,
                verify_metadata_checksum=False,
            )
            second = run_b0_cohort(
                files, metadata, root / "out", pseudonymization_key="y" * 48,
                max_patients=1, stability_seeds=(42, 43), require_dicom=False,
                verify_metadata_checksum=False,
            )
            self.assertEqual(first["run_id"], second["run_id"])
            self.assertEqual(first["processed_image_count"], second["processed_image_count"])

    def test_hmac_key_is_mandatory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, metadata = self.make_cohort(root)
            with self.assertRaises(ValueError):
                run_b0_cohort(files, metadata, root / "out", pseudonymization_key="short",
                              require_dicom=False, verify_metadata_checksum=False)

    def test_exact_metadata_match_and_density_crosswalk_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, metadata = self.make_cohort(root)
            with metadata.open(newline="") as handle:
                rows = list(csv.DictReader(handle))
            rows[0]["Breast Density"] = "D4"
            with metadata.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "DENSITY_CROSSWALK_CONFLICT"):
                run_b0_cohort(files, metadata, root / "out", pseudonymization_key="z" * 48,
                              max_patients=1, require_dicom=False, verify_metadata_checksum=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
