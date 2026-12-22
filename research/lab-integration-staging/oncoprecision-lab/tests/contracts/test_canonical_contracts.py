"""PHASE 2 contract tests: valid records, missing attributes, unknown labels, explicit negatives,
partial pathology, invalid geometry, patient linkage, duplicates, privacy."""
import dataclasses

import pytest

from oncoprecision_lab.canonical.acquisition import AcquisitionRecord
from oncoprecision_lab.canonical.annotation import AnnotationRecord, BoundingBox, Contour
from oncoprecision_lab.canonical.breast import BreastRecord
from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.canonical.image import ImageRecord, ScaleInfo
from oncoprecision_lab.canonical.labels import LabelAssertion
from oncoprecision_lab.canonical.pathology import PathologyLinkage, PathologyRecord
from oncoprecision_lab.canonical.patient import PatientRecord
from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.canonical.study import StudyRecord
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.provenance import Provenance

H = "a" * 64
PROV = Provenance(parser="t@1", origin_file="meta.csv", origin_locator="line 2")


def mk(cls, sid="1", ds="vindr_mammo", **kw):
    return cls(dataset_id=ds, source_record_id=sid, source_version="1.0.0", source_hash=H, provenance=PROV, **kw)


def chain(ds="vindr_mammo"):
    p = mk(PatientRecord, "p1", ds, identity_resolution=IdentityResolution.SOURCE_PATIENT_ID)
    s = mk(StudyRecord, "s1", ds, patient_id=p.canonical_id, grouping=StudyGrouping.SOURCE_DEFINED)
    b = mk(BreastRecord, "s1|LEFT", ds, patient_id=p.canonical_id, study_id=s.canonical_id, laterality=Laterality.LEFT)
    i = mk(ImageRecord, "i1", ds, patient_id=p.canonical_id, study_id=s.canonical_id, breast_id=b.canonical_id,
           laterality=Laterality.LEFT, view=ViewPosition.CC, rows=100, cols=80)
    return p, s, b, i


def test_valid_chain_and_namespaced_ids():
    p, s, b, i = chain()
    assert i.canonical_id == "vindr_mammo/image/i1"
    assert i.localization_state is AssertionState.UNKNOWN   # default is UNKNOWN, never negative


def test_same_source_id_in_two_datasets_never_merges():
    a, b = chain("vindr_mammo")[3], chain("cmmd")[3]
    assert a.source_record_id == b.source_record_id and a.canonical_id != b.canonical_id


def test_cross_dataset_reference_rejected():
    p, s, b, _ = chain("vindr_mammo")
    other = chain("cmmd")[0]
    with pytest.raises(ContractError, match="cross-dataset"):
        mk(StudyRecord, "sx", patient_id=other.canonical_id, grouping=StudyGrouping.SOURCE_DEFINED)


def test_snapshot_rejects_foreign_entity_and_duplicate_ids():
    snap = DatasetSnapshot("vindr_mammo", "1.0.0")
    p, *_ = chain("cmmd")
    with pytest.raises(ContractError, match="cannot enter snapshot"):
        snap.add(p)
    p2 = chain()[0]
    snap.add(p2)
    with pytest.raises(ContractError, match="DUPLICATE_CANONICAL_ID"):
        snap.add(p2)


@pytest.mark.parametrize("kw", [dict(source_hash="xyz"), dict(dataset_id="Bad-ID"), dict(source_record_id=" ")])
def test_invalid_base_fields(kw):
    args = dict(dataset_id="vindr_mammo", source_record_id="1", source_version="1", source_hash=H, provenance=PROV,
                identity_resolution=IdentityResolution.SOURCE_PATIENT_ID)
    args.update(kw)
    with pytest.raises(ContractError):
        PatientRecord(**args)


# ---- missing attributes -----------------------------------------------------------------------------
def test_missing_dimensions_and_scale_are_explicit_unknowns():
    i = chain()[3]
    i2 = mk(ImageRecord, "i2", patient_id=i.patient_id, study_id=i.study_id, breast_id=i.breast_id,
            laterality=Laterality.UNKNOWN, view=ViewPosition.UNKNOWN)
    assert i2.rows is None and not i2.scale.known


def test_scale_contract():
    with pytest.raises(ContractError):
        ScaleInfo(state=Availability.AVAILABLE)
    with pytest.raises(ContractError):
        ScaleInfo(state=Availability.UNKNOWN, row_mm=0.07, col_mm=0.07)
    assert ScaleInfo(state=Availability.AVAILABLE, row_mm=0.07, col_mm=0.07).known


@pytest.mark.parametrize("field", ["kvp", "exposure_mas", "compression_force_n"])
def test_nonpositive_acquisition_values_rejected(field):
    with pytest.raises(ContractError):
        mk(AcquisitionRecord, **{field: 0})


# ---- unknown labels / explicit negatives ----------------------------------------------------------------
def _label(**kw):
    p, s, b, i = chain()
    base = dict(concept=Concept.BIRADS, value="4", scope=LabelScope.BREAST, target_id=b.canonical_id,
                origin=LabelOrigin.RADIOLOGIST_ASSESSMENT, verification=VerificationLevel.EXPERT_CONSENSUS)
    base.update(kw)
    return mk(LabelAssertion, "l1", **base)


def test_unknown_label_value_must_stay_unknown():
    with pytest.raises(ContractError, match="controlled vocabulary"):
        _label(value="7")
    kept = _label(value="7", state=AssertionState.UNKNOWN)   # raw value preserved, never mapped
    assert kept.value == "7" and kept.state is AssertionState.UNKNOWN


