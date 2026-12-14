from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional
import hashlib
import io

import numpy as np
from scipy import ndimage as ndi
from skimage import filters, measure, morphology, color
from skimage.transform import resize
from PIL import Image

MAX_PROCESSING_SIDE = 1100
FCM_CHUNK_SIZE = 120_000


@dataclass
class ImageMetadata:
    source_type: str
    filename: str
    rows: int
    columns: int
    photometric_interpretation: Optional[str] = None
    image_type: Optional[str] = None
    view_position: Optional[str] = None
    laterality: Optional[str] = None
    manufacturer: Optional[str] = None
    pixel_spacing_mm: Optional[list[float]] = None
    pixel_spacing_validated: bool = False
    image_representation: str = "UNKNOWN"
    dicom_transfer_syntax: Optional[str] = None
    warnings: Optional[list[str]] = None
    processing_rows: Optional[int] = None
    processing_columns: Optional[int] = None
    scale_y: float = 1.0
    scale_x: float = 1.0


@dataclass
class Quantification:
    roi_area_px: int
    fat_area_px: int
    fibroglandular_area_px: int
    uncertain_area_px: int
    classified_area_px: int
    fibroglandular_area_percent_classified: Optional[float]
    fibroglandular_area_percent_total_roi: Optional[float]
    classification_coverage_percent: Optional[float]
    roi_area_cm2: Optional[float]
    fat_area_cm2: Optional[float]
    fibroglandular_area_cm2: Optional[float]
    threshold: Optional[float]
    uncertainty_band: Optional[float]
    reference_density_label: Optional[str]
    predicted_density_label: Optional[str] = None
    density_classification_status: str = "NOT_CALIBRATED"


def _safe_float_list(value: Any) -> Optional[list[float]]:
    try:
        vals = [float(x) for x in value]
        return vals if len(vals) >= 2 and all(np.isfinite(vals[:2])) and all(float(v) > 0 for v in vals[:2]) else None
    except Exception:
        return None


def _resize_for_processing(raw: np.ndarray, signal: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float]:
    h, w = raw.shape
    factor = min(1.0, MAX_PROCESSING_SIDE / max(h, w))
    if factor >= 1.0:
        return raw, signal, 1.0, 1.0
    new_h = max(16, int(round(h * factor)))
    new_w = max(16, int(round(w * factor)))
    raw_small = resize(raw, (new_h, new_w), order=1, preserve_range=True,
                       anti_aliasing=True).astype(np.float32)
    signal_small = resize(signal, (new_h, new_w), order=1, preserve_range=True,
                          anti_aliasing=True).astype(np.float32)
    return raw_small, signal_small, h / new_h, w / new_w


