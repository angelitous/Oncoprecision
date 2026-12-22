"""Estabilidad y reproducibilidad: ICC, CV, repetibilidad, Bland–Altman y bootstrap por clúster (paciente)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

from .core import ContractViolation


def icc(data: np.ndarray, kind: str = "ICC2_1") -> float:
    """ICC de Shrout & Fleiss desde ANOVA de dos vías. data: (n_sujetos, k_repeticiones)."""
    x = np.asarray(data, float)
    n, k = x.shape
    if n < 2 or k < 2:
        raise ContractViolation("ICC requiere ≥2 sujetos y ≥2 repeticiones")
    gm = x.mean()
    ssr = k * ((x.mean(1) - gm) ** 2).sum()
    ssc = n * ((x.mean(0) - gm) ** 2).sum()
    sst = ((x - gm) ** 2).sum()
    sse = sst - ssr - ssc
    msr, msc = ssr / (n - 1), ssc / (k - 1)
    mse = sse / ((n - 1) * (k - 1))
    msw = (ssc + sse) / (n * (k - 1))
    if kind == "ICC1_1":
        den = msr + (k - 1) * msw
        return float((msr - msw) / den) if den > 0 else float("nan")
    if kind == "ICC2_1":
        den = msr + (k - 1) * mse + k * (msc - mse) / n
        return float((msr - mse) / den) if den > 0 else float("nan")
    if kind == "ICC3_1":
        den = msr + (k - 1) * mse
        return float((msr - mse) / den) if den > 0 else float("nan")
    raise ContractViolation(f"Tipo de ICC desconocido: {kind}")


def within_subject_sd(data: np.ndarray) -> float:
    x = np.asarray(data, float)
    return float(np.sqrt(x.var(axis=1, ddof=1).mean()))


def cv_percent(data: np.ndarray) -> float:
    """CV intra-sujeto (%) = sd_within / media global."""
    x = np.asarray(data, float)
    m = abs(x.mean())
    return float(100 * within_subject_sd(x) / m) if m > 0 else float("nan")


def repeatability_coefficient(data: np.ndarray) -> float:
    return float(1.96 * np.sqrt(2) * within_subject_sd(data))


def bland_altman(a: np.ndarray, b: np.ndarray) -> dict:
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = a - b
    bias, sd = float(d.mean()), float(d.std(ddof=1))
    return {"bias": bias, "sd": sd, "loa_low": bias - 1.96 * sd, "loa_high": bias + 1.96 * sd, "n": int(d.size)}


def cluster_bootstrap(stat_fn: Callable, items: Sequence, cluster_of: Callable, n_boot: int = 200, seed: int = 0,
                      alpha: float = 0.05) -> dict:
    """Remuestrea CLÚSTERES (pacientes) con reemplazo; nunca imágenes sueltas."""
    clusters = {}
    for it in items:
        clusters.setdefault(cluster_of(it), []).append(it)
    keys = sorted(clusters, key=str)
    rng = np.random.default_rng(seed)
    point = stat_fn(list(items))
    samples = []
    for _ in range(n_boot):
        pick = rng.choice(len(keys), len(keys), replace=True)
        boot = [it for i in pick for it in clusters[keys[i]]]
        try:
            samples.append(stat_fn(boot))
        except Exception:
            continue
    s = np.array([v for v in samples if np.isfinite(v)])
    if s.size == 0:
        return {"point": point, "lo": float("nan"), "hi": float("nan"), "n_boot_ok": 0, "samples": s}
    return {"point": point, "lo": float(np.percentile(s, 100 * alpha / 2)), "hi": float(np.percentile(s, 100 * (1 - alpha / 2))),
            "n_boot_ok": int(s.size), "samples": s}


@dataclass(frozen=True)
class StabilityBands:
    """Bandas fijadas a priori en el SAP (no existen umbrales universales)."""
    icc_min: float
    cv_max_percent: float


def stability_table(matrices: dict, bands: StabilityBands, icc_kind: str = "ICC2_1") -> list:
    rows = []
    for name, m in matrices.items():
        m = np.asarray(m, float)
        ic, cv = icc(m, icc_kind), cv_percent(m)
        ok = bool(np.isfinite(ic) and ic >= bands.icc_min and (not np.isfinite(cv) or cv <= bands.cv_max_percent))
        rows.append({"feature": name, "icc": ic, "cv_percent": cv, "repeatability_coeff": repeatability_coefficient(m),
                     "stable": ok, "icc_kind": icc_kind, "bands": {"icc_min": bands.icc_min, "cv_max": bands.cv_max_percent}})
    return rows
