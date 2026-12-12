"""First end-to-end research characterization path; no lesion diagnosis or detection."""
from dataclasses import dataclass
from pathlib import Path
import numpy as np
from oncoprecision.contracts import ImageMetadata, ImageProfile, QCReport, QCStatus
from oncoprecision.dicom.reader import read_dicom
from oncoprecision.domain.profile import profile_image
from oncoprecision.anatomy.roi_candidate import ROICandidate, generate_roi_candidate
from oncoprecision.qc.engine import evaluate_image_array
from oncoprecision.qc.orchestrator import aggregate_stage_reports


@dataclass(frozen=True)
class ResearchImageResult:
    profile: ImageProfile | None
    roi_candidate: ROICandidate | None
    qc_report: QCReport

    def to_summary(self) -> dict:
        return {
            "use": "research_only",
            "clinical_interpretation": False,
            "profile": None if self.profile is None else {
                "shape": self.profile.shape, "dtype": self.profile.dtype,
                "minimum": self.profile.minimum, "maximum": self.profile.maximum,
                "mean": self.profile.mean,
                "standard_deviation": self.profile.standard_deviation,
                "percentiles": dict(self.profile.percentiles),
                "pixel_spacing_mm": self.profile.pixel_spacing_mm,
                "manufacturer": self.profile.manufacturer,
                "manufacturer_model_name": self.profile.manufacturer_model_name,
                "view_position": self.profile.view_position,
            },
            "roi": None if self.roi_candidate is None else {
                "threshold": self.roi_candidate.threshold,
                "component_count": self.roi_candidate.component_count,
                "area_fraction": self.roi_candidate.area_fraction,
                "touches_image_border": self.roi_candidate.touches_image_border,
                "review_required": True,
            },
            "qc": self.qc_report.to_dict(),
        }


def analyze_pixels(pixels: np.ndarray, metadata: ImageMetadata,
                   foreground_polarity: str) -> ResearchImageResult:
    image = np.asarray(pixels)
    input_qc = evaluate_image_array(image, metadata.pixel_spacing_mm)
    if input_qc.status == QCStatus.ABSTAIN:
        return ResearchImageResult(None, None, input_qc)
    profile = profile_image(image, metadata)
    roi = generate_roi_candidate(image, foreground_polarity)
    final_qc = aggregate_stage_reports([input_qc, roi.qc_report])
    return ResearchImageResult(profile, roi, final_qc)


def analyze_dicom_file(path: str | Path,
                       foreground_polarity: str) -> ResearchImageResult:
    dicom = read_dicom(path, require_mammography=True)
    return analyze_pixels(dicom.pixels, dicom.metadata, foreground_polarity)