def load_uploaded_image(data: bytes, filename: str) -> tuple[np.ndarray, np.ndarray, ImageMetadata, str]:
    """Load a DICOM or raster image and create a processing-scale representation.

    Raw source files are not written to disk. DICOM patient identifiers are not
    placed in the metadata object. The returned image arrays may be downsampled
    to MAX_PROCESSING_SIDE for interactive research processing.
    """
    digest = hashlib.sha256(data).hexdigest()
    lower = filename.lower()
    warnings: list[str] = []

    if lower.endswith((".dcm", ".dicom", ".ima")) or data[:4] == b"DICM":
        try:
            import pydicom
            from pydicom.pixels import apply_modality_lut
        except ImportError as exc:
            raise RuntimeError("Falta pydicom. Instala dependencias con install_windows.bat o pip install -r requirements.txt.") from exc
        try:
            ds = pydicom.dcmread(io.BytesIO(data), force=True)
            pixels = np.asarray(ds.pixel_array)
        except Exception as exc:
            transfer = "UNKNOWN"
            try:
                transfer = str(ds.file_meta.TransferSyntaxUID)
            except Exception:
                pass
            raise ValueError(
                "No fue posible decodificar el DICOM. "
                f"TransferSyntaxUID={transfer}. Puede faltar un decodificador para compresión JPEG/JPEG2000. "
                f"Detalle: {type(exc).__name__}: {exc}"
            ) from exc

        if pixels.ndim == 3:
            if pixels.shape[-1] in (3, 4):
                pixels = color.rgb2gray(pixels[..., :3])
                warnings.append("El DICOM era RGB; se convirtió a escala de grises. Verifica que sea una mamografía convencional.")
            elif int(getattr(ds, "NumberOfFrames", 1) or 1) > 1:
                raise ValueError("DICOM multiframe: esta versión requiere seleccionar/exportar una proyección 2D individual.")
            else:
                raise ValueError(f"Dimensión DICOM no compatible: {pixels.shape}")
        if pixels.ndim != 2:
            raise ValueError(f"Se requiere una imagen 2D; dimensiones recibidas: {pixels.shape}.")

        try:
            modality_pixels = np.asarray(apply_modality_lut(pixels, ds), dtype=np.float64)
        except Exception:
            modality_pixels = pixels.astype(np.float64)
            warnings.append("No se pudo aplicar Modality LUT/Rescale; se utilizaron los valores almacenados.")

        photo = str(getattr(ds, "PhotometricInterpretation", "UNKNOWN")).upper()
        image_type_value = getattr(ds, "ImageType", None)
        image_type = "\\".join(str(x) for x in image_type_value) if image_type_value is not None else None
        image_type_upper = (image_type or "").upper()
        if "FOR PROCESSING" in image_type_upper:
            repr_type = "FOR PROCESSING"
        elif "FOR PRESENTATION" in image_type_upper:
            repr_type = "FOR PRESENTATION"
        else:
            repr_type = "UNKNOWN"
            warnings.append("ImageType no identifica claramente FOR PROCESSING/FOR PRESENTATION; revisar antes de interpretar intensidades.")

        finite = np.isfinite(modality_pixels)
        if not finite.any():
            raise ValueError("El DICOM no contiene valores de píxel finitos.")
        p_low, p_high = np.percentile(modality_pixels[finite], [0.5, 99.5])
        if p_high <= p_low:
            raise ValueError("La imagen DICOM tiene un rango de intensidad insuficiente.")
        normalized = np.clip((modality_pixels - p_low) / (p_high - p_low), 0, 1)
        if photo == "MONOCHROME1":
            normalized = 1.0 - normalized
        elif photo not in ("MONOCHROME2", "UNKNOWN"):
            warnings.append(f"PhotometricInterpretation={photo}; la polaridad requiere revisión manual.")

        spacing = _safe_float_list(getattr(ds, "PixelSpacing", None))
        if spacing is None:
            warnings.append("PixelSpacing no disponible: las áreas se informarán en píxeles, no en cm².")
        if repr_type != "FOR PROCESSING":
            warnings.append("La imagen no está confirmada como FOR PROCESSING. La señal puede depender del procesamiento del fabricante.")
        original_rows, original_cols = int(pixels.shape[0]), int(pixels.shape[1])
        meta = ImageMetadata(
            source_type="DICOM", filename=filename, rows=original_rows, columns=original_cols,
            photometric_interpretation=photo, image_type=image_type,
            view_position=str(getattr(ds, "ViewPosition", "")) or None,
            laterality=str(getattr(ds, "ImageLaterality", getattr(ds, "Laterality", ""))) or None,
            manufacturer=str(getattr(ds, "Manufacturer", "")) or None,
            pixel_spacing_mm=spacing, image_representation=repr_type,
            dicom_transfer_syntax=str(getattr(getattr(ds, "file_meta", None), "TransferSyntaxUID", "")) or None,
            warnings=warnings,
        )
        raw_small, signal_small, sy, sx = _resize_for_processing(modality_pixels.astype(np.float32), normalized.astype(np.float32))
        meta.processing_rows, meta.processing_columns = signal_small.shape
        meta.scale_y, meta.scale_x = sy, sx
        if sy > 1.0 or sx > 1.0:
            warnings.append(f"Imagen reducida para procesamiento interactivo; factores de escala y/x={sy:.3f}/{sx:.3f}.")
        return raw_small, signal_small, meta, digest

    try:
        img = Image.open(io.BytesIO(data)).convert("L")
        arr = np.asarray(img, dtype=np.float32)
    except Exception as exc:
        raise ValueError(f"Formato no compatible o imagen ilegible: {exc}") from exc
    if arr.ndim != 2 or min(arr.shape) < 16:
        raise ValueError("La imagen debe ser 2D y tener al menos 16 × 16 píxeles.")
    lo, hi = np.percentile(arr, [0.5, 99.5])
    if hi <= lo:
        raise ValueError("La imagen tiene un rango de intensidad insuficiente.")
    normalized = np.clip((arr - lo) / (hi - lo), 0, 1)
    original_rows, original_cols = arr.shape
    arr_small, signal_small, sy, sx = _resize_for_processing(arr, normalized.astype(np.float32))
    meta = ImageMetadata(
        source_type="RASTER", filename=filename, rows=int(original_rows), columns=int(original_cols),
        image_representation="RASTER_NOT_DICOM",
        warnings=["Imagen raster: sin metadatos DICOM ni calibración de adquisición. Úsese solo para pruebas técnicas."],
        processing_rows=int(signal_small.shape[0]), processing_columns=int(signal_small.shape[1]),
        scale_y=sy, scale_x=sx,
    )
    if sy > 1.0 or sx > 1.0:
        meta.warnings.append(f"Imagen reducida para procesamiento interactivo; factores de escala y/x={sy:.3f}/{sx:.3f}.")
    return arr_small, signal_small, meta, digest


