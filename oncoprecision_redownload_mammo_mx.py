# -*- coding: utf-8 -*-
"""OncoPrecision — Recuperación completa de Mammo-MX desde Zenodo.

Descarga TODOS los ZIP oficiales y Metadata.csv del registro Zenodo 17740027
al disco temporal local de Colab (/content), sin usar Google Drive.

Características:
- Descubre los archivos mediante la API oficial de Zenodo.
- Comprueba espacio libre antes de iniciar.
- Descarga secuencialmente (menos presión sobre Colab/red).
- Reanuda archivos .part cuando el servidor admite HTTP Range.
- Verifica tamaño y MD5 del registro antes de aceptar cada archivo.
- Conserva archivos incompletos ante errores de red para reanudar al repetir.
- No extrae los ZIP, no modifica el proyecto, ni toca V33/V37.2/checkpoints.

ADVERTENCIA: el registro publica aproximadamente 74.6 GB de archivos. El espacio
real disponible en /content depende de la sesión de Colab. No se fuerza la descarga
si no hay espacio suficiente más el margen de seguridad.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from tqdm.auto import tqdm

# ---------------------------- CONFIGURACIÓN -----------------------------------
RECORD_ID = "17740027"
RECORD_PAGE = f"https://zenodo.org/records/{RECORD_ID}"
API_URL = f"https://zenodo.org/api/records/{RECORD_ID}"
USER_AGENT = "OncoPrecision-MammoMX-Archive-Recovery/1.0"

# Solo almacenamiento temporal Colab. No cambiar a una ruta de Google Drive.
DOWNLOAD_ROOT = Path("/content/oncoprecision_archives/mammo_mx_zenodo_17740027")
RESERVE_GB = 3.0                  # margen libre adicional requerido
CHUNK_BYTES = 8 * 1024 * 1024    # 8 MiB por bloque
CONNECT_TIMEOUT = 30
READ_TIMEOUT = 180

# El registro oficial debe contener estos 13 ZIP + Metadata.csv.
EXPECTED_ZIPS = {
    "B0.zip", "B1.zip",
    "B2_Part_I_of_VII.zip", "B2_Part_II_of_VII.zip",
    "B2_Part_III_of_VII.zip", "B2_Part_IV_of_VII.zip",
    "B2_Part_V_of_VII.zip", "B2_Part_VI_of_VII.zip",
    "B2_Part_VII_of_VII.zip",
    "B3.zip", "B4.zip", "B5.zip", "B6.zip",
}
EXPECTED_METADATA = "Metadata.csv"

# ---------------------------- HTTP SESSION ------------------------------------
def build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=5,
        connect=5,
        read=3,
        status=5,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": USER_AGENT})
    return session

SESSION = build_session()


def human_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "GB", "TB"):
        if amount < 1000 or unit == "TB":
            return f"{amount:,.2f} {unit}"
        amount /= 1000
    return f"{amount:,.2f} TB"


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(key: str) -> str:
    # Zenodo keys in this record are filenames. Preserve basename for local files.
    name = Path(str(key).replace("\\", "/")).name
    if not name or name in {".", ".."}:
        raise ValueError(f"Nombre de archivo Zenodo no válido: {key!r}")
    return name


def get_record_files() -> list[dict]:
    print("Consultando el registro oficial de Zenodo...")
    response = SESSION.get(API_URL, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    response.raise_for_status()
    payload = response.json()
    raw_files = payload.get("files", [])
    result = []
    for entry in raw_files:
        key = entry.get("key") or entry.get("filename")
        if not key:
            continue
        name = safe_filename(key)
        # Descargamos todos los ZIP del registro y Metadata.csv; no artefactos externos.
        if not (name.casefold().endswith(".zip") or name.casefold() == EXPECTED_METADATA.casefold()):
            continue
        size = entry.get("size")
        checksum = str(entry.get("checksum") or "")
        if size is None:
            raise RuntimeError(f"Zenodo no reportó tamaño para {name}; se detiene la descarga segura.")
        if not checksum.startswith("md5:"):
            raise RuntimeError(f"Zenodo no reportó MD5 verificable para {name}: {checksum!r}")
        # Canonical public file endpoint. The V18 project reconciliation used this route.
        url = f"{RECORD_PAGE}/files/{quote(name, safe='')}?download=1"
        result.append({
            "key": str(key),
            "filename": name,
            "size_bytes": int(size),
            "size_human": human_bytes(int(size)),
            "md5": checksum.split(":", 1)[1].lower(),
            "url": url,
        })

    if not result:
        raise RuntimeError("La API de Zenodo no devolvió archivos ZIP ni Metadata.csv.")

    names = [x["filename"] for x in result]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise RuntimeError(f"Nombres duplicados en el registro; no se descargará ambiguamente: {duplicates}")

    found_zips = {x["filename"] for x in result if x["filename"].casefold().endswith(".zip")}
    missing_zips = sorted(EXPECTED_ZIPS - found_zips)
    if missing_zips:
        raise RuntimeError(
            "El registro no contiene todos los ZIP esperados. "
            f"Faltan: {missing_zips}. Revisa el registro/versionado antes de continuar."
        )
    if EXPECTED_METADATA not in names:
        raise RuntimeError("Metadata.csv no aparece en el registro oficial; no se continuará.")

    # Metadata primero; después ZIP por nombre para un orden reproducible.
    result.sort(key=lambda x: (x["filename"].casefold() != EXPECTED_METADATA.casefold(), x["filename"].casefold()))
    return result


def verified_existing_file(target: Path, item: dict) -> bool:
    if not target.is_file():
        return False
    actual_size = target.stat().st_size
    if actual_size != item["size_bytes"]:
        return False
    actual_md5 = md5_file(target)
    return actual_md5 == item["md5"]


def preserve_bad_file(path: Path, suffix: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    new_path = path.with_name(f"{path.name}.{suffix}.{stamp}")
    path.rename(new_path)
    return new_path


def download_one(item: dict) -> dict:
    name = item["filename"]
    target = DOWNLOAD_ROOT / name
    part = DOWNLOAD_ROOT / f"{name}.part"

    if verified_existing_file(target, item):
        return {"filename": name, "status": "ALREADY_PRESENT_MD5_OK", "size_bytes": item["size_bytes"], "md5": item["md5"]}

    if target.exists():
        quarantined = preserve_bad_file(target, "invalid_existing")
        print(f"  Archivo existente no coincide; se conserva como: {quarantined.name}")

    # A complete .part may remain after an interrupted final rename; validate it first.
    if part.is_file() and part.stat().st_size == item["size_bytes"]:
        if md5_file(part) == item["md5"]:
            part.replace(target)
            return {"filename": name, "status": "RESUMED_COMPLETE_MD5_OK", "size_bytes": item["size_bytes"], "md5": item["md5"]}
        preserve_bad_file(part, "checksum_mismatch")

    offset = part.stat().st_size if part.is_file() else 0
    if offset > item["size_bytes"]:
        preserve_bad_file(part, "oversized_partial")
        offset = 0

    headers = {}
    if offset:
        headers["Range"] = f"bytes={offset}-"

    response = SESSION.get(
        item["url"],
        headers=headers,
        stream=True,
        allow_redirects=True,
        timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
    )

    try:
        if offset and response.status_code == 206:
            content_range = response.headers.get("Content-Range", "")
            match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range, flags=re.I)
            if not match or int(match.group(1)) != offset:
                raise RuntimeError(f"Range inválido para {name}: {content_range!r}; parcial conservado.")
            mode = "ab"
            resumed_from = offset
        elif response.status_code == 200:
            # Server ignored Range; restart this .part from byte zero safely.
            mode = "wb"
            resumed_from = 0
        elif response.status_code == 206 and offset == 0:
            content_range = response.headers.get("Content-Range", "")
            if not content_range.startswith("bytes 0-"):
                raise RuntimeError(f"Respuesta parcial inesperada para {name}: {content_range!r}")
            mode = "wb"
            resumed_from = 0
        else:
            raise RuntimeError(f"HTTP {response.status_code} al descargar {name}: {response.text[:300] if not response.ok else ''}")

        print(f"\nDescargando {name} ({human_bytes(item['size_bytes'])})")
        if resumed_from:
            print(f"  Reanudando desde {human_bytes(resumed_from)}")
        with part.open(mode) as handle, tqdm(
            total=item["size_bytes"],
            initial=resumed_from,
            unit="B",
            unit_scale=True,
            unit_divisor=1000,
            desc=name[:28],
        ) as progress:
            for chunk in response.iter_content(chunk_size=CHUNK_BYTES):
                if not chunk:
                    continue
                handle.write(chunk)
                progress.update(len(chunk))
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        response.close()

    actual_size = part.stat().st_size if part.exists() else 0
    if actual_size != item["size_bytes"]:
        raise RuntimeError(
            f"Descarga incompleta de {name}: {human_bytes(actual_size)} de "
            f"{human_bytes(item['size_bytes'])}. El .part se conserva; ejecuta de nuevo para reanudar."
        )

    actual_md5 = md5_file(part)
    if actual_md5 != item["md5"]:
        failed = preserve_bad_file(part, "checksum_mismatch")
        raise RuntimeError(
            f"MD5 NO coincide para {name}. Esperado={item['md5']} real={actual_md5}. "
            f"Se conservó el archivo para diagnóstico: {failed.name}"
        )

    part.replace(target)
    return {"filename": name, "status": "DOWNLOADED_MD5_OK", "size_bytes": item["size_bytes"], "md5": actual_md5}


def main():
    print("=" * 82)
    print("ONCOPRECISION — RECUPERACIÓN COMPLETA DE MAMMO-MX DESDE ZENODO")
    print("=" * 82)
    print("Fuente oficial:", RECORD_PAGE)
    print("Destino local:", DOWNLOAD_ROOT)
    print("Google Drive: NO SE UTILIZA")
    print("Extracción ZIP: NO SE REALIZA")
    print("V33/V37.2/checkpoints: NO SE LEEN NI MODIFICAN")

    DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    items = get_record_files()
    total_bytes = sum(x["size_bytes"] for x in items)
    print(f"\nArchivos del registro que se recuperarán: {len(items)}")
    for item in items:
        print(f"  {item['filename']:<30} {item['size_human']:<12} MD5 {item['md5']}")
    print(f"\nTamaño total oficial: {human_bytes(total_bytes)}")

    pending = []
    for item in items:
        target = DOWNLOAD_ROOT / item["filename"]
        if not verified_existing_file(target, item):
            part = DOWNLOAD_ROOT / f"{item['filename']}.part"
            partial_size = part.stat().st_size if part.is_file() else 0
            # Reserve disk for remaining bytes plus safety margin.
            remaining = max(0, item["size_bytes"] - min(partial_size, item["size_bytes"]))
            pending.append((item, remaining))
        else:
            print(f"\n[OK] Ya existe y su MD5 coincide: {item['filename']}")

    missing_bytes = sum(remaining for _, remaining in pending)
    usage = shutil.disk_usage(DOWNLOAD_ROOT)
    reserve_bytes = int(RESERVE_GB * 1_000_000_000)
    print("\nEspacio local disponible:", human_bytes(usage.free))
    print("Espacio pendiente estimado:", human_bytes(missing_bytes))
    print("Margen de seguridad:", human_bytes(reserve_bytes))

    if usage.free < missing_bytes + reserve_bytes:
        raise RuntimeError(
            "ESPACIO INSUFICIENTE: no inicié la descarga. "
            f"Necesitas aproximadamente {human_bytes(missing_bytes + reserve_bytes)} libres "
            f"y solo hay {human_bytes(usage.free)}. Aumenta el almacenamiento de la sesión "
            "o descarga por partes; no uses Google Drive para esta recuperación."
        )

    results = []
    for index, (item, _) in enumerate(pending, start=1):
        print(f"\n[{index}/{len(pending)}] {item['filename']}")
        try:
            results.append(download_one(item))
        except Exception as exc:
            print(f"\nDETENIDO en {item['filename']}: {type(exc).__name__}: {exc}")
            print("Los archivos completos ya verificados se conservan y el .part puede reanudarse.")
            raise

    # Final independent verification of every required source file.
    final_rows = []
    for item in items:
        path = DOWNLOAD_ROOT / item["filename"]
        ok = verified_existing_file(path, item)
        final_rows.append({
            "filename": item["filename"],
            "path": str(path),
            "expected_size_bytes": item["size_bytes"],
            "actual_size_bytes": path.stat().st_size if path.is_file() else None,
            "expected_md5": item["md5"],
            "actual_md5": md5_file(path) if path.is_file() else None,
            "verified": bool(ok),
            "status": "VERIFIED" if ok else "MISSING_OR_INVALID",
            "source_url": item["url"],
        })

    manifest_csv = DOWNLOAD_ROOT / "mammo_mx_download_manifest.csv"
    with manifest_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(final_rows[0].keys()))
        writer.writeheader()
        writer.writerows(final_rows)

    manifest_json = DOWNLOAD_ROOT / "mammo_mx_download_manifest.json"
    manifest_json.write_text(json.dumps({
        "source_record": RECORD_PAGE,
        "record_id": RECORD_ID,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "destination": str(DOWNLOAD_ROOT),
        "google_drive_used": False,
        "zip_extracted": False,
        "training_executed": False,
        "checkpoints_modified": False,
        "files_expected": len(items),
        "files_verified": sum(x["verified"] for x in final_rows),
        "total_expected_bytes": total_bytes,
        "all_verified": all(x["verified"] for x in final_rows),
        "files": final_rows,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n" + "=" * 82)
    print("RESULTADO FINAL")
    print(f"Archivos verificados: {sum(x['verified'] for x in final_rows)}/{len(final_rows)}")
    print("Manifiesto CSV:", manifest_csv)
    print("Manifiesto JSON:", manifest_json)
    print("Carpeta de ZIP originales:", DOWNLOAD_ROOT)
    if not all(x["verified"] for x in final_rows):
        raise RuntimeError("La verificación final detectó archivos faltantes o inválidos.")
    print("ALL_SOURCE_ARCHIVES_VERIFIED = TRUE")
    print("TRAINING_EXECUTED = FALSE")
    print("V33_V37_2_CHECKPOINTS_MODIFIED = FALSE")
    print("=" * 82)


if __name__ == "__main__":
    main()
