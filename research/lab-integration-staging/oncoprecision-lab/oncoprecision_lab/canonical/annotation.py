from __future__ import annotations

import math
from dataclasses import dataclass
from typing import ClassVar, Optional, Union

from oncoprecision_lab.canonical.base import CanonicalEntity, check_ref
from oncoprecision_lab.canonical.vocab import BIRADS_VALUES
from oncoprecision_lab.foundation.enums import AnnotationKind, FindingCategory
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.provenance import is_unsafe_path


def _finite(*values: float) -> None:
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ContractError("geometry coordinates must be finite numbers")


@dataclass(frozen=True)
class BoundingBox:
    """Pixel coordinates. Order and bounds are checked by domain validation, not hidden here."""
    x_min: float
    y_min: float
    x_max: float
    y_max: float

    def __post_init__(self) -> None:
        _finite(self.x_min, self.y_min, self.x_max, self.y_max)


@dataclass(frozen=True)
class Contour:
    points: tuple[tuple[float, float], ...]

    def __post_init__(self) -> None:
        for p in self.points:
            if len(p) != 2:
                raise ContractError("contour points must be (x, y) pairs")
            _finite(*p)


@dataclass(frozen=True)
class MaskRef:
    path: str
    rows: Optional[int] = None
    cols: Optional[int] = None

    def __post_init__(self) -> None:
        if is_unsafe_path(self.path):
            raise ContractError("mask path must be a safe relative path (privacy)")


@dataclass(frozen=True)
class PointGeometry:
    x: float
    y: float

    def __post_init__(self) -> None:
        _finite(self.x, self.y)


Geometry = Union[BoundingBox, Contour, MaskRef, PointGeometry]
_KIND_TYPE = {AnnotationKind.BBOX: BoundingBox, AnnotationKind.CONTOUR: Contour,
              AnnotationKind.MASK: MaskRef, AnnotationKind.POINT: PointGeometry}


@dataclass(frozen=True, kw_only=True)
class AnnotationRecord(CanonicalEntity):
    """A localization. Its existence says nothing about images that have none."""
    KIND: ClassVar[str] = "annotation"

    image_id: str
    kind: AnnotationKind
    geometry: Geometry
    finding_categories: tuple[FindingCategory, ...] = ()
    finding_birads: Optional[str] = None      # radiologic assessment of the finding, never histology
    source_label_raw: Optional[str] = None    # verbatim source value kept for provenance only

    def __post_init__(self) -> None:
        super().__post_init__()
        check_ref(self.dataset_id, self.image_id, "image", "image_id")
        if not isinstance(self.geometry, _KIND_TYPE[self.kind]):
            raise ContractError(f"geometry type does not match kind {self.kind}")
        if self.finding_birads is not None and self.finding_birads not in BIRADS_VALUES:
            raise ContractError(f"finding_birads {self.finding_birads!r} is not a BI-RADS value")
