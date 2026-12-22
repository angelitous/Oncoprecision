"""Pipelines that connect a validated snapshot to the existing engines.

Every stage (1) asks the Router for a ticket, (2) declares what it is about to do in an
ExecutionRequest, (3) lets the ticket's guard enforce the restrictions, and only then (4) calls the
engine. One pipeline instance belongs to exactly one pathway."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.compatibility.restrictions import ExecutionRequest
from oncoprecision_lab.compatibility.routing import ExperimentContext, Router
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest, DatasetSourceProfile
from oncoprecision_lab.domain_validation import ValidationReport
from oncoprecision_lab.experiments.manifest import (
    DatasetUse, EvaluationProtocol, ExperimentManifest, OptimizationInput)
from oncoprecision_lab.foundation.enums import (
    Check, CodeState, Laterality, Pathway, RestrictionCode, Split, Task, UseRole, ViewPosition)
from oncoprecision_lab.integration.ports import ContextChannel, DetectorPort, EnginePort, EngineRequest, EngineResult

_ROLES = {Split.TRAIN: UseRole.OPTIMIZATION, Split.VALIDATION: UseRole.OPTIMIZATION, Split.TEST: UseRole.EVALUATION_SEALED}


@dataclass
class PipelineRun:
    results: dict[str, EngineResult]
    skipped: list[str]
    manifest: ExperimentManifest


class _Pipeline:
    PATHWAY: Pathway

    def __init__(self, *, router: Router, profile: DatasetSourceProfile, snapshot: DatasetSnapshot,
                 file_manifest: DatasetManifest, report: ValidationReport, config: Optional[Mapping[str, Any]] = None) -> None:
        self.router, self.profile, self.snap = router, profile, snapshot
        self.file_manifest, self.report, self.config = file_manifest, report, dict(config or {})
        self.ctx = ExperimentContext(self.PATHWAY)
        self.results: dict[str, EngineResult] = {}
        self.skipped: list[str] = []
        self._log: list[tuple[Task, tuple, tuple, EnginePort]] = []

    def _grouping_unit(self) -> str:
        ev = self.report.by_check().get(Check.PATIENT_IDENTITY)
        return "study" if ev is not None and ev.details.get("grouping_unit") == "study" else "patient"

    def _stage(self, task: Task, port: EnginePort, *, fit=(), tune=(), evaluate=(), image_splits=(),
               with_annotations=False, protocol_hash: Optional[str] = None, channel: str = "RAW",
               stratify=(), cohort_tag: Optional[str] = None, atlas=(), claims=()) -> EngineResult:
        ticket = self.router.authorize(profile=self.profile, release=self.snap.release, task=task,
                                       report=self.report, config=self.config)
        self.ctx.add_ticket(ticket)
        codes = {r.code for r in ticket.decision.restrictions}
        exclusions = ("unknown_anatomy",) if RestrictionCode.EXCLUDE_UNKNOWN_ANATOMY in codes else ()
        req = ExecutionRequest(
            dataset_id=self.snap.dataset_id, release=self.snap.release, task=task, config=self.config,
            report_physical_units=bool(self.config.get("report_physical_units", False)),
            datasets_mixed=tuple(self.config.get("datasets_mixed", (self.snap.dataset_id,))),
            atlas_dataset_ids=tuple(atlas), fit_splits=tuple(fit), tuning_splits=tuple(tune),
            evaluate_splits=tuple(evaluate), split_unit=self._grouping_unit(), split_origin=self.snap.split_origin(),
            unannotated_as_negative=bool(self.config.get("unannotated_as_negative", False)),
            claims=tuple(claims) or tuple(self.config.get("claims", ())), exclusions=exclusions,
            stratify_by=tuple(stratify), evaluation_protocol_hash=protocol_hash, cohort_tag=cohort_tag,
            dicom_conformance_audited=bool(self.config.get("dicom_conformance_audited", False)))
        ticket.enforce(req)
        images = self.snap.images_in(image_splits) if image_splits else list(self.snap.images.values())
        if exclusions:
            images = [i for i in images if i.laterality is not Laterality.UNKNOWN
                      and i.view in (ViewPosition.CC, ViewPosition.MLO)]
        ids = {i.canonical_id for i in images}
        anns = tuple(a for a in self.snap.annotations.values() if a.image_id in ids) if with_annotations else ()
        result = port.run(EngineRequest(task=task, dataset_id=self.snap.dataset_id, release=self.snap.release,
                                        images=tuple(images), annotations=anns, config=self.config,
                                        restrictions=ticket.decision.restrictions, channel=channel))
        self.results[f"{task.value}:{channel}" if channel != "RAW" else task.value] = result
        self._log.append((task, tuple(fit), tuple(tune), port))
        return result

    def build_manifest(self, *, experiment_id: str, code_commit: str, code_state: CodeState,
                       preprocessing_versions: Mapping[str, str], seeds: Mapping[str, int],
                       evaluation_protocol: Optional[EvaluationProtocol] = None) -> ExperimentManifest:
        inputs = []
        for task, fit, tune, _ in self._log:
            kind = "atlas" if task is Task.FCM else "training"
            inputs += [OptimizationInput(kind=kind, dataset_id=self.snap.dataset_id, split=s) for s in fit]
            inputs += [OptimizationInput(kind="hyperparameters", dataset_id=self.snap.dataset_id, split=s) for s in tune]
        return ExperimentManifest(
            experiment_id=experiment_id, pathway=self.PATHWAY, tasks=tuple(dict.fromkeys(t for t, *_ in self._log)),
            datasets=(DatasetUse.from_snapshot(self.snap, self.file_manifest, _ROLES),),
            optimization_inputs=tuple(dict.fromkeys(inputs)), code_commit=code_commit, code_state=code_state,
            engine_versions={p.name: p.version for *_, p in self._log}, preprocessing_versions=dict(preprocessing_versions),
            config=self.config, seeds=dict(seeds), evaluation_protocol=evaluation_protocol,
            artifacts=tuple(a for r in self.results.values() for a in r.artifacts),
            decision_hashes=tuple(t.decision.decision_hash for t in self.ctx.tickets))


class CharacterizationPipeline(_Pipeline):
    """Line I: AIME -> QC -> anatomy -> BCQE -> FCM -> NVCE -> MLLE on ONE dataset (atlas stays per dataset)."""
    PATHWAY = Pathway.CHARACTERIZATION
    STAGES = (Task.DICOM_AIME, Task.QC, Task.ANATOMY, Task.BCQE, Task.FCM, Task.NVCE, Task.MLLE)

    def run(self, ports: Mapping[Task, EnginePort], *, experiment_id: str, code_commit: str, code_state: CodeState,
            preprocessing_versions: Mapping[str, str], seeds: Mapping[str, int]) -> PipelineRun:
        for task in self.STAGES:
            port = ports.get(task)
            if port is None:
                self.skipped.append(task.value)
                continue
            if task is Task.FCM:
                self._stage(task, port, fit=(Split.TRAIN,), image_splits=(Split.TRAIN,), atlas=(self.snap.dataset_id,))
            else:
                self._stage(task, port)
        return PipelineRun(self.results, self.skipped, self.build_manifest(
            experiment_id=experiment_id, code_commit=code_commit, code_state=code_state,
            preprocessing_versions=preprocessing_versions, seeds=seeds))


class DetectionPipeline(_Pipeline):
    """Line II: full-field detection. RAW baseline and context channels are compared under one sealed protocol."""
    PATHWAY = Pathway.DETECTION

    def run(self, detectors: Mapping[ContextChannel, DetectorPort], *, protocol: EvaluationProtocol, experiment_id: str,
            code_commit: str, code_state: CodeState, preprocessing_versions: Mapping[str, str],
            seeds: Mapping[str, int]) -> PipelineRun:
        claims = ("radiologic_detection",)
        strata = ("manufacturer", "model", "institution_code")
        for ch, det in detectors.items():
            self._stage(Task.DETECTION_TRAIN, det, fit=(Split.TRAIN,), tune=(Split.VALIDATION,),
                        image_splits=(Split.TRAIN, Split.VALIDATION), with_annotations=True, channel=ch.value, claims=claims)
        for ch, det in detectors.items():
            self._stage(Task.DETECTION_EVAL, det, evaluate=(Split.TEST,), image_splits=(Split.TEST,),
                        with_annotations=True, protocol_hash=protocol.protocol_hash, stratify=strata,
                        channel=ch.value, claims=claims)
        return PipelineRun(self.results, self.skipped, self.build_manifest(
            experiment_id=experiment_id, code_commit=code_commit, code_state=code_state,
            preprocessing_versions=preprocessing_versions, seeds=seeds, evaluation_protocol=protocol))


class PathologyPipeline(_Pipeline):
    """Line III: image-pathology concordance on an isolated LBSCR_ONLY cohort."""
    PATHWAY = Pathway.PATHOLOGY

    def run(self, port: EnginePort, *, experiment_id: str, code_commit: str, code_state: CodeState,
            preprocessing_versions: Mapping[str, str], seeds: Mapping[str, int],
            protocol: EvaluationProtocol) -> PipelineRun:
        self._stage(Task.PATHOLOGY_CONCORDANCE, port, evaluate=(Split.TEST,), image_splits=(Split.TEST,),
                    protocol_hash=protocol.protocol_hash, cohort_tag="LBSCR_ONLY",
                    stratify=("manufacturer", "model", "institution_code"),
                    claims=tuple(self.config.get("claims", ("pathology_concordance",))))
        return PipelineRun(self.results, self.skipped, self.build_manifest(
            experiment_id=experiment_id, code_commit=code_commit, code_state=code_state,
            preprocessing_versions=preprocessing_versions, seeds=seeds, evaluation_protocol=protocol))
