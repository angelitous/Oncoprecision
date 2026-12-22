from __future__ import annotations

from collections import Counter

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import (
    Availability, Check, EvidenceStatus, LinkageStatus, Laterality)


def check_pathology_linkage(snap: DatasetSnapshot):
    method = "domain_validation.pathology_linkage@0.1"
    if not snap.pathology:
        return evidence(Check.PATHOLOGY_LINKAGE, snap, EvidenceStatus.NOT_APPLICABLE, "no pathology records", method=method)
    problems = []
    for rec in snap.pathology.values():
        if rec.patient_id not in snap.patients:
            problems.append((rec.canonical_id, "PATIENT_NOT_FOUND"))
        lk = rec.linkage
        if lk.status is LinkageStatus.BROKEN:
            problems.append((rec.canonical_id, "LINK_BROKEN"))
        if lk.breast_id is not None:
            breast = snap.breasts.get(lk.breast_id)
            if breast is None:
                problems.append((rec.canonical_id, "BREAST_NOT_FOUND"))
            else:
                if breast.patient_id != rec.patient_id:
                    problems.append((rec.canonical_id, "BREAST_BELONGS_TO_OTHER_PATIENT"))
                if Laterality.UNKNOWN not in (breast.laterality, rec.laterality) and breast.laterality != rec.laterality:
                    problems.append((rec.canonical_id, "LATERALITY_MISMATCH"))
        if lk.lesion_id is not None and lk.lesion_id not in snap.annotations:
            problems.append((rec.canonical_id, "LESION_NOT_FOUND"))
    recs = list(snap.pathology.values())
    verified = [r for r in recs if r.linkage.status is LinkageStatus.VERIFIED]
    details = {"n_records": len(recs), "by_scope": dict(Counter(r.scope.value for r in recs)),
               "by_linkage": dict(Counter(r.linkage.status.value for r in recs)),
               "verified_breast_level": sum(r.breast_level_usable for r in recs),
               "verified_lesion_level": sum(r.lesion_level_usable for r in recs),
               "patient_level_only": sum(r.scope.value in ("PATIENT", "UNKNOWN") for r in recs),
               "partial_records": sum(r.completeness is not Availability.AVAILABLE for r in recs),
               "problems": sample(problems)}
    if problems:
        return evidence(Check.PATHOLOGY_LINKAGE, snap, EvidenceStatus.FAILED, "pathology linkage is inconsistent",
                        method=method, n_checked=len(recs), n_failed=len(problems), details=details)
    if len(verified) == len(recs):
        return evidence(Check.PATHOLOGY_LINKAGE, snap, EvidenceStatus.VERIFIED, "all pathology links are audited",
                        method=method, n_checked=len(recs), details=details)
    return evidence(Check.PATHOLOGY_LINKAGE, snap, EvidenceStatus.NOT_VERIFIED,
                    f"{len(recs) - len(verified)} of {len(recs)} pathology record(s) have unverified linkage",
                    method=method, n_checked=len(recs), details=details)
