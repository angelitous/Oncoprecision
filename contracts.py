"""Contratos versionados. Cada contrato: invariantes, validación fail-closed y hash de contenido.

Estos contratos son la capa de *reconciliación* con el repositorio real: donde ya exista
un contrato equivalente (spatial.py, catalog.py, Experiment Registry) este módulo debe
extenderse/adaptarse, no duplicarse (INV-07).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Optional

from .core import ContractViolation, canonical_json, sha256_json
import json


class ContractMixin:
    SCHEMA_VERSION = "1"

    def to_dict(self) -> dict:
        return json.loads(canonical_json(self))

    def content_hash(self) -> str:
        return sha256_json(self)

    def validate(self):  # pragma: no cover - sobrescrito
        return self


# ----------------------------------------------------------------------------- enums
class AnnotationStatus(str, enum.Enum):
    ANNOTATED = "ANNOTATED"
    KNOWN_NEGATIVE = "KNOWN_NEGATIVE"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class CoverageKind(str, enum.Enum):
    FULL_FIELD_ADJUDICATED = "FULL_FIELD_ADJUDICATED"
    POSITIVE_FINDINGS_ONLY = "POSITIVE_FINDINGS_ONLY"
    PARTIAL_FIELD = "PARTIAL_FIELD"
    UNKNOWN_COVERAGE = "UNKNOWN_COVERAGE"


class RouteState(str, enum.Enum):
    READY_FOR_TASK_ADAPTER = "READY_FOR_TASK_ADAPTER"
    EXPLORATORY_ONLY = "EXPLORATORY_ONLY"
    NEEDS_EVIDENCE = "NEEDS_EVIDENCE"
    BLOCKED = "BLOCKED"
    ABSTAIN = "ABSTAIN"


class PatientLinkage(str, enum.Enum):
    VERIFIED = "VERIFIED"
    STUDY_LEVEL_ONLY = "STUDY_LEVEL_ONLY"
    UNKNOWN = "UNKNOWN"


class ComparisonState(str, enum.Enum):
    AGREEMENT = "AGREEMENT"
    MAIN_ONLY = "MAIN_ONLY"
    EXPERIMENTAL_ONLY = "EXPERIMENTAL_ONLY"
    DISAGREEMENT = "DISAGREEMENT"
    REFERENCE_INCOMPLETE = "REFERENCE_INCOMPLETE"
    NOT_COMPARABLE = "NOT_COMPARABLE"
    PENDING_REVIEW = "PENDING_REVIEW"


class FeatureKind(str, enum.Enum):
    PHYSICAL = "PHYSICAL"       # medida física con calibración
    PROXY = "PROXY"             # estimador sobre imagen procesada (no es la magnitud física)
    DESCRIPTOR = "DESCRIPTOR"   # descriptor matemático sin interpretación física


# ----------------------------------------------------------------------------- cobertura
Rect = tuple  # (x0, y0, x1, y1) semiabierto, coordenadas de imagen original


@dataclass(frozen=True)
class BoxAnnotation(ContractMixin):
    image_id: str
    x0: float
    y0: float
    x1: float
    y1: float
    label: str = "finding"
    reader_id: str = "R1"
    source_id: str = ""

    def validate(self):
        if not (self.x1 > self.x0 and self.y1 > self.y0):
            raise ContractViolation(f"Caja degenerada en {self.image_id}")
        return self

    @property
    def center(self) -> tuple:
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)


@dataclass(frozen=True)
class AnnotationCoverageRecord(ContractMixin):
    image_id: str
    source_id: str
    image_status: AnnotationStatus
    coverage_kind: CoverageKind
    image_shape: tuple  # (H, W) en el marco original
    covered_rects: tuple = ()
    known_negative_evidence_ref: Optional[str] = None
    reader_ids: tuple = ()
    adjudicated: bool = False
    protocol_ref: Optional[str] = None

    def validate(self):
        H, W = self.image_shape
        ck, st = self.coverage_kind, self.image_status
        for r in self.covered_rects:
            x0, y0, x1, y1 = r
            if not (0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H):
                raise ContractViolation(f"Rect fuera de imagen: {r}")
        if ck is CoverageKind.FULL_FIELD_ADJUDICATED:
            if not (self.adjudicated and self.protocol_ref and self.reader_ids):
                raise ContractViolation("FULL_FIELD_ADJUDICATED exige adjudicación, protocolo y lectores")
            if st not in (AnnotationStatus.ANNOTATED, AnnotationStatus.KNOWN_NEGATIVE):
                raise ContractViolation("FULL_FIELD_ADJUDICATED solo con ANNOTATED o KNOWN_NEGATIVE")
            if self.covered_rects and tuple(self.covered_rects) != ((0, 0, W, H),):
                raise ContractViolation("FULL_FIELD_ADJUDICATED no admite rects parciales")
        elif ck is CoverageKind.POSITIVE_FINDINGS_ONLY:
            if st is AnnotationStatus.KNOWN_NEGATIVE:
                raise ContractViolation("POSITIVE_FINDINGS_ONLY no puede declarar KNOWN_NEGATIVE")
            if self.covered_rects:
                raise ContractViolation("POSITIVE_FINDINGS_ONLY no define área cubierta")
        elif ck is CoverageKind.PARTIAL_FIELD:
            if not self.covered_rects:
                raise ContractViolation("PARTIAL_FIELD exige covered_rects")
            if st is AnnotationStatus.KNOWN_NEGATIVE and not self.known_negative_evidence_ref:
                raise ContractViolation("KNOWN_NEGATIVE parcial exige evidencia explícita")
        elif ck is CoverageKind.UNKNOWN_COVERAGE:
            if st is AnnotationStatus.KNOWN_NEGATIVE:
                raise ContractViolation("UNKNOWN_COVERAGE no puede declarar KNOWN_NEGATIVE")
            if self.covered_rects:
                raise ContractViolation("UNKNOWN_COVERAGE no define área cubierta")
        return self


# ----------------------------------------------------------------------------- fuentes y rutas
@dataclass(frozen=True)
class SourceProfile(ContractMixin):
    source_id: str
    release: str
    domain: str
    rights_state: str            # VERIFIED | PENDING | UNKNOWN | DENIED
    aime_state: str              # ADMITTED | PENDING_REQUIRES_REVIEW | NOT_ACQUIRED | UNKNOWN
    patient_linkage: PatientLinkage
    annotation_semantics: tuple = ()
    notes: str = ""


@dataclass(frozen=True)
class TaskRouteManifest(ContractMixin):
    source_id: str
    source_release: str
    source_domain: str
    task_id: str
    pathway_id: str
    adapter_id: str
    adapter_version: str
    annotation_schema: str
    reference_standard: Optional[str]
    image_representation: Optional[str]
    aime_state: str
    rights_state: str
    patient_linkage: str
    split_hash: Optional[str]
    protocol_hash: Optional[str]
    coverage_kind: Optional[str]
    allowed_operations: tuple
    prohibited_operations: tuple
    gate_results: tuple            # ((gate, passed, detalle), ...)
    route_state: RouteState
    decision_reason: str
    provenance: str = "oncoprecision_lab.governance.route"

    def validate(self):
        if self.route_state is RouteState.READY_FOR_TASK_ADAPTER and not all(g[1] for g in self.gate_results):
            raise ContractViolation("READY con gates no superados")
        return self


# ----------------------------------------------------------------------------- features y atlas
@dataclass(frozen=True)
class FeatureRecord(ContractMixin):
    name: str
    version: str
    value: Optional[float]
    unit: str
    kind: FeatureKind
    method: str
    config_hash: str
    source_hash: str
    representation_hash: str
    domain: str
    region_id: str
    mask_hash: Optional[str]
    missing_reason: Optional[str] = None
    uncertainty: Optional[dict] = None
    applicability: str = ""
    ibsi_status: str = "NOT_VERIFIED"

    def validate(self):
        if self.value is None and not self.missing_reason:
            raise ContractViolation("Feature sin valor requiere missing_reason")
        if self.kind is FeatureKind.PHYSICAL and self.unit in ("", "px", "arbitrary"):
            raise ContractViolation("Feature PHYSICAL requiere unidad física")
        return self


@dataclass(frozen=True)
class PatternAtlasManifest(ContractMixin):
    atlas_id: str
    method: str
    feature_space: tuple
    config: dict
    scaling: dict
    seeds: tuple
    cluster_order_policy: str
    source_id: str
    domain: str
    representation_id: str
    training_cohort_hash: str
    n_train_patients: int
    reference_status: str          # NONE | ALIGNED_TO_REFERENCE:<ref>
    stability: dict
    version: str
    centers_hash: str

    def validate(self):
        if self.n_train_patients < 1:
            raise ContractViolation("Atlas sin pacientes de entrenamiento")
        if not self.domain or not self.representation_id or not self.source_id:
            raise ContractViolation("Atlas sin alcance explícito (fuente/dominio/representación)")
        return self


@dataclass(frozen=True)
class ImageCharacterizationBundle(ContractMixin):
    image_id: str
    source_id: str
    domain: str
    representation: dict
    acquisition_profile: dict
    qc: dict
    anatomy: dict
    pattern_maps: tuple
    bcqe: dict
    features: tuple
    measurements: tuple
    uncertainty: dict
    versions: dict
    reference_status: str
    limitations: tuple
    coordinate_frame: dict
    hashes: dict

    def validate(self):
        if not self.limitations:
            raise ContractViolation("Bundle sin limitaciones declaradas")
        if "embedding" in canonical_json(self).lower():
            raise ContractViolation("Bundle no admite embeddings opacos")
        if not self.hashes.get("source"):
            raise ContractViolation("Bundle sin hash de fuente")
        return self


@dataclass(frozen=True)
class EvidenceComparisonRecord(ContractMixin):
    comparison_id: str
    image_id: str
    state: ComparisonState
    coordinate_frame_hash: str
    main_ref: Optional[dict]
    reference_ref: Optional[dict]
    experimental_ref: Optional[dict]
    coverage_kind: str
    reasons: tuple = ()
    reviewer: Optional[str] = None
