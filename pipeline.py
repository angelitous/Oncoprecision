"""Orquestación de Línea I: de una imagen DICOM cargada a un ImageCharacterizationBundle (sin embeddings opacos)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import __version__
from .anatomy import breast_roi_candidate, largest_component, pectoral_candidate_mlo
from .composition import BCQEResult, bcqe
from .contracts import ImageCharacterizationBundle
from .core import sha256_array
from .dicomio import LoadedImage
from .features import REGISTRY, compute_features
from .measurements import measure_region
from .patterns import FitScope, PatternAtlas
from .qc import QCConfig, image_qc
from .supervised import pixel_feature_stack

LIMITATIONS = (
    "Investigación retrospectiva; no es dispositivo médico ni produce afirmaciones diagnósticas.",
    "ROI/pectoral = candidato heurístico NO validado contra referencia experta.",
    "Clusters/patrones BCQE sin identidad tisular; memberships no son probabilidades calibradas.",
    "Features PROXY (p. ej. ruido) no son magnitudes físicas; conformidad IBSI no verificada.",
    "Mediciones en píxeles; milímetros solo con geometría validada.",
)


@dataclass
class CharacterizationOutputs:
    bundle: ImageCharacterizationBundle
    breast: np.ndarray
    pectoral: np.ndarray
    roi: object
    bcqe: Optional[BCQEResult]
    pattern_memberships: Optional[np.ndarray]


def characterize_image(L: LoadedImage, qc_cfg: QCConfig, *, source_id: str, atlas: Optional[PatternAtlas] = None,
                       bcqe_variant: str = "B1", feature_names: Optional[list] = None, with_region_features: bool = True,
                       only_regions: Optional[set] = None) -> CharacterizationOutputs:
    qc = image_qc(L.pixels, L.valid_mask, qc_cfg)
    H, W = L.pixels.shape
    meta = L.meta
    domain = meta.domain_key
    acq = {"manufacturer": meta.manufacturer, "model": meta.model, "view": meta.view, "laterality": meta.laterality,
           "domain_key": domain, "presentation_intent": meta.presentation_intent,
           "phi_fields_present_count": len(meta.phi_fields_present),
           "pixel_scale": {"source": L.scale.source, "mm_valid": L.scale.mm_valid, "unit_reported": "px"}}
    frame = {"frame": "original_image_pixels", "shape": [H, W], "origin": "top-left", "x": "columns", "y": "rows"}
    hashes = {"source": L.source_hash, "representation": L.representation_id}
    empty = np.zeros((H, W), bool)
    if qc.decision == "FAIL":
        b = ImageCharacterizationBundle(L.image_id, source_id, domain, L.representation.to_dict(), acq,
                                        {"metrics": qc.metrics, "flags": qc.flags, "decision": qc.decision,
                                         "config_status": qc.config_status},
                                        {"method": None, "status": "SKIPPED_QC_FAIL"}, (), {"status": "SKIPPED_QC_FAIL"}, (), (),
                                        {"abstained": True, "reason": "QC_FAIL"}, {"package": __version__}, "NONE",
                                        LIMITATIONS, frame, hashes).validate()
        return CharacterizationOutputs(b, empty, empty, None, None, None)
    roi = breast_roi_candidate(L.pixels, L.valid_mask)
    pect = pectoral_candidate_mlo(L.pixels, roi, meta.view)
    breast = roi.mask & ~pect
    hashes.update({"breast_mask": sha256_array(breast.astype(np.uint8)), "pectoral_mask": sha256_array(pect.astype(np.uint8))})
    anatomy = {"method": "multi_otsu_roi + heuristic_pectoral_mlo", "status": roi.status, "flags": roi.flags,
               "area_fraction_breast": float(breast.mean()), "pectoral_found": bool(pect.any())}
    if breast.sum() < 200:
        b = ImageCharacterizationBundle(L.image_id, source_id, domain, L.representation.to_dict(), acq,
                                        {"metrics": qc.metrics, "flags": qc.flags, "decision": qc.decision,
                                         "config_status": qc.config_status},
                                        anatomy, (), {"status": "SKIPPED_NO_BREAST_REGION"}, (), (),
                                        {"abstained": True, "reason": "NO_BREAST_REGION"}, {"package": __version__}, "NONE",
                                        LIMITATIONS, frame, hashes).validate()
        return CharacterizationOutputs(b, breast, pect, roi, None, None)
    bc = bcqe(L.pixels, breast, bcqe_variant)
    hashes["bcqe_hard"] = sha256_array(bc.hard)
    pm, pattern_refs = None, []
    if atlas is not None:
        stack, _names = pixel_feature_stack(L.pixels, breast)
        scope = FitScope("apply", source_id, domain.split("|")[-1] if False else atlas.scope.domain, L.representation_id, ())
        ys, xs = np.nonzero(breast)
        U = atlas.apply(stack[ys, xs], scope)
        pm = np.zeros((atlas.c,) + breast.shape, np.float32)
        pm[:, ys, xs] = U.T
        pattern_refs.append({"atlas_id": atlas.manifest().atlas_id, "c": atlas.c, "scope": [atlas.scope.source_id, atlas.scope.domain,
                                                                                         atlas.scope.representation_id],
                             "memberships_sha256": sha256_array(pm), "identity_status": "NON_ANATOMICAL_PATTERN"})
    feats, meas = [], []
    if with_region_features:
        regions = {"whole_breast": breast}
        if pect.any():
            regions["pectoral_candidate"] = pect
        for k in range(bc.centers.shape[0]):
            regions[f"bcqe_rank{k}"] = bc.hard == k
        for rid, m in regions.items():
            if only_regions is not None and rid not in only_regions:
                continue
            feats += [r.to_dict() for r in compute_features(L.pixels, m, region_id=rid, domain=domain,
                                                             representation_id=L.representation_id, source_hash=L.source_hash,
                                                             names=feature_names)]
        for rid in ("whole_breast", "pectoral_candidate"):
            if rid in regions:
                m = largest_component(regions[rid])
                if m.sum() >= 50:
                    meas += [{**vars(r), "region_id": rid} for r in measure_region(m)]
    unc = {"qc_flags": qc.flags, "anatomy": "heuristic_not_validated", "bcqe_uncertain_fraction": bc.quantities["uncertain_fraction"],
           "bcqe_converged": bc.converged}
    bundle = ImageCharacterizationBundle(
        L.image_id, source_id, domain, L.representation.to_dict(), acq,
        {"metrics": qc.metrics, "flags": qc.flags, "decision": qc.decision, "config_status": qc.config_status},
        anatomy, tuple(pattern_refs),
        {"variant": bc.variant, "quantities": bc.quantities, "identity_status": bc.identity_status, "config": bc.config,
         "notes": bc.notes, "centers_pattern_space": bc.centers.tolist(), "features": list(bc.feature_names)},
        tuple(feats), tuple(meas), unc,
        {"package": __version__, "feature_registry": {k: v.version for k, v in sorted(REGISTRY.items())}},
        "NONE", LIMITATIONS, frame, hashes).validate()
    return CharacterizationOutputs(bundle, breast, pect, roi, bc, pm)
