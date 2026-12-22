"""Gobernanza: perfiles de fuente, compatibilidad tarea–fuente, routing fail-closed (TISIA),
protocolo congelado (SAP) y test sellado.

Reconciliación con el repo real (INV-07): `DEFAULT_SOURCE_PROFILES` y `COMPAT` deben leerse de
`datasets/data/dataset_source_profiles.json` y `task_dataset_compatibility.json` cuando se integre.
Contenido de este módulo = DECLARADO en el inventario del proyecto, no verificado en el repositorio.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from typing import Optional

from .contracts import (ContractMixin, CoverageKind, PatientLinkage, RouteState, SourceProfile,
                        TaskRouteManifest)
from .core import ContractViolation, FailClosed, SealedTestViolation, canonical_json

# ------------------------------------------------------------------ tareas
CHAR_EXPLORATORY = "CHAR_EXPLORATORY"
BCQE_DENSITY_AGREEMENT = "BCQE_DENSITY_AGREEMENT"
BCQE_UNSUPERVISED = "BCQE_UNSUPERVISED"
ANATOMY_SEG = "ANATOMY_SEG"
ANATOMY_CONTAINMENT_BOXES = "ANATOMY_CONTAINMENT_BOXES"
TISSUE_SEG = "TISSUE_SEG"
DETECTION_FULL_FIELD = "DETECTION_FULL_FIELD"
DETECTION_GUIDED = "DETECTION_GUIDED"
LESION_SEG = "LESION_SEG"
LBSCR = "LBSCR"
PHYSICS_QA = "PHYSICS_QA"
NVCE_STABILITY = "NVCE_STABILITY"
MALIGNANCY_CLASSIFICATION = "MALIGNANCY_CLASSIFICATION"

ALL_TASKS = (CHAR_EXPLORATORY, BCQE_DENSITY_AGREEMENT, BCQE_UNSUPERVISED, ANATOMY_SEG,
             ANATOMY_CONTAINMENT_BOXES, TISSUE_SEG, DETECTION_FULL_FIELD, DETECTION_GUIDED,
             LESION_SEG, LBSCR, PHYSICS_QA, NVCE_STABILITY, MALIGNANCY_CLASSIFICATION)

# ------------------------------------------------------------------ fuentes (DECLARADO)
MAMMO_MX, VINDR, CBIS, INBREAST, LOCAL_MASKS, PHANTOM = (
    "mammo-mx-17740027", "vindr-mammo", "cbis-ddsm", "inbreast", "local-expert-mask-cohort",
    "phantom-repeat-blocks")

DEFAULT_SOURCE_PROFILES = {
    MAMMO_MX: SourceProfile(MAMMO_MX, "17740027", "MEXICAN_NATIVE_2D_DICOM_FFDM", "PENDING",
                            "PENDING_REQUIRES_REVIEW", PatientLinkage.UNKNOWN,
                            ("reader_density_D1_D4", "reader_assessment_B0_B6", "biopsy_subset"),
                            "Adquisición metadata-only; revisión de privacidad abierta."),
    VINDR: SourceProfile(VINDR, "1.0.0", "NATIVE_2D_FFDM_FOUR_VIEW", "UNKNOWN", "NOT_ACQUIRED",
                         PatientLinkage.STUDY_LEVEL_ONLY, ("reader_boxes", "birads"),
                         "Study/exam IDs no acreditan identidad longitudinal de paciente."),
    CBIS: SourceProfile(CBIS, "1", "DIGITIZED_FILM_MAMMOGRAPHY", "UNKNOWN", "NOT_ACQUIRED",
                        PatientLinkage.UNKNOWN, ("roi_masks_broad", "pathology_per_lesion"),
                        "Película digitalizada: dominio separado."),
    INBREAST: SourceProfile(INBREAST, "1", "NATIVE_2D_FFDM", "PENDING", "NOT_ACQUIRED",
                            PatientLinkage.UNKNOWN, ("xml_contours",),
                            "Derechos escritos y auditoría XML pendientes."),
    LOCAL_MASKS: SourceProfile(LOCAL_MASKS, "0", "LOCAL_INSTITUTIONAL_FFDM", "PENDING", "NOT_ACQUIRED",
                               PatientLinkage.UNKNOWN,
                               ("whole_breast_mask", "pectoral_mask", "tissue_mask", "lesion_contour"),
                               "Cohorte experta candidata; no adquirida."),
    PHANTOM: SourceProfile(PHANTOM, "0", "PHANTOM_QA", "UNKNOWN", "NOT_ACQUIRED", PatientLinkage.UNKNOWN,
                           ("repeat_blocks",), "Fuente de QA física; no es mama."),
}

# ------------------------------------------------------------------ compatibilidad
PROHIBITED, CONDITIONAL, CANDIDATE = "PROHIBITED", "CONDITIONAL", "CANDIDATE"

COMPAT = {
    (MAMMO_MX, CHAR_EXPLORATORY): (CONDITIONAL, "Exploratorio hasta cerrar privacidad/linkage"),
    (MAMMO_MX, BCQE_DENSITY_AGREEMENT): (CANDIDATE, "Densidad reportada por lector (ordinal), no máscara"),
    (MAMMO_MX, BCQE_UNSUPERVISED): (CANDIDATE, "Composición no supervisada; clusters sin identidad tisular"),
    (MAMMO_MX, LBSCR): (CONDITIONAL, "Solo subconjunto biopsiado con linkage lesión–espécimen"),
    (VINDR, CHAR_EXPLORATORY): (CONDITIONAL, "Sujeto al DUA vigente"),
    (VINDR, ANATOMY_CONTAINMENT_BOXES): (CANDIDATE, "Prueba de contención con cajas de lectores (necesaria, no suficiente)"),
    (VINDR, DETECTION_FULL_FIELD): (CANDIDATE, "Cajas de lectores; cobertura por declarar"),
    (VINDR, DETECTION_GUIDED): (CONDITIONAL, "Requiere canales de Línea I elegibles"),
    (CBIS, CHAR_EXPLORATORY): (CONDITIONAL, "Dominio digitalizado, separado"),
    (CBIS, DETECTION_FULL_FIELD): (CONDITIONAL, "Película digitalizada; no mezclar con FFDM"),
    (CBIS, LESION_SEG): (CONDITIONAL, "Anotación amplia, no contorno exacto"),
    (CBIS, LBSCR): (CONDITIONAL, "Subconjuntos con correspondencia exacta"),
    (INBREAST, CHAR_EXPLORATORY): (CONDITIONAL, "Derechos pendientes"),
    (INBREAST, DETECTION_FULL_FIELD): (CONDITIONAL, "Derechos y auditoría XML pendientes"),
    (INBREAST, LESION_SEG): (CONDITIONAL, "Derechos y auditoría XML pendientes"),
    (LOCAL_MASKS, CHAR_EXPLORATORY): (CANDIDATE, "Tras adquisición/aprobación"),
    (LOCAL_MASKS, ANATOMY_SEG): (CANDIDATE, "Referencia experta anatómica"),
    (LOCAL_MASKS, TISSUE_SEG): (CANDIDATE, "Referencia experta tisular (B3)"),
    (LOCAL_MASKS, LESION_SEG): (CANDIDATE, "Contornos expertos"),
    (LOCAL_MASKS, DETECTION_FULL_FIELD): (CONDITIONAL, "Solo con regla documentada contorno->caja"),
    (LOCAL_MASKS, BCQE_UNSUPERVISED): (CANDIDATE, "Comparación no supervisada vs máscaras"),
    (PHANTOM, PHYSICS_QA): (CANDIDATE, "QA física"),
    (PHANTOM, NVCE_STABILITY): (CANDIDATE, "Repetibilidad de features"),
    (PHANTOM, CHAR_EXPLORATORY): (CANDIDATE, "Solo para validar proxies (ruido/frecuencia/features)"),
}

# Gates por tarea: (obligatorios, blandos, tipo de referencia requerida, ops permitidas, ops prohibidas)
COMMON_PROHIBITED = ("share_scaler_across_sources", "share_fcm_centroids_across_sources",
                     "share_embeddings_across_sources", "merge_sources_by_label_name",
                     "treat_unannotated_as_negative", "use_sealed_test_for_tuning")

TASK_SPEC = {
    CHAR_EXPLORATORY: (("rights", "aime"), ("patient_linkage",), None, ("characterize",), ()),
    BCQE_UNSUPERVISED: (("rights", "aime", "exploratory_opt_in"), ("patient_linkage",), None,
                        ("fit_pattern_atlas_train_only",), ("name_clusters_as_tissue",)),
    BCQE_DENSITY_AGREEMENT: (("rights", "aime", "patient_linkage", "split", "protocol", "reference"), (),
                             "reader_density_ordinal", ("fit_thresholds_train_only", "evaluate_agreement"),
                             ("treat_density_as_mask",)),
    ANATOMY_SEG: (("rights", "aime", "patient_linkage", "split", "protocol", "reference"), (),
                  "whole_breast_mask|pectoral_mask", ("train_supervised", "evaluate_dice"), ("use_box_as_mask",)),
    ANATOMY_CONTAINMENT_BOXES: (("rights", "aime"), (), "reader_boxes", ("measure_box_containment",),
                                ("claim_anatomy_validated",)),
    TISSUE_SEG: (("rights", "aime", "patient_linkage", "split", "protocol", "reference"), (),
                 "tissue_mask", ("train_supervised", "evaluate_dice"),
                 ("use_density_category_as_mask",)),
    DETECTION_FULL_FIELD: (("rights", "aime", "patient_linkage", "split", "protocol", "reference", "coverage"),
                           (), "reader_boxes", ("train_full_field", "evaluate_sensitivity"),
                           ("restrict_input_to_roi", "use_box_as_contour")),
    DETECTION_GUIDED: (("rights", "aime", "patient_linkage", "split", "protocol", "reference", "coverage",
                        "aux_channels_eligible"), (), "reader_boxes",
                       ("train_full_field_with_aux", "evaluate_sensitivity", "fallback_to_raw"),
                       ("restrict_input_to_roi", "use_box_as_contour")),
    LESION_SEG: (("rights", "aime", "patient_linkage", "split", "protocol", "reference"), (),
                 "lesion_contour", ("train_supervised", "evaluate_dice"), ("use_box_as_contour",)),
    LBSCR: (("rights", "aime", "pathology_linkage_audited"), (), "pathology_linkage",
            ("link_lesion_specimen", "describe_concordance"),
            ("feed_detector", "feed_pattern_atlas", "feed_bcqe", "propagate_label_to_other_lesions")),
    PHYSICS_QA: (("aime",), (), "repeat_blocks", ("measure_qa",), ("train_lesion_detector",)),
    NVCE_STABILITY: (("aime",), (), "repeat_blocks", ("icc_cv_repeatability",),
                     ("train_lesion_detector", "train_malignancy")),
    MALIGNANCY_CLASSIFICATION: (("rights", "aime", "patient_linkage", "split", "protocol", "reference",
                                 "pathology_linkage_audited"), (), "audited_pathology_cohort",
                                ("train_dedicated_protocol",),
                                ("use_birads_as_pathology", "use_reader_box_as_malignancy")),
}

ADAPTERS = {
    CHAR_EXPLORATORY: "oncoprecision_lab.pipeline.characterize_image",
    BCQE_UNSUPERVISED: "oncoprecision_lab.composition.bcqe",
    BCQE_DENSITY_AGREEMENT: "oncoprecision_lab.composition.density_agreement",
    ANATOMY_SEG: "oncoprecision_lab.anatomy", ANATOMY_CONTAINMENT_BOXES: "oncoprecision_lab.anatomy.box_containment",
    TISSUE_SEG: "oncoprecision_lab.composition.bcqe_b3", DETECTION_FULL_FIELD: "oncoprecision_lab.detection",
    DETECTION_GUIDED: "oncoprecision_lab.detection", LESION_SEG: "oncoprecision_lab.supervised",
    LBSCR: "oncoprecision_lab.pathology", PHYSICS_QA: "oncoprecision_lab.stability",
    NVCE_STABILITY: "oncoprecision_lab.stability", MALIGNANCY_CLASSIFICATION: "NONE",
}


@dataclass
class RouteEvidence:
    """Evidencia de ejecución aportada por quien lanza el run. Los None caen al perfil de la fuente."""
    rights_state: Optional[str] = None
    aime_state: Optional[str] = None
    patient_linkage: Optional[PatientLinkage] = None
    split_hash: Optional[str] = None
    protocol_hash: Optional[str] = None
    reference_kind: Optional[str] = None
    coverage_kind: Optional[CoverageKind] = None
    representation_id: Optional[str] = None
    requested_domain: Optional[str] = None
    exploratory_opt_in: bool = False
    aux_channels_eligible: bool = False
    pathology_linkage_audited: bool = False


def _gate(name: str, ev: RouteEvidence, prof: SourceProfile, spec_ref: Optional[str]):
    rights = ev.rights_state or prof.rights_state
    aime = ev.aime_state or prof.aime_state
    link = ev.patient_linkage or prof.patient_linkage
    if name == "rights":
        return rights == "VERIFIED", f"rights={rights}"
    if name == "aime":
        return aime == "ADMITTED", f"aime={aime}"
    if name == "patient_linkage":
        return link is PatientLinkage.VERIFIED, f"linkage={link.value}"
    if name == "split":
        return bool(ev.split_hash), "split_hash presente" if ev.split_hash else "sin split_hash"
    if name == "protocol":
        return bool(ev.protocol_hash), "protocol_hash presente" if ev.protocol_hash else "sin protocol_hash"
    if name == "reference":
        ok = bool(ev.reference_kind) and ev.reference_kind in (spec_ref or "").split("|")
        return ok, f"reference={ev.reference_kind} requerida={spec_ref}"
    if name == "coverage":
        return ev.coverage_kind is not None, f"coverage={ev.coverage_kind.value if ev.coverage_kind else None}"
    if name == "exploratory_opt_in":
        return bool(ev.exploratory_opt_in), "opt-in explícito" if ev.exploratory_opt_in else "sin opt-in"
    if name == "aux_channels_eligible":
        return bool(ev.aux_channels_eligible), "canales de Línea I elegibles" if ev.aux_channels_eligible else "canales no elegibles"
    if name == "pathology_linkage_audited":
        return bool(ev.pathology_linkage_audited), "linkage auditado" if ev.pathology_linkage_audited else "linkage sin auditar"
    raise ContractViolation(f"Gate desconocido: {name}")


def _coverage_ops(task: str, cov: Optional[CoverageKind]):
    allowed, prohibited = [], []
    if task in (DETECTION_FULL_FIELD, DETECTION_GUIDED):
        if cov is CoverageKind.FULL_FIELD_ADJUDICATED:
            allowed += ["train_background_supervision", "evaluate_fp_per_image"]
        elif cov is CoverageKind.PARTIAL_FIELD:
            allowed += ["train_background_supervision_inside_covered_area", "evaluate_fp_inside_covered_area"]
            prohibited += ["evaluate_fp_per_image_global"]
        else:
            allowed += ["train_with_ignore_outside_boxes"]
            prohibited += ["background_supervision", "evaluate_fp_per_image"]
    return allowed, prohibited


def route(source_id: str, task_id: str, evidence: Optional[RouteEvidence] = None,
          profiles: Optional[dict] = None, compat_table: Optional[dict] = None) -> TaskRouteManifest:
    """Decisión determinista y fail-closed de elegibilidad fuente×tarea."""
    ev = evidence or RouteEvidence()
    profiles = profiles or DEFAULT_SOURCE_PROFILES
    prof = profiles.get(source_id)
    spec = TASK_SPEC.get(task_id)

    def manifest(state, reason, gates=(), allowed=(), prohibited=()):
        p = prof or SourceProfile(source_id, "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", PatientLinkage.UNKNOWN)
        return TaskRouteManifest(
            source_id=source_id, source_release=p.release, source_domain=p.domain, task_id=task_id,
            pathway_id=f"{source_id}::{task_id}", adapter_id=ADAPTERS.get(task_id, "UNKNOWN"),
            adapter_version="0.1.0", annotation_schema=",".join(p.annotation_semantics),
            reference_standard=ev.reference_kind, image_representation=ev.representation_id,
            aime_state=ev.aime_state or p.aime_state, rights_state=ev.rights_state or p.rights_state,
            patient_linkage=(ev.patient_linkage or p.patient_linkage).value, split_hash=ev.split_hash,
            protocol_hash=ev.protocol_hash, coverage_kind=ev.coverage_kind.value if ev.coverage_kind else None,
            allowed_operations=tuple(allowed), prohibited_operations=tuple(prohibited) + COMMON_PROHIBITED,
            gate_results=tuple(gates), route_state=state, decision_reason=reason).validate()

    if prof is None or spec is None:
        return manifest(RouteState.BLOCKED, "fuente o tarea no registrada (fail-closed)")
    if ev.requested_domain and ev.requested_domain != prof.domain:
        return manifest(RouteState.ABSTAIN, f"dominio solicitado {ev.requested_domain} != {prof.domain}")
    compat = (compat_table if compat_table is not None else COMPAT).get((source_id, task_id))
    if task_id == MALIGNANCY_CLASSIFICATION:
        compat = (CONDITIONAL, "Solo con cohorte de patología auditada y protocolo propio")
    if compat is None or compat[0] == PROHIBITED:
        why = compat[1] if compat else "par fuente×tarea no autorizado"
        return manifest(RouteState.BLOCKED, f"incompatible: {why}")
    required, soft, ref_kind, allowed_ops, prohibited_ops = spec
    gates = []
    for g in required:
        ok, detail = _gate(g, ev, prof, ref_kind)
        gates.append((g, ok, detail))
    soft_gates = []
    for g in soft:
        ok, detail = _gate(g, ev, prof, ref_kind)
        soft_gates.append((g, ok, detail))
    cov_allowed, cov_prohibited = _coverage_ops(task_id, ev.coverage_kind)
    allowed = tuple(allowed_ops) + tuple(cov_allowed)
    prohibited = tuple(prohibited_ops) + tuple(cov_prohibited)
    failed = [g for g, ok, _ in gates if not ok]
    rights = ev.rights_state or prof.rights_state
    if rights == "DENIED":
        return manifest(RouteState.BLOCKED, "derechos DENIED", gates, (), prohibited)
    if failed:
        if task_id == MALIGNANCY_CLASSIFICATION:
            return manifest(RouteState.BLOCKED, "malignidad bloqueada: " + ",".join(failed), gates, (), prohibited)
        return manifest(RouteState.NEEDS_EVIDENCE, "faltan gates: " + ",".join(sorted(failed)), gates, (), prohibited)
    soft_failed = [g for g, ok, _ in soft_gates if not ok]
    all_gates = tuple(gates) + tuple(soft_gates)
    if soft_failed:
        return manifest(RouteState.EXPLORATORY_ONLY, "solo exploratorio: " + ",".join(sorted(soft_failed)),
                        all_gates, ("characterize_descriptive_only",) if task_id == CHAR_EXPLORATORY else allowed_ops,
                        prohibited)
    return manifest(RouteState.READY_FOR_TASK_ADAPTER, "todos los gates superados", all_gates, allowed, prohibited)


def assert_single_source(*source_ids: str) -> None:
    if len(set(source_ids)) > 1:
        raise FailClosed(f"Run con múltiples fuentes sin ADR de armonización: {sorted(set(source_ids))}")


def require_ready(manifest: TaskRouteManifest, operation: str) -> None:
    """Guardia para adaptadores: se ejecuta solo si la ruta está READY y la operación está permitida."""
    if manifest.route_state is not RouteState.READY_FOR_TASK_ADAPTER:
        raise FailClosed(f"Ruta {manifest.pathway_id} en estado {manifest.route_state.value}: {manifest.decision_reason}")
    if operation in manifest.prohibited_operations:
        raise FailClosed(f"Operación prohibida: {operation}")
    if operation not in manifest.allowed_operations:
        raise FailClosed(f"Operación no autorizada por la ruta: {operation}")


# ------------------------------------------------------------------ protocolo congelado y test sellado
@dataclass(frozen=True)
class Protocol(ContractMixin):
    protocol_id: str
    task_id: str
    source_id: str
    source_release: str
    reference_standard: str
    split_hash: str
    endpoints: tuple
    operating_points: tuple          # p. ej. FP/imagen
    hit_criterion: str               # p. ej. "center_in_box" | "iou>=0.3"
    contrasts: tuple                 # contrastes pre-especificados
    seeds: tuple
    thresholds: dict = field(default_factory=dict)
    version: str = "1"

    def validate(self):
        if not self.endpoints or not self.hit_criterion:
            raise ContractViolation("Protocolo sin endpoints o criterio de acierto")
        if not self.seeds:
            raise ContractViolation("Protocolo sin semillas")
        return self


class SealedAccess:
    def __init__(self, protocol_hash: str, requester: str, purpose: str):
        self.protocol_hash, self.requester, self.purpose = protocol_hash, requester, purpose


class SealedTestRegistry:
    """Un uso del test por versión (hash) de protocolo; todo acceso queda registrado."""

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS access(protocol_hash TEXT PRIMARY KEY, requester TEXT,"
                        " purpose TEXT, ts REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS denied(protocol_hash TEXT, requester TEXT, reason TEXT, ts REAL)")
        self.db.commit()

    def open_test(self, protocol: Protocol, requester: str, purpose: str = "FINAL_EVALUATION") -> SealedAccess:
        protocol.validate()
        h = protocol.content_hash()
        if purpose != "FINAL_EVALUATION":
            self._deny(h, requester, f"propósito no permitido: {purpose}")
            raise SealedTestViolation(f"Propósito no permitido para el test sellado: {purpose}")
        row = self.db.execute("SELECT requester FROM access WHERE protocol_hash=?", (h,)).fetchone()
        if row:
            self._deny(h, requester, "ya abierto para este protocolo")
            raise SealedTestViolation("Test sellado ya utilizado para esta versión de protocolo; "
                                      "cambia de versión + nuevo comparador + evaluación independiente")
        self.db.execute("INSERT INTO access VALUES(?,?,?,?)", (h, requester, purpose, time.time()))
        self.db.commit()
        return SealedAccess(h, requester, purpose)

    def _deny(self, h, requester, reason):
        self.db.execute("INSERT INTO denied VALUES(?,?,?,?)", (h, requester, reason, time.time()))
        self.db.commit()

    def denied_log(self) -> list:
        return self.db.execute("SELECT protocol_hash,requester,reason FROM denied").fetchall()
