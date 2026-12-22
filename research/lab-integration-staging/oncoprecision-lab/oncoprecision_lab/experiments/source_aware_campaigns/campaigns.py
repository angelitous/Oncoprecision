"""Campaign templates: ordered stages per pathway. A campaign is a PLAN; every stage still needs its
own ExecutionTicket, and the three pathways are never combined."""
from __future__ import annotations

from dataclasses import dataclass

from oncoprecision_lab.foundation.enums import Pathway, Task
from oncoprecision_lab.foundation.errors import ContractError


@dataclass(frozen=True)
class CampaignPlan:
    name: str
    dataset_id: str
    pathway: Pathway
    stages: tuple[Task, ...]
    note: str = ""

    def __post_init__(self) -> None:
        if {t.pathway for t in self.stages} - {self.pathway}:
            raise ContractError("stages must belong to the campaign pathway")


def characterization_campaign(dataset_id: str) -> CampaignPlan:
    return CampaignPlan("characterization", dataset_id, Pathway.CHARACTERIZATION,
                        (Task.DICOM_AIME, Task.QC, Task.ANATOMY, Task.BCQE, Task.FCM, Task.NVCE, Task.MLLE),
                        "atlas fitted per dataset on TRAIN only")


def detection_campaign(dataset_id: str) -> CampaignPlan:
    return CampaignPlan("detection", dataset_id, Pathway.DETECTION, (Task.DETECTION_TRAIN, Task.DETECTION_EVAL),
                        "raw baseline first, then context channels; test split sealed")


def pathology_campaign(dataset_id: str) -> CampaignPlan:
    return CampaignPlan("pathology", dataset_id, Pathway.PATHOLOGY, (Task.PATHOLOGY_CONCORDANCE,),
                        "LBSCR_ONLY cohort; linkage must be audited")


def assert_isolated(plans: list[CampaignPlan]) -> None:
    """Two campaigns of different pathways must be run as separate experiments."""
    seen = {}
    for p in plans:
        seen.setdefault(p.pathway, []).append(p.name)
    if len(seen) > 1:
        raise ContractError(f"pathways {sorted(k.value for k in seen)} must run as separate experiments")
