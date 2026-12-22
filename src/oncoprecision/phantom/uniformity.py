"""IAEA HHS No. 47 §4.2.10 digital mammography uniformity measurements.

This module extracts continuous local/global uniformity measurements from a
45 mm PMMA full-field acquisition. It does not score ACR test objects, assess
clinical diagnostic quality, or apply pass/fail tolerances.
"""
from dataclasses import asdict, dataclass
from enum import StrEnum
import math
from typing import Any

import numpy as np

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


IAEA_UNIFORMITY_PROTOCOL_ID = "IAEA-HHS-47-4.2.10"
IAEA_UNIFORMITY_PROTOCOL_VERSION = "2021"


class UniformityAnalysisState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    MEASURED = "MEASURED"


@dataclass(frozen=True)
class UniformityAnalysisConfig:
    phantom_internal_id: str
    aec_mode: str
    most_frequently_used_aec_confirmed: bool
    pmma_homogeneity_inspected: bool
    full_receptor_coverage_confirmed: bool
    flat_field_correction_applied: bool | None
    pmma_nominal_thickness_mm: float = 45.0
    roi_area_mm2: float = 100.0
    minimum_roi_mask_coverage: float = 1.0
    grid_origin_px: tuple[int, int] | None = None
    analysis_region_reviewed: bool = False
    allow_pixel_spacing_fallback: bool = False


@dataclass(frozen=True)
class UniformityROI:
    roi_id: str
    grid_row: int
    grid_column: int
    row_start_px: int
    column_start_px: int
    height_px: int
    width_px: int
    pixel_count: int
    physical_area_mm2: float
    mean_pixel_value: float
    sample_standard_deviation: float | None
    mean_standard_error_iid: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class UniformityComparison:
    reference_roi_id: str
    compared_roi_id: str
    relative_difference_percent: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MammographyUniformityResult:
    protocol_id: str
    protocol_version: str
    state: UniformityAnalysisState
    qc_report: QCReport
    spacing_source: str | None
    pixel_spacing_row_mm: float | None
    pixel_spacing_column_mm: float | None
    roi_requested_area_mm2: float
    roi_effective_area_mm2: float | None
    grid_shape: tuple[int, int]
    roi_count: int
    skipped_grid_cells: int
    whole_image_mean_pixel_value: float | None
    whole_image_sample_standard_deviation: float | None
    local_uniformity_percent: float | None
    global_uniformity_percent: float | None
    local_worst_comparison: UniformityComparison | None
    global_worst_roi_id: str | None
    rois: tuple[UniformityROI, ...]
    analysis_mask_used: bool
    flat_field_correction_applied: bool | None
    limitations: tuple[str, ...]

    def to_qa_measurements(self) -> tuple[Any, ...]:
        """Convert available continuous metrics to Equipment QA measurement records."""
        from oncoprecision.qa.equipment import QAMeasurement

        measurements = []
        if self.local_uniformity_percent is not None:
            measurements.append(QAMeasurement(
                metric_name="local_uniformity",
                value=float(self.local_uniformity_percent),
                unit="%",
                method_reference="IAEA HHS No. 47 §4.2.10.4, Eq. (11); OncoPrecision extractor v1",
            ))
        if self.global_uniformity_percent is not None:
            measurements.append(QAMeasurement(
                metric_name="global_uniformity",
                value=float(self.global_uniformity_percent),
                unit="%",
                method_reference="IAEA HHS No. 47 §4.2.10.4, Eq. (12); OncoPrecision extractor v1",
            ))
        return tuple(measurements)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_id": self.protocol_id,
            "protocol_version": self.protocol_version,
            "state": self.state.value,
            "qc": self.qc_report.to_dict(),
            "spacing_source": self.spacing_source,
            "pixel_spacing_row_mm": self.pixel_spacing_row_mm,
            "pixel_spacing_column_mm": self.pixel_spacing_column_mm,
            "roi_requested_area_mm2": self.roi_requested_area_mm2,
            "roi_effective_area_mm2": self.roi_effective_area_mm2,
            "grid_shape": list(self.grid_shape),
            "roi_count": self.roi_count,
            "skipped_grid_cells": self.skipped_grid_cells,
            "whole_image_mean_pixel_value": self.whole_image_mean_pixel_value,
            "whole_image_sample_standard_deviation": self.whole_image_sample_standard_deviation,
            "local_uniformity_percent": self.local_uniformity_percent,
            "global_uniformity_percent": self.global_uniformity_percent,
            "local_worst_comparison": (
                None if self.local_worst_comparison is None
                else self.local_worst_comparison.to_dict()
            ),
            "global_worst_roi_id": self.global_worst_roi_id,
            "rois": [item.to_dict() for item in self.rois],
            "analysis_mask_used": self.analysis_mask_used,
            "flat_field_correction_applied": self.flat_field_correction_applied,
            "interpretation": "CONTINUOUS_MEASUREMENTS_ONLY_NO_AUTOMATIC_ACCEPTANCE",
            "limitations": list(self.limitations),
        }


