"""PHASE 5: executable ALLOW / ALLOW_WITH_RESTRICTIONS / BLOCK, bound to the exact release, task and config."""
import dataclasses
import json

import pytest

from oncoprecision_lab.compatibility.restrictions import (
    ExecutionGuard, ExecutionRequest, Restriction, _HANDLERS, config_hash)
from oncoprecision_lab.compatibility.routing import ExperimentContext, Router
from oncoprecision_lab.compatibility.source_task_matrix import TASK_RULES, CompatibilityEngine, build_matrix
from oncoprecision_lab.dataset_adapters import create_adapter
from oncoprecision_lab.dataset_adapters.base import AdapterConfig
from oncoprecision_lab.domain_validation import DomainValidator
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.foundation.errors import ContractError, RestrictionViolation, TaskBlocked
from oncoprecision_lab.ingestion.pathology_ingestion import restrict_to_verified
from tests import helpers as h

ENG = CompatibilityEngine()


def decide(profile, rep, task, release, config=None):
    return ENG.evaluate(profile=profile, release=release, task=task, evidence=rep.by_check(), config=config)


def codes(d):
    return {r.code for r in d.reasons}


def rcodes(d):
    return {r.code for r in d.restrictions}


def test_every_task_has_rules_and_every_restriction_an_enforcer():
    assert set(TASK_RULES) == set(Task) and set(_HANDLERS) == set(RestrictionCode)


# ---- fail closed -------------------------------------------------------------------------------------
def test_no_evidence_means_block_everywhere(mx):
    profile = mx[0]
    for task in Task:
        d = ENG.evaluate(profile=profile, release="zenodo-17740027", task=task, evidence={})
        assert d.decision is Decision.BLOCK, task


def test_unregistered_or_missing_release_blocks_even_with_good_evidence(mx):
    profile, _, _, rep = mx
    assert "RELEASE_NOT_REGISTERED" in codes(decide(profile, rep, Task.QC, "9.9.9"))
    assert "RELEASE_NOT_PROVIDED" in codes(decide(profile, rep, Task.QC, ""))


def test_stale_evidence_from_another_release_blocks(mx):
    profile, _, snap, _ = mx
    other_rel = dataclasses.replace(profile, reference_releases=("zenodo-17740027", "other"))
    d = ENG.evaluate(profile=other_rel, release="other", task=Task.QC, evidence=mx[3].by_check())
    assert d.decision is Decision.BLOCK and "STALE_EVIDENCE" in codes(d)


def test_blocked_decision_carries_no_restrictions(mx):
    d = decide(mx[0], mx[3], Task.DETECTION_TRAIN, "zenodo-17740027")
    assert d.decision is Decision.BLOCK and d.restrictions == ()


# ---- Mammo-MX ---------------------------------------------------------------------------------------
def test_mx_line_I_decisions(mx_root):
    profile, _, _, rep = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv", conformant=True)
    rel = "zenodo-17740027"
    assert decide(profile, rep, Task.QC, rel).decision is Decision.ALLOW
    assert decide(profile, rep, Task.ANATOMY, rel).decision is Decision.ALLOW
    assert decide(profile, rep, Task.BCQE, rel).decision is Decision.ALLOW          # spacing known for every image
    fcm = decide(profile, rep, Task.FCM, rel)
    assert fcm.decision is Decision.ALLOW_WITH_RESTRICTIONS
    assert {RestrictionCode.ATLAS_PER_DATASET, RestrictionCode.ATLAS_FIT_TRAIN_ONLY,
            RestrictionCode.PATIENT_LEVEL_SPLITS_ONLY, RestrictionCode.NO_TEST_IN_OPTIMIZATION} <= rcodes(fcm)


def test_mx_unverified_dicom_conformance_restricts_even_qc(mx):
    d = decide(mx[0], mx[3], Task.QC, "zenodo-17740027")
    assert d.decision is Decision.ALLOW_WITH_RESTRICTIONS and rcodes(d) == {RestrictionCode.DICOM_CONFORMANCE_AUDIT_REQUIRED}


