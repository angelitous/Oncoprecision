from __future__ import annotations

from collections import Counter, defaultdict

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import Check, EvidenceStatus, Severity, Split


def check_split_leakage(snap: DatasetSnapshot):
    method = "domain_validation.distribution.split_leakage@0.1"
    if not snap.images:
        return evidence(Check.SPLIT_LEAKAGE, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images", method=method)
    problems: list[tuple[str, str]] = []
    img_splits: dict[str, set[Split]] = defaultdict(set)
    for img in snap.images.values():
        if img.published_split is not Split.UNASSIGNED:
            img_splits[img.patient_id].add(img.published_split)
    for pid, splits in img_splits.items():
        if len(splits) > 1:
            problems.append((pid, "PATIENT_IN_SEVERAL_SPLITS"))
        a = snap.splits.get(pid)
        if a is not None and splits and splits != {a.split}:
            problems.append((pid, "IMAGE_SPLIT_DISAGREES_WITH_ASSIGNMENT"))
    for pid in snap.splits:
        if pid not in snap.patients:
            problems.append((pid, "ASSIGNMENT_WITHOUT_PATIENT"))
    # aliases of one participant must not straddle splits
    alias_owner = {}
    for p in snap.patients.values():
        for src in (p.source_record_id, *p.alternate_source_ids):
            prev = alias_owner.setdefault(src, p.canonical_id)
            if prev != p.canonical_id:
                a1, a2 = snap.splits.get(prev), snap.splits.get(p.canonical_id)
                if a1 and a2 and a1.split != a2.split:
                    problems.append((src, "ALIAS_ACROSS_SPLITS"))
    # identical files in different splits
    by_hash: dict[str, set[Split]] = defaultdict(set)
    for img in snap.images.values():
        if img.file_sha256:
            by_hash[img.file_sha256].add(snap.split_of_image(img))
    for h, sp in by_hash.items():
        if len(sp - {Split.UNASSIGNED}) > 1:
            problems.append((h[:12], "IDENTICAL_FILE_IN_SEVERAL_SPLITS"))
    for e in snap.issues:
        if e.check_id == Check.SPLIT_LEAKAGE and e.severity in (Severity.ERROR, Severity.CRITICAL):
            problems.append((e.locator or "-", e.code))
    origin = snap.split_origin().value
    counts = Counter(a.split.value for a in snap.splits.values())
    details = {"split_origin": origin, "has_splits": bool(snap.splits), "patients_per_split": dict(counts),
               "images_per_split": dict(Counter(snap.split_of_image(i).value for i in snap.images.values())),
               "unassigned_patients": len(set(snap.patients) - set(snap.splits)) if snap.splits else len(snap.patients),
               "problems": sample(problems)}
    if problems:
        return evidence(Check.SPLIT_LEAKAGE, snap, EvidenceStatus.FAILED, "split relationships are invalid",
                        method=method, n_checked=len(snap.patients), n_failed=len(problems), details=details)
    return evidence(Check.SPLIT_LEAKAGE, snap, EvidenceStatus.VERIFIED,
                    "no patient/alias/file overlaps across splits" if snap.splits else "no split declared; none to violate",
                    method=method, n_checked=len(snap.patients), details=details)
