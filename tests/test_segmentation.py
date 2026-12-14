from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from oncoprecision.training.segmentation import (
    IGNORE_INDEX,
    SegmentationTrainingError,
    confusion_matrix_from_masks,
    extract_image_tile,
    extract_mask_tile,
    metrics_from_confusion_matrix,
    patient_cluster_bootstrap,
    source_grid_tile_coordinates,
    validate_unet_configuration,
)


def _model_config() -> dict[str, object]:
    return {
        "family": "UNET_2D_BASELINE",
        "pretrained_weights": None,
        "input_channels": 1,
        "base_channels": 16,
        "depth": 4,
        "patch_size": 512,
        "tile_policy": "NON_OVERLAPPING_SOURCE_GRID",
        "intensity_normalization": (
            "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED"
        ),
        "ignore_index": 255,
    }


def _training_config() -> dict[str, object]:
    return {
        "max_epochs": 20,
        "patience": 5,
        "batch_size": 4,
        "seed": 17,
        "learning_rate": 0.001,
        "weight_decay": 0.0001,
        "optimizer": "ADAMW",
        "scheduler": "NONE",
        "num_workers": 0,
        "tiles_per_image_per_epoch": 0,
        "loss": "CROSS_ENTROPY_PLUS_SOFT_DICE",
        "gradient_clip_norm": 5.0,
    }


def test_unet_configuration_matches_protocol_and_rejects_patch_divisibility_error():
    assert validate_unet_configuration(_model_config(), _training_config()) == []
    model = _model_config()
    model["patch_size"] = 510
    assert "UNET_PATCH_SIZE_NOT_DIVISIBLE_BY_ENCODER_DEPTH" in validate_unet_configuration(
        model,
        _training_config(),
    )


def test_source_grid_tiles_are_deterministic_non_overlapping_and_cover_every_pixel():
    coordinates = source_grid_tile_coordinates(7, 10, 4)
    assert coordinates == (
        (0, 0, 4, 4),
        (0, 4, 4, 4),
        (0, 8, 4, 2),
        (4, 0, 3, 4),
        (4, 4, 3, 4),
        (4, 8, 3, 2),
    )
    coverage = np.zeros((7, 10), dtype=np.uint8)
    for top, left, valid_height, valid_width in coordinates:
        coverage[top:top + valid_height, left:left + valid_width] += 1
    assert np.all(coverage == 1)


def test_tile_padding_uses_zero_for_image_and_ignore_index_for_mask():
    image = np.arange(15, dtype=np.float32).reshape(3, 5)
    mask = np.ones((3, 5), dtype=np.uint8)
    image_tile = extract_image_tile(image, top=0, left=4, tile_size=4)
    mask_tile = extract_mask_tile(mask, top=0, left=4, tile_size=4)
    assert image_tile.shape == (4, 4)
    assert image_tile[0, 0] == image[0, 4]
    assert np.all(image_tile[:, 1:] == 0)
    assert mask_tile.shape == (4, 4)
    assert mask_tile[0, 0] == 1
    assert np.all(mask_tile[:, 1:] == IGNORE_INDEX)
    assert np.all(mask_tile[3:, 0] == IGNORE_INDEX)


def test_confusion_matrix_ignores_padding_and_computes_per_class_metrics():
    target = np.array([[0, 1, 1], [0, 2, IGNORE_INDEX]], dtype=np.uint8)
    prediction = np.array([[0, 1, 0], [0, 2, 1]], dtype=np.uint8)
    matrix = confusion_matrix_from_masks(target, prediction, num_classes=3)
    assert matrix.tolist() == [
        [2, 0, 0],
        [1, 1, 0],
        [0, 0, 1],
    ]
    metrics = metrics_from_confusion_matrix(matrix)
    assert metrics["class_metrics"]["1"]["dice"] == pytest.approx(2 / 3)
    assert metrics["class_metrics"]["2"]["dice"] == pytest.approx(1.0)
    assert metrics["valid_pixel_count"] == 5
    assert metrics["macro_foreground_dice"] == pytest.approx(5 / 6)


