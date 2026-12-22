"""Línea II: detección y localización de CAMPO COMPLETO (baseline raw + variantes guiadas por Línea I).

Reglas: (1) la imagen completa siempre entra al detector; el ROI/patrones solo aportan *canales auxiliares*;
(2) entrenamiento con mapa de supervisión (el área sin cobertura se IGNORA, nunca es background);
(3) canal auxiliar inválido/fuera de alcance => regreso a raw (fallback);
(4) todo teselado conserva transformaciones de coordenadas reversibles.
El detector de producción de OncoPrecision (Faster R-CNN FPN) se conecta como adaptador de `DetectorPort`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol

import numpy as np
from scipy.ndimage import distance_transform_edt, gaussian_laplace, maximum_filter

from .annotations import supervision_map
from .contracts import AnnotationCoverageRecord, BoxAnnotation
from .core import FailClosed, sha256_array, sha256_json
from .supervised import PixelClassifier, normalize_region

CHANNEL_SETS = ("A0", "A1", "A2", "A3", "A4")


@dataclass(frozen=True)
class DetectionConfig:
    sigmas: tuple = (2.0, 3.0, 4.5, 6.5, 9.0)
    k_thresh: float = 3.0
    max_candidates: int = 250
    nms_center_factor: float = 0.6
    box_radius_factor: float = 1.5
    neg_to_pos_ratio: int = 8
    l2: float = 1e-2
    status: str = "UNVALIDATED_PROJECT_CONFIG"


@dataclass
class AuxChannels:
    """Salidas de Línea I usadas como contexto (no como filtro). `in_scope=False` fuerza fallback a raw."""
    breast_mask: Optional[np.ndarray] = None
    pectoral_mask: Optional[np.ndarray] = None
    pattern_memberships: Optional[np.ndarray] = None       # (c,H,W) del atlas del dominio
    composition_memberships: Optional[np.ndarray] = None   # (c,H,W) BCQE
    in_scope: bool = True
    scope_tag: str = ""


@dataclass
class DetItem:
    image_id: str
    patient_id: str
    view: str
    pixels: np.ndarray
    valid: np.ndarray
    boxes: list = field(default_factory=list)
    coverage: Optional[AnnotationCoverageRecord] = None
    aux: Optional[AuxChannels] = None
    purpose: str = "DETECTION"
    cache: dict = field(default_factory=dict, repr=False)


@dataclass
class Detection:
    image_id: str
    box: tuple
    score: float
    scale_sigma: float
    view: str
    model_version: str
    channel_set: str
    fallback_used: bool
    context_region: str
    coordinate_frame_hash: str
    uncertainty: Optional[dict] = None


class DetectorPort(Protocol):
    def fit(self, items: list) -> "DetectorPort": ...
    def detect(self, item: DetItem) -> list: ...


# ------------------------------------------------------------------ teselado reversible
@dataclass(frozen=True)
class CoordTransform:
    x_off: int
    y_off: int
    scale: float = 1.0

    def to_original(self, box: tuple) -> tuple:
        x0, y0, x1, y1 = box
        s = self.scale
        return (x0 * s + self.x_off, y0 * s + self.y_off, x1 * s + self.x_off, y1 * s + self.y_off)

    def to_tile(self, box: tuple) -> tuple:
        x0, y0, x1, y1 = box
        s = self.scale
        return ((x0 - self.x_off) / s, (y0 - self.y_off) / s, (x1 - self.x_off) / s, (y1 - self.y_off) / s)


def tile_origins(n: int, tile: int, stride: int) -> list:
    if tile >= n:
        return [0]
    o = list(range(0, n - tile + 1, stride))
    if o[-1] != n - tile:
        o.append(n - tile)   # última tesela alineada al borde: nada queda fuera
    return o


def tile_image(img: np.ndarray, tile: int = 96, stride: int = 64):
    H, W = img.shape
    return [(img[y:y + tile, x:x + tile], CoordTransform(x, y)) for y in tile_origins(H, tile, stride)
            for x in tile_origins(W, tile, stride)]


# ------------------------------------------------------------------ candidatos
def log_candidates(z: np.ndarray, valid: np.ndarray, cfg: DetectionConfig) -> list:
    """Candidatos de blob multi-escala sobre TODO el campo válido (el padding es lo único excluido)."""
    resp = np.stack([-(s ** 2) * gaussian_laplace(z, s) for s in cfg.sigmas])
    thr = np.array([cfg.k_thresh * 1.4826 * np.median(np.abs(r[valid] - np.median(r[valid]))) for r in resp])
    mx = maximum_filter(resp, size=(3, 7, 7), mode="nearest")
    peaks = (resp == mx) & (resp > thr[:, None, None]) & valid[None]
    si, ys, xs = np.nonzero(peaks)
    vals = resp[si, ys, xs]
    order = np.argsort(-vals)[:cfg.max_candidates]
    return [(int(ys[i]), int(xs[i]), float(cfg.sigmas[si[i]]), float(vals[i])) for i in order]


def _disk_annulus(shape, y, x, r):
    R = int(np.ceil(2.6 * r))
    y0, y1, x0, x1 = max(0, y - R), min(shape[0], y + R + 1), max(0, x - R), min(shape[1], x + R + 1)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.hypot(yy - y, xx - x)
    return (slice(y0, y1), slice(x0, x1)), d <= r, (d > 1.5 * r) & (d <= 2.5 * r)


def _channel_features(item_aux, y, x, sl, disk, ann, channel_set, edt_norm, shape):
    f = []
    if channel_set in ("A1", "A4"):
        b = item_aux.breast_mask
        f += [float(b[y, x]), float(edt_norm[y, x])]
        f.append(float(item_aux.pectoral_mask[y, x]) if item_aux.pectoral_mask is not None else 0.0)
    if channel_set in ("A2", "A4"):
        P = item_aux.pattern_memberships
        f += [float(P[k][sl][disk].mean()) for k in range(P.shape[0])]
        f += [float(P[k][sl][disk].mean() - P[k][sl][ann].mean()) if ann.any() else 0.0 for k in range(P.shape[0])]
    if channel_set in ("A3", "A4"):
        Cm = item_aux.composition_memberships
        f += [float(Cm[k][sl][disk].mean()) for k in range(Cm.shape[0])]
    return f


def _poly2(X: np.ndarray) -> np.ndarray:
    """Expansión cuadrática sin dependencias: productos entre las 9 características base y entre cada canal
    auxiliar y (respuesta LoG, contraste, intensidad central)."""
    n = X.shape[1]
    nb = min(n, 9)
    cols = [X] + [(X[:, i] * X[:, j])[:, None] for i in range(nb) for j in range(i, nb)]
    cols += [(X[:, a] * X[:, b])[:, None] for a in range(nb, n) for b in (0, 2, 5)]
    return np.hstack(cols)


def _base_rows(item: DetItem, cands: list, z: np.ndarray) -> np.ndarray:
    key = ("base", len(cands))
    if key in item.cache:
        return item.cache[key]
    rows = []
    for (y, x, s, r) in cands:
        rad = np.sqrt(2) * s
        sl, disk, ann = _disk_annulus(z.shape, y, x, rad)
        zz = z[sl]
        d_mean = zz[disk].mean()
        a_mean = zz[ann].mean() if ann.any() else d_mean
        a_std = zz[ann].std() if ann.any() else 0.0
        contrast = d_mean - a_mean
        rows.append([r, np.log(s), contrast, a_std, zz[disk].std(), z[y, x],
                     contrast / (a_std + 0.05), r / (a_std + 0.05), (contrast / (a_std + 0.05)) * np.log(s)])
    item.cache[key] = np.array(rows, float).reshape(len(cands), -1)
    return item.cache[key]


def candidate_matrix(item: DetItem, cands: list, z: np.ndarray, channel_set: str, cfg: DetectionConfig):
    aux = item.aux
    edt_norm = None
    if channel_set in ("A1", "A4"):
        e = distance_transform_edt(aux.breast_mask)
        edt_norm = e / max(e.max(), 1.0)
    base = _base_rows(item, cands, z)
    if channel_set == "A0":
        return _poly2(base)
    X = []
    for i, (y, x, s, r) in enumerate(cands):
        rad = np.sqrt(2) * s
        sl, disk, ann = _disk_annulus(z.shape, y, x, rad)
        X.append(list(base[i]) + _channel_features(aux, y, x, sl, disk, ann, channel_set, edt_norm, z.shape))
    X = np.array(X, float).reshape(len(cands), -1)
    return _poly2(X)


def _aux_valid(aux: Optional[AuxChannels], channel_set: str, shape: tuple) -> bool:
    if channel_set == "A0":
        return True
    if aux is None or not aux.in_scope:
        return False
    need = {"A1": ("breast_mask",), "A2": ("pattern_memberships",), "A3": ("composition_memberships",),
            "A4": ("breast_mask", "pattern_memberships", "composition_memberships")}[channel_set]
    for n in need:
        a = getattr(aux, n)
        if a is None or a.shape[-2:] != shape or not np.isfinite(a).all():
            return False
    return True


class FullFieldDetector:
    """Baseline raw (A0) o guiado (A1–A4) con fallback explícito a raw."""

    def __init__(self, channel_set: str = "A0", seed: int = 0, cfg: Optional[DetectionConfig] = None,
                 scope_tag: str = ""):
        if channel_set not in CHANNEL_SETS:
            raise FailClosed(f"channel_set inválido: {channel_set}")
        self.channel_set, self.seed, self.cfg, self.scope_tag = channel_set, seed, cfg or DetectionConfig(), scope_tag
        self.raw_clf: Optional[PixelClassifier] = None
        self.guided_clf: Optional[PixelClassifier] = None
        self.model_version = ""

    # -------------------------------------------------------------- entrenamiento
    def _collect(self, items, channel_set):
        rng = np.random.default_rng(self.seed)
        Xs, ys = [], []
        for it in items:
            if it.purpose != "DETECTION":
                raise FailClosed(f"Imagen {it.image_id} con propósito '{it.purpose}': prohibida para el detector (aislamiento)")
            if it.coverage is None:
                raise FailClosed(f"Imagen {it.image_id} sin registro de cobertura de anotación (INV-03)")
            if not _aux_valid(it.aux, channel_set, it.pixels.shape):
                raise FailClosed(f"Imagen {it.image_id} sin canales auxiliares válidos para {channel_set}")
            z, cands = self._z_cands(it)
            if not cands:
                continue
            sup = supervision_map(it.coverage, it.boxes)
            X = candidate_matrix(it, cands, z, channel_set, self.cfg)
            lab = np.array([sup[y, x] for (y, x, _s, _r) in cands])
            keep = lab >= 0                      # -1 (sin cobertura) NO entra al entrenamiento
            Xs.append(X[keep])
            ys.append(lab[keep])
        if not Xs:
            raise FailClosed("Sin candidatos de entrenamiento")
        X, y = np.vstack(Xs), np.concatenate(ys).astype(int)
        pos, neg = np.nonzero(y == 1)[0], np.nonzero(y == 0)[0]
        if len(pos) < 5:
            raise FailClosed(f"Muy pocos positivos de entrenamiento ({len(pos)})")
        if len(neg) == 0:
            raise FailClosed("Sin negativos CONOCIDOS: la cobertura declarada no permite supervisión negativa "
                             "(las regiones sin cobertura no se usan como background)")
        if len(neg) > self.cfg.neg_to_pos_ratio * len(pos):
            neg = rng.choice(neg, self.cfg.neg_to_pos_ratio * len(pos), replace=False)
        idx = np.concatenate([pos, neg])
        return X[idx], y[idx]

    def fit(self, items: list) -> "FullFieldDetector":
        X, y = self._collect(items, "A0")
        self.raw_clf = PixelClassifier(2, l2=self.cfg.l2).fit(X, y)
        if self.channel_set != "A0":
            Xg, yg = self._collect(items, self.channel_set)
            self.guided_clf = PixelClassifier(2, l2=self.cfg.l2).fit(Xg, yg)
        w = [self.raw_clf.W] + ([self.guided_clf.W] if self.guided_clf else [])
        self.model_version = sha256_json([self.channel_set, self.cfg, [sha256_array(a) for a in w]])[:12]
        return self

    def _z_cands(self, item: DetItem):
        if "zc" not in item.cache:
            z = normalize_region(item.pixels, item.valid)
            item.cache["zc"] = (z, log_candidates(z, item.valid, self.cfg))
        return item.cache["zc"]

    # -------------------------------------------------------------- inferencia
    def detect(self, item: DetItem) -> list:
        if self.raw_clf is None:
            raise FailClosed("Detector sin entrenar")
        H, W = item.pixels.shape
        use_guided = self.channel_set != "A0" and _aux_valid(item.aux, self.channel_set, (H, W)) \
            and (item.aux.scope_tag == self.scope_tag if item.aux else False)
        cs = self.channel_set if use_guided else "A0"
        clf = self.guided_clf if use_guided else self.raw_clf
        z, cands = self._z_cands(item)                          # campo completo
        if not cands:
            return []
        X = candidate_matrix(item, cands, z, cs, self.cfg)
        sc = clf.predict_proba(X)[:, 1]
        frame = sha256_json([item.image_id, H, W])[:12]
        dets = []
        for (y, x, s, _r), p in sorted(zip(cands, sc), key=lambda t: -t[1]):
            rad = self.cfg.box_radius_factor * np.sqrt(2) * s
            if any(np.hypot(y - d[0], x - d[1]) < self.cfg.nms_center_factor * (rad + d[2]) for d in
                   [(dd[4], dd[5], dd[6]) for dd in []]):
                continue
            dets.append((float(p), y, x, rad, s))
        kept = []
        for p, y, x, rad, s in dets:
            if any(np.hypot(y - ky, x - kx) < self.cfg.nms_center_factor * (rad + kr) for _p, ky, kx, kr, _s in kept):
                continue
            kept.append((p, y, x, rad, s))
        ctx = lambda y, x: ("unknown" if item.aux is None or item.aux.breast_mask is None else
                            ("in_breast" if item.aux.breast_mask[y, x] else "outside_breast"))
        return [Detection(item.image_id, (max(0.0, x - rad), max(0.0, y - rad), min(float(W), x + rad), min(float(H), y + rad)),
                          p, s, item.view, self.model_version, cs, (self.channel_set != "A0" and not use_guided), ctx(y, x), frame)
                for p, y, x, rad, s in kept]

    def detect_tiled(self, item: DetItem, tile: int = 96, stride: int = 64) -> list:
        """Inferencia por teselas con normalización GLOBAL, coordenadas reversibles y fusión NMS."""
        H, W = item.pixels.shape
        z = normalize_region(item.pixels, item.valid)
        use_guided = self.channel_set != "A0" and _aux_valid(item.aux, self.channel_set, (H, W))
        cs = self.channel_set if use_guided else "A0"
        clf = self.guided_clf if use_guided else self.raw_clf
        pool = []
        for _t, tr in tile_image(z, tile, stride):
            th, tw = _t.shape
            tv = item.valid[tr.y_off:tr.y_off + th, tr.x_off:tr.x_off + tw]
            if tv.sum() == 0:
                continue
            for (y, x, s, r) in log_candidates(_t, tv, self.cfg):
                # descarta picos pegados al borde artificial de la tesela (si la tesela no toca el borde real)
                m = int(np.ceil(2 * np.sqrt(2) * s))
                if (y < m and tr.y_off > 0) or (x < m and tr.x_off > 0) or (y >= th - m and tr.y_off + th < H) \
                        or (x >= tw - m and tr.x_off + tw < W):
                    continue
                pool.append((y + tr.y_off, x + tr.x_off, s, r))
        if not pool:
            return []
        pool = sorted(set(pool), key=lambda c: -c[3])[:self.cfg.max_candidates]
        X = candidate_matrix(item, pool, z, cs, self.cfg)
        sc = clf.predict_proba(X)[:, 1]
        frame = sha256_json([item.image_id, H, W])[:12]
        kept = []
        for p, (y, x, s, _r) in sorted(zip(sc, pool), key=lambda t: -t[0]):
            rad = self.cfg.box_radius_factor * np.sqrt(2) * s
            if any(np.hypot(y - ky, x - kx) < self.cfg.nms_center_factor * (rad + kr) for _p, ky, kx, kr, _s in kept):
                continue
            kept.append((float(p), y, x, rad, s))
        return [Detection(item.image_id, (max(0.0, x - r), max(0.0, y - r), min(float(W), x + r), min(float(H), y + r)), p, s,
                          item.view, self.model_version, cs, False, "unknown", frame) for p, y, x, r, s in kept]
