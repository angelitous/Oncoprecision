"""PHASE 3: each adapter is tested independently; a successful file read is not enough."""
import pytest

from oncoprecision_lab.dataset_adapters import ADAPTERS, create_adapter
from oncoprecision_lab.dataset_adapters.base import AdapterConfig
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.foundation.errors import SourceIntegrityError, SourceSchemaError
from oncoprecision_lab.ingestion.pathology_ingestion import restrict_to_verified
from tests import helpers as h
from tests.helpers import write_csv


def cfg(root, release="r1", **kw):
    return AdapterConfig(root=root, release=release, **kw)


# ------------------------------------------------------------------ Mammo-MX
def test_mx_snapshot_structure_and_honest_unknowns(mx):
    _, _, snap, _ = mx
    assert snap.summary()["images"] == 12 and snap.summary()["patients"] == 3
    assert all(p.identity_resolution is IdentityResolution.SOURCE_PATIENT_ID for p in snap.patients.values())
    assert all(s.grouping is StudyGrouping.SURROGATE_PER_PATIENT for s in snap.studies.values())   # no study column
    assert {l.scope for l in snap.labels.values()} == {LabelScope.UNKNOWN}                         # scope not assumed
    assert snap.reader_status["read_annotations"][0] == "UNKNOWN"
    assert snap.reader_status["read_pathology"][0] == "UNAVAILABLE"
    assert snap.annotations == {} and snap.pathology == {}
    img = next(iter(snap.images.values()))
    assert img.localization_state is AssertionState.UNKNOWN and img.scale.known and img.original_file.startswith("images/")


def test_mx_label_scope_comes_only_from_options(mx_root):
    snap = create_adapter("mammo_mx", cfg(mx_root, metadata_csv="metadata.csv",
                                          options={"birads_scope": "BREAST", "density_scope": "BREAST"})).build_snapshot()
    assert {l.scope for l in snap.labels.values()} == {LabelScope.BREAST}
    assert len(snap.labels) == 3 * 2 * 2   # (birads + density) per breast, merged across the two views


def test_mx_inspect_columns_and_missing_required(mx_root, tmp_path):
    a = create_adapter("mammo_mx", cfg(mx_root, metadata_csv="metadata.csv"))
    info = a.inspect_columns()
    assert info["missing_required"] == [] and "kvp" in info["unresolved"]
    write_csv(tmp_path / "bad.csv", ["foo", "image_id"], [["x", "i"]])
    with pytest.raises(SourceSchemaError, match="patient_id"):
        create_adapter("mammo_mx", cfg(tmp_path, metadata_csv="bad.csv")).build_snapshot()


def test_mx_column_override(tmp_path):
    write_csv(tmp_path / "m.csv", ["paciente_x", "img"], [["p1", "i1"]])
    snap = create_adapter("mammo_mx", cfg(tmp_path, metadata_csv="m.csv",
                                          column_overrides={"patient_id": "paciente_x", "image_id": "img"})).build_snapshot()
    assert "mammo_mx/image/i1" in snap.images
    with pytest.raises(SourceSchemaError, match="not in the file header"):
        create_adapter("mammo_mx", cfg(tmp_path, metadata_csv="m.csv", column_overrides={"patient_id": "nope"})).build_snapshot()


def test_mx_missing_metadata_file():
    a = create_adapter("mammo_mx", cfg(h.Path("/nonexistent-dir"), metadata_csv="m.csv"))
    assert a.discover().status is ResultStatus.UNAVAILABLE
    with pytest.raises(SourceIntegrityError):
        a.build_snapshot()


