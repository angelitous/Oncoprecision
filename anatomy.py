"""Inteligencia anatómica (L1.3): ROI candidato heurístico (PROTOTIPO), pectoral MLO, métricas de
segmentación y prueba de contención de hallazgos. Coordenadas siempre en el marco de la imagen original.

El ROI heurístico es un *candidato experimental*, no una máscara anatómica validada.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import (binary_closing, binary_erosion, binary_fill_holes, binary_opening,
                           distance_transform_edt, gaussian_filter, label)
from scipy.spatial import ConvexHull, Delaunay


def multi_otsu(values: np.ndarray, nbins: int = 96):
    """Dos umbrales de Otsu (3 clases) por búsqueda exhaustiva sobre el histograma."""
    hist, edges = np.histogram(values, bins=nbins)
    p = hist / max(1, hist.sum())
    c = (edges[:-1] + edges[1:]) / 2
    P, M = np.cumsum(p), np.cumsum(p * c)
    mt = M[-1]
    best, bi, bj = -1.0, 1, 2
    for i in range(1, nbins - 1):
        j = np.arange(i + 1, nbins)
        w0, m0 = P[i - 1], M[i - 1]
        w1, m1 = P[j - 1] - w0, M[j - 1] - m0
        w2, m2 = 1 - P[j - 1], mt - M[j - 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            var = np.where((w1 > 0) & (w2 > 0) & (w0 > 0),
                           m0 ** 2 / w0 + m1 ** 2 / np.where(w1 > 0, w1, 1) + m2 ** 2 / np.where(w2 > 0, w2, 1), -1)
        k = int(np.argmax(var))
        if var[k] > best:
            best, bi, bj = float(var[k]), i, int(j[k])
    return float(edges[bi]), float(edges[bj])


def largest_component(mask: np.ndarray) -> np.ndarray:
    lab, n = label(mask)
    if n == 0:
        return mask
    sizes = np.bincount(lab.ravel())[1:]
    return lab == (1 + int(np.argmax(sizes)))


@dataclass
class ROIResult:
    mask: np.ndarray                  # región de tejido (mama + pectoral si existe)
    t_low: float
    t_high: float
    flags: list = field(default_factory=list)
    status: str = "PROTOTYPE_HEURISTIC_NOT_VALIDATED"

    @property
    def area_fraction(self) -> float:
        return float(self.mask.mean())


def _morph_edge_safe(m: np.ndarray, iterations: int = 2) -> np.ndarray:
    """Apertura+cierre sin erosionar el borde de la imagen (replica el borde antes de operar)."""
    k = iterations + 1
    p = np.pad(m, k, mode="edge")
    p = binary_closing(binary_opening(p, iterations=iterations), iterations=iterations)
    return p[k:-k, k:-k]


def breast_roi_candidate(img: np.ndarray, valid: np.ndarray, sigma: float = 2.0) -> ROIResult:
    s = gaussian_filter(img.astype(np.float64), sigma)
    t_low, t_high = multi_otsu(s[valid])
    m = (s > t_low) & valid
    m = _morph_edge_safe(m, 2) & valid
    m = binary_fill_holes(largest_component(m))
    flags = []
    if m.sum() == 0:
        flags.append("EMPTY_ROI")
    if m.mean() > 0.9:
        flags.append("ROI_COVERS_NEARLY_ALL_IMAGE")
    return ROIResult(m, t_low, t_high, flags)


def convex_hull_mask(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    if len(ys) < 4:
        return mask
    pts = np.column_stack([xs, ys])
    hull = ConvexHull(pts)
    tri = Delaunay(pts[hull.vertices])
    yy, xx = np.mgrid[0:mask.shape[0], 0:mask.shape[1]]
    return tri.find_simplex(np.column_stack([xx.ravel(), yy.ravel()])).reshape(mask.shape) >= 0


def chest_side(roi: np.ndarray) -> str:
    return "left" if roi[:, 0].mean() >= roi[:, -1].mean() else "right"


def pectoral_candidate_mlo(img: np.ndarray, roi: ROIResult, view: str, sigma: float = 2.0) -> np.ndarray:
    if view != "MLO":
        return np.zeros(img.shape, bool)
    H, W = img.shape
    side = chest_side(roi.mask)
    s = gaussian_filter(img.astype(np.float64), sigma)
    cand = roi.mask & (s > roi.t_high)
    yy, xx = np.mgrid[0:H, 0:W]
    d_chest = xx if side == "left" else (W - 1 - xx)
    cand &= (yy < 0.65 * H) & (d_chest < 0.6 * W)
    lab, n = label(cand)
    keep = np.zeros_like(cand)
    for i in range(1, n + 1):
        comp = lab == i
        touches_top = comp[0, :].any()
        touches_chest = comp[:, 0].any() if side == "left" else comp[:, -1].any()
        if touches_top and touches_chest and comp.sum() > 0.01 * H * W:
            keep |= comp
    return convex_hull_mask(keep) & roi.mask if keep.any() else keep


# ------------------------------------------------------------------ métricas
def dice(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a.astype(bool), b.astype(bool)
    den = a.sum() + b.sum()
    return 1.0 if den == 0 else float(2 * (a & b).sum() / den)


def iou(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a.astype(bool), b.astype(bool)
    u = (a | b).sum()
    return 1.0 if u == 0 else float((a & b).sum() / u)


def _surface(m):
    return m & ~binary_erosion(m)


def hd95(a: np.ndarray, b: np.ndarray, spacing: float = 1.0) -> float:
    """Distancia de Hausdorff percentil 95 (en píxeles × spacing; spacing=1 => px)."""
    a, b = a.astype(bool), b.astype(bool)
    if not a.any() or not b.any():
        return float("inf")
    sa, sb = _surface(a), _surface(b)
    da, db = distance_transform_edt(~sb), distance_transform_edt(~sa)
    return float(np.percentile(np.concatenate([da[sa], db[sb]]), 95) * spacing)


def box_containment(mask: np.ndarray, boxes: list, mode: str = "center", frac: float = 0.5) -> dict:
    """Fracción de cajas de referencia contenidas en `mask`. Prueba NECESARIA (no suficiente) de que un ROI
    no excluye hallazgos."""
    res = []
    for b in boxes:
        if mode == "center":
            cx, cy = b.center
            ok = bool(mask[min(mask.shape[0] - 1, int(cy)), min(mask.shape[1] - 1, int(cx))])
            f = float(ok)
        elif mode == "area_fraction":
            reg = mask[int(b.y0):int(np.ceil(b.y1)), int(b.x0):int(np.ceil(b.x1))]
            f = float(reg.mean()) if reg.size else 0.0
            ok = f >= frac
        else:
            raise ValueError(mode)
        res.append({"image_id": b.image_id, "label": b.label, "contained": ok, "inside_fraction": f})
    n = len(res)
    return {"n_boxes": n, "fraction_contained": (sum(r["contained"] for r in res) / n) if n else float("nan"),
            "per_box": res, "mode": mode}


class ExternalSegmenterPort:
    """Puerto para U-Net / nnU-Net (extra `training` del repositorio). No se implementa aquí:
    un adaptador debe declarar manifiesto de máscaras, protocolo congelado, split por paciente y test sellado."""

    def fit(self, *a, **k):  # pragma: no cover
        raise NotImplementedError("Adaptador externo requerido (U-Net/nnU-Net)")
