from __future__ import annotations

from typing import Any, Mapping, Optional

from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.compatibility import capability_checks as cc
from oncoprecision_lab.compatibility.decision import CompatibilityDecision
from oncoprecision_lab.compatibility.restrictions import Reason, Restriction, config_hash
from oncoprecision_lab.dataset_registry.manifests import (
    CAP_BBOX, CAP_CONTOURS, CAP_MASKS, DatasetSourceProfile)
from oncoprecision_lab.dataset_registry.versioning import CONTRACT_VERSION
from oncoprecision_lab.foundation.enums import AnnotationKind, Decision, RuleOutcome, Task
from oncoprecision_lab.foundation.hashing import sha256_json

_BOX = cc.rule_annotations((CAP_BBOX,), (AnnotationKind.BBOX,))
_SEG = cc.rule_annotations((CAP_CONTOURS, CAP_MASKS), (AnnotationKind.CONTOUR, AnnotationKind.MASK))
_CHAR_BASE = [cc.rule_release, cc.rule_integrity, cc.rule_dicom, cc.rule_modality, cc.rule_anatomy]
_FIT_BASE = [cc.rule_identity, cc.rule_split, cc.rule_duplicates]

TASK_RULES: dict[Task, list[cc.Rule]] = {
    Task.DICOM_AIME: [cc.rule_release, cc.rule_integrity, cc.rule_dicom],
    Task.QC: [cc.rule_release, cc.rule_integrity, cc.rule_dicom],
    Task.ANATOMY: _CHAR_BASE,
    Task.BCQE: _CHAR_BASE + [cc.rule_geometry_physical],
    Task.FCM: _CHAR_BASE + _FIT_BASE + [cc.rule_atlas_isolation, cc.rule_no_test_in_optimization],
    Task.NVCE: _CHAR_BASE + [cc.rule_geometry_physical],
    Task.MLLE: _CHAR_BASE + [cc.rule_geometry_physical],
    Task.ASSOCIATION_EVAL: [cc.rule_release, cc.rule_integrity, cc.rule_modality] + _FIT_BASE
                           + [cc.rule_label_scope, cc.rule_no_pathology_claims],
    Task.DETECTION_TRAIN: _CHAR_BASE + _FIT_BASE + [_BOX, cc.rule_geometry_validity, cc.rule_domain(False),
                                                    cc.rule_no_pathology_claims, cc.rule_no_test_in_optimization],
    Task.DETECTION_EVAL: _CHAR_BASE + _FIT_BASE + [_BOX, cc.rule_geometry_validity, cc.rule_domain(False),
                                                   cc.rule_no_pathology_claims, cc.rule_sealed_test],
    Task.SEGMENTATION_VALIDATION: [cc.rule_release, cc.rule_integrity, cc.rule_modality, cc.rule_anatomy, _SEG,
                                   cc.rule_geometry_validity, cc.rule_evaluation_only, cc.rule_no_pathology_claims],
    Task.PATHOLOGY_CONCORDANCE: _CHAR_BASE + _FIT_BASE + [cc.rule_pathology, cc.rule_domain(True)],
}
assert set(TASK_RULES) == set(Task), "every Task needs a rule list"


class CompatibilityEngine:
    """Evaluates ONE (profile, release, task, config) against evidence. Never short-circuits: the
    decision lists every reason so a BLOCK is explainable."""

    def __init__(self, rules: Optional[Mapping[Task, list[cc.Rule]]] = None) -> None:
        self.rules = dict(rules or TASK_RULES)

    def evaluate(self, *, profile: DatasetSourceProfile, release: str, task: Task,
                 evidence: Mapping[str, EvidenceRecord], config: Optional[Mapping[str, Any]] = None) -> CompatibilityDecision:
        ctx = cc.RuleContext(profile, release, task, evidence, dict(config or {}))
        results = [rule(ctx) for rule in self.rules[task]]
        reasons: list[Reason] = [r for res in results for r in res.reasons]
        restrictions: dict[str, Restriction] = {}
        for res in results:
            for r in res.restrictions:
                restrictions.setdefault(r.code.value, r)
        if any(res.outcome is RuleOutcome.BLOCK for res in results):
            decision = Decision.BLOCK
        elif restrictions:
            decision = Decision.ALLOW_WITH_RESTRICTIONS
        else:
            decision = Decision.ALLOW
        if decision is Decision.BLOCK:
            restrictions = {}   # a blocked task carries no usable permission
        evidence_ids = tuple(sorted(e.evidence_id for e in evidence.values()))
        chash = config_hash(config)
        rlist = tuple(restrictions[k] for k in sorted(restrictions))
        body = {"dataset_id": profile.dataset_id, "release": release, "task": task, "config_hash": chash,
                "decision": decision, "reasons": reasons, "restrictions": rlist, "evidence_ids": evidence_ids}
        return CompatibilityDecision(dataset_id=profile.dataset_id, release=release, task=task, pathway=task.pathway,
                                     config_hash=chash, decision=decision, reasons=tuple(reasons),
                                     restrictions=rlist, evidence_ids=evidence_ids, decision_hash=sha256_json(body))


def build_matrix(profiles: Mapping[str, DatasetSourceProfile], reports: Mapping[str, Any],
                 releases: Mapping[str, str], config: Optional[Mapping[str, Any]] = None,
                 engine: Optional[CompatibilityEngine] = None) -> dict:
    """DATASET_COMPATIBILITY_MATRIX.json content (dataset x task). Decisions are per exact release."""
    engine = engine or CompatibilityEngine()
    out: dict[str, Any] = {"contract_version": CONTRACT_VERSION, "config_hash": config_hash(config), "datasets": {}}
    for ds, profile in sorted(profiles.items()):
        report = reports.get(ds)
        evidence = report.by_check() if report is not None else {}
        release = releases.get(ds, "")
        tasks = {}
        for task in Task:
            d = engine.evaluate(profile=profile, release=release, task=task, evidence=evidence, config=config)
            tasks[task.value] = {"pathway": d.pathway.value, "decision": d.decision.value,
                                 "restrictions": [r.code.value for r in d.restrictions],
                                 "reasons": sorted({r.code for r in d.reasons}), "decision_hash": d.decision_hash}
        out["datasets"][ds] = {"release": release, "tasks": tasks}
    return out
