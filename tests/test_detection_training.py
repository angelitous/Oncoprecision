from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path

import numpy as np
import pytest

from oncoprecision.datasets.spatial import canonical_sha256
from oncoprecision.training.detection import (
    DetectionTrainingError,
    _cluster_bootstrap,
    _create_sealed_test_receipt,
    _detection_calibration_metrics,
    _evaluate_operating_points,
    _model_label_offset,
    _select_validation_thresholds,
    _validate_protocol,
    _build_model,
    train_spatial_detector,
)


def _frozen_protocol(tmp_path: Path, *, status: str = "FROZEN") -> Path:
    repository = tmp_path / "repo"
    freeze_dir = repository / "docs" / "freezes"
    freeze_dir.mkdir(parents=True)
    protocol_path = repository / "docs" / "detection-protocol.json"
    protocol_path.parent.mkdir(parents=True, exist_ok=True)
    protocol = {
        "schema_version": "1.0",
        "protocol_id": "synthetic-detection-protocol-v1",
        "pathway_id": "full-field-detection",
        "version": "1.0.0",
        "status": status,
        "dataset_id": "synthetic-detection-v1",
        "patient_grouping_key": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "ONE_TIME_AFTER_CHECKPOINT_FREEZE",
        "freeze_record_reference": "docs/freezes/detection-freeze.json",
        "freeze_record_sha256": None,
        "model": {
            "family": "FASTER_RCNN_MOBILENET_V3_LARGE_FPN",
            "pretrained_weights": None,
            "min_size": 512,
            "max_size": 1024,
            "max_detections_per_image": 100,
            "box_score_thresh": 0.001,
            "box_nms_thresh": 0.5,
            "rpn_nms_thresh": 0.7,
            "input_channels": 3,
            "input_representation": "MONOCHROME_NORMALIZED_TO_RGB_CHANNELS",
            "intensity_normalization": "MODALITY_PER_IMAGE_PERCENTILE_0_5_99_5_PIXEL_PADDING_EXCLUDED_MONOCHROME1_INVERTED",
            "roi_policy": "FULL_FIELD_NO_ROI_SUPPRESSION",
        },
        "training": {
            "max_epochs": 3,
            "patience": 2,
            "batch_size": 1,
            "seed": 17,
            "learning_rate": 0.005,
            "weight_decay": 0.0005,
            "momentum": 0.9,
            "gradient_clip_norm": 10.0,
            "optimizer": "SGD",
            "scheduler": "NONE",
            "num_workers": 0,
        },
        "evaluation": {
            "score_thresholds": [0.05, 0.1, 0.25, 0.5, 0.75],
            "iou_thresholds": [0.1, 0.25, 0.5],
            "primary_iou_threshold": 0.1,
            "fp_per_image_targets": [0.5, 1.0, 2.0],
            "patient_cluster_bootstrap_draws": 100,
        },
        "protocol_sha256": None,
    }
    protocol_hash_payload = {
        key: value
        for key, value in protocol.items()
        if key not in {"protocol_sha256", "freeze_record_sha256"}
    }
    protocol_hash = canonical_sha256(protocol_hash_payload)
    freeze_record = {
        "schema_version": "1.0",
        "protocol_id": protocol["protocol_id"],
        "protocol_version": protocol["version"],
        "protocol_sha256": protocol_hash,
        "status": "FROZEN",
        "source_commit": "a" * 40,
        "freeze_rationale": "Synthetic unit-test protocol fixture.",
        "approver_role": "synthetic test reviewer",
        "preregistration_reference": None,
        "frozen_utc": "2026-12-14T00:00:00+00:00",
        "signature_status": "UNSIGNED",
    }
    freeze_record["record_sha256"] = canonical_sha256(freeze_record)
    freeze_path = repository / protocol["freeze_record_reference"]
    freeze_path.write_text(
        json.dumps(freeze_record, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    protocol["protocol_sha256"] = protocol_hash
    protocol["freeze_record_sha256"] = freeze_record["record_sha256"]
    protocol_path.write_text(json.dumps(protocol, sort_keys=True, indent=2), encoding="utf-8")
    return protocol_path


def _validation_fixture():
    entries = [
        {
            "patient_group_hmac_sha256": "a" * 64,
            "boxes": [{
                "bbox_xyxy": [0, 0, 10, 10],
                "category_id": 1,
            }],
        },
        {
            "patient_group_hmac_sha256": "b" * 64,
            "boxes": [],
        },
    ]
    predictions = [
        {
            "patient_group_hmac_sha256": "a" * 64,
            "boxes": [[0, 0, 10, 10], [20, 20, 30, 30]],
            "labels": [1, 1],
            "scores": [0.9, 0.4],
        },
        {
            "patient_group_hmac_sha256": "b" * 64,
            "boxes": [[50, 50, 60, 60]],
            "labels": [1],
            "scores": [0.4],
        },
    ]
    return entries, predictions


def test_detection_protocol_requires_frozen_status_and_hash_linked_freeze_record(tmp_path):
    frozen = _frozen_protocol(tmp_path)
    protocol, protocol_sha256, freeze_path = _validate_protocol(
        frozen,
        "synthetic-detection-v1",
        frozen.parents[1],
    )
    assert protocol["status"] == "FROZEN"
    assert len(protocol_sha256) == 64
    assert freeze_path.is_file()

    freeze_path.write_text("{}", encoding="utf-8")
    with pytest.raises(DetectionTrainingError, match="DETECTION_PROTOCOL_FREEZE_RECORD_HASH_MISMATCH"):
        _validate_protocol(frozen, "synthetic-detection-v1", frozen.parents[1])


def test_detection_protocol_rejects_draft_even_when_hash_link_is_valid(tmp_path):
    draft = _frozen_protocol(tmp_path, status="DRAFT")
    with pytest.raises(DetectionTrainingError, match="DETECTION_PROTOCOL_NOT_FROZEN_OR_SCOPE_MISMATCH"):
        _validate_protocol(draft, "synthetic-detection-v1", draft.parents[1])


def test_detection_protocol_rejects_another_dataset_id(tmp_path):
    protocol_path = _frozen_protocol(tmp_path)
    with pytest.raises(DetectionTrainingError, match="DETECTION_PROTOCOL_NOT_FROZEN_OR_SCOPE_MISMATCH"):
        _validate_protocol(protocol_path, "vindr-mammo", protocol_path.parents[1])


def test_validation_thresholds_are_selected_only_from_prespecified_froc_points():
    entries, predictions = _validation_fixture()
    thresholds, score, summary = _select_validation_thresholds(
        entries,
        predictions,
        label_map={"Mass": 1},
        score_thresholds=[0.1, 0.5, 0.9],
        iou_threshold=0.5,
        fp_targets=[0.5, 1.0],
    )
    assert thresholds["Mass"]["0.5"] == 0.9
    assert thresholds["Mass"]["1.0"] == 0.9
    assert score == 1.0
    assert summary["Mass"]["0.5"]["sensitivity"] == 1.0
    operating_points = _evaluate_operating_points(
        entries,
        predictions,
        label_map={"Mass": 1},
        selected_thresholds=thresholds,
        iou_threshold=0.5,
        fp_targets=[0.5, 1.0],
    )
    assert operating_points["Mass"]["0.5"]["image_level_sensitivity"] == 1.0
    assert operating_points["Mass"]["0.5"]["patient_level_sensitivity"] == 1.0
    assert operating_points["Mass"]["0.5"]["positive_image_count"] == 1
    assert operating_points["Mass"]["0.5"]["positive_patient_count"] == 1


def test_detection_patient_cluster_bootstrap_resamples_patients_not_images():
    entries = []
    predictions = []
    for patient_index in range(5):
        positive = patient_index % 2 == 0
        entries.append({
            "patient_group_hmac_sha256": hashlib.sha256(
                f"patient-{patient_index}".encode()
            ).hexdigest(),
            "boxes": (
                [{"bbox_xyxy": [0, 0, 10, 10], "category_id": 1}]
                if positive else []
            ),
        })
        predictions.append({
            "patient_group_hmac_sha256": entries[-1]["patient_group_hmac_sha256"],
            "boxes": [[0, 0, 10, 10]] if positive else [],
            "labels": [1] if positive else [],
            "scores": [0.95] if positive else [],
        })
    result = _cluster_bootstrap(
        entries,
        predictions,
        label_map={"Mass": 1},
        selected_thresholds={"Mass": {"1.0": 0.5}},
        iou_threshold=0.5,
        fp_targets=[1.0],
        draws=100,
        seed=123,
    )
    stats = result["Mass"]["1.0"]
    assert stats["patient_count"] == 5
    assert stats["patient_cluster_bootstrap_draws"] == 100
    assert stats["sensitivity_ci_95"] == [1.0, 1.0]
    assert stats["false_positives_per_image_ci_95"] == [0.0, 0.0]


def test_sealed_test_receipt_is_atomic_and_one_time(tmp_path):
    receipt = tmp_path / "analysis-control" / "sealed-test-access.json"
    payload = {"dataset_id": "synthetic-detection-v1", "protocol_sha256": "a" * 64}
    digest = _create_sealed_test_receipt(receipt, payload)
    assert len(digest) == 64
    assert json.loads(receipt.read_text(encoding="utf-8")) == payload
    with pytest.raises(DetectionTrainingError, match="SEALED_TEST_ALREADY_ACCESSED"):
        _create_sealed_test_receipt(receipt, payload)





def test_detector_factory_supports_two_stage_and_one_stage_architectures_without_pretrained_weights():
    from types import SimpleNamespace

    factories = {}

    def factory(name):
        def build(**kwargs):
            factories[name] = kwargs
            return {"family": name, "kwargs": kwargs}
        return build

    detection = SimpleNamespace(
        fasterrcnn_mobilenet_v3_large_fpn=factory("mobile_faster_rcnn"),
        fasterrcnn_resnet50_fpn_v2=factory("resnet_faster_rcnn"),
        retinanet_resnet50_fpn_v2=factory("retinanet"),
    )
    torchvision = SimpleNamespace(models=SimpleNamespace(detection=detection))
    base = {
        "pretrained_weights": None,
        "min_size": 512,
        "max_size": 1024,
        "max_detections_per_image": 100,
        "box_score_thresh": 0.01,
        "box_nms_thresh": 0.5,
        "rpn_nms_thresh": 0.7,
    }
    for family, name, classes, offset in (
        ("FASTER_RCNN_MOBILENET_V3_LARGE_FPN", "mobile_faster_rcnn", 3, 0),
        ("FASTER_RCNN_RESNET50_FPN_V2", "resnet_faster_rcnn", 3, 0),
        ("RETINANET_RESNET50_FPN_V2", "retinanet", 2, 1),
    ):
        protocol = {"model": {**base, "family": family}}
        built = _build_model(torchvision, num_classes=classes, protocol=protocol)
        assert built["family"] == name
        assert factories[name]["weights"] is None
        assert factories[name]["weights_backbone"] is None
        assert factories[name]["num_classes"] == classes
        assert _model_label_offset(protocol["model"]) == offset


def test_detection_confidence_calibration_matches_reader_boxes_not_pathology():
    entries = [
        {
            "patient_group_hmac_sha256": "a" * 64,
            "boxes": [{"bbox_xyxy": [0, 0, 10, 10], "category_id": 1}],
        },
        {
            "patient_group_hmac_sha256": "b" * 64,
            "boxes": [],
        },
    ]
    predictions = [
        {
            "boxes": [[0, 0, 10, 10], [20, 20, 30, 30]],
            "labels": [1, 1],
            "scores": [0.9, 0.2],
        },
        {
            "boxes": [[40, 40, 50, 50]],
            "labels": [1],
            "scores": [0.1],
        },
    ]
    report = _detection_calibration_metrics(
        entries,
        predictions,
        label_map={"Mass": 1},
        iou_threshold=0.5,
        fit_temperature=False,
    )
    mass = report["Mass"]
    assert mass["detection_count"] == 3
    assert mass["matched_detection_count"] == 1
    assert mass["unmatched_detection_count"] == 2
    assert mass["brier_score_raw"] == pytest.approx(0.02)
    assert mass["expected_calibration_error_raw"] == pytest.approx(0.4 / 3)
    assert mass["temperature"] == 1.0
    assert "not a malignancy probability" in mass["interpretation"]


def test_retinanet_uses_zero_based_internal_labels():
    assert _model_label_offset({"family": "RETINANET_RESNET50_FPN_V2"}) == 1
    assert _model_label_offset({"family": "FASTER_RCNN_MOBILENET_V3_LARGE_FPN"}) == 0

def test_torchvision_detector_factory_and_forward_with_optional_dependencies(tmp_path):
    torch = pytest.importorskip("torch")
    torchvision = pytest.importorskip("torchvision")
    protocol_path = _frozen_protocol(tmp_path)
    protocol, _, _ = _validate_protocol(
        protocol_path,
        "synthetic-detection-v1",
        protocol_path.parents[1],
    )
    protocol["model"]["min_size"] = 256
    protocol["model"]["max_size"] = 256
    model = _build_model(
        torchvision,
        num_classes=2,
        protocol=protocol,
    )
    image = torch.rand((3, 256, 256), dtype=torch.float32)

    model.eval()
    with torch.no_grad():
        predictions = model([image])
    assert len(predictions) == 1
    assert predictions[0]["boxes"].ndim == 2
    assert predictions[0]["boxes"].shape[1] == 4
    assert predictions[0]["scores"].ndim == 1
    assert predictions[0]["labels"].ndim == 1

    model.train()
    losses = model(
        [image],
        [{
            "boxes": torch.tensor([[32.0, 32.0, 128.0, 128.0]], dtype=torch.float32),
            "labels": torch.tensor([1], dtype=torch.int64),
        }],
    )
    assert losses
    total_loss = sum(losses.values())
    assert torch.isfinite(total_loss).item()



def test_detector_modality_preprocessing_excludes_padding_and_uses_robust_percentiles(monkeypatch):
    from types import SimpleNamespace

    from oncoprecision.training import detection

    stored = np.array(
        [[-100, 0, 10], [20, 30, 40]],
        dtype=np.int16,
    )
    modality = stored.astype(np.float32) * 2.0 + 10.0
    valid = stored != -100
    image = SimpleNamespace(
        pixels=stored,
        metadata=SimpleNamespace(
            pixel_padding_value=-100,
            pixel_padding_range_limit=-100,
            photometric_interpretation="MONOCHROME2",
        ),
    )
    monkeypatch.setattr(
        detection,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=modality),
    )

    normalized = detection._normalise_dicom_array(image)
    low, high = np.percentile(modality[valid], [0.5, 99.5])
    expected = np.zeros_like(modality, dtype=np.float32)
    expected[valid] = np.clip((modality[valid] - low) / (high - low), 0.0, 1.0)

    assert normalized.dtype == np.float32
    assert normalized.flags.c_contiguous
    assert normalized[0, 0] == 0.0
    assert np.allclose(normalized, expected)
    assert np.isclose(normalized[1, 2], 1.0)


def test_detector_modality_preprocessing_inverts_monochrome1_but_not_padding(monkeypatch):
    from types import SimpleNamespace

    from oncoprecision.training import detection

    stored = np.array([[-1, 0, 10], [20, 30, 40]], dtype=np.int16)
    modality = stored.astype(np.float32)
    valid = stored != -1
    image = SimpleNamespace(
        pixels=stored,
        metadata=SimpleNamespace(
            pixel_padding_value=-1,
            pixel_padding_range_limit=None,
            photometric_interpretation="MONOCHROME1",
        ),
    )
    monkeypatch.setattr(
        detection,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=modality),
    )

    normalized = detection._normalise_dicom_array(image)
    low, high = np.percentile(modality[valid], [0.5, 99.5])
    expected = np.zeros_like(modality, dtype=np.float32)
    expected[valid] = 1.0 - np.clip(
        (modality[valid] - low) / (high - low),
        0.0,
        1.0,
    )

    assert normalized[0, 0] == 0.0
    assert np.allclose(normalized, expected)
    assert normalized[1, 2] == 0.0


