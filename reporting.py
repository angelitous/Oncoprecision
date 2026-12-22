"""Generación del reporte de ejecución (formato libro de experimentos) con niveles de afirmación explícitos."""
from __future__ import annotations

import json
import time

from . import INTENDED_USE, __version__
from .status import truth_matrix_markdown


def _f(x, n=3):
    return "—" if x is None else (f"{x:.{n}f}" if isinstance(x, float) else str(x))


def gates(res: dict) -> list:
    st, sp = res.get("storage", {}), res.get("split", {})
    a_ok = st.get("tampered_provider_blocked") and st.get("refetch_after_eviction_ok") and st.get("phi_fields_found_in_source_files", 0) > 0
    l2 = res.get("line2", {})
    return [
        ("A — Integridad DICOM/representación", "CUMPLIDO EN SINTÉTICO" if a_ok else "NO CUMPLIDO",
         "DICOM sintético escrito/leído; MONOCHROME1→canónico; padding por etiqueta; PHI no se propaga; hash manipulado bloqueado. "
         "NO verificado con DICOM reales ni transfer syntaxes comprimidas."),
        ("B — QC y localización en píxeles originales", "CUMPLIDO EN SINTÉTICO" if res.get("line1") else "NO CUMPLIDO",
         "QC con abstención y coordenadas del marco original; teselado con transformaciones reversibles."),
        ("C — Baseline ejecutable con particiones por paciente, comparador y métricas con IC",
         "CUMPLIDO EN SINTÉTICO" if l2.get("sealed_test") and sp.get("level") == "PATIENT" else "NO CUMPLIDO",
         "Split por paciente verificado, SAP congelado con hash, test sellado de un solo uso, IC bootstrap por paciente."),
        ("D — Evidencia independiente (externa/otro sitio)", "NO CUMPLIDO",
         "Solo existe un dominio sintético alterno. Se requiere fuente real independiente."),
        ("E — Validación institucional/prospectiva", "NO CUMPLIDO", "Pendiente: validación interna en hospital (ver docs/HOSPITAL_VALIDATION_HANDOFF.md)."),
    ]


