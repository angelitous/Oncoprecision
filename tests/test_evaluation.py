import numpy as np
from oncoprecision.evaluation.classification import binary_classification_metrics
from oncoprecision.evaluation.detection import Box, box_iou, froc_curve, match_detections


def test_box_iou_and_matching():
    reference, prediction = Box(10, 10, 30, 30), Box(11, 11, 29, 29, 0.9)
    assert box_iou(reference, prediction) > 0.8
    result = match_detections([prediction], [reference], 0.5)
    assert result.true_positives == 1
    assert result.false_negatives == 0
    assert result.sensitivity == 1.0


def test_froc_false_positives_per_image():
    refs = [[Box(0, 0, 10, 10)], []]
    preds = [[Box(0, 0, 10, 10, 0.9)], [Box(20, 20, 25, 25, 0.8)]]
    point = froc_curve(preds, refs, [0.5], 0.5)[0]
    assert point.sensitivity == 1.0
    assert point.false_positives_per_image == 0.5


def test_classification_metrics():
    result = binary_classification_metrics(np.array([0, 0, 1, 1]), np.array([0.1, 0.2, 0.8, 0.9]))
    assert result["auroc"] == 1.0
    assert result["sensitivity"] == 1.0
    assert result["specificity"] == 1.0
