from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.mammo_mx import (
    MammoMXAuditError,
    _load_metadata,
    _parse_image_id,
    _verify_acquisition_manifest,
    audit_mammo_mx,
    mammo_mx_dataset_record_template,
)
from oncoprecision.datasets.splits import (
    DatasetSplitError,
    create_patient_group_splits,
)
from oncoprecision.training.density import (
    DensityTrainingError,
    _create_sealed_test_receipt,
    _normalise_and_resize,
    _resolve_images,
    _validated_splits,
    train_density_model,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.training.metrics import (
    classification_metrics,
    patient_cluster_bootstrap,
    quadratic_weighted_kappa,
)


def _sha(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _manifest(path: Path, patient_count_per_class: int = 10) -> dict:
    entries = []
    for class_index in range(4):
        for patient_index in range(patient_count_per_class):
            patient = f"p_{class_index * 100 + patient_index:032x}"
            # Two images/views belong to each patient and must stay in the same partition.
            for view_index in range(2):
                entries.append({
                    "image_sha256": hashlib.sha256(
                        f"{patient}-{view_index}".encode()
                    ).hexdigest(),
                    "patient_internal_id": patient,
                    "density_index": class_index,
                    "density_code": f"D{class_index + 1}",
                })
    payload = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "entries": entries,
    }
    payload["manifest_sha256"] = _sha(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def test_image_id_schema_parses_without_emitting_patient_id():
    value = _parse_image_id("000123_R_CC_B2_D3.dcm")
    assert value == {
        "patient": "000123",
        "laterality": "R",
        "view": "CC",
        "birads": "B2",
        "density": "D3",
    }


@pytest.mark.parametrize(
    "value",
    [
        "../000123_R_CC_B2_D3.dcm",
        "000123_R_AX_B2_D3",
        "123_R_CC_B2_D3",
        "000123_R_CC_B7_D3",
        "000123_R_CC_B2_D5",
    ],
)
def test_image_id_schema_rejects_malformed_or_traversal(value):
    with pytest.raises(MammoMXAuditError):
        _parse_image_id(value)


def test_metadata_rows_validate_labels_and_never_emit_image_id(tmp_path):
    path = tmp_path / "Metadata.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "ImageID", "Laterality", "View", "BIRADS", "Breast Density",
            "Patient Age", "Rows", "Columns",
        ])
        writer.writeheader()
        writer.writerow({
            "ImageID": "000123_R_CC_B2_D3",
            "Laterality": "R", "View": "CC", "BIRADS": "B2",
            "Breast Density": "D3", "Patient Age": "50", "Rows": "2048", "Columns": "1664",
        })
    rows = _load_metadata(path)
    assert rows[0]["density_label"] == "C"
    assert rows[0]["density_index"] == 2
    assert "image_id" not in rows[0]


def test_metadata_rows_rejects_filename_label_disagreement(tmp_path):
    path = tmp_path / "Metadata.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "ImageID", "Laterality", "View", "BIRADS", "Breast Density",
            "Patient Age", "Rows", "Columns",
        ])
        writer.writeheader()
        writer.writerow({
            "ImageID": "000123_R_CC_B2_D3",
            "Laterality": "R", "View": "CC", "BIRADS": "B2",
            "Breast Density": "D2", "Patient Age": "50", "Rows": "2048", "Columns": "1664",
        })
    with pytest.raises(MammoMXAuditError, match="FILENAME_METADATA_LABEL_MISMATCH"):
        _load_metadata(path)


def test_patient_grouped_split_has_no_leakage_and_is_deterministic(tmp_path):
    dataset_path = tmp_path / "dataset.json"
    _manifest(dataset_path)
    one = create_patient_group_splits(
        dataset_manifest_path=dataset_path, output_path=tmp_path / "split-one.json", seed=42
    )
    two = create_patient_group_splits(
        dataset_manifest_path=dataset_path, output_path=tmp_path / "split-two.json", seed=42
    )
    assert one["splits"] == two["splits"]
    assert one["split_manifest_sha256"] == two["split_manifest_sha256"]
    assert set(one["splits"]) == {"train", "validation", "test"}
    sets = [set(one["splits"][name]) for name in ("train", "validation", "test")]
    assert sets[0].isdisjoint(sets[1])
    assert sets[0].isdisjoint(sets[2])
    assert sets[1].isdisjoint(sets[2])
    assert sum(map(len, sets)) == 40
    for name in one["splits"]:
        assert set(one["class_patient_counts_by_split"][name].values()) == {1, 2, 3, 4} or all(
            value > 0 for value in one["class_patient_counts_by_split"][name].values()
        )


