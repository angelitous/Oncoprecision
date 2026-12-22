from __future__ import annotations

import math

from oncoprecision_lab.canonical.annotation import BoundingBox, Contour, MaskRef, PointGeometry
from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import Check, EvidenceStatus

TOL_PX = 1.0


def _area(points) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]))) / 2


def _inside(x: float, y: float, rows: int, cols: int) -> bool:
    return -TOL_PX <= x <= cols + TOL_PX and -TOL_PX <= y <= rows + TOL_PX


def check_geometry(snap: DatasetSnapshot):
    method = "domain_validation.geometry@0.1"
    if not snap.annotations:
        return evidence(Check.GEOMETRY_VALIDITY, snap, EvidenceStatus.NOT_APPLICABLE, "no annotations", method=method)
    invalid, unverifiable = [], 0
    for ann in snap.annotations.values():
        img = snap.images.get(ann.image_id)
        if img is None:
            invalid.append((ann.canonical_id, "IMAGE_NOT_FOUND"))
            continue
        g = ann.geometry
        if isinstance(g, MaskRef):
            if g.rows and g.cols and img.rows and img.cols and (g.rows, g.cols) != (img.rows, img.cols):
                invalid.append((ann.canonical_id, "MASK_SHAPE_MISMATCH"))
            continue
        if img.rows is None or img.cols is None:
            unverifiable += 1
            continue
        if isinstance(g, BoundingBox):
            if not (g.x_min < g.x_max and g.y_min < g.y_max):
                invalid.append((ann.canonical_id, "DEGENERATE_OR_INVERTED_BOX"))
            elif not (_inside(g.x_min, g.y_min, img.rows, img.cols) and _inside(g.x_max, g.y_max, img.rows, img.cols)):
                invalid.append((ann.canonical_id, "BOX_OUTSIDE_IMAGE"))
        elif isinstance(g, Contour):
            if len(g.points) < 3 or _area(list(g.points)) <= 0:
                invalid.append((ann.canonical_id, "DEGENERATE_CONTOUR"))
            elif not all(_inside(x, y, img.rows, img.cols) for x, y in g.points):
                invalid.append((ann.canonical_id, "CONTOUR_OUTSIDE_IMAGE"))
        elif isinstance(g, PointGeometry) and not _inside(g.x, g.y, img.rows, img.cols):
            invalid.append((ann.canonical_id, "POINT_OUTSIDE_IMAGE"))
    n = len(snap.annotations)
    details = {"invalid": sample(invalid), "unverifiable_missing_dimensions": unverifiable}
    if invalid:
        return evidence(Check.GEOMETRY_VALIDITY, snap, EvidenceStatus.FAILED, "invalid annotation geometry",
                        method=method, n_checked=n, n_failed=len(invalid), details=details)
    if unverifiable:
        return evidence(Check.GEOMETRY_VALIDITY, snap, EvidenceStatus.NOT_VERIFIED,
                        "image dimensions missing: geometry cannot be bounded", method=method, n_checked=n, details=details)
    return evidence(Check.GEOMETRY_VALIDITY, snap, EvidenceStatus.VERIFIED, "all annotation geometry is valid",
                    method=method, n_checked=n, details=details)
