"""Descubrimiento de patrones: FCM, k-means, alineación de clusters, atlas por dominio (ajuste solo-train),
estabilidad por remuestreo de pacientes y control negativo.

Patrón matemático != región anatómica != identidad tisular. Los IDs de cluster son permutables."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
from scipy.optimize import linear_sum_assignment

from .contracts import PatternAtlasManifest
from .core import FailClosed, LeakageError, sha256_array, sha256_json


def _sqdist(X, C):
    return np.maximum((X ** 2).sum(1)[:, None] - 2 * X @ C.T + (C ** 2).sum(1)[None, :], 0)


def kmeanspp_init(X, k, rng):
    C = [X[rng.integers(len(X))]]
    for _ in range(1, k):
        d = _sqdist(X, np.array(C)).min(1)
        p = d / d.sum() if d.sum() > 0 else None
        C.append(X[rng.choice(len(X), p=p)])
    return np.array(C)


def kmeans(X, k, seed=0, n_iter=100, n_init=3):
    best = None
    for s in range(n_init):
        rng = np.random.default_rng(seed * 1000 + s)
        C = kmeanspp_init(X, k, rng)
        for _ in range(n_iter):
            lab = _sqdist(X, C).argmin(1)
            Cn = np.array([X[lab == j].mean(0) if (lab == j).any() else C[j] for j in range(k)])
            if np.allclose(Cn, C, atol=1e-7):
                break
            C = Cn
        inertia = float(_sqdist(X, C).min(1).sum())
        if best is None or inertia < best[2]:
            best = (C, lab, inertia)
    return best


@dataclass
class FCMResult:
    centers: np.ndarray
    U: np.ndarray            # (n, c) memberships (NO son probabilidades calibradas)
    objective: float
    n_iter: int
    converged: bool


def fcm_memberships(X, centers, m=2.0):
    D = np.maximum(_sqdist(X, centers), 1e-12)
    inv = D ** (-1.0 / (m - 1.0))
    return inv / inv.sum(1, keepdims=True)


def fcm(X, c, m=2.0, max_iter=150, tol=1e-5, seed=0, init_centers=None,
        membership_hook: Optional[Callable] = None) -> FCMResult:
    X = np.asarray(X, float)
    rng = np.random.default_rng(seed)
    C = np.array(init_centers, float) if init_centers is not None else kmeanspp_init(X, c, rng)
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        U = fcm_memberships(X, C, m)
        if membership_hook is not None:
            U = membership_hook(U)
        Um = U ** m
        Cn = (Um.T @ X) / np.maximum(Um.sum(0)[:, None], 1e-12)
        shift = np.abs(Cn - C).max()
        C = Cn
        if shift < tol:
            converged = True
            break
    U = fcm_memberships(X, C, m)
    if membership_hook is not None:
        U = membership_hook(U)
    obj = float(((U ** m) * np.maximum(_sqdist(X, C), 0)).sum())
    return FCMResult(C, U, obj, it, converged)


def adjusted_rand_index(a, b) -> float:
    a, b = np.asarray(a), np.asarray(b)
    ua, ia = np.unique(a, return_inverse=True)
    ub, ib = np.unique(b, return_inverse=True)
    cont = np.zeros((len(ua), len(ub)))
    np.add.at(cont, (ia, ib), 1)
    comb = lambda x: x * (x - 1) / 2.0
    sum_ij = comb(cont).sum()
    sa, sb = comb(cont.sum(1)).sum(), comb(cont.sum(0)).sum()
    n = comb(len(a))
    exp = sa * sb / n if n else 0
    mx = 0.5 * (sa + sb)
    return float((sum_ij - exp) / (mx - exp)) if mx != exp else 1.0


def align_centers(ref_centers, centers):
    """perm[j] = índice de `centers` asignado al cluster j de `ref_centers` (emparejamiento húngaro)."""
    cost = _sqdist(np.asarray(ref_centers), np.asarray(centers))
    r, c = linear_sum_assignment(cost)
    perm = np.zeros(len(r), int)
    perm[r] = c
    return perm


def relabel_by_overlap(labels_ref, labels):
    ur, un = np.unique(labels_ref), np.unique(labels)
    cont = np.array([[np.sum((labels_ref == i) & (labels == j)) for j in un] for i in ur])
    r, c = linear_sum_assignment(-cont)
    mapping = {int(un[cj]): int(ur[ri]) for ri, cj in zip(r, c)}
    return np.array([mapping.get(int(l), -1) for l in labels]), mapping


@dataclass(frozen=True)
class FitScope:
    partition: str
    source_id: str
    domain: str
    representation_id: str
    patient_ids: tuple


class PatternAtlas:
    """Atlas de patrones con alcance explícito. Ajuste ÚNICAMENTE con la partición train (INV-05)."""

    def __init__(self, method, c, m, seeds, feature_names, scaler_mean, scaler_std, centers, scope: FitScope):
        self.method, self.c, self.m, self.seeds = method, c, m, tuple(seeds)
        self.feature_names = tuple(feature_names)
        self.mean, self.std, self.centers, self.scope = scaler_mean, scaler_std, centers, scope

    @classmethod
    def fit(cls, X_by_patient: dict, feature_names, scope: FitScope, method="fcm", c=3, m=2.0, seed=0, max_pixels=20000):
        if scope.partition != "train":
            raise LeakageError(f"Ajuste de atlas con partición '{scope.partition}': solo 'train' (INV-05)")
        if set(X_by_patient) != set(scope.patient_ids):
            raise LeakageError("Los pacientes usados no coinciden con el alcance declarado")
        X = np.concatenate([X_by_patient[p] for p in sorted(X_by_patient)])
        rng = np.random.default_rng(seed)
        if len(X) > max_pixels:
            X = X[rng.choice(len(X), max_pixels, replace=False)]
        mean, std = X.mean(0), X.std(0) + 1e-9
        Z = (X - mean) / std
        if method == "fcm":
            centers = fcm(Z, c, m, seed=seed).centers
        elif method == "kmeans":
            centers = kmeans(Z, c, seed)[0]
        else:
            raise FailClosed(f"Método no soportado: {method}")
        order = np.argsort(centers[:, 0])   # política: rango de brillo relativo (NO anatómico)
        return cls(method, c, m, (seed,), feature_names, mean, std, centers[order], scope)

    def _check_scope(self, scope: FitScope):
        if (scope.source_id, scope.domain, scope.representation_id) != \
                (self.scope.source_id, self.scope.domain, self.scope.representation_id):
            raise FailClosed("Aplicación de atlas fuera de su alcance (fuente/dominio/representación): "
                             f"atlas={self.scope.source_id}/{self.scope.domain}/{self.scope.representation_id}, "
                             f"datos={scope.source_id}/{scope.domain}/{scope.representation_id}")

    def apply(self, X, scope: FitScope) -> np.ndarray:
        self._check_scope(scope)
        Z = (np.asarray(X, float) - self.mean) / self.std
        return fcm_memberships(Z, self.centers, self.m) if self.method == "fcm" else \
            fcm_memberships(Z, self.centers, 2.0)

    def manifest(self, stability: Optional[dict] = None) -> PatternAtlasManifest:
        s = self.scope
        return PatternAtlasManifest(
            atlas_id="atlas_" + sha256_array(self.centers)[:12], method=self.method, feature_space=self.feature_names,
            config={"c": self.c, "m": self.m}, scaling={"mean": self.mean.tolist(), "std": self.std.tolist()},
            seeds=self.seeds, cluster_order_policy="ascending_center_of_first_feature (relative brightness rank; NON-ANATOMICAL)",
            source_id=s.source_id, domain=s.domain, representation_id=s.representation_id,
            training_cohort_hash=sha256_json(sorted(s.patient_ids)), n_train_patients=len(s.patient_ids),
            reference_status="NONE", stability=stability or {}, version="1", centers_hash=sha256_array(self.centers)).validate()


def pattern_stability(X_by_patient: dict, feature_names, scope: FitScope, c=3, method="fcm", n_boot=20, seed=0,
                      eval_per_patient=150, null=False) -> dict:
    """Estabilidad por remuestreo de PACIENTES. `null=True` permuta cada columna de forma independiente.

    LIMITACIÓN: el control destruye la estructura CONJUNTA pero conserva las distribuciones marginales; si las marginales
    ya son multimodales, el nulo puede seguir siendo estable. Es una condición necesaria, no suficiente, de estructura."""
    rng = np.random.default_rng(seed)
    pats = sorted(X_by_patient)
    data = {p: np.asarray(X_by_patient[p], float).copy() for p in pats}
    if null:
        pooled = np.concatenate([data[p] for p in pats])
        for j in range(pooled.shape[1]):
            pooled[:, j] = rng.permutation(pooled[:, j])
        i = 0
        for p in pats:
            n = len(data[p])
            data[p] = pooled[i:i + n]
            i += n
    ref = PatternAtlas.fit(data, feature_names, scope, method, c, seed=seed)
    E = np.concatenate([data[p][rng.choice(len(data[p]), min(eval_per_patient, len(data[p])), replace=False)] for p in pats])
    ref_lab = ref.apply(E, scope).argmax(1)
    aris, jacc = [], []
    for b in range(n_boot):
        pick = rng.choice(len(pats), len(pats), replace=True)
        # pacientes duplicados se modelan como claves distintas con los mismos datos
        boot = {f"{pats[i]}#{k}": data[pats[i]] for k, i in enumerate(pick)}
        bscope = FitScope("train", scope.source_id, scope.domain, scope.representation_id, tuple(sorted(boot)))
        atlas = PatternAtlas.fit(boot, feature_names, bscope, method, c, seed=seed + 1 + b)
        lab = atlas.apply(E, scope.__class__("train", scope.source_id, scope.domain, scope.representation_id, ())).argmax(1)
        aris.append(adjusted_rand_index(ref_lab, lab))
        rel, _ = relabel_by_overlap(ref_lab, lab)
        jacc.append(float(np.mean([(np.sum((ref_lab == k) & (rel == k)) / max(1, np.sum((ref_lab == k) | (rel == k))))
                                   for k in range(c)])))
    aris = np.array(aris)
    return {"ari_mean": float(aris.mean()), "ari_lo": float(np.percentile(aris, 2.5)), "ari_hi": float(np.percentile(aris, 97.5)),
            "jaccard_mean": float(np.mean(jacc)), "n_boot": n_boot, "null": null, "c": c, "method": method}


def structure_exceeds_null(real: dict, null: dict, margin: float) -> bool:
    """Decisión pre-especificada: el límite inferior de la estabilidad real debe superar el superior del nulo + margen."""
    return bool(real["ari_lo"] > null["ari_hi"] + margin)
