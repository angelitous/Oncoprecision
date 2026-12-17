from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.dicom.reader import read_dicom
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.intake.engine import patient_pseudonym_from_source_token
from oncoprecision.training import bcqe_fcm


ROOT = Path(__file__).resolve().parents[1]
IDENTITY_KEY = b"synthetic-oncoprecision-identity-key-material-32-bytes"


def _patient_pseudonym(token: str) -> str:
    return patient_pseudonym_from_source_token(
        IDENTITY_KEY,
        dataset_id=bcqe_fcm.DATASET_ID,
        source_token=token,
    )


def _synthetic_dicom(path: Path, patient_token: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rows = 48
    columns = 48
    base = rng.integers(100, 3500, size=(rows, columns), dtype=np.uint16)
    gradient = np.linspace(0, 700, columns, dtype=np.uint16)[None, :]
    pixels = np.ascontiguousarray(base + gradient)

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    dataset.SOPClassUID = meta.MediaStorageSOPClassUID
    dataset.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    dataset.StudyInstanceUID = generate_uid()
    dataset.SeriesInstanceUID = generate_uid()
    dataset.PatientID = patient_token
    dataset.Modality = "MG"
    dataset.ImageLaterality = "R" if seed % 2 == 0 else "L"
    dataset.Laterality = dataset.ImageLaterality
    dataset.ViewPosition = "CC" if seed % 2 == 0 else "MLO"
    dataset.Rows = rows
    dataset.Columns = columns
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.BurnedInAnnotation = "NO"
    dataset.PixelSpacing = [0.1, 0.1]
    dataset.PixelData = pixels.tobytes(order="C")
    dataset.save_as(path, enforce_file_format=True)
    return pixels


def _accepted_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX synthetic integration fixture",
        source="Synthetic CI fixture; no patient data",
        version="1.0.0",
        license_id="cc-by-4.0",
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic CI fixture",
        permitted_use_scope="Synthetic software testing only",
        redistribution_conditions="No source images are redistributed",
        research_restrictions="No patient data; synthetic test only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-ci-fixture",
        responsible_for_intake="CI test fixture",
    )


