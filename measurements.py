"""MLLE: medición 2D de regiones. Todo en PÍXELES salvo escala con geometría validada.
Cada medición declara nombre, definición, ecuación, unidad, método, error esperado, incertidumbre y validez."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.ndimage import binary_dilation, binary_erosion
from scipy.spatial import ConvexHull

from .core import FailClosed


@dataclass(frozen=True)
class MeasurementRecord:
    name: str
    value: float
    unit: str
    definition: str
    equation: str
    method: str
    expected_error: str
    uncertainty: Optional[dict]
    validity: str


def _check(mask):
    if mask.sum() < 5:
        raise FailClosed("Región demasiado pequeña para medir")


def area_px(mask) -> float:
    return float(mask.sum())


def perimeter_px(mask) -> float:
    """Aproximación de Crofton con bordes expuestos: P ≈ (π/4)·(nº de aristas expuestas)."""
    m = np.pad(mask.astype(bool), 1)
    edges = (m[1:-1, 1:-1] & ~m[:-2, 1:-1]).sum() + (m[1:-1, 1:-1] & ~m[2:, 1:-1]).sum() + \
            (m[1:-1, 1:-1] & ~m[1:-1, :-2]).sum() + (m[1:-1, 1:-1] & ~m[1:-1, 2:]).sum()
    return float(np.pi / 4 * edges)


def moments_axes(mask):
    ys, xs = np.nonzero(mask)
    cov = np.cov(np.vstack([xs, ys]).astype(float)) + np.eye(2) / 12.0
    ev, evec = np.linalg.eigh(cov)
    major, minor = 4 * np.sqrt(ev[1]), 4 * np.sqrt(ev[0])
    return float(major), float(minor), float(np.arctan2(evec[1, 1], evec[0, 1]))


def solidity(mask) -> float:
    ys, xs = np.nonzero(mask)
    pts = np.vstack([np.column_stack([xs + dx, ys + dy]) for dx in (0, 1) for dy in (0, 1)])
    return float(mask.sum() / ConvexHull(pts).volume)


@dataclass
class PhysicalScale:
    mm_per_px_row: float
    mm_per_px_col: float
    geometry_validated: bool

    def convert(self, value_px: float, dimension: str) -> float:
        if not self.geometry_validated:
            raise FailClosed("Escala sin geometría validada: no se declaran milímetros (INV-08)")
        if dimension == "length":
            return value_px * (self.mm_per_px_row + self.mm_per_px_col) / 2
        if dimension == "area":
            return value_px * self.mm_per_px_row * self.mm_per_px_col
        raise FailClosed("Dimensión no soportada")


def boundary_perturbation_interval(mask, fn, n: int = 20, radius: int = 1, seed: int = 0) -> dict:
    """Incertidumbre por error de borde de ±radius px (propagación Monte Carlo simple, no es un GUM completo)."""
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n):
        k = int(rng.integers(-radius, radius + 1))
        m = binary_dilation(mask, iterations=k) if k > 0 else (binary_erosion(mask, iterations=-k) if k < 0 else mask)
        if m.sum() >= 5:
            vals.append(fn(m))
    v = np.array(vals)
    return {"method": "boundary_perturbation_Monte_Carlo", "radius_px": radius, "n": len(v),
            "lo": float(v.min()), "hi": float(v.max()), "sd": float(v.std())}


def measure_region(mask, scale: Optional[PhysicalScale] = None, unc_radius: int = 1) -> list:
    _check(mask)
    out = []
    a, p = area_px(mask), perimeter_px(mask)
    major, minor, _ = moments_axes(mask)
    sol = solidity(mask)
    specs = [
        ("area", a, "px²", "Número de píxeles de la región", "Σ 1_{r∈R}", "conteo de píxeles", "exacto sobre la máscara dada",
         lambda m: area_px(m)),
        ("equivalent_diameter", float(2 * np.sqrt(a / np.pi)), "px", "Diámetro del círculo de igual área", "2·sqrt(A/π)",
         "derivado del área", "exacto sobre la máscara dada", lambda m: 2 * np.sqrt(area_px(m) / np.pi)),
        ("perimeter", p, "px", "Perímetro por aristas expuestas", "(π/4)·N_aristas", "Crofton-2 aproximado",
         "sobreestima ≈ +6 % a r=8 px y ≈ +2 % a r=25 px en círculos sintéticos (LI-08)", lambda m: perimeter_px(m)),
        ("major_axis_length", major, "px", "Longitud del eje mayor de la elipse de igual segundo momento", "4·sqrt(λ_max)",
         "momentos centrales", "≈ ±1 px", lambda m: moments_axes(m)[0]),
        ("minor_axis_length", minor, "px", "Longitud del eje menor", "4·sqrt(λ_min)", "momentos centrales", "≈ ±1 px",
         lambda m: moments_axes(m)[1]),
        ("eccentricity", float(np.sqrt(max(0.0, 1 - (minor / major) ** 2))), "1", "Excentricidad de la elipse equivalente",
         "sqrt(1-(b/a)²)", "momentos centrales", "depende de la forma", lambda m: float(np.sqrt(max(0.0, 1 - (moments_axes(m)[1] / moments_axes(m)[0]) ** 2)))),
        ("solidity", sol, "1", "Área / área del casco convexo", "A/A_hull", "casco convexo de esquinas de píxel", "≈ ±0.02",
         lambda m: solidity(m)),
        ("compactness", float(4 * np.pi * a / p ** 2) if p > 0 else float("nan"), "1", "Circularidad", "4πA/P²",
         "derivado de A y P", "hereda el error del perímetro", lambda m: 4 * np.pi * area_px(m) / perimeter_px(m) ** 2),
    ]
    for name, val, unit, definition, eq, method, err, fn in specs:
        unc = boundary_perturbation_interval(mask, fn, radius=unc_radius)
        out.append(MeasurementRecord(name, float(val), unit, definition, eq, method, err, unc,
                                     "válido en el marco de la imagen original; unidades de píxel"))
        if scale is not None and unit in ("px", "px²"):
            try:
                v_mm = scale.convert(val, "length" if unit == "px" else "area")
                out.append(MeasurementRecord(name + "_mm", float(v_mm), "mm" if unit == "px" else "mm²", definition, eq,
                                             method + " + escala validada", err, None, "requiere geometría validada"))
            except FailClosed:
                pass
    return out
