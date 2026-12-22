"""Protocolo experimental ejecutable (Líneas I, II y III) sobre datos SINTÉTICOS: verificación técnica del software.

Nada de lo que produce este módulo es evidencia clínica ni científica sobre mamografías reales. Su función es
demostrar que la maquinaria (gates, aislamiento, cobertura, test sellado, estadística por paciente, registro y
procedencia) funciona, y dejar listo el mismo flujo para ejecutarse sobre cohortes reales con aprobación.
"""
from __future__ import annotations

import json
import os
import pickle
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import governance as G
from .annotations import fp_eligible_mask
from .anatomy import (box_containment, breast_roi_candidate, dice, hd95, largest_component, pectoral_candidate_mlo)
from .composition import (bcqe, bcqe_b3_fit, density_agreement, align_clusters_to_tissue)
from .contracts import (BoxAnnotation, ComparisonState, CoverageKind, PatientLinkage, SourceProfile)
from .core import FailClosed, LeakageError, SealedTestViolation, ContractViolation, sha256_json
from .detection import (AuxChannels, DetItem, DetectionConfig, FullFieldDetector, CoordTransform, tile_image)
from .dicomio import load_dicom
from .evaluation import (brier, ece, holm, match_image, paired_difference, partial_froc_auc, patient_sensitivity,
                         sens_fp_ci, sensitivity_at_fp, sensitivity_unconstrained, stratified_sensitivity)
from .evidence import compare_findings, summarize
from .features import compute_features, DEFAULT_FEATURE_CONFIG
from .measurements import PhysicalScale, measure_region
from .pathology import (EntityType as ET, LinkageEdge, LinkageGraph, LinkCertainty as LC, PathologyReport, ReviewState as RS,
                        eligible_cohort, tag_items_for_lbscr)
from .patterns import FitScope, PatternAtlas, pattern_stability, structure_exceeds_null
from .pipeline import characterize_image
from .qc import qc_config_from_protocol
from .registry import LocalExperimentRegistry
from .splits import make_split, verify_no_leakage
from .stability import StabilityBands, cluster_bootstrap, stability_table
from .storage import ArtifactArchive, BoundedAssetCache, EVICT_AFTER_USE
from .supervised import SupervisedSegmenter, pixel_feature_stack
from . import synth

SRC_A, SRC_B = "synthetic-domain-A", "synthetic-domain-B"
SALT = "demo-salt-not-for-production"

# ----------------------------------------------------------------------------- SAP de la demo (declarado a priori)
DEMO_SAP = {
    "qc": dict(max_saturation_fraction=0.10, min_dynamic_range=500.0, max_padding_fraction=0.25, max_constant_fraction=0.30,
               min_valid_area_fraction=0.5),
    "stability_bands": {"icc_min": 0.75, "cv_max_percent": 5.0},
    "pattern_null_margin": 0.05,
    "fp_points": (0.5, 1.0, 2.0),
    "primary_fp_point": 1.0,
    "hit_criterion": "center_in_box",
    "seeds": (0, 1, 2),
    "contrasts": ("A1-A0", "A2-A0", "A3-A0", "A4-A0"),
    "gates": {"anatomy_box_containment_min": 0.90, "bcqe_weighted_kappa_min": 0.60, "patterns_must_exceed_null": True},
    "note": "Umbrales de la DEMO SINTÉTICA. En datos reales deben fijarse a priori con referencia/piloto (sin umbrales universales).",
}


def synthetic_profiles():
    prof = {s: SourceProfile(s, "synthetic-1", f"SYNTHETIC_{s[-1]}", "VERIFIED", "ADMITTED", PatientLinkage.VERIFIED,
                             ("synthetic_boxes", "synthetic_masks"), "Datos sintéticos de verificación técnica")
            for s in (SRC_A, SRC_B)}
    compat = {(s, t): (G.CANDIDATE, "sintético") for s in (SRC_A, SRC_B) for t in G.ALL_TASKS if t != G.MALIGNANCY_CLASSIFICATION}
    return prof, compat


@contextmanager
def tracked(reg, name, hypothesis, task, source, protocol_hash, config, seed, results):
    eid = reg.create_experiment(name, hypothesis, task, source, protocol_hash)
    rid = reg.start_run(eid, config, seed)
    box = {"metrics": {}, "run_id": rid, "experiment_id": eid}
    try:
        yield box
        reg.record_result(rid, box["metrics"], {"evidence_hash": sha256_json(box["metrics"]), "scope": "synthetic_technical"})
        reg.finish_run(rid, "SUCCEEDED")
    except BaseException as exc:
        reg.log_event(rid, "RUN_ERROR", {"error": repr(exc)[:300]})
        reg.finish_run(rid, "FAILED")
        raise
    finally:
        results.setdefault("runs", []).append({"name": name, "run_id": rid, "task": task, "metrics_keys": list(box["metrics"])})


class Run:
    def __init__(self, workdir, n_a=48, n_b=12, seed=0, n_boot=150, log=print):
        self.w = Path(workdir)
        self.w.mkdir(parents=True, exist_ok=True)
        self.n_a, self.n_b, self.seed, self.n_boot, self.log = n_a, n_b, seed, n_boot, log
        self.reg = LocalExperimentRegistry(str(self.w / "registry.sqlite"))
        self.archive = ArtifactArchive(str(self.w / "archive"))
        self.sealed = G.SealedTestRegistry(str(self.w / "sealed.sqlite"))
        self.state = {}
        self.sp = self.w / "state.pkl"
        self.profiles, self.compat = synthetic_profiles()
        if self.sp.exists():
            self.state = pickle.load(open(self.sp, "rb"))
        self.results = self.state.setdefault("results", {})

    def save(self):
        pickle.dump(self.state, open(self.sp, "wb"))

    def t(self, msg):
        self.log(f"[{time.strftime('%H:%M:%S')}] {msg}")


