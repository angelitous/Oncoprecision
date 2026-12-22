from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from oncoprecision_lab.compatibility.decision import CompatibilityDecision
from oncoprecision_lab.compatibility.restrictions import ExecutionGuard, ExecutionRequest
from oncoprecision_lab.compatibility.source_task_matrix import CompatibilityEngine
from oncoprecision_lab.dataset_registry.manifests import DatasetSourceProfile
from oncoprecision_lab.foundation.enums import Decision, Pathway, Task
from oncoprecision_lab.foundation.errors import ContractError, TaskBlocked


@dataclass(frozen=True)
class ExecutionTicket:
    """Proof that (dataset, release, task, config) was evaluated and is not BLOCK."""
    decision: CompatibilityDecision

    @property
    def guard(self) -> ExecutionGuard:
        return ExecutionGuard(self.decision)

    def enforce(self, request: ExecutionRequest) -> None:
        self.guard.enforce(request)


class Router:
    def __init__(self, engine: Optional[CompatibilityEngine] = None) -> None:
        self.engine = engine or CompatibilityEngine()

    def authorize(self, *, profile: DatasetSourceProfile, release: str, task: Task, report,
                  config: Optional[Mapping[str, Any]] = None) -> ExecutionTicket:
        d = self.engine.evaluate(profile=profile, release=release, task=task,
                                 evidence=report.by_check() if report is not None else {}, config=config)
        if d.decision is Decision.BLOCK:
            raise TaskBlocked(d)
        return ExecutionTicket(d)


class ExperimentContext:
    """An experiment belongs to exactly one pathway: Lines I, II and III are never combined."""

    def __init__(self, pathway: Pathway) -> None:
        self.pathway = pathway
        self.tickets: list[ExecutionTicket] = []

    def add_ticket(self, ticket: ExecutionTicket) -> None:
        if ticket.decision.pathway is not self.pathway:
            raise ContractError(f"ticket for {ticket.decision.task} belongs to pathway "
                                f"{ticket.decision.pathway}, experiment is {self.pathway}")
        self.tickets.append(ticket)
