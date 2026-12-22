from __future__ import annotations

from collections import Counter, defaultdict

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import AssertionState, Check, EvidenceStatus, LabelScope, LabelOrigin


def check_label_scope(snap: DatasetSnapshot):
    method = "domain_validation.labels@0.1"
    if not snap.labels:
        return evidence(Check.LABEL_SCOPE, snap, EvidenceStatus.NOT_APPLICABLE, "no labels", method=method)
    stores = (snap.images, snap.breasts, snap.studies, snap.patients, snap.annotations)
    problems = []
    values: dict[tuple[str, str], set[str]] = defaultdict(set)
    for lab in snap.labels.values():
        if not any(lab.target_id in s for s in stores):
            problems.append((lab.canonical_id, "TARGET_NOT_FOUND"))
        if lab.origin is LabelOrigin.HISTOPATHOLOGY:
            problems.append((lab.canonical_id, "RADIOLOGIC_CONCEPT_FROM_HISTOPATHOLOGY"))
        if lab.state is AssertionState.POSITIVE:
            values[(lab.target_id, lab.concept.value)].add(lab.value)
    conflicts = [(k[0], f"CONFLICT:{k[1]}:{sorted(v)}") for k, v in values.items() if len(v) > 1]
    problems += conflicts
    unknown_scope = sum(l.scope is LabelScope.UNKNOWN for l in snap.labels.values())
    details = {"by_concept": dict(Counter(l.concept.value for l in snap.labels.values())),
               "by_scope": dict(Counter(l.scope.value for l in snap.labels.values())),
               "unknown_scope_count": unknown_scope,
               "unmapped_values": sum(l.state is AssertionState.UNKNOWN for l in snap.labels.values()),
               "problems": sample(problems)}
    if problems:
        return evidence(Check.LABEL_SCOPE, snap, EvidenceStatus.FAILED, "label semantics are inconsistent",
                        method=method, n_checked=len(snap.labels), n_failed=len(problems), details=details)
    return evidence(Check.LABEL_SCOPE, snap, EvidenceStatus.VERIFIED,
                    f"labels consistent; {unknown_scope} label(s) have unresolved scope", method=method,
                    n_checked=len(snap.labels), details=details)
