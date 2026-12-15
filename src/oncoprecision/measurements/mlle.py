"""MLLE 2D measurement utilities and geometric phantom fixtures.

Measurements are strictly planar. Bounding boxes remain distinct from pixel
masks; physical units require validated detector/image PixelSpacing and an
explicit transform scale. No 3D tumor volume or pathology is inferred.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy import ndimage as ndi

MLLE_SCHEMA_ID = "TC04_MLLE_MEASUREMENTS_1.0.0"


@dataclass(frozen=True)
class LesionMeasurement2D:
    component_id: int
    centroid_row_px: float
    centroid_col_px: float
    bbox_height_px: int
    bbox_width_px: int
    area_px: int
    centroid_x_mm: float | None
    centroid_y_mm: float | None
    width_mm: float | None
    height_mm: float | None
    area_mm2: float | None
    equivalent_diameter_mm: float | None
    major_axis_mm: float | None
    minor_axis_mm: float | None
    calibration_status: str
    measurement_scope: str = "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE"
    measurement_source_type: str = "UNVERIFIED_MODEL_CANDIDATE"
    physical_units_valid: bool = False
    geometry_type: str = "PIXEL_MASK"


def _physical_spacing(
    pixel_spacing_mm: Any,
    validated: bool,
    scale_y: float,
    scale_x: float,
) -> tuple[float, float] | None:
    scales = np.asarray([scale_y, scale_x], dtype=np.float64)
    if not np.isfinite(scales).all() or np.any(scales <= 0):
        raise ValueError("scale_y/scale_x deben ser positivos y finitos.")
    if not validated or pixel_spacing_mm is None:
        return None
    spacing = np.asarray(pixel_spacing_mm, dtype=np.float64).reshape(-1)
    if spacing.size < 2 or not np.isfinite(spacing[:2]).all() or np.any(spacing[:2] <= 0):
        return None
    return float(spacing[0] * scale_y), float(spacing[1] * scale_x)


def measure_lesion_components(
    candidate_mask: np.ndarray,
    pixel_spacing_mm: Any = None,
    scale_y: float = 1.0,
    scale_x: float = 1.0,
    min_area_px: int = 3,
    pixel_spacing_validated: bool = False,
    measurement_source_type: str = "UNVERIFIED_MODEL_CANDIDATE_MASK",
) -> list[dict[str, Any]]:
    """Measure 8-connected 2D mask components without converting boxes to masks.

    Physical units are withheld unless PixelSpacing has been independently
    validated by the upstream image-QC/geometry contract.
    """
    mask = np.asarray(candidate_mask, dtype=bool)
    if mask.ndim != 2:
        raise ValueError("candidate_mask debe ser 2D.")
    allowed = {
        "EXPERT_MASK",
        "ADJUDICATED_MASK",
        "REVIEWER_VERIFIED_MASK",
        "UNVERIFIED_MODEL_CANDIDATE_MASK",
        "SYNTHETIC_PHANTOM",
    }
    if measurement_source_type not in allowed:
        raise ValueError("measurement_source_type inválido para medición de máscaras.")
    if isinstance(min_area_px, bool) or int(min_area_px) < 1:
        raise ValueError("min_area_px debe ser un entero positivo.")

    spacing = _physical_spacing(
        pixel_spacing_mm, pixel_spacing_validated, scale_y, scale_x
    )
    if spacing is None:
        row_mm = col_mm = None
        calibration_status = "PIXELS_ONLY_NO_VALIDATED_SPACING"
    else:
        row_mm, col_mm = spacing
        calibration_status = "VALIDATED_PIXEL_SPACING"

    # scipy's 3x3 structure matches the source implementation's connectivity=2.
    labels, count = ndi.label(mask, structure=np.ones((3, 3), dtype=np.uint8))
    components: list[dict[str, Any]] = []
    for component_id in range(1, count + 1):
        coords = np.argwhere(labels == component_id)
        area_px = int(coords.shape[0])
        if area_px < int(min_area_px):
            continue
        min_row, min_col = coords.min(axis=0)
        max_row, max_col = coords.max(axis=0) + 1
        centroid_row, centroid_col = coords.mean(axis=0)
        bbox_height = int(max_row - min_row)
        bbox_width = int(max_col - min_col)

        if spacing is not None:
            assert row_mm is not None and col_mm is not None
            area_mm2 = float(area_px * row_mm * col_mm)
            equivalent_diameter_mm = float(2.0 * np.sqrt(area_mm2 / np.pi))
            physical_xy = np.column_stack(
                [coords[:, 1] * col_mm, coords[:, 0] * row_mm]
            )
            if len(physical_xy) > 1:
                eigenvalues = np.linalg.eigvalsh(np.cov(physical_xy, rowvar=False))
                axes = 4.0 * np.sqrt(np.maximum(eigenvalues[::-1], 0.0))
                major_axis_mm, minor_axis_mm = float(axes[0]), float(axes[1])
            else:
                major_axis_mm = minor_axis_mm = 0.0
            centroid_x_mm = float((centroid_col + 0.5) * col_mm)
            centroid_y_mm = float((centroid_row + 0.5) * row_mm)
            width_mm = float(bbox_width * col_mm)
            height_mm = float(bbox_height * row_mm)
        else:
            (
                area_mm2,
                equivalent_diameter_mm,
                major_axis_mm,
                minor_axis_mm,
                centroid_x_mm,
                centroid_y_mm,
                width_mm,
                height_mm,
            ) = (None,) * 8

        components.append(
            asdict(
                LesionMeasurement2D(
                    component_id=component_id,
                    centroid_row_px=float(centroid_row),
                    centroid_col_px=float(centroid_col),
                    bbox_height_px=bbox_height,
                    bbox_width_px=bbox_width,
                    area_px=area_px,
                    centroid_x_mm=centroid_x_mm,
                    centroid_y_mm=centroid_y_mm,
                    width_mm=width_mm,
                    height_mm=height_mm,
                    area_mm2=area_mm2,
                    equivalent_diameter_mm=equivalent_diameter_mm,
                    major_axis_mm=major_axis_mm,
                    minor_axis_mm=minor_axis_mm,
                    calibration_status=calibration_status,
                    measurement_source_type=measurement_source_type,
                    physical_units_valid=spacing is not None,
                )
            )
        )
    return components


def measure_mask_2d(
    mask: np.ndarray,
    pixel_spacing_mm: Any = None,
    pixel_spacing_validated: bool = False,
    scale_y: float = 1.0,
    scale_x: float = 1.0,
    measurement_source_type: str = "UNVERIFIED_MODEL_CANDIDATE_MASK",
    min_area_px: int = 1,
    geometry_ref: str | None = None,
) -> dict[str, Any]:
    """Measure true pixel-mask geometry; physical units require validated spacing."""
    values = np.asarray(mask, dtype=bool)
    if values.ndim != 2:
        raise ValueError("mask debe ser una matriz 2D.")
    spacing = _physical_spacing(
        pixel_spacing_mm, pixel_spacing_validated, scale_y, scale_x
    )
    components = measure_lesion_components(
        values,
        pixel_spacing_mm=pixel_spacing_mm,
        pixel_spacing_validated=spacing is not None,
        scale_y=scale_y,
        scale_x=scale_x,
        min_area_px=min_area_px,
        measurement_source_type=measurement_source_type,
    )
    for component in components:
        component["geometry_ref"] = geometry_ref
        component["geometry_type"] = "PIXEL_MASK"
    return {
        "schema_id": MLLE_SCHEMA_ID,
        "measurement_geometry": "PIXEL_MASK",
        "measurement_source_type": measurement_source_type,
        "physical_units_valid": spacing is not None,
        "pixel_spacing_effective_mm": list(spacing) if spacing else None,
        "measurement_scope": "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE",
        "components": components,
        "component_count": len(components),
        "geometry_ref": geometry_ref,
    }


def measure_bounding_box_2d(
    box_xyxy: Any,
    image_shape: tuple[int, int] | None = None,
    pixel_spacing_mm: Any = None,
    pixel_spacing_validated: bool = False,
    scale_y: float = 1.0,
    scale_x: float = 1.0,
    geometry_ref: str | None = None,
) -> dict[str, Any]:
    """Measure [x_min,y_min,x_max,y_max) rectangle geometry, not lesion contour."""
    coords = np.asarray(box_xyxy, dtype=np.float64).reshape(-1)
    if coords.size != 4 or not np.isfinite(coords).all():
        raise ValueError("box_xyxy debe contener cuatro coordenadas finitas.")
    x0, y0, x1, y1 = map(float, coords)
    if x0 < 0 or y0 < 0 or x1 <= x0 or y1 <= y0:
        raise ValueError("Bounding box inválido; se usa convención [min,max).")
    if image_shape is not None:
        if len(image_shape) != 2:
            raise ValueError("image_shape debe ser (rows, columns).")
        rows, cols = map(int, image_shape)
        if rows < 1 or cols < 1 or x1 > cols or y1 > rows:
            raise ValueError("Bounding box fuera de image_shape.")
    spacing = _physical_spacing(
        pixel_spacing_mm, pixel_spacing_validated, scale_y, scale_x
    )
    width_px = x1 - x0
    height_px = y1 - y0
    out: dict[str, Any] = {
        "schema_id": MLLE_SCHEMA_ID,
        "measurement_geometry": "BOUNDING_BOX",
        "measurement_source_type": "BOUNDING_BOX",
        "geometry_ref": geometry_ref,
        "coordinates_xyxy_exclusive_max": [x0, y0, x1, y1],
        "width_px": float(width_px),
        "height_px": float(height_px),
        "bounding_box_area_px2": float(width_px * height_px),
        "lesion_contour_area_px2": None,
        "physical_units_valid": spacing is not None,
        "width_mm": None,
        "height_mm": None,
        "bounding_box_area_mm2": None,
        "measurement_scope": "BOUNDING_BOX_GEOMETRY_ONLY_NOT_LESION_CONTOUR",
    }
    if spacing is not None:
        row_mm, col_mm = spacing
        out.update(
            {
                "width_mm": float(width_px * col_mm),
                "height_mm": float(height_px * row_mm),
                "bounding_box_area_mm2": float(
                    width_px * col_mm * height_px * row_mm
                ),
            }
        )
    return out


def lesion_mask_metrics(prediction: np.ndarray, reference: np.ndarray) -> dict[str, float | int]:
    """Compute mask agreement only when both masks share the exact pixel grid."""
    pred = np.asarray(prediction, dtype=bool)
    ref = np.asarray(reference, dtype=bool)
    if pred.shape != ref.shape or pred.ndim != 2:
        raise ValueError("Máscaras 2D con igual forma requeridas.")
    intersection = int(np.sum(pred & ref))
    pred_count, ref_count = int(pred.sum()), int(ref.sum())
    dice = 1.0 if pred_count + ref_count == 0 else 2 * intersection / (pred_count + ref_count)
    union = pred_count + ref_count - intersection
    iou = 1.0 if union == 0 else intersection / union
    return {
        "dice": float(dice),
        "iou": float(iou),
        "intersection_pixels": intersection,
        "prediction_pixels": pred_count,
        "reference_pixels": ref_count,
    }


def rectangle_phantom(
    shape: tuple[int, int] = (128, 160),
    bounds: tuple[int, int, int, int] = (20, 30, 60, 90),
) -> dict[str, Any]:
    rows, cols = map(int, shape)
    x0, y0, x1, y1 = map(int, bounds)
    if (
        rows < 1
        or cols < 1
        or x0 < 0
        or y0 < 0
        or x1 > cols
        or y1 > rows
        or x1 <= x0
        or y1 <= y0
    ):
        raise ValueError("Geometría de phantom inválida.")
    mask = np.zeros((rows, cols), dtype=bool)
    mask[y0:y1, x0:x1] = True
    return {
        "mask": mask,
        "expected_area_px": int((x1 - x0) * (y1 - y0)),
        "expected_width_px": int(x1 - x0),
        "expected_height_px": int(y1 - y0),
        "expected_bbox_xyxy": [x0, y0, x1, y1],
        "reference_type": "SYNTHETIC_GEOMETRIC_PHANTOM",
    }


def ellipse_phantom(
    shape: tuple[int, int] = (160, 160),
    center_xy: tuple[float, float] = (80, 80),
    radii_xy: tuple[float, float] = (24, 12),
) -> dict[str, Any]:
    rows, cols = map(int, shape)
    cx, cy = map(float, center_xy)
    rx, ry = map(float, radii_xy)
    if (
        rows < 1
        or cols < 1
        or not np.isfinite([cx, cy, rx, ry]).all()
        or rx <= 0
        or ry <= 0
    ):
        raise ValueError("Geometría de ellipse phantom inválida.")
    yy, xx = np.mgrid[:rows, :cols]
    mask = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0
    return {
        "mask": mask,
        "expected_area_continuous_px2": float(np.pi * rx * ry),
        "expected_major_diameter_px": float(2 * max(rx, ry)),
        "expected_minor_diameter_px": float(2 * min(rx, ry)),
        "reference_type": "SYNTHETIC_GEOMETRIC_PHANTOM",
    }
