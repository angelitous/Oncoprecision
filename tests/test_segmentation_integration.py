from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.masks import (
    canonical_sha256,
    create_patient_grouped_mask_splits,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.training import segmentation


ROOT = Path(__file__).resolve().parents[1]
IDENTITY_KEY = b"synthetic-segmentation-identity-key-material-32-bytes"
PROTOCOL_ID = "synthetic-whole-breast-unet-v1"
PROTOCOL_SHA256 = "c" * 64


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dataset_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="local-expert-mask-cohort",
        name="Synthetic expert mask cohort",
        source="Synthetic integration test; no patient images",
        version="1.0.0",
        license_id="synthetic-test-license",
        license_reference="https://example.org/synthetic-test-license",
        modality="2D mammography DICOM",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic test fixture",
        permitted_use_scope="Synthetic software testing only",
        redistribution_conditions="No real data",
        research_restrictions="Synthetic software testing only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-mask-test",
        responsible_for_intake="automated integration test",
    )


def _write_dicom(path: Path, patient_token: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rows = 64
    columns = 64
    pixels = rng.integers(100, 3000, size=(rows, columns), dtype=np.uint16)
    pixels[8:56, 8:56] += 3000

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
    dataset.ImageLaterality = "R"
    dataset.Laterality = "R"
    dataset.ViewPosition = "MLO"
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


def _mask_artifact(
    data_root: Path,
    *,
    image_uid: str,
    target_id: str,
    mask: np.ndarray,
    class_name: str,
) -> dict[str, object]:
    relative_path = f"masks/{image_uid}-{target_id}.npy"
    path = data_root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, mask, allow_pickle=False)
    reader_inputs = []
    for reader_index in (1, 2):
        reader_relative_path = (
            f"masks/readers/{image_uid}-{target_id}-reader-{reader_index}.npy"
        )
        reader_path = data_root / reader_relative_path
        reader_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(reader_path, mask, allow_pickle=False)
        reader_inputs.append({
            "reader_id_hmac_sha256": hashlib.sha256(
                f"synthetic-reader-{reader_index}".encode()
            ).hexdigest(),
            "relative_path": reader_relative_path,
            "sha256": _sha256(reader_path),
            "encoding": "NPY_UINT8_CLASS_INDEX",
        })
    evidence_hash = hashlib.sha256(
        f"adjudication-{image_uid}-{target_id}".encode()
    ).hexdigest()
    return {
        "relative_path": relative_path,
        "sha256": _sha256(path),
        "encoding": "NPY_UINT8_CLASS_INDEX",
        "class_values_present": [1],
        "pixel_count_by_class": {class_name: int(np.count_nonzero(mask == 1))},
        "reader_count": 2,
        "reader_inputs": reader_inputs,
        "adjudicated": True,
        "adjudication_evidence_sha256": evidence_hash,
        "adjudication_record": {
            "adjudicator_id_hmac_sha256": hashlib.sha256(
                f"synthetic-adjudicator-{image_uid}-{target_id}".encode()
            ).hexdigest(),
            "method": "BLINDED_INDEPENDENT_REVIEW_AND_CONSENSUS",
            "outcome": "CONSENSUS",
            "evidence_sha256": evidence_hash,
        },
    }