def test_patient_split_rejects_too_few_patient_groups(tmp_path):
    dataset_path = tmp_path / "dataset.json"
    _manifest(dataset_path, patient_count_per_class=2)
    with pytest.raises(DatasetSplitError, match="INSUFFICIENT_PATIENTS"):
        create_patient_group_splits(
            dataset_manifest_path=dataset_path, output_path=tmp_path / "split.json"
        )


def test_patient_split_rejects_hash_tampering(tmp_path):
    dataset_path = tmp_path / "dataset.json"
    payload = _manifest(dataset_path)
    payload["entries"][0]["density_index"] = 3
    dataset_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DatasetSplitError, match="DATASET_MANIFEST_HASH_MISMATCH"):
        create_patient_group_splits(
            dataset_manifest_path=dataset_path, output_path=tmp_path / "split.json"
        )


def test_qwk_perfect_is_one_and_adjacent_error_is_less_severe_than_distant():
    perfect = np.eye(4, dtype=np.int64) * 5
    adjacent = perfect.copy()
    adjacent[0, 0] -= 1
    adjacent[0, 1] += 1
    distant = perfect.copy()
    distant[0, 0] -= 1
    distant[0, 3] += 1
    assert quadratic_weighted_kappa(perfect) == pytest.approx(1.0)
    assert quadratic_weighted_kappa(adjacent) > quadratic_weighted_kappa(distant)


def test_classification_metrics_report_ordinal_and_calibration_metrics():
    labels = np.array([0, 1, 2, 3])
    probabilities = np.eye(4, dtype=np.float64) * 0.9 + 0.025
    result = classification_metrics(labels, probabilities)
    assert result["accuracy"] == 1.0
    assert result["macro_f1"] == 1.0
    assert result["balanced_accuracy"] == 1.0
    assert result["quadratic_weighted_kappa"] == pytest.approx(1.0)
    assert result["multiclass_brier_score"] < 0.01
    assert result["expected_calibration_error_15_bins"] == pytest.approx(0.075)


def test_bootstrap_resamples_patient_clusters_and_is_reproducible():
    labels = np.tile(np.arange(4), 12)
    probabilities = np.eye(4)[labels] * 0.8 + 0.05
    patient_ids = np.array([f"p_{index:032x}" for index in range(12) for _ in range(4)])
    first = patient_cluster_bootstrap(
        labels, probabilities, patient_ids, draws=120, seed=5
    )
    second = patient_cluster_bootstrap(
        labels, probabilities, patient_ids, draws=120, seed=5
    )
    assert first == second
    assert first["status"] == "ESTIMATED"
    assert first["resampling_unit"] == "PATIENT"



def test_local_dataset_template_does_not_claim_governance_approval():
    record = mammo_mx_dataset_record_template()
    assert record.admission_status.value == "REQUIRES_REVIEW"
    assert record.rights_holder == "UNKNOWN"
    assert record.permitted_use_scope == "UNKNOWN"
    assert record.redistribution_conditions == "UNKNOWN"
    assert record.research_restrictions == "UNKNOWN"


def test_metadata_rejects_duplicate_canonical_image_id(tmp_path):
    path = tmp_path / "Metadata.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "ImageID", "Laterality", "View", "BIRADS", "Breast Density",
            "Patient Age", "Rows", "Columns",
        ])
        writer.writeheader()
        for identifier in ("000123_R_CC_B2_D3", "000123_R_CC_B2_D3.dcm"):
            writer.writerow({
                "ImageID": identifier,
                "Laterality": "R", "View": "CC", "BIRADS": "B2",
                "Breast Density": "D3", "Patient Age": "50", "Rows": "2048", "Columns": "1664",
            })
    with pytest.raises(MammoMXAuditError, match="METADATA_DUPLICATE_IMAGE_ID"):
        _load_metadata(path)


def test_sealed_test_receipt_is_exclusive_and_hash_linked(tmp_path):
    receipt = tmp_path / "analysis-control" / "sealed-test-access.json"
    payload = {"dataset_manifest_sha256": "a" * 64, "purpose": "test"}
    first = _create_sealed_test_receipt(receipt, payload)
    assert len(first) == 64
    assert receipt.is_file()
    with pytest.raises(DensityTrainingError, match="SEALED_TEST_ALREADY_ACCESSED"):
        _create_sealed_test_receipt(receipt, payload)


