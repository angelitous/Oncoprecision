from __future__ import annotations

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import (
    Check, EvidenceStatus, IdentityResolution, Laterality, Severity, StudyGrouping, ViewPosition)


def check_patient_identity(snap: DatasetSnapshot):
    method = "domain_validation.identity.chain@0.1"
    if not snap.images:
        return evidence(Check.PATIENT_IDENTITY, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images", method=method)
    problems = []
    for img in snap.images.values():
        study, breast, patient = snap.studies.get(img.study_id), snap.breasts.get(img.breast_id), snap.patients.get(img.patient_id)
        if study is None or breast is None or patient is None:
            problems.append((img.canonical_id, "BROKEN_CHAIN"))
        elif not (study.patient_id == breast.patient_id == img.patient_id) or breast.study_id != img.study_id:
            problems.append((img.canonical_id, "INCONSISTENT_CHAIN"))
    for e in snap.issues:
        if e.check_id == Check.PATIENT_IDENTITY and e.severity in (Severity.ERROR, Severity.CRITICAL):
            problems.append((e.locator or "-", e.code))
    resolutions = {p.identity_resolution for p in snap.patients.values()}
    if IdentityResolution.UNRESOLVED in resolutions:
        problems.append(("patients", "UNRESOLVED_IDENTITY"))
    unit = ("patient" if resolutions == {IdentityResolution.SOURCE_PATIENT_ID} else
            "study" if resolutions == {IdentityResolution.SURROGATE_PER_STUDY} else "mixed")
    details = {"grouping_unit": unit, "n_patients": len(snap.patients), "n_studies": len(snap.studies),
               "n_images": len(snap.images),
               "surrogate_studies": sum(s.grouping is StudyGrouping.SURROGATE_PER_PATIENT for s in snap.studies.values()),
               "cross_unit_overlap_excludable": unit == "patient", "examples": sample(problems)}
    if problems:
        return evidence(Check.PATIENT_IDENTITY, snap, EvidenceStatus.FAILED, "identity chain is broken or inconsistent",
                        method=method, n_checked=len(snap.images), n_failed=len(problems), details=details)
    return evidence(Check.PATIENT_IDENTITY, snap, EvidenceStatus.VERIFIED,
                    f"every image resolves to breast, study and {unit}-level grouping unit", method=method,
                    n_checked=len(snap.images), details=details)


def check_laterality_view(snap: DatasetSnapshot):
    method = "domain_validation.identity.laterality_view@0.1"
    if not snap.images:
        return evidence(Check.LATERALITY_VIEW, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images", method=method)
    contradictions, unknown = [], 0
    for img in snap.images.values():
        breast = snap.breasts.get(img.breast_id)
        if breast is not None and Laterality.UNKNOWN not in (breast.laterality, img.laterality) \
                and breast.laterality != img.laterality:
            contradictions.append(img.canonical_id)
        if img.laterality is Laterality.UNKNOWN or img.view in (ViewPosition.UNKNOWN, ViewPosition.OTHER):
            unknown += 1
    n = len(snap.images)
    details = {"unknown_fraction": unknown / n, "n_unknown": unknown, "contradictions": sample(contradictions)}
    if contradictions:
        return evidence(Check.LATERALITY_VIEW, snap, EvidenceStatus.FAILED, "breast and image laterality disagree",
                        method=method, n_checked=n, n_failed=len(contradictions), details=details)
    return evidence(Check.LATERALITY_VIEW, snap, EvidenceStatus.VERIFIED,
                    f"laterality/view consistent; {unknown} image(s) have unknown anatomy", method=method,
                    n_checked=n, details=details)
