from __future__ import annotations

import json
import os
import zipfile
import time
import platform
import importlib.metadata as importlib_metadata
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import gradio as gr
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from PIL import Image
from skimage.transform import resize

from bcqe.core import (
    load_uploaded_image,
    auto_breast_mask,
    tissue_segmentation,
    quantify_composition,
    regional_density_map,
    overlay_classes,
    relative_intensity_heatmap,
    image_to_png_bytes,
)
from bcqe.nvce_mlle import extract_numeric_feature_vector

OUTPUT_ROOT = Path(os.environ.get("BCQE_OUTPUT_ROOT", "/content/BCQE_outputs"))
OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)


def _package_version(name: str) -> str | None:
    try:
        return importlib_metadata.version(name)
    except importlib_metadata.PackageNotFoundError:
        return None


def _as_uint8_gray(signal: np.ndarray) -> np.ndarray:
    x = np.asarray(signal, dtype=np.float32)
    return np.uint8(np.clip(x, 0.0, 1.0) * 255.0)


def _mask_rgb(mask: np.ndarray) -> np.ndarray:
    gray = np.uint8(np.asarray(mask, dtype=bool) * 255)
    return np.repeat(gray[..., None], 3, axis=2)


def _editor_to_mask(editor_value, shape, fallback_mask):
    """Read white=inside / black=outside ROI from Gradio ImageEditor composite."""
    if editor_value is None:
        return np.asarray(fallback_mask, dtype=bool)
    if isinstance(editor_value, dict):
        image = editor_value.get("composite")
        if image is None:
            image = editor_value.get("background")
    else:
        image = editor_value
    if image is None:
        return np.asarray(fallback_mask, dtype=bool)
    if isinstance(image, Image.Image):
        arr = np.asarray(image.convert("RGB"))
    else:
        arr = np.asarray(image)
    if arr.ndim == 3:
        if arr.shape[-1] == 4:
            # The editor mask uses an opaque grayscale background. Keep RGB only.
            arr = arr[..., :3]
        if arr.shape[-1] >= 3:
            gray = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        else:
            gray = arr[..., 0]
    elif arr.ndim == 2:
        gray = arr
    else:
        raise ValueError("El editor de ROI devolvió una imagen de máscara no reconocida.")
    # Gradio may return float arrays in [0,1] or integer arrays in [0,255].
    if np.nanmax(gray) <= 1.0:
        gray = gray * 255.0
    mask = gray > 127
    if mask.shape != tuple(shape):
        mask = resize(mask.astype(np.float32), shape, order=0,
                      preserve_range=True, anti_aliasing=False) > 0.5
    return mask.astype(bool)


def prepare_image(file_path, roi_floor, closing_radius, invert_signal):
    if not file_path:
        raise gr.Error("Carga primero una mamografía DICOM o una imagen de prueba.")
    path = Path(file_path)
    data = path.read_bytes()
    raw, signal, meta, digest = load_uploaded_image(data, path.name)
    roi_signal = (1.0 - signal) if invert_signal else signal
    auto_mask = auto_breast_mask(
        roi_signal,
        threshold_floor=float(roi_floor),
        closing_radius=int(closing_radius),
    )
    state = {
        "raw": raw,
        "invert_signal": bool(invert_signal),
        "signal": signal,
        "roi_signal": roi_signal,
        "auto_mask": auto_mask,
        "meta": asdict(meta),
        "digest": digest,
        "filename_extension": path.suffix.lower(),
    }
    mask_rgb = _mask_rgb(auto_mask)
    editor_seed = {
        "background": mask_rgb,
        "layers": [],
        "composite": mask_rgb,
    }
    preview = _as_uint8_gray(roi_signal)
    safe_meta = {
        "Formato": meta.source_type,
        "Dimensiones originales": f"{meta.columns} × {meta.rows}",
        "Dimensiones de procesamiento": f"{meta.processing_columns} × {meta.processing_rows}",
        "Vista": meta.view_position or "No disponible",
        "Lateralidad": meta.laterality or "No disponible",
        "Representación DICOM": meta.image_representation,
        "Fabricante": meta.manufacturer or "No disponible",
        "PixelSpacing (mm)": meta.pixel_spacing_mm or "No disponible",
        "SHA-256": digest,
        "Advertencias": meta.warnings or [],
    }
    meta_md = "### Metadatos técnicos (sin identificadores personales)\n```json\n" + json.dumps(safe_meta, ensure_ascii=False, indent=2) + "\n```"
    instructions = (
        "**Máscara ROI:** blanco = conservar dentro de la mama; negro = excluir. "
        "Utiliza el pincel negro para retirar fondo, etiquetas o músculo pectoral en MLO; "
        "utiliza blanco para recuperar tejido mamario omitido. Revisa el contorno completo antes de analizar."
    )
    return preview, editor_seed, state, meta_md, instructions


