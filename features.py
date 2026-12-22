"""Registro de características (NVCE). Cada feature declara definición, ecuación, unidad, tipo y estado IBSI.

PROXY != magnitud física. Ningún feature se declara conforme a IBSI hasta compararlo con los valores de
referencia publicados (hook `verify_against_reference`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
from scipy.ndimage import gaussian_filter, sobel, uniform_filter

from .contracts import FeatureKind, FeatureRecord
from .core import sha256_array, sha256_json

DEFAULT_FEATURE_CONFIG = {
    "discretization": "fixed_bin_number", "n_bins": 32, "clip_percentiles": [0.5, 99.5],
    "local_window": 7, "hetero_window": 15, "noise_sigma": 1.5, "glcm_distance": 1,
    "freq_bands": [0.0, 0.05, 0.15, 0.5], "freq_fit_range": [0.02, 0.25], "min_patch": 32, "min_pixels": 64,
    "status": "UNVALIDATED_PROJECT_CONFIG",
}
PXU = "ARBITRARY_PROCESSED_PIXEL_VALUE"


@dataclass(frozen=True)
class FeatureDef:
    name: str
    version: str
    definition: str
    equation: str
    unit: str
    kind: FeatureKind
    fn: Callable
    ibsi_status: str = "NOT_VERIFIED"
    limitation: str = ""


class MissingFeature(Exception):
    pass


REGISTRY: dict = {}


def register(name, definition, equation, unit, kind, limitation="", version="1.0.0"):
    def deco(fn):
        REGISTRY[name] = FeatureDef(name, version, definition, equation, unit, kind, fn, "NOT_VERIFIED", limitation)
        return fn
    return deco


def _vals(img, mask, cfg):
    v = img[mask]
    if v.size < cfg["min_pixels"]:
        raise MissingFeature("region_too_small")
    return v.astype(np.float64)


def _quantize(v, cfg):
    lo, hi = np.percentile(v, cfg["clip_percentiles"])
    if hi <= lo:
        raise MissingFeature("constant_region")
    q = np.clip((v - lo) / (hi - lo), 0, 1 - 1e-12)
    return (q * cfg["n_bins"]).astype(np.int64)


@register("intensity_mean", "Media de intensidad en la región", "mean(x)", PXU, FeatureKind.DESCRIPTOR)
def f_mean(img, mask, cfg):
    return float(_vals(img, mask, cfg).mean())


@register("intensity_std", "Desviación estándar de intensidad", "sqrt(mean((x-mean)^2))", PXU, FeatureKind.DESCRIPTOR)
def f_std(img, mask, cfg):
    return float(_vals(img, mask, cfg).std())


@register("intensity_p05", "Percentil 5", "Q_0.05(x)", PXU, FeatureKind.DESCRIPTOR)
def f_p05(img, mask, cfg):
    return float(np.percentile(_vals(img, mask, cfg), 5))


@register("intensity_p50", "Mediana", "Q_0.50(x)", PXU, FeatureKind.DESCRIPTOR)
def f_p50(img, mask, cfg):
    return float(np.percentile(_vals(img, mask, cfg), 50))


@register("intensity_p95", "Percentil 95", "Q_0.95(x)", PXU, FeatureKind.DESCRIPTOR)
def f_p95(img, mask, cfg):
    return float(np.percentile(_vals(img, mask, cfg), 95))


@register("intensity_skewness", "Asimetría de la distribución de intensidad", "E[(x-mu)^3]/sigma^3", "1", FeatureKind.DESCRIPTOR)
def f_skew(img, mask, cfg):
    v = _vals(img, mask, cfg)
    s = v.std()
    if s == 0:
        raise MissingFeature("constant_region")
    return float(((v - v.mean()) ** 3).mean() / s ** 3)


@register("intensity_kurtosis_excess", "Curtosis en exceso", "E[(x-mu)^4]/sigma^4 - 3", "1", FeatureKind.DESCRIPTOR)
def f_kurt(img, mask, cfg):
    v = _vals(img, mask, cfg)
    s = v.std()
    if s == 0:
        raise MissingFeature("constant_region")
    return float(((v - v.mean()) ** 4).mean() / s ** 4 - 3)


@register("intensity_entropy_bits", "Entropía del histograma discretizado", "-sum p log2 p", "bit", FeatureKind.DESCRIPTOR,
          "Depende de la discretización declarada en la configuración")
def f_entropy(img, mask, cfg):
    q = _quantize(_vals(img, mask, cfg), cfg)
    p = np.bincount(q, minlength=cfg["n_bins"]).astype(float)
    p = p[p > 0] / p.sum()
    return float(-(p * np.log2(p)).sum())


@register("local_contrast_mean", "Media de la desviación estándar local (ventana w)", "mean_r( std_{w×w}(x)(r) )", PXU,
          FeatureKind.DESCRIPTOR, "Incluye ruido y textura; efectos de borde de máscara")
def f_local_contrast(img, mask, cfg):
    w = cfg["local_window"]
    m = uniform_filter(img.astype(np.float64), w)
    s = np.sqrt(np.clip(uniform_filter(img.astype(np.float64) ** 2, w) - m ** 2, 0, None))
    if mask.sum() < cfg["min_pixels"]:
        raise MissingFeature("region_too_small")
    return float(s[mask].mean())


@register("local_contrast_heterogeneity", "CV del mapa de desviación estándar local", "std(s)/mean(s)", "1", FeatureKind.DESCRIPTOR)
def f_local_contrast_het(img, mask, cfg):
    w = cfg["local_window"]
    m = uniform_filter(img.astype(np.float64), w)
    s = np.sqrt(np.clip(uniform_filter(img.astype(np.float64) ** 2, w) - m ** 2, 0, None))
    if mask.sum() < cfg["min_pixels"] or s[mask].mean() == 0:
        raise MissingFeature("region_too_small_or_flat")
    return float(s[mask].std() / s[mask].mean())


@register("noise_proxy_hp_mad", "PROXY de ruido: sigma robusta del residuo pasa-altos",
          "1.4826*MAD(x - G_sigma*x)", PXU, FeatureKind.PROXY,
          "Sobreestima si hay estructura fina; NO es el ruido físico medido (no hay SNR en imágenes procesadas)")
def f_noise(img, mask, cfg):
    from scipy.ndimage import binary_erosion
    r = img.astype(np.float64) - gaussian_filter(img.astype(np.float64), cfg["noise_sigma"])
    inner = binary_erosion(mask, iterations=3)
    if inner.sum() < cfg["min_pixels"]:
        raise MissingFeature("region_too_small")
    x = r[inner]
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


@register("gradient_magnitude_mean", "Media de la magnitud del gradiente (Sobel)", "mean( sqrt(Gx²+Gy²) )", PXU + "/px",
          FeatureKind.DESCRIPTOR)
def f_grad(img, mask, cfg):
    g = np.hypot(sobel(img.astype(np.float64), 0), sobel(img.astype(np.float64), 1))
    if mask.sum() < cfg["min_pixels"]:
        raise MissingFeature("region_too_small")
    return float(g[mask].mean())


@register("heterogeneity_local_mean_cv", "CV del mapa de media local (ventana h)", "std(m)/mean(m)", "1", FeatureKind.DESCRIPTOR)
def f_hetero(img, mask, cfg):
    m = uniform_filter(img.astype(np.float64), cfg["hetero_window"])
    if mask.sum() < cfg["min_pixels"] or m[mask].mean() == 0:
        raise MissingFeature("region_too_small")
    return float(m[mask].std() / abs(m[mask].mean()))


def _patch(img, mask, cfg):
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        raise MissingFeature("empty_mask")
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    if (y1 - y0) < cfg["min_patch"] or (x1 - x0) < cfg["min_patch"]:
        raise MissingFeature("region_too_small_for_spectrum")
    p, mk = img[y0:y1, x0:x1].astype(np.float64), mask[y0:y1, x0:x1]
    return p, mk


def _radial_psd(p, mk):
    p = np.where(mk, p, p[mk].mean()) - p[mk].mean()
    h, w = p.shape
    win = np.outer(np.hanning(h), np.hanning(w))
    P = np.abs(np.fft.fftshift(np.fft.fft2(p * win))) ** 2
    fy, fx = np.fft.fftshift(np.fft.fftfreq(h)), np.fft.fftshift(np.fft.fftfreq(w))
    rr = np.sqrt(fy[:, None] ** 2 + fx[None, :] ** 2)
    return P, rr


@register("spectral_slope", "Pendiente log-log del espectro de potencia radial", "slope of log10 P(f) vs log10 f", "1",
          FeatureKind.DESCRIPTOR, "Depende del recorte/ventana y de la forma de la región")
def f_slope(img, mask, cfg):
    P, rr = _radial_psd(*_patch(img, mask, cfg))
    lo, hi = cfg["freq_fit_range"]
    edges = np.linspace(lo, hi, 12)
    fs, ps = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        sel = (rr >= a) & (rr < b)
        if sel.sum() > 0 and P[sel].mean() > 0:
            fs.append((a + b) / 2)
            ps.append(P[sel].mean())
    if len(fs) < 4:
        raise MissingFeature("insufficient_spectral_support")
    return float(np.polyfit(np.log10(fs), np.log10(ps), 1)[0])


def _band(i):
    @register(f"spectral_band_fraction_{i}", f"Fracción de potencia en la banda {i} (cycles/px, ver config)",
              "sum_{f in band} P / sum P", "1", FeatureKind.DESCRIPTOR)
    def f(img, mask, cfg):
        P, rr = _radial_psd(*_patch(img, mask, cfg))
        e = cfg["freq_bands"]
        tot = P[rr <= 0.5].sum()
        if tot <= 0:
            raise MissingFeature("zero_power")
        return float(P[(rr >= e[i]) & (rr < e[i + 1])].sum() / tot)
    return f


for _i in range(3):
    _band(_i)


def glcm_matrix(img, mask, cfg):
    """GLCM 2D fusionada (4 direcciones, distancia d), simétrica y normalizada; solo pares dentro de la máscara."""
    q = _quantize(img[mask].astype(np.float64), cfg)
    Q = np.full(img.shape, -1, dtype=np.int64)
    Q[mask] = q
    Ng, d = cfg["n_bins"], cfg["glcm_distance"]
    Hh, Ww = Q.shape
    M = np.zeros((Ng, Ng))
    for dy, dx in ((0, d), (d, 0), (d, d), (d, -d)):
        if dx >= 0:
            a, b = Q[:Hh - dy, :Ww - dx], Q[dy:, dx:]
        else:
            a, b = Q[:Hh - dy, -dx:], Q[dy:, :Ww + dx]
        ok = (a >= 0) & (b >= 0)
        M += np.bincount((a[ok] * Ng + b[ok]), minlength=Ng * Ng).reshape(Ng, Ng)
    M = M + M.T
    s = M.sum()
    if s == 0:
        raise MissingFeature("no_valid_pairs")
    return M / s


def _glcm_feature(name, definition, equation, fn_of_p, limitation=""):
    @register(name, definition, equation, "1", FeatureKind.DESCRIPTOR, limitation)
    def f(img, mask, cfg):
        p = glcm_matrix(img, mask, cfg)
        i, j = np.indices(p.shape)
        return float(fn_of_p(p, i, j))
    return f


_glcm_feature("glcm_energy", "Energía (ASM) de la GLCM 2D fusionada", "sum p²", lambda p, i, j: (p ** 2).sum())
_glcm_feature("glcm_contrast", "Contraste de la GLCM", "sum (i-j)² p", lambda p, i, j: ((i - j) ** 2 * p).sum())
_glcm_feature("glcm_homogeneity", "Momento de diferencia inversa", "sum p/(1+(i-j)²)", lambda p, i, j: (p / (1 + (i - j) ** 2)).sum())
_glcm_feature("glcm_dissimilarity", "Disimilitud", "sum |i-j| p", lambda p, i, j: (np.abs(i - j) * p).sum())
_glcm_feature("glcm_entropy_bits", "Entropía conjunta", "-sum p log2 p", lambda p, i, j: -(p[p > 0] * np.log2(p[p > 0])).sum())


def _glcm_corr(p, i, j):
    mi, mj = (i * p).sum(), (j * p).sum()
    si, sj = np.sqrt(((i - mi) ** 2 * p).sum()), np.sqrt(((j - mj) ** 2 * p).sum())
    if si == 0 or sj == 0:
        raise MissingFeature("zero_variance")
    return (((i - mi) * (j - mj)) * p).sum() / (si * sj)


_glcm_feature("glcm_correlation", "Correlación de la GLCM", "sum (i-mi)(j-mj)p/(si sj)", _glcm_corr)


def verify_against_reference(name: str, computed: float, reference: float, tolerance: float) -> dict:
    """Hook para cargar valores de referencia (p. ej. IBSI). Un feature solo pasa a VERIFIED_AGAINST_REFERENCE
    con evidencia explícita; el registro nunca se promueve solo."""
    ok = abs(computed - reference) <= tolerance
    return {"feature": name, "computed": computed, "reference": reference, "tolerance": tolerance,
            "status": "VERIFIED_AGAINST_REFERENCE" if ok else "MISMATCH"}


def compute_features(pixels: np.ndarray, mask: np.ndarray, *, region_id: str, domain: str, representation_id: str,
                     source_hash: str, names: Optional[list] = None, config: Optional[dict] = None) -> list:
    cfg = dict(DEFAULT_FEATURE_CONFIG if config is None else config)
    cfg_hash = sha256_json(cfg)
    mask_hash = sha256_array(mask.astype(np.uint8))
    recs = []
    for name in (names or sorted(REGISTRY)):
        d = REGISTRY[name]
        try:
            val, miss = d.fn(pixels, mask, cfg), None
            if not np.isfinite(val):
                val, miss = None, "non_finite"
        except MissingFeature as e:
            val, miss = None, str(e)
        recs.append(FeatureRecord(d.name, d.version, val, d.unit, d.kind, d.definition + " | " + d.equation, cfg_hash,
                                  source_hash, representation_id, domain, region_id, mask_hash, miss, None,
                                  d.limitation or f"válido para el dominio {domain} y la representación {representation_id}",
                                  d.ibsi_status).validate())
    return recs


def feature_vector(records: list) -> dict:
    return {r.name: r.value for r in records}
