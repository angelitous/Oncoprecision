import unittest

import numpy as np

from bcqe.integration import array_sha256, validate_tc04_input_bundle, run_fcm_from_validated_input
from bcqe.fcm import FCMConfig
from bcqe.schema_validation import ContractValidationError


def make_manifest(image, roi):
    image_hash = array_sha256(image)
    roi_hash = array_sha256(np.asarray(roi, dtype=np.uint8))
    digest = "a" * 64
    return {
        "schema_version": "1.0.0",
        "contract_id": "OP-TC04-UPSTREAM-INPUT",
        "dataset": {
            "producer_module": "01", "dataset_id": "fixture-dataset",
            "dataset_version": "1.0.0", "access_basis_id": "TEST_ONLY",
            "manifest_sha256": "b" * 64,
            "patient_group_manifest_sha256": "c" * 64,
            "partition": "UNASSIGNED",
        },
        "image": {
            "producer_module": "02", "subject_key": "1" * 64, "study_key": "2" * 64,
            "image_key": image_hash, "image_sha256": image_hash,
            "decoded_pixel_array_sha256": image_hash, "modality": "MG",
            "view_position": "CC", "laterality": "R", "source_image_type": "RAW",
            "rows": int(image.shape[0]), "columns": int(image.shape[1]),
        },
        "image_qc": {"producer_module": "02", "status": "PASS", "reason_codes": []},
        "breast_roi": {
            "producer_module": "02", "status": "MODEL", "mask_ref": "roi-mask",
            "mask_sha256": roi_hash, "provenance": "fixture-model",
            "pectoral_exclusion_status": "NOT_APPLICABLE",
        },
        "pixel_spacing": {"row_mm": None, "column_mm": None, "validated": False, "source_tag": None},
        "preprocessing": {"producer_module": "02", "preprocessing_id": "fixture-preprocess", "config_sha256": "c" * 64},
        "candidate_references": [],
    }


