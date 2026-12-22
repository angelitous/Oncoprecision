"""One function per compatibility requirement. Rules FAIL CLOSED: a requirement is satisfied only by
VERIFIED evidence for the exact release; absence of evidence is never a pass."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.compatibility.restrictions import Reason, Restriction
from oncoprecision_lab.dataset_registry.manifests import (
    CAP_PATHOLOGY, DatasetSourceProfile)
from oncoprecision_lab.foundation.enums import (
    AnnotationKind, Availability, Check, DicomConformance, Dimension, EvidenceStatus, RestrictionCode,
    RuleOutcome, Task)

_OK = (Availability.AVAILABLE, Availability.PARTIAL)


@dataclass(frozen=True)
class RuleContext:
    profile: DatasetSourceProfile
    release: str
    task: Task
    evidence: Mapping[str, EvidenceRecord]
    config: Mapping[str, Any]


@dataclass(frozen=True)
class RuleResult:
    outcome: RuleOutcome
    reasons: tuple[Reason, ...] = ()
    restrictions: tuple[Restriction, ...] = ()


Rule = Callable[[RuleContext], RuleResult]


def _pass(*reasons: Reason) -> RuleResult:
    return RuleResult(RuleOutcome.PASS, tuple(reasons))


def _block(*reasons: Reason) -> RuleResult:
    return RuleResult(RuleOutcome.BLOCK, tuple(reasons))


def _restrict(restrictions, reasons) -> RuleResult:
    return RuleResult(RuleOutcome.RESTRICT, tuple(reasons), tuple(restrictions))


def _need(ctx: RuleContext, check: str, dim: Dimension):
    ev = ctx.evidence.get(check)
    if ev is None:
        return None, Reason("EVIDENCE_MISSING", f"{check}: no evidence supplied", dim, check)
    if ev.status is EvidenceStatus.FAILED:
        return ev, Reason("EVIDENCE_FAILED", f"{check}: {ev.message}", dim, check)
    if ev.status is not EvidenceStatus.VERIFIED:
        return ev, Reason("EVIDENCE_NOT_VERIFIED", f"{check}: {ev.status.value} - {ev.message}", dim, check)
    return ev, None


def rule_release(ctx: RuleContext) -> RuleResult:
    reasons = []
    if not ctx.release:
        reasons.append(Reason("RELEASE_NOT_PROVIDED", "no release specified", Dimension.RELEASE))
    elif ctx.release not in ctx.profile.reference_releases:
        reasons.append(Reason("RELEASE_NOT_REGISTERED",
                              f"release {ctx.release!r} is not a verified reference release of the profile "
                              f"({list(ctx.profile.reference_releases)})", Dimension.RELEASE))
    stale = sorted(e.check_id for e in ctx.evidence.values()
                   if e.release != ctx.release or e.dataset_id != ctx.profile.dataset_id)
    if stale:
        reasons.append(Reason("STALE_EVIDENCE", f"evidence belongs to another dataset/release: {stale}", Dimension.RELEASE))
    return _block(*reasons) if reasons else _pass()


def rule_integrity(ctx: RuleContext) -> RuleResult:
    reasons = [r for c in (Check.FILE_INTEGRITY, Check.METADATA_IMAGE_CORRESPONDENCE)
               for _, r in [_need(ctx, c, Dimension.INTEGRITY)] if r]
    return _block(*reasons) if reasons else _pass()


def rule_duplicates(ctx: RuleContext) -> RuleResult:
    _, r = _need(ctx, Check.DUPLICATES, Dimension.INTEGRITY)
    return _block(r) if r else _pass()


def rule_dicom(ctx: RuleContext) -> RuleResult:
    if ctx.profile.dicom_conformance is DicomConformance.CONFORMANT:
        return _pass()
    return _restrict([Restriction(RestrictionCode.DICOM_CONFORMANCE_AUDIT_REQUIRED,
                                  f"DICOM conformance is {ctx.profile.dicom_conformance.value}")],
                     [Reason("DICOM_NOT_CONFIRMED", "DICOM conformance not confirmed for this source", Dimension.DICOM)])


def rule_modality(ctx: RuleContext) -> RuleResult:
    ev, r = _need(ctx, Check.ACQUISITION_TYPE, Dimension.MODALITY)
    if r:
        return _block(r)
    t = ev.details.get("acquisition_type")
    if t == "FFDM_NATIVE":
        return _pass()
    if t in ("SCREEN_FILM_DIGITIZED", "MIXED"):
        return _restrict([Restriction(RestrictionCode.SEPARATE_DOMAIN_PROCESSING,
                                      "digitized film is not native FFDM: process in its own domain")],
                         [Reason("NOT_NATIVE_FFDM", f"acquisition type {t}", Dimension.MODALITY, Check.ACQUISITION_TYPE)])
    return _block(Reason("ACQUISITION_TYPE_UNKNOWN", "acquisition type cannot be established", Dimension.MODALITY,
                         Check.ACQUISITION_TYPE))


def rule_geometry_physical(ctx: RuleContext) -> RuleResult:
    ev = ctx.evidence.get(Check.PIXEL_SPACING)
    ok = ev is not None and ev.status is EvidenceStatus.VERIFIED and ev.details.get("known_fraction", 0) >= 1.0
    if ok:
        return _pass()
    return _restrict([Restriction(RestrictionCode.NO_PHYSICAL_UNITS, "pixel spacing not known for every image")],
                     [Reason("PIXEL_SPACING_INCOMPLETE", "unknown pixel spacing does not justify millimetres",
                             Dimension.GEOMETRY, Check.PIXEL_SPACING)])


def rule_anatomy(ctx: RuleContext) -> RuleResult:
    ev, r = _need(ctx, Check.LATERALITY_VIEW, Dimension.ANATOMY)
    if r:
        return _block(r)
    if ev.details.get("unknown_fraction", 0) > 0:
        return _restrict([Restriction(RestrictionCode.EXCLUDE_UNKNOWN_ANATOMY, "some images lack laterality/view")],
                         [Reason("ANATOMY_PARTIAL", f"{ev.details.get('n_unknown')} image(s) with unknown anatomy",
                                 Dimension.ANATOMY, Check.LATERALITY_VIEW)])
    return _pass()


def rule_identity(ctx: RuleContext) -> RuleResult:
    ev, r = _need(ctx, Check.PATIENT_IDENTITY, Dimension.IDENTITY)
    if r:
        return _block(r)
    unit = ev.details.get("grouping_unit")
    if unit == "patient":
        return _pass()
    if unit == "study":
        return _restrict([Restriction(RestrictionCode.USE_PUBLISHED_SPLIT_ONLY,
                                      "grouping unit is the exam; patient overlap across exams cannot be excluded")],
                         [Reason("STUDY_LEVEL_GROUPING", "no patient identifier: splits can only be study-level and published",
                                 Dimension.IDENTITY, Check.PATIENT_IDENTITY)])
    return _block(Reason("IDENTITY_UNRESOLVED", f"grouping unit {unit!r}", Dimension.IDENTITY, Check.PATIENT_IDENTITY))


def rule_split(ctx: RuleContext) -> RuleResult:
    ev, r = _need(ctx, Check.SPLIT_LEAKAGE, Dimension.DISTRIBUTION)
    if r:
        return _block(r)
    idev = ctx.evidence.get(Check.PATIENT_IDENTITY)
    unit = idev.details.get("grouping_unit") if idev else None
    if unit == "study":
        if not ev.details.get("has_splits"):
            return _block(Reason("NO_PUBLISHED_SPLIT", "study-level grouping needs a published split", Dimension.DISTRIBUTION,
                                 Check.SPLIT_LEAKAGE))
        return _pass()
    return _restrict([Restriction(RestrictionCode.PATIENT_LEVEL_SPLITS_ONLY, "splits must group by patient")],
                     [Reason("PATIENT_SPLIT_REQUIRED", "all views of a patient stay in one split", Dimension.DISTRIBUTION)])


def rule_label_scope(ctx: RuleContext) -> RuleResult:
    ev, r = _need(ctx, Check.LABEL_SCOPE, Dimension.LABELS)
    if r:
        return _block(r)
    if ev.details.get("unknown_scope_count", 0) > 0:
        return _block(Reason("LABEL_SCOPE_UNRESOLVED", "label scope (image/breast/...) is unknown: association is undefined",
                             Dimension.LABELS, Check.LABEL_SCOPE))
    return _pass()


def rule_annotations(capabilities: tuple[str, ...], kinds: tuple[AnnotationKind, ...]) -> Rule:
    def rule(ctx: RuleContext) -> RuleResult:
        declared = {c: ctx.profile.capability(c).availability.value for c in capabilities}
        if not any(ctx.profile.capability(c).availability in _OK for c in capabilities):
            return _block(Reason("ANNOTATION_CAPABILITY_UNAVAILABLE", f"declared availability: {declared}",
                                 Dimension.ANNOTATIONS))
        ev, r = _need(ctx, Check.ANNOTATION_COVERAGE, Dimension.ANNOTATIONS)
        if r:
            return _block(r)
        by_kind = ev.details.get("by_kind", {})
        if sum(by_kind.get(k.value, 0) for k in kinds) == 0:
            return _block(Reason("NO_ANNOTATIONS_OF_REQUIRED_KIND", f"needs {[k.value for k in kinds]}, found {by_kind}",
                                 Dimension.ANNOTATIONS, Check.ANNOTATION_COVERAGE))
        states = ev.details.get("states", {})
        if states.get("NOT_ANNOTATED", 0) + states.get("UNKNOWN", 0) > 0:
            return _restrict([Restriction(RestrictionCode.NEGATIVE_FROM_EXPLICIT_ONLY,
                                          "images without a box are not normal images")],
                             [Reason("UNANNOTATED_IMAGES_PRESENT", f"states={states}", Dimension.ANNOTATIONS,
                                     Check.ANNOTATION_COVERAGE)])
        return _pass()
    return rule


def rule_geometry_validity(ctx: RuleContext) -> RuleResult:
    _, r = _need(ctx, Check.GEOMETRY_VALIDITY, Dimension.GEOMETRY)
    return _block(r) if r else _pass()


def rule_pathology(ctx: RuleContext) -> RuleResult:
    cap = ctx.profile.capability(CAP_PATHOLOGY)
    if cap.availability not in _OK:
        return _block(Reason("PATHOLOGY_CAPABILITY_UNAVAILABLE", f"declared availability {cap.availability.value}",
                             Dimension.PATHOLOGY))
    ev, r = _need(ctx, Check.PATHOLOGY_LINKAGE, Dimension.PATHOLOGY)
    if r:
        return _block(r)
    if ev.details.get("verified_breast_level", 0) == 0:
        return _block(Reason("NO_VERIFIED_BREAST_LINKAGE", "no pathology record is linked to a breast",
                             Dimension.PATHOLOGY, Check.PATHOLOGY_LINKAGE))
    restr = [Restriction(RestrictionCode.LBSCR_ONLY, "pathology cohort stays isolated")]
    reasons = []
    if ev.details.get("verified_lesion_level", 0) == 0:
        restr.append(Restriction(RestrictionCode.BREAST_LEVEL_CONCORDANCE_ONLY, "no lesion/specimen-level link"))
        reasons.append(Reason("BREAST_LEVEL_ONLY", "linkage verified at breast level only", Dimension.PATHOLOGY,
                              Check.PATHOLOGY_LINKAGE))
    return _restrict(restr, reasons)


def rule_no_pathology_claims(ctx: RuleContext) -> RuleResult:
    cap = ctx.profile.capability(CAP_PATHOLOGY)
    ev = ctx.evidence.get(Check.PATHOLOGY_LINKAGE)
    supported = cap.availability in _OK and ev is not None and ev.status is EvidenceStatus.VERIFIED
    if supported:
        return _pass()
    return _restrict([Restriction(RestrictionCode.NO_PATHOLOGY_CLAIMS, "no verified histopathology linkage")],
                     [Reason("NO_VERIFIED_PATHOLOGY", "results must not be described as pathology-confirmed",
                             Dimension.PATHOLOGY)])


def rule_domain(critical: bool = False) -> Rule:
    def rule(ctx: RuleContext) -> RuleResult:
        ev, r = _need(ctx, Check.ACQUISITION_DOMAIN, Dimension.DOMAIN)
        if r:
            return _block(r) if critical else _restrict(
                [Restriction(RestrictionCode.DOMAIN_STRATIFICATION_REQUIRED, "report per acquisition domain")], [r])
        if critical and ev.details.get("unknown_fraction", 0) > 0:
            return _block(Reason("DOMAIN_INCOMPLETE", "acquisition domain unknown for some images", Dimension.DOMAIN,
                                 Check.ACQUISITION_DOMAIN))
        return _restrict([Restriction(RestrictionCode.DOMAIN_STRATIFICATION_REQUIRED, "report per acquisition domain")], [])
    return rule


def _fixed(code: RestrictionCode, why: str, dim: Dimension = Dimension.POLICY) -> Rule:
    def rule(ctx: RuleContext) -> RuleResult:
        return _restrict([Restriction(code, why)], [])
    return rule


rule_evaluation_only = _fixed(RestrictionCode.EVALUATION_ONLY, "source is too small/specific to fit models")
rule_sealed_test = _fixed(RestrictionCode.TEST_SEALED, "confirmatory evaluation only under a frozen protocol")
rule_no_test_in_optimization = _fixed(RestrictionCode.NO_TEST_IN_OPTIMIZATION, "test data never enters optimization")


def rule_atlas_isolation(ctx: RuleContext) -> RuleResult:
    return _restrict([Restriction(RestrictionCode.ATLAS_PER_DATASET, "one atlas per source domain"),
                      Restriction(RestrictionCode.ATLAS_FIT_TRAIN_ONLY, "atlas fitted on TRAIN images only")], [])