def _regional_figure(regional: np.ndarray) -> np.ndarray:
    fig, ax = plt.subplots(figsize=(6, 4), dpi=120)
    image = ax.imshow(regional, cmap="magma", vmin=0, vmax=1)
    ax.set_title("Ocupación regional del cluster de alta intensidad · mapa 6×6")
    ax.set_xlabel("Columna regional")
    ax.set_ylabel("Fila regional")
    fig.colorbar(image, ax=ax, label="Fracción local (0–1)")
    fig.tight_layout()
    fig.canvas.draw()
    arr = np.asarray(fig.canvas.buffer_rgba())[..., :3].copy()
    plt.close(fig)
    return arr


def _membership_image(membership: np.ndarray, roi: np.ndarray, cmap_name="viridis") -> np.ndarray:
    from matplotlib import colormaps
    vals = np.asarray(membership, dtype=np.float32).copy()
    vals[~roi] = 0.0
    rgb = colormaps[cmap_name](np.clip(vals, 0, 1))[..., :3]
    rgb[~roi] = 0.12
    return np.uint8(np.clip(rgb, 0, 1) * 255)


def analyze_image(state, editor_value, method, fcm_confidence,
                  smoothing_sigma, manual_threshold, uncertainty_band,
                  reference_label):
    started_at = time.perf_counter()
    if not state or "roi_signal" not in state:
        raise gr.Error("Primero pulsa «Preparar imagen y máscara ROI».")
    signal = np.asarray(state["roi_signal"], dtype=np.float32)
    roi = _editor_to_mask(editor_value, signal.shape, state["auto_mask"])
    if int(roi.sum()) < 100:
        raise gr.Error("La ROI quedó vacía o es demasiado pequeña. Revisa el editor de máscara.")
    if roi.mean() > 0.98:
        raise gr.Error("La ROI cubre casi toda la imagen. Excluye el fondo y revisa la máscara.")

    fat, fg, uncertain, threshold, details = tissue_segmentation(
        signal, roi,
        method=method,
        manual_threshold=float(manual_threshold),
        uncertainty_band=float(uncertainty_band),
        fcm_confidence=float(fcm_confidence),
        smoothing_sigma=float(smoothing_sigma),
    )
    meta = state["meta"]
    reference = None if reference_label == "No disponible" else reference_label
    quant = quantify_composition(
        fat, fg, uncertain, roi,
        meta.get("pixel_spacing_mm"), threshold,
        float(uncertainty_band) if method != "Adaptive Fuzzy C-Means" else None,
        reference,
        scale_y=float(meta.get("scale_y", 1.0)),
        scale_x=float(meta.get("scale_x", 1.0)),
        pixel_spacing_validated=bool(meta.get("pixel_spacing_validated", False)),
    )
    overlay = np.uint8(np.clip(overlay_classes(signal, roi, fat, fg, uncertain), 0, 1) * 255)
    heatmap = np.uint8(np.clip(relative_intensity_heatmap(signal, roi), 0, 1) * 255)
    fg_only = np.zeros_like(signal, dtype=np.float32)
    fg_only[fg] = signal[fg]
    fg_only = _as_uint8_gray(fg_only)
    regional = regional_density_map(fg, roi)
    regional_img = _regional_figure(regional)
    numeric_features = extract_numeric_feature_vector(signal, roi, fat, fg, uncertain)

    if quant.classification_coverage_percent is not None and quant.classification_coverage_percent < 70:
        coverage_note = "⚠️ Cobertura de clasificación <70%: una proporción amplia quedó incierta. No interpretes el porcentaje como medida estable."
    else:
        coverage_note = "La cobertura se informa como control de calidad; no equivale a exactitud tisular."

    processing_seconds = time.perf_counter() - started_at
    metrics = {
        "Processing_seconds": round(processing_seconds, 3),
        "Processing_side_max": max(signal.shape),
        "ROI_px": quant.roi_area_px,
        "Low_intensity_cluster_px": quant.fat_area_px,
        "High_intensity_cluster_px": quant.fibroglandular_area_px,
        "Uncertain_px": quant.uncertain_area_px,
        "High_intensity_cluster_percent_among_assigned": quant.fibroglandular_area_percent_classified,
        "High_intensity_cluster_percent_total_ROI": quant.fibroglandular_area_percent_total_roi,
        "Classification_coverage_percent": quant.classification_coverage_percent,
        "ROI_area_cm2": quant.roi_area_cm2,
        "Low_intensity_cluster_area_cm2": quant.fat_area_cm2,
        "High_intensity_cluster_area_cm2": quant.fibroglandular_area_cm2,
        "Reference_density_label": reference,
        "Density_prediction": None,
        "Density_classification_status": "NOT_CALIBRATED",
        "Feature_vector_dimension": int(len(numeric_features["feature_vector"])),
        "Lesion_detection_status": "NOT_IMPLEMENTED_REQUIRES_ANNOTATED_OR_VALIDATED_DETECTOR_MASK",
        "Millimetric_lesion_measurement_status": "NOT_RUN_NO_LESION_MASK",
    }
    metrics_md = "## Resultados exploratorios\n" + "\n".join(
        f"- **{key}:** {('—' if value is None else f'{value:.2f}' if isinstance(value, float) else value)}"
        for key, value in metrics.items()
    ) + "\n\n" + coverage_note + "\n\n**Interpretación:** cada grupo es un cluster por rango de intensidad/textura; no representa una clase anatómica o histológica. Las pertenencias FCM no son probabilidades calibradas. No se asigna densidad D1–D4 automáticamente."

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + state["digest"][:8]
    run_dir = OUTPUT_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    safe_metadata = {
        key: meta.get(key)
        for key in ["source_type", "rows", "columns", "photometric_interpretation",
                    "image_type", "view_position", "laterality", "manufacturer",
                    "pixel_spacing_mm", "image_representation", "dicom_transfer_syntax",
                    "processing_rows", "processing_columns", "scale_y", "scale_x", "warnings"]
    }
    payload = {
        "application": "OncoPrecision_BCQE_Colab",
        "version": "0.3.0-colab-controlled-alpha",
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_sha256": state["digest"],
        "metadata": safe_metadata,
        "quantification": {
            "roi_area_px": quant.roi_area_px,
            "low_intensity_cluster_area_px": quant.fat_area_px,
            "high_intensity_cluster_area_px": quant.fibroglandular_area_px,
            "unassigned_area_px": quant.uncertain_area_px,
            "assigned_area_px": quant.classified_area_px,
            "high_cluster_percent_among_assigned": quant.fibroglandular_area_percent_classified,
            "high_cluster_percent_total_roi": quant.fibroglandular_area_percent_total_roi,
            "assignment_coverage_percent": quant.classification_coverage_percent,
            "roi_area_cm2": quant.roi_area_cm2,
            "low_cluster_area_cm2": quant.fat_area_cm2,
            "high_cluster_area_cm2": quant.fibroglandular_area_cm2,
            "reference_density_label": reference,
            "density_prediction": None,
            "density_classification_status": "NOT_CALIBRATED"
        },
        "methodology": {
            "roi_method": "automatic_largest_foreground_component_plus_manual_image_editor_correction",
            "tissue_method": method,
            "tissue_split_semantics": "three-cluster adaptive FCM or exploratory threshold; intensity-ranked partitions only, not anatomical labels",
            "fcm_semantics": details.get("semantic_status", "UNSPECIFIED_PARTITION_ONLY"),
            "fcm_cluster_names": details.get("cluster_names", []),
            "fcm_seed": details.get("random_state", 42),
            "fcm_membership_semantics": "fuzzy memberships, not calibrated probabilities",
            "heatmap_semantics": "relative displayed intensity, not calibrated probability",
            "density_classifier": "not implemented; requires radiologist-labeled calibration set",
            "feature_vector": numeric_features["feature_semantics"],
            "negative_vector_calibration": "primitives implemented in bcqe.nvce_mlle; requires adjudicated training/calibration data",
            "lesion_localization": "2D measurement primitives implemented; not run without a validated/annotated lesion mask",
            "clinical_use": False,
            "processing_seconds": round(processing_seconds, 3),
            "fcm_chunk_size": 120000,
            "max_processing_side": 1100,
            "execution_environment": {
                "python": platform.python_version(),
                "gradio": _package_version("gradio"),
                "numpy": _package_version("numpy"),
                "scipy": _package_version("scipy"),
                "scikit_image": _package_version("scikit-image"),
            },
        },
    }
    (run_dir / "analysis.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    pd.DataFrame([metrics]).to_csv(run_dir / "quantification.csv", index=False)
    feature_row = {"source_sha256": state["digest"], **numeric_features["features"]}
    pd.DataFrame([feature_row]).to_csv(run_dir / "feature_vector.csv", index=False)
    np.save(run_dir / "feature_vector.npy", numeric_features["feature_vector"])
    (run_dir / "feature_schema.json").write_text(json.dumps({
        "feature_names": numeric_features["feature_names"],
        "feature_semantics": numeric_features["feature_semantics"],
        "labels_excluded_from_vector": True,
        "vector_version": "TC04_NVCE_EXPLORATORY_0.2.0"
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    outputs = {
        "breast_roi_mask.png": roi,
        "low_intensity_cluster_mask.png": fat,
        "high_intensity_cluster_mask.png": fg,
        "high_intensity_cluster_only_view.png": fg_only,
        "unassigned_mask.png": uncertain,
        "cluster_partition_overlay.png": overlay,
        "relative_intensity_heatmap.png": heatmap,
        "regional_high_cluster_occupancy.png": regional_img,
    }
    for name, arr in outputs.items():
        (run_dir / name).write_bytes(image_to_png_bytes(arr))
    npz_args = {
        "roi_mask": roi.astype(np.uint8),
        "low_intensity_cluster_mask": fat.astype(np.uint8),
        "high_intensity_cluster_mask": fg.astype(np.uint8),
        "unassigned_mask": uncertain.astype(np.uint8),
    }
    if details.get("membership_maps") is not None:
        npz_args["membership_maps"] = details["membership_maps"]
        np.savez_compressed(run_dir / "tissue_memberships.npz", **npz_args)
        for index, label in enumerate(["cluster_00_low_rank", "cluster_01_mid_rank", "cluster_02_high_rank"]):
            (run_dir / f"membership_{label}.png").write_bytes(
                image_to_png_bytes(_membership_image(details["membership_maps"][..., index], roi))
            )
    else:
        np.savez_compressed(run_dir / "tissue_masks.npz", **npz_args)
    (run_dir / "README_RESULTADO.md").write_text(
        "# Resultado BCQE\n\nPaquete exploratorio. No contiene la mamografía original ni identificadores directos de paciente. "
        "Los clusters son particiones algorítmicas por intensidad, no etiquetas anatómicas. No asigna densidad D1–D4.\n",
        encoding="utf-8",
    )
    zip_path = OUTPUT_ROOT / f"{run_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(run_dir.iterdir()):
            if path.is_file():
                zf.write(path, arcname=f"{run_id}/{path.name}")

    return overlay, heatmap, fg_only, regional_img, metrics_md, str(zip_path)


def make_synthetic_sample():
    """Create a non-clinical phantom for checking the interface and code path."""
    sample_dir = OUTPUT_ROOT / "synthetic_samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    height, width = 420, 560
    yy, xx = np.mgrid[:height, :width]
    breast = ((xx - 300) / 220.0) ** 2 + ((yy - 220) / 185.0) ** 2 < 1.0
    rng = np.random.default_rng(2026)
    image = np.zeros((height, width), dtype=np.float32)
    image[breast] = 0.20 + rng.normal(0, 0.025, breast.sum()).astype(np.float32)
    # Synthetic gland-like patches; these are mathematical shapes, not tissue truth.
    fg1 = breast & ((((xx - 330) / 65.0) ** 2 + ((yy - 170) / 72.0) ** 2) < 1.0)
    fg2 = breast & ((((xx - 235) / 48.0) ** 2 + ((yy - 270) / 58.0) ** 2) < 1.0)
    image[fg1 | fg2] += 0.40
    # A synthetic dense triangular region approximates a pectoral-like area for manual ROI practice.
    pectoral = breast & (yy < (0.58 * xx - 20)) & (xx < 220)
    image[pectoral] += 0.42
    image = np.uint8(np.clip(image, 0, 1) * 255)
    sample_path = sample_dir / "BCQE_synthetic_phantom_DO_NOT_USE_CLINICALLY.png"
    Image.fromarray(image, mode="L").save(sample_path)
    return str(sample_path)


def build_demo():
    with gr.Blocks(title="OncoPrecision BCQE · Colab") as demo:
        gr.Markdown(
            "# 🩻 OncoPrecision · Breast Composition Quantification Engine\n"
            "**BCQE 0.3.0 + ARP NVCE/MLLE 0.1 · Colab 2026.10 controlado · investigación exploratoria**\n\n"
            "<div id='warning-box'><b>Uso de investigación exclusivamente.</b> Los clusters son particiones exploratorias de intensidad/textura; no son clases anatómicas ni están validados histológicamente. No asigna densidad D1–D4 ni realiza diagnóstico. Utiliza únicamente imágenes desidentificadas.</div>"
        )
        state = gr.State(None)
        with gr.Row():
            with gr.Column(scale=1):
                upload = gr.File(
                    label="1 · Carga una mamografía DICOM o imagen de prueba",
                    file_types=[".dcm", ".dicom", ".ima", ".png", ".jpg", ".jpeg", ".tif", ".tiff"],
                    type="filepath",
                )
                sample_button = gr.Button("O cargar una mamografía sintética de prueba", variant="secondary")
                invert = gr.Checkbox(label="Invertir señal para la vista de análisis (solo si la polaridad visual lo requiere)", value=False)
                roi_floor = gr.Slider(0.0, 0.40, value=0.035, step=0.005, label="Umbral inicial de fondo")
                closing = gr.Slider(0, 15, value=5, step=1, label="Cierre morfológico (píxeles)")
                prepare = gr.Button("2 · Preparar imagen y máscara ROI", variant="primary")
                metadata = gr.Markdown(label="Metadatos técnicos")
            with gr.Column(scale=2):
                original = gr.Image(label="Imagen original / señal de análisis", type="numpy", interactive=False)
                editor = gr.ImageEditor(
                    label="3 · Corrige la máscara mamaria (blanco = incluir; negro = excluir)",
                    type="numpy", image_mode="RGB", height=560, width="100%",
                    brush=gr.Brush(default_size=18, colors=["#000000", "#FFFFFF"], default_color="#000000", color_mode="defaults"),
                    eraser=False, layers=False, sources=["upload"],
                )
                instructions = gr.Markdown("Carga una imagen y genera la máscara para comenzar.")
        gr.Markdown("## 4 · Separación tisular y cuantificación")
        with gr.Row():
            method = gr.Dropdown(
                choices=["Adaptive Fuzzy C-Means", "Otsu", "Percentile", "Manual"],
                value="Adaptive Fuzzy C-Means", label="Método de partición exploratoria",
            )
            confidence = gr.Slider(0.40, 0.95, value=0.62, step=0.01, label="Pertenencia FCM mínima (exploratoria)")
            smoothing = gr.State(0.0)
        with gr.Row():
            manual_threshold = gr.Slider(0.0, 1.0, value=0.50, step=0.005, label="Umbral manual (solo método Manual)")
            uncertainty = gr.Slider(0.0, 0.15, value=0.025, step=0.005, label="Banda de incertidumbre (métodos de umbral)")
            reference = gr.Dropdown(["No disponible", "D1", "D2", "D3", "D4"], value="No disponible", label="Densidad D1–D4 de referencia del radiólogo (no es máscara)")
        analyze = gr.Button("5 · Analizar, cuantificar y exportar", variant="primary")
        with gr.Row():
            overlay = gr.Image(label="Mapa exploratorio: clusters de baja/alta intensidad y píxeles no asignados", type="numpy")
            heat = gr.Image(label="Mapa de intensidad relativa (no es probabilidad)", type="numpy")
        with gr.Row():
            fg_only = gr.Image(label="Vista residual: cluster de alta intensidad (clusters de baja intensidad y no asignados ocultos)", type="numpy")
            regional = gr.Image(label="Ocupación regional de clusters 6×6", type="numpy")
        metrics = gr.Markdown()
        result_file = gr.File(label="6 · Descargar paquete de resultados (ZIP)")
        sample_button.click(make_synthetic_sample, inputs=[], outputs=[upload])
        prepare.click(
            prepare_image,
            inputs=[upload, roi_floor, closing, invert],
            outputs=[original, editor, state, metadata, instructions],
            concurrency_limit=1,
        )
        analyze.click(
            analyze_image,
            inputs=[state, editor, method, confidence, smoothing, manual_threshold, uncertainty, reference],
            outputs=[overlay, heat, fg_only, regional, metrics, result_file],
            concurrency_limit=1,
        )
        gr.Markdown(
            "### Notas de uso\n"
            "- El runtime de Colab es temporal. Descarga cada ZIP de resultados antes de cerrar o desconectar la sesión.\n"
            "- La app se comparte mediante un enlace temporal protegido por contraseña. No compartas el enlace ni la contraseña.\n"
            "- No cargues DICOM con datos identificables de pacientes.\n"
            "- En MLO, revisa y excluye manualmente el músculo pectoral cuando esté incluido en la máscara."
        )
    return demo
