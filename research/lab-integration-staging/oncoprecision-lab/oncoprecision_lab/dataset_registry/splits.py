"""Deterministic patient-level split generation for sources that publish no split."""
from __future__ import annotations

from typing import Sequence

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.foundation.enums import IdentityResolution, Split, SplitOrigin
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import sha256_text


def generate_patient_splits(snap: DatasetSnapshot, seed: int,
                            fractions: Sequence[float] = (0.7, 0.15, 0.15)) -> None:
    """Assign every PATIENT (all views, all studies, all aliases) to exactly one split.

    Refuses sources whose grouping unit is not a real patient: with exam-level surrogate identity a
    generated split could place the same person in train and test. Use the published split there."""
    if abs(sum(fractions) - 1.0) > 1e-9 or len(fractions) != 3 or min(fractions) < 0:
        raise ContractError("fractions must be three non-negative numbers summing to 1")
    if snap.splits:
        raise ContractError("snapshot already has split assignments; splits are never silently overwritten")
    if any(p.identity_resolution is not IdentityResolution.SOURCE_PATIENT_ID for p in snap.patients.values()):
        raise ContractError("cannot generate patient-level splits without source patient identity")
    cut1, cut2 = fractions[0], fractions[0] + fractions[1]
    for pid, p in sorted(snap.patients.items()):
        key = min(p.source_record_id, *p.alternate_source_ids)   # aliases of one participant share a key
        u = int(sha256_text(f"{seed}:{key}")[:8], 16) / 2**32
        split = Split.TRAIN if u < cut1 else (Split.VALIDATION if u < cut2 else Split.TEST)
        snap.set_split(pid, split, SplitOrigin.GENERATED)