def test_birads_is_not_histopathology():
    with pytest.raises(ContractError, match="radiologic"):
        _label(origin=LabelOrigin.HISTOPATHOLOGY)


def test_label_scope_must_match_target_kind():
    p, s, b, i = chain()
    with pytest.raises(ContractError):
        _label(scope=LabelScope.BREAST, target_id=i.canonical_id)
    with pytest.raises(ContractError):
        _label(scope=LabelScope.SPECIMEN)


def test_explicit_negative_is_distinct_from_not_annotated():
    assert AssertionState.EXPLICIT_NEGATIVE != AssertionState.NOT_ANNOTATED
    p, s, b, i = chain()
    kw = dict(patient_id=i.patient_id, study_id=i.study_id, breast_id=i.breast_id, laterality=Laterality.LEFT,
              view=ViewPosition.CC)
    ok = mk(ImageRecord, "n1", localization_state=AssertionState.EXPLICIT_NEGATIVE,
            localization_basis=LocalizationBasis.SOURCE_DECLARES_NO_FINDING, **kw)
    assert ok.localization_state is AssertionState.EXPLICIT_NEGATIVE
    with pytest.raises(ContractError):   # an unannotated image cannot claim to be a negative
        mk(ImageRecord, "n2", localization_state=AssertionState.EXPLICIT_NEGATIVE,
           localization_basis=LocalizationBasis.NO_ANNOTATION_SOURCE, **kw)
    with pytest.raises(ContractError):   # POSITIVE needs an annotation basis
        mk(ImageRecord, "n3", localization_state=AssertionState.POSITIVE,
           localization_basis=LocalizationBasis.NO_ANNOTATION_SOURCE, **kw)


def test_explicit_negative_label_is_allowed_for_a_category():
    lab = _label(concept=Concept.FINDING_CATEGORY, value="MASS", state=AssertionState.EXPLICIT_NEGATIVE,
                 scope=LabelScope.IMAGE, target_id=chain()[3].canonical_id)
    assert lab.state is AssertionState.EXPLICIT_NEGATIVE


# ---- annotations ---------------------------------------------------------------------------------------
def test_annotation_kind_geometry_and_birads():
    i = chain()[3]
    with pytest.raises(ContractError):
        mk(AnnotationRecord, "a1", image_id=i.canonical_id, kind=AnnotationKind.BBOX, geometry=Contour(points=((0, 0), (1, 1), (2, 0))))
    with pytest.raises(ContractError):
        mk(AnnotationRecord, "a2", image_id=i.canonical_id, kind=AnnotationKind.BBOX, geometry=BoundingBox(0, 0, 1, 1), finding_birads="9")
    with pytest.raises(ContractError):
        BoundingBox(0, 0, float("nan"), 1)


# ---- pathology ---------------------------------------------------------------------------------------
def _path(**kw):
    p, s, b, i = chain()
    base = dict(patient_id=p.canonical_id, scope=LabelScope.BREAST, diagnosis=DiagnosisCategory.MALIGNANT,
                laterality=Laterality.LEFT)
    base.update(kw)
    return mk(PathologyRecord, "pa1", **base), b


def test_partial_pathology_cannot_claim_verified_linkage():
    rec, b = _path()
    assert not rec.breast_level_usable and not rec.lesion_level_usable
    verified = PathologyLinkage(status=LinkageStatus.VERIFIED, breast_id=b.canonical_id,
                                temporal=TemporalRelation.BIOPSY_AFTER_IMAGING)
    with pytest.raises(ContractError, match="temporal"):
        _path(linkage=dataclasses.replace(verified, temporal=TemporalRelation.UNKNOWN))
    with pytest.raises(ContractError, match="laterality"):
        _path(linkage=verified, laterality=Laterality.UNKNOWN)
    with pytest.raises(ContractError, match="patient-level"):
        _path(linkage=verified, scope=LabelScope.PATIENT)


def test_patient_level_pathology_is_not_lesion_level():
    rec, b = _path(linkage=PathologyLinkage(status=LinkageStatus.VERIFIED, breast_id=chain()[2].canonical_id,
                                            temporal=TemporalRelation.BIOPSY_AFTER_IMAGING))
    assert rec.breast_level_usable and not rec.lesion_level_usable   # breast scope != lesion
    with pytest.raises(ContractError, match="lesion_id"):
        _path(scope=LabelScope.LESION, linkage=PathologyLinkage(
            status=LinkageStatus.VERIFIED, breast_id=b.canonical_id, temporal=TemporalRelation.BIOPSY_AFTER_IMAGING))


# ---- evidence / privacy --------------------------------------------------------------------------------
def test_verified_evidence_cannot_report_failures():
    with pytest.raises(ContractError):
        EvidenceRecord(check_id="X", dataset_id="d", release="1", status=EvidenceStatus.VERIFIED,
                       severity=Severity.INFO, method="m", message="", n_checked=3, n_failed=1)


@pytest.mark.parametrize("path", ["/home/user/img.dcm", "C:\\data\\img.dcm", "../outside.dcm", "a/../../b.dcm"])
def test_absolute_or_traversing_paths_are_rejected(path):
    with pytest.raises(ContractError):
        Provenance(parser="t", origin_file=path)
    i = chain()[3]
    with pytest.raises(ContractError):
        dataclasses.replace(i, original_file=path)
