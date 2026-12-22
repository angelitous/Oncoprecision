"""QC a nivel de imagen. Umbrales = configuración DECLARADA y NO VALIDADA (sin umbrales universales)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import uniform_filter

from .core import ContractViolation


@dataclass(frozen=True)
class QCConfig:
    max_saturation_fraction: float
    min_dynamic_range: float
    max_padding_fraction: float
    max_constant_fraction: float
    min_valid_area_fraction: float
    window: int = 7
    status: str = "UNVALIDATED_PROJECT_CONFIG"


def qc_config_from_protocol(max_saturation_fraction: float, min_dynamic_range: float, max_padding_fraction: float,
                            max_constant_fraction: float, min_valid_area_fraction: float) -> QCConfig:
    """No hay defaults silenciosos: los umbrales deben declararse (SAP/protocolo)."""
    return QCConfig(max_saturation_fraction, min_dynamic_range, max_padding_fraction, max_constant_fraction,
                    min_valid_area_fraction)


@dataclass
class QCReport:
    metrics: dict
    flags: list
    decision: str            # PASS | REVIEW | FAIL
    config_status: str


def image_qc(pixels: np.ndarray, valid: np.ndarray, config: QCConfig) -> QCReport:
    if pixels.shape != valid.shape:
        raise ContractViolation("pixels y valid con formas distintas")
    v = pixels[valid]
    if v.size == 0:
        return QCReport({}, ["NO_VALID_PIXELS"], "FAIL", config.status)
    lo, hi = float(v.min()), float(v.max())
    p1, p99 = np.percentile(v, [1, 99])
    sat = float(((v >= hi) | (v <= lo)).mean()) if hi > lo else 1.0
    pad_frac = float(1 - valid.mean())
    mean = uniform_filter(pixels.astype(np.float64), config.window)
    sq = uniform_filter(pixels.astype(np.float64) ** 2, config.window)
    var = np.clip(sq - mean ** 2, 0, None)
    const = float(((var < 1e-12) & valid).sum() / max(1, valid.sum()))
    metrics = {"dynamic_range_p1_p99": float(p99 - p1), "extreme_value_fraction": sat, "padding_fraction": pad_frac,
               "constant_region_fraction": const, "valid_area_fraction": float(valid.mean()),
               "min": lo, "max": hi}
    flags = []
    if sat > config.max_saturation_fraction:
        flags.append("SATURATION_OR_CLIPPING")
    if (p99 - p1) < config.min_dynamic_range:
        flags.append("LOW_DYNAMIC_RANGE")
    if pad_frac > config.max_padding_fraction:
        flags.append("EXCESS_PADDING")
    if const > config.max_constant_fraction:
        flags.append("CONSTANT_REGIONS")
    if metrics["valid_area_fraction"] < config.min_valid_area_fraction:
        flags.append("LOW_VALID_AREA")
    hard = {"LOW_VALID_AREA", "LOW_DYNAMIC_RANGE"}
    decision = "FAIL" if hard & set(flags) else ("REVIEW" if flags else "PASS")
    return QCReport(metrics, flags, decision, config.status)