def _empty_result(
    config: UniformityAnalysisConfig,
    checks: list[QCCheck],
    *,
    spacing_source: str | None = None,
    row_spacing: float | None = None,
    column_spacing: float | None = None,
    analysis_mask_used: bool = False,
) -> MammographyUniformityResult:
    return MammographyUniformityResult(
        protocol_id=IAEA_UNIFORMITY_PROTOCOL_ID,
        protocol_version=IAEA_UNIFORMITY_PROTOCOL_VERSION,
        state=UniformityAnalysisState.NOT_EVALUABLE,
        qc_report=build_qc_report("phantom_image_uniformity", checks),
        spacing_source=spacing_source,
        pixel_spacing_row_mm=row_spacing,
        pixel_spacing_column_mm=column_spacing,
        roi_requested_area_mm2=config.roi_area_mm2,
        roi_effective_area_mm2=None,
        grid_shape=(0, 0),
        roi_count=0,
        skipped_grid_cells=0,
        whole_image_mean_pixel_value=None,
        whole_image_sample_standard_deviation=None,
        local_uniformity_percent=None,
        global_uniformity_percent=None,
        local_worst_comparison=None,
        global_worst_roi_id=None,
        rois=(),
        analysis_mask_used=analysis_mask_used,
        flat_field_correction_applied=config.flat_field_correction_applied,
        limitations=(
            "The protocol and phantom procedure are operator-attested; the software does not verify the physical setup.",
            "No local/global uniformity threshold is applied and no equipment acceptance decision is produced.",
        ),
    )


def _valid_config(config: UniformityAnalysisConfig) -> list[str]:
    errors = []
    if not config.phantom_internal_id.strip():
        errors.append("A non-identifying phantom internal reference is required.")
    if not config.aec_mode.strip():
        errors.append("The AEC mode used for the acquisition must be recorded.")
    if not config.most_frequently_used_aec_confirmed:
        errors.append("The acquisition must be confirmed as using the most frequently used AEC mode.")
    if not config.pmma_homogeneity_inspected:
        errors.append("The PMMA slab must be inspected for scratches and inhomogeneities.")
    if not config.full_receptor_coverage_confirmed:
        errors.append("The 45 mm PMMA slab must be confirmed to cover the full image receptor.")
    if not math.isclose(config.pmma_nominal_thickness_mm, 45.0, rel_tol=0.0, abs_tol=1e-6):
        errors.append("IAEA HHS No. 47 §4.2.10 requires the 45 mm PMMA slab configuration.")
    if not math.isfinite(config.roi_area_mm2) or config.roi_area_mm2 < 10.0:
        errors.append("ROI physical area must be finite and at least 10 mm².")
    if (
        not math.isfinite(config.minimum_roi_mask_coverage)
        or config.minimum_roi_mask_coverage <= 0.0
        or config.minimum_roi_mask_coverage > 1.0
    ):
        errors.append("Minimum ROI mask coverage must be in the interval (0, 1].")
    if config.grid_origin_px is not None and (
        len(config.grid_origin_px) != 2
        or any(not isinstance(item, int) or item < 0 for item in config.grid_origin_px)
    ):
        errors.append("Grid origin must be a non-negative integer (row, column) pair.")
    return errors


