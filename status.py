"""Libro mayor de estado de implementación (3 ejes) = Matriz de verdad técnica de ESTE paquete (INC-00)."""
from __future__ import annotations

from .core import CodeState as C, EvidenceState as E, IntegrationState as I, StatusAxes

L = lambda c, i, e: StatusAxes(c, i, e)

LEDGER = {
    # módulo: (ejes, nota)
    "core/contracts/governance (routing, SAP, test sellado)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Debe reconciliarse con Data Catalog / compatibility registry reales (INV-07)."),
    "annotations (cobertura, supervisión, FP elegibles)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Extiende spatial.py del repo; no lo reemplaza."),
    "splits (por paciente + anti-fuga)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), "Split por paciente bloqueado si linkage no verificado."),
    "storage (caché acotada + archivo durable)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "streaming_assets.py del repo conserva autoridad; conectores reales no integrados."),
    "registry (Experiment Registry local con cadena de hashes)": (L(C.PROTOTYPE, I.ADAPTER_ONLY, E.SYNTHETIC_TECHNICAL),
        "Puerto + implementación local; falta adaptador al registry real (REGISTRY_BOUND)."),
    "dicomio (DICOM fiel, representación canónica, PHI)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Probado con DICOM sintéticos; faltan transfer syntaxes comprimidas y casos reales."),
    "qc (QC de imagen)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), "Umbrales NO validados: deben venir del SAP."),
    "features/NVCE (registro, 23 features)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Conformidad IBSI NO verificada (hook de referencia disponible)."),
    "stability (ICC/CV/Bland–Altman/bootstrap)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), "Bandas declaradas a priori en el SAP."),
    "patterns (FCM, atlas por dominio, estabilidad, control negativo)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Sin identidad tisular; atlas con alcance explícito."),
    "anatomy (ROI heurístico, pectoral, contención)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Heurístico NO validado. U-Net/nnU-Net = puerto externo (BLOCKED sin máscaras expertas)."),
    "supervised (clasificador por píxel NumPy)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), "Comparador ligero; no sustituye U-Net."),
    "composition/BCQE (B0–B3, acuerdo con densidad)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "B3 requiere máscaras expertas reales (BLOCKED)."),
    "measurements/MLLE (2D, px vs mm gated)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), "mm bloqueado sin geometría validada."),
    "detection (campo completo, A0–A4, fallback, teselado)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Faster R-CNN del repo = adaptador de DetectorPort (no incluido)."),
    "evaluation (FROC, bootstrap por paciente, pareado)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), ""),
    "pathology/LBSCR (linkage, reglas de etiqueta)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL),
        "Sin cohorte real con linkage: BLOCKED para análisis."),
    "evidence/OCEW (comparación solo lectura)": (L(C.PROTOTYPE, I.RUNTIME_LOCAL, E.SYNTHETIC_TECHNICAL), ""),
    "malignancy classifier": (L(C.BLOCKED, I.NONE, E.NONE), "Bloqueado: exige cohorte de patología auditada y protocolo propio."),
    "U-Net / nnU-Net / Faster R-CNN (repo)": (L(C.UNKNOWN, I.NONE, E.NONE), "No verificable sin acceso al repositorio."),
}


def truth_matrix() -> list:
    rows = []
    for mod, (ax, note) in LEDGER.items():
        rows.append({"module": mod, "code": ax.code.value, "integration": ax.integration.value,
                     "evidence": ax.evidence.name, "claim_level": ax.claim_level, "implemented": ax.implemented, "note": note})
    return rows


def truth_matrix_markdown() -> str:
    lines = ["| Módulo | (a) Código | (b) Integración | (c) Evidencia | Nivel de afirmación | IMPLEMENTED | Nota |",
             "|---|---|---|---|---|---|---|"]
    for r in truth_matrix():
        lines.append(f"| {r['module']} | {r['code']} | {r['integration']} | {r['evidence']} | {r['claim_level']} | "
                     f"{'sí' if r['implemented'] else 'no'} | {r['note']} |")
    return "\n".join(lines)
