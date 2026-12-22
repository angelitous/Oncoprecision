"""PHASE 6 + 8: existing engines are reached only through ports, behind tickets and the guard.
Engines here are TEST DOUBLES: the tests prove wiring and enforcement, not science."""
import pytest

from oncoprecision_lab.compatibility.routing import Router
from oncoprecision_lab.dataset_registry.splits import generate_patient_splits
from oncoprecision_lab.domain_validation import DomainValidator
from oncoprecision_lab.experiments.leakage import assert_no_leakage, audit_leakage
from oncoprecision_lab.experiments.reproducibility import assert_reproducible, audit_manifest
from oncoprecision_lab.foundation.enums import *
from oncoprecision_lab.foundation.errors import ContractError, RestrictionViolation, TaskBlocked
from oncoprecision_lab.integration.pipelines import CharacterizationPipeline, DetectionPipeline
from oncoprecision_lab.integration.ports import ContextChannel, EnginePort
from tests import helpers as h
from tests.conftest import COMMIT
from tests.doubles import EchoEngine


def characterization(mx_root, config, ports=None, seed=7):
    profile, manifest, snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    generate_patient_splits(snap, seed=seed)
    rep = DomainValidator(profile).run(snap, manifest, mx_root)       # validate AFTER splits exist
    ports = ports or {t: EchoEngine(t.value.lower()) for t in CharacterizationPipeline.STAGES}
    pipe = CharacterizationPipeline(router=Router(), profile=profile, snapshot=snap, file_manifest=manifest, report=rep, config=config)
    return pipe, snap, ports, manifest


def run_char(pipe, ports):
    return pipe.run(ports, experiment_id="exp-char-1", code_commit=COMMIT, code_state=CodeState.CLEAN,
                    preprocessing_versions={"preproc": "1.0.0"}, seeds={"global": 1})


def test_engines_satisfy_the_port_protocol():
    assert isinstance(EchoEngine("x"), EnginePort)


def test_characterization_pipeline_end_to_end(mx_root):
    pipe, snap, ports, manifest = characterization(mx_root, {"dicom_conformance_audited": True})
    run = run_char(pipe, ports)
    assert set(run.results) == {t.value for t in CharacterizationPipeline.STAGES} and run.skipped == []
    fcm_images = ports[Task.FCM].calls[0].images
    assert fcm_images and all(snap.split_of_image(i) is Split.TRAIN for i in fcm_images)   # atlas: TRAIN only
    assert len(ports[Task.QC].calls[0].images) == 12                                        # non-fitting stages see all images
    m = run.manifest
    assert m.pathway is Pathway.CHARACTERIZATION and len(m.decision_hashes) == 7
    assert [o.kind for o in m.optimization_inputs] == ["atlas"] * len(m.optimization_inputs)
    assert_reproducible(audit_manifest(m, current_manifest_hashes={("mammo_mx", "zenodo-17740027"): manifest.manifest_hash}))
    assert_no_leakage(audit_leakage(m, {"mammo_mx": snap}))


def test_pipeline_cannot_skip_the_guard(mx_root):
    pipe, snap, ports, _ = characterization(mx_root, {})            # DICOM audit not declared
    with pytest.raises(RestrictionViolation, match="DICOM_CONFORMANCE_AUDIT_REQUIRED"):
        run_char(pipe, ports)
    assert ports[Task.DICOM_AIME].calls == []                      # the engine was never called


def test_missing_ports_are_reported_not_hidden(mx_root):
    pipe, snap, ports, _ = characterization(mx_root, {"dicom_conformance_audited": True})
    run = run_char(pipe, {Task.QC: ports[Task.QC]})
    assert set(run.results) == {"QC"} and "FCM" in run.skipped


def test_detection_pipeline_is_blocked_for_a_source_without_boxes(mx_root):
    pipe, *_ = characterization(mx_root, {})
    detection = DetectionPipeline(router=Router(), profile=pipe.profile, snapshot=pipe.snap, file_manifest=pipe.file_manifest,
                                  report=pipe.report, config={"dicom_conformance_audited": True})
    from oncoprecision_lab.experiments.manifest import EvaluationProtocol
    proto = EvaluationProtocol(name="p", protocol_hash="c" * 64, metrics=("FROC",), test_dataset_ids=("mammo_mx",))
    with pytest.raises(TaskBlocked, match="ANNOTATION_CAPABILITY_UNAVAILABLE"):
        detection.run({ContextChannel.RAW: EchoEngine("d")}, protocol=proto, experiment_id="e", code_commit=COMMIT,
                      code_state=CodeState.CLEAN, preprocessing_versions={"p": "1"}, seeds={"s": 1})


