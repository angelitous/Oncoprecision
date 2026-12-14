"""Reproducible, privacy-aware Mammo-MX B0 exploratory FCM cohort runner."""
from __future__ import annotations

import csv
import hashlib
import hmac
import json
import os
import re
import zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
from PIL import Image

from bcqe.core import auto_breast_mask, load_uploaded_image
from bcqe.fcm import FCMConfig, evaluate_fcm_stability

DATASET_ID = "Mammo-MX"
DATASET_VERSION = "zenodo-17740027-v1.0.0"
DATASET_RECORD = "https://zenodo.org/records/17740027"
B0_ARCHIVE_MD5 = "ab939d1fd5151d5962f933d61046a9ab"
METADATA_CSV_MD5 = "aad9a12b988a684df831ec1338ed616f"
B0_RUNNER_VERSION = "TC04_B0_RUNNER_1.0.0"
FILENAME_PATTERN = re.compile(
    r"^(?P<subject>\d{6})[_-]?(?P<laterality>[RL])[_-]?(?P<view>CC|MLO)[_-]?B0[_-]?(?P<density>D[1-4])$",
    re.IGNORECASE,
)


def _json_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _subject_hmac(subject_code: str, key: bytes) -> str:
    return hmac.new(key, f"{DATASET_ID}:{subject_code}".encode(), hashlib.sha256).hexdigest()


def _normalise_label(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().lower())


def _find_column(columns: Iterable[str], candidates: tuple[str, ...]) -> str | None:
    normalised = {_normalise_label(c): c for c in columns}
    for candidate in candidates:
        if _normalise_label(candidate) in normalised:
            return normalised[_normalise_label(candidate)]
    return None


def _density_code(value: Any) -> str | None:
    match = re.search(r"(?:^|[^A-Z0-9])D?([1-4])(?:$|[^0-9])", str(value or "").upper())
    return f"D{match.group(1)}" if match else None


def _birads_is_b0(value: Any) -> bool:
    token = _normalise_label(value)
    return token in {"0", "b0", "birads0", "biradscategory0"}


def _parse_image_id(stem: str) -> dict[str, str]:
    match = FILENAME_PATTERN.fullmatch(stem.strip())
    if not match:
        raise ValueError("B0_FILENAME_PATTERN_MISMATCH")
    return {key: value.upper() for key, value in match.groupdict().items() if key != "subject"} | {
        "subject_code": match.group("subject")
    }


def _load_metadata(metadata_path: str | Path) -> tuple[dict[str, dict[str, str]], str | None, str | None]:
    path = Path(metadata_path)
    if not path.is_file():
        raise FileNotFoundError("Mammo-MX Metadata.csv no encontrado.")
    frame = pd.read_csv(path, dtype=str).fillna("")
    image_col = _find_column(frame.columns, ("ImageID",))
    if not image_col:
        raise ValueError("METADATA_IMAGEID_COLUMN_MISSING")
    birads_col = _find_column(frame.columns, ("BIRADS", "BI-RADS", "BI_RADS"))
    density_col = _find_column(frame.columns, ("Breast Density", "Breast_Density", "Density"))
    if not birads_col or not density_col:
        raise ValueError("METADATA_BIRADS_OR_BREAST_DENSITY_COLUMN_MISSING")
    frame["_image_id_key"] = frame[image_col].astype(str).str.strip().str.casefold()
    if frame["_image_id_key"].duplicated().any():
        raise ValueError("METADATA_DUPLICATE_IMAGEID")
    rows = {str(row["_image_id_key"]): row.to_dict() for _, row in frame.iterrows()}
    return rows, birads_col, density_col


def _save_gray(path: Path, values: np.ndarray) -> None:
    arr = np.asarray(values, dtype=np.float32)
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0)
    Image.fromarray(np.uint8(np.clip(arr, 0.0, 1.0) * 255.0), mode="L").save(path, format="PNG")