def test_full_field_resize_preserves_aspect_ratio_and_canvas_shape():
    torch = pytest.importorskip("torch")
    image = np.arange(100 * 200, dtype=np.float32).reshape(100, 200)
    resized = _normalise_and_resize(image, "MONOCHROME2", 128, torch)
    assert tuple(resized.shape) == (1, 128, 128)
    # 2:1 source aspect ratio becomes a centered 64x128 content region.
    nonzero_rows = torch.where(resized[0].sum(dim=1) > 0)[0]
    assert int(nonzero_rows.numel()) == 64
    assert int(nonzero_rows.min()) == 32
    assert int(nonzero_rows.max()) == 95



def _make_source_mammo(path, *, laterality: str, view: str) -> None:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    # Source has anonymized the DICOM PatientID; patient linkage is retained by ImageID.
    ds.Modality = "MG"
    ds.ImageLaterality = laterality
    ds.ViewPosition = view
    ds.Rows = 8
    ds.Columns = 8
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.BurnedInAnnotation = "NO"
    ds.PixelData = np.arange(64, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)


def _authorized_mammo_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX",
        source="Zenodo record 17740027",
        version="1.0.0",
        license_id="cc-by-4.0",
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Documented source rights holder",
        permitted_use_scope="Approved local retrospective research",
        redistribution_conditions="CC BY 4.0 attribution; local restrictions documented",
        research_restrictions="No re-identification; research only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        authorization_date="2026-12-13",
        authorization_evidence_reference="local://approval/test-fixture",
        responsible_for_intake="automated test fixture",
    )


def test_direct_density_trainer_blocks_audit_only_source_before_torch_or_data_access(tmp_path):
    record_path = tmp_path / "accepted-dataset-record.json"
    record_path.write_text(
        json.dumps(_authorized_mammo_record().to_dict()),
        encoding="utf-8",
    )
    evidence = {
        "source_access_verified": True,
        "source_integrity_verified": True,
        "rights_and_license_reviewed": True,
        "local_authorization_approved": True,
        "privacy_and_deidentification_reviewed": True,
        "patient_linkage_verified": True,
        "density_label_semantics_verified": True,
        "patient_grouped_partition_verified": True,
    }

    with pytest.raises(
        DensityTrainingError,
        match="DENSITY_SOURCE_PREFLIGHT_BLOCKED:BLOCKED_SOURCE_ADAPTER_NOT_TRAINING_READY",
    ):
        train_density_model(
            data_root=tmp_path / "missing-source-tree",
            dataset_manifest_path=tmp_path / "missing-manifest.json",
            split_manifest_path=tmp_path / "missing-split.json",
            output_dir=tmp_path / "density-run",
            repository_root=Path(__file__).resolve().parents[1],
            dataset_record_path=record_path,
            evidence=evidence,
        )


