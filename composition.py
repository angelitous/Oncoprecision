"""BCQE: composición mamaria. B0 (FCM intensidad), B1 (FCM multi-característica), B2 (regularización espacial),
B3 (supervisado, requiere máscaras tisulares). Los clusters NO tienen identidad tisular sin una referencia.
Los memberships NO son probabilidades calibradas ni verdad histológica. Los píxeles inciertos se conservan."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.ndimage import uniform_filter
from scipy.optimize import linear_sum_assignment
from scipy.stats import spearmanr

from .core import FailClosed
from .patterns import fcm
from .supervised import SegResult, SupervisedSegmenter, pixel_feature_stack

UNCERTAIN, OUTSIDE = -2, -1


@dataclass
class BCQEResult:
    variant: str
    memberships: np.ndarray        # (c,H,W) float32, 0 fuera de la máscara
    hard: np.ndarray               # (H,W) int8: -1 fuera, -2 incierto, 0..c-1 = rango de brillo relativo
    centers: np.ndarray
    quantities: dict
    objective: float
    converged: bool
    config: dict
    feature_names: tuple
    identity_status: str = "NON_ANATOMICAL_PATTERN"
    notes: tuple = ("memberships != probabilidades calibradas", "rank 0 = patrón relativamente más oscuro; no es tejido adiposo",
                    "sin referencia tisular no hay identidad anatómica")


def bcqe(img: np.ndarray, breast: np.ndarray, variant: str = "B0", c: int = 3, m: float = 2.0, uncertain_tau: float = 0.5,
         alpha: float = 0.5, seed: int = 0, max_pixels: int = 30000) -> BCQEResult:
    if breast.sum() < 200:
        raise FailClosed("Región mamaria demasiado pequeña para BCQE")
    stack, names = pixel_feature_stack(img, breast)
    ys, xs = np.nonzero(breast)
    if variant == "B0":
        X, names = stack[ys, xs][:, :1], names[:1]
    elif variant in ("B1", "B2"):
        X = stack[ys, xs]
    else:
        raise FailClosed(f"Variante no soportada aquí: {variant} (B3 usa bcqe_b3)")
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Xz = (X - mu) / sd
    hook = None
    if variant == "B2":
        mf = breast.astype(float)
        den = uniform_filter(mf, 5) + 1e-9

        def hook(U):
            maps = np.zeros((c,) + breast.shape)
            maps[:, ys, xs] = U.T
            sm = np.stack([uniform_filter(maps[k] * mf, 5) / den for k in range(c)])
            U2 = (1 - alpha) * U + alpha * sm[:, ys, xs].T
            return U2 / U2.sum(1, keepdims=True)
    rng = np.random.default_rng(seed)
    fit_idx = rng.choice(len(Xz), min(max_pixels, len(Xz)), replace=False)
    res = fcm(Xz[fit_idx], c, m, seed=seed, membership_hook=None)
    # aplicar centros a todos los píxeles (con hook espacial si B2 -> iteración completa)
    if variant == "B2":
        res = fcm(Xz, c, m, seed=seed, membership_hook=hook, max_iter=60)
        U = res.U
    else:
        from .patterns import fcm_memberships
        U = fcm_memberships(Xz, res.centers, m)
    order = np.argsort(res.centers[:, 0])        # rango de brillo relativo
    U = U[:, order]
    centers = res.centers[order] * sd + mu
    maps = np.zeros((c,) + breast.shape, np.float32)
    maps[:, ys, xs] = U.T
    hard = np.full(breast.shape, OUTSIDE, np.int8)
    hard[ys, xs] = U.argmax(1)
    unc = U.max(1) < uncertain_tau
    hard[ys[unc], xs[unc]] = UNCERTAIN
    n = len(ys)
    q = {f"area_fraction_rank{k}": float((hard == k).sum() / n) for k in range(c)}
    q["uncertain_fraction"] = float(unc.mean())
    q["pattern_brightness_index"] = float((U * (np.arange(c) / (c - 1))[None, :]).sum(1).mean())
    return BCQEResult(variant, maps, hard, centers, q, res.objective, res.converged,
                      {"c": c, "m": m, "uncertain_tau": uncertain_tau, "alpha": alpha if variant == "B2" else None,
                       "seed": seed, "status": "UNVALIDATED_PROJECT_CONFIG"}, tuple(names))


def bcqe_b3_fit(samples: list, seed: int = 0) -> SupervisedSegmenter:
    """B3: segmentación supervisada de tejido. samples: [(pixels, breast_mask, tissue_labels(0 adiposo,1 fibroglandular), 'left')].
    Solo debe invocarse si la ruta TISSUE_SEG está READY (máscaras expertas + protocolo + split)."""
    return SupervisedSegmenter(2, with_coords=False, seed=seed).fit(samples)


def align_clusters_to_tissue(hard: np.ndarray, tissue: np.ndarray, region: np.ndarray, class_ids=(1, 2)) -> dict:
    """Asignación húngara cluster->clase tisular. SOLO con referencia tisular; devuelve Dice por clase."""
    ks = sorted(int(k) for k in np.unique(hard[region & (hard >= 0)]))
    cont = np.array([[np.sum((hard == k) & (tissue == t) & region) for t in class_ids] for k in ks])
    r, c = linear_sum_assignment(-cont)
    mapping = {ks[i]: class_ids[j] for i, j in zip(r, c)}
    out = {}
    for k, t in mapping.items():
        a, b = (hard == k) & region, (tissue == t) & region
        out[t] = float(2 * (a & b).sum() / max(1, a.sum() + b.sum()))
    return {"mapping": mapping, "dice_by_class": out}


# ------------------------------------------------------------------ acuerdo con densidad de lector
def weighted_kappa(a, b, k: int = 4) -> float:
    a, b = np.asarray(a, int) - 1, np.asarray(b, int) - 1
    O = np.zeros((k, k))
    np.add.at(O, (a, b), 1)
    W = np.array([[(i - j) ** 2 for j in range(k)] for i in range(k)], float) / (k - 1) ** 2
    E = np.outer(O.sum(1), O.sum(0)) / O.sum()
    return float(1 - (W * O).sum() / (W * E).sum()) if (W * E).sum() > 0 else float("nan")


def apply_cuts(scores, cuts):
    return 1 + np.searchsorted(np.sort(cuts), scores, side="right")


def fit_ordinal_cuts(scores, categories, k: int = 4, passes: int = 3) -> np.ndarray:
    """Cortes de score->categoría ajustados SOLO con train maximizando kappa ponderado."""
    s = np.asarray(scores, float)
    cuts = np.quantile(s, np.linspace(0, 1, k + 1)[1:-1])
    cand = np.unique((np.sort(s)[1:] + np.sort(s)[:-1]) / 2)
    for _ in range(passes):
        for i in range(k - 1):
            best, bv = weighted_kappa(categories, apply_cuts(s, cuts), k), cuts[i]
            for v in cand:
                t = cuts.copy()
                t[i] = v
                kv = weighted_kappa(categories, apply_cuts(s, t), k)
                if kv > best:
                    best, bv = kv, v
            cuts[i] = bv
    return np.sort(cuts)


def density_agreement(scores_train, cats_train, scores_eval, cats_eval, k: int = 4) -> dict:
    cuts = fit_ordinal_cuts(scores_train, cats_train, k)
    pred = apply_cuts(np.asarray(scores_eval, float), cuts)
    rho = spearmanr(scores_eval, cats_eval)
    return {"cuts": cuts.tolist(), "weighted_kappa": weighted_kappa(cats_eval, pred, k),
            "spearman_rho": float(rho.statistic), "spearman_p": float(rho.pvalue), "n_eval": len(cats_eval),
            "interpretation": "ASOCIACIÓN con densidad reportada por lector; no es exactitud tisular ni histológica"}
