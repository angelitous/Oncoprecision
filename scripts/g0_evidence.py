#!/usr/bin/env python3
"""Local-only G0 evidence sealing; reports never enter Git."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

class EvidenceError(RuntimeError):
    pass

REPORT_NAMES = (
    "environment_report.json", "extraction_report.json", "source_integrity.json",
    "backup_report.json", "sandbox_report.json", "test_report.json",
    "git_integrity.json", "acceptance_report.json",
)

def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def _atomic_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise EvidenceError("No se escribe evidencia sobre symlinks.")
    fd, name = tempfile.mkstemp(prefix=".g0-", suffix=".partial", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def write_evidence(root: Path, reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    hashes = []
    missing = []
    for filename in REPORT_NAMES:
        report = reports.get(filename.removesuffix(".json"))
        if report is None:
            missing.append(filename)
            report = {
                "schema_version": "1.0", "status": "NOT_RUN",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "reason": "stage_not_completed",
            }
        payload = (json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        _atomic_bytes(root / filename, payload)
        reread = json.loads((root / filename).read_text(encoding="utf-8"))
        if not isinstance(reread, dict):
            raise EvidenceError(f"Informe JSON inválido: {filename}")
        hashes.append(f"{_digest(root / filename)}  {filename}")
    sums = "\n".join(hashes) + "\n"
    _atomic_bytes(root / "SHA256SUMS.txt", sums.encode("ascii"))
    # Re-read and compare every sealed entry after all writes are closed.
    for line in (root / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        digest, filename = line.split("  ", 1)
        if _digest(root / filename) != digest:
            raise EvidenceError(f"Falló SHA256SUMS: {filename}")
    return {
        "schema_version": "1.0", "status": "PASS" if not missing else "INCOMPLETE",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "report_count": len(REPORT_NAMES), "missing_reports": missing,
        "sha256sums_sha256": _digest(root / "SHA256SUMS.txt"),
        "evidence_directory": str(root),
        "files": [line.split("  ", 1)[1] for line in hashes] + ["SHA256SUMS.txt"],
    }

def verify_evidence(root: Path) -> dict[str, Any]:
    sums = root / "SHA256SUMS.txt"
    if not sums.is_file():
        raise EvidenceError("Falta SHA256SUMS.txt.")
    verified = 0
    for line in sums.read_text(encoding="ascii").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise EvidenceError("Formato SHA256SUMS inválido.")
        filename = parts[1]
        if Path(filename).name != filename:
            raise EvidenceError("Ruta no permitida en SHA256SUMS.")
        item = root / filename
        if not item.is_file() or _digest(item) != parts[0]:
            raise EvidenceError(f"Integridad de evidencia inválida: {filename}")
        json.loads(item.read_text(encoding="utf-8"))
        verified += 1
    return {"status": "PASS", "verified_reports": verified}
