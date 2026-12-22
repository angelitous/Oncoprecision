from __future__ import annotations

from dataclasses import dataclass

from oncoprecision_lab.experiments.manifest import ExperimentManifest
from oncoprecision_lab.foundation.enums import Severity, UseRole
from oncoprecision_lab.foundation.findings import Finding


@dataclass(frozen=True)
class ExternalEvaluationPlan:
    dataset_id: str
    release: str
    protocol_hash: str


def validate_plan(plan: ExternalEvaluationPlan, m: ExperimentManifest) -> list[Finding]:
    """An external dataset may only be evaluated on: never fitted, normalized, atlas-built or tuned on."""
    out = []
    use = next((u for u in m.datasets if u.dataset_id == plan.dataset_id and u.release == plan.release), None)
    if use is None:
        return [Finding("EXTERNAL_DATASET_NOT_DECLARED", Severity.ERROR, f"{plan.dataset_id}/{plan.release}")]
    if any(role is UseRole.OPTIMIZATION for role in use.split_roles.values()):
        out.append(Finding("EXTERNAL_DATASET_HAS_OPTIMIZATION_ROLE", Severity.ERROR, plan.dataset_id))
    if any(o.dataset_id == plan.dataset_id for o in m.optimization_inputs):
        out.append(Finding("EXTERNAL_DATASET_FEEDS_OPTIMIZATION", Severity.ERROR, plan.dataset_id))
    if not plan.protocol_hash or m.evaluation_protocol is None or m.evaluation_protocol.protocol_hash != plan.protocol_hash:
        out.append(Finding("PROTOCOL_NOT_FROZEN", Severity.ERROR, "evaluation protocol hash missing or different"))
    return out