def auto_breast_mask(signal: np.ndarray, threshold_floor: float = 0.035,
                     closing_radius: int = 5, min_component_fraction: float = 0.0005) -> np.ndarray:
    """First-pass breast ROI mask. Always requires visual correction/review."""
    x = np.asarray(signal, dtype=np.float32)
    if x.ndim != 2:
        raise ValueError("La segmentación requiere una matriz 2D.")
    vals = x[np.isfinite(x)]
    if vals.size == 0:
        raise ValueError("No hay píxeles válidos.")
    try:
        otsu = float(filters.threshold_otsu(vals))
    except Exception:
        otsu = float(np.percentile(vals, 40))
    threshold = max(float(threshold_floor), min(otsu * 0.55, 0.35))
    mask = x > threshold
    min_size = max(64, int(x.size * min_component_fraction))
    labels0 = measure.label(mask, connectivity=2)
    counts0 = np.bincount(labels0.ravel())
    keep0 = counts0 >= min_size
    keep0[0] = False
    mask = keep0[labels0]
    if closing_radius > 0:
        mask = morphology.closing(mask, footprint=morphology.disk(int(closing_radius)))
    mask = ndi.binary_fill_holes(mask)
    labels = measure.label(mask, connectivity=2)
    if labels.max() == 0:
        raise ValueError("No se detectó una región mamaria. Ajusta el umbral o verifica la polaridad.")
    counts = np.bincount(labels.ravel())
    counts[0] = 0
    result = labels == int(np.argmax(counts))
    if result.mean() > 0.98:
        raise ValueError("La máscara automática cubre casi toda la imagen; revisa la polaridad/contraste.")
    if result.sum() < x.size * 0.01:
        raise ValueError("La máscara automática es demasiado pequeña; ajusta polaridad o umbral.")
    return result.astype(bool)


def apply_manual_mask_edits(original_mask: np.ndarray, canvas_rgba: Optional[np.ndarray]) -> np.ndarray:
    if canvas_rgba is None:
        return original_mask.astype(bool)
    arr = np.asarray(canvas_rgba)
    if arr.ndim != 3 or arr.shape[-1] < 3:
        return original_mask.astype(bool)
    gray = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2])
    edited = gray > 127
    if edited.shape != original_mask.shape:
        edited = resize(edited.astype(np.float32), original_mask.shape, order=0,
                        preserve_range=True, anti_aliasing=False) > 0.5
    return edited.astype(bool)


