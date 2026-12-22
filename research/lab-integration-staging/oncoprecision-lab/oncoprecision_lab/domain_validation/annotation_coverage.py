from __future__ import annotations

from collections import Counter

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import AssertionState, Check, EvidenceStatus


def check_annotation_coverage(snap: DatasetSnapshot):
    """Counts the five localization states per image. NOT_ANNOTATED and UNKNOWN are never negatives."""
    method = "domain_validation.annotation_coverage@0.1"
    if not snap.images:
        return evidence(Check.ANNOTATION_COVERAGE, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images", method=method)
    if not snap.annotations and all(i.localization_state is AssertionState.UNKNOWN for i in snap.images.values()):
        return evidence(Check.ANNOTATION_COVERAGE, snap, EvidenceStatus.NOT_APPLICABLE,
                        "no annotation source in this snapshot", method=method,
                        details={"states": dict(Counter(i.localization_state.value for i in snap.images.values()))})
    per_image = Counter(a.image_id for a in snap.annotations.values())
    inconsistent = []
    for cid, img in snap.images.items():
        has = per_image.get(cid, 0) > 0
        if img.localization_state is AssertionState.POSITIVE and not has:
            inconsistent.append((cid, "POSITIVE_WITHOUT_ANNOTATION"))
        elif img.localization_state is not AssertionState.POSITIVE and has:
            inconsistent.append((cid, "ANNOTATION_ON_NON_POSITIVE_IMAGE"))
    by_cat = Counter(c.value for a in snap.annotations.values() for c in a.finding_categories)
    details = {"states": dict(Counter(i.localization_state.value for i in snap.images.values())),
               "n_annotations": len(snap.annotations),
               "by_kind": dict(Counter(a.kind.value for a in snap.annotations.values())),
               "by_category": dict(by_cat), "inconsistent": sample(inconsistent),
               "unannotated_images_are_negatives": False}
    n = len(snap.images)
    if inconsistent:
        return evidence(Check.ANNOTATION_COVERAGE, snap, EvidenceStatus.FAILED,
                        "localization states contradict the annotation set", method=method, n_checked=n,
                        n_failed=len(inconsistent), details=details)
    return evidence(Check.ANNOTATION_COVERAGE, snap, EvidenceStatus.VERIFIED,
                    "localization states are consistent with the annotation set", method=method, n_checked=n, details=details)
