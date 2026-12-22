"""Evaluación: matching, FROC, sensibilidad por lesión/paciente/estrato, bootstrap por PACIENTE,
comparación pareada, calibración (Brier/ECE) y riesgo–cobertura.

Los FP solo se cuentan dentro del área con cobertura de referencia suficiente (INV-03)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from .core import ContractViolation
from .stability import cluster_bootstrap


def box_iou(a, b) -> float:
    ix0, iy0, ix1, iy1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


@dataclass
class ImageResult:
    image_id: str
    patient_id: str
    n_gt: int
    gt_boxes: list
    gt_labels: list
    tp_scores: list                    # por GT: mejor score que lo detecta (None si no)
    fp_scores: list                    # FP válidos (dentro del área con cobertura)
    n_unadjudicated: int = 0           # detecciones sin match fuera del área cubierta (no son FP)
    fp_valid: bool = True
    det_labels: list = field(default_factory=list)   # [(score, 1=TP | 0=FP)] solo detecciones adjudicables


def hit(det_box, gt_box, criterion: str) -> bool:
    if criterion == "center_in_box":
        cx, cy = (det_box[0] + det_box[2]) / 2, (det_box[1] + det_box[3]) / 2
        return gt_box[0] <= cx < gt_box[2] and gt_box[1] <= cy < gt_box[3]
    if criterion.startswith("iou>="):
        return box_iou(det_box, gt_box) >= float(criterion.split(">=")[1])
    raise ContractViolation(f"Criterio de acierto desconocido: {criterion}")


def match_image(image_id, patient_id, dets, gts, eligible: Optional[np.ndarray], criterion="center_in_box") -> ImageResult:
    gt_boxes = [(g.x0, g.y0, g.x1, g.y1) for g in gts]
    tp = [None] * len(gt_boxes)
    fps, unadj, dl = [], 0, []
    for d in sorted(dets, key=lambda d: -d.score):
        hits = [i for i, gb in enumerate(gt_boxes) if hit(d.box, gb, criterion)]
        free = [i for i in hits if tp[i] is None]
        if free:
            tp[free[0]] = d.score
            dl.append((d.score, 1))
        elif hits:
            continue                                     # duplicado sobre lesión ya detectada: se ignora
        else:
            cx, cy = int((d.box[0] + d.box[2]) / 2), int((d.box[1] + d.box[3]) / 2)
            if eligible is not None and eligible[min(cy, eligible.shape[0] - 1), min(cx, eligible.shape[1] - 1)]:
                fps.append(d.score)
                dl.append((d.score, 0))
            else:
                unadj += 1
    return ImageResult(image_id, patient_id, len(gt_boxes), gt_boxes, [g.label for g in gts], tp, fps, unadj,
                       fp_valid=eligible is not None and bool(eligible.any()), det_labels=dl)


def froc_points(results: list):
    """Curva FROC vectorizada: [(FP/imagen, sensibilidad por lesión, umbral)]."""
    tp = np.sort(np.array([t for r in results for t in r.tp_scores if t is not None], float))
    fp = np.sort(np.array([t for r in results for t in r.fp_scores], float))
    n_gt = sum(r.n_gt for r in results)
    n_img = max(1, len(results))
    ths = np.unique(np.concatenate([tp, fp]))[::-1]
    tp_ge = len(tp) - np.searchsorted(tp, ths, side="left")
    fp_ge = len(fp) - np.searchsorted(fp, ths, side="left")
    pts = [(0.0, 0.0, float("inf"))]
    pts += [(float(f) / n_img, float(t) / n_gt if n_gt else float("nan"), float(th)) for f, t, th in zip(fp_ge, tp_ge, ths)]
    return pts


def sensitivity_at_fp(results: list, fp_per_image: float) -> float:
    """Sensibilidad por lesión con FP/imagen ≤ fp_per_image (curva escalonada)."""
    best = 0.0
    for fppi, sens, _t in froc_points(results):
        if fppi <= fp_per_image and np.isfinite(sens):
            best = max(best, sens)
    return best


def sensitivity_unconstrained(results: list) -> float:
    n = sum(r.n_gt for r in results)
    return sum(1 for r in results for s in r.tp_scores if s is not None) / n if n else float("nan")


def patient_sensitivity(results: list) -> float:
    by = {}
    for r in results:
        if r.n_gt:
            by.setdefault(r.patient_id, []).append(any(s is not None for s in r.tp_scores))
    return float(np.mean([any(v) for v in by.values()])) if by else float("nan")


def stratified_sensitivity(results: list, stratum_of: Callable) -> dict:
    out = {}
    for r in results:
        for i, gb in enumerate(r.gt_boxes):
            k = stratum_of(r.image_id, gb, r.gt_labels[i])
            a = out.setdefault(k, [0, 0])
            a[1] += 1
            a[0] += r.tp_scores[i] is not None
    return {k: {"hit": v[0], "n": v[1], "sensitivity": v[0] / v[1]} for k, v in out.items()}


def sens_fp_ci(results: list, fp_points=(0.5, 1.0, 2.0), n_boot=300, seed=0) -> dict:
    out = {}
    for f in fp_points:
        out[f] = cluster_bootstrap(lambda rs: sensitivity_at_fp(rs, f), results, lambda r: r.patient_id, n_boot, seed)
        out[f].pop("samples", None)
    out["unconstrained"] = cluster_bootstrap(sensitivity_unconstrained, results, lambda r: r.patient_id, n_boot, seed)
    out["unconstrained"].pop("samples", None)
    return out


def paired_difference(res_a: list, res_b: list, fp_point: float, n_boot=300, seed=0) -> dict:
    """Diferencia pareada A−B en sensibilidad@FP/img, bootstrap por paciente sobre las MISMAS imágenes."""
    A = {r.image_id: r for r in res_a}
    B = {r.image_id: r for r in res_b}
    if set(A) != set(B):
        raise ContractViolation("Comparación pareada exige exactamente las mismas imágenes")
    items = [(i, A[i].patient_id) for i in sorted(A)]

    def stat(sub):
        return sensitivity_at_fp([A[i] for i, _ in sub], fp_point) - sensitivity_at_fp([B[i] for i, _ in sub], fp_point)
    out = cluster_bootstrap(stat, items, lambda t: t[1], n_boot, seed)
    smp = out.pop("samples", np.array([]))
    out["p_two_sided"] = float(max(1.0 / (len(smp) + 1), 2 * min(np.mean(smp <= 0), np.mean(smp >= 0)))) if len(smp) else float("nan")
    out["fp_point"] = fp_point
    out["ci_excludes_zero"] = bool(np.isfinite(out["lo"]) and (out["lo"] > 0 or out["hi"] < 0))
    return out


def partial_froc_auc(results: list, fp_max: float = 2.0) -> float:
    pts = sorted(froc_points(results), key=lambda p: p[0])
    xs, ys = [], []
    for fppi, sens, _t in pts:
        if fppi <= fp_max and np.isfinite(sens):
            xs.append(fppi)
            ys.append(sens)
    if not xs:
        return 0.0
    xs.append(fp_max)
    ys.append(ys[-1])
    return float(np.trapz(ys, xs) / fp_max) if hasattr(np, "trapz") else float(np.trapezoid(ys, xs) / fp_max)


# ----------------------------------------------------------------------------- calibración y abstención
def brier(p, y) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(((p - y) ** 2).mean())


def ece(p, y, bins: int = 10) -> float:
    """ECE con binning de ancho igual (sensible al nº de bins y a muestras pequeñas)."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    edges = np.linspace(0, 1, bins + 1)
    tot = 0.0
    for a, b in zip(edges[:-1], edges[1:]):
        sel = (p >= a) & ((p < b) if b < 1 else (p <= b))
        if sel.any():
            tot += sel.mean() * abs(p[sel].mean() - y[sel].mean())
    return float(tot)


def risk_coverage(confidence, correct) -> list:
    c, k = np.asarray(confidence, float), np.asarray(correct, float)
    order = np.argsort(-c)
    k = k[order]
    cum = np.cumsum(1 - k) / np.arange(1, len(k) + 1)
    return [(float((i + 1) / len(k)), float(cum[i])) for i in range(len(k))]


def holm(pvals: dict) -> dict:
    """Corrección de Holm–Bonferroni sobre contrastes pre-especificados. Devuelve p ajustados."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    adj, running = {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adj[k] = running
    return adj


def threshold_at_fp(results: list, fp_per_image: float) -> float:
    """Umbral de score del punto de operación con mayor sensibilidad y FP/imagen ≤ objetivo (se fija en DESARROLLO)."""
    best_t, best_s = float("inf"), -1.0
    for fppi, sens, th in froc_points(results):
        if fppi <= fp_per_image and np.isfinite(sens) and sens > best_s:
            best_s, best_t = sens, th
    return best_t