def _pixel_spacing(
    metadata: ImageMetadata,
    allow_fallback: bool,
) -> tuple[tuple[float, float] | None, str | None, str | None]:
    spacing = metadata.imager_pixel_spacing_mm
    if spacing is not None:
        source = "IMAGER_PIXEL_SPACING"
        warning = None
    elif allow_fallback and metadata.pixel_spacing_mm is not None:
        spacing = metadata.pixel_spacing_mm
        source = "PIXEL_SPACING_EXPLICIT_FALLBACK"
        warning = (
            "PixelSpacing may be geometrically corrected; the operator explicitly enabled "
            "its use as a detector-plane ROI scale fallback."
        )
    else:
        return None, None, (
            "ImagerPixelSpacing is required for detector-plane ROI dimensions. "
            "PixelSpacing fallback is disabled unless explicitly authorized."
        )
    if (
        len(spacing) != 2
        or not all(math.isfinite(value) and value > 0 for value in spacing)
    ):
        return None, None, "Detector-plane pixel spacing must contain two positive finite values."
    return (float(spacing[0]), float(spacing[1])), source, warning


def _roi_mean(values: np.ndarray) -> tuple[float, float | None, float | None]:
    flattened = np.asarray(values, dtype=np.float64).ravel()
    mean = float(flattened.mean())
    if flattened.size < 2:
        return mean, None, None
    standard_deviation = float(flattened.std(ddof=1))
    standard_error = standard_deviation / math.sqrt(flattened.size)
    return mean, standard_deviation, standard_error