def test_mx_cannot_train_a_supervised_detector_or_claim_pathology(mx):
    profile, _, _, rep = mx
    for task in (Task.DETECTION_TRAIN, Task.DETECTION_EVAL, Task.SEGMENTATION_VALIDATION, Task.PATHOLOGY_CONCORDANCE):
        d = decide(profile, rep, task, "zenodo-17740027")
        assert d.decision is Decision.BLOCK, task
    assert "ANNOTATION_CAPABILITY_UNAVAILABLE" in codes(decide(profile, rep, Task.DETECTION_TRAIN, "zenodo-17740027"))
    assert "PATHOLOGY_CAPABILITY_UNAVAILABLE" in codes(decide(profile, rep, Task.PATHOLOGY_CONCORDANCE, "zenodo-17740027"))


def test_mx_unknown_label_scope_blocks_association_until_scope_is_declared(mx_root):
    profile, _, _, rep = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    assert "LABEL_SCOPE_UNRESOLVED" in codes(decide(profile, rep, Task.ASSOCIATION_EVAL, "zenodo-17740027"))
    profile, _, _, rep = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv",
                                 options={"birads_scope": "BREAST", "density_scope": "BREAST"})
    d = decide(profile, rep, Task.ASSOCIATION_EVAL, "zenodo-17740027")
    assert d.decision is Decision.ALLOW_WITH_RESTRICTIONS and RestrictionCode.NO_PATHOLOGY_CLAIMS in rcodes(d)


def test_unknown_pixel_spacing_forbids_millimetres(tmp_path):
    h.make_mammo_mx(tmp_path)
    text = (tmp_path / "metadata.csv").read_text().replace("0.07,0.07", ",", 1)
    (tmp_path / "metadata.csv").write_text(text)
    profile, _, snap, rep = h.build("mammo_mx", tmp_path, "zenodo-17740027", metadata_csv="metadata.csv", conformant=True)
    d = decide(profile, rep, Task.MLLE, "zenodo-17740027")
    assert d.decision is Decision.ALLOW_WITH_RESTRICTIONS and rcodes(d) == {RestrictionCode.NO_PHYSICAL_UNITS}
    req = ExecutionRequest(dataset_id="mammo_mx", release="zenodo-17740027", task=Task.MLLE, report_physical_units=True)
    with pytest.raises(RestrictionViolation, match="NO_PHYSICAL_UNITS"):
        ExecutionGuard(d).enforce(req)


def test_unknown_anatomy_is_excluded_not_guessed(tmp_path):
    h.make_mammo_mx(tmp_path)
    (tmp_path / "metadata.csv").write_text((tmp_path / "metadata.csv").read_text().replace("MX0LCC,L,CC", "MX0LCC,,", 1))
    profile, _, snap, rep = h.build("mammo_mx", tmp_path, "zenodo-17740027", metadata_csv="metadata.csv", conformant=True)
    d = decide(profile, rep, Task.ANATOMY, "zenodo-17740027")
    assert rcodes(d) == {RestrictionCode.EXCLUDE_UNKNOWN_ANATOMY}


# ---- incompatible modality ---------------------------------------------------------------------------------
def test_digitized_film_is_a_separate_domain(tmp_path):
    h.make_cbis(tmp_path)
    profile, _, snap, rep = h.build("cbis_ddsm", tmp_path, "r1", metadata_csv="calc_case_description_test_set.csv")
    d = decide(profile, rep, Task.BCQE, "r1")
    assert RestrictionCode.SEPARATE_DOMAIN_PROCESSING in rcodes(d) or d.decision is Decision.BLOCK
    assert any(r.code == "NOT_NATIVE_FFDM" for r in d.reasons)
    req = ExecutionRequest(dataset_id="cbis_ddsm", release="r1", task=Task.BCQE, datasets_mixed=("cbis_ddsm", "mammo_mx"))
    if d.decision is not Decision.BLOCK:
        assert any(v.code == "SEPARATE_DOMAIN_PROCESSING" for v in ExecutionGuard(d).violations(req))