def test_patient_cluster_bootstrap_is_deterministic_and_patient_unit():
    patients = {
        "patient-a": np.array([[30, 2], [3, 20]], dtype=np.int64),
        "patient-b": np.array([[15, 1], [7, 10]], dtype=np.int64),
        "patient-c": np.array([[20, 4], [2, 12]], dtype=np.int64),
    }
    first = patient_cluster_bootstrap(patients, num_classes=2, draws=200, seed=23)
    second = patient_cluster_bootstrap(patients, num_classes=2, draws=200, seed=23)
    assert first == second
    assert first["unit"] == "PATIENT"
    assert first["patient_count"] == 3
    assert first["draws"] == 200
    assert first["macro_mean_patient_dice_ci_95"] is not None


def test_patient_cluster_bootstrap_rejects_pixel_or_image_level_matrix_shape():
    with pytest.raises(ValueError, match="Patient confusion matrix dimensions"):
        patient_cluster_bootstrap(
            {"patient-a": np.zeros((3, 2), dtype=np.int64)},
            num_classes=2,
            draws=100,
        )


def test_unet_model_forward_and_loss_when_optional_torch_is_installed():
    torch = pytest.importorskip("torch")
    from oncoprecision.training.segmentation import build_unet_model

    config = _model_config()
    config["base_channels"] = 8
    config["depth"] = 2
    config["patch_size"] = 128
    model = build_unet_model(torch, num_classes=3, model_config=config)
    images = torch.rand((2, 1, 128, 128), dtype=torch.float32)
    masks = torch.randint(0, 3, (2, 128, 128), dtype=torch.int64)
    masks[:, :8, :8] = IGNORE_INDEX
    logits = model(images)
    assert logits.shape == (2, 3, 128, 128)
    loss = torch.nn.functional.cross_entropy(logits, masks, ignore_index=IGNORE_INDEX)
    assert torch.isfinite(loss).item()



def test_mask_dicom_normalization_excludes_padding_and_returns_valid_pixel_mask(monkeypatch):
    from types import SimpleNamespace

    from oncoprecision.dicom.reader import AcquisitionSupport
    from oncoprecision.training import segmentation

    stored = np.array(
        [[-100, 0, 10], [20, 30, 40]],
        dtype=np.int16,
    )
    modality = stored.astype(np.float32) * 2.0 + 10.0
    valid = stored != -100
    fake_file_bytes = b"synthetic dicom bytes"
    file_sha = hashlib.sha256(fake_file_bytes).hexdigest()
    pixel_sha = hashlib.sha256(stored.tobytes(order="C")).hexdigest()
    image = SimpleNamespace(
        acquisition_support=AcquisitionSupport.MAMMOGRAPHY_2D,
        source_file_sha256=file_sha,
        width=3,
        height=2,
        pixels=stored,
        metadata=SimpleNamespace(
            pixel_padding_value=-100,
            pixel_padding_range_limit=-100,
            view_position="CC",
            laterality="R",
            photometric_interpretation="MONOCHROME2",
        ),
    )
    monkeypatch.setattr(segmentation, "read_dicom", lambda _: image)
    monkeypatch.setattr(
        segmentation,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=modality),
    )
    normalized, valid_pixels = segmentation._normalise_dicom_file(
        Path("synthetic.dcm"),
        {
            "image_sha256": file_sha,
            "pixel_sha256": pixel_sha,
            "width": 3,
            "height": 2,
            "view_position": "CC",
            "laterality": "R",
        },
    )
    low, high = np.percentile(modality[valid], [0.5, 99.5])
    expected = np.zeros_like(modality, dtype=np.float32)
    expected[valid] = np.clip((modality[valid] - low) / (high - low), 0.0, 1.0)
    assert np.array_equal(valid_pixels, valid)
    assert normalized[0, 0] == 0.0
    assert np.allclose(normalized, expected)