def _save_cluster_map(path: Path, cluster_map: np.ndarray) -> None:
    # Fixed display palette: these are cluster IDs, not tissue classes.
    palette = np.asarray([[40, 115, 190], [230, 165, 45], [135, 135, 145]], dtype=np.uint8)
    indices = np.asarray(cluster_map, dtype=np.int16)
    rgb = np.zeros((*indices.shape, 3), dtype=np.uint8)
    valid = indices >= 0
    rgb[valid] = palette[indices[valid] % len(palette)]
    Image.fromarray(rgb, mode="RGB").save(path, format="PNG")


def _roi_qc(mask: np.ndarray) -> dict[str, Any]:
    roi = np.asarray(mask, dtype=bool)
    h, w = roi.shape
    area_fraction = float(roi.mean())
    rows, cols = np.where(roi)
    if rows.size:
        bbox = [int(rows.min()), int(cols.min()), int(rows.max()) + 1, int(cols.max()) + 1]
        touches_edge = bool(rows.min() == 0 or cols.min() == 0 or rows.max() == h - 1 or cols.max() == w - 1)
    else:
        bbox = None
        touches_edge = False
    warnings = []
    if not 0.01 <= area_fraction <= 0.95:
        warnings.append("ROI_AREA_FRACTION_OUT_OF_EXPECTED_RANGE")
    if touches_edge:
        warnings.append("ROI_TOUCHES_IMAGE_EDGE_REVIEW_REQUIRED")
    return {
        "status": "REQUIRES_VISUAL_REVIEW" if warnings or area_fraction <= 0 else "AUTO_MASK_REQUIRES_VISUAL_REVIEW",
        "area_fraction": area_fraction,
        "bounding_box_rc": bbox,
        "touches_image_edge": touches_edge,
        "warnings": warnings,
        "reference_standard": "NONE_AUTOMATIC_ROI_ONLY",
    }


def _regional_cluster_occupancy(cluster_map: np.ndarray, roi: np.ndarray, rows: int = 6, cols: int = 6) -> np.ndarray:
    h, w = roi.shape
    out = np.full((rows, cols, 3), np.nan, dtype=np.float32)
    for r in range(rows):
        y0, y1 = round(r * h / rows), round((r + 1) * h / rows)
        for c in range(cols):
            x0, x1 = round(c * w / cols), round((c + 1) * w / cols)
            local_roi = roi[y0:y1, x0:x1]
            denom = int(local_roi.sum())
            if denom:
                for k in range(3):
                    out[r, c, k] = float(np.sum((cluster_map[y0:y1, x0:x1] == k) & local_roi) / denom)
    return out


def _write_image_result(image_dir: Path, image_key: str, image_sha256: str,
                        meta: dict[str, Any], signal: np.ndarray,
                        roi: np.ndarray, roi_qc: dict[str, Any],
                        fcm_result, stability: dict[str, Any], config_hash: str,
                        code_commit: str, split_manifest_sha256: str) -> dict[str, Any]:
    from bcqe.nvce import extract_nvce_features, evaluate_nvce_perturbation_stability

    image_dir.mkdir(parents=True, exist_ok=True)
    _save_gray(image_dir / "breast_roi_mask.png", roi.astype(np.float32))
    _save_cluster_map(image_dir / "cluster_map_intensity_rank.png", fcm_result.cluster_map)
    _save_gray(image_dir / "membership_entropy.png", fcm_result.entropy_map)
    _save_gray(image_dir / "ambiguous_membership_mask.png", fcm_result.ambiguous_mask.astype(np.float32))
    for index in range(fcm_result.membership_maps.shape[-1]):
        _save_gray(image_dir / f"membership_cluster_{index:02d}.png", fcm_result.membership_maps[..., index])
    regional = _regional_cluster_occupancy(fcm_result.cluster_map, roi)
    spacing = meta.get("pixel_spacing_mm") or [None, None]
    try:
        row_mm = float(spacing[0]) if spacing[0] is not None else None
        col_mm = float(spacing[1]) if spacing[1] is not None else None
        if not (row_mm and col_mm and np.isfinite([row_mm, col_mm]).all() and row_mm > 0 and col_mm > 0):
            row_mm = col_mm = None
    except Exception:
        row_mm = col_mm = None

    metric_payload = {
        key: value for key, value in stability.items()
        if isinstance(value, (int, float)) and key != "seed_pairwise_ari_values"
    }
    metric_payload.update({
        "roi_area_fraction": roi_qc["area_fraction"],
        "roi_qc_warning_count": len(roi_qc["warnings"]),
    })
    for cluster_name, proportion in fcm_result.cluster_proportions.items():
        metric_payload[f"{cluster_name}_proportion"] = float(proportion)

    nvce = extract_nvce_features(signal, roi, fcm_result.cluster_map)
    nvce_stability = evaluate_nvce_perturbation_stability(
        signal, roi, fcm_result.cluster_map,
        noise_levels=(0.001, 0.003, 0.005), random_state=int(fcm_result.config["random_state"])
    )
    feature_rows = [{"feature_name": name, "value": value, "feature_schema_id": nvce["feature_schema_id"]}
                    for name, value in nvce["features"].items()]
    feature_csv = image_dir / "features.csv"
    with feature_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["feature_name", "value", "feature_schema_id"])
        writer.writeheader()
        writer.writerows(feature_rows)
    feature_csv_sha256 = hashlib.sha256(feature_csv.read_bytes()).hexdigest()
    (image_dir / "features.json").write_text(
        json.dumps({
            "feature_schema_id": nvce["feature_schema_id"],
            "catalog_sha256": nvce["catalog_sha256"],
            "feature_count": len(nvce["features"]),
            "features": nvce["features"],
            "semantics": nvce["feature_semantics"],
        }, indent=2, ensure_ascii=False), encoding="utf-8")
    (image_dir / "nvce_stability.json").write_text(
        json.dumps(nvce_stability, indent=2, ensure_ascii=False), encoding="utf-8")

    result = {
        "schema_version": "1.0.0",
        "contract_id": "OP-TC04",
        "run_id": image_dir.parent.name,
        "task_id": "TC04-FCM-001",
        "method_id": "FCM_INTENSITY_ONLY_B0_1.1.0",
        "status": "COMPLETED",
        "identifiers": {
            "subject_key": meta["subject_key"],
            "study_key": meta["subject_key"],
            "image_key": image_key,
            "laterality": meta["laterality"],
            "view_position": meta["view_position"],
        },
        "dataset": {
            "dataset_id": DATASET_ID,
            "dataset_version": DATASET_VERSION,
            "image_sha256": image_sha256,
            "split": "UNASSIGNED",
            "source_image_type": ("RAW" if meta.get("image_representation") == "FOR PROCESSING"
                                  else "PROCESSED" if meta.get("image_representation") == "FOR PRESENTATION"
                                  else "UNKNOWN"),
            "access_basis_id": "ZENODO_CC_BY_4_0",
        },
        "input": {
            "image_qc_status": "NOT_RUN",
            "image_qc_reason_codes": ["MODULE_02_IMAGE_QC_NOT_ATTACHED_TO_THIS_RUN"],
            "breast_roi_status": "MODEL",
            "breast_roi_sha256": hashlib.sha256(roi.tobytes()).hexdigest(),
            "preprocessing_id": "CORE_LOAD_AND_PERCENTILE_NORMALIZATION_0.2",
            "preprocessing_sha256": config_hash,
            "pixel_spacing": {
                "row_mm": row_mm,
                "column_mm": col_mm,
                "validated": False,
                "source_tag": "DICOM_PixelSpacing_UNVALIDATED_BY_MODULE_02" if row_mm and col_mm else None,
            },
            "candidate_verification_status": "NOT_APPLICABLE",
        },
        "provenance": {
            "code_commit": code_commit,
            "config_sha256": config_hash,
            "environment_id": "MAMMO_MX_B0_FCM_RUNNER",
            "model_sha256": None,
            "reference_mask_sha256": None,
            "split_manifest_sha256": split_manifest_sha256,
            "random_seed": int(fcm_result.config["random_state"]),
        },
        "artifacts": {
            "features": {
                "feature_table_ref": "features.csv",
                "feature_table_sha256": feature_csv_sha256,
                "feature_schema_id": nvce["feature_schema_id"],
                "stability_protocol_id": nvce_stability["protocol_id"],
                "stability_summary_ref": "nvce_stability.json",
            },
            "cluster_map": {
                "cluster_map_ref": "cluster_map_intensity_rank.png",
                "membership_map_ref": "fcm_maps.npz",
                "semantic_status": "UNSUPERVISED_CLUSTER_ONLY",
                "n_clusters": int(fcm_result.membership_maps.shape[-1]),
                "config_sha256": config_hash,
                "cluster_reference_mapping_ref": None,
            }
        },
        "reference": {"kind": "NONE", "reference_id": None,
                      "reader_count": None, "adjudication_status": "NOT_APPLICABLE"},
        "evaluation": {
            "scope": "EXPLORATORY_NO_REFERENCE",
            "metrics": metric_payload,
            "confidence_intervals": {},
            "denominator": int(roi.sum()),
            "unit_of_analysis": "IMAGE",
        },
        "warnings": [
            "FCM clusters are unsupervised pattern partitions, not anatomical tissue labels.",
            "No expert tissue mask is available; anatomical accuracy is not estimated.",
            "Automatic breast ROI requires visual QC; current run does not establish ROI accuracy.",
        ] + list(roi_qc["warnings"]),
    }
    np.savez_compressed(
        image_dir / "fcm_maps.npz",
        cluster_map=fcm_result.cluster_map,
        membership_maps=fcm_result.membership_maps,
        entropy_map=fcm_result.entropy_map,
        ambiguous_mask=fcm_result.ambiguous_mask,
        roi_mask=roi.astype(np.uint8),
        regional_cluster_occupancy=regional,
    )
    (image_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (image_dir / "method_config.json").write_text(json.dumps(fcm_result.config, indent=2, ensure_ascii=False), encoding="utf-8")
    (image_dir / "stability_diagnostics.json").write_text(json.dumps(stability, indent=2, ensure_ascii=False), encoding="utf-8")
    (image_dir / "roi_diagnostics.json").write_text(json.dumps(roi_qc, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def run_b0_cohort(dicom_paths: Iterable[str | Path], metadata_path: str | Path,
                  output_root: str | Path, pseudonymization_key: str | bytes | None = None,
                  max_patients: int = 5, fcm_config: FCMConfig | None = None,
                  stability_seeds: tuple[int, ...] = (42, 43, 44),
                  code_commit: str = "UNPINNED", require_dicom: bool = True,
                  verify_metadata_checksum: bool = True) -> dict[str, Any]:
    """Run deterministic patient-sampled B0; never export source patient IDs.

    OP_SUBJECT_HMAC_KEY must be retained securely by the operator to reproduce
    patient-level grouping across sessions. It is never written to artifacts.
    """
    if max_patients < 1:
        raise ValueError("max_patients debe ser >= 1.")
    if pseudonymization_key is None:
        pseudonymization_key = os.environ.get("OP_SUBJECT_HMAC_KEY")
    key = pseudonymization_key.encode("utf-8") if isinstance(pseudonymization_key, str) else pseudonymization_key
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("OP_SUBJECT_HMAC_KEY es obligatorio y debe tener al menos 32 bytes. No se exportarán IDs sin HMAC.")

    cfg = fcm_config or FCMConfig()
    cfg.validate()
    if cfg.n_clusters != 3:
        raise ValueError("B0 baseline currently requires exactly three clusters; use the generic FCM engine for other K.")
    if cfg.feature_profile != "INTENSITY_ONLY_B0" or cfg.smoothing_sigma_px != 0:
        raise ValueError("Mammo-MX B0 requires intensity-only FCM with no spatial smoothing.")
    metadata_file = Path(metadata_path)
    metadata_md5 = hashlib.md5(metadata_file.read_bytes()).hexdigest()
    if verify_metadata_checksum and metadata_md5 != METADATA_CSV_MD5:
        raise ValueError("METADATA_MD5_MISMATCH: el archivo no coincide con la versión publicada de Mammo-MX.")
    metadata_rows, birads_col, density_col = _load_metadata(metadata_file)

    # Pass 1: parse metadata and choose patients without loading image payloads.
    candidates = []
    seen_image_names = set()
    for path_value in sorted((Path(p) for p in dicom_paths), key=lambda p: (p.name.casefold(), str(p).casefold())):
        if not path_value.is_file():
            continue
        name_key = path_value.name.casefold()
        if name_key in seen_image_names:
            continue
        seen_image_names.add(name_key)
        parsed = _parse_image_id(path_value.stem)
        meta_row = metadata_rows.get(path_value.stem.strip().casefold())
        if meta_row is None:
            raise ValueError(f"METADATA_EXACT_MATCH_REQUIRED:{hashlib.sha256(path_value.name.encode()).hexdigest()[:12]}")
        density_from_name = parsed["density"]
        density_from_meta = _density_code(meta_row.get(density_col, "")) if density_col else None
        if density_from_meta and density_from_meta != density_from_name:
            raise ValueError(f"DENSITY_CROSSWALK_CONFLICT:{hashlib.sha256(path_value.name.encode()).hexdigest()[:12]}")
        if birads_col and meta_row.get(birads_col) and not _birads_is_b0(meta_row.get(birads_col)):
            raise ValueError(f"NON_B0_RECORD_IN_B0_ARCHIVE:{hashlib.sha256(path_value.name.encode()).hexdigest()[:12]}")
        subject_key = _subject_hmac(parsed["subject_code"], key)
        candidates.append({
            "path": path_value,
            "subject_key": subject_key,
            "laterality": parsed["laterality"],
            "view_position": parsed["view"],
            "density_label": density_from_meta or density_from_name,
            "birads_label": "B0",
        })

    if not candidates:
        raise ValueError("No se encontraron imágenes B0 elegibles tras validación de nombre y metadatos.")
    subjects = sorted({row["subject_key"] for row in candidates})
    selected_subjects = set(subjects[:max_patients])
    selected = [row for row in candidates if row["subject_key"] in selected_subjects]

    # Pass 2: hash only the selected patient views. Do not retain DICOM bytes.
    selected = sorted(selected, key=lambda row: (row["subject_key"], row["laterality"], row["view_position"], row["path"].name.casefold()))
    seen_hashes = set()
    for row in selected:
        image_sha = hashlib.sha256(row["path"].read_bytes()).hexdigest()
        if image_sha in seen_hashes:
            continue
        seen_hashes.add(image_sha)
        row["image_sha256"] = image_sha
        row["image_key"] = image_sha
    selected = [row for row in selected if "image_sha256" in row]

    cfg_payload = {
        "runner_version": B0_RUNNER_VERSION,
        "dataset_version": DATASET_VERSION,
        "archive_md5": B0_ARCHIVE_MD5,
        "metadata_md5": metadata_md5,
        "max_patients": int(max_patients),
        "fcm_config": asdict(cfg),
        "stability_seeds": list(stability_seeds),
        "roi_config": {"method": "auto_breast_mask", "threshold_floor": 0.025, "closing_radius": 9},
        "selection": "HMAC-subject-key lexicographic order; include all available views for selected subjects",
    }
    config_hash = _json_hash(cfg_payload)
    cohort_hash = _json_hash({"image_sha256": sorted(row["image_sha256"] for row in selected), "config_sha256": config_hash})
    run_id = f"TC04B0_{cohort_hash[:16]}"
    root = Path(output_root) / run_id
    root.mkdir(parents=True, exist_ok=True)
    checkpoint_path = root / "checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8")) if checkpoint_path.exists() else {
        "run_id": run_id, "config_sha256": config_hash, "completed_image_keys": [], "failed_image_keys": []
    }
    if checkpoint.get("config_sha256") != config_hash:
        raise RuntimeError("CHECKPOINT_CONFIG_MISMATCH; inicia un nuevo run, no reutilices artefactos.")

    group_manifest = {
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "grouping_unit": "SUBJECT",
        "partition": "UNASSIGNED_EXPLORATORY_PILOT",
        "selected_subject_keys": sorted(selected_subjects),
        "selected_image_keys": sorted(row["image_key"] for row in selected),
        "policy": "All available views for a selected patient remain together; this pilot has no train/validation/test split.",
    }
    split_manifest_sha256 = _json_hash(group_manifest)
    (root / "patient_group_manifest.json").write_text(
        json.dumps({**group_manifest, "sha256": split_manifest_sha256}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    results, errors, annotations = [], [], []
    for row in selected:
        image_key = row["image_key"]
        image_dir = root / f"image_{image_key[:16]}"
        existing_result = image_dir / "result.json"
        if image_key in checkpoint["completed_image_keys"] and existing_result.is_file():
            results.append(json.loads(existing_result.read_text(encoding="utf-8")))
        else:
            try:
                # Load one selected DICOM at a time; cohort bytes are never held in memory.
                data = row["path"].read_bytes()
                raw, signal, image_meta, digest = load_uploaded_image(data, row["path"].name)
                del data
                if require_dicom and image_meta.source_type != "DICOM":
                    raise ValueError("NON_DICOM_INPUT_REJECTED")
                if image_meta.view_position and image_meta.view_position.upper() in {"CC", "MLO"}:
                    if image_meta.view_position.upper() != row["view_position"]:
                        raise ValueError("DICOM_VIEW_FILENAME_METADATA_MISMATCH")
                if image_meta.laterality and image_meta.laterality.upper() in {"L", "R"}:
                    if image_meta.laterality.upper() != row["laterality"]:
                        raise ValueError("DICOM_LATERALITY_FILENAME_METADATA_MISMATCH")
                roi = auto_breast_mask(signal, threshold_floor=0.025, closing_radius=9)
                roi_qc = _roi_qc(roi)
                if row["view_position"] == "MLO":
                    roi_qc["warnings"].append("MLO_PECTORAL_EXCLUSION_REVIEW_REQUIRED")
                    roi_qc["status"] = "REQUIRES_VISUAL_REVIEW"
                fcm_result, stability = evaluate_fcm_stability(
                    signal, roi, cfg, seeds=stability_seeds, perturbation_std=0.005
                )
                safe_meta = {
                    "subject_key": row["subject_key"],
                    "laterality": row["laterality"],
                    "view_position": row["view_position"],
                    "pixel_spacing_mm": image_meta.pixel_spacing_mm,
                    "image_representation": image_meta.image_representation,
                    "processing_rows": image_meta.processing_rows,
                    "processing_columns": image_meta.processing_columns,
                    "scale_y": image_meta.scale_y,
                    "scale_x": image_meta.scale_x,
                }
                result = _write_image_result(image_dir, image_key, digest, safe_meta,
                                              signal, roi, roi_qc, fcm_result, stability,
                                              config_hash, code_commit, split_manifest_sha256)
                result["input"]["image_qc_status"] = "NOT_RUN"
                result["input"]["image_qc_reason_codes"] = ["MODULE_02_IMAGE_QC_NOT_ATTACHED_TO_THIS_RUN"]
                result["warnings"].extend(list(image_meta.warnings or []))
                result["warnings"].append(f"ROI_QC_STATUS_{roi_qc['status']}")
                result["evaluation"]["metrics"]["processing_scale_y"] = float(image_meta.scale_y)
                result["evaluation"]["metrics"]["processing_scale_x"] = float(image_meta.scale_x)
                (image_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
                results.append(result)
                checkpoint["completed_image_keys"].append(image_key)
                checkpoint["failed_image_keys"] = [x for x in checkpoint["failed_image_keys"] if x != image_key]
            except Exception as exc:
                errors.append({"image_key": image_key, "error_type": type(exc).__name__, "reason": str(exc)[:300]})
                checkpoint["failed_image_keys"].append(image_key)
            checkpoint["updated_utc"] = datetime.now(timezone.utc).isoformat()
            checkpoint_path.write_text(json.dumps(checkpoint, indent=2), encoding="utf-8")
        annotations.append({
            "subject_key": row["subject_key"],
            "image_key": image_key,
            "laterality": row["laterality"],
            "view_position": row["view_position"],
            "birads_label": row["birads_label"],
            "density_label": row["density_label"],
            "annotation_role": "BLINDED_READER_METADATA_NOT_USED_BY_FCM",
        })

    pd.DataFrame(annotations).to_csv(root / "source_labels_separate_not_used_by_fcm.csv", index=False)

    from bcqe.experiment_adapter import build_experiment_event, write_outbox_event
    result_paths = sorted(root.glob("image_*/result.json"))
    event = None
    outbox_path = None
    if result_paths:
        event = build_experiment_event(
            result_paths,
            run_context={
                "dataset_id": DATASET_ID,
                "dataset_version": DATASET_VERSION,
                "code_commit": code_commit,
                "environment_id": "MAMMO_MX_B0_FCM_NVCE_TC04",
                "split_manifest_sha256": split_manifest_sha256,
            },
        )
        outbox_path = write_outbox_event(event, root)

    summary = {
        "contract_id": "OP-TC04",
        "task_id": "TC04-FCM-001",
        "pipeline": B0_RUNNER_VERSION,
        "run_id": run_id,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "source_archive_md5": B0_ARCHIVE_MD5,
        "source_metadata_md5": metadata_md5,
        "patient_group_manifest_sha256": split_manifest_sha256,
        "module05_registry_handoff": {
            "status": "PENDING_REGISTRY_HANDOFF" if event else "NOT_CREATED_NO_RESULTS",
            "event_schema": "OP-EXPERIMENT-INGEST-1.0.0" if event else None,
            "idempotency_key": event.get("idempotency_key") if event else None,
            "outbox_event_path": outbox_path.name if outbox_path else None,
            "live_registration_performed": False,
        },
        "scope": "B0_EXPLORATORY_PILOT_ONLY",
        "selection": cfg_payload["selection"],
        "config": cfg_payload,
        "config_sha256": config_hash,
        "selected_subject_count": len(selected_subjects),
        "selected_image_count": len(selected),
        "processed_image_count": len(results),
        "failed_image_count": len(errors),
        "unique_density_labels_in_pilot": sorted({r["density_label"] for r in selected}),
        "results": [{"image_key": r["identifiers"]["image_key"], "result_path": f"image_{r['identifiers']['image_key'][:16]}/result.json"} for r in results],
        "errors": errors,
        "clinical_validation": False,
        "anatomical_accuracy_evaluated": False,
        "evaluation_scope": "EXPLORATORY_NO_REFERENCE",
        "privacy": {
            "raw_patient_id_exported": False,
            "raw_imageid_exported": False,
            "source_filename_exported": False,
            "subject_keys_hmac_sha256": True,
            "hmac_key_exported": False,
        },
        "limitations": [
            "B0 is one BI-RADS assessment stratum and does not represent the full Mammo-MX cohort.",
            "Automatic ROI requires visual review; pectoral handling is not adjudicated by this runner.",
            "FCM cluster IDs are unsupervised intensity-ranked partitions, not tissue classes.",
            "No expert tissue masks are included; Dice/IoU anatomical accuracy is not calculated.",
            "Seed and perturbation ARI measure algorithmic stability only, not anatomical validity.",
            "The public Mammo-MX manifest does not provide a verified patient-to-study UID table; study_key is conservatively set to the HMAC subject_key for all views.",
            "Original BIRADS/density labels are stored separately and never enter FCM feature generation or fitting.",
            "Density labels are stored separately as reader metadata and are not model inputs for FCM.",
        ],
    }
    (root / "run_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    with zipfile.ZipFile(root / "TC04_B0_FCM_results.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.name != "TC04_B0_FCM_results.zip":
                zf.write(path, arcname=str(path.relative_to(root)))
    return summary