def _make_tissue_features(signal: np.ndarray, roi: np.ndarray,
                           feature_profile: str = "INTENSITY_ONLY_B0") -> tuple[np.ndarray, np.ndarray]:
    """Build the declared feature profile; interactive B0 is intensity-only."""
    x = np.asarray(signal, dtype=np.float32)
    vals = x[roi & np.isfinite(x)]
    if vals.size < 100:
        raise ValueError("La ROI contiene muy pocos píxeles para construir características.")
    p1, p99 = np.percentile(vals, [1, 99])
    if p99 <= p1:
        p99 = p1 + 1e-6
    g = np.clip((x - p1) / (p99 - p1), 0, 1).astype(np.float32)
    if feature_profile == "INTENSITY_ONLY_B0":
        return g[roi].reshape(-1, 1).astype(np.float32), g
    if feature_profile != "MULTIFEATURE_B1_EXPLORATORY":
        raise ValueError("Perfil FCM desconocido.")
    local_mean = ndi.gaussian_filter(g, sigma=3.0)
    local_mean2 = ndi.gaussian_filter(g * g, sigma=3.0)
    local_sd = np.sqrt(np.maximum(local_mean2 - local_mean * local_mean, 0.0))
    grad_y = ndi.sobel(g, axis=0, mode="nearest")
    grad_x = ndi.sobel(g, axis=1, mode="nearest")
    grad = np.hypot(grad_y, grad_x)
    grad /= max(float(np.percentile(grad[roi], 99)), 1e-6)
    grad = np.clip(grad, 0, 1)
    raw = np.column_stack([g[roi], local_mean[roi], local_sd[roi], grad[roi]])
    median = np.median(raw, axis=0)
    q25, q75 = np.percentile(raw, [25, 75], axis=0)
    scale = np.maximum(q75 - q25, 1e-3)
    features = (raw - median) / scale
    features *= np.array([1.0, 0.45, 0.25, 0.15], dtype=np.float32)
    return features.astype(np.float32), g


def _fuzzy_c_means(features: np.ndarray, m: float = 2.0, max_iter: int = 80,
                   tol: float = 1e-4, chunk_size: int = FCM_CHUNK_SIZE,
                   random_state: int = 42) -> tuple[np.ndarray, np.ndarray, int]:
    """Deterministic, memory-bounded 3-cluster FCM.

    The algorithm processes distance/membership calculations in chunks to avoid
    materializing an N x 3 x D tensor for an entire mammogram. Membership values
    are fuzzy memberships, NOT calibrated probabilities or histologic truth.
    """
    features = np.asarray(features, dtype=np.float32)
    n, d = features.shape
    if n < 100:
        raise ValueError("La ROI contiene menos de 100 píxeles válidos.")
    if not np.isfinite(features).all():
        raise ValueError("La matriz de características contiene valores no finitos.")
    if m <= 1.0:
        raise ValueError("El parámetro FCM m debe ser mayor que 1.")

    rng = np.random.default_rng(int(random_state))
    centers = np.zeros((3, d), dtype=np.float32)
    first_target = float(np.median(features[:, 0]))
    first_idx = int(np.argmin(np.abs(features[:, 0] - first_target)))
    chosen = [first_idx]
    centers[0] = features[first_idx]
    min_d2 = np.sum((features - centers[0]) ** 2, axis=1, dtype=np.float32)

    # Deterministic k-means++-style seeding.
    for k in range(1, 3):
        probabilities = np.maximum(min_d2, 0).astype(np.float64)
        for ix in chosen:
            probabilities[ix] = 0.0
        total = float(probabilities.sum())
        if not np.isfinite(total) or total <= 1e-12:
            candidates = np.setdiff1d(np.arange(n), np.asarray(chosen), assume_unique=False)
            ix = int(candidates[0]) if len(candidates) else chosen[0]
        else:
            probabilities /= total
            ix = int(rng.choice(n, p=probabilities))
        chosen.append(ix)
        centers[k] = features[ix]
        d2 = np.sum((features - centers[k]) ** 2, axis=1, dtype=np.float32)
        min_d2 = np.minimum(min_d2, d2)

    power = 2.0 / (m - 1.0)
    eps = 1e-8
    membership = np.full((n, 3), 1.0 / 3.0, dtype=np.float32)
    iterations = 0

    for iteration in range(max_iter):
        weighted_sum = np.zeros((3, d), dtype=np.float64)
        weight_sum = np.zeros(3, dtype=np.float64)
        for start in range(0, n, chunk_size):
            stop = min(n, start + chunk_size)
            block = features[start:stop]
            distances = np.linalg.norm(block[:, None, :] - centers[None, :, :], axis=2)
            distances = np.maximum(distances, eps)
            ratios = (distances[:, :, None] / distances[:, None, :]) ** power
            u = 1.0 / np.maximum(np.sum(ratios, axis=2), eps)
            u = u.astype(np.float32, copy=False)
            membership[start:stop] = u
            um = np.power(u, m, dtype=np.float32)
            weighted_sum += um.T @ block
            weight_sum += um.sum(axis=0, dtype=np.float64)

        new_centers = (weighted_sum / np.maximum(weight_sum[:, None], eps)).astype(np.float32)
        delta = float(np.max(np.abs(new_centers - centers)))
        centers = new_centers
        iterations = iteration + 1
        if delta < tol:
            break

    order = np.argsort(centers[:, 0])
    return membership[:, order], centers[order], iterations