def test_frozen_mask_unet_runs_synthetic_train_validation_and_one_time_test(
    tmp_path,
    monkeypatch,
):
    data_root = tmp_path / "data"
    dicom_root = data_root / "dicom" / "B0"
    dicom_root.mkdir(parents=True)
    mask_manifest_path = data_root / "mask-manifest.json"
    split_manifest_path = data_root / "analysis-control" / "mask-split.json"
    record_path = data_root / "dataset_record.local.json"
    record_path.write_text(
        json.dumps(_dataset_record().to_dict()),
        encoding="utf-8",
    )

    targets = [
        {
            "target_id": "whole_breast",
            "mask_protocol_id": PROTOCOL_ID,
            "mask_protocol_status": "FROZEN",
            "mask_protocol_sha256": PROTOCOL_SHA256,
            "class_map": {"BREAST": 1},
            "applicable_views": ["CC", "MLO"],
            "not_applicable_views": [],
            "minimum_reader_count": 2,
            "adjudication_required": True,
            "mutually_exclusive_classes": True,
        },
        {
            "target_id": "pectoral_muscle",
            "mask_protocol_id": "synthetic-pectoral-unet-v1",
            "mask_protocol_status": "FROZEN",
            "mask_protocol_sha256": "d" * 64,
            "class_map": {"PECTORAL": 1},
            "applicable_views": ["MLO"],
            "not_applicable_views": ["CC"],
            "minimum_reader_count": 2,
            "adjudication_required": True,
            "mutually_exclusive_classes": True,
        },
    ]
    images = []
    test_patient_groups: set[str] = set()
    for index in range(20):
        token = f"{index + 1:06d}"
        patient_hmac = hmac.new(
            IDENTITY_KEY,
            f"patient\x00{token}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        image_uid = hashlib.sha256(f"image-{index}".encode()).hexdigest()
        image_name = f"{token}_R_MLO_B0_D1.dcm"
        relative_path = f"dicom/B0/{image_name}"
        dicom_path = data_root / relative_path
        stored_pixels = _write_dicom(dicom_path, token, seed=100 + index)
        source_sha256 = _sha256(dicom_path)
        pixel_sha256 = hashlib.sha256(
            np.ascontiguousarray(stored_pixels).tobytes(order="C")
        ).hexdigest()

        whole_breast_mask = np.zeros((64, 64), dtype=np.uint8)
        whole_breast_mask[8:56, 8:56] = 1
        pectoral_mask = np.zeros((64, 64), dtype=np.uint8)
        pectoral_mask[:20, :28] = 1
        annotations = [
            {
                "target_id": "whole_breast",
                "annotation_state": "ANNOTATED",
                "mask_artifact": _mask_artifact(
                    data_root,
                    image_uid=image_uid,
                    target_id="whole_breast",
                    mask=whole_breast_mask,
                    class_name="BREAST",
                ),
                "negative_evidence": None,
            },
            {
                "target_id": "pectoral_muscle",
                "annotation_state": "ANNOTATED",
                "mask_artifact": _mask_artifact(
                    data_root,
                    image_uid=image_uid,
                    target_id="pectoral_muscle",
                    mask=pectoral_mask,
                    class_name="PECTORAL",
                ),
                "negative_evidence": None,
            },
        ]
        images.append({
            "image_uid": image_uid,
            "patient_group_hmac_sha256": patient_hmac,
            "relative_path": relative_path,
            "image_sha256": source_sha256,
            "pixel_sha256": pixel_sha256,
            "width": 64,
            "height": 64,
            "view_position": "MLO",
            "laterality": "R",
            "target_annotations": annotations,
        })

    record_sha256 = _sha256(record_path)
    mask_manifest = {
        "schema_version": "1.0",
        "dataset_id": "local-expert-mask-cohort",
        "dataset_version": "1.0.0",
        "target_task_id": "roi-anatomy-segmentation",
        "target_family": "ANATOMICAL_MASKS",
        "source_domain": "SYNTHETIC_FFDM",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": record_sha256,
        "rights_evidence_sha256": hashlib.sha256(b"rights").hexdigest(),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": hashlib.sha256(b"patient-linkage").hexdigest(),
        "reader_adjudication_status": "ADJUDICATED",
        "reader_adjudication_evidence_sha256": hashlib.sha256(b"reader-adjudication").hexdigest(),
        "coordinate_system": "SOURCE_PIXEL_GRID",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": hashlib.sha256(b"coordinate-semantics").hexdigest(),
        "source_manifest_sha256": hashlib.sha256(b"source-manifest").hexdigest(),
        "annotation_manifest_sha256": hashlib.sha256(b"annotation-manifest").hexdigest(),
        "targets": targets,
        "images": images,
    }
    mask_manifest["manifest_sha256"] = canonical_sha256(mask_manifest)
    mask_manifest_path.write_text(json.dumps(mask_manifest, indent=2), encoding="utf-8")

    split_manifest = create_patient_grouped_mask_splits(
        mask_manifest,
        seed=37,
        minimum_patients=20,
    )
    split_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    split_manifest_path.write_text(json.dumps(split_manifest, indent=2), encoding="utf-8")
    assert split_manifest["split_unit"] == "PATIENT"
    assert set(split_manifest["splits"]) == {"train", "validation", "test"}
    assert not (
        set(split_manifest["splits"]["train"]) & set(split_manifest["splits"]["validation"])
    )
    assert not (
        set(split_manifest["splits"]["train"]) & set(split_manifest["splits"]["test"])
    )
    assert not (
        set(split_manifest["splits"]["validation"]) & set(split_manifest["splits"]["test"])
    )
    pytest.importorskip("torch")
    test_patient_groups.update(split_manifest["splits"]["test"])
    test_dicom_paths = {
        (data_root / item["relative_path"]).resolve()
        for item in images
        if item["patient_group_hmac_sha256"] in test_patient_groups
    }

    model_config = {
        "family": "UNET_2D_BASELINE",
        "pretrained_weights": None,
        "input_channels": 1,
        "base_channels": 4,
        "depth": 2,
        "patch_size": 128,
        "tile_policy": "NON_OVERLAPPING_SOURCE_GRID",
        "intensity_normalization": (
            "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
        ),
        "ignore_index": 255,
    }
    training_config = {
        "max_epochs": 1,
        "patience": 1,
        "batch_size": 4,
        "seed": 37,
        "learning_rate": 0.001,
        "weight_decay": 0.0001,
        "optimizer": "ADAMW",
        "scheduler": "NONE",
        "num_workers": 0,
        "tiles_per_image_per_epoch": 0,
        "loss": "CROSS_ENTROPY_PLUS_SOFT_DICE",
        "gradient_clip_norm": 5.0,
    }
    evaluation_config = {
        "checkpoint_selection": "MACRO_MEAN_PATIENT_DICE_FOREGROUND_CLASSES",
        "metrics": [
            "DICE_PER_CLASS",
            "IOU_PER_CLASS",
            "SENSITIVITY_PER_CLASS",
            "PATIENT_CLUSTER_BOOTSTRAP",
        ],
        "patient_cluster_bootstrap_draws": 100,
        "test_access_policy": "ONE_TIME_AFTER_CHECKPOINT_FREEZE",
    }
    protocol = {
        "schema_version": "1.0",
        "protocol_id": PROTOCOL_ID,
        "pathway_id": "roi-anatomy",
        "status": "FROZEN",
        "dataset_id": "local-expert-mask-cohort",
        "target_task_id": "roi-anatomy-segmentation",
        "target_id": "whole_breast",
        "target_family": "ANATOMICAL_MASKS",
        "class_map": {"BREAST": 1},
        "protocol_sha256": PROTOCOL_SHA256,
        "freeze_record_reference": "freeze.json",
        "freeze_record_sha256": hashlib.sha256(b"freeze-record").hexdigest(),
        "model": model_config,
        "training": training_config,
        "evaluation": evaluation_config,
    }
    protocol_path = (
        ROOT / "docs/research/pathways/roi-anatomy/WHOLE_BREAST_MASK_PROTOCOL.json"
    )
    protocol_file_sha256 = _sha256(protocol_path)
    freeze_payload = {
        "schema_version": "1.0",
        "protocol_id": PROTOCOL_ID,
        "protocol_sha256": PROTOCOL_SHA256,
        "status": "FROZEN",
    }
    freeze_sha256 = canonical_sha256(freeze_payload)
    protocol["freeze_record_sha256"] = freeze_sha256
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text(
        json.dumps({**freeze_payload, "record_sha256": freeze_sha256}),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        segmentation,
        "_validate_mask_protocol",
        lambda *args, **kwargs: (
            protocol,
            PROTOCOL_SHA256,
            protocol_file_sha256,
            freeze_path,
        ),
    )
    monkeypatch.setattr(
        segmentation,
        "_mask_git_provenance",
        lambda _: ("a" * 40, "b" * 40),
    )
    monkeypatch.setattr(
        segmentation,
        "validate_research_workspace",
        lambda *args, **kwargs: {"status": "PASS"},
    )

    read_files: list[Path] = []
    receipt_claimed = False
    original_read_dicom = segmentation.read_dicom
    original_claim = segmentation._create_sealed_test_receipt

    def track_read(path: Path):
        nonlocal receipt_claimed
        resolved = Path(path).resolve()
        if resolved in test_dicom_paths and not receipt_claimed:
            raise AssertionError("Test DICOM opened before sealed-test receipt claim.")
        read_files.append(resolved)
        return original_read_dicom(path)

    def track_claim(*args, **kwargs):
        nonlocal receipt_claimed
        assert not (set(read_files) & test_dicom_paths)
        path = original_claim(*args, **kwargs)
        receipt_claimed = True
        return path

    monkeypatch.setattr(segmentation, "read_dicom", track_read)
    monkeypatch.setattr(segmentation, "_create_sealed_test_receipt", track_claim)

    output_dir = tmp_path / "run-output"
    result = segmentation.train_mask_unet(
        data_root=data_root,
        mask_manifest_path=mask_manifest_path,
        split_manifest_path=split_manifest_path,
        dataset_record_path=record_path,
        protocol_path=protocol_path,
        output_dir=output_dir,
        repository_root=ROOT,
        device_name="cpu",
    )

    assert result["status"] == "MASK_SEGMENTATION_RESEARCH_BASELINE_COMPLETE"
    assert result["target_task_id"] == "roi-anatomy-segmentation"
    assert result["target_id"] == "whole_breast"
    assert result["best_epoch"] == 1
    assert result["test_patient_count"] == len(split_manifest["splits"]["test"])
    assert result["test_macro_mean_patient_dice"] is not None
    assert result["test_macro_mean_patient_iou"] is not None
    assert result["test_macro_mean_patient_sensitivity"] is not None
    assert receipt_claimed is True
    assert set(read_files) == { (data_root / item["relative_path"]).resolve() for item in images }
    run_manifest = json.loads((output_dir / "run_manifest.json").read_text(encoding="utf-8"))
    evaluation = json.loads((output_dir / "test_metrics.json").read_text(encoding="utf-8"))
    assert run_manifest["protocol_id"] == PROTOCOL_ID
    assert run_manifest["protocol_sha256"] == PROTOCOL_SHA256
    assert run_manifest["dataset_manifest_sha256"] == run_manifest["mask_manifest_sha256"]
    test_metrics_artifact = next(
        item for item in run_manifest["artifacts"]
        if item["path"] == "test_metrics.json"
    )
    assert test_metrics_artifact["sha256"] == segmentation._mask_sha256_file(
        output_dir / "test_metrics.json"
    )
    assert test_metrics_artifact["byte_size"] == (output_dir / "test_metrics.json").stat().st_size
    assert run_manifest["run_manifest_sha256"] == segmentation.canonical_sha256({
        key: value for key, value in run_manifest.items() if key != "run_manifest_sha256"
    })
    assert run_manifest["test_access_receipt_sha256"] == _sha256(
        data_root / run_manifest["test_receipt_path"]
    )
    assert evaluation["patient_cluster_bootstrap"]["unit"] == "PATIENT"
    assert "per_patient" not in evaluation["aggregate"]
    reader_agreement = evaluation["reader_agreement"]
    assert reader_agreement["status"] == "ESTIMATED_DESCRIPTIVE_AGREEMENT"
    assert reader_agreement["annotated_image_count"] == len(split_manifest["splits"]["test"])
    assert reader_agreement["pairwise"]["reader_pair_count"] == len(split_manifest["splits"]["test"])
    assert reader_agreement["adjudicated_vs_reader"]["reader_comparison_count"] == (
        2 * len(split_manifest["splits"]["test"])
    )
    assert run_manifest["reader_agreement"]["training"]["annotated_image_count"] > 0
    assert run_manifest["reader_agreement"]["validation"]["annotated_image_count"] > 0
    assert run_manifest["reader_agreement"]["test"]["status"] == "ESTIMATED_DESCRIPTIVE_AGREEMENT"
    assert "reader_pair_indices" not in json.dumps(reader_agreement)
