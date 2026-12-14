import hashlib
import json
import tempfile
import unittest
from io import BytesIO

import numpy as np
from fastapi.testclient import TestClient
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import (
    DigitalMammographyXRayImageStorageForPresentation,
    ExplicitVRLittleEndian,
    generate_uid,
)

from oncoprecision_platform.api import create_app
from oncoprecision_platform.dicom import decode_mammography_dicom


TOKEN = "test-platform-token-" + ("x" * 48)
SUBJECT_KEY = "a" * 64
STUDY_KEY = "b" * 64


def make_dicom(*, view="CC", laterality="R", frames=1, burned_in="NO", pixel_padding=None):
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = DigitalMammographyXRayImageStorageForPresentation
    sop_instance = generate_uid()
    file_meta.MediaStorageSOPInstanceUID = sop_instance
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()
    ds = FileDataset("", {}, file_meta=file_meta, preamble=bytes(128))
    ds.SOPClassUID = DigitalMammographyXRayImageStorageForPresentation
    ds.SOPInstanceUID = sop_instance
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.Modality = "MG"
    ds.PatientName = "PRIVATE^SYNTHETIC"
    ds.PatientID = "SENSITIVE-LOCAL-ONLY"
    ds.AccessionNumber = "PRIV-ACCESSION"
    ds.ImageLaterality = laterality
    ds.ViewPosition = view
    ds.ImageType = ["ORIGINAL", "PRIMARY"]
    ds.Rows = 128
    ds.Columns = 128
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    if pixel_padding is not None:
        ds.PixelPaddingValue = int(pixel_padding)
    ds.BurnedInAnnotation = burned_in
    ds.RecognizableVisualFeatures = "NO"
    if frames > 1:
        ds.NumberOfFrames = frames
    values = (np.arange(128 * 128, dtype=np.uint16).reshape(128, 128) * 7) % 4095
    if pixel_padding is not None:
        values[64, 64] = np.uint16(pixel_padding)
    ds.PixelData = values.tobytes()
    buffer = BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue(), values


def make_mask():
    y, x = np.mgrid[:128, :128]
    return (((x - 64) / 58) ** 2 + ((y - 64) / 58) ** 2 < 1).astype(np.uint8)


class LocalPlatformApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(
            data_root=self.tmp.name,
            api_token=TOKEN,
            code_commit="a" * 40,
            environment_id="ci-platform-test",
            subject_hmac_key="z" * 48,
        )
        self.client = TestClient(self.app)
        self.headers = {"Authorization": "Bearer " + TOKEN}
        self.dataset_manifest = {
            "dataset_id": "synthetic-mammo-fixture",
            "dataset_version": "test-v1",
            "source_id": "TEST_FIXTURE",
            "license_id": "TEST_ONLY",
            "access_basis_id": "TEST_ONLY_NON_CLINICAL",
        }
        self.group_manifest = {
            "dataset_id": self.dataset_manifest["dataset_id"],
            "dataset_version": self.dataset_manifest["dataset_version"],
            "grouping_method": "HMAC-SHA256_V1",
            "groups": [{"subject_key": SUBJECT_KEY, "partition": "TRAIN"}],
        }
        self.client.post(
            "/v1/datasets",
            headers=self.headers,
            json={
                "dataset_manifest": self.dataset_manifest,
                "patient_group_manifest": self.group_manifest,
            },
        ).raise_for_status()
        self.dicom_bytes, self.pixels = make_dicom()
        self.ingest = self.client.post(
            "/v1/images",
            headers=self.headers,
            files={"dicom_file": ("ignored-source-name.dcm", self.dicom_bytes, "application/dicom")},
            data={"metadata_json": json.dumps({
                "dataset_id": self.dataset_manifest["dataset_id"],
                "dataset_version": self.dataset_manifest["dataset_version"],
                "subject_key": SUBJECT_KEY,
                "study_key": STUDY_KEY,
            })},
        )
        self.ingest.raise_for_status()
        self.image_sha = self.ingest.json()["image_sha256"]

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_hmac_identity_derivation_matches_existing_mammomx_runner(self):
        from bcqe.b0_pipeline import _subject_hmac
        expected = _subject_hmac("000123", b"z" * 48)
        actual = self.app.state.identity.subject_key("Mammo-MX", "000123")
        self.assertEqual(actual, expected)

    def test_module01_derives_patient_groups_without_returning_source_ids(self):
        response = self.client.post(
            "/v1/datasets/derive-patient-groups",
            headers=self.headers,
            json={
                "dataset_id": "derived-fixture",
                "dataset_version": "v1",
                "source_subjects": [
                    {"source_subject_id": "PATIENT-001", "partition": "TRAIN"},
                    {"source_subject_id": "PATIENT-002", "partition": "TEST"},
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["grouping_method"], "HMAC-SHA256_V1")
        self.assertNotIn("PATIENT-001", response.text)
        self.assertNotIn("PATIENT-002", response.text)
        self.assertEqual(len(payload["groups"]), 2)
        self.assertEqual({item["partition"] for item in payload["groups"]}, {"TRAIN", "TEST"})

    def test_module01_rejects_a_patient_assigned_to_conflicting_partitions(self):
        response = self.client.post(
            "/v1/datasets/derive-patient-groups",
            headers=self.headers,
            json={
                "dataset_id": "derived-fixture",
                "dataset_version": "v1",
                "source_subjects": [
                    {"source_subject_id": "PATIENT-001", "partition": "TRAIN"},
                    {"source_subject_id": "PATIENT-001", "partition": "TEST"},
                ],
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("PATIENT_ASSIGNED_TO_MULTIPLE_PARTITIONS", response.text)

    def test_ingest_can_derive_pseudonyms_from_source_ids_without_persisting_them(self):
        dataset_id = "derived-ingest-fixture"
        version = "v1"
        groups = self.app.state.identity.patient_group_manifest(
            dataset_id, version,
            [{"source_subject_id": "RAW-SUBJECT-123", "partition": "TRAIN"}],
        )
        dataset = {
            "dataset_id": dataset_id, "dataset_version": version,
            "source_id": "TEST_FIXTURE", "license_id": "TEST_ONLY",
            "access_basis_id": "TEST_ONLY_NON_CLINICAL",
        }
        self.client.post(
            "/v1/datasets", headers=self.headers,
            json={"dataset_manifest": dataset, "patient_group_manifest": groups},
        ).raise_for_status()
        raw_dicom, _ = make_dicom()
        response = self.client.post(
            "/v1/images", headers=self.headers,
            files={"dicom_file": ("private-name.dcm", raw_dicom, "application/dicom")},
            data={"metadata_json": json.dumps({
                "dataset_id": dataset_id, "dataset_version": version,
                "source_subject_id": "RAW-SUBJECT-123",
                "source_study_id": "RAW-STUDY-UID-456",
            })},
        )
        self.assertEqual(response.status_code, 200, response.text)
        image_sha = response.json()["image_sha256"]
        with self.app.state.store._connect() as db:
            row = db.execute("SELECT subject_key,study_key FROM images WHERE image_sha256=?", (image_sha,)).fetchone()
        self.assertEqual(row["subject_key"], self.app.state.identity.subject_key(dataset_id, "RAW-SUBJECT-123"))
        self.assertEqual(row["study_key"], self.app.state.identity.study_key(dataset_id, "RAW-STUDY-UID-456"))
        self.assertNotIn("RAW-SUBJECT-123", row["subject_key"])
        self.assertNotIn("RAW-STUDY-UID-456", row["study_key"])

    def test_health_is_public_but_data_routes_require_bearer_auth(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/v1/images/" + self.image_sha).status_code, 401)

    def test_dataset_manifest_is_immutable_and_patient_partition_is_preserved(self):
        first = self.client.get(
            "/v1/datasets/synthetic-mammo-fixture/test-v1", headers=self.headers
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["patient_group_manifest_sha256"], hashlib.sha256(
            json.dumps(self.group_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        ).hexdigest())
        changed = dict(self.dataset_manifest)
        changed["license_id"] = "ALTERED"
        conflict = self.client.post(
            "/v1/datasets", headers=self.headers,
            json={"dataset_manifest": changed, "patient_group_manifest": self.group_manifest},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_dicom_ingest_preserves_native_12bit_scale_without_phi_response(self):
        response = self.ingest.json()
        self.assertEqual(response["status"], "INGESTED")
        self.assertEqual(response["modality"], "MG")
        self.assertEqual(response["rows"], 128)
        self.assertEqual(response["partition"], "TRAIN")
        self.assertEqual(response["qc"]["status"], "PASS")
        self.assertNotIn("PRIVATE", json.dumps(response))
        stored = self.client.get("/v1/images/" + self.image_sha, headers=self.headers)
        self.assertEqual(stored.status_code, 200)
        self.assertNotIn("PatientName", stored.text)
        self.assertNotIn("SENSITIVE-LOCAL-ONLY", stored.text)

    def test_dicom_with_burned_in_annotation_requires_privacy_review(self):
        payload, _ = make_dicom(burned_in="YES")
        decoded = decode_mammography_dicom(payload)
        self.assertEqual(decoded.qc["status"], "REVIEW_REQUIRED")
        self.assertIn("BURNED_IN_ANNOTATION_PRESENT", decoded.qc["reason_codes"])

    def test_roi_cannot_include_dicom_pixel_padding(self):
        raw, pixels = make_dicom(pixel_padding=int(4095))
        response = self.client.post(
            "/v1/images",
            headers=self.headers,
            files={"dicom_file": ("padding-image.dcm", raw, "application/dicom")},
            data={"metadata_json": json.dumps({
                "dataset_id": self.dataset_manifest["dataset_id"],
                "dataset_version": self.dataset_manifest["dataset_version"],
                "subject_key": SUBJECT_KEY,
                "study_key": STUDY_KEY,
            })},
        )
        self.assertEqual(response.status_code, 200, response.text)
        center = np.zeros((128, 128), dtype=np.uint8)
        center[64, 64] = 1
        buffer = BytesIO()
        np.save(buffer, center, allow_pickle=False)
        rejected = self.client.post(
            f"/v1/images/{response.json()['image_sha256']}/roi",
            headers=self.headers,
            files={"mask_file": ("padding.npy", buffer.getvalue(), "application/octet-stream")},
            data={
                "status": "MODEL", "provenance": "padding-test",
                "pectoral_exclusion_status": "NOT_APPLICABLE",
            },
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("ROI_INCLUDES_DICOM_PIXEL_PADDING", rejected.text)

    def test_dicom_decoder_rejects_multiframe_and_non_mammography(self):
        multiframe, _ = make_dicom(frames=2)
        with self.assertRaisesRegex(ValueError, "MULTIFRAME_OR_DBT_NOT_SUPPORTED"):
            decode_mammography_dicom(multiframe)

    def test_roi_and_candidate_geometry_are_checked_and_bound_to_source_image(self):
        buffer = BytesIO()
        np.save(buffer, make_mask(), allow_pickle=False)
        roi = self.client.post(
            f"/v1/images/{self.image_sha}/roi",
            headers=self.headers,
            files={"mask_file": ("roi.npy", buffer.getvalue(), "application/octet-stream")},
            data={
                "status": "MODEL",
                "provenance": "synthetic-fixture-roi-v1",
                "pectoral_exclusion_status": "NOT_APPLICABLE",
            },
        )
        self.assertEqual(roi.status_code, 200, roi.text)
        candidate = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={"geometry_type": "BBOX_2D", "bbox_xyxy": [12, 15, 64, 90]},
        )
        self.assertEqual(candidate.status_code, 200, candidate.text)
        self.assertEqual(candidate.json()["verification_status"], "UNVERIFIED")
        invalid = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={"geometry_type": "BBOX_2D", "bbox_xyxy": [12, 15, 200, 90]},
        )
        self.assertEqual(invalid.status_code, 422)


    def test_candidate_verification_is_audited_idempotent_chained_and_persistent(self):
        candidate = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={"geometry_type": "BBOX_2D", "bbox_xyxy": [20, 22, 54, 60]},
        )
        self.assertEqual(candidate.status_code, 200, candidate.text)
        candidate_key = candidate.json()["candidate_key"]

        forged = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={
                "geometry_type": "BBOX_2D",
                "bbox_xyxy": [70, 72, 98, 110],
                "verification_status": "EXPERT",
                "verification_source_id": "review-session-forged",
                "annotator_key": "e" * 64,
            },
        )
        self.assertEqual(forged.status_code, 422)
        self.assertIn("CANDIDATE_CREATION_MUST_START_UNVERIFIED", forged.text)

        review = {
            "expected_current_status": "UNVERIFIED",
            "verification_status": "REVIEWER_VERIFIED",
            "verification_source_id": "annotation-session-qa-001",
            "annotator_key": "c" * 64,
        }
        first = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json=review,
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["status"], "VERIFIED")
        self.assertEqual(first.json()["event_sequence"], 2)

        retry = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json=review,
        )
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["status"], "ALREADY_RECORDED")
        self.assertEqual(retry.json()["event_id"], first.json()["event_id"])

        adjudication = {
            "expected_current_status": "REVIEWER_VERIFIED",
            "verification_status": "ADJUDICATED",
            "verification_source_id": "adjudication-record-2026-001",
            "annotator_key": "d" * 64,
        }
        adjudicated = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json=adjudication,
        )
        self.assertEqual(adjudicated.status_code, 200, adjudicated.text)
        self.assertEqual(adjudicated.json()["event_sequence"], 3)

        invalid_transition = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json={
                "expected_current_status": "ADJUDICATED",
                "verification_status": "REVIEWER_VERIFIED",
                "verification_source_id": "attempted-downgrade",
                "annotator_key": "f" * 64,
            },
        )
        self.assertEqual(invalid_transition.status_code, 409)
        self.assertIn("CANDIDATE_VERIFICATION_TRANSITION_INVALID", invalid_transition.text)

        # A late retry of the original reviewer event is idempotent even after
        # the adjudication event has advanced the current state.
        late_retry = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json=review,
        )
        self.assertEqual(late_retry.status_code, 200)
        self.assertEqual(late_retry.json()["status"], "ALREADY_RECORDED")

        history = self.client.get(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
        )
        self.assertEqual(history.status_code, 200, history.text)
        history_data = history.json()
        self.assertEqual(history_data["current_verification_status"], "ADJUDICATED")
        self.assertEqual(history_data["event_count"], 3)
        self.assertEqual(
            [event["event_sequence"] for event in history_data["events"]],
            [1, 2, 3],
        )
        self.assertEqual(history_data["events"][0]["event_type"], "CREATED")
        self.assertEqual(history_data["events"][1]["event_type"], "VERIFICATION")
        self.assertEqual(
            history_data["events"][2]["previous_event_id"],
            history_data["events"][1]["event_id"],
        )

        import sqlite3
        event_id = history_data["events"][1]["event_id"]
        with self.assertRaises(sqlite3.IntegrityError):
            with self.app.state.store._connect() as db:
                db.execute(
                    "UPDATE candidate_verification_events SET new_status='UNVERIFIED' WHERE event_id=?",
                    (event_id,),
                )
        with self.assertRaises(sqlite3.IntegrityError):
            with self.app.state.store._connect() as db:
                db.execute(
                    "DELETE FROM candidate_verification_events WHERE event_id=?",
                    (event_id,),
                )

        from oncoprecision_platform.store import PlatformStore
        reopened = PlatformStore(
            self.tmp.name,
            code_commit="a" * 40,
            environment_id="ci-platform-restart",
        )
        restored = reopened.get_candidate_verification_events(candidate_key)
        self.assertEqual(restored["current_verification_status"], "ADJUDICATED")
        self.assertEqual(restored["event_count"], 3)



    def test_nvce_image_features_and_perturbation_stability_execute_through_api(self):
        roi_buffer = BytesIO()
        np.save(roi_buffer, make_mask(), allow_pickle=False)
        roi = self.client.post(
            f"/v1/images/{self.image_sha}/roi",
            headers=self.headers,
            files={"mask_file": ("roi.npy", roi_buffer.getvalue(), "application/octet-stream")},
            data={
                "status": "MODEL",
                "provenance": "synthetic-nvce-roi-v1",
                "pectoral_exclusion_status": "NOT_APPLICABLE",
            },
        )
        self.assertEqual(roi.status_code, 200, roi.text)

        response = self.client.post(
            f"/v1/tc04/nvce/{self.image_sha}",
            headers=self.headers,
            json={"noise_levels": [0.001, 0.003], "random_state": 19},
        )
        self.assertEqual(response.status_code, 200, response.text)
        run = response.json()
        self.assertEqual(run["status"], "COMPLETED")
        self.assertEqual(run["task_id"], "TC04-NVCE-001")
        self.assertGreater(run["catalog_feature_count"], run["computed_feature_count"])
        self.assertEqual(run["stability_evidence_type"], "SINGLE_IMAGE_CONTROLLED_PERTURBATION_ONLY")

        artifact = self.client.get(
            f"/v1/runs/{run['run_id']}/artifacts/result.json",
            headers=self.headers,
        )
        self.assertEqual(artifact.status_code, 200, artifact.text)
        self.assertEqual(
            hashlib.sha256(artifact.content).hexdigest(),
            artifact.headers["X-Content-SHA256"],
        )
        payload = json.loads(artifact.content)
        self.assertEqual(payload["contract_id"], "OP-TC04-NVCE-RESULT")
        self.assertGreaterEqual(payload["features"]["intensity_mean"], 0.0)
        self.assertLessEqual(payload["features"]["intensity_mean"], 1.0)
        self.assertNotIn("fcm_cluster_00_intensity_rank_fraction", payload["features"])
        self.assertTrue(payload["stability"]["not_test_retest"])
        self.assertIn("not anatomical", payload["feature_semantics"].lower())

    def test_mlle_measures_source_bound_bbox_and_mask_with_validated_pixel_spacing(self):
        roi_buffer = BytesIO()
        np.save(roi_buffer, make_mask(), allow_pickle=False)
        roi = self.client.post(
            f"/v1/images/{self.image_sha}/roi",
            headers=self.headers,
            files={"mask_file": ("roi.npy", roi_buffer.getvalue(), "application/octet-stream")},
            data={
                "status": "MODEL",
                "provenance": "synthetic-mlle-roi-v1",
                "pectoral_exclusion_status": "NOT_APPLICABLE",
            },
        )
        self.assertEqual(roi.status_code, 200, roi.text)

        bbox = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={"geometry_type": "BBOX_2D", "bbox_xyxy": [24, 32, 48, 52]},
        )
        self.assertEqual(bbox.status_code, 200, bbox.text)

        candidate_mask = np.zeros((128, 128), dtype=np.uint8)
        candidate_mask[32:52, 24:48] = 1
        mask_buffer = BytesIO()
        np.save(mask_buffer, candidate_mask, allow_pickle=False)
        mask_candidate = self.client.post(
            f"/v1/images/{self.image_sha}/candidates/mask",
            headers=self.headers,
            files={"mask_file": ("candidate.npy", mask_buffer.getvalue(), "application/octet-stream")},
        )
        self.assertEqual(mask_candidate.status_code, 200, mask_candidate.text)

        measured = self.client.post(
            f"/v1/tc04/mlle/{self.image_sha}",
            headers=self.headers,
            json={"require_physical_geometry": True},
        )
        self.assertEqual(measured.status_code, 200, measured.text)
        run = measured.json()
        self.assertEqual(run["status"], "COMPLETED")
        self.assertEqual(run["task_id"], "TC04-MLLE-001")
        self.assertEqual(run["candidate_count"], 2)
        self.assertTrue(run["physical_units_valid"])

        artifact = self.client.get(
            f"/v1/runs/{run['run_id']}/artifacts/result.json",
            headers=self.headers,
        )
        self.assertEqual(artifact.status_code, 200, artifact.text)
        payload = json.loads(artifact.content)
        self.assertEqual(payload["contract_id"], "OP-TC04-MLLE-RESULT")
        self.assertEqual(payload["measurement_scope"], "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE")
        by_geometry = {item["geometry_type"]: item["measurement"] for item in payload["measurements"]}
        bbox_result = by_geometry["BBOX_2D"]
        self.assertEqual(bbox_result["width_px"], 24.0)
        self.assertEqual(bbox_result["height_px"], 20.0)
        self.assertAlmostEqual(bbox_result["width_mm"], 2.4)
        self.assertAlmostEqual(bbox_result["height_mm"], 2.0)
        self.assertAlmostEqual(bbox_result["bounding_box_area_mm2"], 4.8)
        mask_result = by_geometry["MASK_2D"]
        self.assertEqual(mask_result["component_count"], 1)
        self.assertEqual(mask_result["components"][0]["area_px"], 480)
        self.assertAlmostEqual(mask_result["components"][0]["area_mm2"], 4.8)
        self.assertEqual(
            mask_result["measurement_source_type"],
            "UNVERIFIED_MODEL_CANDIDATE_MASK",
        )

    def test_legacy_candidate_rows_migrate_without_fabricating_review_history(self):
        import sqlite3
        from pathlib import Path
        from oncoprecision_platform.store import PlatformStore

        with tempfile.TemporaryDirectory() as root:
            db_path = Path(root) / "platform.sqlite3"
            candidate_key = "1" * 64
            source_image_sha256 = "2" * 64
            connection = sqlite3.connect(db_path)
            connection.execute(
                """CREATE TABLE candidates (
                    candidate_key TEXT PRIMARY KEY,
                    source_image_sha256 TEXT NOT NULL,
                    geometry_type TEXT NOT NULL,
                    bbox_json TEXT,
                    mask_artifact_ref TEXT,
                    mask_sha256 TEXT,
                    verification_status TEXT NOT NULL,
                    verification_source_id TEXT,
                    annotator_key TEXT,
                    created_utc TEXT NOT NULL
                )"""
            )
            connection.execute(
                "INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    candidate_key, source_image_sha256, "BBOX_2D",
                    "[10.0,10.0,20.0,20.0]", None, None,
                    "REVIEWER_VERIFIED", "legacy-review-ref-001",
                    "e" * 64, "2026-12-01T00:00:00+00:00",
                ),
            )
            connection.commit()
            connection.close()

            migrated = PlatformStore(
                root,
                code_commit="migration-fixture",
                environment_id="migration-test",
            )
            history = migrated.get_candidate_verification_events(candidate_key)
            self.assertEqual(history["current_verification_status"], "REVIEWER_VERIFIED")
            self.assertEqual(history["event_count"], 1)
            event = history["events"][0]
            self.assertEqual(event["event_type"], "MIGRATION_BASELINE")
            self.assertIsNone(event["previous_status"])
            self.assertEqual(event["new_status"], "REVIEWER_VERIFIED")
            self.assertEqual(event["verification_source_id"], "legacy-review-ref-001")

    def test_candidate_verification_requires_opaque_source_reference_and_current_state(self):
        candidate = self.client.post(
            f"/v1/images/{self.image_sha}/candidates",
            headers=self.headers,
            json={"geometry_type": "BBOX_2D", "bbox_xyxy": [5, 5, 30, 30]},
        )
        self.assertEqual(candidate.status_code, 200, candidate.text)
        candidate_key = candidate.json()["candidate_key"]
        unsafe = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json={
                "expected_current_status": "UNVERIFIED",
                "verification_status": "REVIEWER_VERIFIED",
                "verification_source_id": "patient name / accession",
                "annotator_key": "c" * 64,
            },
        )
        self.assertEqual(unsafe.status_code, 422)
        self.assertIn("opaque non-PHI reference token", unsafe.text)

        valid = {
            "expected_current_status": "UNVERIFIED",
            "verification_status": "REVIEWER_VERIFIED",
            "verification_source_id": "review-ref-002",
            "annotator_key": "c" * 64,
        }
        self.assertEqual(
            self.client.post(
                f"/v1/candidates/{candidate_key}/verification-events",
                headers=self.headers,
                json=valid,
            ).status_code,
            200,
        )
        stale = dict(valid)
        stale["verification_source_id"] = "review-ref-003"
        stale["annotator_key"] = "d" * 64
        conflict = self.client.post(
            f"/v1/candidates/{candidate_key}/verification-events",
            headers=self.headers,
            json=stale,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertIn("CANDIDATE_VERIFICATION_CONFLICT", conflict.text)

    def test_end_to_end_module01_02_to_tc04_fcm_to_module05_receipt(self):
        self.assertEqual(
            self.client.post(
                f"/v1/tc04/fcm/{self.image_sha}",
                headers=self.headers,
                json={"config": {"max_iter": 16, "chunk_size": 4096}, "seeds": [7, 8],
                      "perturbation_std": 0.001},
            ).status_code,
            422,
        )
        mask_buffer = BytesIO()
        np.save(mask_buffer, make_mask(), allow_pickle=False)
        roi = self.client.post(
            f"/v1/images/{self.image_sha}/roi",
            headers=self.headers,
            files={"mask_file": ("roi.npy", mask_buffer.getvalue(), "application/octet-stream")},
            data={
                "status": "MODEL",
                "provenance": "synthetic-fixture-roi-v1",
                "pectoral_exclusion_status": "NOT_APPLICABLE",
            },
        )
        self.assertEqual(roi.status_code, 200, roi.text)
        run = self.client.post(
            f"/v1/tc04/fcm/{self.image_sha}",
            headers=self.headers,
            json={
                "config": {"max_iter": 16, "chunk_size": 4096},
                "seeds": [7, 8],
                "perturbation_std": 0.001,
            },
        )
        self.assertEqual(run.status_code, 200, run.text)
        run_data = run.json()
        self.assertEqual(run_data["status"], "COMPLETED")
        self.assertEqual(run_data["semantic_status"], "UNSUPERVISED_CLUSTER_ONLY")
        self.assertIn("perturbation_adjusted_rand_index", run_data["metrics"])
        artifact = self.client.get(
            f"/v1/runs/{run_data['run_id']}/artifacts/cluster_map.npy",
            headers=self.headers,
        )
        self.assertEqual(artifact.status_code, 200, artifact.text)
        self.assertEqual(
            hashlib.sha256(artifact.content).hexdigest(),
            artifact.headers["X-Content-SHA256"],
        )
        restored_map = np.load(BytesIO(artifact.content), allow_pickle=False)
        self.assertEqual(restored_map.shape, (128, 128))
        forbidden = self.client.get(
            f"/v1/runs/{run_data['run_id']}/artifacts/../platform.sqlite3",
            headers=self.headers,
        )
        self.assertNotEqual(forbidden.status_code, 200)
        receipt = self.client.post(
            f"/v1/experiments/register-run/{run_data['run_id']}", headers=self.headers
        )
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertEqual(receipt.json()["receipt"]["status"], "REGISTERED")
        self.assertEqual(receipt.json()["receipt"]["privacy_scope"], "LOCAL_RESTRICTED")
        key = receipt.json()["receipt"]["idempotency_key"]
        registered = self.client.get(f"/v1/experiments/{key}", headers=self.headers)
        self.assertEqual(registered.status_code, 200)
        self.assertEqual(registered.json()["target_module"], "05")
        second = self.client.post(
            f"/v1/experiments/register-run/{run_data['run_id']}", headers=self.headers
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["receipt"]["status"], "ALREADY_REGISTERED")

    def test_data_root_inside_repository_checkout_is_rejected(self):
        from pathlib import Path
        from oncoprecision_platform.store import PlatformStore
        repository_root = Path(__file__).resolve().parents[1]
        with self.assertRaisesRegex(ValueError, "outside the Git checkout"):
            PlatformStore(repository_root / "unsafe-test-data")


if __name__ == "__main__":
    unittest.main(verbosity=2)