def test_mask_dicom_normalization_inverts_monochrome1_only_for_valid_pixels(monkeypatch):
    from types import SimpleNamespace

    from oncoprecision.dicom.reader import AcquisitionSupport
    from oncoprecision.training import segmentation

    stored = np.array([[-1, 0, 10], [20, 30, 40]], dtype=np.int16)
    modality = stored.astype(np.float32)
    valid = stored != -1
    raw = b"synthetic mono1 file"
    image_sha = hashlib.sha256(raw).hexdigest()
    pixel_sha = hashlib.sha256(stored.tobytes(order="C")).hexdigest()
    image = SimpleNamespace(
        acquisition_support=AcquisitionSupport.MAMMOGRAPHY_2D,
        source_file_sha256=image_sha,
        width=3,
        height=2,
        pixels=stored,
        metadata=SimpleNamespace(
            pixel_padding_value=-1,
            pixel_padding_range_limit=None,
            view_position="MLO",
            laterality="L",
            photometric_interpretation="MONOCHROME1",
        ),
    )
    monkeypatch.setattr(segmentation, "read_dicom", lambda _: image)
    monkeypatch.setattr(
        segmentation,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=modality),
    )
    normalized, valid_pixels = segmentation._normalise_dicom_file(
        Path("synthetic-mono1.dcm"),
        {
            "image_sha256": image_sha,
            "pixel_sha256": pixel_sha,
            "width": 3,
            "height": 2,
            "view_position": "MLO",
            "laterality": "L",
        },
    )
    low, high = np.percentile(modality[valid], [0.5, 99.5])
    expected = np.zeros_like(modality, dtype=np.float32)
    expected[valid] = 1.0 - np.clip((modality[valid] - low) / (high - low), 0.0, 1.0)
    assert np.array_equal(valid_pixels, valid)
    assert normalized[0, 0] == 0.0
    assert np.allclose(normalized, expected)



def test_all_padding_mask_batch_produces_differentiable_zero_loss_when_torch_is_available():
    torch = pytest.importorskip("torch")
    from oncoprecision.training.segmentation import _torch_loss

    logits = torch.randn((1, 3, 16, 16), requires_grad=True)
    targets = torch.full((1, 16, 16), IGNORE_INDEX, dtype=torch.long)
    loss = _torch_loss(torch, logits, targets, num_classes=3)
    assert torch.isfinite(loss).item()
    assert loss.item() == 0.0
    loss.backward()
    assert logits.grad is not None
    assert torch.isfinite(logits.grad).all().item()


def test_segmentation_metrics_do_not_persist_patient_hmac_keys():
    from oncoprecision.training.segmentation import _patient_metrics

    metrics = _patient_metrics({
        "a" * 64: np.array([[10, 0], [0, 10]], dtype=np.int64),
        "b" * 64: np.array([[10, 0], [5, 5]], dtype=np.int64),
    })
    assert "per_patient" not in metrics
    assert metrics["patient_count"] == 2
    assert metrics["macro_mean_patient_dice"] is not None


def test_patient_cluster_bootstrap_reports_equal_patient_estimand():
    from oncoprecision.training.segmentation import patient_cluster_bootstrap

    result = patient_cluster_bootstrap(
        {
            "patient-a": np.array([[10, 0], [0, 10]], dtype=np.int64),
            "patient-b": np.array([[1000, 0], [1000, 0]], dtype=np.int64),
        },
        num_classes=2,
        draws=500,
        seed=31,
    )
    assert result["unit"] == "PATIENT"
    assert result["estimand"] == "MEAN_PATIENT_METRICS"
    assert result["macro_mean_patient_ci_95"]["dice"] is not None
    assert result["macro_mean_patient_ci_95"]["iou"] is not None
    assert result["macro_mean_patient_ci_95"]["sensitivity"] is not None
    assert result["mean_patient_class_metrics_ci_95"]["1"]["dice"] is not None
    assert "per_patient" not in result