def tissue_segmentation(signal: np.ndarray, roi_mask: np.ndarray,
                        method: str = "Adaptive Fuzzy C-Means", manual_threshold: float = 0.50,
                        uncertainty_band: float = 0.025, fcm_confidence: float = 0.62,
                        smoothing_sigma: float = 0.0, random_state: int = 42,
                        fuzzifier: float = 2.0, max_iter: int = 80,
                        tolerance: float = 1e-4, chunk_size: int = FCM_CHUNK_SIZE,
                        feature_profile: str = "INTENSITY_ONLY_B0"
                        ) -> tuple[np.ndarray, np.ndarray, np.ndarray, Optional[float], dict]:
    """Return low/high intensity-rank candidate masks plus unassigned pixels.

    FCM is an unsupervised partition: cluster IDs are not anatomical tissue
    labels, histology, or calibrated probabilities. Legacy tuple semantics are
    retained for compatibility; callers must consult details["semantic_status"].
    """
    x = np.asarray(signal, dtype=np.float32)
    roi = np.asarray(roi_mask, dtype=bool) & np.isfinite(x)
    vals = x[roi]
    if vals.size < 100:
        raise ValueError("La ROI contiene muy pocos píxeles para segmentar.")

    if method == "Adaptive Fuzzy C-Means":
        if feature_profile == "INTENSITY_ONLY_B0" and smoothing_sigma != 0:
            raise ValueError("FCM B0 no aplica suavizado espacial; use smoothing_sigma=0.")
        features, normalized = _make_tissue_features(x, roi, feature_profile=feature_profile)
        U, centers, iterations = _fuzzy_c_means(
            features, m=fuzzifier, max_iter=max_iter, tol=tolerance,
            chunk_size=chunk_size, random_state=random_state
        )
        memberships = np.zeros((*x.shape, 3), dtype=np.float32)
        memberships[roi] = U
        if smoothing_sigma > 0:
            for k in range(3):
                memberships[..., k] = ndi.gaussian_filter(memberships[..., k], sigma=float(smoothing_sigma))
            memberships[~roi] = 0
            denom = memberships.sum(axis=2, keepdims=True)
            memberships = np.divide(memberships, np.maximum(denom, 1e-8),
                                    out=np.zeros_like(memberships), where=denom > 0)
        fat_mem, mid_mem, dense_mem = memberships[..., 0], memberships[..., 1], memberships[..., 2]
        fat = roi & (fat_mem >= fcm_confidence) & (fat_mem >= mid_mem) & (fat_mem >= dense_mem)
        fibroglandular = roi & (dense_mem >= fcm_confidence) & (dense_mem >= mid_mem) & (dense_mem > fat_mem)
        uncertain = roi & ~(fat | fibroglandular)
        cluster_map = np.full(x.shape, -1, dtype=np.int16)
        cluster_map[roi] = np.argmax(memberships[roi], axis=1).astype(np.int16)
        max_membership = np.max(memberships, axis=2)
        details = {
            "method": method,
            "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
            "feature_profile": feature_profile,
            "feature_dimension": int(features.shape[1]),
            "cluster_order": "ascending_normalized_intensity_rank",
            "cluster_names": ["cluster_00_low_intensity_rank", "cluster_01_middle_intensity_rank", "cluster_02_high_intensity_rank"],
            "membership_semantics": "Fuzzy membership; not calibrated probability",
            "confidence_threshold": float(fcm_confidence),
            "smoothing_sigma_pixels": float(smoothing_sigma),
            "cluster_centers": centers.tolist(),
            "iterations": int(iterations),
            "random_state": int(random_state),
            "fuzzifier": float(fuzzifier),
            "max_iter": int(max_iter),
            "tolerance": float(tolerance),
            "chunk_size": int(chunk_size),
            "cluster_map": cluster_map,
            "ambiguous_mask": roi & (max_membership < float(fcm_confidence)),
            "cluster_proportions": {f"cluster_{k:02d}_intensity_rank": float(np.mean(cluster_map[roi] == k)) for k in range(3)},
            "membership_maps": memberships,
            "normalized_intensity": normalized,
        }
        return fat, fibroglandular, uncertain, None, details

    if method == "Otsu":
        threshold = float(filters.threshold_otsu(vals))
    elif method == "Percentile":
        threshold = float(np.percentile(vals, 65))
    else:
        threshold = float(manual_threshold)
    band = max(0.0, float(uncertainty_band))
    low_cut, high_cut = threshold - band, threshold + band
    fat = roi & (x < low_cut)
    fibroglandular = roi & (x > high_cut)
    uncertain = roi & ~(fat | fibroglandular)
    cluster_map = np.full(x.shape, -1, dtype=np.int16)
    cluster_map[roi & (x < low_cut)] = 0
    cluster_map[roi & ~(x < low_cut) & ~(x > high_cut)] = 1
    cluster_map[roi & (x > high_cut)] = 2
    details = {
        "method": method,
        "semantic_status": "THRESHOLD_INTENSITY_PARTITION_ONLY",
        "cluster_order": "low_to_high_intensity_threshold",
        "membership_semantics": "Not applicable; deterministic intensity threshold",
        "uncertainty_band": band,
        "cluster_map": cluster_map,
        "membership_maps": None,
        "normalized_intensity": x,
    }
    return fat, fibroglandular, uncertain, threshold, details