def test_unknown_acquisition_type_blocks(tmp_path):
    h.make_mammo_mx(tmp_path)
    cfg = AdapterConfig(root=tmp_path, release="zenodo-17740027", metadata_csv="metadata.csv")
    adapter = create_adapter("mammo_mx", cfg)
    adapter.ACQUISITION_TYPE = AcquisitionType.UNKNOWN
    snap = adapter.build_snapshot()
    profile = dataclasses.replace(h.profile_for("mammo_mx", "zenodo-17740027"), acquisition_type=AcquisitionType.UNKNOWN)
    rep = DomainValidator(profile).run(snap)
    assert "ACQUISITION_TYPE_UNKNOWN" in codes(decide(profile, rep, Task.BCQE, "zenodo-17740027"))


# ---- VinDr-Mammo ---------------------------------------------------------------------------------------
def test_vindr_detection_is_allowed_only_with_restrictions(vindr):
    profile, _, _, rep = vindr
    tr = decide(profile, rep, Task.DETECTION_TRAIN, "1.0.0")
    assert tr.decision is Decision.ALLOW_WITH_RESTRICTIONS
    assert {RestrictionCode.NEGATIVE_FROM_EXPLICIT_ONLY, RestrictionCode.USE_PUBLISHED_SPLIT_ONLY,
            RestrictionCode.NO_PATHOLOGY_CLAIMS, RestrictionCode.NO_TEST_IN_OPTIMIZATION,
            RestrictionCode.DICOM_CONFORMANCE_AUDIT_REQUIRED, RestrictionCode.DOMAIN_STRATIFICATION_REQUIRED} <= rcodes(tr)
    ev = decide(profile, rep, Task.DETECTION_EVAL, "1.0.0")
    assert RestrictionCode.TEST_SEALED in rcodes(ev) and RestrictionCode.NO_TEST_IN_OPTIMIZATION not in rcodes(ev)


def test_vindr_pathology_is_blocked(vindr):
    d = decide(vindr[0], vindr[3], Task.PATHOLOGY_CONCORDANCE, "1.0.0")
    assert d.decision is Decision.BLOCK


def test_vindr_detection_blocks_on_invalid_geometry(tmp_path):
    h.make_vindr(tmp_path, box=(100, 200, 9000, 500))
    profile, _, _, rep = h.build("vindr_mammo", tmp_path, "1.0.0")
    d = decide(profile, rep, Task.DETECTION_TRAIN, "1.0.0")
    assert d.decision is Decision.BLOCK and any(r.check_id == Check.GEOMETRY_VALIDITY for r in d.reasons)


def test_vindr_detection_blocks_on_corrupted_release(vindr_root):
    profile, manifest, snap, _ = h.build("vindr_mammo", vindr_root, "1.0.0")
    (vindr_root / "images/s1/s1-LCC.dicom").write_bytes(b"x")
    rep = DomainValidator(profile).run(snap, manifest, vindr_root)
    d = decide(profile, rep, Task.DETECTION_TRAIN, "1.0.0")
    assert d.decision is Decision.BLOCK
    assert "EVIDENCE_FAILED" in codes(d)            # a FAILED check is reported as failed, not merely "not verified"


def test_vindr_does_not_support_segmentation_validation(vindr):
    assert decide(vindr[0], vindr[3], Task.SEGMENTATION_VALIDATION, "1.0.0").decision is Decision.BLOCK


# ---- INbreast: segmentation is evaluation only --------------------------------------------------------
def test_inbreast_segmentation_validation_is_evaluation_only(tmp_path):
    h.make_inbreast(tmp_path)
    h.write_csv(tmp_path / "INbreast.csv", ["File Name", "Patient ID", "Laterality", "View", "Bi-Rads", "Rows", "Columns"],
                [["20586908", "pt1", "R", "CC", "4", 200, 200], ["20586934", "pt1", "R", "MLO", "4", 200, 200]])
    for f in ("20586908", "20586934"):
        h.fake_file(tmp_path / "images" / f"{f}.dcm", f)
    profile, _, snap, rep = h.build("inbreast", tmp_path, "v1", metadata_csv="INbreast.csv", conformant=True,
                                    options={"image_path_template": "images/{image_id}.dcm"})
    d = decide(profile, rep, Task.SEGMENTATION_VALIDATION, "v1")
    assert d.decision is Decision.ALLOW_WITH_RESTRICTIONS and RestrictionCode.EVALUATION_ONLY in rcodes(d)
    with pytest.raises(RestrictionViolation):
        ExecutionGuard(d).enforce(ExecutionRequest(dataset_id="inbreast", release="v1", task=Task.SEGMENTATION_VALIDATION,
                                                   fit_splits=(Split.TRAIN,)))


