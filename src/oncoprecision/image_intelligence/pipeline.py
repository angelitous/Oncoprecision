from __future__ import annotations

from dataclasses import dataclass

from .models import ImageFrame
from .qc import ImageQCPolicy, evaluate_image_qc
from .roi import ROIResult, segment_breast_roi


@dataclass(frozen=True)
class ImageInspection:
    schema_version: str
    evidence_class: str
    qc: dict[str, object]
    roi: ROIResult
    downstream_references: dict[str, object]
    status: str


def inspect_image(
    frame: ImageFrame,
    *,
    qc_policy: ImageQCPolicy | None = None,
) -> ImageInspection:
    """Single entry point producing quality descriptors and anatomical references."""
    qc = evaluate_image_qc(frame, qc_policy)
    roi = segment_breast_roi(frame)
    return ImageInspection(
        schema_version="1.0",
        evidence_class=frame.evidence_class,
        qc=qc,
        roi=roi,
        downstream_references={
            "native_pixel_matrix_preserved": True,
            "pixel_spacing_mm": frame.metadata.pixel_spacing_mm,
            "breast_mask_available": True,
            "pectoral_candidate_available": roi.pectoral_candidate_mask is not None,
            "all_references_require_task_specific_review": True,
        },
        status="RESEARCH_OUTPUT_REQUIRES_REVIEW",
    )
