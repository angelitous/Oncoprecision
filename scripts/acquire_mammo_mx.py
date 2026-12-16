#!/usr/bin/env python3
"""Acquire the Mammo-MX B0 pilot from Zenodo without storing data in Git.

Default scope is deliberately limited to B0.zip + Metadata.csv (about 119 MB).
The dataset is stored outside the repository in a persistent OS data directory.
No credentials, PHI, patient identifiers, or image data are written to this repo.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

RECORD_ID = 17740027
RECORD_DOI = "10.5281/zenodo.17740027"
EXPECTED_VERSION = "1.0.0"
RECORD_URL = f"https://zenodo.org/records/{RECORD_ID}"
API_URL = f"https://zenodo.org/api/records/{RECORD_ID}"
EXPECTED_LICENSE = "cc-by-4.0"
EXPECTED_FILES = {
    "B0.zip": "ab939d1fd5151d5962f933d61046a9ab",
    "B1.zip": "5c2ae315be42821d7eb0dd3bd35afa6b",
    "B2_Part_I_of_VII.zip": "eaca14492caea6ec6018918bce3f839a",
    "B2_Part_II_of_VII.zip": "df93d75854d37b2ff3842bca54023a70",
    "B2_Part_III_of_VII.zip": "1b67340453578960fb7ba4a8b4b98384",
    "B2_Part_IV_of_VII.zip": "dfeb8cd302b7fb5d7ecf032a914b73e8",
    "B2_Part_V_of_VII.zip": "78d86860acf7b49f228736d43e7c8b13",
    "B2_Part_VI_of_VII.zip": "d8fe085de134e54e4a71044cc59c8851",
    "B2_Part_VII_of_VII.zip": "54b47dd2dcfdda358609f4ae61d9a5f7",
    "B3.zip": "38bf96c5e77ef58dced7fa8a5656d234",
    "B4.zip": "aa6815f7af9b3bd7363fe3afc890a5e8",
    "B5.zip": "42f60e1dbced3f6228b0bc853c2aaf32",
    "B6.zip": "2a86030c08556fecb0bbae721803a3a8",
    "Metadata.csv": "aad9a12b988a684df831ec1338ed616f",
}
COHORT_FILES = {
    "B0": ("B0.zip",),
    "B1": ("B1.zip",),
    "B2": tuple(f"B2_Part_{part}_of_VII.zip" for part in (
        "I", "II", "III", "IV", "V", "VI", "VII"
    )),
    "B3": ("B3.zip",),
    "B4": ("B4.zip",),
    "B5": ("B5.zip",),
    "B6": ("B6.zip",),
}
ALL_COHORTS = tuple(COHORT_FILES)
REQUIRED_METADATA_COLUMNS = {
    "ImageID", "Laterality", "View", "BIRADS", "Breast Density",
    "Patient Age", "Rows", "Columns",
}
CHUNK_SIZE = 8 * 1024 * 1024
TIMEOUT_SECONDS = 60
USER_AGENT = "OncoPrecision-MammoMX-Acquisition/1.0 (+research; reproducible)"
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class AcquisitionError(RuntimeError):
    """Raised when source identity, integrity, or safe extraction fails."""


def default_data_root() -> Path:
    """Return a persistent OS data directory outside the Git checkout."""
    override = os.environ.get("ONCOPRECISION_DATA_ROOT")
    if override:
        return Path(override).expanduser().resolve()

    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "OncoPrecision" / "datasets" / "mammo_mx" / str(RECORD_ID)

    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "oncoprecision" / "datasets" / "mammo_mx" / str(RECORD_ID)


def ensure_outside_repository(path: Path) -> None:
    """Prevent accidental placement of source data inside the Git repository."""
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(PROJECT_ROOT)
    except ValueError:
        return
    raise AcquisitionError(
        "El directorio de datos no puede estar dentro del repositorio Git. "
        "Usa el directorio de datos predeterminado o ONCOPRECISION_DATA_ROOT externo."
    )


def _request_bytes(url: str, headers: dict[str, str] | None = None) -> bytes:
    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers, method="GET")

    last_error: Exception | None = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in {429, 500, 502, 503, 504}:
                raise AcquisitionError(f"HTTP {exc.code} al consultar la fuente Zenodo.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
        if attempt < 4:
            time.sleep(min(2 ** attempt, 12))

    raise AcquisitionError(f"No se pudo conectar con Zenodo: {last_error}") from last_error


def _safe_basename(value: str) -> str:
    normalized = str(value).replace("\\", "/")
    name = PurePosixPath(normalized).name
    if not name or name in {".", ".."} or name != normalized:
        raise AcquisitionError(f"Nombre de archivo remoto no seguro: {value!r}")
    return name


def _license_id(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("id") or value.get("identifier") or ""
    return str(value).strip().lower().replace("_", "-")


def normalize_zenodo_version(value: Any) -> str:
    """Return a canonical version without Zenodo's optional v/V prefix."""
    normalized = str(value or "").strip()
    if normalized[:1].lower() == "v":
        normalized = normalized[1:].strip()
    return normalized


