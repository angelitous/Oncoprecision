"""Caché acotada de activos (DICOM bajo demanda) y archivo durable de artefactos.

La caché NO es un dataset permanente: content-addressed, SHA-256, LRU, leases, límite de bytes,
re-fetch por referencia estable. El archivo durable NO borra nada automáticamente.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .core import CapacityError, ContractViolation, FailClosed, sha256_bytes, sha256_json

RETAIN_UNTIL_PRESSURE = "RETAIN_UNTIL_PRESSURE"
EVICT_AFTER_USE = "EVICT_AFTER_USE"


class Lease:
    def __init__(self, cache: "BoundedAssetCache", lease_id: int, sha: str, path: Path):
        self._cache, self.lease_id, self.sha256, self.path = cache, lease_id, sha, path
        self._released = False

    def read_bytes(self) -> bytes:
        return self.path.read_bytes()

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._cache._release(self.lease_id, self.sha256)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


class BoundedAssetCache:
    def __init__(self, root: str, max_bytes: int, provider: Callable[[str], bytes],
                 mode: str = RETAIN_UNTIL_PRESSURE, verify_on_hit: bool = True):
        if mode not in (RETAIN_UNTIL_PRESSURE, EVICT_AFTER_USE):
            raise ContractViolation("mode inválido")
        self.root = Path(root)
        (self.root / "objects").mkdir(parents=True, exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        self.max_bytes, self.provider, self.mode, self.verify_on_hit = max_bytes, provider, mode, verify_on_hit
        self.db = sqlite3.connect(str(self.root / "index.sqlite"))
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS assets(sha256 TEXT PRIMARY KEY, size INTEGER, last_access REAL, path TEXT);
        CREATE TABLE IF NOT EXISTS refs(ref TEXT PRIMARY KEY, sha256 TEXT, first_fetched REAL, bytes INTEGER);
        CREATE TABLE IF NOT EXISTS leases(lease_id INTEGER PRIMARY KEY AUTOINCREMENT, sha256 TEXT, ts REAL);
        """)
        self.db.execute("DELETE FROM leases")  # leases de procesos previos no sobreviven
        self.db.commit()
        self.counters = {"hits": 0, "misses": 0, "bytes_downloaded": 0, "evictions": 0,
                         "hash_failures": 0, "provider_failures": 0}

    # ------------------------------------------------------------------ utilidades
    def used_bytes(self) -> int:
        r = self.db.execute("SELECT COALESCE(SUM(size),0) FROM assets").fetchone()
        return int(r[0])

    def _leased(self, sha: str) -> bool:
        return self.db.execute("SELECT 1 FROM leases WHERE sha256=?", (sha,)).fetchone() is not None

    def _evict(self, sha: str) -> None:
        row = self.db.execute("SELECT path FROM assets WHERE sha256=?", (sha,)).fetchone()
        if row:
            try:
                os.remove(row[0])
            except FileNotFoundError:
                pass
            self.db.execute("DELETE FROM assets WHERE sha256=?", (sha,))
            self.db.commit()
            self.counters["evictions"] += 1

    def _make_room(self, needed: int) -> None:
        if needed > self.max_bytes:
            raise CapacityError(f"Activo de {needed} B excede el límite de caché ({self.max_bytes} B)")
        while self.used_bytes() + needed > self.max_bytes:
            rows = self.db.execute("SELECT sha256 FROM assets ORDER BY last_access ASC").fetchall()
            victim = next((r[0] for r in rows if not self._leased(r[0])), None)
            if victim is None:
                raise CapacityError("Sin espacio: todos los activos están bajo lease activo (no se evictan)")
            self._evict(victim)

    # ------------------------------------------------------------------ API
    def acquire(self, ref: str, expected_sha256: Optional[str] = None) -> Lease:
        row = self.db.execute("SELECT sha256 FROM refs WHERE ref=?", (ref,)).fetchone()
        if row:
            sha = row[0]
            a = self.db.execute("SELECT path FROM assets WHERE sha256=?", (sha,)).fetchone()
            if a and Path(a[0]).exists():
                ok = True
                if self.verify_on_hit:
                    ok = sha256_bytes(Path(a[0]).read_bytes()) == sha
                if ok and (expected_sha256 is None or expected_sha256 == sha):
                    self.counters["hits"] += 1
                    return self._lease(sha, Path(a[0]))
                self.counters["hash_failures"] += 1
                if not self._leased(sha):
                    self._evict(sha)
        # miss -> recuperar por referencia estable
        self.counters["misses"] += 1
        try:
            data = self.provider(ref)
        except Exception as exc:
            self.counters["provider_failures"] += 1
            raise FailClosed(f"Provider falló para {ref}: {exc}") from exc
        sha = sha256_bytes(data)
        if expected_sha256 and sha != expected_sha256:
            self.counters["hash_failures"] += 1
            raise FailClosed(f"SHA-256 no coincide para {ref}: esperado {expected_sha256[:12]}…, obtenido {sha[:12]}…")
        existing = self.db.execute("SELECT path FROM assets WHERE sha256=?", (sha,)).fetchone()
        if existing is None:
            self._make_room(len(data))
            final = self.root / "objects" / sha[:2] / sha
            final.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.root / "tmp"))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, final)
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
            self.db.execute("INSERT INTO assets VALUES(?,?,?,?)", (sha, len(data), time.time(), str(final)))
            self.counters["bytes_downloaded"] += len(data)
            path = final
        else:
            path = Path(existing[0])  # deduplicación por contenido
        self.db.execute("INSERT OR REPLACE INTO refs VALUES(?,?,?,?)", (ref, sha, time.time(), len(data)))
        self.db.commit()
        return self._lease(sha, path)

    def _lease(self, sha: str, path: Path) -> Lease:
        cur = self.db.execute("INSERT INTO leases(sha256, ts) VALUES(?,?)", (sha, time.time()))
        self.db.execute("UPDATE assets SET last_access=? WHERE sha256=?", (time.time(), sha))
        self.db.commit()
        return Lease(self, cur.lastrowid, sha, path)

    def _release(self, lease_id: int, sha: str) -> None:
        self.db.execute("DELETE FROM leases WHERE lease_id=?", (lease_id,))
        self.db.commit()
        if self.mode == EVICT_AFTER_USE and not self._leased(sha):
            self._evict(sha)

    def stats(self) -> dict:
        n = self.db.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        return {**self.counters, "assets": n, "used_bytes": self.used_bytes(), "max_bytes": self.max_bytes}


