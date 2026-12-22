"""PHASE 7: frozen manifests, reproducibility audit, leakage audit."""
import dataclasses
import json

import pytest

from oncoprecision_lab.evaluation.domain_generalization import TransferStudy, check_transfer
from oncoprecision_lab.evaluation.external_validation import ExternalEvaluationPlan, validate_plan
from oncoprecision_lab.evaluation.source_stratification import missing_strata, stratify_images
from oncoprecision_lab.experiments.leakage import assert_no_leakage, audit_leakage
from oncoprecision_lab.experiments.manifest import (
    ArtifactRecord, ExperimentManifest, OptimizationInput, split_hash)
from oncoprecision_lab.experiments.reproducibility import assert_reproducible, audit_manifest, derive_seed
from oncoprecision_lab.experiments.source_aware_campaigns.campaigns import (
    CampaignPlan, assert_isolated, characterization_campaign, detection_campaign, pathology_campaign)
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.foundation.errors import ContractError, LeakageError, ReproducibilityError
from oncoprecision_lab.foundation.hashing import sha256_text
from tests import helpers as h


def codes(findings):
    return {f.code for f in findings if f.severity is Severity.ERROR}


def test_manifest_roundtrip_and_tamper_detection(vindr_detection_run):
    m = vindr_detection_run[0].manifest
    blob = json.dumps(m.to_dict())
    assert ExperimentManifest.from_dict(json.loads(blob)).manifest_hash == m.manifest_hash
    tampered = json.loads(blob)
    tampered["seeds"]["global"] = 43
    with pytest.raises(ContractError, match="manifest_hash"):
        ExperimentManifest.from_dict(tampered)
    assert dataclasses.replace(m, seeds={"global": 43}).manifest_hash != m.manifest_hash


def test_tasks_of_different_pathways_cannot_share_a_manifest(vindr_detection_run):
    m = vindr_detection_run[0].manifest
    with pytest.raises(ContractError, match="different pathways"):
        dataclasses.replace(m, tasks=(Task.DETECTION_TRAIN, Task.QC))


def test_audit_flags_each_reproducibility_gap(vindr_detection_run):
    m, manifest = vindr_detection_run[0].manifest, vindr_detection_run[3]
    good = {("vindr_mammo", "1.0.0"): manifest.manifest_hash}
    assert codes(audit_manifest(m, current_manifest_hashes=good)) == set()
    cases = {
        "NO_CODE_COMMIT": dict(code_commit="unknown"),
        "CODE_NOT_CLEAN": dict(code_state=CodeState.DIRTY),
        "ENGINE_VERSIONS_MISSING": dict(engine_versions={"raw_detector": ""}),
        "PREPROCESSING_VERSIONS_MISSING": dict(preprocessing_versions={}),
        "NO_SEEDS": dict(seeds={}),
        "NO_COMPATIBILITY_DECISION": dict(decision_hashes=()),
        "NO_EVALUATION_PROTOCOL": dict(evaluation_protocol=None),
        "ARTIFACT_PROVENANCE": dict(artifacts=(ArtifactRecord(name="a", sha256="0" * 64, kind="features", source_dataset_ids=("other",)),)),
    }
    for code, change in cases.items():
        assert code in codes(audit_manifest(dataclasses.replace(m, **change), current_manifest_hashes=good)), code
    assert "DATASET_CHANGED" in codes(audit_manifest(m, current_manifest_hashes={("vindr_mammo", "1.0.0"): "f" * 64}))
    with pytest.raises(ReproducibilityError):
        assert_reproducible(audit_manifest(dataclasses.replace(m, seeds={})))


def test_checkpoint_integrity(vindr_detection_run, tmp_path):
    m = vindr_detection_run[0].manifest
    ckpt = tmp_path / "w.bin"
    ckpt.write_bytes(b"weights")
    art = ArtifactRecord(name="w", sha256=__import__("hashlib").sha256(b"weights").hexdigest(), kind="checkpoint",
                         source_dataset_ids=("vindr_mammo",))
    m2 = dataclasses.replace(m, artifacts=(art,))
    assert codes(audit_manifest(m2, checkpoint_paths={"w": ckpt})) == set()
    ckpt.write_bytes(b"weights-corrupted")
    assert "CHECKPOINT_CORRUPT" in codes(audit_manifest(m2, checkpoint_paths={"w": ckpt}))
    assert "CHECKPOINT_MISSING" in codes(audit_manifest(m2, checkpoint_paths={}))
    assert any(f.code == "CHECKPOINT_NOT_CHECKED" for f in audit_manifest(m2))


def test_seeds_are_independent_and_reproducible():
    assert derive_seed(42, "augmentation") == derive_seed(42, "augmentation")
    assert derive_seed(42, "augmentation") != derive_seed(42, "init") != derive_seed(43, "init")


# ---- leakage ---------------------------------------------------------------------------------------
def test_clean_experiment_has_no_leakage(vindr_detection_run):
    run, snap, *_ = vindr_detection_run
    assert audit_leakage(run.manifest, {"vindr_mammo": snap}) == []


def test_evaluation_data_cannot_reach_optimization(vindr_detection_run):
    run, snap, *_ = vindr_detection_run
    m = run.manifest
    bad = dataclasses.replace(m, optimization_inputs=m.optimization_inputs + (
        OptimizationInput(kind="normalization", dataset_id="vindr_mammo", split=Split.TEST),))
    assert "OPTIMIZATION_ON_SEALED_SPLIT" in codes(audit_leakage(bad, {"vindr_mammo": snap}))
    undeclared = dataclasses.replace(m, optimization_inputs=(OptimizationInput(kind="atlas", dataset_id="mammo_mx", split=Split.TRAIN),))
    assert "UNDECLARED_DATASET" in codes(audit_leakage(undeclared, {"vindr_mammo": snap}))
    use = dataclasses.replace(m.datasets[0], split_roles={**m.datasets[0].split_roles, Split.TEST: UseRole.OPTIMIZATION})
    assert "TEST_SPLIT_OPTIMIZED" in codes(audit_leakage(dataclasses.replace(m, datasets=(use,)), {"vindr_mammo": snap}))
    with pytest.raises(LeakageError):
        assert_no_leakage(audit_leakage(bad, {"vindr_mammo": snap}))