def fetch_record_manifest(
    cohorts: tuple[str, ...] = ("B0",),
    *,
    metadata_only: bool = False,
) -> dict[str, Any]:
    """Verify Zenodo identity/licence and select only the requested source files."""
    if metadata_only:
        if cohorts:
            raise AcquisitionError("El modo metadata-only no admite archivos de cohorte.")
    elif not cohorts or len(set(cohorts)) != len(cohorts):
        raise AcquisitionError("La selección de cohortes debe ser no vacía y sin duplicados.")
    unknown = set(cohorts) - set(ALL_COHORTS)
    if unknown:
        raise AcquisitionError(f"Cohortes no soportadas: {sorted(unknown)}.")
    selected_names = {"Metadata.csv"}
    for cohort in cohorts:
        selected_names.update(COHORT_FILES[cohort])

    payload = json.loads(_request_bytes(API_URL).decode("utf-8"))
    metadata = payload.get("metadata") or {}
    record_id = payload.get("id")
    if int(record_id or -1) != RECORD_ID:
        raise AcquisitionError(f"Registro Zenodo inesperado: {record_id!r}")
    doi = str(payload.get("doi") or metadata.get("doi") or "").strip().lower()
    if doi != RECORD_DOI:
        raise AcquisitionError(f"DOI inesperado para el registro: {doi!r}")
    license_id = _license_id(metadata.get("license"))
    if license_id != EXPECTED_LICENSE:
        raise AcquisitionError(
            f"Licencia inesperada ({license_id or 'no declarada'}); "
            f"se esperaba {EXPECTED_LICENSE}. Descarga bloqueada."
        )
    source_version = str(metadata.get("version") or "").strip()
    version = normalize_zenodo_version(source_version)
    if version != EXPECTED_VERSION:
        raise AcquisitionError(
            f"Versión Zenodo inesperada ({source_version or 'no declarada'}); "
            f"se esperaba {EXPECTED_VERSION}. Descarga bloqueada."
        )

    available: dict[str, dict[str, Any]] = {}
    for entry in payload.get("files", []):
        raw_key = entry.get("key") or entry.get("filename")
        if not raw_key:
            continue
        name = _safe_basename(str(raw_key))
        if name not in selected_names:
            continue
        checksum = str(entry.get("checksum") or "").strip().lower()
        if not checksum.startswith("md5:"):
            raise AcquisitionError(f"Zenodo no publicó MD5 verificable para {name}.")
        md5 = checksum.split(":", 1)[1]
        if md5 != EXPECTED_FILES[name]:
            raise AcquisitionError(
                f"El MD5 publicado para {name} no coincide con el checksum "
                "pre-registrado para este record ID."
            )
        size = int(entry.get("size") or 0)
        if size <= 0:
            raise AcquisitionError(f"Tamaño inválido para {name}.")
        links = entry.get("links") or {}
        url = links.get("content") or links.get("download")
        if not url:
            url = f"{RECORD_URL}/files/{urllib.parse.quote(name)}?download=1"
        available[name] = {
            "filename": name,
            "size_bytes": size,
            "md5": md5,
            "url": str(url),
        }

    missing = selected_names - set(available)
    if missing:
        raise AcquisitionError(f"Zenodo no devolvió los archivos requeridos: {sorted(missing)}")
    order = ["Metadata.csv"] + [
        name for name in EXPECTED_FILES if name in selected_names and name != "Metadata.csv"
    ]
    return {
        "record_id": RECORD_ID,
        "doi": RECORD_DOI,
        "version": version,
        "license": license_id,
        "selected_cohorts": list(cohorts),
        "files": [available[name] for name in order],
    }