# =============================================================================== ETAPA 1: setup
def stage_setup(R: Run):
    S, res = R.state, R.results
    t0 = time.time()
    cohA = synth.make_cohort(R.n_a, R.seed, domains=("A",))
    cohB = synth.make_cohort(R.n_b, R.seed + 1000, domains=("B",))
    for im in cohB.images:                 # IDs disjuntos entre fuentes
        im.image_id, im.patient_id = "B_" + im.image_id, "B_" + im.patient_id
    S["cohA"], S["cohB"] = cohA, cohB
    # ---- referencias estables + proveedor DICOM bajo demanda + caché acotada
    store, manifest = {}, {}
    with tempfile.TemporaryDirectory() as td:
        for coh, src in ((cohA, SRC_A), (cohB, SRC_B)):
            for im in coh.images:
                p = os.path.join(td, "x.dcm")
                synth.write_dicom(p, im, patient_name="SYNTH^PHI^TEST")
                data = open(p, "rb").read()
                ref = f"synthetic://{src}/{im.image_id}"
                store[ref] = data
                from .core import sha256_bytes
                manifest[ref] = sha256_bytes(data)
    total = sum(len(v) for v in store.values())
    cap = max(int(len(next(iter(store.values()))) * 6), 1)
    cache = BoundedAssetCache(str(R.w / "cache"), cap, lambda r: store[r])
    loaded, phi_flags = {}, 0
    for coh, src in ((cohA, SRC_A), (cohB, SRC_B)):
        for im in coh.images:
            ref = f"synthetic://{src}/{im.image_id}"
            with cache.acquire(ref, manifest[ref]) as lease:
                L = load_dicom(str(lease.path), SALT, im.image_id)
            phi_flags += len(L.meta.phi_fields_present)
            loaded[im.image_id] = L
    st = cache.stats()
    # re-fetch tras eviction + verificación de hash manipulado + EVICT_AFTER_USE
    first_ref = f"synthetic://{SRC_A}/{cohA.images[0].image_id}"
    refetch_ok = False
    with cache.acquire(first_ref, manifest[first_ref]) as l:
        refetch_ok = l.sha256 == manifest[first_ref]
    tamper_blocked = False
    bad = BoundedAssetCache(str(R.w / "cache_tamper"), cap, lambda r: store[r][:-1] + b"X")
    try:
        bad.acquire(first_ref, manifest[first_ref])
    except FailClosed:
        tamper_blocked = True
    ea = BoundedAssetCache(str(R.w / "cache_eau"), cap, lambda r: store[r], mode=EVICT_AFTER_USE)
    with ea.acquire(first_ref):
        pass
    res["storage"] = {"n_assets": len(store), "total_dataset_bytes": total, "cache_limit_bytes": cap,
                      "cache_limit_fraction_of_dataset": cap / total, "stats": st, "refetch_after_eviction_ok": refetch_ok,
                      "tampered_provider_blocked": tamper_blocked, "evict_after_use_assets_left": ea.stats()["assets"],
                      "phi_fields_found_in_source_files": phi_flags,
                      "note": "El dataset completo NUNCA reside en la caché; las referencias estables permiten re-recuperar."}
    S["loaded"] = loaded
    # ---- split por paciente + anti-fuga
    pats = cohA.patients()
    split = make_split(pats, (0.5, 0.25, 0.25), R.seed, PatientLinkage.VERIFIED, SRC_A, strata=cohA.patient_density)
    part = {im.image_id: split.partition_of(im.patient_id) for im in cohA.images}
    verify_no_leakage(split, [(im.patient_id, im.image_id, part[im.image_id]) for im in cohA.images])
    leak_caught = False
    try:
        bad_items = [(im.patient_id, im.image_id, "train") for im in cohA.images]
        verify_no_leakage(split, bad_items)
    except LeakageError:
        leak_caught = True
    link_blocked = False
    try:
        make_split(pats, linkage=PatientLinkage.STUDY_LEVEL_ONLY, source_id="vindr-mammo")
    except FailClosed:
        link_blocked = True
    S["split"], S["part"] = split, part
    res["split"] = {"level": split.level, "hash": split.content_hash(),
                    "n_train": len(split.patients("train")), "n_val": len(split.patients("val")), "n_test": len(split.patients("test")),
                    "leakage_detected_when_forced": leak_caught, "study_level_split_blocked": link_blocked}
    # ---- routing
    res["routing"] = routing_scenarios(R)
    # ---- anatomía candidata por imagen (reutilizada por Línea I y II)
    prep = {}
    for iid, L in loaded.items():
        roi = breast_roi_candidate(L.pixels, L.valid_mask)
        pect = pectoral_candidate_mlo(L.pixels, roi, L.meta.view)
        prep[iid] = {"roi": roi.mask, "pect": pect, "breast": roi.mask & ~pect, "t_low": roi.t_low, "t_high": roi.t_high}
    S["prep"] = prep
    res["setup_seconds"] = time.time() - t0
    R.t(f"setup listo: {len(loaded)} imágenes DICOM vía caché ({st['evictions']} evictions, hits={st['hits']}, miss={st['misses']})")
    R.save()