def test_mx_source_defects_become_issues_not_silent_fixes(tmp_path):
    header = ["patient_id", "image_id", "laterality", "view", "birads", "pixel_spacing_row", "pixel_spacing_col", "file_path"]
    write_csv(tmp_path / "m.csv", header, [
        ["p1", "i1", "L", "CC", "7", 0.07, 0.07, "images/i1.dcm"],
        ["p1", "i1", "L", "CC", "2", 0.07, 0.07, "images/i1.dcm"],           # duplicate image
        ["p1", "i2", "R", "CC", "2", -1, -1, "/etc/secret/i2.dcm"],           # bad spacing + absolute path
        ["", "i3", "R", "MLO", "2", 0.07, 0.07, "images/i3.dcm"]])           # missing patient
    snap = create_adapter("mammo_mx", cfg(tmp_path, metadata_csv="m.csv")).build_snapshot()
    codes = {i.code for i in snap.issues}
    assert {"DUPLICATE_SOURCE_RECORD", "NONPOSITIVE_PIXEL_SPACING", "ABSOLUTE_PATH_IN_SOURCE", "MISSING_PATIENT_ID",
            "UNMAPPED_LABEL_VALUE"} <= codes
    assert len(snap.images) == 2
    assert not snap.images["mammo_mx/image/i2"].scale.known and snap.images["mammo_mx/image/i2"].original_file is None
    unknown = [l for l in snap.labels.values() if l.state is AssertionState.UNKNOWN]
    assert [l.value for l in unknown] == ["7"]            # raw value preserved, not mapped


# ------------------------------------------------------------------ VinDr-Mammo
def test_vindr_localization_semantics(vindr):
    _, _, snap, _ = vindr
    st = {c.split("/")[-1]: i.localization_state for c, i in snap.images.items()}
    assert st["s1-LCC"] is AssertionState.POSITIVE
    assert st["s1-LMLO"] is AssertionState.UNKNOWN            # BI-RADS 4 breast, no box on this view
    assert st["s1-RCC"] is AssertionState.EXPLICIT_NEGATIVE   # BI-RADS 1
    assert st["s2-LCC"] is AssertionState.NOT_ANNOTATED       # BI-RADS 2: benign findings NOT boxed
    assert snap.images["vindr_mammo/image/s2-LCC"].localization_basis is LocalizationBasis.SOURCE_DECLARES_UNBOXED_FINDINGS
    assert "EXPECTED_ANNOTATION_ABSENT" in {i.code for i in snap.issues}


def test_vindr_boxes_categories_and_orphans(vindr_root):
    h.make_vindr(vindr_root, extra_finding_rows=[["s9", "x", "ghost", "L", "CC", 1, 1, "BI-RADS 4", "", "['Mass']", "BI-RADS 4", 1, 1, 5, 5, "test"]])
    snap = create_adapter("vindr_mammo", cfg(vindr_root, "1.0.0")).build_snapshot()
    assert len(snap.annotations) == 1
    ann = next(iter(snap.annotations.values()))
    assert ann.kind is AnnotationKind.BBOX and ann.finding_categories == (FindingCategory.MASS,) and ann.finding_birads == "4"
    assert "ORPHAN_ANNOTATION" in {i.code for i in snap.issues}


def test_vindr_identity_is_exam_level_and_split_is_published(vindr):
    _, _, snap, _ = vindr
    assert {p.identity_resolution for p in snap.patients.values()} == {IdentityResolution.SURROGATE_PER_STUDY}
    assert snap.split_origin() is SplitOrigin.PUBLISHED
    assert {a.split for a in snap.splits.values()} == {Split.TRAIN, Split.TEST}
    assert {l.scope for l in snap.labels.values()} == {LabelScope.BREAST}
    assert {l.verification for l in snap.labels.values()} == {VerificationLevel.EXPERT_CONSENSUS}


def test_vindr_has_no_patient_column_guessing(tmp_path):
    h.make_vindr(tmp_path)
    csv_path = tmp_path / "breast-level_annotations.csv"
    csv_path.write_text(csv_path.read_text().replace("study_id", "patient_id", 1))   # header: patient_id,... no study_id
    with pytest.raises(SourceSchemaError):
        create_adapter("vindr_mammo", cfg(tmp_path, "1.0.0")).build_snapshot()


def test_vindr_missing_findings_file_is_reported(vindr_root):
    (vindr_root / "finding_annotations.csv").unlink()
    snap = create_adapter("vindr_mammo", cfg(vindr_root, "1.0.0")).build_snapshot()
    assert snap.annotations == {} and "FINDINGS_FILE_MISSING" in {i.code for i in snap.issues}


def test_vindr_pathology_unavailable(vindr):
    assert vindr[2].reader_status["read_pathology"][0] == "UNAVAILABLE" and vindr[2].pathology == {}


