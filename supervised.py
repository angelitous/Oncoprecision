"""Segmentación supervisada por píxel (NumPy/SciPy) como comparador reproducible *sin dependencias pesadas*.
Hace de contraparte funcional de B3 / anatomía supervisada; U-Net y nnU-Net entran vía ExternalSegmenterPort.
Las probabilidades NO están calibradas."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import gaussian_filter, uniform_filter
from scipy.optimize import minimize
from scipy.special import logsumexp

from .core import FailClosed


def normalize_region(img: np.ndarray, region: np.ndarray) -> np.ndarray:
    """Normalización robusta usando SOLO los píxeles de la propia imagen (sin estadísticas de cohorte)."""
    v = img[region]
    lo, hi = np.percentile(v, [5, 95])
    return (img.astype(np.float64) - lo) / max(hi - lo, 1e-9)


def pixel_feature_stack(img: np.ndarray, region: np.ndarray, with_coords: bool = False, chest_side: str = "left"):
    z = normalize_region(img, region)
    m = uniform_filter(z, 7)
    f = [z, gaussian_filter(z, 2), gaussian_filter(z, 4),
         np.sqrt(np.clip(uniform_filter(z ** 2, 7) - m ** 2, 0, None)),
         np.hypot(*np.gradient(gaussian_filter(z, 1.5)))]
    names = ["z", "g2", "g4", "local_std", "grad"]
    if with_coords:
        H, W = img.shape
        yy, xx = np.mgrid[0:H, 0:W]
        xn = xx / (W - 1) if chest_side == "left" else 1 - xx / (W - 1)
        f += [xn, yy / (H - 1)]
        names += ["x_from_chest", "y_norm"]
    return np.stack(f, -1), names


class PixelClassifier:
    """Regresión logística multinomial con L2 (L-BFGS)."""

    def __init__(self, n_classes: int, l2: float = 1e-2, max_iter: int = 200):
        self.n_classes, self.l2, self.max_iter = n_classes, l2, max_iter
        self.W: Optional[np.ndarray] = None

    def fit(self, X: np.ndarray, y: np.ndarray):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.hstack([(X - self.mu) / self.sd, np.ones((len(X), 1))])
        K, d = self.n_classes, Z.shape[1]
        Y = np.eye(K)[y]

        def obj(w):
            W = w.reshape(K, d)
            S = Z @ W.T
            lse = logsumexp(S, axis=1)
            loss = -(S[np.arange(len(y)), y] - lse).mean() + 0.5 * self.l2 * (W[:, :-1] ** 2).sum()
            P = np.exp(S - lse[:, None])
            G = ((P - Y).T @ Z) / len(y)
            G[:, :-1] += self.l2 * W[:, :-1]
            return loss, G.ravel()

        r = minimize(obj, np.zeros(K * d), jac=True, method="L-BFGS-B", options={"maxiter": self.max_iter})
        self.W = r.x.reshape(K, d)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        if self.W is None:
            raise FailClosed("Clasificador sin entrenar")
        Z = np.hstack([(X - self.mu) / self.sd, np.ones((len(X), 1))])
        S = Z @ self.W.T
        return np.exp(S - logsumexp(S, axis=1, keepdims=True))


@dataclass
class SegResult:
    proba: np.ndarray        # (K,H,W) no calibrada
    labels: np.ndarray       # (H,W) int; -1 = fuera de región; -2 = incierto
    uncertain_fraction: float


class SupervisedSegmenter:
    """Entrena/aplica un clasificador por píxel dentro de una región. Requiere máscaras de referencia."""

    def __init__(self, n_classes: int, with_coords: bool = False, per_class_pixels: int = 1500, seed: int = 0):
        self.n_classes, self.with_coords, self.per_class, self.seed = n_classes, with_coords, per_class_pixels, seed
        self.clf: Optional[PixelClassifier] = None

    def fit(self, samples: list):
        """samples: [(pixels, region_mask, label_map(int, valores 0..K-1 dentro de region), chest_side)]"""
        if not samples:
            raise FailClosed("Entrenamiento supervisado sin muestras de referencia")
        rng = np.random.default_rng(self.seed)
        Xs, ys = [], []
        for img, region, lab, side in samples:
            F, _ = pixel_feature_stack(img, region, self.with_coords, side)
            for k in range(self.n_classes):
                idx = np.argwhere(region & (lab == k))
                if len(idx) == 0:
                    continue
                pick = idx[rng.choice(len(idx), min(self.per_class, len(idx)), replace=False)]
                Xs.append(F[pick[:, 0], pick[:, 1]])
                ys.append(np.full(len(pick), k))
        self.clf = PixelClassifier(self.n_classes).fit(np.vstack(Xs), np.concatenate(ys))
        return self

    def segment(self, img, region, chest_side="left", tau: float = 0.6) -> SegResult:
        if self.clf is None:
            raise FailClosed("Segmentador sin entrenar")
        F, _ = pixel_feature_stack(img, region, self.with_coords, chest_side)
        idx = np.nonzero(region)
        P = self.clf.predict_proba(F[idx])
        proba = np.zeros((self.n_classes,) + img.shape, np.float32)
        proba[:, idx[0], idx[1]] = P.T
        lab = np.full(img.shape, -1, np.int16)
        lab[idx] = P.argmax(1)
        unc = np.zeros(img.shape, bool)
        unc[idx] = P.max(1) < tau
        lab[unc] = -2
        return SegResult(proba, lab, float(unc[region].mean()))
