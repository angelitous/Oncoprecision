"""Lesion-level box matching and FROC primitives."""
from collections.abc import Sequence
from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class Box:
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    score: float = 1.0

    def __post_init__(self):
        vals = (self.x_min, self.y_min, self.x_max, self.y_max, self.score)
        if not all(np.isfinite(v) for v in vals):
            raise ValueError("Box coordinates and score must be finite.")
        if self.x_max <= self.x_min or self.y_max <= self.y_min:
            raise ValueError("Box must have positive width and height.")


@dataclass(frozen=True)
class DetectionMetrics:
    true_positives: int
    false_positives: int
    false_negatives: int
    sensitivity: float | None
    precision: float | None


@dataclass(frozen=True)
class FROCPoint:
    score_threshold: float
    sensitivity: float | None
    false_positives_per_image: float


def box_iou(a: Box, b: Box) -> float:
    x1, y1 = max(a.x_min, b.x_min), max(a.y_min, b.y_min)
    x2, y2 = min(a.x_max, b.x_max), min(a.y_max, b.y_max)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = (a.x_max - a.x_min) * (a.y_max - a.y_min)
    area_b = (b.x_max - b.x_min) * (b.y_max - b.y_min)
    union = area_a + area_b - inter
    return float(inter / union) if union else 0.0


def match_detections(predictions: Sequence[Box], references: Sequence[Box],
                     iou_threshold: float = 0.1,
                     score_threshold: float = float("-inf")) -> DetectionMetrics:
    if not 0 < iou_threshold <= 1:
        raise ValueError("iou_threshold must be in (0, 1].")
    selected = sorted((p for p in predictions if p.score >= score_threshold),
                      key=lambda p: p.score, reverse=True)
    unmatched = set(range(len(references)))
    tp = fp = 0
    for prediction in selected:
        overlaps = [(box_iou(prediction, references[i]), i) for i in unmatched]
        best, index = max(overlaps, default=(0.0, -1))
        if best >= iou_threshold:
            tp += 1
            unmatched.remove(index)
        else:
            fp += 1
    fn = len(references) - tp
    return DetectionMetrics(tp, fp, fn, tp / (tp + fn) if tp + fn else None,
                            tp / (tp + fp) if tp + fp else None)


def froc_curve(predictions_by_image: Sequence[Sequence[Box]],
               references_by_image: Sequence[Sequence[Box]],
               score_thresholds: Sequence[float],
               iou_threshold: float = 0.1) -> tuple[FROCPoint, ...]:
    if len(predictions_by_image) != len(references_by_image) or not predictions_by_image:
        raise ValueError("Predictions and references need the same non-zero image count.")
    total_refs = sum(len(items) for items in references_by_image)
    points = []
    for threshold in score_thresholds:
        tp = fp = 0
        for preds, refs in zip(predictions_by_image, references_by_image, strict=True):
            result = match_detections(preds, refs, iou_threshold, threshold)
            tp += result.true_positives
            fp += result.false_positives
        points.append(FROCPoint(float(threshold), tp / total_refs if total_refs else None,
                                fp / len(predictions_by_image)))
    return tuple(points)