# ---- CMMD / Line III -------------------------------------------------------------------------------------
@pytest.mark.parametrize("audit,expected", [("none", Decision.BLOCK), ("partial", Decision.BLOCK)])
def test_pathology_blocked_until_every_record_is_audited(tmp_path, audit, expected):
    h.make_cmmd(tmp_path, audit=audit)
    opts = {"clinical_csv": "clinical.csv", **({"linkage_audit_csv": "audit.csv"} if audit != "none" else {})}
    profile, _, snap, rep = h.build("cmmd", tmp_path, "r1", metadata_csv="images.csv", options=opts, conformant=True)
    d = decide(profile, rep, Task.PATHOLOGY_CONCORDANCE, "r1")
    assert d.decision is expected and "EVIDENCE_NOT_VERIFIED" in codes(d)


def test_pathology_allowed_with_lbscr_after_full_audit(tmp_path):
    h.make_cmmd(tmp_path, audit="full")
    opts = {"clinical_csv": "clinical.csv", "linkage_audit_csv": "audit.csv"}
    profile, _, snap, rep = h.build("cmmd", tmp_path, "r1", metadata_csv="images.csv", options=opts, conformant=True)
    d = decide(profile, rep, Task.PATHOLOGY_CONCORDANCE, "r1")
    assert d.decision is Decision.ALLOW_WITH_RESTRICTIONS
    assert RestrictionCode.LBSCR_ONLY in rcodes(d)
    assert RestrictionCode.BREAST_LEVEL_CONCORDANCE_ONLY not in rcodes(d)    # C1 has a specimen-level link
    g = ExecutionGuard(d)
    base = dict(dataset_id="cmmd", release="r1", task=Task.PATHOLOGY_CONCORDANCE, split_unit="patient")
    assert any(v.code == "LBSCR_ONLY" for v in g.violations(ExecutionRequest(**base)))
    assert not any(v.code == "LBSCR_ONLY" for v in g.violations(ExecutionRequest(**base, cohort_tag="LBSCR_ONLY")))


def test_partial_audit_can_proceed_only_through_explicit_cohort_selection(tmp_path):
    h.make_cmmd(tmp_path, audit="partial")
    adapter = create_adapter("cmmd", AdapterConfig(root=tmp_path, release="r1", metadata_csv="images.csv",
                                                   options={"clinical_csv": "clinical.csv", "linkage_audit_csv": "audit.csv"}))
    snap = adapter.build_snapshot()
    assert len(restrict_to_verified(snap)) == 1
    profile = h.profile_for("cmmd", "r1", True)
    from oncoprecision_lab.dataset_registry.inventory import build_file_manifest
    m = build_file_manifest(tmp_path, "cmmd", "r1")
    from oncoprecision_lab.ingestion.metadata_ingestion import attach_manifest_hashes
    attach_manifest_hashes(snap, m)
    rep = DomainValidator(profile).run(snap, m, tmp_path)
    assert decide(profile, rep, Task.PATHOLOGY_CONCORDANCE, "r1").decision is Decision.ALLOW_WITH_RESTRICTIONS


# ---- guard ---------------------------------------------------------------------------------------------
def fcm_decision(mx_root):
    profile, _, _, rep = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv", conformant=True)
    return decide(profile, rep, Task.FCM, "zenodo-17740027", {"k": 1})


