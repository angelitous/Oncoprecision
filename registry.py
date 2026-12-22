"""Experiment Registry local con cadena de hashes (auditable).

INV-07: en el repositorio real YA existe un Experiment Registry con autoridad sobre experimentos,
runs, eventos, evidencia y artefactos. Este módulo define el *puerto* (`ExperimentRegistryPort`)
que el pipeline consume y una implementación local para ejecutar este paquete de forma autónoma;
integrar = escribir un adaptador del puerto sobre el registry real (no crear otro registro).
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Optional, Protocol

from .core import FailClosed, canonical_json, sha256_bytes


class ExperimentRegistryPort(Protocol):
    def create_experiment(self, name: str, hypothesis: str, task_id: str, source_id: str, protocol_hash: str) -> str: ...
    def start_run(self, experiment_id: str, config: dict, seed: int) -> str: ...
    def log_event(self, run_id: str, kind: str, payload: dict) -> None: ...
    def record_result(self, run_id: str, metrics: dict, verification: Optional[dict]) -> None: ...
    def attach_artifact(self, run_id: str, artifact_id: str, role: str) -> None: ...
    def finish_run(self, run_id: str, status: str) -> None: ...


class LocalExperimentRegistry:
    GENESIS = "0" * 64

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY, name TEXT, hypothesis TEXT, task_id TEXT,
            source_id TEXT, protocol_hash TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, experiment_id TEXT, config TEXT, seed INTEGER,
            status TEXT, started REAL, finished REAL);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, kind TEXT,
            payload TEXT, prev_hash TEXT, event_hash TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS results(run_id TEXT PRIMARY KEY, metrics TEXT, evidence_hash TEXT, verified INTEGER);
        CREATE TABLE IF NOT EXISTS run_artifacts(run_id TEXT, artifact_id TEXT, role TEXT);
        """)
        self.db.commit()

    # --- eventos encadenados
    def _last_hash(self) -> str:
        r = self.db.execute("SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return r[0] if r else self.GENESIS

    def log_event(self, run_id: str, kind: str, payload: dict) -> None:
        prev = self._last_hash()
        body = canonical_json({"run": run_id, "kind": kind, "payload": payload, "prev": prev})
        h = sha256_bytes(body.encode())
        self.db.execute("INSERT INTO events(run_id,kind,payload,prev_hash,event_hash,ts) VALUES(?,?,?,?,?,?)",
                        (run_id, kind, canonical_json(payload), prev, h, time.time()))
        self.db.commit()

    def verify_chain(self) -> bool:
        prev = self.GENESIS
        for run_id, kind, payload, p, h in self.db.execute(
                "SELECT run_id,kind,payload,prev_hash,event_hash FROM events ORDER BY seq"):
            body = canonical_json({"run": run_id, "kind": kind, "payload": json.loads(payload), "prev": prev})
            if p != prev or sha256_bytes(body.encode()) != h:
                return False
            prev = h
        return True

    # --- API
    def create_experiment(self, name, hypothesis, task_id, source_id, protocol_hash) -> str:
        eid = "exp_" + uuid.uuid4().hex[:12]
        self.db.execute("INSERT INTO experiments VALUES(?,?,?,?,?,?,?)",
                        (eid, name, hypothesis, task_id, source_id, protocol_hash, time.time()))
        self.db.commit()
        return eid

    def start_run(self, experiment_id: str, config: dict, seed: int) -> str:
        rid = "run_" + uuid.uuid4().hex[:12]
        self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                        (rid, experiment_id, canonical_json(config), seed, "RUNNING", time.time(), None))
        self.db.commit()
        self.log_event(rid, "RUN_STARTED", {"seed": seed, "config_hash": sha256_bytes(canonical_json(config).encode())})
        return rid

    def record_result(self, run_id: str, metrics: dict, verification: Optional[dict]) -> None:
        """verified=True solo si la verificación declara hash de evidencia y alcance (dev/sealed)."""
        verified = bool(verification and verification.get("evidence_hash") and verification.get("scope"))
        self.db.execute("INSERT OR REPLACE INTO results VALUES(?,?,?,?)",
                        (run_id, canonical_json(metrics), (verification or {}).get("evidence_hash"), int(verified)))
        self.db.commit()
        self.log_event(run_id, "RESULT_RECORDED", {"verified": verified, "scope": (verification or {}).get("scope")})

    def attach_artifact(self, run_id: str, artifact_id: str, role: str) -> None:
        self.db.execute("INSERT INTO run_artifacts VALUES(?,?,?)", (run_id, artifact_id, role))
        self.db.commit()
        self.log_event(run_id, "ARTIFACT_ATTACHED", {"artifact_id": artifact_id, "role": role})

    def finish_run(self, run_id: str, status: str) -> None:
        if status == "SUCCEEDED" and self.db.execute("SELECT 1 FROM results WHERE run_id=?", (run_id,)).fetchone() is None:
            raise FailClosed("Run no puede cerrarse como SUCCEEDED sin resultado registrado")
        self.db.execute("UPDATE runs SET status=?, finished=? WHERE id=?", (status, time.time(), run_id))
        self.db.commit()
        self.log_event(run_id, "RUN_FINISHED", {"status": status})

    def run_summary(self, run_id: str) -> dict:
        r = self.db.execute("SELECT status,seed FROM runs WHERE id=?", (run_id,)).fetchone()
        res = self.db.execute("SELECT metrics,verified FROM results WHERE run_id=?", (run_id,)).fetchone()
        arts = self.db.execute("SELECT artifact_id,role FROM run_artifacts WHERE run_id=?", (run_id,)).fetchall()
        return {"status": r[0], "seed": r[1], "metrics": json.loads(res[0]) if res else None,
                "verified": bool(res[1]) if res else False, "artifacts": arts}
