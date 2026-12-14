"""Research-only image ingestion, QC, ROI and physics QA primitives.

No function in this package establishes clinical image acceptability or validates
detector physics without traceable real acquisitions and a calibrated protocol.
"""

from .dicom import DicomReadPolicy, DicomValidationError, read_dicom
from .models import ImageFrame, ImageMetadata, ImageProvenance
from .pipeline import ImageInspection, inspect_image
from .qc import ImageQCPolicy, evaluate_image_qc
from .roi import ROIResult, segment_breast_roi

__all__ = [
    "DicomReadPolicy",
    "DicomValidationError",
    "ImageFrame",
    "ImageInspection",
    "ImageMetadata",
    "ImageProvenance",
    "ImageQCPolicy",
    "ROIResult",
    "evaluate_image_qc",
    "inspect_image",
    "read_dicom",
    "segment_breast_roi",
]
