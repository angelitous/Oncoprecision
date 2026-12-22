from __future__ import annotations

from dataclasses import dataclass

from oncoprecision_lab.dataset_registry.manifests import DatasetSourceProfile
from oncoprecision_lab.experiments.manifest import ExperimentManifest
from oncoprecision_lab.foundation.enums import Severity
from oncoprecision_lab.foundation.findings import Finding


@dataclass(frozen=True)
class TransferStudy:
    """Fit on `source`, evaluate on `target`. Atlases/normalizations are never shared across domains."""
    source_dataset_id: str
    target_dataset_id: str


def check_transfer(study: TransferStudy, m: ExperimentManifest, profiles: dict[str, DatasetSourceProfile]) -> list[Finding]:
    out = []
    if study.source_dataset_id == study.target_dataset_id:
        out.append(Finding("SAME_DATASET", Severity.ERROR, "a transfer study needs two different datasets"))
    for o in m.optimization_inputs:
        if o.dataset_id == study.target_dataset_id:
            out.append(Finding("TARGET_USED_IN_OPTIMIZATION", Severity.ERROR, f"{o.kind} reads the target dataset"))
    s, t = profiles.get(study.source_dataset_id), profiles.get(study.target_dataset_id)
    if s and t and s.acquisition_type != t.acquisition_type:
        out.append(Finding("CROSS_ACQUISITION_TYPE", Severity.WARNING,
                           f"{s.acquisition_type.value} -> {t.acquisition_type.value}: differences are expected and "
                           "must be reported, not corrected away"))
    return out