def render_markdown(res: dict, reg_summary: dict) -> str:
    L1, L2, L3 = res.get("line1", {}), res.get("line2", {}), res.get("line3", {})
    o = [f"# OncoPrecision Lab — Reporte de ejecución (SINTÉTICO)", "",
         f"- Versión: {__version__} · Generado: {time.strftime('%Y-%m-%d %H:%M:%S')}",
         f"- Uso previsto: {INTENDED_USE}",
         "- **Nivel de afirmación alcanzado: «Verificado técnicamente» (software con datos sintéticos). "
         "NO hay evaluación interna con datos reales, ni prueba externa, ni validación clínica.**", ""]
    o += ["## 1. Gates de ejecución", "", "| Gate | Estado | Evidencia / límite |", "|---|---|---|"]
    o += [f"| {g} | {s} | {e} |" for g, s, e in gates(res)]
    o += ["", "## 2. Matriz de verdad técnica (3 ejes)", "", truth_matrix_markdown(), ""]
    # ---- almacenamiento / gobernanza
    st, sp = res.get("storage", {}), res.get("split", {})
    s = st.get("stats", {})
    o += ["## 3. Gobernanza, datos y almacenamiento", "",
          f"- Dataset sintético: {st.get('n_assets')} DICOM, {st.get('total_dataset_bytes',0)/1e6:.1f} MB; caché acotada a "
          f"{st.get('cache_limit_bytes',0)/1e3:.0f} KB (**{100*st.get('cache_limit_fraction_of_dataset',0):.1f} %** del dataset): "
          f"misses={s.get('misses')}, hits={s.get('hits')}, evictions={s.get('evictions')}, bytes descargados={s.get('bytes_downloaded')}.",
          f"- Re-recuperación tras eviction por referencia estable: **{st.get('refetch_after_eviction_ok')}** · proveedor manipulado bloqueado por SHA-256: "
          f"**{st.get('tampered_provider_blocked')}** · EVICT_AFTER_USE deja {st.get('evict_after_use_assets_left')} activos.",
          f"- Archivos fuente con campos PHI: {st.get('phi_fields_found_in_source_files')}; el pipeline solo conserva pseudónimo y conteo.",
          f"- Split: nivel **{sp.get('level')}**, train/val/test = {sp.get('n_train')}/{sp.get('n_val')}/{sp.get('n_test')} pacientes; "
          f"fuga detectada al forzarla: {sp.get('leakage_detected_when_forced')}; split study-level bloqueado: {sp.get('study_level_split_blocked')}.", "",
          "### Routing fuente × tarea (fail-closed)", "", "| Escenario | Estado | Razón |", "|---|---|---|"]
    o += [f"| {r['scenario']} | {r['state']} | {r['reason'][:90]} |" for r in res.get("routing", [])]
    # ---- Línea I
    ph = L1.get("phantom", {})
    o += ["", "## 4. Línea I — caracterización y patrones", "", "### LI-02/03 Features con verdad conocida y repetibilidad", ""]
    nr = ph.get("noise_proxy_recovery", {})
    o += ["- Proxy de ruido / σ real: " + ", ".join(f"σ={k}: ×{v['ratio_to_truth']:.3f}" for k, v in nr.items()) +
          " (subestima ≈4–5 % con ruido blanco: **es un PROXY**, no ruido físico).",
          "- Bandas espectrales con sinusoides conocidas: " + "; ".join(f"{k}→{v}" for k, v in ph.get("spectral_band_check", {}).items()), ""]
    for rname, v in ph.get("stability", {}).items():
        o.append(f"**{rname}** — fracción de features estables según bandas del SAP (ICC≥{ph['bands_declared']['icc_min']}, CV≤{ph['bands_declared']['cv_max_percent']} %): "
                 f"**{v['fraction_stable']:.0%}**")
        o += ["", "| Feature | ICC(2,1) | CV % | Estable |", "|---|---|---|---|"]
        o += [f"| {r['feature']} | {_f(r['icc'],2)} | {_f(r['cv_percent'],1)} | {'sí' if r['stable'] else 'no'} |" for r in v["table"]]
        o.append("")
    ds = L1.get("domain_shift", {})
    o += ["### LI-01 Sensibilidad a dominio/representación", "",
          f"- {ds.get('fraction_abs_d_gt_0.8',0):.0%} de las {ds.get('n_features')} features difieren entre dominios A y B con |d|>0.8 (descriptivo). "
          f"Mayores: " + ", ".join(f"{r['feature']} (d={r['std_mean_diff']:.1f})" for r in ds.get("top5", [])[:3]) + ". → atlas **por dominio**, sin fusión.", ""]
    p = L1.get("patterns", {})
    if p:
        r, n = p["real"], p["null"]
        o += ["### LI-04 Estabilidad de patrones (ajuste solo-train) con control negativo", "",
              f"- ARI real {r['ari_mean']:.2f} [{r['ari_lo']:.2f}, {r['ari_hi']:.2f}] vs nulo {n['ari_mean']:.2f} [{n['ari_lo']:.2f}, {n['ari_hi']:.2f}] "
              f"(margen declarado {p['margin']}). **Supera el nulo: {p['structure_exceeds_null']}**.",
              f"- Ajuste con partición ≠ train bloqueado: {p['fit_on_non_train_blocked']} · aplicación fuera de alcance bloqueada: {p['apply_out_of_scope_blocked']}.",
              f"- Identidad: {p['identity']}. Estabilidad ≠ validez.", ""]
    a = L1.get("anatomy", {})
    if a:
        o += ["### LI-06 Anatomía (heurístico vs supervisado, contención de hallazgos)", "",
              f"- Dice mama (heurístico): {a['breast_dice_heuristic']['point']:.3f} [{a['breast_dice_heuristic']['lo']:.3f}, {a['breast_dice_heuristic']['hi']:.3f}] · "
              f"supervisado: {a['breast_dice_supervised']['point']:.3f} [{a['breast_dice_supervised']['lo']:.3f}, {a['breast_dice_supervised']['hi']:.3f}] · "
              f"diferencia {a['dice_diff_sup_minus_heur']['point']:+.3f} [{a['dice_diff_sup_minus_heur']['lo']:+.3f}, {a['dice_diff_sup_minus_heur']['hi']:+.3f}].",
              f"- Pectoral (MLO): heurístico {a['pectoral_dice_heuristic']:.3f} · supervisado {a['pectoral_dice_supervised']:.3f} · HD95 mediana px: "
              f"{a['hd95_px_heuristic_median']:.1f} vs {a['hd95_px_supervised_median']:.1f}.",
              f"- **Contención de {a['n_val_boxes']} cajas de referencia**: ROI heurístico {_f(a['box_containment']['roi_heuristic'],2)}, mama heurística "
              f"{_f(a['box_containment']['breast_heuristic'],2)}, mama supervisada {_f(a['box_containment']['breast_supervised'],2)}.",
              f"- No inferioridad frente a variabilidad inter-lector: {a['noninferiority_vs_inter_reader']}", ""]
    b = L1.get("bcqe", {})
    if b:
        o += ["### LI-07 BCQE B0/B1/B2/B3", "", "| Variante | κ ponderado (val) | Spearman ρ |", "|---|---|---|"]
        o += [f"| {k} | {_f(v['weighted_kappa'])} | {_f(v['spearman_rho'])} |" for k, v in b["density_agreement_val"].items()]
        o += [f"| B3 supervisado (Dice fibroglandular) | {_f(b['b3_supervised_fg_dice_val'])} | — |",
              f"| B1 clusters alineados a referencia (Dice FG) | {_f(b['b1_clusters_aligned_to_reference_fg_dice_val'])} | — |", "",
              "- Es **asociación** con densidad de lector (n_val pequeño); los clusters sin referencia no tienen identidad tisular.", ""]
    m = L1.get("measurements", {})
    if m:
        o += ["### LI-08 Mediciones 2D con geometría conocida", "",
              "- Disco: " + "; ".join(f"r={d['radius']}px → área {d['area_err_pct']:+.1f} %, perímetro {d['perimeter_err_pct']:+.1f} %" for d in m["disks"]),
              f"- Elipse 80×40: eje mayor {m['ellipse_major_err_pct']:+.2f} %, menor {m['ellipse_minor_err_pct']:+.2f} %.",
              f"- Milímetros bloqueados sin geometría validada: **{m['mm_blocked_without_validated_geometry']}**.", ""]
    # ---- Línea II
    if L2:
        d, el = L2["data"], L2["eligibility"]
        o += ["## 5. Línea II — detección de campo completo y guiada", "",
              f"- Datos: train {d['train_images']} img / {d['train_lesions']} lesiones; val {d['val_images']}/{d['val_lesions']}; "
              f"test {d['test_images']}/{d['test_lesions']}; externo (dominio B) {d['external_images']}/{d['external_lesions']}.",
              f"- Gates de canales de Línea I: {el['channel_gates']} → confirmatorios {el['confirmatory_variants']}, exploratorios {el['exploratory_variants']}.",
              f"- Hash del protocolo congelado: `{L2['protocol_hash'][:16]}…`", "", "### Desarrollo (validación)", "",
              "| Variante | Estado | Sens@0.5 | Sens@1 [IC95 %] | Sens@2 | pAUC 0–2 |", "|---|---|---|---|---|---|"]
        for v, t in L2["development"]["table"].items():
            o.append(f"| {v} | {t['status']} | {t['sens@fp']['0.5']} | {t['sens@fp']['1.0']} [{t['sens@1_ci'][0]}, {t['sens@1_ci'][1]}] | {t['sens@fp']['2.0']} | {t['pAUC_0_2']} |")
        o += ["", "Contrastes pareados vs A0 (Sens@1, bootstrap por paciente; Holm solo sobre confirmatorios):", "",
              "| Contraste | Δ | IC95 % | p | p Holm |", "|---|---|---|---|---|"]
        for v, t in L2["development"]["paired_vs_A0"].items():
            o.append(f"| {v}−A0 | {t['point']:+.3f} | [{t['lo']:+.3f}, {t['hi']:+.3f}] | {t['p_two_sided']} | {t['holm_adjusted_p'] if t['holm_adjusted_p'] is not None else '— (exploratorio)'} |")
        o += ["", f"- Variabilidad por semilla (Sens@1): {L2['development']['seed_variability_sens@1']}",
              f"- Regla de selección: {L2['development']['selection_rule']} → **seleccionada: {L2['development']['selected_by_dev_rule']}**.", "",
              "### Test sellado (una apertura)", "", "| Variante | Sens@0.5 | Sens@1 [IC95 %] | Sens@2 | Δ vs A0 @1 [IC] |", "|---|---|---|---|---|"]
        ptd = L2["sealed_test"]["paired_vs_A0"]
        for v, t in L2["sealed_test"]["table"].items():
            dd = ptd.get(v)
            o.append(f"| {v} | {t['sens@fp']['0.5']} | {t['sens@fp']['1.0']} [{t['sens@1_ci'][0]}, {t['sens@1_ci'][1]}] | {t['sens@fp']['2.0']} | "
                     + (f"{dd['point']:+.3f} [{dd['lo']:+.3f}, {dd['hi']:+.3f}]" if dd else "—") + " |")
        stt = L2["sealed_test"]
        o += ["", f"- Segunda apertura bloqueada: **{stt['second_opening_blocked']}** · propósito de ajuste bloqueado: **{stt['tuning_purpose_blocked']}** · "
              f"exploratorias excluidas del test: {stt['exploratory_excluded']}.",
              "- Punto de operación fijado en desarrollo y aplicado sin reajuste a test: " +
              "; ".join(f"{v}: sens {x['test_sensitivity']}, FP/img {x['test_fp_per_image']}" for v, x in stt["operating_point_at_dev_threshold"].items()),
              f"- {stt['warning']}", "", "### Controles de integridad", "",
              f"- Canal auxiliar corrupto → fallback marcado: **{L2['fallback_corrupt_channel']['all_detections_flagged_fallback']}**; salida idéntica al baseline raw: "
              f"**{L2['fallback_corrupt_channel']['identical_to_raw_baseline']}**.",
              f"- Entrenar con solo-positivos bloqueado: **{L2['coverage_policies']['train_on_positives_only_blocked']}**. Evaluación con solo-positivos: FP válidos = "
              f"{L2['coverage_policies']['test_positives_only']['fp_total']} (n lesiones anotadas {L2['coverage_policies']['test_positives_only']['n_gt_annotated']} de "
              f"{L2['coverage_policies']['test_positives_only']['n_gt_true']} reales; {L2['coverage_policies']['test_positives_only']['unadjudicated_detections']} detecciones no adjudicables).",
              f"- Teselado: sens. sin restricción {_f(L2['tiling']['unconstrained_sens_tiled_16img'],2)} (teselas) vs {_f(L2['tiling']['unconstrained_sens_full_field_16img'],2)} (campo completo); "
              f"ida y vuelta de coordenadas: {L2['tiling']['coordinate_roundtrip_ok']}. **El teselado actual pierde candidatos en bordes de tesela: usar solapes mayores / validar antes de adoptarlo.**",
              "- Estratos (val, A0): " + "; ".join(f"{k}: {v['hit']}/{v['n']}" for k, v in L2["strata_val_A0"].items()),
              f"- Dominio externo B (A0): sens@1 = {L2['external_domain_B']['by_variant']['A0']['sens@1']}; variantes guiadas → fallback en "
              f"{L2['external_domain_B']['by_variant']['A4']['fallback_detections']}/{L2['external_domain_B']['by_variant']['A4']['n_detections']} detecciones.",
              f"- Calibración (A0, val): Brier {_f(L2['calibration_A0_val']['brier'],4)}, ECE {_f(L2['calibration_A0_val']['ece'],3)}: {L2['calibration_A0_val']['note']}",
              f"- OCEW (solo lectura, A0 vs A4): {L2['ocew']['summary']}", ""]
    if L3:
        o += ["## 6. Línea III — concordancia lesión–espécimen (aislada)", "",
              "| Lesión | Etiqueta derivada |", "|---|---|"] + [f"| {k} | {v} |" for k, v in L3["labels"].items()]
        o += ["", f"- Sin propagación a otra lesión de la misma paciente: **{L3['no_propagation_L2_same_patient_as_L1']}** · espécimen ambiguo bloquea ambas: "
              f"**{L3['ambiguous_specimen_blocks_both']}** · salto de cadena bloqueado: **{L3['chain_skip_blocked']}** · agregación a imagen bloqueada: "
              f"**{L3['image_level_aggregation_blocked']}**.",
              f"- Cohorte elegible: {L3['eligible_cohort']} (propósito `{L3['cohort_purpose']}`; excluidas {L3['n_excluded']}). "
              f"Alimentar el detector bloqueado: **{L3['lbscr_items_blocked_for_detector']}** · por ruta: **{L3['route_forbids_feed_detector']}** · "
              f"malignidad: **{L3['malignancy_route_state']}**.", f"- {L3['note']}", ""]
    o += ["## 7. Integridad del registro", "",
          f"- Experimentos/runs: {reg_summary['n_runs']} (SUCCEEDED {reg_summary['n_succeeded']}); resultados verificados con hash de evidencia: {reg_summary['n_verified']}; "
          f"cadena de hashes íntegra: **{reg_summary['chain_ok']}**; artefactos archivados verificables: {reg_summary['artifacts_ok']}/{reg_summary['artifacts_total']}.", "",
          "## 8. Qué NO se puede concluir", "",
          "- Nada sobre mamografías reales, pacientes, rendimiento clínico, detección de cáncer ni utilidad clínica.",
          "- Los números de Línea I/II son propiedades de un simulador (dificultad fijada por parámetros) y sirven solo para verificar la maquinaria.",
          "- Los clusters/patrones no son tejidos; los memberships no son probabilidades; el ROI heurístico no está validado; las features no están verificadas contra IBSI.",
          "", "## 9. Siguiente experimento recomendado", "",
          "1. Ejecutar `oncoprecision-lab audit` en el hospital (solo metadatos técnicos, sin PHI) para medir dominios, representaciones y QC reales.",
          "2. En paralelo (Pista R): cohorte experta de máscaras + protocolo de anotación; sin ella, anatomía/tejido supervisados siguen BLOQUEADOS.",
          "3. Re-ejecutar LI-01…LI-04 sobre el subconjunto admitido, con bandas del SAP fijadas a priori en el piloto, antes de cualquier ablación de Línea II real."]
    return "\n".join(o)


def registry_summary(R) -> dict:
    db = R.reg.db
    runs = db.execute("SELECT status FROM runs").fetchall()
    ver = db.execute("SELECT COUNT(*) FROM results WHERE verified=1").fetchone()[0]
    arts = db.execute("SELECT DISTINCT artifact_id FROM run_artifacts").fetchall()
    ok = sum(1 for (a,) in arts if R.archive.verify(a))
    return {"n_runs": len(runs), "n_succeeded": sum(1 for (s,) in runs if s == "SUCCEEDED"), "n_verified": ver,
            "chain_ok": R.reg.verify_chain(), "artifacts_total": len(arts), "artifacts_ok": ok}


def dump_json(res: dict, path: str) -> None:
    from .core import canonical_json
    json.dump(json.loads(canonical_json(res)), open(path, "w"), ensure_ascii=False, indent=1)