def test_mammo_mx_audit_hmacs_filename_patient_token_when_dicom_patientid_absent(
    tmp_path, monkeypatch
):
    data_root = tmp_path / "MammoMX"
    dicom_root = data_root / "dicom" / "B0"
    dicom_root.mkdir(parents=True)
    rows = []
    # Three distinct patients in every density class make the synthetic pilot stratifiable.
    for density_index, density_code in enumerate(("D1", "D2", "D3", "D4")):
        for patient_index in range(3):
            patient = f"{density_index * 100 + patient_index + 1:06d}"
            laterality = "R" if patient_index % 2 == 0 else "L"
            view = "CC"
            birads = "B0"
            image_id = f"{patient}_{laterality}_{view}_{birads}_{density_code}"
            _make_source_mammo(
                dicom_root / f"{image_id}.dcm",
                laterality=laterality,
                view=view,
            )
            rows.append({
                "ImageID": image_id,
                "Laterality": laterality,
                "View": view,
                "BIRADS": birads,
                "Breast Density": density_code,
                "Patient Age": "50",
                "Rows": "8",
                "Columns": "8",
            })

    metadata_path = data_root / "Metadata.csv"
    with metadata_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    archive_path = data_root / "B0.zip"
    archive_path.write_bytes(b"synthetic archive fixture")
    manifest = {
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "license": "cc-by-4.0",
        "scope": ["Metadata.csv", "B0.zip"],
        "files": [
            {
                "filename": "Metadata.csv",
                "sha256": hashlib.sha256(metadata_path.read_bytes()).hexdigest(),
                "size_bytes": metadata_path.stat().st_size,
            },
            {
                "filename": "B0.zip",
                "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
                "size_bytes": archive_path.stat().st_size,
            },
        ],
        "data_stored_in_git": False,
    }
    (data_root / "mammo_mx_acquisition_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    record_path = data_root / "dataset_record.local.json"
    record_path.write_text(
        json.dumps(_authorized_mammo_record().to_dict()),
        encoding="utf-8",
    )

    # This synthetic integration fixture bypasses the real Zenodo checksum verifier;
    # the separate source-integrity test below covers that fail-closed contract.
    monkeypatch.setattr(
        "oncoprecision.datasets.mammo_mx._verify_acquisition_manifest",
        lambda _root: manifest,
    )
    report = audit_mammo_mx(
        data_root=data_root,
        dataset_record_path=record_path,
        identity_key=b"mammo-mx-hmac-test-key-32-bytes!!",
    )
    assert report["status"] == "PILOT_ONLY"
    assert report["training_eligible"] is False
    assert report["patient_count"] == 12
    assert report["class_patient_counts"] == {
        "D1": 3, "D2": 3, "D3": 3, "D4": 3,
    }
    dataset_manifest_path = data_root / "bcqe_density_dataset_manifest.json"
    serialized = dataset_manifest_path.read_text(encoding="utf-8")
    for row in rows:
        assert row["ImageID"].split("_")[0] not in serialized
    payload = json.loads(serialized)
    assert all(
        item["patient_identity_source"] == "IMAGE_ID_PATIENT_TOKEN_HMAC"
        for item in payload["entries"]
    )
    assert all(item["patient_internal_id"].startswith("p_") for item in payload["entries"])




def test_padding_is_excluded_from_percentile_normalization():
    torch = pytest.importorskip("torch")
    pixels = np.zeros((20, 40), dtype=np.uint16)
    pixels[2:18, 2:38] = np.arange(16 * 36, dtype=np.uint16).reshape(16, 36) + 100
    tensor = _normalise_and_resize(
        pixels,
        "MONOCHROME2",
        128,
        torch,
        pixel_padding_value=0,
    )
    assert tuple(tensor.shape) == (1, 128, 128)
    # All declared padding pixels remain black after interpolation.
    assert float(tensor.min()) == pytest.approx(0.0)
    assert float(tensor.max()) == pytest.approx(1.0)


def test_all_padding_pixels_are_rejected():
    torch = pytest.importorskip("torch")
    pixels = np.zeros((20, 40), dtype=np.uint16)
    with pytest.raises(DensityTrainingError, match="NO_VALID_NON_PADDING_PIXELS"):
        _normalise_and_resize(
            pixels,
            "MONOCHROME2",
            128,
            torch,
            pixel_padding_value=0,
        )



def test_acquisition_audit_rejects_a_rewritten_local_manifest(tmp_path):
    data_root = tmp_path / "MammoMX"
    data_root.mkdir()
    metadata_path = data_root / "Metadata.csv"
    metadata_path.write_text("synthetic metadata", encoding="utf-8")
    archive_path = data_root / "B0.zip"
    archive_path.write_bytes(b"not the published Zenodo B0 archive")
    manifest = {
        "record_id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "version": "1.0.0",
        "license": "cc-by-4.0",
        "scope": ["Metadata.csv", "B0.zip"],
        "files": [
            {
                "filename": "Metadata.csv",
                "md5": "aad9a12b988a684df831ec1338ed616f",
                "sha256": hashlib.sha256(metadata_path.read_bytes()).hexdigest(),
                "size_bytes": metadata_path.stat().st_size,
            },
            {
                "filename": "B0.zip",
                "md5": "ab939d1fd5151d5962f933d61046a9ab",
                "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
                "size_bytes": archive_path.stat().st_size,
            },
        ],
        "data_stored_in_git": False,
    }
    (data_root / "mammo_mx_acquisition_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    with pytest.raises(MammoMXAuditError, match="ACQUISITION_SOURCE_FILE_HASH_MISMATCH"):
        _verify_acquisition_manifest(data_root)



def test_density_resolver_does_not_hash_sealed_test_before_checkpoint_freeze(tmp_path, monkeypatch):
    from oncoprecision.intake.engine import patient_pseudonym_from_source_token
    import oncoprecision.training.density as density

    identity_key = b"K" * 32
    dicom_root = tmp_path / "dicom"
    dicom_root.mkdir()
    patients = ("000001", "000002", "000003")
    entries = []
    patient_ids = []
    expected_hashes = []
    paths = []
    for index, patient_token in enumerate(patients):
        image_id = f"{patient_token}_R_CC_B0_D{index + 1}"
        path = dicom_root / f"{image_id}.dcm"
        payload = f"synthetic-dicom-{patient_token}".encode()
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        patient_id = patient_pseudonym_from_source_token(
            identity_key,
            dataset_id="mammo-mx-17740027",
            source_token=patient_token,
        )
        entries.append({
            "image_sha256": digest,
            "patient_internal_id": patient_id,
            "density_index": index,
        })
        patient_ids.append(patient_id)
        expected_hashes.append(digest)
        paths.append(path)

    hashed_paths = []
    original_hash = density._sha256_file

    def observe_hash(path):
        hashed_paths.append(Path(path))
        return original_hash(path)

    monkeypatch.setattr(density, "_sha256_file", observe_hash)
    resolved = _resolve_images(
        tmp_path,
        entries,
        selected_patient_ids=set(patient_ids[:2]),
        identity_key=identity_key,
    )
    assert set(resolved) == set(expected_hashes[:2])
    assert set(hashed_paths) == set(paths[:2])
    assert paths[2] not in hashed_paths


def test_density_loader_accepts_experiment_bundle_patient_group_hashes(tmp_path):
    from oncoprecision.training.density import _canonical_sha256

    patients = [
        f"p_{index:032x}"
        for index in range(12)
    ]
    entries = []
    for class_index in range(4):
        for split_index in range(3):
            patient = patients[class_index * 3 + split_index]
            entries.append({
                "asset_id": "a_" + hashlib.sha256(patient.encode()).hexdigest(),
                "patient_internal_id": patient,
                "density_index": class_index,
            })
    dataset_manifest = {
        "manifest_sha256": "a" * 64,
        "source_mode": "ZENODO_ZIP_MEMBER_RANGE",
    }
    groups = []
    for index, patient in enumerate(patients):
        groups.append({
            "group_sha256": hashlib.sha256(patient.encode()).hexdigest(),
            "partition": ("TRAIN", "VALIDATION", "TEST")[index % 3],
        })
    split_payload = {
        "schema_version": "1.0",
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_unit": "PATIENT",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": groups,
    }
    split_payload["split_manifest_sha256"] = _canonical_sha256(split_payload)
    split_path = tmp_path / "bundle-split.json"
    split_path.write_text(json.dumps(split_payload), encoding="utf-8")

    validated, patient_to_split = _validated_splits(
        split_path,
        dataset_manifest,
        entries,
    )
    assert validated["split_manifest_sha256"] == split_payload["split_manifest_sha256"]
    assert len(patient_to_split) == 12
    assert validated["patient_counts_by_split"] == {
        "train": 4,
        "validation": 4,
        "test": 4,
    }
    assert validated["image_counts_by_split"] == {
        "train": 4,
        "validation": 4,
        "test": 4,
    }



def test_sealed_test_receipt_binds_canonical_payload_and_is_one_time(tmp_path):
    from oncoprecision.training.density import (
        _canonical_sha256,
        _create_sealed_test_receipt,
    )

    payload = {
        "schema_version": "1.0",
        "dataset_manifest_sha256": "a" * 64,
        "split_manifest_sha256": "b" * 64,
        "best_model_sha256": "c" * 64,
        "configuration_sha256": "d" * 64,
        "protocol_sha256": "e" * 64,
        "code_commit_sha": "f" * 40,
        "code_tree_sha": "1" * 40,
        "purpose": "ONE_FINAL_SEALED_TEST_EVALUATION",
    }
    path = tmp_path / "analysis-control" / "sealed-test-access.json"
    file_digest = _create_sealed_test_receipt(path, payload)
    serialized = json.loads(path.read_text(encoding="utf-8"))
    declared = serialized.pop("receipt_sha256")
    assert declared == _canonical_sha256(serialized)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == file_digest
    with pytest.raises(DensityTrainingError, match="SEALED_TEST_ALREADY_ACCESSED"):
        _create_sealed_test_receipt(path, payload)