def routing_scenarios(R: Run) -> list:
    P, C = R.profiles, R.compat
    full = G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", patient_linkage=PatientLinkage.VERIFIED, split_hash="s",
                           protocol_hash="p", reference_kind="reader_boxes", coverage_kind=CoverageKind.POSITIVE_FINDINGS_ONLY)
    sc = [
        ("Mammo-MX → detección", G.MAMMO_MX, G.DETECTION_FULL_FIELD, None),
        ("VinDr → detección, sin evidencia", G.VINDR, G.DETECTION_FULL_FIELD, None),
        ("VinDr → detección, evidencia completa, solo positivos", G.VINDR, G.DETECTION_FULL_FIELD, full),
        ("VinDr → detección, linkage STUDY_LEVEL_ONLY", G.VINDR, G.DETECTION_FULL_FIELD,
         G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", patient_linkage=PatientLinkage.STUDY_LEVEL_ONLY,
                         split_hash="s", protocol_hash="p", reference_kind="reader_boxes", coverage_kind=CoverageKind.FULL_FIELD_ADJUDICATED)),
        ("Mammo-MX → BCQE no supervisado, sin opt-in", G.MAMMO_MX, G.BCQE_UNSUPERVISED, G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED")),
        ("Mammo-MX → BCQE no supervisado, opt-in, linkage desconocido", G.MAMMO_MX, G.BCQE_UNSUPERVISED,
         G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", exploratory_opt_in=True)),
        ("Mammo-MX → máscaras tisulares (densidad ≠ máscara)", G.MAMMO_MX, G.TISSUE_SEG, None),
        ("Local Expert Masks → anatomía, adquirida pero sin protocolo", G.LOCAL_MASKS, G.ANATOMY_SEG,
         G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", patient_linkage=PatientLinkage.VERIFIED, split_hash="s",
                         reference_kind="whole_breast_mask")),
        ("CBIS-DDSM → detección con dominio FFDM solicitado", G.CBIS, G.DETECTION_FULL_FIELD, G.RouteEvidence(requested_domain="NATIVE_2D_FFDM")),
        ("Phantom → NVCE-estabilidad, no admitido", G.PHANTOM, G.NVCE_STABILITY, None),
        ("Phantom → entrenar detector", G.PHANTOM, G.DETECTION_FULL_FIELD, None),
        ("LBSCR sin auditoría de linkage", G.CBIS, G.LBSCR, G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED")),
        ("Malignidad (cualquier fuente)", G.CBIS, G.MALIGNANCY_CLASSIFICATION, None),
        ("Fuente no registrada", "fuente-x", G.DETECTION_FULL_FIELD, None),
        ("Sintético A → detección (referencia completa)", SRC_A, G.DETECTION_FULL_FIELD,
         G.RouteEvidence(split_hash="s", protocol_hash="p", reference_kind="reader_boxes", coverage_kind=CoverageKind.FULL_FIELD_ADJUDICATED)),
    ]
    out = []
    for label, src, task, ev in sc:
        m = G.route(src, task, ev, profiles={**G.DEFAULT_SOURCE_PROFILES, **P}, compat_table={**G.COMPAT, **C})
        out.append({"scenario": label, "state": m.route_state.value, "reason": m.decision_reason,
                    "prohibited_sample": list(m.prohibited_operations[:3])})
    return out


# =============================================================================== ETAPA 2: Línea I
def stage_line1(R: Run):
    S, res = R.state, R.results
    t0 = time.time()
    sap = DEMO_SAP
    qc_cfg = qc_config_from_protocol(**sap["qc"])
    cohA, cohB, loaded, prep, part, split = S["cohA"], S["cohB"], S["loaded"], S["prep"], S["part"], S["split"]
    ph = sha256_json(sap)
    L1 = res.setdefault("line1", {})
    route_ok = G.route(SRC_A, G.CHAR_EXPLORATORY, G.RouteEvidence(), profiles=R.profiles, compat_table=R.compat)
    G.require_ready(route_ok, "characterize")
    # ---------------- LI-02/03: validación de features con verdad conocida y repetibilidad en phantom
    with tracked(R.reg, "LI-02/03 phantom", "features recuperan verdad conocida y son repetibles", G.NVCE_STABILITY, "phantom-sintético",
                 ph, {"sap": sap["stability_bands"]}, R.seed, res) as run:
        whole = np.ones((128, 128), bool)
        noise = {}
        for sg in (0.01, 0.02, 0.04):
            r = compute_features(synth.known_noise_image(sg, seed=3), whole, region_id="w", domain="d", representation_id="x",
                                 source_hash="h", names=["noise_proxy_hp_mad"])[0]
            noise[sg] = {"proxy": r.value, "ratio_to_truth": r.value / sg}
        bands = {}
        for f0, label in ((0.03, "banda0 [0,0.05)"), (0.10, "banda1 [0.05,0.15)"), (0.30, "banda2 [0.15,0.5)")):
            rr = compute_features(synth.sinusoid_image(f0), whole, region_id="w", domain="d", representation_id="x", source_hash="h",
                                  names=[f"spectral_band_fraction_{i}" for i in range(3)])
            bands[label] = [round(x.value, 3) for x in rr]
        blocks = synth.phantom_blocks(12, 5, R.seed)
        names = ["intensity_mean", "intensity_std", "intensity_entropy_bits", "local_contrast_mean", "noise_proxy_hp_mad",
                 "gradient_magnitude_mean", "glcm_energy", "glcm_contrast", "glcm_homogeneity", "spectral_slope"]
        uni = np.zeros((128, 128), bool)
        uni[60:100, 10:50] = True
        stab = {}
        for rname, msk in (("phantom_completo", whole), ("region_uniforme", uni)):
            mats = {n: np.zeros((12, 5)) for n in names}
            for b, reps in enumerate(blocks):
                for k, img in enumerate(reps):
                    for r in compute_features(img, msk, region_id=rname, domain="phantom", representation_id="x", source_hash="h", names=names):
                        mats[r.name][b, k] = r.value if r.value is not None else np.nan
            rows = stability_table(mats, StabilityBands(**{"icc_min": sap["stability_bands"]["icc_min"],
                                                          "cv_max_percent": sap["stability_bands"]["cv_max_percent"]}))
            stab[rname] = {"table": [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items() if k != "bands"} for r in rows],
                           "fraction_stable": float(np.mean([r["stable"] for r in rows]))}
        L1["phantom"] = {"noise_proxy_recovery": noise, "spectral_band_check": bands, "stability": stab,
                         "bands_declared": sap["stability_bands"],
                         "interpretation": "Verificación del software con verdad conocida; no es validación física de mamografía."}
        run["metrics"] = {"noise_ratio_min": min(v["ratio_to_truth"] for v in noise.values()),
                          "noise_ratio_max": max(v["ratio_to_truth"] for v in noise.values()),
                          "stable_fraction_full": stab["phantom_completo"]["fraction_stable"],
                          "stable_fraction_uniform": stab["region_uniforme"]["fraction_stable"]}
    R.t("LI-02/03 phantom listo")
    # ---------------- LI-01: sensibilidad de las features al dominio/representación
    with tracked(R.reg, "LI-01 dominio/representación", "features cambian entre dominios", G.CHAR_EXPLORATORY, "A vs B", ph, {}, R.seed, res) as run:
        pick_a = [im for im in cohA.images if part[im.image_id] == "val"][:16]
        pick_b = cohB.images[:16]
        FA, FB = {}, {}
        for pick, F in ((pick_a, FA), (pick_b, FB)):
            for im in pick:
                L = loaded[im.image_id]
                o = characterize_image(L, qc_cfg, source_id=SRC_A if F is FA else SRC_B, only_regions={"whole_breast"}, bcqe_variant="B0")
                for f in o.bundle.features:
                    if f["region_id"] == "whole_breast" and f["value"] is not None:
                        F.setdefault(f["name"], []).append(f["value"])
        shift = []
        for n in sorted(set(FA) & set(FB)):
            a, b = np.array(FA[n]), np.array(FB[n])
            sd = np.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2)
            shift.append({"feature": n, "std_mean_diff": float((a.mean() - b.mean()) / sd) if sd > 0 else float("nan")})
        shift.sort(key=lambda r: -abs(r["std_mean_diff"]) if np.isfinite(r["std_mean_diff"]) else 0)
        L1["domain_shift"] = {"n_features": len(shift), "fraction_abs_d_gt_0.8": float(np.mean([abs(r["std_mean_diff"]) > 0.8 for r in shift])),
                              "top5": shift[:5], "interpretation": "Diferencias descriptivas A vs B; justifica atlas POR DOMINIO, sin fusión."}
        run["metrics"] = {"fraction_abs_d_gt_0.8": L1["domain_shift"]["fraction_abs_d_gt_0.8"]}
    R.t("LI-01 listo")
    # ---------------- LI-04: estabilidad de patrones (solo train) + control negativo
    with tracked(R.reg, "LI-04 estabilidad de patrones", "los patrones superan el control negativo", G.BCQE_UNSUPERVISED, SRC_A, ph,
                 {"c": 3, "n_boot": 12}, R.seed, res) as run:
        rng = np.random.default_rng(R.seed)
        train_p = split.patients("train")
        Xp = {p: [] for p in train_p}
        names_stack = None
        for im in cohA.images:
            if im.patient_id in Xp:
                L = loaded[im.image_id]
                stack, names_stack = pixel_feature_stack(L.pixels, prep[im.image_id]["breast"])
                ys, xs = np.nonzero(prep[im.image_id]["breast"])
                idx = rng.choice(len(ys), min(150, len(ys)), replace=False)
                Xp[im.patient_id].append(stack[ys[idx], xs[idx]])
        Xp = {p: np.vstack(v) for p, v in Xp.items()}
        rep_id = loaded[cohA.images[0].image_id].representation_id
        scope = FitScope("train", SRC_A, "A", rep_id, tuple(sorted(Xp)))
        wrong_part_blocked = False
        try:
            PatternAtlas.fit(Xp, names_stack, FitScope("val", SRC_A, "A", rep_id, tuple(sorted(Xp))))
        except LeakageError:
            wrong_part_blocked = True
        atlas = PatternAtlas.fit(Xp, names_stack, scope, "fcm", 3, seed=R.seed)
        real = pattern_stability(Xp, names_stack, scope, 3, "fcm", n_boot=12, seed=R.seed, null=False)
        nul = pattern_stability(Xp, names_stack, scope, 3, "fcm", n_boot=12, seed=R.seed, null=True)
        exceeds = structure_exceeds_null(real, nul, sap["pattern_null_margin"])
        out_scope_blocked = False
        try:
            atlas.apply(Xp[train_p[0]][:5], FitScope("apply", SRC_B, "B", "otra", ()))
        except FailClosed:
            out_scope_blocked = True
        S["atlas"], S["atlas_scope"] = atlas, scope
        L1["patterns"] = {"real": real, "null": nul, "margin": sap["pattern_null_margin"], "structure_exceeds_null": exceeds,
                          "fit_on_non_train_blocked": wrong_part_blocked, "apply_out_of_scope_blocked": out_scope_blocked,
                          "atlas_manifest_hash": atlas.manifest({"ari_mean": real["ari_mean"]}).content_hash(),
                          "identity": "NON_ANATOMICAL_PATTERN (rango de brillo relativo)"}
        run["metrics"] = {"ari_real": real["ari_mean"], "ari_null": nul["ari_mean"], "exceeds_null": exceeds}
    R.t(f"LI-04 listo (ARI real {real['ari_mean']:.2f} vs nulo {nul['ari_mean']:.2f})")
    # ---------------- LI-06: anatomía
    with tracked(R.reg, "LI-06 anatomía", "el ROI contiene hallazgos; comparación heurístico vs supervisado", G.ANATOMY_SEG, SRC_A, ph, {}, R.seed, res) as run:
        val = [im for im in cohA.images if part[im.image_id] == "val"]
        trn = [im for im in cohA.images if part[im.image_id] == "train"]
        sup_b = SupervisedSegmenter(2, False, 1200, R.seed).fit(
            [(loaded[im.image_id].pixels, loaded[im.image_id].valid_mask, im.breast.astype(int), "left") for im in trn[::2]])
        sup_p = SupervisedSegmenter(2, True, 1200, R.seed).fit(
            [(loaded[im.image_id].pixels, prep[im.image_id]["roi"], im.pectoral.astype(int),
              "left" if im.laterality == "R" else "right") for im in trn if im.view == "MLO"][:40])
        rows = []
        for im in val:
            L = loaded[im.image_id]
            h_b = prep[im.image_id]["breast"]
            sr = sup_b.segment(L.pixels, L.valid_mask)
            s_b = largest_component(sr.labels == 1)
            row = {"patient": im.patient_id, "dice_heur": dice(h_b, im.breast), "dice_sup": dice(s_b, im.breast),
                   "hd95_heur": hd95(h_b, im.breast), "hd95_sup": hd95(s_b, im.breast)}
            if im.view == "MLO":
                pr = sup_p.segment(L.pixels, prep[im.image_id]["roi"], "left" if im.laterality == "R" else "right")
                row["pect_dice_heur"] = dice(prep[im.image_id]["pect"], im.pectoral)
                row["pect_dice_sup"] = dice(largest_component(pr.labels == 1), im.pectoral)
            rows.append(row)
        ci = lambda k: cluster_bootstrap(lambda rs: float(np.mean([r[k] for r in rs if k in r])), [r for r in rows if k in r],
                                          lambda r: r["patient"], R.n_boot, R.seed)
        d_ci = cluster_bootstrap(lambda rs: float(np.mean([r["dice_sup"] - r["dice_heur"] for r in rs])), rows, lambda r: r["patient"], R.n_boot, R.seed)
        # contención de cajas de referencia (prueba necesaria, no suficiente)
        cont = {"roi_heuristic": [], "breast_heuristic": [], "breast_supervised": []}
        n_boxes = 0
        for im in val:
            if not im.lesion_boxes:
                continue
            boxes = [BoxAnnotation(im.image_id, *b) for b in im.lesion_boxes]
            n_boxes += len(boxes)
            sr = largest_component(sup_b.segment(loaded[im.image_id].pixels, loaded[im.image_id].valid_mask).labels == 1)
            for key, m in (("roi_heuristic", prep[im.image_id]["roi"]), ("breast_heuristic", prep[im.image_id]["breast"]), ("breast_supervised", sr)):
                cont[key] += [b["contained"] for b in box_containment(m, boxes)["per_box"]]
        L1["anatomy"] = {
            "n_val_images": len(rows), "n_val_boxes": n_boxes,
            "breast_dice_heuristic": {k: round(v, 4) for k, v in ci("dice_heur").items() if k in ("point", "lo", "hi")},
            "breast_dice_supervised": {k: round(v, 4) for k, v in ci("dice_sup").items() if k in ("point", "lo", "hi")},
            "dice_diff_sup_minus_heur": {k: round(v, 4) for k, v in d_ci.items() if k in ("point", "lo", "hi")},
            "pectoral_dice_heuristic": round(ci("pect_dice_heur")["point"], 4), "pectoral_dice_supervised": round(ci("pect_dice_sup")["point"], 4),
            "hd95_px_heuristic_median": float(np.median([r["hd95_heur"] for r in rows])), "hd95_px_supervised_median": float(np.median([r["hd95_sup"] for r in rows])),
            "box_containment": {k: float(np.mean(v)) if v else None for k, v in cont.items()},
            "noninferiority_vs_inter_reader": "NOT_EVALUABLE (sin variabilidad inter-lector: requiere cohorte experta real; BLOCKED)",
            "status": "PROTOTYPE_NOT_VALIDATED"}
        run["metrics"] = {"dice_heur": L1["anatomy"]["breast_dice_heuristic"]["point"], "dice_sup": L1["anatomy"]["breast_dice_supervised"]["point"],
                          "containment_roi": L1["anatomy"]["box_containment"]["roi_heuristic"]}
    R.t("LI-06 listo")
    # ---------------- LI-07: BCQE B0/B1/B2/B3
    with tracked(R.reg, "LI-07 BCQE", "BCQE se asocia con densidad de lector; B1≥B0", G.BCQE_DENSITY_AGREEMENT, SRC_A, ph, {}, R.seed, res) as run:
        score = {v: {} for v in ("B0", "B1", "B2")}
        for im in cohA.images:
            if part[im.image_id] == "test":
                continue                     # el test permanece intacto en BCQE también
            L = loaded[im.image_id]
            for v in ("B0", "B1", "B2"):
                r = bcqe(L.pixels, prep[im.image_id]["breast"], v, seed=R.seed)
                score[v].setdefault(im.patient_id, []).append(r.quantities["pattern_brightness_index"])
        tr_p, va_p = split.patients("train"), split.patients("val")
        out = {}
        for v in ("B0", "B1", "B2"):
            m = {p: float(np.mean(s)) for p, s in score[v].items()}
            out[v] = density_agreement([m[p] for p in tr_p], [cohA.patient_density[p] for p in tr_p],
                                       [m[p] for p in va_p], [cohA.patient_density[p] for p in va_p])
        # B3 supervisado + alineación cluster->tejido con referencia sintética
        trn = [im for im in cohA.images if part[im.image_id] == "train"]
        seg = bcqe_b3_fit([(loaded[im.image_id].pixels, prep[im.image_id]["breast"] & im.breast,
                            (im.tissue == 2).astype(int), "left") for im in trn[::2]], R.seed)
        d3, dal = [], []
        for im in [i for i in cohA.images if part[i.image_id] == "val"]:
            L = loaded[im.image_id]
            reg_m = prep[im.image_id]["breast"] & im.breast
            pr = seg.segment(L.pixels, reg_m)
            d3.append(dice(pr.labels == 1, (im.tissue == 2) & reg_m))
            b1 = bcqe(L.pixels, reg_m, "B1", seed=R.seed)
            dal.append(align_clusters_to_tissue(b1.hard, im.tissue, reg_m)["dice_by_class"].get(2, np.nan))
        L1["bcqe"] = {"density_agreement_val": {v: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in o.items() if k != "cuts"} for v, o in out.items()},
                      "b3_supervised_fg_dice_val": float(np.mean(d3)), "b1_clusters_aligned_to_reference_fg_dice_val": float(np.nanmean(dal)),
                      "note": "Asociación con densidad de lector; la identidad tisular solo existe donde hay referencia (aquí sintética)."}
        run["metrics"] = {f"kappa_{v}": out[v]["weighted_kappa"] for v in out}
    R.t("LI-07 listo")
    # ---------------- LI-08: mediciones con geometría conocida
    with tracked(R.reg, "LI-08 mediciones", "errores de medición acotados y mm bloqueado", G.CHAR_EXPLORATORY, "geometría-sintética", ph, {}, R.seed, res) as run:
        shapes = []
        for r in (8, 15, 25, 40):
            m = synth.disk_mask(128, 64, 64, r)
            rec = {x.name: x for x in measure_region(m)}
            shapes.append({"radius": r, "area_err_pct": 100 * (rec["area"].value - np.pi * r * r) / (np.pi * r * r),
                           "perimeter_err_pct": 100 * (rec["perimeter"].value - 2 * np.pi * r) / (2 * np.pi * r)})
        yy, xx = np.mgrid[0:128, 0:128]
        el = (((xx - 64) / 40) ** 2 + ((yy - 64) / 20) ** 2) <= 1
        rec = {x.name: x for x in measure_region(el)}
        mm_blocked = False
        try:
            PhysicalScale(0.1, 0.1, False).convert(100, "length")
        except FailClosed:
            mm_blocked = True
        mm_ok = PhysicalScale(0.1, 0.1, True).convert(100, "length")
        L1["measurements"] = {"disks": shapes, "ellipse_major_err_pct": 100 * (rec["major_axis_length"].value - 80) / 80,
                              "ellipse_minor_err_pct": 100 * (rec["minor_axis_length"].value - 40) / 40,
                              "mm_blocked_without_validated_geometry": mm_blocked, "mm_with_validated_geometry_example": mm_ok}
        run["metrics"] = {"max_abs_perimeter_err_pct": max(abs(s["perimeter_err_pct"]) for s in shapes), "mm_blocked": mm_blocked}
    # ---------------- bundles integrados de ejemplo -> archivo durable
    ex = [im for im in cohA.images if part[im.image_id] == "val"][:3]
    arts = []
    for im in ex:
        o = characterize_image(loaded[im.image_id], qc_cfg, source_id=SRC_A, atlas=S["atlas"], bcqe_variant="B1")
        rec = R.archive.put_bytes(json.dumps(o.bundle.to_dict(), sort_keys=True).encode(), "ImageCharacterizationBundle",
                                  {"image_id": im.image_id, "bundle_hash": o.bundle.content_hash()})
        arts.append({"image_id": im.image_id, "artifact_id": rec.artifact_id, "verify": R.archive.verify(rec.artifact_id),
                     "n_features": len(o.bundle.features), "n_measurements": len(o.bundle.measurements), "qc": o.bundle.qc["decision"]})
    qc_fail = characterize_image(loaded[ex[0].image_id].__class__(**{**loaded[ex[0].image_id].__dict__,
                                  "pixels": np.full_like(loaded[ex[0].image_id].pixels, 100.0)}), qc_cfg, source_id=SRC_A).bundle
    L1["bundles"] = {"examples": arts, "qc_fail_abstains": qc_fail.uncertainty.get("abstained", False),
                     "qc_fail_has_features": len(qc_fail.features) > 0}
    # ---------------- control de acceso a ruta (guardias)
    blocked = []
    for task in (G.ANATOMY_SEG, G.DETECTION_FULL_FIELD):
        m = G.route(G.MAMMO_MX, task)
        try:
            G.require_ready(m, "train_supervised")
        except FailClosed as e:
            blocked.append({"task": task, "state": m.route_state.value})
    L1["guards"] = blocked
    res["line1_seconds"] = time.time() - t0
    R.t(f"Línea I completa ({time.time()-t0:.0f}s)")
    R.save()