def test_fcm_complete_synthetic_pipeline_leaves_test_patients_unread(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    dicom_root = data_root / "dicom" / "B0"
    dicom_root.mkdir(parents=True)
    metadata_path = data_root / "Metadata.csv"
    metadata_path.write_text(
        "ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n",
        encoding="utf-8",
    )
    record_path = data_root / "dataset_record.local.json"
    record_path.write_text(
        json.dumps(_accepted_record().to_dict()),
        encoding="utf-8",
    )
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", IDENTITY_KEY.decode("ascii"))

    entries = []
    for index in range(20):
        token = f"{index + 1:06d}"
        laterality = "R" if index % 2 == 0 else "L"
        view = "CC" if index % 2 == 0 else "MLO"
        image_id = f"{token}_{laterality}_{view}_B0_D1"
        source_path = dicom_root / f"{image_id}.dcm"
        pixels = _synthetic_dicom(source_path, token, seed=index + 101)
        decoded = read_dicom(source_path)
        patient_pseudonym = _patient_pseudonym(token)
        entries.append({
            "image_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
            "pixel_sha256": hashlib.sha256(
                np.ascontiguousarray(decoded.pixels).tobytes(order="C")
            ).hexdigest(),
            "patient_internal_id": patient_pseudonym,
            "density_code": "D1",
            "density_index": 0,
            "birads_code": "B0",
            "laterality": laterality,
            "view": view,
            "rows": int(pixels.shape[0]),
            "columns": int(pixels.shape[1]),
        })

    metadata_path.write_text(
        "ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n"
        + "".join(
            f"{index + 1:06d}_{'R' if index % 2 == 0 else 'L'}_"
            f"{'CC' if index % 2 == 0 else 'MLO'}_B0_D1,"
            f"{'R' if index % 2 == 0 else 'L'},"
            f"{'CC' if index % 2 == 0 else 'MLO'},B0,D1,50,48,48\n"
            for index in range(20)
        ),
        encoding="utf-8",
    )

    acquisition = {
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "license": "cc-by-4.0",
        "data_stored_in_git": False,
        "files": [{"filename": "Metadata.csv"}],
    }
    acquisition_path = data_root / "mammo_mx_acquisition_manifest.json"
    acquisition_path.write_text(
        json.dumps(acquisition, sort_keys=True),
        encoding="utf-8",
    )
    acquisition_sha256 = hashlib.sha256(acquisition_path.read_bytes()).hexdigest()
    metadata_sha256 = hashlib.sha256(metadata_path.read_bytes()).hexdigest()

    dataset_manifest = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "source_version": "1.0.0",
        "license_id": "cc-by-4.0",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "acquisition_manifest_sha256": acquisition_sha256,
        "metadata_sha256": metadata_sha256,
        "entries": entries,
    }
    canonical = json.dumps(
        dataset_manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    dataset_manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
    dataset_manifest_path = data_root / "bcqe_density_dataset_manifest.json"
    dataset_manifest_path.write_text(
        json.dumps(dataset_manifest, indent=2),
        encoding="utf-8",
    )

    (data_root / "bcqe_density_audit_report.json").write_text(
        json.dumps({
            "dataset_id": "mammo-mx-17740027",
            "status": "CLASS_COVERAGE_INCOMPLETE",
            "training_eligible": False,
            "full_cohort_archive_coverage": True,
            "manifest_sha256": dataset_manifest["manifest_sha256"],
            "admission_status": "ACCEPTED",
            "matched_image_count": 20,
            "decoded_image_count": 20,
            "patient_count": 20,
        }),
        encoding="utf-8",
    )

    frozen_splits = bcqe_fcm.create_unsupervised_patient_splits(
        [item["patient_internal_id"] for item in entries],
        seed=23,
        minimum_patients=20,
    )
    partition_for_patient = {
        patient: partition.upper()
        for partition, patient_ids in frozen_splits.items()
        for patient in patient_ids
    }
    frozen_split_manifest = {
        "schema_version": "1.0",
        "split_id": "mammo-mx-fcm-frozen-synthetic-v1",
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": [
            {
                "group_sha256": hashlib.sha256(
                    item["patient_internal_id"].encode("utf-8")
                ).hexdigest(),
                "partition": partition_for_patient[item["patient_internal_id"]],
            }
            for item in entries
        ],
    }
    frozen_split_path = data_root / "frozen-split-manifest.json"
    frozen_split_path.write_text(
        json.dumps(frozen_split_manifest, sort_keys=True),
        encoding="utf-8",
    )
    split_audit_path = data_root / "frozen-split-audit.json"
    split_audit_path.write_text(
        json.dumps({"audit_status": "PASS"}, sort_keys=True),
        encoding="utf-8",
    )
    test_files = {
        dicom_root / f"{index + 1:06d}_{'R' if index % 2 == 0 else 'L'}_"
        f"{'CC' if index % 2 == 0 else 'MLO'}_B0_D1.dcm"
        for index in range(20)
        if _patient_pseudonym(f"{index + 1:06d}") in set(
            frozen_splits["test"]
        )
    }
    hashed_source_files: list[Path] = []
    decoded_source_files: list[Path] = []
    decoded_source_hashes: list[str] = []
    original_hash = bcqe_fcm._sha256_file
    original_read = bcqe_fcm.read_dicom

    def track_hash(path: Path) -> str:
        candidate = Path(path)
        if candidate.suffix == ".dcm":
            hashed_source_files.append(candidate)
        return original_hash(candidate)

    def track_read(path: Path):
        candidate = Path(path)
        decoded_source_files.append(candidate)
        image = original_read(candidate)
        decoded_source_hashes.append(image.source_file_sha256)
        return image

    monkeypatch.setattr(bcqe_fcm, "_sha256_file", track_hash)
    monkeypatch.setattr(bcqe_fcm, "read_dicom", track_read)
    # The pytest process itself may leave coverage artifacts in the checkout.
    # Bind the real commit/tree while bypassing only the worktree-clean assertion
    # for this synthetic integration fixture; production execution remains strict.
    import subprocess
    commit = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    tree = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    monkeypatch.setattr(bcqe_fcm, "_git_provenance", lambda _: (commit, tree))
    # This test deliberately substitutes a source-ready preflight so the
    # synthetic FCM math/late-test behavior can be exercised independently.
    # A separate test verifies the real Mammo-MX source profile blocks dispatch.
    monkeypatch.setattr(
        bcqe_fcm,
        "_require_mammo_mx_fcm_source_ready",
        lambda **_kwargs: {
            "status": "READY_FOR_EXPLORATORY_EXECUTION",
            "can_execute": True,
            "compatibility": {"decision": "EXPLORATORY_ONLY"},
        },
    )
    output_dir = tmp_path / "run-output"
    cohort_cache = BoundedAssetCache(
        tmp_path / "cohort-image-cache",
        max_bytes=64 * 1024**2,
    )

    result = bcqe_fcm.run_bcqe_fcm(
        data_root=data_root,
        dataset_manifest_path=dataset_manifest_path,
        dataset_record_path=record_path,
        output_dir=output_dir,
        repository_root=ROOT,
        seed=17,
        samples_per_patient=8,
        max_iterations=30,
        stability_repeats=2,
        inference_batch_pixels=256,
        map_images_per_split=1,
        map_side=32,
        minimum_patients=20,
        split_manifest_path=frozen_split_path,
        split_audit_path=split_audit_path,
        asset_cache=cohort_cache,
        image_batch_size=3,
    )

    assert result["status"] == "EXPLORATORY_CLUSTERING_COMPLETE"
    assert result["cohort_image_count"] == 20
    assert result["processed_image_count"] == 17
    assert result["test_image_count"] == 3
    assert result["test_access_status"] == "NOT_ACCESSED"
    # All 17 train/validation files are hash-resolved once. The cache-backed
    # cohort DataLoader decodes each training patient image once for balanced
    # feature mini-batches; validation images are decoded once for fixed-center
    # summary inference. Training images are decoded again for run summaries.
    all_source_files = set(dicom_root.glob("*.dcm"))
    non_test_files = all_source_files - test_files
    training_files = {
        path for path in non_test_files
        if _patient_pseudonym(path.stem.split("_")[0]) in set(
            json.loads(
                (output_dir / "split_manifest.json").read_text(encoding="utf-8")
            )["splits"]["train"]
        )
    }
    assert len(hashed_source_files) == 17
    assert set(hashed_source_files) == non_test_files
    assert len(decoded_source_files) == 31
    assert set(decoded_source_hashes) == {
        item["image_sha256"] for item in entries
        if item["patient_internal_id"] in {
            patient
            for split_name in ("train", "validation")
            for patient in frozen_splits[split_name]
        }
    }
    expected_decode_counts = {
        hashlib.sha256(path.read_bytes()).hexdigest(): (
            2 if path in training_files else 1
        )
        for path in non_test_files
    }
    assert all(
        decoded_source_hashes.count(digest) == count
        for digest, count in expected_decode_counts.items()
    )
    assert not (set(hashed_source_files) & test_files)
    test_digests = {hashlib.sha256(path.read_bytes()).hexdigest() for path in test_files}
    assert not (set(decoded_source_hashes) & test_digests)
    cache_stats = cohort_cache.stats()
    expected_cached_bytes = sum(path.stat().st_size for path in non_test_files)
    assert cache_stats.used_bytes == expected_cached_bytes
    assert cache_stats.cache_misses == len(non_test_files)
    assert cache_stats.cache_hits == len(training_files)
    assert cache_stats.eviction_count == 0
    assert cache_stats.bytes_evicted == 0
    assert result["output_artifact_count"] >= 9

    run_manifest = json.loads((output_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert run_manifest["configuration"]["image_batch_size"] == 3
    assert run_manifest["configuration"]["cache_retention_policy"] == "RETAIN_UNTIL_PRESSURE"
    train_patient_count = len(frozen_splits["train"])
    b0_model = json.loads((output_dir / "B0_model.json").read_text(encoding="utf-8"))
    b1_model = json.loads((output_dir / "B1_model.json").read_text(encoding="utf-8"))
    assert b0_model["training_sample_count"] == train_patient_count * 8
    assert b1_model["training_sample_count"] == train_patient_count * 8
    assert run_manifest["data_loading"]["loader"] == "MammoMXCohortFeatureDataLoader"
    assert run_manifest["data_loading"]["cache_mode"] == "BOUNDED_SHA256_CONTENT_ADDRESSED"
    assert run_manifest["data_loading"]["cache_retention_policy"] == "RETAIN_UNTIL_PRESSURE"
    assert run_manifest["data_loading"]["eviction_policy"] == "LRU_UNLEASED_ONLY_WHEN_CAPACITY_REQUIRED"

    evaluation = json.loads((output_dir / "evaluation.json").read_text(encoding="utf-8"))
    assert evaluation["test_split"]["status"] == "NOT_ACCESSED"
    assert evaluation["aggregate_by_method_and_patient_split"]["B0"].keys() == {
        "train", "validation"
    }
    image_summaries = json.loads(
        (output_dir / "image_summaries.json").read_text(encoding="utf-8")
    )["image_summaries"]
    assert len(image_summaries) == 17
    assert {item["split"] for item in image_summaries} == {"train", "validation"}
    run_manifest = json.loads((output_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert run_manifest["test_access_status"] == "NOT_ACCESSED"
    assert run_manifest["test_access_policy"] == "NO_TEST_PIXEL_ACCESS_DURING_THIS_COHORT_RUN"
    assert run_manifest["split_manifest_sha256"] == hashlib.sha256(
        frozen_split_path.read_bytes()
    ).hexdigest()
    assert run_manifest["split_audit_sha256"] == hashlib.sha256(
        split_audit_path.read_bytes()
    ).hexdigest()
    assert run_manifest["random_seeds"] == {"fcm": 17, "b1": 1017}
    assert json.loads((output_dir / "split_manifest.json").read_text(encoding="utf-8"))[
        "splits"
    ] == frozen_splits
    assert run_manifest["protocol_id"] == "bcqe-fcm-exploratory-protocol-v1"
    assert run_manifest["protocol_status"] == "DRAFT"
    assert len(run_manifest["protocol_file_sha256"]) == 64
    assert result["protocol_file_sha256"] == run_manifest["protocol_file_sha256"]
