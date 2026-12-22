"""Stable ports through which EXISTING engines (QC, AIME, anatomy, BCQE, FCM, NVCE, MLLE, detector,
segmenter, experiment registry) are connected. This layer never re-implements them: you wrap each
real engine in a small class that satisfies `EnginePort`.

PROPOSED: the real engines' call signatures were not available when this layer was written."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

from oncoprecision_lab.canonical.annotation import AnnotationRecord
from oncoprecision_lab.canonical.image import ImageRecord
from oncoprecision_lab.compatibility.restrictions import Restriction
from oncoprecision_lab.experiments.manifest import ArtifactRecord, ExperimentManifest
from oncoprecision_lab.foundation.enums import _S, Task


class ContextChannel(_S):
    RAW = "RAW"
    A1_ANATOMY = "A1_ANATOMY"
    A2_PATTERNS = "A2_PATTERNS"
    A3_COMPOSITION = "A3_COMPOSITION"
    A4_COMBINED = "A4_COMBINED"


@dataclass(frozen=True)
class EngineRequest:
    task: Task
    dataset_id: str
    release: str
    images: tuple[ImageRecord, ...]
    annotations: tuple[AnnotationRecord, ...] = ()
    config: Mapping[str, Any] = field(default_factory=dict)
    restrictions: tuple[Restriction, ...] = ()
    channel: str = ContextChannel.RAW.value


@dataclass(frozen=True)
class EngineResult:
    task: Task
    engine_name: str
    engine_version: str
    artifacts: tuple[ArtifactRecord, ...] = ()
    summary: dict[str, Any] = field(default_factory=dict)
    abstentions: tuple[str, ...] = ()   # images the engine declined to measure (kept, never dropped silently)


@runtime_checkable
class EnginePort(Protocol):
    name: str
    version: str

    def run(self, request: EngineRequest) -> EngineResult: ...


@runtime_checkable
class DetectorPort(EnginePort, Protocol):
    """Full-field detector (Line II)."""


@runtime_checkable
class ExternalSegmenterPort(EnginePort, Protocol):
    """External segmenter used for ROI/contour validation."""


@runtime_checkable
class ExperimentRegistryPort(Protocol):
    def record(self, manifest: ExperimentManifest, results: Mapping[str, EngineResult]) -> str: ...
