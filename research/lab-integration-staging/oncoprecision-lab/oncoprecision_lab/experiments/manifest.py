from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.compatibility.restrictions import config_hash
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest
from oncoprecision_lab.dataset_registry.versioning import CONTRACT_VERSION
from oncoprecision_lab.foundation.enums import CodeState, Pathway, Split, Task, UseRole
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import sha256_json
from oncoprecision_lab.foundation.serialization import to_jsonable


def split_hash(snap: DatasetSnapshot) -> str:
    return sha256_json({pid: (a.split, a.origin) for pid, a in sorted(snap.splits.items())})


@dataclass(frozen=True, kw_only=True)
class DatasetUse:
    dataset_id: str
    release: str
    manifest_hash: str
    snapshot_hash: str
    split_hash: str
    split_roles: dict[Split, UseRole]

    @classmethod
    def from_snapshot(cls, snap: DatasetSnapshot, manifest: DatasetManifest,
                      split_roles: Mapping[Split, UseRole]) -> "DatasetUse":
        return cls(dataset_id=snap.dataset_id, release=snap.release, manifest_hash=manifest.manifest_hash,
                   snapshot_hash=snap.content_hash(), split_hash=split_hash(snap), split_roles=dict(split_roles))


@dataclass(frozen=True, kw_only=True)
class OptimizationInput:
    """Anything that LEARNS from data: training, normalization statistics, atlas fit, hyper-parameter choice."""
    kind: str
    dataset_id: str
    split: Split


@dataclass(frozen=True, kw_only=True)
class ArtifactRecord:
    name: str
    sha256: str
    kind: str                       # checkpoint | features | atlas | report | measurements
    source_dataset_ids: tuple[str, ...]
    produced_by: Optional[Task] = None


@dataclass(frozen=True, kw_only=True)
class EvaluationProtocol:
    name: str
    protocol_hash: str
    metrics: tuple[str, ...]
    test_dataset_ids: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class ExperimentManifest:
    experiment_id: str
    pathway: Pathway
    tasks: tuple[Task, ...]
    datasets: tuple[DatasetUse, ...]
    optimization_inputs: tuple[OptimizationInput, ...] = ()
    code_commit: str
    code_state: CodeState
    engine_versions: dict[str, str]
    preprocessing_versions: dict[str, str]
    config: dict[str, Any] = field(default_factory=dict)
    seeds: dict[str, int] = field(default_factory=dict)
    evaluation_protocol: Optional[EvaluationProtocol] = None
    artifacts: tuple[ArtifactRecord, ...] = ()
    decision_hashes: tuple[str, ...] = ()
    contract_version: str = CONTRACT_VERSION
    config_hash: str = ""
    manifest_hash: str = ""

    def __post_init__(self) -> None:
        if not self.experiment_id:
            raise ContractError("experiment_id is required")
        if {t.pathway for t in self.tasks} - {self.pathway}:
            raise ContractError("tasks from different pathways cannot share one experiment")
        object.__setattr__(self, "config_hash", config_hash(self.config))
        body = {k: v for k, v in to_jsonable(self).items() if k != "manifest_hash"}
        object.__setattr__(self, "manifest_hash", sha256_json(body))

    def to_dict(self) -> dict[str, Any]:
        return to_jsonable(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ExperimentManifest":
        ev = d.get("evaluation_protocol")
        m = cls(
            experiment_id=d["experiment_id"], pathway=Pathway(d["pathway"]), tasks=tuple(Task(t) for t in d["tasks"]),
            datasets=tuple(DatasetUse(**{**u, "split_roles": {Split(k): UseRole(v) for k, v in u["split_roles"].items()}})
                           for u in d["datasets"]),
            optimization_inputs=tuple(OptimizationInput(kind=o["kind"], dataset_id=o["dataset_id"], split=Split(o["split"]))
                                      for o in d.get("optimization_inputs", ())),
            code_commit=d["code_commit"], code_state=CodeState(d["code_state"]),
            engine_versions=dict(d["engine_versions"]), preprocessing_versions=dict(d["preprocessing_versions"]),
            config=dict(d.get("config", {})), seeds={k: int(v) for k, v in d.get("seeds", {}).items()},
            evaluation_protocol=None if ev is None else EvaluationProtocol(
                name=ev["name"], protocol_hash=ev["protocol_hash"], metrics=tuple(ev["metrics"]),
                test_dataset_ids=tuple(ev["test_dataset_ids"])),
            artifacts=tuple(ArtifactRecord(name=a["name"], sha256=a["sha256"], kind=a["kind"],
                                           source_dataset_ids=tuple(a["source_dataset_ids"]),
                                           produced_by=Task(a["produced_by"]) if a.get("produced_by") else None)
                            for a in d.get("artifacts", ())),
            decision_hashes=tuple(d.get("decision_hashes", ())), contract_version=d.get("contract_version", CONTRACT_VERSION))
        if d.get("manifest_hash") and d["manifest_hash"] != m.manifest_hash:
            raise ContractError("manifest_hash does not match content (tampered or incomplete)")
        return m