def req(**kw):
    base = dict(dataset_id="mammo_mx", release="zenodo-17740027", task=Task.FCM, config={"k": 1},
                fit_splits=(Split.TRAIN,), atlas_dataset_ids=("mammo_mx",), split_unit="patient")
    base.update(kw)
    return ExecutionRequest(**base)


def test_guard_accepts_a_compliant_request_and_rejects_each_violation(mx_root):
    g = ExecutionGuard(fcm_decision(mx_root))
    g.enforce(req())
    cases = {
        "ATLAS_PER_DATASET": dict(atlas_dataset_ids=("mammo_mx", "vindr_mammo")),
        "ATLAS_FIT_TRAIN_ONLY": dict(fit_splits=(Split.TRAIN, Split.VALIDATION)),
        "NO_TEST_IN_OPTIMIZATION": dict(tuning_splits=(Split.TEST,)),
        "PATIENT_LEVEL_SPLITS_ONLY": dict(split_unit="image"),
        "DECISION_MISMATCH": dict(release="other"),
        "CONFIG_MISMATCH": dict(config={"k": 2}),
    }
    for code, kw in cases.items():
        assert code in {v.code for v in g.violations(req(**kw))}, code


def test_guard_rejects_blocked_decision(mx):
    d = decide(mx[0], mx[3], Task.DETECTION_TRAIN, "zenodo-17740027")
    assert ExecutionGuard(d).violations(req(task=Task.DETECTION_TRAIN))[0].code == "DECISION_IS_BLOCK"


def test_router_raises_on_block_and_issues_ticket_otherwise(mx, vindr):
    router = Router()
    with pytest.raises(TaskBlocked) as exc:
        router.authorize(profile=mx[0], release="zenodo-17740027", task=Task.DETECTION_TRAIN, report=mx[3])
    assert "ANNOTATION_CAPABILITY_UNAVAILABLE" in str(exc.value)
    ticket = router.authorize(profile=vindr[0], release="1.0.0", task=Task.DETECTION_TRAIN, report=vindr[3])
    assert ticket.decision.decision is Decision.ALLOW_WITH_RESTRICTIONS


def test_pathways_are_never_combined(vindr):
    router = Router()
    ctx = ExperimentContext(Pathway.DETECTION)
    ctx.add_ticket(router.authorize(profile=vindr[0], release="1.0.0", task=Task.DETECTION_TRAIN, report=vindr[3]))
    char_ticket = router.authorize(profile=vindr[0], release="1.0.0", task=Task.QC, report=vindr[3])
    with pytest.raises(ContractError, match="pathway"):
        ctx.add_ticket(char_ticket)


def test_matrix_is_deterministic_serializable_and_per_release(mx, vindr):
    profiles = {"mammo_mx": mx[0], "vindr_mammo": vindr[0]}
    reports = {"mammo_mx": mx[3], "vindr_mammo": vindr[3]}
    rel = {"mammo_mx": "zenodo-17740027", "vindr_mammo": "1.0.0"}
    m1, m2 = build_matrix(profiles, reports, rel), build_matrix(profiles, reports, rel)
    assert json.dumps(m1, sort_keys=True) == json.dumps(m2, sort_keys=True)
    t = m1["datasets"]["vindr_mammo"]["tasks"]
    assert t["DETECTION_TRAIN"]["decision"] == "ALLOW_WITH_RESTRICTIONS" and t["PATHOLOGY_CONCORDANCE"]["decision"] == "BLOCK"
    assert m1["datasets"]["mammo_mx"]["tasks"]["DETECTION_TRAIN"]["decision"] == "BLOCK"
    assert build_matrix(profiles, {}, rel)["datasets"]["vindr_mammo"]["tasks"]["QC"]["decision"] == "BLOCK"   # no evidence


def test_decision_hash_changes_with_config_and_evidence(mx):
    a = decide(mx[0], mx[3], Task.QC, "zenodo-17740027", {"a": 1})
    b = decide(mx[0], mx[3], Task.QC, "zenodo-17740027", {"a": 2})
    assert a.decision_hash != b.decision_hash and a.config_hash == config_hash({"a": 1})