def test_split_changed_after_freeze_and_patient_overlap(vindr_detection_run):
    run, snap, *_ = vindr_detection_run
    pid = next(p for p, a in snap.splits.items() if a.split is Split.TEST)
    snap.splits[pid] = dataclasses.replace(snap.splits[pid], split=Split.TRAIN)       # someone moves a test exam to train
    assert "SPLIT_CHANGED" in codes(audit_leakage(run.manifest, {"vindr_mammo": snap}))
    assert "SNAPSHOT_MISSING" in codes(audit_leakage(run.manifest, {}))


def test_alias_and_cross_dataset_duplicate_leakage(mx_root, tmp_path):
    from oncoprecision_lab.dataset_registry.splits import generate_patient_splits
    from oncoprecision_lab.experiments.manifest import DatasetUse
    _, manifest, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    for pid, split in zip(sorted(snap.patients), (Split.TRAIN, Split.TEST, Split.TRAIN)):
        snap.set_split(pid, split, SplitOrigin.GENERATED)
    train_p, test_p = sorted(snap.patients)[0], sorted(snap.patients)[1]
    base = dict(experiment_id="x", pathway=Pathway.CHARACTERIZATION, tasks=(Task.FCM,), code_commit="a" * 40,
                code_state=CodeState.CLEAN, engine_versions={"e": "1"}, preprocessing_versions={"p": "1"}, seeds={"s": 1},
                decision_hashes=("d",), evaluation_protocol=None)
    roles = {Split.TRAIN: UseRole.OPTIMIZATION, Split.TEST: UseRole.EVALUATION_SEALED}
    mk = lambda s: ExperimentManifest(datasets=(DatasetUse.from_snapshot(s, manifest, roles),), **base)
    assert audit_leakage(mk(snap), {"mammo_mx": snap}) == []
    snap.patients[train_p] = dataclasses.replace(snap.patients[train_p], alternate_source_ids=(snap.patients[test_p].source_record_id,))
    assert "ALIAS_IN_OPTIMIZATION_AND_EVALUATION" in codes(audit_leakage(mk(snap), {"mammo_mx": snap}))
    # identical file under a train image and a test image (cross-split duplicate)
    snap.patients[train_p] = dataclasses.replace(snap.patients[train_p], alternate_source_ids=())
    tr = next(i for i in snap.images.values() if i.patient_id == train_p)
    te = next(i for i in snap.images.values() if i.patient_id == test_p)
    snap.replace(dataclasses.replace(te, file_sha256=tr.file_sha256))
    assert "IDENTICAL_IMAGE_ACROSS_ROLES" in codes(audit_leakage(mk(snap), {"mammo_mx": snap}))


# ---- evaluation helpers ---------------------------------------------------------------------------------
def test_external_validation_plan(vindr_detection_run):
    run = vindr_detection_run[0]
    plan = ExternalEvaluationPlan("vindr_mammo", "1.0.0", "b" * 64)
    # vindr is TRAIN-optimized in this experiment, so it is NOT a valid external dataset
    assert {"EXTERNAL_DATASET_HAS_OPTIMIZATION_ROLE", "EXTERNAL_DATASET_FEEDS_OPTIMIZATION"} <= codes(validate_plan(plan, run.manifest))
    assert "EXTERNAL_DATASET_NOT_DECLARED" in codes(validate_plan(ExternalEvaluationPlan("cmmd", "r", "b" * 64), run.manifest))


def test_transfer_study_checks(vindr_detection_run):
    run = vindr_detection_run[0]
    profiles = {"vindr_mammo": h.profile_for("vindr_mammo", "1.0.0"), "cbis_ddsm": h.profile_for("cbis_ddsm", "r")}
    f = check_transfer(TransferStudy("vindr_mammo", "vindr_mammo"), run.manifest, profiles)
    assert {"SAME_DATASET", "TARGET_USED_IN_OPTIMIZATION"} <= {x.code for x in f}
    f = check_transfer(TransferStudy("vindr_mammo", "cbis_ddsm"), run.manifest, profiles)
    assert "CROSS_ACQUISITION_TYPE" in {x.code for x in f}


def test_stratification_reports_every_domain(mx):
    _, _, snap, _ = mx
    strata = stratify_images(snap)
    assert list(strata) == ["HOLOGIC|Selenia Dimensions|UNKNOWN|MX"] and len(strata["HOLOGIC|Selenia Dimensions|UNKNOWN|MX"]) == 12
    assert missing_strata(snap, {}) == list(strata) and missing_strata(snap, dict.fromkeys(strata, {})) == []


def test_campaign_plans_are_isolated_by_pathway():
    chars, det, path = characterization_campaign("mammo_mx"), detection_campaign("vindr_mammo"), pathology_campaign("cmmd")
    assert Task.FCM in chars.stages and Task.DETECTION_EVAL in det.stages and path.stages == (Task.PATHOLOGY_CONCORDANCE,)
    assert_isolated([chars])
    with pytest.raises(ContractError):
        assert_isolated([chars, det])
    with pytest.raises(ContractError):
        CampaignPlan("bad", "x", Pathway.DETECTION, (Task.QC,))
