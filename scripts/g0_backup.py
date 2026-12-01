#!/usr/bin/env python3
"""Verified, resumable G0 backup to a physically independent USB/1394/SD disk."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import g0_windows_storage as storage

class BackupError(RuntimeError):
    pass

def _run_git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        check=False, encoding="utf-8", errors="replace"
    )
    if check and result.returncode:
        raise BackupError((result.stderr or result.stdout or "Git command failed").strip())
    return result

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise BackupError(f"Se rechaza un symlink en backup: {path.name}")
    if path.exists():
        if path.is_file() and _sha(path.read_bytes()) == _sha(data):
            return
        raise BackupError(f"Existe contenido distinto; no se sobrescribe: {path.name}")
    temporary = path.with_name(path.name + ".partial")
    if temporary.exists():
        raise BackupError(f"Existe un archivo parcial previo: {temporary.name}")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() or path.is_symlink():
            raise BackupError("El destino apareció durante la escritura.")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def _copy_tree_no_symlinks(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise BackupError(f"No existe la cuarentena persistente: {source.name}")
    if destination.is_symlink():
        raise BackupError("El destino de cuarentena en el backup es un symlink.")
    for item in source.rglob("*"):
        if item.is_symlink():
            raise BackupError("La cuarentena contiene un symlink; respaldo rechazado.")
    if destination.exists():
        if not destination.is_dir():
            raise BackupError("El destino de cuarentena en backup no es una carpeta.")
        # Idempotent file-by-file copy: identical files are reused; conflicts stop.
        for item in source.rglob("*"):
            if item.is_dir():
                continue
            relative = item.relative_to(source)
            _atomic_write(destination / relative, item.read_bytes())
    else:
        shutil.copytree(source, destination)

def _write_source_assets(repo: Path, destination: Path) -> list[dict[str, Any]]:
    files = [
        ("oncoprecision_arp_aime_colab_v0_2.py", "assets/oncoprecision_arp_aime_colab_v0_2.py"),
        ("docs/forensics/embedded_artifacts_manifest.json", "assets/embedded_artifacts_manifest.json"),
    ]
    records = []
    for git_path, relative in files:
        result = subprocess.run(
            ["git", "-C", str(repo), "show", f"HEAD:{git_path}"],
            capture_output=True, check=False,
        )
        if result.returncode:
            raise BackupError(f"No se pudo leer el blob Git: {git_path}")
        raw = result.stdout
        _atomic_write(destination / relative, raw)
        records.append({"path": relative, "size_bytes": len(raw), "sha256": _sha(raw)})
    return records

def _restore_bundle(bundle: Path, expected_commit: str, temp_root: Path) -> dict[str, Any]:
    listing = _run_git(temp_root, "bundle", "list-heads", str(bundle)).stdout
    heads = {}
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 2:
            heads[parts[1]] = parts[0]
    ref = "refs/heads/sprint/S0"
    if heads.get(ref) != expected_commit:
        raise BackupError("El bundle no contiene sprint/S0 en el commit esperado.")
    restore = temp_root / "restore"
    _run_git(temp_root, "clone", "--quiet", "--no-checkout", "--branch", "sprint/S0", str(bundle), str(restore))
    restored = _run_git(restore, "rev-parse", "refs/heads/sprint/S0").stdout.strip()
    if restored != expected_commit:
        raise BackupError("La restauración de prueba no recuperó el commit esperado.")
    _run_git(restore, "fsck", "--full")
    return {"status": "PASS", "branch": "sprint/S0", "commit": restored}

def select_external_destination(repository_root: Path, min_free_bytes: int = 128 * 1024 * 1024) -> tuple[Path | None, dict[str, Any]]:
    try:
        devices = storage.discover_external_volumes(repository_root, min_free_bytes)
    except storage.StorageError as exc:
        return None, {"status": "MANUAL_REQUIRED", "manual_required": "CONNECT_EXTERNAL_STORAGE", "reason": str(exc)}
    if not devices:
        return None, {"status": "MANUAL_REQUIRED", "manual_required": "CONNECT_EXTERNAL_STORAGE", "reason": "No se detectó un disco externo con identidad física verificable y espacio suficiente."}
    if len(devices) == 1:
        return Path(devices[0].root) / "OncoPrecision-G0", {"status": "AUTO_SELECTED", "device": devices[0].public_dict()}
    print("Se detectaron varios discos externos elegibles:")
    for index, device in enumerate(devices, 1):
        print(f"  {index}. {device.root} — {device.free_bytes // (1024**3)} GiB libres — ID {device.physical_id_sha256[:12]}")
    while True:
        choice = input("Selecciona un número de dispositivo: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(devices):
            selected = devices[int(choice) - 1]
            return Path(selected.root) / "OncoPrecision-G0", {"status": "USER_SELECTED", "device": selected.public_dict()}
        print("Selección no válida.")

def create_verified_backup(
    repository_root: Path,
    quarantine_root: Path,
    destination: Path | None = None,
    minimum_free_bytes: int = 128 * 1024 * 1024,
) -> dict[str, Any]:
    repo = repository_root.resolve()
    if destination is None:
        destination, selection = select_external_destination(repo, minimum_free_bytes)
        if destination is None:
            return {
                "status": "INCOMPLETE", "offline_backup": "INCOMPLETE",
                "physical_independence": "INCOMPLETE",
                "manual_required": selection.get("manual_required"),
                "reason": selection.get("reason"),
            }
    else:
        selection = {"status": "EXPLICIT_DESTINATION"}
    probe = Path(destination)
    while not probe.exists():
        if probe.parent == probe:
            raise BackupError("No existe un punto de montaje para el respaldo.")
        probe = probe.parent
    identity = storage.inspect_destination(probe, repo)
    if not storage.is_independent_external(identity):
        raise BackupError(f"Destino rechazado: {identity.reason}")
    if identity.free_bytes < minimum_free_bytes:
        raise BackupError("El dispositivo externo no tiene espacio libre suficiente.")
    status = _run_git(repo, "status", "--porcelain").stdout.strip()
    if status:
        raise BackupError("El checkout contiene cambios; no se crea un bundle incompleto.")
    branch = _run_git(repo, "branch", "--show-current").stdout.strip()
    if branch != "sprint/S0":
        raise BackupError("El respaldo G0 debe crearse desde sprint/S0.")
    commit = _run_git(repo, "rev-parse", "HEAD").stdout.strip()
    manifest_path = quarantine_root / "g0_quarantine_manifest.json"
    if not manifest_path.is_file():
        raise BackupError("Falta g0_quarantine_manifest.json; no se respalda una cuarentena no sellada.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "STATIC_EXTRACTION_PASS":
        raise BackupError("La cuarentena no declara STATIC_EXTRACTION_PASS.")
    root = Path(destination)
    if root.is_symlink():
        raise BackupError("El destino raíz del backup es un symlink.")
    root.mkdir(parents=True, exist_ok=True)
    backup_dir = root / commit
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / "assets").mkdir(exist_ok=True)
    (backup_dir / "git").mkdir(exist_ok=True)
    records = _write_source_assets(repo, backup_dir)
    _copy_tree_no_symlinks(quarantine_root, backup_dir / "quarantine")
    bundle = backup_dir / "git" / "oncoprecision-s0.bundle"
    if not bundle.exists():
        temp_bundle = bundle.with_suffix(".bundle.partial")
        _run_git(repo, "bundle", "create", str(temp_bundle), "refs/heads/sprint/S0")
        with temp_bundle.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temp_bundle, bundle)
    _run_git(repo, "bundle", "verify", str(bundle))
    with tempfile.TemporaryDirectory(prefix="onco-g0-restore-") as temp:
        restore_report = _restore_bundle(bundle, commit, Path(temp))
    records.append({
        "path": "git/oncoprecision-s0.bundle",
        "size_bytes": bundle.stat().st_size,
        "sha256": _sha(bundle.read_bytes()),
    })
    for item in sorted((backup_dir / "quarantine").rglob("*")):
        if item.is_file():
            records.append({
                "path": item.relative_to(backup_dir).as_posix(),
                "size_bytes": item.stat().st_size,
                "sha256": _sha(item.read_bytes()),
            })
    backup_manifest = {
        "schema_version": "1.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "repository": "angelitous/Oncoprecision",
        "branch": branch,
        "commit": commit,
        "physical_device_id_sha256": identity.physical_id_sha256,
        "volume_guid": identity.volume_guid,
        "files": sorted(records, key=lambda item: item["path"]),
        "validation": {
            "physical_independence": "PASS",
            "content_integrity": "PASS",
            "git_bundle": "PASS",
            "restore_test": restore_report["status"],
        },
    }
    _atomic_write(
        backup_dir / "offline_backup_manifest.json",
        (json.dumps(backup_manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    # Read-after-write verification covers every payload named by the manifest.
    for entry in backup_manifest["files"]:
        item = backup_dir / entry["path"]
        if not item.is_file() or item.stat().st_size != entry["size_bytes"] or _sha(item.read_bytes()) != entry["sha256"]:
            raise BackupError(f"Read-after-write hash mismatch: {entry['path']}")
    # Verify the manifest itself is parseable and bound to this commit/device.
    reread = json.loads((backup_dir / "offline_backup_manifest.json").read_text(encoding="utf-8"))
    if reread.get("commit") != commit or reread.get("physical_device_id_sha256") != identity.physical_id_sha256:
        raise BackupError("El manifiesto de respaldo cambió tras su escritura.")
    return {
        "status": "BACKUP_CONTENTS_PASS",
        "directory": str(backup_dir),
        "volume_root": identity.root,
        "volume_guid": identity.volume_guid,
        "physical_device_id_sha256": identity.physical_id_sha256,
        "physical_independence": "PASS",
        "content_integrity": "PASS",
        "git_bundle": "PASS",
        "restore_test": "PASS",
        "eject_status": "PENDING_SAFE_DISCONNECT",
        "offline_backup": "INCOMPLETE",
        "commit": commit,
        "file_count": len(records),
        "selection": selection,
    }
