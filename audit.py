"""Auditoría técnica de sitio (para el hospital): SOLO metadatos técnicos agregados, sin píxeles ni PHI.

Fail-closed: exige referencia de aprobación institucional y sal criptográfica. Pensada para ejecutarse DENTRO de la
institución; el informe resultante es lo único que se comparte."""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from typing import Optional

import numpy as np

from .core import FailClosed
from .dicomio import load_dicom
from .qc import QCConfig, image_qc


def site_audit(dicom_dir: str, out_json: str, *, approval_ref: str, salt: str, qc_config: QCConfig,
               max_files: Optional[int] = None) -> dict:
    import pydicom
    if not approval_ref or len(approval_ref) < 4:
        raise FailClosed("Auditoría de sitio exige referencia de aprobación institucional (approval_ref)")
    if not salt or len(salt) < 16:
        raise FailClosed("Se requiere una sal de seudonimización de ≥16 caracteres, custodiada localmente")
    files = [p for p in sorted(Path(dicom_dir).rglob("*")) if p.is_file()]
    if max_files:
        files = files[:max_files]
    cnt = {k: Counter() for k in ("domain_key", "view_lat", "photometric", "bits_stored", "presentation_intent", "padding_source",
                                  "scale_source", "qc_decision", "qc_flag", "failure")}
    pseudo, raw_ids, phi, n_ok = set(), set(), 0, 0
    metrics = {"dynamic_range_p1_p99": [], "padding_fraction": [], "valid_area_fraction": []}
    for p in files:
        try:
            raw = pydicom.dcmread(str(p), stop_before_pixels=True)
            rid = str(getattr(raw, "PatientID", ""))
            if rid:
                raw_ids.add(rid)
            L = load_dicom(str(p), salt)
        except FailClosed as e:
            cnt["failure"][str(e).split(":")[0][:60]] += 1
            continue
        except Exception:
            cnt["failure"]["archivo_no_DICOM_o_ilegible"] += 1
            continue
        n_ok += 1
        m = L.meta
        cnt["domain_key"][m.domain_key] += 1
        cnt["view_lat"][f"{m.laterality}-{m.view}"] += 1
        cnt["photometric"][m.photometric] += 1
        cnt["bits_stored"][str(m.bits_stored)] += 1
        cnt["presentation_intent"][m.presentation_intent] += 1
        cnt["padding_source"][L.representation.padding_source] += 1
        cnt["scale_source"][L.scale.source] += 1
        pseudo.add(m.pseudo_patient_id)
        phi += len(m.phi_fields_present)
        q = image_qc(L.pixels, L.valid_mask, qc_config)
        cnt["qc_decision"][q.decision] += 1
        for f in q.flags:
            cnt["qc_flag"][f] += 1
        for k in metrics:
            if k in q.metrics:
                metrics[k].append(q.metrics[k])
    rep = {"approval_ref": approval_ref, "n_files": len(files), "n_loaded": n_ok, "n_pseudonymous_patients": len(pseudo),
           "counts": {k: dict(v) for k, v in cnt.items()}, "files_with_phi_fields": phi,
           "qc_config_status": qc_config.status,
           "qc_metric_quantiles": {k: {q: float(np.percentile(v, x)) for q, x in (("p05", 5), ("p50", 50), ("p95", 95))}
                                   for k, v in metrics.items() if v},
           "contains_pixels": False, "contains_phi": False,
           "notes": ["Resultados agregados: sin imágenes, sin PatientID/Name, sin rutas.",
                     "Un resultado de QC no valida el modelo; sirve para planear dominios y representaciones."]}
    blob = json.dumps(rep, ensure_ascii=False)
    leaked = [r for r in raw_ids if r and r in blob]
    if leaked:
        raise FailClosed("Autocomprobación anti-PHI falló: un identificador original aparece en el informe")
    rep["anti_phi_selfcheck"] = "PASSED"
    Path(out_json).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep
