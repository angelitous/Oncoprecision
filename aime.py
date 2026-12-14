
from __future__ import annotations
import csv, hashlib, json, os, shutil, zipfile, importlib.util, traceback
from pathlib import Path
from datetime import datetime, timezone
import pandas as pd
import pydicom

AIME_ROOT = Path(os.environ.get("ONCOPRECISION_AIME_ROOT", "/content/OncoPrecision_AIME")).expanduser()
ARCHIVE_ROOT = AIME_ROOT / "archives"
EXTRACT_ROOT = AIME_ROOT / "dicom"
RUN_ROOT = AIME_ROOT / "runs"
for _p in (ARCHIVE_ROOT, EXTRACT_ROOT, RUN_ROOT):
    _p.mkdir(parents=True, exist_ok=True)

def _load_downloader():
    path = AIME_ROOT / "oncoprecision_redownload_mammo_mx.py"
    spec = importlib.util.spec_from_file_location("op_mammo_downloader", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.DOWNLOAD_ROOT = ARCHIVE_ROOT
    return mod

def _safe_extract_selected(zip_path: Path, out_root: Path, max_member_bytes=2_000_000_000,
                           max_total_bytes=80_000_000_000):
    """Extract only DICOM-like files; reject traversal, symlinks and oversized members."""
    out_root.mkdir(parents=True, exist_ok=True)
    extracted, skipped, total = [], [], 0
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad:
            raise RuntimeError(f"CRC inválido en {zip_path.name}: {bad}")
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts or info.file_size > max_member_bytes:
                skipped.append({"member": name, "reason": "unsafe_path_or_member_size"})
                continue
            # ZIP external attributes: reject Unix symlinks.
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                skipped.append({"member": name, "reason": "symlink"})
                continue
            # DICOM may have no extension; inspect the 128-byte preamble marker.
            with zf.open(info) as src:
                head = src.read(132)
                is_dicom = len(head) >= 132 and head[128:132] == b"DICM"
                if not is_dicom:
                    # Some valid DICOM files omit the preamble; use suffix as a cautious hint.
                    is_dicom = Path(name).suffix.lower() in {".dcm", ".dicom"}
                if not is_dicom:
                    skipped.append({"member": name, "reason": "not_identified_as_dicom"})
                    continue
                total += info.file_size
                if total > max_total_bytes:
                    raise RuntimeError("Límite total de extracción excedido; operación detenida.")
                rel = Path(*parts)
                target = out_root / zip_path.stem / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as dst:
                    dst.write(head)
                    shutil.copyfileobj(src, dst, length=8 * 1024 * 1024)
                extracted.append(str(target))
    return {"archive": zip_path.name, "extracted": len(extracted),
            "bytes_extracted": total, "files": extracted, "skipped": skipped}

def _metadata_index(metadata_path):
    if not metadata_path or not Path(metadata_path).exists():
        return None, "METADATA_NOT_FOUND"
    df = pd.read_csv(metadata_path, dtype=str).fillna("")
    if "ImageID" not in df.columns:
        return None, "IMAGEID_COLUMN_MISSING"
    # Do not guess from order. Exact filename stem/ImageID matching only.
    df["_ImageID_norm"] = df["ImageID"].astype(str).str.strip().str.casefold()
    if df["_ImageID_norm"].duplicated().any():
        return None, "DUPLICATE_IMAGEID_IN_METADATA"
    return df.set_index("_ImageID_norm", drop=False), "READY"

def _match_metadata(path, index):
    if index is None:
        return None, "UNMATCHED_NO_METADATA_INDEX"
    stem = Path(path).stem.strip().casefold()
    if stem in index.index:
        return index.loc[stem].to_dict(), "EXACT_FILENAME_STEM_MATCH"
    return None, "UNMATCHED_REQUIRES_RECONCILIATION"

def process_dicom_batch(dicom_paths, metadata_path=None, max_patients=5,
                        pseudonymization_key=None, code_commit=None):
    """Run the versioned B0 FCM batch without exporting original patient IDs."""
    if not metadata_path or not Path(metadata_path).is_file():
        raise FileNotFoundError("Metadata.csv es obligatorio para reconciliación exacta.")
    from bcqe.b0_pipeline import run_b0_cohort
    return run_b0_cohort(
        dicom_paths=dicom_paths,
        metadata_path=metadata_path,
        output_root=RUN_ROOT / "TC04_B0_FCM",
        pseudonymization_key=pseudonymization_key or os.environ.get("OP_SUBJECT_HMAC_KEY"),
        max_patients=max_patients,
        code_commit=code_commit or os.environ.get("ONCOPRECISION_CODE_COMMIT", "UNPINNED"),
        require_dicom=True,
        verify_metadata_checksum=True,
    )


def run_aime_pilot(download_b0=True, extract_b0=True, process_images=True,
                   max_patients=5, pseudonymization_key=None, code_commit=None):
    """Verified B0-only pilot; deterministic patient-level sampling and HMAC keys."""
    key = pseudonymization_key or os.environ.get("OP_SUBJECT_HMAC_KEY")
    if process_images and (not key or len(key.encode("utf-8")) < 32):
        raise RuntimeError(
            "Define OP_SUBJECT_HMAC_KEY como secreto persistente de al menos 32 bytes "
            "antes de descargar/procesar B0. No se exportarán identificadores de paciente."
        )
    downloader = _load_downloader()
    discovered = downloader.get_record_files()
    selected = [x for x in discovered if x["filename"] in {"B0.zip", "Metadata.csv"}]
    if not any(x["filename"] == "B0.zip" for x in selected):
        raise RuntimeError("B0.zip no está disponible en el registro Zenodo consultado.")
    if download_b0:
        downloader.DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        for item in selected:
            downloader.download_one(item)
    archive = ARCHIVE_ROOT / "B0.zip"
    metadata = ARCHIVE_ROOT / "Metadata.csv"
    if not archive.is_file():
        raise FileNotFoundError("B0.zip no está descargado.")
    archive_md5_hash = hashlib.md5()
    with archive.open("rb") as archive_stream:
        for chunk in iter(lambda: archive_stream.read(8 * 1024 * 1024), b""):
            archive_md5_hash.update(chunk)
    archive_md5 = archive_md5_hash.hexdigest()
    if archive_md5 != "ab939d1fd5151d5962f933d61046a9ab":
        raise RuntimeError("B0_ARCHIVE_MD5_MISMATCH: la descarga no coincide con Zenodo.")
    extraction = None
    if extract_b0:
        if not archive.exists():
            raise FileNotFoundError("B0.zip no está descargado; activa download_b0.")
        extraction = _safe_extract_selected(archive, EXTRACT_ROOT)
    dicoms = extraction["files"] if extraction else [
        str(p) for p in EXTRACT_ROOT.rglob("*") if p.is_file()
    ]
    processing = None
    if process_images:
        if not dicoms:
            raise RuntimeError("No se identificaron DICOM; no se ejecuta BCQE/FCM.")
        processing = process_dicom_batch(
            dicom_paths=dicoms,
            metadata_path=metadata,
            max_patients=max_patients,
            pseudonymization_key=key,
            code_commit=code_commit,
        )
        processing["processed"] = processing.get("processed_image_count", 0)
        processing["failed"] = processing.get("failed_image_count", 0)
    report = {
        "pipeline": "OncoPrecision AIME + BCQE + FCM",
        "version": "TC04_B0_RUNNER_1.0.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "B0 pilot only; patient-grouped deterministic sample",
        "max_patients": int(max_patients),
        "downloaded_archive": str(archive) if archive.exists() else None,
        "metadata_available": metadata.exists(),
        "extraction": {
            "extracted": extraction.get("extracted") if extraction else None,
            "bytes_extracted": extraction.get("bytes_extracted") if extraction else None,
            "skipped_count": len(extraction.get("skipped", [])) if extraction else None,
        },
        "processing": processing,
        "clinical_validation": False,
        "anatomical_accuracy_evaluated": False,
        "limitations": [
            "B0 is one BI-RADS stratum, not the full Mammo-MX cohort.",
            "Automatic breast ROI requires visual QC; MLO pectoral exclusion is not adjudicated.",
            "FCM partitions are unsupervised intensity-ranked clusters, not anatomical tissue labels.",
            "No expert tissue masks are available; anatomical Dice/IoU is not estimated.",
            "Seed/perturbation ARI measures algorithmic stability only.",
            "Raw patient IDs, ImageID values and source filenames are not written to result manifests."
        ]
    }
    (RUN_ROOT / "aime_run_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