def quantify_composition(fat: np.ndarray, fibroglandular: np.ndarray,
                         uncertain: np.ndarray, roi: np.ndarray,
                         pixel_spacing_mm: Optional[list[float]], threshold: Optional[float],
                         uncertainty_band: Optional[float], reference_label: Optional[str],
                         scale_y: float = 1.0, scale_x: float = 1.0,
                         pixel_spacing_validated: bool = False) -> Quantification:
    roi = np.asarray(roi, dtype=bool)
    fat = np.asarray(fat, dtype=bool)
    fibroglandular = np.asarray(fibroglandular, dtype=bool)
    uncertain = np.asarray(uncertain, dtype=bool)
    if roi.ndim != 2 or any(m.shape != roi.shape for m in (fat, fibroglandular, uncertain)):
        raise ValueError("ROI y máscaras deben compartir una forma 2D.")
    if np.any((fat & fibroglandular) | (fat & uncertain) | (fibroglandular & uncertain)):
        raise ValueError("Las máscaras de grupos deben ser disjuntas.")
    if np.any((fat | fibroglandular | uncertain) & ~roi):
        raise ValueError("Las máscaras de grupos deben quedar dentro de la ROI.")
    if not np.isfinite([scale_y, scale_x]).all() or scale_y <= 0 or scale_x <= 0:
        raise ValueError("Escalas geométricas inválidas.")
    n_roi = int(np.count_nonzero(roi))
    n_fat = int(np.count_nonzero(fat))
    n_fg = int(np.count_nonzero(fibroglandular))
    n_unc = int(np.count_nonzero(uncertain))
    n_class = n_fat + n_fg
    dense_classified = 100.0 * n_fg / n_class if n_class else None
    dense_total = 100.0 * n_fg / n_roi if n_roi else None
    coverage = 100.0 * n_class / n_roi if n_roi else None
    roi_cm2 = fat_cm2 = fg_cm2 = None
    if pixel_spacing_validated and pixel_spacing_mm and len(pixel_spacing_mm) >= 2:
        spacing = np.asarray(pixel_spacing_mm[:2], dtype=float)
        if np.isfinite(spacing).all() and np.all(spacing > 0):
            pixel_area_cm2 = (float(spacing[0]) * float(scale_y) * float(spacing[1]) * float(scale_x)) / 100.0
            roi_cm2 = n_roi * pixel_area_cm2
        fat_cm2 = n_fat * pixel_area_cm2
        fg_cm2 = n_fg * pixel_area_cm2
    return Quantification(
        roi_area_px=n_roi, fat_area_px=n_fat, fibroglandular_area_px=n_fg,
        uncertain_area_px=n_unc, classified_area_px=n_class,
        fibroglandular_area_percent_classified=dense_classified,
        fibroglandular_area_percent_total_roi=dense_total,
        classification_coverage_percent=coverage,
        roi_area_cm2=roi_cm2, fat_area_cm2=fat_cm2,
        fibroglandular_area_cm2=fg_cm2, threshold=threshold,
        uncertainty_band=uncertainty_band, reference_density_label=reference_label,
    )