# ------------------------------------------------------------------------- archivo durable
@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    sha256: str
    kind: str
    size: int
    experiment_id: Optional[str]
    run_id: Optional[str]
    metadata: dict


class ArtifactArchive:
    """Inmutable y content-addressed. No existe API de borrado: la retención es decisión humana (ADR)."""

    CHECKPOINT_FIELDS = ("model_version", "role", "epoch", "selection_metric", "metric_direction",
                         "selection_reason", "protocol_hash", "source_id")

    def __init__(self, root: str):
        self.root = Path(root)
        (self.root / "objects").mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.root / "archive.sqlite"))
        self.db.execute("CREATE TABLE IF NOT EXISTS artifacts(artifact_id TEXT PRIMARY KEY, sha256 TEXT, kind TEXT,"
                        " size INTEGER, experiment_id TEXT, run_id TEXT, metadata TEXT, created REAL)")
        self.db.commit()

    def put_bytes(self, data: bytes, kind: str, metadata: Optional[dict] = None,
                  experiment_id: Optional[str] = None, run_id: Optional[str] = None) -> ArtifactRecord:
        sha = sha256_bytes(data)
        aid = "art_" + sha256_json([sha, kind, run_id])[:20]
        path = self.root / "objects" / sha[:2] / sha
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(path.parent))
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        meta = metadata or {}
        if self.db.execute("SELECT 1 FROM artifacts WHERE artifact_id=?", (aid,)).fetchone() is None:
            self.db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?)",
                            (aid, sha, kind, len(data), experiment_id, run_id,
                             json.dumps(meta, sort_keys=True, default=str), time.time()))
            self.db.commit()
        return ArtifactRecord(aid, sha, kind, len(data), experiment_id, run_id, meta)

    def put_file(self, path: str, kind: str, **kw) -> ArtifactRecord:
        return self.put_bytes(Path(path).read_bytes(), kind, **kw)

    def put_checkpoint(self, data: bytes, *, experiment_id: str, run_id: str, **fields) -> ArtifactRecord:
        missing = [f for f in self.CHECKPOINT_FIELDS if f not in fields]
        if missing:
            raise ContractViolation(f"Checkpoint sin campos obligatorios: {missing}")
        if fields["metric_direction"] not in ("max", "min"):
            raise ContractViolation("metric_direction debe ser 'max' o 'min'")
        return self.put_bytes(data, "checkpoint", metadata=fields, experiment_id=experiment_id, run_id=run_id)

    def get(self, artifact_id: str) -> ArtifactRecord:
        r = self.db.execute("SELECT artifact_id,sha256,kind,size,experiment_id,run_id,metadata FROM artifacts"
                            " WHERE artifact_id=?", (artifact_id,)).fetchone()
        if not r:
            raise KeyError(artifact_id)
        return ArtifactRecord(r[0], r[1], r[2], r[3], r[4], r[5], json.loads(r[6]))

    def verify(self, artifact_id: str) -> bool:
        rec = self.get(artifact_id)
        p = self.root / "objects" / rec.sha256[:2] / rec.sha256
        return p.exists() and sha256_bytes(p.read_bytes()) == rec.sha256

    def restore(self, artifact_id: str, dest: str) -> str:
        rec = self.get(artifact_id)
        data = (self.root / "objects" / rec.sha256[:2] / rec.sha256).read_bytes()
        if sha256_bytes(data) != rec.sha256:
            raise FailClosed("Artefacto corrupto: el hash no coincide")
        Path(dest).write_bytes(data)
        return dest

    def delete(self, *_a, **_k):
        raise FailClosed("Los artefactos durables no se eliminan automáticamente (política de retención por ADR)")
