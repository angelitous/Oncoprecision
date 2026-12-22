"""Restrictions are DATA that the execution system can ENFORCE, not advice.

A `Restriction` is attached to a CompatibilityDecision. Before any engine runs, the experiment
describes what it is about to do in an `ExecutionRequest`; `ExecutionGuard.enforce` raises if the
request violates any attached restriction or does not match the decision's exact release/task/config."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from oncoprecision_lab.foundation.enums import (
    Decision, Dimension, RestrictionCode, Split, SplitOrigin, Task)
from oncoprecision_lab.foundation.errors import RestrictionViolation
from oncoprecision_lab.foundation.hashing import sha256_json


@dataclass(frozen=True)
class Reason:
    code: str
    message: str
    dimension: Dimension
    check_id: Optional[str] = None


@dataclass(frozen=True)
class Restriction:
    code: RestrictionCode
    why: str = ""


@dataclass(frozen=True)
class Violation:
    code: str
    message: str


def config_hash(config: Optional[Mapping[str, Any]]) -> str:
    return sha256_json(dict(config or {}))


@dataclass(frozen=True, kw_only=True)
class ExecutionRequest:
    """What an experiment stage declares it will do. Every field is an explicit declaration."""
    dataset_id: str
    release: str
    task: Task
    config: Mapping[str, Any] = field(default_factory=dict)
    report_physical_units: bool = False
    datasets_mixed: tuple[str, ...] = ()
    atlas_dataset_ids: tuple[str, ...] = ()
    fit_splits: tuple[Split, ...] = ()
    tuning_splits: tuple[Split, ...] = ()       # hyper-parameters, normalization statistics, thresholds
    evaluate_splits: tuple[Split, ...] = ()
    split_unit: str = "patient"                 # patient | study | image
    split_origin: SplitOrigin = SplitOrigin.NONE
    unannotated_as_negative: bool = False
    claims: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    stratify_by: tuple[str, ...] = ()
    evaluation_protocol_hash: Optional[str] = None
    cohort_tag: Optional[str] = None
    dicom_conformance_audited: bool = False

    @property
    def config_hash(self) -> str:
        return config_hash(self.config)


def _no_physical_units(req, _r):
    return "physical units (mm) were requested" if req.report_physical_units else None


def _separate_domain(req, _r):
    other = (set(req.datasets_mixed) | set(req.atlas_dataset_ids)) - {req.dataset_id}
    return f"processing pools other datasets: {sorted(other)}" if other else None


def _negatives(req, _r):
    return "unannotated images were treated as negatives" if req.unannotated_as_negative else None


def _atlas_per_dataset(req, _r):
    other = set(req.atlas_dataset_ids) - {req.dataset_id}
    return f"atlas shared with {sorted(other)}" if other else None


def _atlas_train_only(req, _r):
    bad = set(req.fit_splits) - {Split.TRAIN}
    return f"atlas/fit uses non-TRAIN splits {sorted(s.value for s in bad)}" if bad else None


def _no_test_in_opt(req, _r):
    used = Split.TEST in set(req.fit_splits) | set(req.tuning_splits)
    return "TEST split used for fitting, tuning or normalization" if used else None


def _patient_splits(req, _r):
    return f"split unit is {req.split_unit!r}, patient required" if req.split_unit != "patient" else None


def _published_split(req, _r):
    return "published split not used" if req.split_origin is not SplitOrigin.PUBLISHED else None


def _test_sealed(req, _r):
    if req.evaluate_splits and not req.evaluation_protocol_hash:
        return "evaluation without a frozen protocol hash"
    return None


def _lbscr(req, _r):
    return "cohort is not tagged LBSCR_ONLY" if req.cohort_tag != "LBSCR_ONLY" else None


def _evaluation_only(req, _r):
    return "fitting or tuning requested on an evaluation-only source" if (req.fit_splits or req.tuning_splits) else None


def _exclude_unknown_anatomy(req, _r):
    return "images with unknown anatomy not excluded" if "unknown_anatomy" not in req.exclusions else None


def _stratify(req, _r):
    """Applies to requests that EVALUATE; a training request has nothing to stratify yet."""
    return "evaluation is not stratified by acquisition domain" if (req.evaluate_splits and not req.stratify_by) else None


def _no_pathology_claims(req, _r):
    bad = [c for c in req.claims if c.startswith(("pathology", "histolog"))]
    return f"claims not supported by this source: {bad}" if bad else None


def _breast_level(req, _r):
    return "lesion-level pathology claim without verified lesion linkage" if "lesion_level_pathology" in req.claims else None


def _dicom_audit(req, _r):
    return "DICOM conformance audit not performed" if not req.dicom_conformance_audited else None


_HANDLERS: dict[RestrictionCode, Callable[[ExecutionRequest, Restriction], Optional[str]]] = {
    RestrictionCode.NO_PHYSICAL_UNITS: _no_physical_units,
    RestrictionCode.SEPARATE_DOMAIN_PROCESSING: _separate_domain,
    RestrictionCode.NEGATIVE_FROM_EXPLICIT_ONLY: _negatives,
    RestrictionCode.ATLAS_PER_DATASET: _atlas_per_dataset,
    RestrictionCode.ATLAS_FIT_TRAIN_ONLY: _atlas_train_only,
    RestrictionCode.NO_TEST_IN_OPTIMIZATION: _no_test_in_opt,
    RestrictionCode.PATIENT_LEVEL_SPLITS_ONLY: _patient_splits,
    RestrictionCode.USE_PUBLISHED_SPLIT_ONLY: _published_split,
    RestrictionCode.TEST_SEALED: _test_sealed,
    RestrictionCode.LBSCR_ONLY: _lbscr,
    RestrictionCode.EVALUATION_ONLY: _evaluation_only,
    RestrictionCode.EXCLUDE_UNKNOWN_ANATOMY: _exclude_unknown_anatomy,
    RestrictionCode.DOMAIN_STRATIFICATION_REQUIRED: _stratify,
    RestrictionCode.NO_PATHOLOGY_CLAIMS: _no_pathology_claims,
    RestrictionCode.BREAST_LEVEL_CONCORDANCE_ONLY: _breast_level,
    RestrictionCode.DICOM_CONFORMANCE_AUDIT_REQUIRED: _dicom_audit,
}
assert set(_HANDLERS) == set(RestrictionCode), "every RestrictionCode must have an enforcement handler"


class ExecutionGuard:
    def __init__(self, decision) -> None:
        self.decision = decision

    def violations(self, req: ExecutionRequest) -> list[Violation]:
        d, out = self.decision, []
        if d.decision is Decision.BLOCK:
            out.append(Violation("DECISION_IS_BLOCK", f"{d.dataset_id}/{d.release} x {d.task} is blocked"))
        if (req.dataset_id, req.release, req.task) != (d.dataset_id, d.release, d.task):
            out.append(Violation("DECISION_MISMATCH", "request does not match the dataset/release/task that was authorized"))
        if req.config_hash != d.config_hash:
            out.append(Violation("CONFIG_MISMATCH", "processing configuration differs from the one evaluated"))
        for r in d.restrictions:
            msg = _HANDLERS[r.code](req, r)
            if msg:
                out.append(Violation(r.code.value, msg))
        return out

    def enforce(self, req: ExecutionRequest) -> None:
        v = self.violations(req)
        if v:
            raise RestrictionViolation(v)
