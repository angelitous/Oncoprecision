"""Comparative Evidence Workspace (OCEW) v1: SOLO LECTURA.

Compara pipeline principal, referencia y método experimental SIN mezclarlos: sin promediar scores, sin voting,
sin convertir desacuerdo en etiqueta, sin actualizar pesos ni calibrar, sin tocar el test sellado."""
from __future__ import annotations

from typing import Optional

import numpy as np

from .annotations import fp_eligible_mask
from .contracts import (AnnotationCoverageRecord, ComparisonState, EvidenceComparisonRecord)
from .core import sha256_json
from .evaluation import hit


def _ref(d) -> dict:
    return {"box": [round(float(v), 2) for v in d.box], "score": round(float(d.score), 4),
            "model_version": d.model_version, "channel_set": d.channel_set, "fallback_used": d.fallback_used}


def compare_findings(image_id: str, main: list, reference: list, experimental: list,
                     coverage: AnnotationCoverageRecord, main_thr: float, exp_thr: float,
                     criterion: str = "center_in_box") -> list:
    eligible = fp_eligible_mask(coverage)
    frames = {d.coordinate_frame_hash for d in main + experimental}
    cov = coverage.coverage_kind.value
    recs, n = [], 0

    def rec(state, m=None, r=None, e=None, reasons=()):
        nonlocal n
        n += 1
        fh = next(iter(frames)) if len(frames) == 1 else "MIXED"
        return EvidenceComparisonRecord(f"{image_id}#{n}", image_id, state, fh, m, r, e, cov, tuple(reasons))

    if len(frames) > 1:
        return [rec(ComparisonState.NOT_COMPARABLE, reasons=("marcos de coordenadas distintos entre salidas",))]
    versions = {d.model_version for d in main} & {d.model_version for d in experimental}
    if versions:
        return [rec(ComparisonState.NOT_COMPARABLE, reasons=("principal y experimental son el mismo modelo",))]
    M = [d for d in main if d.score >= main_thr]
    X = [d for d in experimental if d.score >= exp_thr]
    refb = [(g.x0, g.y0, g.x1, g.y1) for g in reference]
    used_x = set()
    for ri, gb in enumerate(refb):
        m = next((d for d in M if hit(d.box, gb, criterion)), None)
        xi = next((i for i, d in enumerate(X) if hit(d.box, gb, criterion)), None)
        e = X[xi] if xi is not None else None
        if xi is not None:
            used_x.add(xi)
        r = {"box": list(map(float, gb)), "label": reference[ri].label}
        if m and e:
            recs.append(rec(ComparisonState.AGREEMENT, _ref(m), r, _ref(e)))
        elif m or e:
            recs.append(rec(ComparisonState.DISAGREEMENT, _ref(m) if m else None, r, _ref(e) if e else None,
                            ("un método detecta la lesión de referencia y el otro no",)))
        else:
            recs.append(rec(ComparisonState.PENDING_REVIEW, None, r, None,
                            ("hallazgo de referencia no detectado por ningún método; requiere revisión humana",)))
    for d in M:
        if any(hit(d.box, gb, criterion) for gb in refb):
            continue
        cx, cy = int((d.box[0] + d.box[2]) / 2), int((d.box[1] + d.box[3]) / 2)
        if eligible[min(cy, eligible.shape[0] - 1), min(cx, eligible.shape[1] - 1)]:
            recs.append(rec(ComparisonState.MAIN_ONLY, _ref(d)))
        else:
            recs.append(rec(ComparisonState.REFERENCE_INCOMPLETE, _ref(d), None, None,
                            ("detección fuera del área con cobertura de referencia: no es FP ni TP",)))
    for i, d in enumerate(X):
        if i in used_x or any(hit(d.box, gb, criterion) for gb in refb):
            continue
        if not any(hit(d.box, (m.box[0], m.box[1], m.box[2], m.box[3]), "center_in_box") for m in M):
            recs.append(rec(ComparisonState.EXPERIMENTAL_ONLY, None, None, _ref(d)))
    return recs


def summarize(records: list) -> dict:
    out = {}
    for r in records:
        out[r.state.value] = out.get(r.state.value, 0) + 1
    return out