# =============================================================================== ETAPA 3: Línea II
def _weights_bytes(det) -> bytes:
    import io
    b = io.BytesIO()
    np.savez(b, raw=det.raw_clf.W, guided=det.guided_clf.W if det.guided_clf else np.zeros(1))
    return b.getvalue()


def stage_line2(R: Run):
    from .evaluation import threshold_at_fp
    from scipy.ndimage import distance_transform_edt
    S, res = R.state, R.results
    t0 = time.time()
    sap = DEMO_SAP
    cohA, cohB, loaded, prep, part, split, atlas = S["cohA"], S["cohB"], S["loaded"], S["prep"], S["part"], S["split"], S["atlas"]
    L1 = res["line1"]
    L2 = res.setdefault("line2", {})
    fps, prim = sap["fp_points"], sap["primary_fp_point"]
    # ------------- gates de elegibilidad de canales de Línea I (pre-especificados)
    elig = {"A1": L1["anatomy"]["box_containment"]["breast_heuristic"] >= sap["gates"]["anatomy_box_containment_min"],
            "A2": bool(L1["patterns"]["structure_exceeds_null"]),
            "A3": L1["bcqe"]["density_agreement_val"]["B1"]["weighted_kappa"] >= sap["gates"]["bcqe_weighted_kappa_min"]}
    elig["A4"] = all(elig[k] for k in ("A1", "A2", "A3"))
    routes = {}
    for v in ("A0", "A1", "A2", "A3", "A4"):
        task = G.DETECTION_FULL_FIELD if v == "A0" else G.DETECTION_GUIDED
        ev = G.RouteEvidence(split_hash=split.content_hash(), protocol_hash="pending", reference_kind="reader_boxes",
                             coverage_kind=CoverageKind.FULL_FIELD_ADJUDICATED, aux_channels_eligible=(v == "A0") or elig[v])
        m = G.route(SRC_A, task, ev, profiles=R.profiles, compat_table=R.compat)
        routes[v] = {"state": m.route_state.value, "reason": m.decision_reason}
    confirmatory = [v for v in ("A1", "A2", "A3", "A4") if routes[v]["state"] == "READY_FOR_TASK_ADAPTER"]
    exploratory = [v for v in ("A1", "A2", "A3", "A4") if v not in confirmatory]
    L2["eligibility"] = {"channel_gates": elig, "routes": routes, "confirmatory_variants": confirmatory, "exploratory_variants": exploratory,
                         "rule": "Un canal de Línea I que no pasa su gate NO entra al contraste confirmatorio ni al test sellado."}
    R.t(f"gates de canales: {elig} -> confirmatorios {confirmatory}, exploratorios {exploratory}")
    # ------------- canales auxiliares + items (campo completo siempre)
    def tag(src, dom, rep):
        return f"{src}|{dom}|{rep}"
    det_tag = tag(atlas.scope.source_id, atlas.scope.domain, atlas.scope.representation_id)
    items = {}
    for coh, src, dom in ((cohA, SRC_A, "A"), (cohB, SRC_B, "B")):
        for k, im in enumerate(coh.images):
            L, pr = loaded[im.image_id], prep[im.image_id]
            stack, _ = pixel_feature_stack(L.pixels, pr["breast"])
            ys, xs = np.nonzero(pr["breast"])
            pm, ok = None, True
            try:
                U = atlas.apply(stack[ys, xs], FitScope("apply", src, dom, L.representation_id, ()))
                pm = np.zeros((atlas.c,) + pr["breast"].shape, np.float32)
                pm[:, ys, xs] = U.T
            except FailClosed:
                ok = False                      # fuera del alcance del atlas -> fallback a raw
            bc = bcqe(L.pixels, pr["breast"], "B1")
            aux = AuxChannels(pr["breast"], pr["pect"], pm, bc.memberships, ok, tag(src, dom, L.representation_id))
            boxes, rec = im.annotate("full_field", np.random.default_rng([R.seed, k, 7 if dom == "B" else 3]), src)
            items[im.image_id] = DetItem(im.image_id, im.patient_id, im.view, L.pixels, L.valid_mask, boxes, rec, aux)
    R.t(f"canales auxiliares construidos ({time.time()-t0:.0f}s)")
    byp = lambda coh, part_name: [items[i.image_id] for i in coh.images if part[i.image_id] == part_name] if coh is cohA else [items[i.image_id] for i in coh.images]
    train, val, test, ext = byp(cohA, "train"), byp(cohA, "val"), byp(cohA, "test"), byp(cohB, None)
    L2["data"] = {"train_images": len(train), "val_images": len(val), "test_images": len(test), "external_images": len(ext),
                  "train_lesions": sum(len(i.boxes) for i in train), "val_lesions": sum(len(i.boxes) for i in val),
                  "test_lesions": sum(len(i.boxes) for i in test), "external_lesions": sum(len(i.boxes) for i in ext)}
    # ------------- protocolo congelado
    proto = G.Protocol("DET-ABL-1", G.DETECTION_GUIDED, SRC_A, "synthetic-1", "reader_boxes FULL_FIELD_ADJUDICATED (sintético)",
                       split.content_hash(), ("sensitivity@FPpi", "paired_difference_vs_A0"), tuple(fps), sap["hit_criterion"],
                       tuple(f"{v}-A0" for v in confirmatory), tuple(sap["seeds"]),
                       {"primary_fp": prim, "gates": sap["gates"], "confirmatory": confirmatory, "exploratory": exploratory,
                        "detector_cfg": vars(DetectionConfig())})
    ph = proto.validate().content_hash()
    L2["protocol_hash"] = ph
    # ------------- entrenamiento (solo train) y evaluación en desarrollo (val)
    dets = {}
    variants = [("A0", s) for s in sap["seeds"]] + [("A1", 0), ("A2", 0), ("A3", 0)] + [("A4", s) for s in sap["seeds"]]
    with tracked(R.reg, "LII ablación A0–A4", "los canales de Línea I mejoran sens@FP vs raw full-field", G.DETECTION_GUIDED, SRC_A, ph,
                 {"variants": [f"{a}:{b}" for a, b in variants]}, R.seed, res) as run:
        for v, sd in variants:
            d = FullFieldDetector(v, sd, scope_tag=det_tag).fit(train)
            dets[(v, sd)] = d
            rec = R.archive.put_checkpoint(_weights_bytes(d), experiment_id=run["experiment_id"], run_id=run["run_id"],
                                           model_version=d.model_version, role="candidate", epoch=0,
                                           selection_metric="val_sens@1FPpi", metric_direction="max",
                                           selection_reason="modelo cerrado (regresión logística L-BFGS; sin épocas)",
                                           protocol_hash=ph, source_id=SRC_A)
            R.reg.attach_artifact(run["run_id"], rec.artifact_id, f"checkpoint:{v}:seed{sd}")
        R.t(f"detectores entrenados ({time.time()-t0:.0f}s)")

        def evaluate(det, its):
            return [match_image(it.image_id, it.patient_id, det.detect(it), it.boxes, fp_eligible_mask(it.coverage), sap["hit_criterion"]) for it in its]
        dev = {k: evaluate(d, val) for k, d in dets.items()}
        dev_tab = {}
        for v in ("A0", "A1", "A2", "A3", "A4"):
            r = dev[(v, 0)]
            ci = sens_fp_ci(r, fps, R.n_boot, R.seed)
            dev_tab[v] = {"sens@fp": {str(f): round(sensitivity_at_fp(r, f), 4) for f in fps},
                          "sens@1_ci": [round(ci[prim]["lo"], 4), round(ci[prim]["hi"], 4)],
                          "unconstrained": round(sensitivity_unconstrained(r), 4), "pAUC_0_2": round(partial_froc_auc(r, 2.0), 4),
                          "patient_sensitivity": round(patient_sensitivity(r), 4), "status": "confirmatory" if v in confirmatory or v == "A0" else "exploratory"}
        seeds_tab = {v: [round(sensitivity_at_fp(dev[(v, s)], prim), 4) for s in sap["seeds"]] for v in ("A0", "A4")}
        pdiff, pv = {}, {}
        for v in ("A1", "A2", "A3", "A4"):
            pdiff[v] = {k: (round(x, 4) if isinstance(x, float) else x) for k, x in paired_difference(dev[(v, 0)], dev[("A0", 0)], prim, R.n_boot, R.seed).items()}
            if v in confirmatory:
                pv[v] = pdiff[v]["p_two_sided"]
        hadj = holm(pv) if pv else {}
        for v in pdiff:
            pdiff[v]["holm_adjusted_p"] = round(hadj[v], 4) if v in hadj else None
        better = [v for v in confirmatory if pdiff[v]["lo"] > 0]
        selected = max(better, key=lambda v: dev_tab[v]["sens@fp"][str(prim)]) if better else "A0"
        L2["development"] = {"table": dev_tab, "seed_variability_sens@1": seeds_tab, "paired_vs_A0": pdiff, "selected_by_dev_rule": selected,
                             "selection_rule": "variante confirmatoria con IC pareado >0 y mayor sens@1; si ninguna, A0 (baseline raw)"}
        # ------------- calibración (honesta) sobre detecciones adjudicables
        lab = [x for r in dev[("A0", 0)] for x in r.det_labels]
        if lab:
            p, y = np.array([a for a, _ in lab]), np.array([b for _, b in lab])
            L2["calibration_A0_val"] = {"brier": brier(p, y), "ece": ece(p, y), "n_detections": len(y), "prevalence": float(y.mean()),
                                        "note": "El clasificador se entrena con negativos submuestreados: los scores NO son probabilidades calibradas; solo ordenan."}
        # ------------- fallback a raw con canal auxiliar corrupto
        bad = []
        for it in val[:12]:
            b = DetItem(it.image_id, it.patient_id, it.view, it.pixels, it.valid, it.boxes, it.coverage,
                        AuxChannels(it.aux.breast_mask, it.aux.pectoral_mask, np.full_like(it.aux.pattern_memberships, np.nan)
                                    if it.aux.pattern_memberships is not None else None, it.aux.composition_memberships, True, it.aux.scope_tag))
            bad.append(b)
        fb_ok, fb_used = True, 0
        for it in bad:
            guided_out = dets[("A2", 0)].detect(it)
            raw_out = dets[("A0", 0)].detect(it)
            fb_used += sum(d.fallback_used for d in guided_out)
            fb_ok &= len(guided_out) == len(raw_out) and all(abs(a.score - b.score) < 1e-9 for a, b in zip(guided_out, raw_out))
        L2["fallback_corrupt_channel"] = {"all_detections_flagged_fallback": fb_used > 0, "identical_to_raw_baseline": bool(fb_ok)}
        # ------------- políticas de cobertura
        pos_only_items = []
        for k, it in enumerate(train):
            im = cohA.by_id()[it.image_id]
            bx, rc = im.annotate("positives_only", np.random.default_rng([R.seed, k, 11]), SRC_A)
            pos_only_items.append(DetItem(it.image_id, it.patient_id, it.view, it.pixels, it.valid, bx, rc, None))
        blocked_msg = None
        try:
            FullFieldDetector("A0", 0).fit(pos_only_items)
        except FailClosed as e:
            blocked_msg = str(e)
        t_items = []
        for k, it in enumerate(test):
            im = cohA.by_id()[it.image_id]
            for pol in ("positives_only", "partial"):
                pass
            bx, rc = im.annotate("positives_only", np.random.default_rng([R.seed, k, 13]), SRC_A)
            bp, rp = im.annotate("partial", np.random.default_rng([R.seed, k, 17]), SRC_A)
            t_items.append((it, bx, rc, bp, rp, im))
        d0 = dets[("A0", 0)]
        outs = [d0.detect(it) for it, *_ in t_items]
        ev_full = [match_image(it.image_id, it.patient_id, o, it.boxes, fp_eligible_mask(it.coverage)) for (it, *_), o in zip(t_items, outs)]
        ev_pos = [match_image(it.image_id, it.patient_id, o, bx, fp_eligible_mask(rc)) for (it, bx, rc, bp, rp, im), o in zip(t_items, outs)]
        ev_par = [match_image(it.image_id, it.patient_id, o, bp, fp_eligible_mask(rp)) for (it, bx, rc, bp, rp, im), o in zip(t_items, outs)]
        thr = threshold_at_fp(dev[("A0", 0)], prim)
        L2["coverage_policies"] = {
            "train_on_positives_only_blocked": blocked_msg is not None, "block_message": blocked_msg,
            "test_full_field": {"n_gt": sum(r.n_gt for r in ev_full), "fp_valid": all(r.fp_valid for r in ev_full),
                                "fp_total": sum(len([s for s in r.fp_scores if s >= thr]) for r in ev_full)},
            "test_positives_only": {"n_gt_annotated": sum(r.n_gt for r in ev_pos), "n_gt_true": sum(r.n_gt for r in ev_full),
                                    "fp_valid": any(r.fp_valid for r in ev_pos), "fp_total": sum(len(r.fp_scores) for r in ev_pos),
                                    "unadjudicated_detections": sum(r.n_unadjudicated for r in ev_pos)},
            "test_partial": {"n_gt_annotated": sum(r.n_gt for r in ev_par), "fp_total_at_dev_threshold": sum(len([s for s in r.fp_scores if s >= thr]) for r in ev_par),
                             "unadjudicated_detections": sum(r.n_unadjudicated for r in ev_par)},
            "interpretation": "Con solo-positivos no hay FP válidos (todo sin match es no adjudicable); con cobertura parcial, FP solo dentro del área cubierta."}
        # ------------- estratificación, exclusión por ROI y teselado (sobre val, A0)
        ids = cohA.by_id()
        edt_cache = {}

        def stratum(image_id, gb, label):
            im = ids.get(image_id)
            if im is None:
                return "NA"
            if image_id not in edt_cache:
                edt_cache[image_id] = distance_transform_edt(im.breast)
            cx, cy = int((gb[0] + gb[2]) / 2), int((gb[1] + gb[3]) / 2)
            per = "periférica" if edt_cache[image_id][min(cy, im.shape[0] - 1), min(cx, im.shape[1] - 1)] < 12 else "central"
            inside = bool(prep[image_id]["breast"][min(cy, im.shape[0] - 1), min(cx, im.shape[1] - 1)])
            return f"{label}|{per}|{'dentro_ROI' if inside else 'FUERA_ROI'}"
        L2["strata_val_A0"] = stratified_sensitivity(dev[("A0", 0)], stratum)
        tiled = [match_image(it.image_id, it.patient_id, dets[("A0", 0)].detect_tiled(it), it.boxes, fp_eligible_mask(it.coverage)) for it in val[:16]]
        L2["tiling"] = {"unconstrained_sens_tiled_16img": sensitivity_unconstrained(tiled),
                        "unconstrained_sens_full_field_16img": sensitivity_unconstrained(dev[("A0", 0)][:16]),
                        "coordinate_roundtrip_ok": all(CoordTransform(x, y).to_tile(CoordTransform(x, y).to_original((1.0, 2.0, 3.0, 4.0))) == (1.0, 2.0, 3.0, 4.0)
                                                       for x, y in ((0, 0), (64, 32), (13, 99)))}
        # ------------- TEST SELLADO: una sola apertura para el protocolo congelado
        access = R.sealed.open_test(proto, "stage_line2", "FINAL_EVALUATION")
        assert access.protocol_hash == ph
        tvars = ["A0"] + confirmatory
        tst = {v: evaluate(dets[(v, 0)], test) for v in tvars}
        test_tab, ptd, pvt = {}, {}, {}
        for v in tvars:
            ci = sens_fp_ci(tst[v], fps, R.n_boot, R.seed)
            test_tab[v] = {"sens@fp": {str(f): round(sensitivity_at_fp(tst[v], f), 4) for f in fps},
                           "sens@1_ci": [round(ci[prim]["lo"], 4), round(ci[prim]["hi"], 4)], "unconstrained": round(sensitivity_unconstrained(tst[v]), 4)}
            if v != "A0":
                ptd[v] = {k: (round(x, 4) if isinstance(x, float) else x) for k, x in paired_difference(tst[v], tst["A0"], prim, R.n_boot, R.seed).items()}
                pvt[v] = ptd[v]["p_two_sided"]
        ha = holm(pvt) if pvt else {}
        for v in ptd:
            ptd[v]["holm_adjusted_p"] = round(ha[v], 4)
        # operación en test al umbral fijado en desarrollo (sin reajuste)
        at_dev_thr = {}
        for v in tvars:
            thv = threshold_at_fp(dev[(v, 0)], prim)
            tp = sum(1 for r in tst[v] for s in r.tp_scores if s is not None and s >= thv)
            fpn = sum(1 for r in tst[v] for s in r.fp_scores if s >= thv)
            at_dev_thr[v] = {"dev_threshold": round(thv, 4), "test_sensitivity": round(tp / max(1, sum(r.n_gt for r in tst[v])), 4),
                             "test_fp_per_image": round(fpn / len(tst[v]), 4)}
        second, wrong_purpose = False, False
        try:
            R.sealed.open_test(proto, "stage_line2_retry", "FINAL_EVALUATION")
        except SealedTestViolation:
            second = True
        try:
            R.sealed.open_test(G.Protocol("tmp", G.DETECTION_GUIDED, SRC_A, "x", "y", "z", ("e",), (1.0,), "center_in_box", (), (0,)), "x", "TUNING")
        except SealedTestViolation:
            wrong_purpose = True
        L2["sealed_test"] = {"table": test_tab, "paired_vs_A0": ptd, "operating_point_at_dev_threshold": at_dev_thr,
                             "variants_evaluated": tvars, "exploratory_excluded": exploratory,
                             "second_opening_blocked": second, "tuning_purpose_blocked": wrong_purpose,
                             "denied_log": R.sealed.denied_log(), "protocol_hash": ph,
                             "warning": "Cohorte sintética pequeña: los IC son amplios; esto verifica el procedimiento, no el rendimiento clínico."}
        # ------------- prueba externa (otro dominio): guiados deben caer a raw
        extres = {}
        for v in ("A0", "A1", "A2", "A3", "A4"):
            outs_e = [dets[(v, 0)].detect(it) for it in ext]
            rr = [match_image(it.image_id, it.patient_id, o, it.boxes, fp_eligible_mask(it.coverage)) for it, o in zip(ext, outs_e)]
            extres[v] = {"sens@1": round(sensitivity_at_fp(rr, prim), 4), "unconstrained": round(sensitivity_unconstrained(rr), 4),
                         "fallback_detections": sum(d.fallback_used for o in outs_e for d in o), "n_detections": sum(len(o) for o in outs_e)}
        L2["external_domain_B"] = {"by_variant": extres, "note": "Canales de Línea I fuera de su dominio => fallback a raw (INV-04/INV-05)."}
        # ------------- OCEW (solo lectura) entre baseline y variante exploratoria/guiada
        exp_v = "A4"
        th_main, th_exp = threshold_at_fp(dev[("A0", 0)], prim), threshold_at_fp(dev[(exp_v, 0)], prim)
        recs = []
        for it in test:
            recs += compare_findings(it.image_id, dets[("A0", 0)].detect(it), it.boxes, dets[(exp_v, 0)].detect(it), it.coverage, th_main, th_exp)
        L2["ocew"] = {"main": "A0", "experimental": exp_v, "summary": summarize(recs), "n_records": len(recs),
                      "read_only": True, "note": "Sin promedios, sin voting, sin recalibración, sin actualizar pesos."}
        run["metrics"] = {"selected": selected, "dev_sens@1_A0": dev_tab["A0"]["sens@fp"][str(prim)],
                          "test_sens@1_A0": test_tab["A0"]["sens@fp"][str(prim)]}
    S["dets_meta"] = {f"{v}:{s}": d.model_version for (v, s), d in dets.items()}
    res["line2_seconds"] = time.time() - t0
    R.t(f"Línea II completa ({time.time()-t0:.0f}s)")
    R.save()


