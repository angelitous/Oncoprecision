"""Núcleo: hashing canónico, errores fail-closed y ejes de estado de implementación."""
from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
from typing import Any

import numpy as np


class OncoError(Exception):
    """Base de todos los errores del sistema."""


class FailClosed(OncoError):
    """Operación bloqueada por falta de evidencia, autorización o compatibilidad."""


class ContractViolation(OncoError):
    """Un contrato de datos viola sus invariantes."""


class LeakageError(OncoError):
    """Se detectó (o se habría producido) contaminación entre particiones o fuentes."""


class SealedTestViolation(OncoError):
    """Uso indebido del conjunto de test sellado."""


class CapacityError(OncoError):
    """La caché acotada no puede alojar el activo sin violar leases."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_array(a: np.ndarray) -> str:
    a = np.ascontiguousarray(a)
    h = hashlib.sha256()
    h.update(str(a.shape).encode())
    h.update(str(a.dtype).encode())
    h.update(a.tobytes())
    return h.hexdigest()


def _default(o: Any) -> Any:
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: getattr(o, f.name) for f in dataclasses.fields(o)}
    if isinstance(o, enum.Enum):
        return o.value
    if isinstance(o, np.ndarray):
        return {"__ndarray__": sha256_array(o), "shape": list(o.shape), "dtype": str(o.dtype)}
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (set, frozenset)):
        return sorted(o, key=repr)
    if isinstance(o, bytes):
        return {"__bytes__": sha256_bytes(o)}
    raise TypeError(f"No canonicalizable: {type(o)!r}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, default=_default, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_json(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj).encode("utf-8"))


# --------------------------------------------------------------------------
# Ejes de estado de implementación (ADR propuesta: existencia / integración / evidencia)
# --------------------------------------------------------------------------
class CodeState(str, enum.Enum):
    SPECIFIED = "SPECIFIED"
    PROTOTYPE = "PROTOTYPE"
    PARTIAL = "PARTIAL"
    EXISTING = "EXISTING"
    BLOCKED = "BLOCKED"
    PROPOSED = "PROPOSED"
    UNKNOWN = "UNKNOWN"


class IntegrationState(str, enum.Enum):
    NONE = "NONE"
    ADAPTER_ONLY = "ADAPTER_ONLY"
    RUNTIME_LOCAL = "RUNTIME_LOCAL"          # ejecuta en este paquete
    REGISTRY_BOUND = "REGISTRY_BOUND"        # integrado al Experiment Registry real


class EvidenceState(enum.IntEnum):
    NONE = 0
    SYNTHETIC_TECHNICAL = 1   # verificado con datos sintéticos / tests de software
    INTERNAL_DEV = 2          # cohorte real, solo desarrollo/validación
    INTERNAL_SEALED = 3       # test sellado real, misma fuente
    EXTERNAL = 4              # fuente independiente
    INSTITUTIONAL = 5         # validación institucional (hospital)


# Etiquetas literales de niveles de afirmación (protocolo de experimentación)
CLAIM_LEVELS = (
    "Propuesto", "Implementado", "Ejecutado", "Verificado técnicamente",
    "Evaluado internamente", "Probado externamente",
    "Evaluado prospectivamente/reader study", "Autorizado para uso clínico",
)


@dataclasses.dataclass(frozen=True)
class StatusAxes:
    code: CodeState
    integration: IntegrationState
    evidence: EvidenceState

    @property
    def implemented(self) -> bool:
        """IMPLEMENTED exige (a) código EXISTING, (b) REGISTRY_BOUND y (c) evidencia sellada real."""
        return (
            self.code is CodeState.EXISTING
            and self.integration is IntegrationState.REGISTRY_BOUND
            and self.evidence >= EvidenceState.INTERNAL_SEALED
        )

    @property
    def claim_level(self) -> str:
        if self.evidence >= EvidenceState.EXTERNAL:
            return CLAIM_LEVELS[5]
        if self.evidence >= EvidenceState.INTERNAL_DEV:
            return CLAIM_LEVELS[4]
        if self.evidence is EvidenceState.SYNTHETIC_TECHNICAL:
            return CLAIM_LEVELS[3]
        if self.integration in (IntegrationState.RUNTIME_LOCAL, IntegrationState.REGISTRY_BOUND):
            return CLAIM_LEVELS[2]
        if self.code in (CodeState.PROTOTYPE, CodeState.PARTIAL, CodeState.EXISTING):
            return CLAIM_LEVELS[1]
        return CLAIM_LEVELS[0]
