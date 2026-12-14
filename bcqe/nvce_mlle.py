"""Research-only NVCE/MLLE primitives for BCQE.

NVCE: feature-space hard-negative mining and independent probability calibration.
MLLE: connected-component localization and pixel-spacing-aware 2D measurements.
No function here diagnoses cancer or infers histology from FCM masks.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Optional
import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import minimize_scalar
from skimage.measure import label, regionprops

EPS = 1e-8


def _finite_matrix(x, name="features"):
    a = np.asarray(x, dtype=np.float32)
    if a.ndim != 2 or a.shape[0] < 1 or not np.isfinite(a).all():
        raise ValueError(f"{name} debe ser una matriz 2D finita y no vacía.")
    return a


def l2_normalize(x):
    a = _finite_matrix(x)
    return a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), EPS)


def cosine_distance_matrix(anchors, candidates):
    a, c = l2_normalize(anchors), l2_normalize(candidates)
    if a.shape[1] != c.shape[1]:
        raise ValueError("Anchors y candidates deben compartir dimensión.")
    return np.clip(1.0 - a @ c.T, 0.0, 2.0)


def mine_hard_negatives(anchor_vectors, negative_vectors, top_k=5, max_distance=2.0):
    """Return nearest confirmed negatives per anchor; never creates labels."""
    d = cosine_distance_matrix(anchor_vectors, negative_vectors)
    k = max(1, min(int(top_k), d.shape[1]))
    idx = np.argsort(d, axis=1)[:, :k]
    dist = np.take_along_axis(d, idx, axis=1)
    keep = dist <= float(max_distance)
    return [{"negative_indices": idx[i][keep[i]].astype(int).tolist(),
             "cosine_distances": dist[i][keep[i]].astype(float).tolist()}
            for i in range(d.shape[0])]


def triplet_margin_loss(anchor, positive, negative, margin=0.25):
    a, p, n = l2_normalize(anchor), l2_normalize(positive), l2_normalize(negative)
    if not (a.shape == p.shape == n.shape):
        raise ValueError("Los tres lotes deben tener la misma forma.")
    d_ap = np.sum((a-p)**2, axis=1)
    d_an = np.sum((a-n)**2, axis=1)
    return float(np.maximum(0.0, d_ap-d_an+float(margin)).mean())


def fit_temperature(logits, labels):
    """Fit scalar temperature on a dedicated calibration split only."""
    z = np.asarray(logits, dtype=np.float64).reshape(-1)
    y = np.asarray(labels, dtype=np.float64).reshape(-1)
    if z.shape != y.shape or len(y) < 10 or not np.isfinite(z).all():
        raise ValueError("Se requieren >=10 logits finitos y etiquetas alineadas.")
    if not np.isin(y, [0, 1]).all() or len(np.unique(y)) < 2:
        raise ValueError("La calibración requiere ambas clases (0 y 1).")
    def nll(log_t):
        t = np.exp(log_t)
        q = np.clip(1/(1+np.exp(-np.clip(z/t, -40, 40))), 1e-7, 1-1e-7)
        return float(-np.mean(y*np.log(q)+(1-y)*np.log(1-q)))
    opt = minimize_scalar(nll, bounds=(np.log(0.05), np.log(20.0)), method="bounded")
    if not opt.success:
        raise RuntimeError("No se pudo ajustar la temperatura.")
    return {"temperature": float(np.exp(opt.x)), "nll_calibration": float(opt.fun),
            "n_calibration": int(len(y)), "method": "scalar_temperature_scaling"}


def apply_temperature(logits, temperature):
    t = float(temperature)
    if not np.isfinite(t) or t <= 0:
        raise ValueError("Temperature debe ser positiva y finita.")
    z = np.asarray(logits, dtype=np.float64)
    return 1/(1+np.exp(-np.clip(z/t, -40, 40)))


def threshold_at_target_sensitivity(probabilities, labels, target_sensitivity=0.95):
    p = np.asarray(probabilities, dtype=np.float64).reshape(-1)
    y = np.asarray(labels).reshape(-1)
    if p.shape != y.shape or not np.isfinite(p).all() or not np.isin(y, [0,1]).all():
        raise ValueError("Probabilidades/etiquetas inválidas o desalineadas.")
    if not 0 < target_sensitivity <= 1 or not np.any(y == 1) or not np.any(y == 0):
        raise ValueError("Se requieren ambas clases y sensibilidad objetivo en (0,1].")
    candidates = np.unique(np.r_[0.0, p, 1.0])
    valid = []
    for th in candidates:
        pred = p >= th
        sens = float(np.sum(pred & (y==1))/np.sum(y==1))
        spec = float(np.sum((~pred) & (y==0))/np.sum(y==0))
        if sens >= target_sensitivity:
            valid.append((spec, sens, float(th)))
    best = max(valid, key=lambda x:(x[0],x[2]))
    return {"threshold": best[2], "sensitivity_calibration": best[1],
            "specificity_calibration": best[0], "target_sensitivity": float(target_sensitivity),
            "n_calibration": int(len(y)), "method": "max_specificity_at_target_sensitivity"}


def binary_calibration_metrics(probabilities, labels, bins=10):
    p = np.clip(np.asarray(probabilities, dtype=float).reshape(-1), 0, 1)
    y = np.asarray(labels, dtype=float).reshape(-1)
    if p.shape != y.shape or len(y)==0 or not np.isin(y,[0,1]).all():
        raise ValueError("Datos de calibración inválidos.")
    brier = float(np.mean((p-y)**2))
    ece = 0.0
    edges = np.linspace(0,1,int(bins)+1)
    for i in range(len(edges)-1):
        m = (p >= edges[i]) & (p < edges[i+1] if i < len(edges)-2 else p <= edges[i+1])
        if m.any(): ece += float(m.mean()*abs(p[m].mean()-y[m].mean()))
    return {"brier": brier, "ece": float(ece), "n": int(len(y)), "bins": int(bins)}


@dataclass
class LesionMeasurement2D:
    component_id: int
    centroid_row_px: float
    centroid_col_px: float
    bbox_height_px: int
    bbox_width_px: int
    area_px: int
    centroid_x_mm: Optional[float]
    centroid_y_mm: Optional[float]
    width_mm: Optional[float]
    height_mm: Optional[float]
    area_mm2: Optional[float]
    equivalent_diameter_mm: Optional[float]
    major_axis_mm: Optional[float]
    minor_axis_mm: Optional[float]
    calibration_status: str
    measurement_scope: str = "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE"
    measurement_source_type: str = "UNVERIFIED_MODEL_CANDIDATE_MASK"
    physical_units_valid: bool = False
    geometry_type: str = "PIXEL_MASK"


def measure_lesion_components(candidate_mask, pixel_spacing_mm=None,
                              scale_y=1.0, scale_x=1.0, min_area_px=3,
                              pixel_spacing_validated=False,
                              measurement_source_type="UNVERIFIED_MODEL_CANDIDATE_MASK"):
    """Measure connected 2D mask components.

    Physical units are deliberately unavailable unless PixelSpacing has been
    independently validated by the upstream image-QC/geometry contract.
    BOUNDING_BOX is not accepted here; use measure_bounding_box_2d().
    """
    m = np.asarray(candidate_mask, dtype=bool)
    if m.ndim != 2:
        raise ValueError("candidate_mask debe ser 2D.")
    allowed = {
        "EXPERT_MASK", "ADJUDICATED_MASK", "REVIEWER_VERIFIED_MASK",
        "UNVERIFIED_MODEL_CANDIDATE_MASK", "SYNTHETIC_PHANTOM_MASK",
    }
    if measurement_source_type not in allowed:
        raise ValueError("measurement_source_type inválido para medición de máscaras.")
    sy, sx = float(scale_y), float(scale_x)
    if not np.isfinite([sy, sx]).all() or sy <= 0 or sx <= 0:
        raise ValueError("Escalas inválidas.")
    spacing_ok = bool(pixel_spacing_validated and pixel_spacing_mm is not None)
    if spacing_ok:
        spacing = np.asarray(pixel_spacing_mm[:2], dtype=float)
        spacing_ok = bool(spacing.size == 2 and np.isfinite(spacing).all() and np.all(spacing > 0))
    if spacing_ok:
        row_mm = float(spacing[0]) * sy
        col_mm = float(spacing[1]) * sx
        status = "VALIDATED_PIXEL_SPACING"
    else:
        row_mm = col_mm = None
        status = "PIXELS_ONLY_NO_VALIDATED_SPACING"

    lab = label(m, connectivity=2)
    out = []
    for reg in regionprops(lab):
        if reg.area < int(min_area_px):
            continue
        minr, minc, maxr, maxc = reg.bbox
        cy, cx = map(float, reg.centroid)
        height_px, width_px = int(maxr-minr), int(maxc-minc)
        area_px = int(reg.area)
        if spacing_ok:
            area_mm2 = float(area_px * row_mm * col_mm)
            equivalent_diameter_mm = float(2.0 * np.sqrt(area_mm2 / np.pi))
            coords = np.asarray(reg.coords, dtype=np.float64)
            physical = np.column_stack([coords[:, 1] * col_mm, coords[:, 0] * row_mm])
            if len(physical) > 1:
                eigenvalues = np.linalg.eigvalsh(np.cov(physical, rowvar=False))
                axes = 4.0 * np.sqrt(np.maximum(eigenvalues[::-1], 0.0))
                major_axis_mm, minor_axis_mm = float(axes[0]), float(axes[1])
            else:
                major_axis_mm = minor_axis_mm = 0.0
            centroid_x_mm = (cx + 0.5) * col_mm
            centroid_y_mm = (cy + 0.5) * row_mm
            width_mm, height_mm = width_px * col_mm, height_px * row_mm
        else:
            area_mm2 = equivalent_diameter_mm = major_axis_mm = minor_axis_mm = None
            centroid_x_mm = centroid_y_mm = width_mm = height_mm = None
        out.append(asdict(LesionMeasurement2D(
            component_id=int(reg.label),
            centroid_row_px=cy,
            centroid_col_px=cx,
            bbox_height_px=height_px,
            bbox_width_px=width_px,
            area_px=area_px,
            centroid_x_mm=centroid_x_mm,
            centroid_y_mm=centroid_y_mm,
            width_mm=width_mm,
            height_mm=height_mm,
            area_mm2=area_mm2,
            equivalent_diameter_mm=equivalent_diameter_mm,
            major_axis_mm=major_axis_mm,
            minor_axis_mm=minor_axis_mm,
            calibration_status=status,
            measurement_source_type=measurement_source_type,
            physical_units_valid=spacing_ok,
        )))
    return out


def lesion_mask_metrics(prediction, reference):
    p=np.asarray(prediction,dtype=bool); r=np.asarray(reference,dtype=bool)
    if p.shape != r.shape or p.ndim != 2: raise ValueError("Máscaras 2D con igual forma requeridas.")
    inter=int(np.sum(p&r)); npix=int(p.sum()); nr=int(r.sum())
    dice=1.0 if npix+nr==0 else 2*inter/(npix+nr)
    iou=1.0 if npix+nr-inter==0 else inter/(npix+nr-inter)
    return {"dice":float(dice),"iou":float(iou),"predicted_area_px":npix,"reference_area_px":nr}


def extract_numeric_feature_vector(signal, roi_mask, low_intensity_cluster_mask,
                                   high_intensity_cluster_mask, unassigned_mask,
                                   lesion_mask=None, grid=(4,4)):
    """Build label-free descriptors from intensity-ranked candidate partitions.

    These are exploratory image/cluster descriptors, not anatomical or
    histopathologic tissue measurements.
    """
    x=np.asarray(signal,dtype=np.float32)
    roi=np.asarray(roi_mask,bool); low=np.asarray(low_intensity_cluster_mask,bool)
    high=np.asarray(high_intensity_cluster_mask,bool); unassigned=np.asarray(unassigned_mask,bool)
    if x.ndim!=2 or any(m.shape!=x.shape for m in (roi,low,high,unassigned)):
        raise ValueError("Imagen y máscaras deben compartir forma 2D.")
    if np.any((low&high)|(low&unassigned)|(high&unassigned)) or np.any((low|high|unassigned)&~roi):
        raise ValueError("Las máscaras de clusters deben ser disjuntas y estar dentro de ROI.")
    vals=x[roi & np.isfinite(x)]
    if len(vals)==0: raise ValueError("ROI sin intensidades finitas.")
    names=[]; values=[]
    def add(k,v): names.append(k); values.append(float(v) if np.isfinite(v) else float('nan'))
    for q in (5,25,50,75,95): add(f"intensity_p{q}",np.percentile(vals,q))
    add("intensity_mean",np.mean(vals)); add("intensity_std",np.std(vals))
    n=max(int(roi.sum()),1)
    add("low_intensity_cluster_fraction_roi",low.sum()/n)
    add("high_intensity_cluster_fraction_roi",high.sum()/n)
    add("unassigned_fraction_roi",unassigned.sum()/n)
    add("assigned_fraction_roi",(low.sum()+high.sum())/n)
    local_mean=ndi.uniform_filter(x,size=7)
    local_var=np.maximum(ndi.uniform_filter(x*x,size=7)-local_mean**2,0)
    local_sd=np.sqrt(local_var)
    add("local_sd_mean_roi",np.mean(local_sd[roi])); add("local_sd_p90_roi",np.percentile(local_sd[roi],90))
    gy,gx=np.gradient(x); grad=np.hypot(gy,gx)
    add("gradient_mean_roi",np.mean(grad[roi])); add("gradient_p90_roi",np.percentile(grad[roi],90))
    rows,cols=map(int,grid)
    if rows<1 or cols<1: raise ValueError("grid debe ser positivo.")
    for r in range(rows):
        y0,y1=round(r*x.shape[0]/rows),round((r+1)*x.shape[0]/rows)
        for c in range(cols):
            x0,x1=round(c*x.shape[1]/cols),round((c+1)*x.shape[1]/cols)
            local_roi=roi[y0:y1,x0:x1]; denom=int(local_roi.sum())
            frac=float(high[y0:y1,x0:x1].sum()/denom) if denom else 0.0
            add(f"high_intensity_cluster_fraction_grid_r{r+1}_c{c+1}",frac)
    lesion=np.zeros_like(roi) if lesion_mask is None else np.asarray(lesion_mask,bool)
    if lesion.shape!=x.shape: raise ValueError("lesion_mask con forma incorrecta.")
    if np.any(lesion&~roi): raise ValueError("lesion_mask debe estar dentro de ROI.")
    add("lesion_candidate_area_fraction_roi",lesion.sum()/n)
    add("lesion_candidate_component_count",len(measure_lesion_components(lesion,min_area_px=1)))
    vector=np.asarray(values,dtype=np.float32)
    return {"feature_names":names,"feature_vector":vector,
            "features":dict(zip(names,values)),
            "feature_semantics":"label-free image descriptors and intensity-ranked cluster fractions; not anatomy or pathology",
            "feature_schema_id":"TC04_NVCE_EXPLORATORY_0.2.0"}


def build_adjudicated_vector_bank(vectors, labels, sample_ids, review_status,
                                  expected_label=0):
    """Create a bank only from explicitly adjudicated samples of expected class."""
    x=_finite_matrix(vectors)
    y=np.asarray(labels).reshape(-1)
    ids=[str(v) for v in sample_ids]
    status=[str(v).strip().upper() for v in review_status]
    if not (len(x)==len(y)==len(ids)==len(status)):
        raise ValueError("Vectors, labels, sample_ids y review_status deben tener igual longitud.")
    if len(set(ids))!=len(ids):
        raise ValueError("sample_ids duplicados; resolver antes de crear el banco.")
    keep=(y==expected_label) & (np.asarray(status)=="ADJUDICATED")
    if not np.any(keep):
        raise ValueError("No hay muestras adjudicadas de la clase solicitada.")
    return {"vectors":l2_normalize(x[keep]),
            "sample_ids":[ids[i] for i in np.flatnonzero(keep)],
            "class_label":int(expected_label),
            "adjudication":"EXPERT_REVIEW_REQUIRED",
            "n":int(keep.sum())}


def validate_group_disjointness(train_groups, calibration_groups, test_groups):
    """Fail closed if patient/study grouping keys overlap across data partitions."""
    parts={"train":set(map(str,train_groups)),
           "calibration":set(map(str,calibration_groups)),
           "test":set(map(str,test_groups))}
    overlaps={}
    keys=list(parts)
    for i,a in enumerate(keys):
        for b in keys[i+1:]:
            common=sorted(parts[a]&parts[b])
            if common: overlaps[f"{a}__{b}"]=common
    if overlaps:
        raise ValueError(f"Data leakage: group IDs overlap across partitions: {overlaps}")
    return {"disjoint":True,"n_train_groups":len(parts['train']),
            "n_calibration_groups":len(parts['calibration']),"n_test_groups":len(parts['test'])}
