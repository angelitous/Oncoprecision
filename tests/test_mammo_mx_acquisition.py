from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oncoprecision.datasets.mammo_mx import EXPECTED_SOURCE_MD5

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "acquire_mammo_mx.py"
SPEC = importlib.util.spec_from_file_location("mammo_mx_acquisition", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class MammoMxAcquisitionTests(unittest.TestCase):
    def test_full_archive_catalogue_covers_b0_to_b6(self):
        self.assertEqual(set(MODULE.ALL_COHORTS), {"B0", "B1", "B2", "B3", "B4", "B5", "B6"})
        archive_names = [
            filename for filenames in MODULE.COHORT_FILES.values() for filename in filenames
        ]
        self.assertEqual(len(archive_names), 13)
        self.assertEqual(len(set(archive_names)), 13)
        self.assertEqual(len(MODULE.EXPECTED_FILES), 14)
        self.assertEqual(MODULE.EXPECTED_VERSION, "1.0.0")
        self.assertEqual(MODULE.EXPECTED_FILES, EXPECTED_SOURCE_MD5)
        self.assertIn("Metadata.csv", MODULE.EXPECTED_FILES)

    def test_zenodo_version_normalization_accepts_prefix_and_rejects_other_versions(self):
        for value in ("1.0.0", "v1.0.0", "v 1.0.0", " V 1.0.0 "):
            self.assertEqual(MODULE.normalize_zenodo_version(value), "1.0.0")
        for value in ("1.0.1", "2.0.0", "", None):
            self.assertNotEqual(MODULE.normalize_zenodo_version(value), "1.0.0")

    def test_fetch_record_manifest_and_written_manifest_use_canonical_version(self):
        payload = {
            "id": MODULE.RECORD_ID,
            "doi": MODULE.RECORD_DOI,
            "metadata": {
                "version": "v 1.0.0",
                "license": {"id": MODULE.EXPECTED_LICENSE},
            },
            "files": [
                {
                    "key": "Metadata.csv",
                    "checksum": f"md5:{MODULE.EXPECTED_FILES['Metadata.csv']}",
                    "size": 1,
                    "links": {"content": "https://example.test/Metadata.csv"},
                },
                {
                    "key": "B0.zip",
                    "checksum": f"md5:{MODULE.EXPECTED_FILES['B0.zip']}",
                    "size": 1,
                    "links": {"content": "https://example.test/B0.zip"},
                },
            ],
        }
        with patch.object(
            MODULE,
            "_request_bytes",
            return_value=json.dumps(payload).encode("utf-8"),
        ):
            record = MODULE.fetch_record_manifest(cohorts=("B0",))

        self.assertEqual(record["version"], "1.0.0")

        with tempfile.TemporaryDirectory() as temp:
            manifest_path = MODULE.write_manifest(
                Path(temp),
                record,
                downloaded=[],
                metadata_summary={
                    "rows": 0,
                    "columns": 0,
                    "unique_image_ids": 0,
                    "duplicate_image_ids": 0,
                },
                archive_summary=None,
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["version"], "1.0.0")

    def test_b2_is_split_into_seven_named_archives(self):
        self.assertEqual(
            MODULE.COHORT_FILES["B2"],
            tuple(
                f"B2_Part_{part}_of_VII.zip"
                for part in ("I", "II", "III", "IV", "V", "VI", "VII")
            ),
        )

    def test_safe_member_parts_accepts_relative_path(self):
        self.assertEqual(
            MODULE.safe_member_parts("B0/000001_R_CC_B0_D2.dcm"),
            ("B0", "000001_R_CC_B0_D2.dcm"),
        )

    def test_safe_member_parts_rejects_traversal(self):
        with self.assertRaises(MODULE.AcquisitionError):
            MODULE.safe_member_parts("../outside.dcm")

    def test_safe_member_parts_rejects_windows_absolute_path(self):
        with self.assertRaises(MODULE.AcquisitionError):
            MODULE.safe_member_parts("C:/outside.dcm")

    def test_metadata_summary_does_not_emit_identifiers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Metadata.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=[
                        "ImageID", "Laterality", "View", "BIRADS",
                        "Breast Density", "Patient Age", "Rows", "Columns",
                    ],
                )
                writer.writeheader()
                writer.writerow({
                    "ImageID": "SYNTHETIC_0001", "Laterality": "R", "View": "CC",
                    "BIRADS": "B0", "Breast Density": "D2", "Patient Age": "50",
                    "Rows": "1024", "Columns": "1024",
                })
            summary = MODULE.validate_metadata_csv(path)
            self.assertEqual(summary["rows"], 1)
            self.assertEqual(summary["unique_image_ids"], 1)
            self.assertNotIn("SYNTHETIC_0001", repr(summary))

    def test_metadata_summary_rejects_duplicate_image_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Metadata.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=[
                        "ImageID", "Laterality", "View", "BIRADS",
                        "Breast Density", "Patient Age", "Rows", "Columns",
                    ],
                )
                writer.writeheader()
                for _ in range(2):
                    writer.writerow({
                        "ImageID": "SYNTHETIC_DUP", "Laterality": "R", "View": "CC",
                        "BIRADS": "B0", "Breast Density": "D2", "Patient Age": "50",
                        "Rows": "1024", "Columns": "1024",
                    })
            with self.assertRaises(MODULE.AcquisitionError):
                MODULE.validate_metadata_csv(path)

    def test_zip_extraction_counts_dicom_candidates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "B0.zip"
            output = root / "extracted"
            payload = bytearray(132)
            payload[128:132] = b"DICM"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("B0/synthetic.dcm", bytes(payload))
                bundle.writestr("B0/readme.txt", "not DICOM")
            result = MODULE.inspect_and_extract_b0(archive, output)
            self.assertEqual(result["dicom_candidates"], 1)
            self.assertEqual(result["dicom_extracted"], 1)
            self.assertTrue((output / "B0" / "synthetic.dcm").is_file())

    def test_zip_extraction_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "B0.zip"
            payload = bytearray(132)
            payload[128:132] = b"DICM"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../escape.dcm", bytes(payload))
            with self.assertRaises(MODULE.AcquisitionError):
                MODULE.inspect_and_extract_b0(archive, root / "extracted")


if __name__ == "__main__":
    unittest.main()
