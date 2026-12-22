"""Anotaciones espaciales, cobertura y mapas de supervisión (INV-03: UNKNOWN != negativo)."""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .contracts import (AnnotationCoverageRecord, AnnotationStatus, BoxAnnotation,
                        ContractMixin, CoverageKind)
from .core import ContractViolation


def rects_mask(shape: tuple, rects: Iterable[tuple]) -> np.ndarray:
    H, W = shape
    m = np.zeros((H, W), dtype=bool)
    for x0, y0, x1, y1 in rects:
        m[int(max(0, np.floor(y0))):int(min(H, np.ceil(y1))), int(max(0, np.floor(x0))):int(min(W, np.ceil(x1)))] = True
    return m


def box_mask(shape: tuple, boxes: Iterable[BoxAnnotation]) -> np.ndarray:
    return rects_mask(shape, [(b.x0, b.y0, b.x1, b.y1) for b in boxes])


def covered_mask(rec: AnnotationCoverageRecord) -> np.ndarray:
    """Área donde la referencia *evaluó* ausencia de hallazgos (más allá de las propias cajas)."""
    H, W = rec.image_shape
    if rec.coverage_kind is CoverageKind.FULL_FIELD_ADJUDICATED:
        return np.ones((H, W), dtype=bool)
    if rec.coverage_kind is CoverageKind.PARTIAL_FIELD:
        return rects_mask((H, W), rec.covered_rects)
    return np.zeros((H, W), dtype=bool)


def supervision_map(rec: AnnotationCoverageRecord, boxes: list) -> np.ndarray:
    """int8: 1 = positivo, 0 = negativo conocido, -1 = IGNORAR (no entra a la pérdida).

    Una región sin cobertura declarada jamás se convierte en background.
    """
    rec.validate()
    H, W = rec.image_shape
    sup = np.full((H, W), -1, dtype=np.int8)
    pos = box_mask((H, W), boxes)
    if rec.image_status in (AnnotationStatus.ANNOTATED, AnnotationStatus.KNOWN_NEGATIVE):
        neg = covered_mask(rec) & ~pos
        sup[neg] = 0
    sup[pos] = 1
    return sup


def fp_eligible_mask(rec: AnnotationCoverageRecord) -> np.ndarray:
    """Dónde puede contarse un falso positivo con validez (región con cobertura de referencia)."""
    rec.validate()
    if rec.image_status not in (AnnotationStatus.ANNOTATED, AnnotationStatus.KNOWN_NEGATIVE):
        return np.zeros(rec.image_shape, dtype=bool)
    return covered_mask(rec)


# ---------------------------------------------------------------- máscaras (contratos separados)
class MaskTarget(str, enum.Enum):
    WHOLE_BREAST = "WHOLE_BREAST"
    PECTORAL = "PECTORAL"
    TISSUE = "TISSUE"
    LESION_CONTOUR = "LESION_CONTOUR"
    VALID_PIXELS = "VALID_PIXELS"


@dataclass(frozen=True)
class MaskAnnotation(ContractMixin):
    image_id: str
    target: MaskTarget
    mask: np.ndarray
    class_dictionary: tuple      # ((id, nombre), ...)
    protocol_ref: str
    reader_ids: tuple

    def validate(self):
        if self.mask.ndim != 2:
            raise ContractViolation("La máscara debe ser 2D")
        if not self.protocol_ref:
            raise ContractViolation("Máscara sin protocolo de anotación")
        if self.target is MaskTarget.TISSUE and not self.class_dictionary:
            raise ContractViolation("Máscara tisular sin diccionario de clases")
        return self


def box_to_contour(_box: BoxAnnotation):
    raise ContractViolation("Una caja NO es un contorno de lesión: conversión prohibida (INV-09)")


def contour_to_box(mask: np.ndarray, image_id: str, source_id: str = "", reader_id: str = "derived") -> BoxAnnotation:
    """Derivación permitida (pierde información): contorno -> caja envolvente."""
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        raise ContractViolation("Máscara vacía")
    return BoxAnnotation(image_id, float(xs.min()), float(ys.min()), float(xs.max() + 1),
                         float(ys.max() + 1), "derived_from_contour", reader_id, source_id).validate()
