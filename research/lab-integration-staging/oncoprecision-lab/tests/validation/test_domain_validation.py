"""PHASE 4: every check returns structured evidence; unknown stays unknown; failures are detected."""
import dataclasses

import pytest

from oncoprecision_lab.canonical.annotation import AnnotationRecord, BoundingBox
from oncoprecision_lab.canonical.image import ImageRecord
from oncoprecision_lab.canonical.labels import LabelAssertion
from oncoprecision_lab.dataset_adapters import create_adapter
from oncoprecision_lab.dataset_adapters.base import AdapterConfig
from oncoprecision_lab.dataset_registry.inventory import build_file_manifest
from oncoprecision_lab.domain_validation import DomainValidator
from oncoprecision_lab.domain_validation.acquisition import check_acquisition_type, check_pixel_spacing
from oncoprecision_lab.domain_validation.distribution import check_split_leakage
from oncoprecision_lab.domain_validation.duplicates import check_duplicates, dhash, hamming
from oncoprecision_lab.domain_validation.geometry import check_geometry
from oncoprecision_lab.domain_validation.identity import check_patient_identity
from oncoprecision_lab.domain_validation.integrity import check_file_integrity
from oncoprecision_lab.domain_validation.pathology import check_pathology_linkage
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.ingestion.metadata_ingestion import ingest
from tests import helpers as h


def status(report, check):
    return report.by_check()[check].status


def test_clean_mx_snapshot_evidence(mx):
    _, _, snap, rep = mx
    s = rep.summary()
    for c in (Check.FILE_INTEGRITY, Check.METADATA_IMAGE_CORRESPONDENCE, Check.PATIENT_IDENTITY, Check.LATERALITY_VIEW,
              Check.ACQUISITION_TYPE, Check.PIXEL_SPACING, Check.ACQUISITION_DOMAIN, Check.LABEL_SCOPE,
              Check.DUPLICATES, Check.SPLIT_LEAKAGE):
        assert s[c] == "VERIFIED", (c, rep.by_check()[c].message)
    assert s[Check.GEOMETRY_VALIDITY] == s[Check.ANNOTATION_COVERAGE] == s[Check.PATHOLOGY_LINKAGE] == "NOT_APPLICABLE"
    ev = rep.by_check()
    assert ev[Check.PATIENT_IDENTITY].details["grouping_unit"] == "patient"
    assert ev[Check.PIXEL_SPACING].details["known_fraction"] == 1.0
    assert ev[Check.SPLIT_LEAKAGE].details["has_splits"] is False
    assert ev[Check.LABEL_SCOPE].details["unknown_scope_count"] > 0          # scope unresolved is reported
    assert all(e.release == "zenodo-17740027" and e.evidence_id for e in rep.evidence)


def test_vindr_evidence(vindr):
    _, _, snap, rep = vindr
    ev = rep.by_check()
    assert ev[Check.PATIENT_IDENTITY].details["grouping_unit"] == "study"
    assert rep.summary()[Check.ANNOTATION_COVERAGE] == "VERIFIED"
    assert ev[Check.ANNOTATION_COVERAGE].details["states"] == {
        "POSITIVE": 1, "UNKNOWN": 1, "EXPLICIT_NEGATIVE": 6, "NOT_ANNOTATED": 2}
    assert ev[Check.ANNOTATION_COVERAGE].details["unannotated_images_are_negatives"] is False
    assert ev[Check.SPLIT_LEAKAGE].details["split_origin"] == "PUBLISHED"
    assert rep.summary()[Check.GEOMETRY_VALIDITY] == "VERIFIED"
    assert ev[Check.ACQUISITION_DOMAIN].details["unknown_fraction"] == 1.0   # vendor not in metadata: stays unknown


# ---- failed source integrity -------------------------------------------------------------------------
def test_integrity_without_manifest_is_not_verified(mx_root):
    a = create_adapter("mammo_mx", AdapterConfig(root=mx_root, release="r", metadata_csv="metadata.csv"))
    snap = ingest(a)
    assert check_file_integrity(snap, None, mx_root).status is EvidenceStatus.NOT_VERIFIED
    m = build_file_manifest(mx_root, "mammo_mx", "r")
    assert check_file_integrity(snap, m, None).status is EvidenceStatus.NOT_VERIFIED     # not re-hashed != verified