# =============================================================================== ETAPA 4: Línea III + cierre
def stage_line3(R: Run):
    S, res = R.state, R.results
    L3 = res.setdefault("line3", {})
    g = LinkageGraph()

    def E(a, ai, b, bi, c=LC.VERIFIED_EXACT, rv=RS.DOUBLE_REVIEWED):
        g.add_edge(LinkageEdge(a, ai, b, bi, "links", "synthetic-pathology-source", f"ev://{ai}->{bi}", "h" * 16, "synthetic", c, rv))

    def chain(lesion, proc, spec, rep, cat, c=LC.VERIFIED_EXACT, rv=RS.DOUBLE_REVIEWED, **kw):
        E(ET.LESION, lesion, ET.PROCEDURE, proc, c, rv)
        E(ET.PROCEDURE, proc, ET.SPECIMEN, spec, c, rv)
        E(ET.SPECIMEN, spec, ET.REPORT, rep, c, rv)
        g.add_report(PathologyReport(rep, spec, cat, kw.get("samp", True), kw.get("conc", True), kw.get("fu", None), RS.DOUBLE_REVIEWED, f"ev://{rep}"))
    chain("L1", "PR1", "S1", "R1", "MALIGNANT")
    chain("L3", "PR3", "S3", "R3", "BENIGN", fu=True)
    chain("L4", "PR4", "S4", "R4", "BENIGN", samp=False, fu=True)
    chain("L5", "PR5", "S5", "R5", "BENIGN", conc=False, fu=True)
    chain("L6", "PR6", "S6", "R6", "BENIGN")
    chain("L7", "PR7", "S7", "R7", "HIGH_RISK")
    chain("L8", "PR8", "S8", "R8", "MALIGNANT", c=LC.SOURCE_ASSERTED)
    E(ET.LESION, "L9", ET.PROCEDURE, "PR9")
    E(ET.LESION, "L10", ET.PROCEDURE, "PR9")
    E(ET.PROCEDURE, "PR9", ET.SPECIMEN, "S9")
    E(ET.SPECIMEN, "S9", ET.REPORT, "R9")
    g.add_report(PathologyReport("R9", "S9", "MALIGNANT", True, True, None, RS.DOUBLE_REVIEWED, "ev://R9"))
    chain("L11", "PR11", "S11", "R11", "MALIGNANT", rv=RS.SINGLE_REVIEWED)
    lesions = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11"]
    labels = {l: g.derive_label(l).label.value for l in lesions}
    skip_blocked = False
    try:
        E(ET.LESION, "L2", ET.SPECIMEN, "S1")
    except ContractViolation:
        skip_blocked = True
    agg_blocked = False
    try:
        g.image_level_label("img")
    except FailClosed:
        agg_blocked = True
    coh = eligible_cohort(g, lesions)
    # aislamiento: items LBSCR no pueden entrenar el detector; ruta LBSCR prohíbe alimentar el detector
    cohA, loaded = S["cohA"], S["loaded"]
    im = cohA.images[0]
    it = DetItem(im.image_id, im.patient_id, im.view, loaded[im.image_id].pixels, loaded[im.image_id].valid_mask, [], None, None)
    tag_items_for_lbscr([it])
    iso_blocked = False
    try:
        FullFieldDetector("A0").fit([it])
    except FailClosed:
        iso_blocked = True
    m = G.route(G.CBIS, G.LBSCR, G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", pathology_linkage_audited=True))
    route_iso = False
    try:
        G.require_ready(m, "feed_detector")
    except FailClosed:
        route_iso = True
    mal = G.route(G.CBIS, G.MALIGNANCY_CLASSIFICATION, G.RouteEvidence(rights_state="VERIFIED", aime_state="ADMITTED", pathology_linkage_audited=True))
    with tracked(R.reg, "LIII linkage lesión–espécimen", "reglas de etiqueta sin propagación", G.LBSCR, "synthetic-pathology", "n/a", {}, R.seed, res) as run:
        run["metrics"] = {"n_confirmed_eligible": len(coh.lesions)}
    L3.update({"labels": labels, "census": g.census(lesions), "eligible_cohort": coh.lesions, "n_excluded": len(coh.exclusions),
               "exclusion_examples": coh.exclusions[:4], "no_propagation_L2_same_patient_as_L1": labels["L2"] == "UNKNOWN",
               "ambiguous_specimen_blocks_both": labels["L9"] == "UNKNOWN" and labels["L10"] == "UNKNOWN",
               "chain_skip_blocked": skip_blocked, "image_level_aggregation_blocked": agg_blocked,
               "lbscr_items_blocked_for_detector": iso_blocked, "route_forbids_feed_detector": route_iso,
               "malignancy_route_state": mal.route_state.value, "cohort_purpose": coh.purpose,
               "note": "Datos sintéticos de linkage: verifica las reglas, no la concordancia radiológico-patológica real."})
    R.t("Línea III completa")
    R.save()


# =============================================================================== ETAPA 5: reporte
def stage_report(R: Run):
    from .reporting import dump_json, registry_summary, render_markdown
    from .status import truth_matrix, truth_matrix_markdown
    out = R.w / "reports"
    out.mkdir(exist_ok=True)
    rs = registry_summary(R)
    R.results["registry"] = rs
    md = render_markdown(R.results, rs)
    (out / "RUN_REPORT.md").write_text(md, encoding="utf-8")
    (out / "TRUTH_MATRIX.md").write_text("# Matriz de verdad técnica (INC-00)\n\n" + truth_matrix_markdown() + "\n", encoding="utf-8")
    dump_json({k: v for k, v in R.results.items() if k != "runs"} | {"truth_matrix": truth_matrix()}, str(out / "run_report.json"))
    R.t(f"reportes en {out}")
    R.save()
    return str(out / "RUN_REPORT.md")


def run_all(workdir, n_a=48, n_b=12, seed=0, n_boot=150, log=print):
    R = Run(workdir, n_a, n_b, seed, n_boot, log)
    for st in (stage_setup, stage_line1, stage_line2, stage_line3):
        st(R)
    return stage_report(R), R
