"""Línea experimental III (LBSCR): linkage lesión–caja–espécimen–patología, reglas de etiqueta y aislamiento.

Cada enlace tiene evidencia, procedencia, certeza, estado de revisión e historial. Un resultado maligno solo
etiqueta la lesión con enlace VERIFICADO; benigno != control negativo; nada se propaga a otras lesiones/imágenes."""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Optional

from .contracts import ContractMixin
from .core import ContractViolation, FailClosed


class EntityType(str, enum.Enum):
    PATIENT = "PATIENT"
    STUDY = "STUDY"
    IMAGE = "IMAGE"
    FINDING_BOX = "FINDING_BOX"
    LESION = "LESION"
    PROCEDURE = "PROCEDURE"
    SPECIMEN = "SPECIMEN"
    REPORT = "REPORT"


CHAIN = (EntityType.PATIENT, EntityType.STUDY, EntityType.IMAGE, EntityType.FINDING_BOX, EntityType.LESION,
         EntityType.PROCEDURE, EntityType.SPECIMEN, EntityType.REPORT)
ALLOWED = {(CHAIN[i], CHAIN[i + 1]) for i in range(len(CHAIN) - 1)}


class LinkCertainty(enum.IntEnum):
    NONE = 0
    PROBABLE = 1
    SOURCE_ASSERTED = 2
    VERIFIED_EXACT = 3


class ReviewState(enum.IntEnum):
    UNREVIEWED = 0
    SINGLE_REVIEWED = 1
    DOUBLE_REVIEWED = 2
    ADJUDICATED = 3


class LabelState(str, enum.Enum):
    MALIGNANT_CONFIRMED = "MALIGNANT_CONFIRMED"
    BENIGN_CONCORDANT = "BENIGN_CONCORDANT"
    HIGH_RISK_OR_UPGRADE_PENDING = "HIGH_RISK_OR_UPGRADE_PENDING"
    INADEQUATE_SAMPLING = "INADEQUATE_SAMPLING"
    DISCORDANT = "DISCORDANT"
    INDETERMINATE = "INDETERMINATE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class LinkageEdge(ContractMixin):
    from_type: EntityType
    from_id: str
    to_type: EntityType
    to_id: str
    relation: str
    source_id: str
    evidence_ref: str
    evidence_hash: Optional[str]
    provenance: str
    certainty: LinkCertainty
    review_state: ReviewState
    adjudication_history: tuple = ()

    def validate(self):
        if (self.from_type, self.to_type) not in ALLOWED:
            raise ContractViolation(f"Enlace no permitido (la cadena no admite saltos): {self.from_type.value}->{self.to_type.value}")
        if not (self.evidence_ref and self.provenance):
            raise ContractViolation("Enlace sin evidencia o procedencia")
        if self.certainty >= LinkCertainty.SOURCE_ASSERTED and not self.evidence_hash:
            raise ContractViolation("Certeza ≥ SOURCE_ASSERTED exige hash/referencia verificable")
        return self


@dataclass(frozen=True)
class PathologyReport(ContractMixin):
    report_id: str
    specimen_id: str
    result_category: str                 # MALIGNANT | BENIGN | HIGH_RISK | INDETERMINATE
    sampling_adequate: Optional[bool]
    radpath_concordant: Optional[bool]
    followup_stable: Optional[bool]
    review_state: ReviewState
    evidence_ref: str
    notes: str = ""

    def validate(self):
        if self.result_category not in ("MALIGNANT", "BENIGN", "HIGH_RISK", "INDETERMINATE"):
            raise ContractViolation(f"Categoría desconocida: {self.result_category}")
        if self.notes and self.review_state is ReviewState.UNREVIEWED:
            raise ContractViolation("Texto libre sin estado de revisión")
        return self


@dataclass(frozen=True)
class LesionSpecimenConcordanceRecord(ContractMixin):
    lesion_id: str
    specimen_id: str
    report_id: str
    label: LabelState
    link_certainty: LinkCertainty
    review_state: ReviewState
    reasons: tuple
    provenance: str = "oncoprecision_lab.pathology"
    adjudication_history: tuple = ()


@dataclass
class LabelDecision:
    lesion_id: str
    label: LabelState
    reasons: list