def test_tampered_file_after_freeze(mx_root):
    profile, manifest, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    (mx_root / "images" / "MX0LCC.dcm").write_bytes(b"corrupted")
    (mx_root / "images" / "MX0RCC.dcm").unlink()
    rep = DomainValidator(profile).run(snap, manifest, mx_root)
    ev = rep.by_check()[Check.FILE_INTEGRITY]
    assert ev.status is EvidenceStatus.FAILED and ev.n_failed == 2
    assert {c for c, _ in ev.details["examples"]} == {"HASH_MISMATCH", "SIZE_MISMATCH", "MISSING_FILE"} & {c for c, _ in ev.details["examples"]}


def test_manifest_of_another_release_fails(mx_root):
    profile, manifest, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    other = build_file_manifest(mx_root, "mammo_mx", "different-release")
    assert check_file_integrity(snap, other, mx_root).status is EvidenceStatus.FAILED


def test_image_missing_from_manifest_breaks_correspondence(mx_root):
    profile, manifest, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    smaller = dataclasses.replace(manifest, files=tuple(f for f in manifest.files if "MX0LCC" not in f.path))
    rep = DomainValidator(profile).run(snap, smaller, mx_root)
    assert status(rep, Check.METADATA_IMAGE_CORRESPONDENCE) is EvidenceStatus.FAILED


# ---- incorrect patient linkage ------------------------------------------------------------------------
def test_wrong_patient_on_an_image_breaks_the_chain(mx):
    profile, manifest, snap, _ = mx
    victim = next(iter(snap.images.values()))
    other_patient = next(p for p in snap.patients if p != victim.patient_id)
    snap.replace(dataclasses.replace(victim, patient_id=other_patient))
    ev = check_patient_identity(snap)
    assert ev.status is EvidenceStatus.FAILED and ev.details["examples"][0][1] == "INCONSISTENT_CHAIN"


def test_study_shared_by_two_patients_is_reported(tmp_path):
    h.write_csv(tmp_path / "m.csv", ["patient_id", "study_id", "image_id", "laterality", "view"],
                [["p1", "st", "i1", "L", "CC"], ["p2", "st", "i2", "R", "CC"]])
    snap = create_adapter("mammo_mx", AdapterConfig(root=tmp_path, release="r", metadata_csv="m.csv")).build_snapshot()
    assert check_patient_identity(snap).status is EvidenceStatus.FAILED


def test_laterality_contradiction_detected(mx):
    _, _, snap, _ = mx
    victim = next(iter(snap.images.values()))
    flipped = Laterality.RIGHT if victim.laterality is Laterality.LEFT else Laterality.LEFT
    snap.replace(dataclasses.replace(victim, laterality=flipped))
    rep = DomainValidator().run(snap)
    assert status(rep, Check.LATERALITY_VIEW) is EvidenceStatus.FAILED


# ---- duplicate images --------------------------------------------------------------------------------
def test_duplicate_content_detected_exact_and_cross_dataset(mx_root, tmp_path):
    h.fake_file(mx_root / "images" / "MX0RMLO.dcm", "mx-pixels-MX0LCC")     # identical bytes, different image id
    profile, manifest, snap, rep = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    ev = rep.by_check()[Check.DUPLICATES]
    assert ev.status is EvidenceStatus.FAILED and len(ev.details["exact_groups"]) == 1
    # across datasets: a CMMD image with the same bytes as a Mammo-MX image
    cm_root = tmp_path / "cm"
    h.make_cmmd(cm_root)
    h.fake_file(cm_root / "images" / "C1LCC.dcm", "mx-pixels-MX1LCC")
    _, _, mx_snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    _, _, cm_snap, _ = h.build("cmmd", cm_root, "r", metadata_csv="images.csv")
    cross = check_duplicates(cm_snap, others=(mx_snap,))
    assert cross.status is EvidenceStatus.FAILED and cross.details["cross_dataset_groups"] == 1


def test_duplicates_not_verified_without_hashes(mx_root):
    snap = ingest(create_adapter("mammo_mx", AdapterConfig(root=mx_root, release="r", metadata_csv="metadata.csv")))
    assert check_duplicates(snap).status is EvidenceStatus.NOT_VERIFIED


def test_perceptual_hash_flags_near_duplicates(mx):
    _, _, snap, _ = mx
    import random
    rng = random.Random(1)
    grid = [[rng.randint(0, 200) for _ in range(20)] for _ in range(20)]
    noisy = [[v + (1 if (r + c) % 11 == 0 else 0) for c, v in enumerate(row)] for r, row in enumerate(grid)]
    other_rng = random.Random(2)
    other = [[other_rng.randint(0, 200) for _ in range(20)] for _ in range(20)]
    a, b, c = dhash(grid), dhash(noisy), dhash(other)
    assert hamming(a, b) <= 4 < hamming(a, c)
    ids = sorted(snap.images)[:3]
    ev = check_duplicates(snap, perceptual={ids[0]: a, ids[1]: b, ids[2]: c})
    assert ev.status is EvidenceStatus.FAILED and [tuple(x) for x in ev.details["near_duplicate_pairs"]] == [(ids[0], ids[1])]