# ------------------------------------------------------------------ CMMD (pathology linkage)
def test_cmmd_pathology_starts_unverified_and_never_lesion_level(tmp_path):
    h.make_cmmd(tmp_path)
    snap = create_adapter("cmmd", cfg(tmp_path, metadata_csv="images.csv", options={"clinical_csv": "clinical.csv"})).build_snapshot()
    recs = list(snap.pathology.values())
    assert len(recs) == 2 and {r.linkage.status for r in recs} == {LinkageStatus.UNVERIFIED}
    assert not any(r.breast_level_usable or r.lesion_level_usable for r in recs)
    assert {r.diagnosis for r in recs} == {DiagnosisCategory.MALIGNANT, DiagnosisCategory.BENIGN}
    assert next(r for r in recs if r.diagnosis is DiagnosisCategory.MALIGNANT).molecular_subtype is MolecularSubtype.LUMINAL_A
    assert all(r.linkage.breast_id is not None for r in recs)   # candidate breast resolved, still unverified


def test_cmmd_audit_verifies_only_audited_records(tmp_path):
    h.make_cmmd(tmp_path, audit="partial")
    opts = {"clinical_csv": "clinical.csv", "linkage_audit_csv": "audit.csv"}
    snap = create_adapter("cmmd", cfg(tmp_path, metadata_csv="images.csv", options=opts)).build_snapshot()
    by_patient = {r.patient_id.split("/")[-1]: r for r in snap.pathology.values()}
    assert by_patient["C1"].linkage.status is LinkageStatus.VERIFIED and by_patient["C1"].scope is LabelScope.SPECIMEN
    assert by_patient["C1"].lesion_level_usable and by_patient["C2"].linkage.status is LinkageStatus.UNVERIFIED
    removed = restrict_to_verified(snap)
    assert len(removed) == 1 and len(snap.pathology) == 1     # exclusion is explicit and reported


def test_cmmd_without_clinical_file_is_unavailable(tmp_path):
    h.make_cmmd(tmp_path)
    snap = create_adapter("cmmd", cfg(tmp_path, metadata_csv="images.csv")).build_snapshot()
    assert snap.reader_status["read_pathology"][0] == "UNAVAILABLE"


# ------------------------------------------------------------------ CBIS-DDSM, INbreast
def test_cbis_repeated_image_rows_are_not_duplicates(tmp_path):
    h.make_cbis(tmp_path)
    snap = create_adapter("cbis_ddsm", cfg(tmp_path, metadata_csv="calc_case_description_test_set.csv")).build_snapshot()
    assert len(snap.images) == 1 and len(snap.annotations) == 2 and len(snap.pathology) == 2
    assert not any(i.code == "DUPLICATE_SOURCE_RECORD" for i in snap.issues)
    assert next(iter(snap.acquisitions.values())).acquisition_type is AcquisitionType.SCREEN_FILM_DIGITIZED
    assert all(a.kind is AnnotationKind.MASK for a in snap.annotations.values())
    assert all(r.scope is LabelScope.LESION and r.linkage.status is LinkageStatus.UNVERIFIED for r in snap.pathology.values())
    assert next(iter(snap.images.values())).localization_state is AssertionState.POSITIVE
    assert [l.state for l in snap.labels.values()] == [AssertionState.UNKNOWN]      # numeric density is not mapped


def test_inbreast_contours_and_points(tmp_path):
    h.make_inbreast(tmp_path)
    snap = create_adapter("inbreast", cfg(tmp_path, metadata_csv="INbreast.csv")).build_snapshot()
    kinds = sorted(a.kind.value for a in snap.annotations.values())
    assert kinds == ["CONTOUR", "POINT"]
    states = {c.split("/")[-1]: i.localization_state for c, i in snap.images.items()}
    assert states == {"20586908": AssertionState.POSITIVE, "20586934": AssertionState.UNKNOWN}   # no XML != negative


def test_inbreast_malformed_xml_is_reported(tmp_path):
    h.make_inbreast(tmp_path)
    (tmp_path / "AnnotationsXML" / "20586908.xml").write_text("<not-a-plist")
    snap = create_adapter("inbreast", cfg(tmp_path, metadata_csv="INbreast.csv")).build_snapshot()
    assert "XML_PARSE_ERROR" in {i.code for i in snap.issues} and snap.annotations == {}


def test_adapter_registry_complete():
    assert set(ADAPTERS) == {"mammo_mx", "vindr_mammo", "inbreast", "cbis_ddsm", "cmmd"}
    with pytest.raises(KeyError):
        create_adapter("nope", cfg(h.Path(".")))
