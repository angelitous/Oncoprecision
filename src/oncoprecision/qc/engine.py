"""Deterministic technical checks; these are not diagnostic quality claims."""
from collections.abc import Iterable
import numpy as np
from oncoprecision.contracts import (
    ImageMetadata,
    ImageProfile,
    QCCheck,
    QCReport,
    QCStatus,
    QC_RULESET_VERSION,
)


_RANK = {
    QCStatus.PASS: 0,
    QCStatus.WARNING: 1,
    QCStatus.REVIEW_REQUIRED: 2,
    QCStatus.ABSTAIN: 3,
}


def build_qc_report(
    stage: str,
    checks: Iterable[QCCheck],
    ruleset_version: str = QC_RULESET_VERSION,
) -> QCReport:
    items = tuple(checks)
    status = max(
        (check.status for check in items),
        key=lambda value: _RANK[value],
        default=QCStatus.PASS,
    )
    return QCReport(
        stage=stage,
        status=status,
        checks=items,
        ruleset_version=ruleset_version,
    )


def evaluate_image_array(
    pixels: np.ndarray,
    pixel_spacing_mm: tuple[float, float] | None = None,
) -> QCReport:
    array = np.asarray(pixels)
    if array.ndim != 2:
        return build_qc_report("image_input", [
            QCCheck(
                "two_dimensional",
                QCStatus.ABSTAIN,
                "Only single-frame 2D images are supported.",
                {"ndim": int(array.ndim)},
            )
        ])
    if array.size == 0:
        return build_qc_report("image_input", [
            QCCheck("non_empty", QCStatus.ABSTAIN, "Pixel matrix is empty.")
        ])
    try:
        finite = np.isfinite(array)
    except TypeError:
        return build_qc_report("image_input", [
            QCCheck("numeric", QCStatus.ABSTAIN, "Pixel matrix must be numeric.")
        ])
    checks: list[QCCheck] = []
    if not finite.all():
        checks.append(QCCheck(
            "finite_values",
            QCStatus.ABSTAIN,
            "Pixel matrix contains NaN or infinity.",
            {"finite_fraction": float(finite.mean())},
        ))
    else:
        checks.append(QCCheck(
            "finite_values",
            QCStatus.PASS,
            "All pixel values are finite.",
        ))
        if float(np.max(array)) == float(np.min(array)):
            checks.append(QCCheck(
                "signal_variation",
                QCStatus.REVIEW_REQUIRED,
                "No intensity variation; verify decoding/acquisition.",
            ))
        else:
            checks.append(QCCheck(
                "signal_variation",
                QCStatus.PASS,
                "Image contains intensity variation.",
            ))
    if pixel_spacing_mm is None:
        checks.append(QCCheck(
            "pixel_spacing",
            QCStatus.WARNING,
            "PixelSpacing unavailable; physical measurements are prohibited.",
        ))
    else:
        valid = (
            len(pixel_spacing_mm) == 2
            and all(np.isfinite(value) and value > 0 for value in pixel_spacing_mm)
        )
        checks.append(QCCheck(
            "pixel_spacing",
            QCStatus.PASS if valid else QCStatus.ABSTAIN,
            "PixelSpacing valid." if valid else "PixelSpacing invalid.",
            {"pixel_spacing_mm": tuple(float(value) for value in pixel_spacing_mm)},
        ))
    return build_qc_report("image_input", checks)