# ---- invalid split relationships -----------------------------------------------------------------------
def test_patient_in_two_published_splits(tmp_path):
    h.make_mammo_mx(tmp_path, split_col=True)
    text = (tmp_path / "metadata.csv").read_text().replace("MX0LCC,L,CC", "MX0LCC,L,CC", 1)
    lines = text.splitlines()
    lines[1] = lines[1].rsplit(",", 1)[0] + ",test"          # first image of P0 moved to the test split
    (tmp_path / "metadata.csv").write_text("\n".join(lines) + "\n")
    snap = create_adapter("mammo_mx", AdapterConfig(root=tmp_path, release="r", metadata_csv="metadata.csv")).build_snapshot()
    ev = check_split_leakage(snap)
    assert ev.status is EvidenceStatus.FAILED
    assert "PATIENT_IN_SEVERAL_SPLITS" in {c for _, c in ev.details["problems"]} or "SPLIT_CONFLICT_WITHIN_PATIENT" in {c for _, c in ev.details["problems"]}


def test_alias_of_one_participant_across_splits(mx_root):
    _, _, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    p0, p1 = sorted(snap.patients)[:2]
    snap.patients[p0] = dataclasses.replace(snap.patients[p0], alternate_source_ids=(snap.patients[p1].source_record_id,))
    snap.set_split(p0, Split.TRAIN, SplitOrigin.GENERATED)
    snap.set_split(p1, Split.TEST, SplitOrigin.GENERATED)
    ev = check_split_leakage(snap)
    assert ev.status is EvidenceStatus.FAILED and "ALIAS_ACROSS_SPLITS" in {c for _, c in ev.details["problems"]}


def test_identical_file_in_train_and_test(vindr):
    _, _, snap, _ = vindr
    train = next(i for i in snap.images.values() if i.published_split is Split.TRAIN)
    test = next(i for i in snap.images.values() if i.published_split is Split.TEST)
    snap.replace(dataclasses.replace(test, file_sha256=train.file_sha256))
    assert "IDENTICAL_FILE_IN_SEVERAL_SPLITS" in {c for _, c in check_split_leakage(snap).details["problems"]}


# ---- invalid geometry ----------------------------------------------------------------------------------
@pytest.mark.parametrize("box,code", [((100, 200, 9000, 500), "BOX_OUTSIDE_IMAGE"),
                                      ((400, 200, 100, 500), "DEGENERATE_OR_INVERTED_BOX"),
                                      ((100, 200, 100, 500), "DEGENERATE_OR_INVERTED_BOX")])
def test_invalid_box_geometry_fails(tmp_path, box, code):
    h.make_vindr(tmp_path, box=box)
    _, _, snap, rep = h.build("vindr_mammo", tmp_path, "1.0.0")
    ev = rep.by_check()[Check.GEOMETRY_VALIDITY]
    assert ev.status is EvidenceStatus.FAILED and ev.details["invalid"][0][1] == code


def test_geometry_not_verified_when_dimensions_unknown(tmp_path):
    h.make_inbreast(tmp_path)
    snap = create_adapter("inbreast", AdapterConfig(root=tmp_path, release="r", metadata_csv="INbreast.csv")).build_snapshot()
    assert check_geometry(snap).status is EvidenceStatus.NOT_VERIFIED


def test_annotation_for_missing_image_fails(vindr):
    _, _, snap, _ = vindr
    ann = next(iter(snap.annotations.values()))
    snap.annotations[ann.canonical_id] = dataclasses.replace(ann, image_id="vindr_mammo/image/ghost")
    assert check_geometry(snap).details["invalid"][0][1] == "IMAGE_NOT_FOUND"


# ---- annotation coverage / labels -------------------------------------------------------------------------
def test_missing_annotation_is_not_an_implicit_negative(vindr):
    _, _, snap, _ = vindr
    cid = "vindr_mammo/image/s1-LCC"
    snap.annotations.clear()                                   # the image still claims POSITIVE
    rep = DomainValidator().run(snap)
    ev = rep.by_check()[Check.ANNOTATION_COVERAGE]
    assert ev.status is EvidenceStatus.FAILED and tuple(ev.details["inconsistent"][0]) == (cid, "POSITIVE_WITHOUT_ANNOTATION")