def test_detector_modality_preprocessing_rejects_empty_or_invalid_pixel_domains(monkeypatch):
    from types import SimpleNamespace

    from oncoprecision.training import detection

    all_padding = SimpleNamespace(
        pixels=np.full((4, 4), -1, dtype=np.int16),
        metadata=SimpleNamespace(
            pixel_padding_value=-1,
            pixel_padding_range_limit=None,
            photometric_interpretation="MONOCHROME2",
        ),
    )
    with pytest.raises(DetectionTrainingError, match="DETECTION_IMAGE_HAS_NO_VALID_PIXELS"):
        detection._normalise_dicom_array(all_padding)

    source = SimpleNamespace(
        pixels=np.array([[0, 1], [2, 3]], dtype=np.int16),
        metadata=SimpleNamespace(
            pixel_padding_value=None,
            pixel_padding_range_limit=None,
            photometric_interpretation="PALETTE COLOR",
        ),
    )
    monkeypatch.setattr(
        detection,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=np.array([[0, 1], [2, 3]], dtype=np.float32)),
    )
    with pytest.raises(
        DetectionTrainingError,
        match="DETECTION_PHOTOMETRIC_INTERPRETATION_UNSUPPORTED",
    ):
        detection._normalise_dicom_array(source)

    source.metadata.photometric_interpretation = "MONOCHROME2"
    monkeypatch.setattr(
        detection,
        "derive_modality_representation",
        lambda _: SimpleNamespace(pixels=np.full((2, 2), 2.0, dtype=np.float32)),
    )
    with pytest.raises(
        DetectionTrainingError,
        match="DETECTION_IMAGE_INTENSITY_RANGE_INVALID",
    ):
        detection._normalise_dicom_array(source)


def test_detector_trainer_exposes_validation_only_and_pretest_checkpoint_gate():
    signature = inspect.signature(train_spatial_detector)
    assert signature.parameters["evaluate_sealed_test"].default is True
    assert signature.parameters["expected_checkpoint_sha256"].default is None

    source = inspect.getsource(train_spatial_detector)
    candidate_return = source.index("if not evaluate_sealed_test:")
    receipt_payload = source.index("receipt_payload = {", candidate_return)
    checkpoint_gate = source.index(
        "expected_checkpoint_sha256 != checkpoint_sha256"
    )
    assert checkpoint_gate < candidate_return < receipt_payload