class TC04UpstreamIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.image = np.arange(256, dtype=np.uint16).reshape(16, 16)
        self.roi = np.zeros((16, 16), dtype=np.uint8)
        self.roi[2:14, 2:14] = 1
        self.manifest = make_manifest(self.image, self.roi)

    def test_accepts_validated_module01_module02_bundle(self):
        bundle = validate_tc04_input_bundle(self.manifest, self.image, self.roi)
        self.assertEqual(bundle.result_input_fields()["image_qc_status"], "PASS")
        self.assertEqual(bundle.result_input_fields()["breast_roi_status"], "MODEL")
        self.assertFalse(bundle.result_input_fields()["pixel_spacing"]["validated"])
        self.assertEqual(bundle.result_dataset_fields()["split"], "UNASSIGNED")
        self.assertEqual(bundle.result_context_fields()["identifiers"]["subject_key"], "1" * 64)

    def test_qc_warning_requires_explicit_opt_in(self):
        self.manifest["image_qc"]["status"] = "WARNING"
        self.manifest["image_qc"]["reason_codes"] = ["LOW_CONTRAST_REVIEW"]
        with self.assertRaisesRegex(ValueError, "QC_WARNING_REQUIRES_EXPLICIT"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)
        bundle = validate_tc04_input_bundle(self.manifest, self.image, self.roi, allow_qc_warning=True)
        self.assertEqual(bundle.result_input_fields()["image_qc_status"], "WARN")
        self.manifest["image_qc"]["reason_codes"] = []
        with self.assertRaisesRegex(ValueError, "QC_WARNING_REQUIRES_REASON_CODES"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi, allow_qc_warning=True)

    def test_qc_review_abstain_and_fail_are_rejected(self):
        for status in ("REVIEW_REQUIRED", "ABSTAIN", "FAIL"):
            with self.subTest(status=status):
                self.manifest["image_qc"]["status"] = status
                with self.assertRaisesRegex(ValueError, f"MODULE02_QC_{status}"):
                    validate_tc04_input_bundle(self.manifest, self.image, self.roi)
        self.manifest["image_qc"]["status"] = "PASS"

    def test_rejects_pixel_array_hash_mismatch(self):
        tampered = self.image.copy()
        tampered[0, 0] += 1
        with self.assertRaisesRegex(ValueError, "PIXEL_ARRAY_HASH_MISMATCH"):
            validate_tc04_input_bundle(self.manifest, tampered, self.roi)

    def test_rejects_roi_geometry_and_hash_mismatch(self):
        with self.assertRaisesRegex(ValueError, "BREAST_ROI_GEOMETRY_MISMATCH"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi[:10, :10])
        tampered = self.roi.copy()
        tampered[3, 3] = 0
        with self.assertRaisesRegex(ValueError, "BREAST_ROI_HASH_MISMATCH"):
            validate_tc04_input_bundle(self.manifest, self.image, tampered)

    def test_validated_module02_bundle_executes_fcm_engine(self):
        bundle = validate_tc04_input_bundle(self.manifest, self.image, self.roi)
        fcm_result, stability = run_fcm_from_validated_input(
            bundle,
            config=FCMConfig(max_iter=20, chunk_size=1000),
            seeds=(11, 12),
            perturbation_std=0.001,
        )
        self.assertEqual(fcm_result.cluster_map.shape, self.image.shape)
        self.assertEqual(fcm_result.membership_maps.shape, (16, 16, 3))
        self.assertIn("seed_pairwise_ari_mean", stability)
        self.assertEqual(fcm_result.config["semantic_status"], "UNSUPERVISED_CLUSTER_ONLY")

    def test_validated_pixel_spacing_cannot_contain_null_dimensions(self):
        self.manifest["pixel_spacing"] = {
            "row_mm": None, "column_mm": 0.2, "validated": True, "source_tag": "0028,0030"
        }
        with self.assertRaisesRegex(ValueError, "INVALID_VALIDATED_PIXEL_SPACING"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_module02_roi_reference_must_be_confined(self):
        self.manifest["breast_roi"]["mask_ref"] = "../outside/roi.png"
        with self.assertRaisesRegex(ValueError, "ROI_MASK_REF_MUST_BE_RELATIVE_AND_CONFINED"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_physical_measurements_require_validated_spacing(self):
        with self.assertRaisesRegex(ValueError, "VALIDATED_PIXEL_SPACING_REQUIRED"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi, require_physical_geometry=True)
        self.manifest["pixel_spacing"] = {"row_mm": 0.1, "column_mm": 0.2, "validated": True, "source_tag": "0028,0030"}
        bundle = validate_tc04_input_bundle(self.manifest, self.image, self.roi, require_physical_geometry=True)
        self.assertTrue(bundle.result_input_fields()["pixel_spacing"]["validated"])

    def test_mlo_requires_pectoral_exclusion_or_explicit_not_applicable(self):
        self.manifest["image"]["view_position"] = "MLO"
        self.manifest["breast_roi"]["pectoral_exclusion_status"] = "REVIEW_REQUIRED"
        with self.assertRaisesRegex(ValueError, "MLO_PECTORAL_EXCLUSION_NOT_ACCEPTED"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)
        self.manifest["breast_roi"]["pectoral_exclusion_status"] = "EXCLUDED"
        validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_module03_candidate_must_bind_to_source_image(self):
        self.manifest["candidate_references"] = [{
            "producer_module": "03", "candidate_key": "d" * 64,
            "source_image_sha256": "e" * 64, "verification_status": "UNVERIFIED",
            "geometry_type": "BBOX_2D", "bbox_xyxy": [1, 2, 3, 4],
        }]
        with self.assertRaisesRegex(ValueError, "CANDIDATE_SOURCE_IMAGE_MISMATCH"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_module03_bounding_box_must_be_inside_source_image_geometry(self):
        self.manifest["candidate_references"] = [{
            "producer_module": "03", "candidate_key": "d" * 64,
            "source_image_sha256": self.manifest["image"]["image_sha256"],
            "verification_status": "REVIEWER_VERIFIED", "geometry_type": "BBOX_2D",
            "bbox_xyxy": [1, 2, 99, 4],
        }]
        with self.assertRaisesRegex(ValueError, "CANDIDATE_BBOX_OUT_OF_IMAGE_BOUNDS"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_module03_mask_reference_must_not_escape_artifact_root(self):
        self.manifest["candidate_references"] = [{
            "producer_module": "03", "candidate_key": "d" * 64,
            "source_image_sha256": self.manifest["image"]["image_sha256"],
            "verification_status": "ADJUDICATED", "geometry_type": "MASK_2D",
            "mask_ref": "../outside/mask.png", "mask_sha256": "e" * 64,
        }]
        with self.assertRaisesRegex(ValueError, "MASK_REF_MUST_BE_RELATIVE_AND_CONFINED"):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_candidate_verification_state_is_preserved_not_upgraded(self):
        self.manifest["candidate_references"] = [{
            "producer_module": "03", "candidate_key": "d" * 64,
            "source_image_sha256": self.manifest["image"]["image_sha256"],
            "verification_status": "UNVERIFIED", "geometry_type": "BBOX_2D",
            "bbox_xyxy": [1, 2, 3, 4],
        }]
        bundle = validate_tc04_input_bundle(
            self.manifest, self.image, self.roi, require_candidate_reference=True
        )
        self.assertEqual(bundle.result_input_fields()["candidate_verification_status"], "UNVERIFIED")

    def test_schema_requires_patient_group_manifest_and_explicit_partition(self):
        del self.manifest["dataset"]["patient_group_manifest_sha256"]
        with self.assertRaises(ContractValidationError):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)

    def test_schema_rejects_unknown_fields_and_invalid_hashes(self):
        self.manifest["image"]["image_sha256"] = "not-a-hash"
        with self.assertRaises(ContractValidationError):
            validate_tc04_input_bundle(self.manifest, self.image, self.roi)


if __name__ == "__main__":
    unittest.main(verbosity=2)