def test_annotation_on_a_negative_image_is_inconsistent(vindr):
    _, _, snap, _ = vindr
    neg = snap.images["vindr_mammo/image/s1-RCC"]
    ann = next(iter(snap.annotations.values()))
    snap.add(dataclasses.replace(ann, source_record_id="extra", canonical_id="", image_id=neg.canonical_id))
    ev = DomainValidator().run(snap).by_check()[Check.ANNOTATION_COVERAGE]
    assert ev.status is EvidenceStatus.FAILED


def test_conflicting_birads_across_views_fails_label_scope(tmp_path):
    h.make_vindr(tmp_path, conflict=True)
    _, _, snap, rep = h.build("vindr_mammo", tmp_path, "1.0.0")
    ev = rep.by_check()[Check.LABEL_SCOPE]
    assert ev.status is EvidenceStatus.FAILED and "CONFLICT" in ev.details["problems"][0][1]


# ---- pathology linkage -------------------------------------------------------------------------------
def test_pathology_linkage_states(tmp_path):
    h.make_cmmd(tmp_path)
    _, _, snap, rep = h.build("cmmd", tmp_path, "r", metadata_csv="images.csv", options={"clinical_csv": "clinical.csv"})
    ev = rep.by_check()[Check.PATHOLOGY_LINKAGE]
    assert ev.status is EvidenceStatus.NOT_VERIFIED and ev.details["verified_breast_level"] == 0
    rec = next(iter(snap.pathology.values()))
    snap.pathology[rec.canonical_id] = dataclasses.replace(rec, linkage=dataclasses.replace(rec.linkage, breast_id="cmmd/breast/ghost"))
    assert check_pathology_linkage(snap).status is EvidenceStatus.FAILED


def test_pathology_for_patient_without_images(tmp_path):
    h.make_cmmd(tmp_path)
    h.write_csv(tmp_path / "clinical.csv", ["ID1", "LeftRight", "classification"], [["ZZ", "L", "Malignant"]])
    snap = create_adapter("cmmd", AdapterConfig(root=tmp_path, release="r", metadata_csv="images.csv",
                                                options={"clinical_csv": "clinical.csv"})).build_snapshot()
    assert check_pathology_linkage(snap).details["problems"][0][1] == "PATIENT_NOT_FOUND"


# ---- incompatible modality -------------------------------------------------------------------------------
def test_acquisition_type_contradicting_profile_fails(tmp_path):
    h.make_cbis(tmp_path)
    snap = create_adapter("cbis_ddsm", AdapterConfig(root=tmp_path, release="r", metadata_csv="calc_case_description_test_set.csv")).build_snapshot()
    ffdm_profile = h.profile_for("mammo_mx", "r")
    assert check_acquisition_type(snap, ffdm_profile).status is EvidenceStatus.FAILED
    assert check_acquisition_type(snap, h.profile_for("cbis_ddsm", "r")).details["acquisition_type"] == "SCREEN_FILM_DIGITIZED"


def test_pixel_spacing_unknown_and_implausible(tmp_path):
    h.write_csv(tmp_path / "m.csv", ["patient_id", "image_id", "laterality", "view", "pixel_spacing_row", "pixel_spacing_col"],
                [["p", "a", "L", "CC", 0.07, 0.07], ["p", "b", "R", "CC", "", ""], ["p", "c", "L", "MLO", 50, 50]])
    snap = create_adapter("mammo_mx", AdapterConfig(root=tmp_path, release="r", metadata_csv="m.csv")).build_snapshot()
    ev = check_pixel_spacing(snap)
    assert ev.status is EvidenceStatus.FAILED and abs(ev.details["known_fraction"] - 2 / 3) < 1e-9


def test_validator_itself_detects_a_patient_in_two_splits(mx_root):
    """Independent of any adapter-level issue: tamper with the canonical records directly."""
    _, _, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    imgs = [i for i in snap.images.values() if i.patient_id == sorted(snap.patients)[0]]
    snap.replace(dataclasses.replace(imgs[0], published_split=Split.TRAIN))
    snap.replace(dataclasses.replace(imgs[1], published_split=Split.TEST))
    assert not snap.issues or all(i.code != "SPLIT_CONFLICT_WITHIN_PATIENT" for i in snap.issues)
    ev = check_split_leakage(snap)
    assert ev.status is EvidenceStatus.FAILED
    assert "PATIENT_IN_SEVERAL_SPLITS" in {c for _, c in ev.details["problems"]}