def regional_density_map(fibroglandular: np.ndarray, roi: np.ndarray,
                         rows: int = 6, cols: int = 6) -> np.ndarray:
    h, w = roi.shape
    out = np.full((rows, cols), np.nan, dtype=np.float32)
    for r in range(rows):
        y0, y1 = round(r*h/rows), round((r+1)*h/rows)
        for c in range(cols):
            x0, x1 = round(c*w/cols), round((c+1)*w/cols)
            local_roi = roi[y0:y1, x0:x1]
            n = int(local_roi.sum())
            if n:
                out[r, c] = float(fibroglandular[y0:y1, x0:x1].sum() / n)
    return out


def overlay_classes(signal: np.ndarray, roi: np.ndarray, fat: np.ndarray,
                    fibroglandular: np.ndarray, uncertain: np.ndarray) -> np.ndarray:
    base = np.clip(signal, 0, 1)
    rgb = np.stack([base, base, base], axis=-1)
    rgb[~roi] *= 0.30
    rgb[fat] = 0.65 * rgb[fat] + 0.35 * np.array([0.93, 0.72, 0.30])
    rgb[fibroglandular] = 0.55 * rgb[fibroglandular] + 0.45 * np.array([0.20, 0.58, 0.95])
    rgb[uncertain] = 0.55 * rgb[uncertain] + 0.45 * np.array([0.65, 0.65, 0.65])
    return np.clip(rgb, 0, 1)


def relative_intensity_heatmap(signal: np.ndarray, roi: np.ndarray) -> np.ndarray:
    x = np.asarray(signal, dtype=np.float32)
    vals = x[roi]
    if vals.size == 0:
        return np.zeros((*x.shape, 3), dtype=np.float32)
    lo, hi = np.percentile(vals, [2, 98])
    norm = np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1)
    from matplotlib import colormaps
    rgba = colormaps["inferno"](norm)
    rgb = rgba[..., :3]
    rgb[~roi] *= 0.18
    return rgb.astype(np.float32)


def image_to_png_bytes(arr: np.ndarray) -> bytes:
    x = np.asarray(arr)
    if x.dtype == bool:
        x = x.astype(np.uint8) * 255
    elif x.ndim == 3 and x.shape[-1] == 3:
        x = np.clip(x * 255 if x.max() <= 1 else x, 0, 255).astype(np.uint8)
    else:
        if x.max() <= 1:
            x = x * 255
        x = np.clip(x, 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(x).save(buf, format="PNG")
    return buf.getvalue()