def evaluate_image_technical_qc(
    pixels: np.ndarray,
    metadata: ImageMetadata,
    profile: ImageProfile,
) -> QCReport:
    """Versioned image-level technical QC; it does not assess diagnostic adequacy."""
    array = np.asarray(pixels)
    checks = list(evaluate_image_array(array, metadata.pixel_spacing_mm).checks)

    expected_shape = (
        metadata.rows,
        metadata.columns,
    )
    if all(value is not None for value in expected_shape):
        matches = tuple(array.shape) == expected_shape
        checks.append(QCCheck(
            "dimensions_match_metadata",
            QCStatus.PASS if matches else QCStatus.ABSTAIN,
            "Decoded dimensions agree with Rows/Columns."
            if matches else "Decoded dimensions disagree with Rows/Columns.",
            {"decoded_shape": tuple(int(value) for value in array.shape),
             "metadata_shape": expected_shape},
        ))
    else:
        checks.append(QCCheck(
            "dimensions_metadata_available",
            QCStatus.WARNING,
            "Rows/Columns metadata are incomplete.",
        ))

    bits_valid = (
        metadata.bits_allocated in (8, 16)
        and metadata.bits_stored is not None
        and 1 <= metadata.bits_stored <= metadata.bits_allocated
        and metadata.high_bit == metadata.bits_stored - 1
        and metadata.pixel_representation in (0, 1)
    )
    checks.append(QCCheck(
        "pixel_encoding_consistency",
        QCStatus.PASS if bits_valid else QCStatus.ABSTAIN,
        "Pixel bit-depth and signedness metadata are internally consistent."
        if bits_valid else "Pixel bit-depth or signedness metadata are unsupported/inconsistent.",
        {
            "bits_allocated": metadata.bits_allocated,
            "bits_stored": metadata.bits_stored,
            "high_bit": metadata.high_bit,
            "pixel_representation": metadata.pixel_representation,
        },
    ))

    grayscale_valid = (
        metadata.samples_per_pixel == 1
        and metadata.photometric_interpretation in ("MONOCHROME1", "MONOCHROME2")
    )
    checks.append(QCCheck(
        "grayscale_representation",
        QCStatus.PASS if grayscale_valid else QCStatus.ABSTAIN,
        "Single-sample MONOCHROME representation is supported."
        if grayscale_valid else "Image is not a supported single-sample MONOCHROME representation.",
        {
            "samples_per_pixel": metadata.samples_per_pixel,
            "photometric_interpretation": metadata.photometric_interpretation,
        },
    ))

    single_frame = metadata.number_of_frames == 1
    checks.append(QCCheck(
        "single_frame",
        QCStatus.PASS if single_frame else QCStatus.ABSTAIN,
        "One frame is available for the 2D pathway."
        if single_frame else "The image is not single-frame.",
        {"number_of_frames": metadata.number_of_frames},
    ))

    profile_has_signal = (
        np.isfinite(profile.minimum)
        and np.isfinite(profile.maximum)
        and np.isfinite(profile.mean)
        and np.isfinite(profile.standard_deviation)
        and profile.maximum >= profile.minimum
    )
    checks.append(QCCheck(
        "intensity_summary_finite",
        QCStatus.PASS if profile_has_signal else QCStatus.ABSTAIN,
        "Descriptive intensity summary is finite."
        if profile_has_signal else "Descriptive intensity summary is invalid.",
        {
            "minimum": profile.minimum,
            "maximum": profile.maximum,
            "mean": profile.mean,
            "standard_deviation": profile.standard_deviation,
            "unique_value_count": profile.unique_value_count,
        },
    ))

    clipping_observed = profile.clipping_potential == "POTENTIAL"
    checks.append(QCCheck(
        "stored_code_value_boundary",
        QCStatus.WARNING if clipping_observed else QCStatus.PASS,
        "Pixels occur at a stored code-value boundary; this is a technical flag, not an artifact diagnosis."
        if clipping_observed else "No stored code-value boundary occupancy was observed.",
        {
            "clipping_potential": profile.clipping_potential,
            "lower_code_value_fraction": profile.lower_code_value_fraction,
            "upper_code_value_fraction": profile.upper_code_value_fraction,
        },
    ))

    return build_qc_report("image_technical_qc", checks)


def evaluate_roi_mask(mask: np.ndarray, image_shape: tuple[int, int]) -> QCReport:
    array = np.asarray(mask)
    if array.ndim != 2 or tuple(array.shape) != tuple(image_shape):
        return build_qc_report("roi_integrity", [
            QCCheck(
                "shape_match",
                QCStatus.ABSTAIN,
                "ROI shape must match source image.",
                {"mask_shape": tuple(array.shape), "image_shape": tuple(image_shape)},
            )
        ])
    if array.dtype != np.bool_ and not np.isin(np.unique(array), [0, 1]).all():
        return build_qc_report("roi_integrity", [
            QCCheck(
                "binary_mask",
                QCStatus.ABSTAIN,
                "ROI must contain only boolean/0/1 values.",
            )
        ])
    binary = array.astype(bool, copy=False)
    area = int(binary.sum())
    fraction = float(binary.mean())
    status = QCStatus.ABSTAIN if area == 0 or area == binary.size else QCStatus.PASS
    structural = QCCheck(
        "non_degenerate_mask",
        status,
        "ROI empty/full." if status == QCStatus.ABSTAIN
        else "ROI structurally non-degenerate.",
        {"area_pixels": area, "area_fraction": fraction},
    )
    anatomical = QCCheck(
        "anatomical_reference",
        QCStatus.REVIEW_REQUIRED,
        "Structural validity does not establish anatomical correctness.",
        {"reference_available": False},
    )
    return build_qc_report("roi_integrity", [structural, anatomical])