class LinkageGraph:
    def __init__(self):
        self.edges: list = []
        self.reports: dict = {}

    def add_edge(self, e: LinkageEdge) -> None:
        e.validate()
        self.edges.append(e)

    def add_report(self, r: PathologyReport) -> None:
        self.reports[r.report_id] = r.validate()

    def _down(self, t: EntityType, i: str, min_certainty):
        return [e for e in self.edges if e.from_type is t and e.from_id == i and e.certainty >= min_certainty]

    def _incoming(self, t: EntityType, i: str):
        return [e for e in self.edges if e.to_type is t and e.to_id == i]

    def derive_label(self, lesion_id: str, min_certainty=LinkCertainty.VERIFIED_EXACT,
                     min_review=ReviewState.DOUBLE_REVIEWED, require_followup_for_benign=True) -> LabelDecision:
        reasons = []
        procs = self._down(EntityType.LESION, lesion_id, min_certainty)
        if not procs:
            return LabelDecision(lesion_id, LabelState.UNKNOWN, ["sin procedimiento enlazado con certeza suficiente"])
        outcomes = []
        for pe in procs:
            if pe.review_state < min_review:
                reasons.append(f"enlace lesión→procedimiento con revisión {pe.review_state.name} < {min_review.name}")
                continue
            for se in self._down(EntityType.PROCEDURE, pe.to_id, min_certainty):
                if se.review_state < min_review:
                    reasons.append("enlace procedimiento→espécimen sin revisión suficiente")
                    continue
                # un espécimen enlazado a >1 lesión es ambiguo: nadie hereda la etiqueta
                lesions_for_proc = {e.from_id for e in self._incoming(EntityType.PROCEDURE, pe.to_id)}
                lesions_for_spec = {pe2.from_id for pe2 in self.edges if pe2.to_type is EntityType.PROCEDURE and
                                    any(se2.from_id == pe2.to_id and se2.to_id == se.to_id for se2 in self.edges
                                        if se2.from_type is EntityType.PROCEDURE)}
                if len(lesions_for_proc | lesions_for_spec) > 1:
                    return LabelDecision(lesion_id, LabelState.UNKNOWN, ["espécimen/procedimiento ambiguo: enlazado a varias lesiones"])
                for re_ in self._down(EntityType.SPECIMEN, se.to_id, min_certainty):
                    rep = self.reports.get(re_.to_id)
                    if rep is None:
                        reasons.append("informe referenciado inexistente")
                        continue
                    if re_.review_state < min_review or rep.review_state < min_review:
                        reasons.append("informe sin revisión suficiente")
                        continue
                    outcomes.append(rep)
        if not outcomes:
            return LabelDecision(lesion_id, LabelState.UNKNOWN, reasons or ["cadena incompleta hasta el informe"])
        cats = {self._classify(o, require_followup_for_benign) for o in outcomes}
        if len(cats) > 1:
            return LabelDecision(lesion_id, LabelState.INDETERMINATE, ["informes discordantes para la misma lesión"])
        lab = cats.pop()
        return LabelDecision(lesion_id, lab, [f"informe {outcomes[0].report_id}: {outcomes[0].result_category}"])

    @staticmethod
    def _classify(rep: PathologyReport, require_followup: bool) -> LabelState:
        if rep.result_category == "MALIGNANT":
            return LabelState.MALIGNANT_CONFIRMED
        if rep.result_category == "HIGH_RISK":
            return LabelState.HIGH_RISK_OR_UPGRADE_PENDING
        if rep.result_category == "INDETERMINATE":
            return LabelState.INDETERMINATE
        # BENIGN: debe cumplir todo para ser control negativo
        if rep.sampling_adequate is False:
            return LabelState.INADEQUATE_SAMPLING
        if rep.radpath_concordant is False:
            return LabelState.DISCORDANT
        if rep.sampling_adequate is None or rep.radpath_concordant is None:
            return LabelState.INDETERMINATE
        if require_followup and rep.followup_stable is not True:
            return LabelState.INDETERMINATE
        return LabelState.BENIGN_CONCORDANT

    def image_level_label(self, *_a, **_k):
        raise FailClosed("Agregar etiquetas de lesión a imagen/paciente está prohibido (INV: sin propagación)")

    def census(self, lesion_ids: list) -> dict:
        out = {"n_lesions": len(lesion_ids), "labels": {}, "chain_complete_verified": 0}
        for l in lesion_ids:
            d = self.derive_label(l)
            out["labels"][d.label.value] = out["labels"].get(d.label.value, 0) + 1
            out["chain_complete_verified"] += d.label is not LabelState.UNKNOWN
        return out

    def concordance_records(self, lesion_ids: list) -> list:
        recs = []
        for l in lesion_ids:
            d = self.derive_label(l)
            recs.append(LesionSpecimenConcordanceRecord(l, "", "", d.label, LinkCertainty.VERIFIED_EXACT
                                                         if d.label is not LabelState.UNKNOWN else LinkCertainty.NONE,
                                                         ReviewState.DOUBLE_REVIEWED, tuple(d.reasons)))
        return recs


@dataclass
class CohortExport:
    """Cohorte LBSCR: propósito exclusivo; no puede alimentar detector/atlas/BCQE/umbrales."""
    lesions: list
    exclusions: list
    purpose: str = "LBSCR_ONLY"


def eligible_cohort(graph: LinkageGraph, lesion_ids: list) -> CohortExport:
    ok, ex = [], []
    for l in lesion_ids:
        d = graph.derive_label(l)
        (ok if d.label in (LabelState.MALIGNANT_CONFIRMED, LabelState.BENIGN_CONCORDANT) else ex).append(
            (l, d.label.value) if d.label in (LabelState.MALIGNANT_CONFIRMED, LabelState.BENIGN_CONCORDANT) else (l, d.label.value, d.reasons))
    return CohortExport(ok, ex)


def tag_items_for_lbscr(items: list) -> list:
    for it in items:
        it.purpose = "LBSCR_ONLY"
    return items
