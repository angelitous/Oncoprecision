from __future__ import annotations

from dataclasses import dataclass

from oncoprecision_lab.compatibility.restrictions import Reason, Restriction
from oncoprecision_lab.foundation.enums import Decision, Pathway, Task


@dataclass(frozen=True, kw_only=True)
class CompatibilityDecision:
    """Decision for ONE exact (dataset, release, task, processing configuration)."""
    dataset_id: str
    release: str
    task: Task
    pathway: Pathway
    config_hash: str
    decision: Decision
    reasons: tuple[Reason, ...]
    restrictions: tuple[Restriction, ...]
    evidence_ids: tuple[str, ...]
    decision_hash: str
