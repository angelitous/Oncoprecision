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


    def test_metadata_only_manifest_selects_only_metadata_csv(self):
        payload = {
            "id": MODULE.RECORD_ID,
            "doi": MODULE.RECORD_DOI,
            "metadata": {
                "version": "1.0.0",
                "license": {"id": MODULE.EXPECTED_LICENSE},
            },
            "files": [
                {
                    "key": "Metadata.csv",
                    "checksum": f"md5:{MODULE.EXPECTED_FILES['Metadata.csv']}",
                    "size": 1200000,
                    "links": {"content": "https://example.test/Metadata.csv"},
                },
                {
                    "key": "B0.zip",
                    "checksum": f"md5:{MODULE.EXPECTED_FILES['B0.zip']}",
                    "size": 117800000,
                    "links": {"content": "https://example.test/B0.zip"},
                },
            ],
        }
        with patch.object(
            MODULE,
            "_request_bytes",
            return_value=json.dumps(payload).encode("utf-8"),
        ):
            record = MODULE.fetch_record_manifest(cohorts=(), metadata_only=True)

        self.assertEqual(record["selected_cohorts"], [])
        self.assertEqual([item["filename"] for item in record["files"]], ["Metadata.csv"])

    def test_metadata_only_manifest_rejects_empty_cohorts_without_explicit_mode(self):
        with self.assertRaises(MODULE.AcquisitionError):
            MODULE.fetch_record_manifest(cohorts=())

    def test_metadata_only_acquisition_writes_manifest_without_archives_or_dicom(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "metadata-only"
            metadata_path = root / "Metadata.csv"
            csv_payload = (
                "ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\\n"
                "SYNTHETIC_0001,R,CC,B0,D2,50,1024,1024\\n"
            ).encode("utf-8")
            record = {
                "record_id": MODULE.RECORD_ID,
                "doi": MODULE.RECORD_DOI,
                "version": MODULE.EXPECTED_VERSION,
                "license": MODULE.EXPECTED_LICENSE,
                "selected_cohorts": [],
                "files": [{
                    "filename": "Metadata.csv",
                    "size_bytes": len(csv_payload),
                    "md5": "synthetic-md5",
                    "url": "https://example.test/Metadata.csv",
                }],
            }

            def fake_download(item, destination):
                destination.mkdir(parents=True, exist_ok=True)
                (destination / item["filename"]).write_bytes(csv_payload)
                return {
                    "filename": item["filename"],
                    "size_bytes": len(csv_payload),
                    "md5": item["md5"],
                    "sha256": "synthetic-sha256",
                    "status": "DOWNLOADED_VERIFIED",
                }

            with (
                patch.object(MODULE, "fetch_record_manifest", return_value=record) as fetch,
                patch.object(MODULE, "download_file", side_effect=fake_download),
            ):
                result = MODULE.acquire(
                    root,
                    cohorts=(),
                    extract=False,
                    metadata_only=True,
                )

            fetch.assert_called_once_with(cohorts=(), metadata_only=True)
            manifest = json.loads(result["manifest"].read_text(encoding="utf-8"))
            self.assertEqual(manifest["acquisition_mode"], "METADATA_ONLY")
            self.assertFalse(manifest["dicom_payload_acquired"])
            self.assertEqual(manifest["selected_cohorts"], [])
            self.assertEqual(manifest["scope"], ["Metadata.csv"])
            self.assertEqual(result["metadata"]["rows"], 1)
            self.assertFalse((root / "dicom").exists())
            self.assertFalse(any(root.glob("*.zip")))

    def test_metadata_only_requires_no_extraction(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(MODULE.AcquisitionError):
                MODULE.acquire(
                    Path(temp) / "metadata-only",
                    cohorts=(),
                    extract=True,
                    metadata_only=True,
                )



if __name__ == "__main__":
    unittest.main()
