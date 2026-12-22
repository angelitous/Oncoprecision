"""Splits por paciente deterministas y verificación anti-fuga."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np

from .contracts import ContractMixin, PatientLinkage
from .core import ContractViolation, FailClosed, LeakageError

PARTITIONS = ("train", "val", "test")


@dataclass(frozen=True)
class SplitManifest(ContractMixin):
    source_id: str
    level: str                   # PATIENT | STUDY_LEVEL_ONLY
    seed: int
    fractions: tuple
    assignment: tuple            # ((patient_id, partition), ...) ordenado

    def validate(self):
        if abs(sum(self.fractions) - 1.0) > 1e-9 or len(self.fractions) != 3:
            raise ContractViolation("fractions debe sumar 1 con 3 particiones")
        return self

    def partition_of(self, patient_id: str) -> str:
        for p, part in self.assignment:
            if p == patient_id:
                return part
        raise KeyError(patient_id)

    def patients(self, partition: str) -> list:
        return [p for p, part in self.assignment if part == partition]


def make_split(patient_ids: Iterable[str], fractions=(0.6, 0.2, 0.2), seed: int = 0,
               linkage: PatientLinkage = PatientLinkage.VERIFIED, source_id: str = "",
               require_patient_level: bool = True, strata: Optional[dict] = None) -> SplitManifest:
    if linkage is not PatientLinkage.VERIFIED and require_patient_level:
        raise FailClosed("Identidad de paciente no verificable: split por paciente bloqueado "
                         "(usa require_patient_level=False y rotula STUDY_LEVEL_ONLY)")
    ids = sorted(set(patient_ids))
    if len(ids) < 3:
        raise FailClosed("Se necesitan al menos 3 pacientes para tres particiones")
    rng = np.random.default_rng(seed)
    groups = {}
    for p in ids:
        groups.setdefault(strata[p] if strata else "_", []).append(p)
    assign = {}
    for key in sorted(groups, key=str):
        g = list(groups[key])
        rng.shuffle(g)
        n = len(g)
        n_tr = max(1, int(round(fractions[0] * n))) if n >= 3 else n
        n_va = max(1 if n >= 3 else 0, int(round(fractions[1] * n)))
        if n_tr + n_va >= n and n >= 3:
            n_va = max(1, n - n_tr - 1)
            n_tr = n - n_va - 1
        for i, p in enumerate(g):
            assign[p] = "train" if i < n_tr else ("val" if i < n_tr + n_va else "test")
    # garantiza que cada partición tenga al menos un paciente
    for part in PARTITIONS:
        if part not in assign.values():
            donor = max(PARTITIONS, key=lambda q: list(assign.values()).count(q))
            victim = sorted(p for p, q in assign.items() if q == donor)[0]
            assign[victim] = part
    level = "PATIENT" if linkage is PatientLinkage.VERIFIED else "STUDY_LEVEL_ONLY"
    return SplitManifest(source_id, level, seed, tuple(fractions),
                         tuple(sorted(assign.items()))).validate()


def verify_no_leakage(manifest: SplitManifest, items: Iterable[tuple]) -> None:
    """items: (patient_id, image_id, partition_usada). Falla si un paciente aparece fuera de su partición."""
    seen = {}
    for patient_id, image_id, used in items:
        try:
            assigned = manifest.partition_of(patient_id)
        except KeyError:
            raise LeakageError(f"Paciente {patient_id} no está en el manifiesto de split")
        if used != assigned:
            raise LeakageError(f"Fuga: {image_id} del paciente {patient_id} usado en '{used}' "
                               f"pero asignado a '{assigned}'")
        seen.setdefault(patient_id, set()).add(used)
    for p, parts in seen.items():
        if len(parts) > 1:
            raise LeakageError(f"Paciente {p} aparece en varias particiones: {sorted(parts)}")
