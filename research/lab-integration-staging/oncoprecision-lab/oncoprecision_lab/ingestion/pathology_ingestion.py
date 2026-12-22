"""Pathology helpers. Linkage between a pathology assertion and a breast/lesion is never inferred:
it becomes VERIFIED only through an explicit, auditable linkage-audit table."""
from __future__ import annotations

import dataclasses
from typing import Iterable, Mapping, Optional

from oncoprecision_lab.canonical.base import parse_canonical_id
from oncoprecision_lab.canonical.pathology import PathologyLinkage, PathologyRecord
from oncoprecision_lab.foundation.enums import (
    DiagnosisCategory, Laterality, LabelScope, LinkageStatus, MolecularSubtype, TemporalRelation)


def parse_diagnosis(raw: Optional[str]) -> DiagnosisCategory:
    v = (raw or "").strip().lower()
    if "malignant" in v:
        return DiagnosisCategory.MALIGNANT
    if "atypical" in v or "high risk" in v or "high_risk" in v:
        return DiagnosisCategory.ATYPICAL_OR_HIGH_RISK
    if "benign" in v:
        return DiagnosisCategory.BENIGN
    return DiagnosisCategory.UNKNOWN


def parse_subtype(raw: Optional[str]) -> MolecularSubtype:
    v = "".join(ch for ch in (raw or "").lower() if ch.isalnum())
    table = {"luminala": MolecularSubtype.LUMINAL_A, "luminalb": MolecularSubtype.LUMINAL_B,
             "her2": MolecularSubtype.HER2_ENRICHED, "her2positive": MolecularSubtype.HER2_ENRICHED,
             "her2enriched": MolecularSubtype.HER2_ENRICHED, "triplenegative": MolecularSubtype.TRIPLE_NEGATIVE,
             "tnbc": MolecularSubtype.TRIPLE_NEGATIVE}
    return table.get(v, MolecularSubtype.UNKNOWN)


def parse_temporal(raw: Optional[str]) -> TemporalRelation:
    v = (raw or "").strip().lower()
    if "after" in v:
        return TemporalRelation.BIOPSY_AFTER_IMAGING
    if "before" in v:
        return TemporalRelation.BIOPSY_BEFORE_IMAGING
    return TemporalRelation.UNKNOWN


def apply_linkage_audit(records: Iterable[PathologyRecord], audit_rows: Iterable[Mapping[str, str]],
                        audit_ref: str) -> tuple[list[PathologyRecord], list[Mapping[str, str]]]:
    """Upgrade records to VERIFIED linkage when an audit row for (patient, laterality) exists AND the
    record already resolves to a breast AND the audit states the temporal relation. Returns the new
    records and the audit rows that matched nothing."""
    audit = list(audit_rows)
    used: set[int] = set()
    out: list[PathologyRecord] = []
    for rec in records:
        patient_src = parse_canonical_id(rec.patient_id)[2]
        match = None
        for i, row in enumerate(audit):
            if (row.get("patient_id", "").strip() == patient_src
                    and row.get("laterality", "").strip().upper()[:1] == rec.laterality.value[:1]
                    and rec.laterality is not Laterality.UNKNOWN):
                match = (i, row)
                break
        if match is None or rec.linkage.breast_id is None:
            out.append(rec)
            continue
        i, row = match
        temporal = parse_temporal(row.get("temporal_relation"))
        if temporal is TemporalRelation.UNKNOWN:
            out.append(rec)
            continue
        used.add(i)
        specimen = (row.get("specimen_id") or "").strip() or None
        scope = rec.scope
        if scope in (LabelScope.PATIENT, LabelScope.UNKNOWN):
            scope = LabelScope.BREAST
        if specimen and scope is LabelScope.BREAST:
            scope = LabelScope.SPECIMEN
        linkage = dataclasses.replace(rec.linkage, status=LinkageStatus.VERIFIED, temporal=temporal, audit_ref=audit_ref)
        out.append(dataclasses.replace(rec, scope=scope, specimen_id=specimen or rec.specimen_id, linkage=linkage))
    unmatched = [r for i, r in enumerate(audit) if i not in used]
    return out, unmatched


def restrict_to_verified(snap) -> list[str]:
    """Explicit cohort selection after an audit: drop pathology records whose linkage is not VERIFIED.
    Returns the removed canonical ids so the exclusion is reported, never silent."""
    removed = [cid for cid, r in snap.pathology.items() if r.linkage.status is not LinkageStatus.VERIFIED]
    for cid in removed:
        del snap.pathology[cid]
    return removed