def test_soft_dice_skips_absent_foreground_classes_when_torch_is_available():
    torch = pytest.importorskip("torch")
    from oncoprecision.training.segmentation import _torch_loss

    logits = torch.randn((2, 4, 32, 32), requires_grad=True)
    targets = torch.zeros((2, 32, 32), dtype=torch.long)
    loss = _torch_loss(torch, logits, targets, num_classes=4)
    assert torch.isfinite(loss).item()
    loss.backward()
    assert logits.grad is not None
    assert torch.isfinite(logits.grad).all().item()



def test_unet_runner_rejects_draft_protocol_before_any_torch_or_data_access():
    from oncoprecision.training.segmentation import (
        SegmentationTrainingError,
        _validate_mask_protocol,
    )

    repository_root = Path(__file__).resolve().parents[1]
    protocol_path = (
        repository_root
        / "docs"
        / "research"
        / "pathways"
        / "roi-anatomy"
        / "WHOLE_BREAST_MASK_PROTOCOL.json"
    )
    manifest = {
        "target_task_id": "roi-anatomy-segmentation",
        "dataset_id": "local-expert-mask-cohort",
        "targets": [
            {"target_id": "whole_breast"},
            {"target_id": "pectoral_muscle"},
        ],
    }
    with pytest.raises(
        SegmentationTrainingError,
        match="SEGMENTATION_PROTOCOL_SCOPE_OR_HASH_MISMATCH",
    ):
        _validate_mask_protocol(
            protocol_path,
            repository_root=repository_root,
            mask_manifest=manifest,
        )



def test_validation_selection_metric_gives_equal_weight_to_each_patient_foreground_dice():
    from oncoprecision.training.segmentation import _patient_metrics

    summaries = _patient_metrics({
        "patient-small": np.array([[100, 0], [0, 100]], dtype=np.int64),
        "patient-large": np.array([[10_000, 0], [10_000, 0]], dtype=np.int64),
    })
    assert summaries["estimand"] == "MEAN_PATIENT_METRICS"
    assert summaries["patient_count"] == 2
    assert summaries["macro_mean_patient_dice"] == pytest.approx(0.5)
    assert "patient-small" not in json.dumps(summaries)
    assert "patient-large" not in json.dumps(summaries)



def test_frozen_mask_protocol_class_map_must_match_manifest_exactly():
    from oncoprecision.training.segmentation import (
        SegmentationTrainingError,
        _validate_mask_class_map,
    )

    protocol = {"class_map": {"ADIPOSE": 1, "FIBROGLANDULAR": 2}}
    matching_target = {"class_map": {"ADIPOSE": 1, "FIBROGLANDULAR": 2}}
    mismatched_target = {"class_map": {"BREAST": 1, "PECTORAL": 2}}
    _validate_mask_class_map(protocol, matching_target)
    with pytest.raises(
        SegmentationTrainingError,
        match="MASK_PROTOCOL_CLASS_MAP_MISMATCH",
    ):
        _validate_mask_class_map(protocol, mismatched_target)


def test_mask_protocol_must_be_loaded_from_its_canonical_path(tmp_path):
    from oncoprecision.training.segmentation import (
        SegmentationTrainingError,
        _validate_mask_protocol,
    )

    root = Path(__file__).resolve().parents[1]
    canonical = (
        root
        / "docs"
        / "research"
        / "pathways"
        / "roi-anatomy"
        / "WHOLE_BREAST_MASK_PROTOCOL.json"
    )
    copied = tmp_path / "copied-protocol.json"
    copied.write_bytes(canonical.read_bytes())
    with pytest.raises(
        SegmentationTrainingError,
        match="MASK_PROTOCOL_PATH_NOT_CANONICAL",
    ):
        _validate_mask_protocol(
            copied,
            repository_root=root,
            mask_manifest={
                "target_task_id": "roi-anatomy-segmentation",
                "target_family": "ANATOMICAL_MASKS",
                "dataset_id": "local-expert-mask-cohort",
                "targets": [{"target_id": "whole_breast"}],
            },
        )