def test_detection_pipeline_end_to_end(vindr_detection_run):
    run, snap, engines, manifest = vindr_detection_run
    train_ids = {i.canonical_id for c in engines[ContextChannel.RAW].calls if c.task is Task.DETECTION_TRAIN for i in c.images}
    test_ids = {i.canonical_id for c in engines[ContextChannel.RAW].calls if c.task is Task.DETECTION_EVAL for i in c.images}
    assert train_ids and test_ids and not (train_ids & test_ids)
    assert all(snap.split_of_image(snap.images[i]) is Split.TRAIN for i in train_ids)
    assert all(snap.split_of_image(snap.images[i]) is Split.TEST for i in test_ids)
    train_call = next(c for c in engines[ContextChannel.RAW].calls if c.task is Task.DETECTION_TRAIN)
    assert len(train_call.annotations) == 1 and RestrictionCode.NEGATIVE_FROM_EXPLICIT_ONLY in {r.code for r in train_call.restrictions}
    assert set(run.results) == {"DETECTION_TRAIN", "DETECTION_EVAL", "DETECTION_TRAIN:A1_ANATOMY", "DETECTION_EVAL:A1_ANATOMY"}
    m = run.manifest
    assert m.pathway is Pathway.DETECTION and m.evaluation_protocol.protocol_hash == "b" * 64
    assert_reproducible(audit_manifest(m, current_manifest_hashes={("vindr_mammo", "1.0.0"): manifest.manifest_hash}))
    assert_no_leakage(audit_leakage(m, {"vindr_mammo": snap}))
    assert set(m.engine_versions) == {"raw_detector", "ctx_detector"}


def test_unannotated_images_cannot_be_used_as_negatives(vindr_root):
    from oncoprecision_lab.experiments.manifest import EvaluationProtocol
    profile, manifest, snap, rep = h.build("vindr_mammo", vindr_root, "1.0.0")
    pipe = DetectionPipeline(router=Router(), profile=profile, snapshot=snap, file_manifest=manifest, report=rep,
                             config={"dicom_conformance_audited": True, "unannotated_as_negative": True})
    det = EchoEngine("d")
    with pytest.raises(RestrictionViolation, match="NEGATIVE_FROM_EXPLICIT_ONLY"):
        pipe.run({ContextChannel.RAW: det}, protocol=EvaluationProtocol(name="p", protocol_hash="c" * 64, metrics=("F",),
                                                                        test_dataset_ids=("vindr_mammo",)),
                 experiment_id="e", code_commit=COMMIT, code_state=CodeState.CLEAN, preprocessing_versions={"p": "1"}, seeds={"s": 1})
    assert det.calls == []


def test_one_pipeline_one_pathway(vindr_root):
    profile, manifest, snap, rep = h.build("vindr_mammo", vindr_root, "1.0.0")
    pipe = DetectionPipeline(router=Router(), profile=profile, snapshot=snap, file_manifest=manifest, report=rep,
                             config={"dicom_conformance_audited": True})
    with pytest.raises(ContractError, match="pathway"):
        pipe._stage(Task.QC, EchoEngine("qc"))       # a Line I stage inside a Line II experiment


def test_split_generation_rules(vindr, mx_root):
    _, _, snap, _ = vindr
    with pytest.raises(ContractError, match="already has split"):
        generate_patient_splits(snap, seed=1)
    snap2 = h.build("vindr_mammo", mx_root.parent / "vindr", "1.0.0")[2]
    snap2.splits.clear()
    with pytest.raises(ContractError, match="without source patient identity"):
        generate_patient_splits(snap2, seed=1)         # exam-level identity: a generated split could leak a person
    _, _, mx_snap, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    _, _, mx_snap_b, _ = h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")
    generate_patient_splits(mx_snap, seed=3)
    generate_patient_splits(mx_snap_b, seed=3)
    assert {k: v.split for k, v in mx_snap.splits.items()} == {k: v.split for k, v in mx_snap_b.splits.items()}   # deterministic
    assert len(mx_snap.splits) == len(mx_snap.patients)


def test_pathology_pipeline_needs_a_fully_audited_isolated_cohort(tmp_path):
    from oncoprecision_lab.canonical.snapshot import SplitAssignment
    from oncoprecision_lab.experiments.manifest import EvaluationProtocol
    from oncoprecision_lab.integration.pipelines import PathologyPipeline
    proto = EvaluationProtocol(name="lbscr", protocol_hash="d" * 64, metrics=("concordance",), test_dataset_ids=("cmmd",))
    for audit, ok in (("none", False), ("full", True)):
        root = tmp_path / audit
        h.make_cmmd(root, audit=audit)
        opts = {"clinical_csv": "clinical.csv", **({"linkage_audit_csv": "audit.csv"} if ok else {})}
        profile, manifest, snap, _ = h.build("cmmd", root, "r1", metadata_csv="images.csv", options=opts, conformant=True)
        snap.set_split("cmmd/patient/C1", Split.TRAIN, SplitOrigin.GENERATED)
        snap.set_split("cmmd/patient/C2", Split.TEST, SplitOrigin.GENERATED)
        rep = DomainValidator(profile).run(snap, manifest, root)
        pipe = PathologyPipeline(router=Router(), profile=profile, snapshot=snap, file_manifest=manifest, report=rep,
                                 config={"dicom_conformance_audited": True})
        engine = EchoEngine("concordance")
        kw = dict(experiment_id="p1", code_commit=COMMIT, code_state=CodeState.CLEAN, preprocessing_versions={"p": "1"},
                  seeds={"s": 1}, protocol=proto)
        if not ok:
            with pytest.raises(TaskBlocked, match="EVIDENCE_NOT_VERIFIED"):
                pipe.run(engine, **kw)
            assert engine.calls == []
        else:
            run = pipe.run(engine, **kw)
            assert run.manifest.pathway is Pathway.PATHOLOGY
            assert {i.patient_id for i in engine.calls[0].images} == {"cmmd/patient/C2"}      # TEST patients only
            assert_reproducible(audit_manifest(run.manifest))