def file_digests(path: Path) -> tuple[str, str, int]:
    # MD5 is retained only to compare the source's published legacy checksum;
    # SHA-256 is calculated alongside it for local provenance and integrity.
    md5 = hashlib.md5(usedforsecurity=False)  # nosec B324
    sha256 = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest(), size


def verified_file(path: Path, item: dict[str, Any]) -> tuple[bool, str | None]:
    if not path.is_file():
        return False, None
    md5, sha256, size = file_digests(path)
    return size == item["size_bytes"] and md5 == item["md5"], sha256


def _preserve_invalid(path: Path, label: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = path.with_name(f"{path.name}.{label}.{stamp}")
    path.replace(destination)
    return destination


def download_file(item: dict[str, Any], destination: Path) -> dict[str, Any]:
    target = destination / item["filename"]
    partial = destination / f"{item['filename']}.part"

    valid, existing_sha = verified_file(target, item)
    if valid:
        return {
            "filename": item["filename"], "size_bytes": item["size_bytes"],
            "md5": item["md5"], "sha256": existing_sha, "status": "EXISTING_VERIFIED",
        }

    if target.exists():
        _preserve_invalid(target, "checksum_mismatch")

    if partial.exists() and partial.stat().st_size > item["size_bytes"]:
        _preserve_invalid(partial, "oversized_partial")

    offset = partial.stat().st_size if partial.exists() else 0
    if offset == item["size_bytes"]:
        md5, sha256, size = file_digests(partial)
        if size == item["size_bytes"] and md5 == item["md5"]:
            partial.replace(target)
            return {
                "filename": item["filename"], "size_bytes": size,
                "md5": md5, "sha256": sha256, "status": "RESUMED_COMPLETE_VERIFIED",
            }
        _preserve_invalid(partial, "checksum_mismatch")
        offset = 0

    headers: dict[str, str] = {}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(item["url"], headers={"User-Agent": USER_AGENT, **headers})

    try:
        response = urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and offset:
            raise AcquisitionError(
                f"Zenodo rechazó la reanudación de {item['filename']}; "
                "el archivo parcial se conserva para inspección."
            ) from exc
        raise AcquisitionError(f"HTTP {exc.code} al descargar {item['filename']}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AcquisitionError(f"Fallo de red al descargar {item['filename']}: {exc}") from exc

    try:
        status = getattr(response, "status", response.getcode())
        if offset and status == 206:
            content_range = response.headers.get("Content-Range", "")
            match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range, re.I)
            if not match or int(match.group(1)) != offset:
                raise AcquisitionError(
                    f"Content-Range inválido para {item['filename']}; parcial conservado."
                )
            mode = "ab"
        elif status == 200:
            mode = "wb"
        elif status == 206 and not offset:
            content_range = response.headers.get("Content-Range", "")
            if not content_range.lower().startswith("bytes 0-"):
                raise AcquisitionError(f"Respuesta parcial inesperada para {item['filename']}.")
            mode = "wb"
        else:
            raise AcquisitionError(f"Respuesta HTTP inesperada ({status}) para {item['filename']}.")

        with partial.open(mode) as output:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    finally:
        response.close()

    md5, sha256, size = file_digests(partial)
    if size != item["size_bytes"] or md5 != item["md5"]:
        _preserve_invalid(partial, "checksum_mismatch")
        raise AcquisitionError(
            f"Integridad fallida en {item['filename']}: tamaño={size}, MD5={md5}. "
            "El archivo inválido se conservó en cuarentena."
        )

    partial.replace(target)
    return {
        "filename": item["filename"], "size_bytes": size,
        "md5": md5, "sha256": sha256, "status": "DOWNLOADED_VERIFIED",
    }


def validate_metadata_csv(path: Path) -> dict[str, Any]:
    image_ids: set[str] = set()
    duplicate_count = 0
    row_count = 0

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_METADATA_COLUMNS - columns
        if missing:
            raise AcquisitionError(
                f"Metadata.csv carece de columnas requeridas: {sorted(missing)}"
            )

        for row in reader:
            row_count += 1
            image_id = str(row.get("ImageID") or "").strip()
            if not image_id:
                raise AcquisitionError(
                    f"Metadata.csv contiene ImageID vacío en la fila {row_count + 1}."
                )
            if image_id in image_ids:
                duplicate_count += 1
            image_ids.add(image_id)

    if duplicate_count:
        raise AcquisitionError(
            f"Metadata.csv contiene {duplicate_count} ImageID duplicados; "
            "el emparejamiento exacto queda bloqueado."
        )

    return {
        "rows": row_count,
        "columns": len(columns),
        "unique_image_ids": len(image_ids),
        "duplicate_image_ids": duplicate_count,
    }


def safe_member_parts(member_name: str) -> tuple[str, ...]:
    normalized = member_name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise AcquisitionError(f"Ruta insegura dentro de B0.zip: {member_name!r}")
    if re.match(r"^[A-Za-z]:", normalized):
        raise AcquisitionError(f"Ruta absoluta Windows dentro de B0.zip: {member_name!r}")
    return path.parts


def inspect_and_extract_archive(archive: Path, output_root: Path) -> dict[str, int]:
    """CRC-check and safely extract one cohort archive, with a disk-space preflight."""
    if output_root.is_symlink() or any(parent.is_symlink() for parent in output_root.parents):
        raise AcquisitionError("El árbol de extracción contiene un enlace simbólico.")
    output_root.mkdir(parents=True, exist_ok=True)
    extracted_count = 0
    dicom_candidate_count = 0
    skipped_count = 0
    total_uncompressed = 0
    max_member_bytes = 4_000_000_000
    max_total_bytes = 500 * 1024 * 1024 * 1024

    with zipfile.ZipFile(archive, "r") as source:
        archive_member_count = len(source.infolist())
        bad_member = source.testzip()
        if bad_member:
            raise AcquisitionError(f"{archive.name} tiene un error CRC; extracción bloqueada.")

        candidates = []
        for info in source.infolist():
            if info.is_dir():
                continue
            parts = safe_member_parts(info.filename)
            if info.file_size > max_member_bytes:
                raise AcquisitionError(
                    f"{archive.name} contiene un miembro que excede el límite permitido."
                )
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                raise AcquisitionError(
                    f"{archive.name} contiene un enlace simbólico; extracción bloqueada."
                )
            suffix = PurePosixPath(info.filename).suffix.lower()
            is_dicom_suffix = suffix in {".dcm", ".dicom", ".ima"}
            with source.open(info, "r") as member:
                header = member.read(132)
            has_preamble = len(header) >= 132 and header[128:132] == b"DICM"
            if not (has_preamble or is_dicom_suffix):
                skipped_count += 1
                continue
            total_uncompressed += info.file_size
            if total_uncompressed > max_total_bytes:
                raise AcquisitionError(
                    f"{archive.name} excede el límite de extracción de 500 GiB."
                )
            candidates.append((info, parts))

        if not candidates:
            raise AcquisitionError(f"{archive.name} no contiene DICOM identificables.")
        free_bytes = shutil.disk_usage(output_root).free
        required_bytes = total_uncompressed + 512 * 1024 * 1024
        if free_bytes < required_bytes:
            raise AcquisitionError(
                f"Espacio insuficiente para extraer {archive.name}: "
                f"se requieren {required_bytes:,} bytes; hay {free_bytes:,}."
            )

        for info, parts in candidates:
            with source.open(info, "r") as member:
                header = member.read(132)
                target = output_root.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                if any(parent.is_symlink() for parent in (target, *target.parents)):
                    raise AcquisitionError("Se detectó un symlink dentro del árbol de extracción.")
                temporary = target.with_name(target.name + ".part")
                with temporary.open("wb") as output:
                    output.write(header)
                    shutil.copyfileobj(member, output, length=CHUNK_SIZE)
                    output.flush()
                    os.fsync(output.fileno())
                if temporary.stat().st_size != info.file_size:
                    temporary.unlink(missing_ok=True)
                    raise AcquisitionError(
                        f"Tamaño incorrecto al extraer un miembro de {archive.name}."
                    )
                temporary.replace(target)
                extracted_count += 1
                dicom_candidate_count += 1

    return {
        "archive_members": archive_member_count,
        "dicom_candidates": dicom_candidate_count,
        "dicom_extracted": extracted_count,
        "non_dicom_members_skipped": skipped_count,
        "uncompressed_dicom_bytes": total_uncompressed,
    }


def inspect_and_extract_b0(archive: Path, output_root: Path) -> dict[str, int]:
    """Backward-compatible alias for the original B0 extraction test contract."""
    return inspect_and_extract_archive(archive, output_root)


def write_manifest(
    root: Path,
    record: dict[str, Any],
    downloaded: list[dict[str, Any]],
    metadata_summary: dict[str, Any],
    archive_summary: dict[str, Any] | None,
) -> Path:
    manifest = {
        "schema_version": "1.0",
        "dataset": "Mammo-MX",
        "record_id": record["record_id"],
        "doi": record["doi"],
        "version": record["version"],
        "license": record["license"],
        "source_url": RECORD_URL,
        "acquired_utc": datetime.now(timezone.utc).isoformat(),
        "scope": [item["filename"] for item in downloaded],
        "selected_cohorts": list(record.get("selected_cohorts", ["B0"])),
        "acquisition_mode": "METADATA_ONLY" if not record.get("selected_cohorts") else "COHORT_ARCHIVES",
        "dicom_payload_acquired": False if not record.get("selected_cohorts") else True,
        "files": downloaded,
        "metadata_summary": metadata_summary,
        "cohort_archive_summaries": archive_summary,
        "data_stored_in_git": False,
        "training_executed": False,
        "clinical_use": False,
    }
    target = root / "mammo_mx_acquisition_manifest.json"
    temporary = target.with_suffix(".json.part")
    temporary.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def acquire(
    data_root: Path,
    *,
    cohorts: tuple[str, ...] = ("B0",),
    extract: bool = True,
    metadata_only: bool = False,
) -> dict[str, Any]:
    if metadata_only and (cohorts or extract):
        raise AcquisitionError(
            "El modo metadata-only exige cohorts=() y extract=False; "
            "no se permite descargar ni extraer archivos DICOM."
        )
    data_root = data_root.expanduser().resolve()
    ensure_outside_repository(data_root)
    data_root.mkdir(parents=True, exist_ok=True)
    record = fetch_record_manifest(cohorts=cohorts, metadata_only=metadata_only)

    pending_bytes = 0
    for item in record["files"]:
        target = data_root / item["filename"]
        valid, _ = verified_file(target, item)
        if not valid:
            partial = data_root / f"{item['filename']}.part"
            current = partial.stat().st_size if partial.is_file() else 0
            pending_bytes += max(0, item["size_bytes"] - min(current, item["size_bytes"]))

    safety_reserve = 1024 * 1024 * 1024
    required_free = pending_bytes + safety_reserve
    free_bytes = shutil.disk_usage(data_root).free
    if free_bytes < required_free:
        raise AcquisitionError(
            f"Espacio insuficiente para adquisición: se requieren {required_free:,} bytes "
            f"libres y hay {free_bytes:,}."
        )

    downloaded = [download_file(item, data_root) for item in record["files"]]
    metadata_summary = validate_metadata_csv(data_root / "Metadata.csv")
    archive_summaries: dict[str, Any] = {}
    if extract:
        for cohort in cohorts:
            for filename in COHORT_FILES[cohort]:
                archive_summaries[filename] = inspect_and_extract_archive(
                    data_root / filename,
                    data_root / "dicom" / Path(filename).stem,
                )

    manifest_path = write_manifest(
        data_root, record, downloaded, metadata_summary,
        archive_summaries if extract else None,
    )
    return {
        "manifest": manifest_path,
        "data_root": data_root,
        "metadata": metadata_summary,
        "archives": archive_summaries,
        "files": downloaded,
        "selected_cohorts": list(cohorts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Adquiere subconjuntos verificables de Mammo-MX fuera de Git."
    )
    parser.add_argument(
        "--data-root", type=Path, default=default_data_root(),
        help="Destino local persistente, siempre fuera del repositorio Git.",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--cohorts",
        nargs="+",
        choices=ALL_COHORTS,
        default=None,
        help="Categorías BI-RADS a descargar; B0 es solo un piloto.",
    )
    selection.add_argument(
        "--all-cohorts",
        action="store_true",
        help="Descarga los 13 ZIPs B0-B6 (74.6 GB comprimidos según el registro Zenodo).",
    )
    selection.add_argument(
        "--metadata-only",
        action="store_true",
        help="Descarga únicamente Metadata.csv (aprox. 1.2 MB); no descarga ZIP ni DICOM.",
    )
    parser.add_argument(
        "--no-extract", action="store_true",
        help="Descarga y verifica ZIP/Metadata sin extraer DICOM.",
    )
    args = parser.parse_args(argv)
    metadata_only = bool(args.metadata_only)
    selected_cohorts = (
        ()
        if metadata_only
        else tuple(ALL_COHORTS if args.all_cohorts else (args.cohorts or ["B0"]))
    )

    try:
        result = acquire(
            args.data_root,
            cohorts=selected_cohorts,
            extract=False if metadata_only else not args.no_extract,
            metadata_only=metadata_only,
        )
    except Exception as exc:
        print(f"ACQUISITION_INCOMPLETE: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print("MAMMO_MX_METADATA_ONLY=PASS" if metadata_only else "MAMMO_MX_ACQUISITION=PASS")
    print(f"Record: {RECORD_ID} | DOI: {RECORD_DOI} | License: {EXPECTED_LICENSE}")
    print(f"Metadata rows: {result['metadata']['rows']}")
    print(f"Unique ImageID values: {result['metadata']['unique_image_ids']}")
    if not metadata_only:
        for filename, summary in result["archives"].items():
            print(
                f"{filename} DICOM extracted: "
                f"{summary['dicom_extracted']}/{summary['dicom_candidates']}"
            )
    print(f"Selected cohorts: {','.join(result['selected_cohorts']) or 'NONE'}")
    print(f"Metadata-only: {metadata_only}")
    print("Manifest: mammo_mx_acquisition_manifest.json")
    print("DICOM_DOWNLOADED=FALSE" if metadata_only else "DICOM_DOWNLOADED=TRUE")
    print("DATA_IN_GIT=FALSE | TRAINING_EXECUTED=FALSE | CLINICAL_USE=FALSE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