def test_production_soft_dice_does_not_average_absent_classes_when_torch_is_available():
    torch = pytest.importorskip("torch")
    from oncoprecision.training.segmentation import _mask_soft_dice_loss

    logits = torch.randn((2, 4, 32, 32), requires_grad=True)
    targets = torch.zeros((2, 32, 32), dtype=torch.long)
    loss = _mask_soft_dice_loss(torch, logits, targets)
    assert torch.isfinite(loss).item()
    loss.backward()
    assert logits.grad is not None
    assert torch.isfinite(logits.grad).all().item()



@pytest.mark.parametrize(
    "dicom_view,dicom_laterality,expected_view,expected_laterality,error_code",
    [
        ("CC", "R", "MLO", "R", "MASK_DICOM_VIEW_POSITION_MISMATCH"),
        ("MLO", "L", "MLO", "R", "MASK_DICOM_LATERALITY_MISMATCH"),
    ],
)
def test_mask_dicom_view_and_laterality_must_match_manifest(
    monkeypatch,
    dicom_view,
    dicom_laterality,
    expected_view,
    expected_laterality,
    error_code,
):
    from types import SimpleNamespace

    from oncoprecision.dicom.reader import AcquisitionSupport
    from oncoprecision.training import segmentation

    image = SimpleNamespace(
        acquisition_support=AcquisitionSupport.MAMMOGRAPHY_2D,
        source_file_sha256="a" * 64,
        pixels=np.ones((2, 3), dtype=np.int16),
        metadata=SimpleNamespace(
            view_position=dicom_view,
            laterality=dicom_laterality,
        ),
    )
    monkeypatch.setattr(segmentation, "read_dicom", lambda _: image)
    with pytest.raises(SegmentationTrainingError, match=error_code):
        segmentation._normalise_dicom_file(
            Path("synthetic.dcm"),
            {
                "image_sha256": "a" * 64,
                "pixel_sha256": hashlib.sha256(
                    np.ones((2, 3), dtype=np.int16).tobytes(order="C")
                ).hexdigest(),
                "width": 3,
                "height": 2,
                "view_position": expected_view,
                "laterality": expected_laterality,
            },
        )



def test_reader_agreement_aggregates_with_equal_image_weight_not_pair_weight():
    from oncoprecision.training.segmentation import _aggregate_mask_reader_agreement

    many_pairs = [
        {
            "exact_pixel_agreement": 0.8,
            "class_metrics": {"BREAST": {"dice": 0.8, "iou": 2 / 3}},
        }
        for _ in range(10)
    ]
    one_pair = [{
        "exact_pixel_agreement": 1.0,
        "class_metrics": {"BREAST": {"dice": 1.0, "iou": 1.0}},
    }]
    report = _aggregate_mask_reader_agreement([
        {
            "pairwise": {"pairs": many_pairs},
            "adjudicated": {"reader_comparisons": many_pairs},
        },
        {
            "pairwise": {"pairs": one_pair},
            "adjudicated": {"reader_comparisons": one_pair},
        },
    ])

    pairwise = report["pairwise"]
    assert pairwise["reader_pair_count"] == 11
    assert pairwise["image_count_with_defined_exact_agreement"] == 2
    assert pairwise["mean_exact_pixel_agreement_equal_image_weight"] == pytest.approx(0.9)
    assert pairwise["mean_class_metrics_equal_image_weight"]["BREAST"]["dice"] == pytest.approx(0.9)
    assert pairwise["record_count_by_class_metric"]["BREAST"]["dice"] == 11
    assert "reader_pair_indices" not in json.dumps(report)
