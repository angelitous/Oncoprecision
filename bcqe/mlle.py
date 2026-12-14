"""MLLE 2D measurement utilities and geometric phantom fixtures.

All outputs are planar measurements. This module does not infer pathology,
does not turn bounding boxes into contours, and does not report 3D volume.
"""
from __future__ import annotations

from typing import Any
import numpy as np

from bcqe.nvce_mlle import measure_lesion_components

MLLE_SCHEMA_ID = "TC04_MLLE_MEASUREMENTS_1.0.0"


def _physical_spacing(pixel_spacing_mm, validated: bool,
                      scale_y: float, scale_x: float):
    if not np.isfinite([scale_y, scale_x]).all() or scale_y <= 0 or scale_x <= 0:
        raise ValueError("scale_y/scale_x deben ser positivos y finitos.")
    if not validated or pixel_spacing_mm is None:
        return None
    spacing = np.asarray(pixel_spacing_mm, dtype=np.float64).reshape(-1)
    if spacing.size < 2 or not np.isfinite(spacing[:2]).all() or np.any(spacing[:2] <= 0):
        return None
    return float(spacing[0] * scale_y), float(spacing[1] * scale_x)


def measure_mask_2d(mask: np.ndarray, pixel_spacing_mm=None,
                    pixel_spacing_validated: bool = False,
                    scale_y: float = 1.0, scale_x: float = 1.0,
                    measurement_source_type: str = "UNVERIFIED_MODEL_CANDIDATE_MASK",
                    min_area_px: int = 1,
                    geometry_ref: str | None = None) -> dict[str, Any]:
    """Measure true pixel-mask geometry; physical units require upstream validation."""
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2:
        raise ValueError("mask debe ser una matriz 2D.")
    spacing = _physical_spacing(pixel_spacing_mm, pixel_spacing_validated, scale_y, scale_x)
    components = measure_lesion_components(
        m,
        pixel_spacing_mm=pixel_spacing_mm,
        pixel_spacing_validated=bool(spacing),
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


def measure_bounding_box_2d(box_xyxy, image_shape=None,
                            pixel_spacing_mm=None,
                            pixel_spacing_validated: bool = False,
                            scale_y: float = 1.0, scale_x: float = 1.0,
                            geometry_ref: str | None = None) -> dict[str, Any]:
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
        if x1 > cols or y1 > rows:
            raise ValueError("Bounding box fuera de image_shape.")
    spacing = _physical_spacing(pixel_spacing_mm, pixel_spacing_validated, scale_y, scale_x)
    width_px = x1 - x0
    height_px = y1 - y0
    out = {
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
    if spacing:
        row_mm, col_mm = spacing
        out.update({
            "width_mm": float(width_px * col_mm),
            "height_mm": float(height_px * row_mm),
            "bounding_box_area_mm2": float(width_px * col_mm * height_px * row_mm),
        })
    return out


def rectangle_phantom(shape=(128, 160), bounds=(20, 30, 60, 90)) -> dict[str, Any]:
    rows, cols = map(int, shape)
    x0, y0, x1, y1 = map(int, bounds)
    if rows < 1 or cols < 1 or x0 < 0 or y0 < 0 or x1 > cols or y1 > rows or x1 <= x0 or y1 <= y0:
        raise ValueError("Geometría de phantom inválida.")
    mask = np.zeros((rows, cols), dtype=bool)
    mask[y0:y1, x0:x1] = True
    return {
        "mask": mask,
        "expected_area_px": int((x1-x0)*(y1-y0)),
        "expected_width_px": int(x1-x0),
        "expected_height_px": int(y1-y0),
        "expected_bbox_xyxy": [x0, y0, x1, y1],
        "reference_type": "SYNTHETIC_GEOMETRIC_PHANTOM",
    }


def ellipse_phantom(shape=(160, 160), center_xy=(80, 80), radii_xy=(24, 12)) -> dict[str, Any]:
    rows, cols = map(int, shape)
    cx, cy = map(float, center_xy)
    rx, ry = map(float, radii_xy)
    if rows < 1 or cols < 1 or not np.isfinite([cx, cy, rx, ry]).all() or rx <= 0 or ry <= 0:
        raise ValueError("Geometría de ellipse phantom inválida.")
    yy, xx = np.mgrid[:rows, :cols]
    mask = ((xx-cx)/rx)**2 + ((yy-cy)/ry)**2 <= 1.0
    return {
        "mask": mask,
        "expected_area_continuous_px2": float(np.pi * rx * ry),
        "expected_major_diameter_px": float(2 * max(rx, ry)),
        "expected_minor_diameter_px": float(2 * min(rx, ry)),
        "reference_type": "SYNTHETIC_GEOMETRIC_PHANTOM",
    }