def analyze_iaea_mammography_uniformity(
    pixels: np.ndarray,
    metadata: ImageMetadata,
    config: UniformityAnalysisConfig,
    analysis_mask: np.ndarray | None = None,
) -> MammographyUniformityResult:
    """Extract local/global uniformity measurements from a 45 mm PMMA image.

    analysis_mask=True selects the homogeneous PMMA-covered detector region.
    The caller is responsible for excluding image edges or known inherent
    inhomogeneities; no automatic breast/phantom segmentation is claimed.
    """
    checks: list[QCCheck] = []
    config_errors = _valid_config(config)
    if config_errors:
        checks.append(QCCheck(
            "protocol_and_acquisition_context",
            QCStatus.ABSTAIN,
            "The declared IAEA uniformity protocol context is incomplete or incompatible.",
            {"errors": tuple(config_errors)},
        ))
        return _empty_result(config, checks)

    array = np.asarray(pixels)
    if array.ndim != 2 or array.size == 0:
        checks.append(QCCheck(
            "image_matrix",
            QCStatus.ABSTAIN,
            "A non-empty single-frame 2D image matrix is required.",
            {"ndim": int(array.ndim), "size": int(array.size)},
        ))
        return _empty_result(config, checks)

    if not np.issubdtype(array.dtype, np.number) or not np.isfinite(array).all():
        checks.append(QCCheck(
            "pixel_values",
            QCStatus.ABSTAIN,
            "Pixel matrix must be numeric and finite.",
        ))
        return _empty_result(config, checks)

    if metadata.modality != "MG" or metadata.number_of_frames != 1:
        checks.append(QCCheck(
            "mammography_single_frame",
            QCStatus.ABSTAIN,
            "The uniformity extractor accepts conventional single-frame mammography only.",
            {"modality": metadata.modality, "number_of_frames": metadata.number_of_frames},
        ))
        return _empty_result(config, checks)

    supported_sops = {
        "1.2.840.10008.5.1.4.1.1.1.2",
        "1.2.840.10008.5.1.4.1.1.1.2.1",
    }
    if metadata.sop_class_uid not in supported_sops:
        checks.append(QCCheck(
            "mammography_sop_class",
            QCStatus.ABSTAIN,
            "A supported Digital Mammography X-Ray Image Storage SOP Class is required.",
            {"sop_class_uid": metadata.sop_class_uid},
        ))
        return _empty_result(config, checks)

    if metadata.photometric_interpretation not in ("MONOCHROME1", "MONOCHROME2"):
        checks.append(QCCheck(
            "photometric_interpretation",
            QCStatus.ABSTAIN,
            "Only monochrome mammography pixel data are supported.",
            {"photometric_interpretation": metadata.photometric_interpretation},
        ))
        return _empty_result(config, checks)

    if metadata.rows is not None and metadata.rows != array.shape[0]:
        checks.append(QCCheck(
            "matrix_rows",
            QCStatus.ABSTAIN,
            "Decoded pixel rows do not match DICOM Rows.",
            {"array_rows": int(array.shape[0]), "dicom_rows": metadata.rows},
        ))
        return _empty_result(config, checks)
    if metadata.columns is not None and metadata.columns != array.shape[1]:
        checks.append(QCCheck(
            "matrix_columns",
            QCStatus.ABSTAIN,
            "Decoded pixel columns do not match DICOM Columns.",
            {"array_columns": int(array.shape[1]), "dicom_columns": metadata.columns},
        ))
        return _empty_result(config, checks)

    spacing, spacing_source, spacing_warning = _pixel_spacing(
        metadata, config.allow_pixel_spacing_fallback
    )
    if spacing is None:
        checks.append(QCCheck(
            "detector_plane_pixel_spacing",
            QCStatus.ABSTAIN,
            spacing_warning or "Physical ROI geometry is unavailable.",
        ))
        return _empty_result(config, checks)
    row_spacing, column_spacing = spacing
    checks.append(QCCheck(
        "detector_plane_pixel_spacing",
        QCStatus.PASS if spacing_source == "IMAGER_PIXEL_SPACING" else QCStatus.WARNING,
        "ROI geometry uses ImagerPixelSpacing at the detector receptor plane."
        if spacing_source == "IMAGER_PIXEL_SPACING"
        else spacing_warning or "Fallback pixel spacing was explicitly enabled.",
        {"source": spacing_source, "row_mm": row_spacing, "column_mm": column_spacing},
    ))

    if analysis_mask is None:
        mask = np.ones(array.shape, dtype=bool)
        mask_used = False
    else:
        mask = np.asarray(analysis_mask)
        if mask.dtype != np.bool_ or mask.shape != array.shape:
            checks.append(QCCheck(
                "analysis_mask",
                QCStatus.ABSTAIN,
                "Analysis mask must be a boolean matrix matching the source image.",
                {"mask_shape": tuple(mask.shape), "image_shape": tuple(array.shape),
                 "mask_dtype": str(mask.dtype)},
            ))
            return _empty_result(
                config, checks, spacing_source=spacing_source,
                row_spacing=row_spacing, column_spacing=column_spacing,
            )
        if not mask.any():
            checks.append(QCCheck(
                "analysis_mask",
                QCStatus.ABSTAIN,
                "Analysis mask selects no detector pixels.",
            ))
            return _empty_result(
                config, checks, spacing_source=spacing_source,
                row_spacing=row_spacing, column_spacing=column_spacing,
                analysis_mask_used=True,
            )
        mask_used = True

    selected_values = np.asarray(array[mask], dtype=np.float64)
    whole_mean, whole_sd, _ = _roi_mean(selected_values)
    if not math.isfinite(whole_mean) or whole_mean <= 0:
        checks.append(QCCheck(
            "positive_pixel_signal",
            QCStatus.ABSTAIN,
            "Positive mean stored pixel values are required for relative uniformity ratios.",
            {"whole_image_mean_pixel_value": whole_mean},
        ))
        return _empty_result(
            config, checks, spacing_source=spacing_source,
            row_spacing=row_spacing, column_spacing=column_spacing,
            analysis_mask_used=mask_used,
        )

    roi_side_mm = math.sqrt(config.roi_area_mm2)
    roi_height = max(1, int(math.ceil(roi_side_mm / row_spacing)))
    roi_width = max(1, int(math.ceil(roi_side_mm / column_spacing)))
    effective_area = roi_height * row_spacing * roi_width * column_spacing

    valid_rows, valid_columns = np.nonzero(mask)
    min_row, max_row = int(valid_rows.min()), int(valid_rows.max())
    min_column, max_column = int(valid_columns.min()), int(valid_columns.max())
    if config.grid_origin_px is None:
        origin_row, origin_column = min_row, min_column
    else:
        origin_row, origin_column = config.grid_origin_px

    last_row_start = max_row + 1 - roi_height
    last_column_start = max_column + 1 - roi_width
    row_starts = list(range(origin_row, last_row_start + 1, roi_height)) if origin_row <= last_row_start else []
    column_starts = list(range(origin_column, last_column_start + 1, roi_width)) if origin_column <= last_column_start else []
    grid_shape = (len(row_starts), len(column_starts))
    rois: list[UniformityROI] = []
    roi_by_grid: dict[tuple[int, int], UniformityROI] = {}
    skipped = 0

    for grid_row, row_start in enumerate(row_starts):
        for grid_column, column_start in enumerate(column_starts):
            local_mask = mask[
                row_start:row_start + roi_height,
                column_start:column_start + roi_width,
            ]
            coverage = float(local_mask.mean())
            if coverage < config.minimum_roi_mask_coverage:
                skipped += 1
                continue
            values = array[
                row_start:row_start + roi_height,
                column_start:column_start + roi_width,
            ][local_mask]
            mean, sd, sem = _roi_mean(values)
            roi = UniformityROI(
                roi_id=f"r{grid_row:03d}c{grid_column:03d}",
                grid_row=grid_row,
                grid_column=grid_column,
                row_start_px=row_start,
                column_start_px=column_start,
                height_px=roi_height,
                width_px=roi_width,
                pixel_count=int(values.size),
                physical_area_mm2=effective_area * coverage,
                mean_pixel_value=mean,
                sample_standard_deviation=sd,
                mean_standard_error_iid=sem,
            )
            rois.append(roi)
            roi_by_grid[(grid_row, grid_column)] = roi

    if not rois:
        checks.append(QCCheck(
            "roi_grid",
            QCStatus.ABSTAIN,
            "No complete ROI met the configured physical size and mask-coverage criteria.",
            {"grid_shape": grid_shape, "skipped_grid_cells": skipped,
             "roi_height_px": roi_height, "roi_width_px": roi_width},
        ))
        return _empty_result(
            config, checks, spacing_source=spacing_source,
            row_spacing=row_spacing, column_spacing=column_spacing,
            analysis_mask_used=mask_used,
        )

    if not mask_used or not config.analysis_region_reviewed:
        checks.append(QCCheck(
            "analysis_region_review",
            QCStatus.REVIEW_REQUIRED,
            "The homogeneous PMMA region and exclusions for detector edges/inherent inhomogeneities require review.",
            {"analysis_mask_supplied": mask_used,
             "analysis_region_reviewed": config.analysis_region_reviewed},
        ))
    else:
        checks.append(QCCheck(
            "analysis_region_review",
            QCStatus.PASS,
            "A reviewed boolean mask defines the homogeneous PMMA analysis region.",
        ))

    checks.append(QCCheck(
        "phantom_procedure_attestation",
        QCStatus.PASS,
        "Operator-declared phantom, full-receptor PMMA and AEC conditions satisfy the configured test context.",
        {"phantom_internal_id": config.phantom_internal_id,
         "pmma_nominal_thickness_mm": config.pmma_nominal_thickness_mm,
         "aec_mode": config.aec_mode},
    ))

    local_worst: UniformityComparison | None = None
    local_max = -1.0
    local_failed = False
    for (grid_row, grid_column), roi in roi_by_grid.items():
        neighbours = [
            roi_by_grid.get((grid_row + d_row, grid_column + d_column))
            for d_row in (-1, 0, 1)
            for d_column in (-1, 0, 1)
            if not (d_row == 0 and d_column == 0)
        ]
        if len(neighbours) != 8 or any(item is None for item in neighbours):
            continue
        for neighbour in neighbours:
            assert neighbour is not None
            if neighbour.mean_pixel_value <= 0:
                checks.append(QCCheck(
                    "local_uniformity",
                    QCStatus.ABSTAIN,
                    "A neighbouring ROI has a non-positive mean; relative local uniformity is undefined.",
                ))
                local_max = -1.0
                local_worst = None
                local_failed = True
                break
            relative = (
                abs(roi.mean_pixel_value - neighbour.mean_pixel_value)
                / neighbour.mean_pixel_value * 100.0
            )
            if relative > local_max:
                local_max = relative
                local_worst = UniformityComparison(
                    reference_roi_id=roi.roi_id,
                    compared_roi_id=neighbour.roi_id,
                    relative_difference_percent=float(relative),
                )
        if local_failed:
            break

    local_metric = float(local_max) if local_worst is not None else None
    if local_metric is None and not local_failed:
        checks.append(QCCheck(
            "local_uniformity",
            QCStatus.WARNING,
            "At least one complete 3x3 ROI neighbourhood is required to calculate local uniformity.",
            {"grid_shape": grid_shape, "valid_roi_count": len(rois)},
        ))
    elif local_metric is not None:
        checks.append(QCCheck(
            "local_uniformity",
            QCStatus.PASS,
            "Maximum relative difference between a central ROI and its eight adjacent ROIs was measured.",
            {"local_uniformity_percent": local_metric,
             "reference_roi_id": local_worst.reference_roi_id if local_worst else None,
             "compared_roi_id": local_worst.compared_roi_id if local_worst else None},
        ))

    global_metric: float | None = None
    global_worst_roi: str | None = None
    if config.flat_field_correction_applied is True:
        global_values = [
            (abs(roi.mean_pixel_value - whole_mean) / whole_mean * 100.0, roi.roi_id)
            for roi in rois
        ]
        global_metric, global_worst_roi = max(global_values, key=lambda item: item[0])
        checks.append(QCCheck(
            "global_uniformity",
            QCStatus.PASS,
            "Maximum ROI-to-whole-image relative difference was measured; no acceptance tolerance was applied.",
            {"global_uniformity_percent": float(global_metric),
             "worst_roi_id": global_worst_roi},
        ))
    elif config.flat_field_correction_applied is False:
        checks.append(QCCheck(
            "global_uniformity",
            QCStatus.WARNING,
            "Global uniformity is not reported because flat-field correction was declared absent.",
        ))
    else:
        checks.append(QCCheck(
            "global_uniformity",
            QCStatus.REVIEW_REQUIRED,
            "Flat-field correction status is unknown; global uniformity applicability cannot be established.",
        ))

    if local_metric is None and global_metric is None:
        checks.append(QCCheck(
            "uniformity_metrics",
            QCStatus.ABSTAIN,
            "Neither local nor applicable global uniformity could be calculated.",
        ))
        state = UniformityAnalysisState.NOT_EVALUABLE
    else:
        checks.append(QCCheck(
            "uniformity_metrics",
            QCStatus.PASS,
            "Continuous local/global uniformity measurements were extracted without pass/fail thresholds.",
            {"local_uniformity_available": local_metric is not None,
             "global_uniformity_available": global_metric is not None},
        ))
        state = UniformityAnalysisState.MEASURED

    limitations = (
        "The 45 mm PMMA type, coverage, condition and AEC procedure are operator-attested, not verified from pixels.",
        "The analysis mask must exclude non-homogeneous edges and known intrinsic PMMA non-uniformities; unmasked results require review.",
        "ImagerPixelSpacing is preferred because it represents detector/receptor-plane spacing. PixelSpacing fallback is explicit and warned.",
        "ROI mean standard errors use an IID pixel approximation and are not metrological uncertainty estimates.",
        "Local/global uniformity are continuous measurements only; no tolerance, baseline, frequency or equipment acceptance is applied.",
        "Stored pixel values are preserved as supplied; no inversion, rescale, VOI LUT, normalization or flat-field correction is performed.",
        "The metric extractor does not score ACR fibres, speck groups, masses or clinically significant artifacts.",
    )
    return MammographyUniformityResult(
        protocol_id=IAEA_UNIFORMITY_PROTOCOL_ID,
        protocol_version=IAEA_UNIFORMITY_PROTOCOL_VERSION,
        state=state,
        qc_report=build_qc_report("phantom_image_uniformity", checks),
        spacing_source=spacing_source,
        pixel_spacing_row_mm=row_spacing,
        pixel_spacing_column_mm=column_spacing,
        roi_requested_area_mm2=float(config.roi_area_mm2),
        roi_effective_area_mm2=float(effective_area),
        grid_shape=grid_shape,
        roi_count=len(rois),
        skipped_grid_cells=skipped,
        whole_image_mean_pixel_value=whole_mean,
        whole_image_sample_standard_deviation=whole_sd,
        local_uniformity_percent=local_metric,
        global_uniformity_percent=None if global_metric is None else float(global_metric),
        local_worst_comparison=local_worst,
        global_worst_roi_id=global_worst_roi,
        rois=tuple(rois),
        analysis_mask_used=mask_used,
        flat_field_correction_applied=config.flat_field_correction_applied,
        limitations=limitations,
    )
