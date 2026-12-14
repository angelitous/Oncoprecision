"""Validated adapters between TC04 and the shared OncoPrecision modules.

Modules 01/02/03 are represented by a normalized manifest contract here. This
module intentionally does not invent HTTP endpoints or load data from them.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

import numpy as np

from bcqe.schema_validation import validate_contract


def array_sha256(array: np.ndarray) -> str:
    """Hash a numerical array including dtype and shape, not only raw bytes."""
    value = np.asarray(array)
    if value.dtype.kind not in {"b", "i", "u", "f"} or value.dtype.hasobject:
        raise ValueError("Only numeric/bool arrays are supported by the TC04 image contract.")
    contiguous = np.ascontiguousarray(value)
    header = json.dumps(
        {"dtype": contiguous.dtype.str, "shape": list(contiguous.shape)},
        sort_keys=True, separators=(",", ":"),
    ).encode("ascii")
    digest = hashlib.sha256()
    digest.update(header)
    digest.update(bytes((0,)))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


@dataclass(frozen=True)
class ValidatedTC04Input:
    """In-memory input accepted from Module 01/02 plus optional Module 03 references."""

    manifest: dict[str, Any]
    pixel_array: np.ndarray
    breast_roi_mask: np.ndarray

    def result_dataset_fields(self) -> dict[str, Any]:
        """Build the result-envelope dataset section from Module 01 provenance."""
        dataset = self.manifest["dataset"]
        image = self.manifest["image"]
        return {
            "dataset_id": dataset["dataset_id"],
            "dataset_version": dataset["dataset_version"],
            "image_sha256": image["image_sha256"],
            "split": dataset["partition"],
            "source_image_type": image["source_image_type"],
            "access_basis_id": dataset["access_basis_id"],
        }

    def result_context_fields(self) -> dict[str, Any]:
        """Return identifiers/dataset/input sections ready for an OP-TC04 envelope."""
        image = self.manifest["image"]
        return {
            "identifiers": {
                "subject_key": image["subject_key"],
                "study_key": image["study_key"],
                "image_key": image["image_key"],
                "laterality": image["laterality"],
                "view_position": image["view_position"],
            },
            "dataset": self.result_dataset_fields(),
            "input": self.result_input_fields(),
        }

    def result_input_fields(self) -> dict[str, Any]:
        """Build the Module 04 result-envelope input metadata without inventing QC."""
        qc = self.manifest["image_qc"]
        roi = self.manifest["breast_roi"]
        spacing = self.manifest["pixel_spacing"]
        candidates = self.manifest.get("candidate_references", [])
        candidate_status = "NOT_APPLICABLE"
        if candidates:
            rank = {"UNVERIFIED": 0, "REVIEWER_VERIFIED": 1, "ADJUDICATED": 2, "EXPERT": 3}
            weakest = min(candidates, key=lambda item: rank[item["verification_status"]])
            candidate_status = weakest["verification_status"]
        return {
            "image_qc_status": "PASS" if qc["status"] == "PASS" else "WARN",
            "image_qc_reason_codes": list(qc["reason_codes"]),
            "breast_roi_status": roi["status"],
            "breast_roi_sha256": roi["mask_sha256"],
            "preprocessing_id": self.manifest["preprocessing"]["preprocessing_id"],
            "preprocessing_sha256": self.manifest["preprocessing"]["config_sha256"],
            "pixel_spacing": {
                "row_mm": spacing["row_mm"],
                "column_mm": spacing["column_mm"],
                "validated": spacing["validated"],
                "source_tag": spacing["source_tag"],
            },
            "candidate_verification_status": candidate_status,
        }


def validate_tc04_input_bundle(
    manifest: dict[str, Any],
    pixel_array: np.ndarray,
    breast_roi_mask: np.ndarray,
    *,
    allow_qc_warning: bool = False,
    require_physical_geometry: bool = False,
    require_pectoral_exclusion: bool = True,
    require_candidate_reference: bool = False,
) -> ValidatedTC04Input:
    """Validate the data/image/detection boundaries before TC04 uses an image.

    The caller must adapt upstream module responses into the normalized manifest
    first. QC warnings require an explicit opt-in; REVIEW_REQUIRED/ABSTAIN/FAIL
    are never silently treated as accepted images.
    """
    validate_contract(manifest, "tc04-upstream-input.v1.schema.json")
    qc_status = manifest["image_qc"]["status"]
    if qc_status == "WARNING" and not allow_qc_warning:
        raise ValueError("MODULE02_QC_WARNING_REQUIRES_EXPLICIT_ALLOWANCE")
    if qc_status == "WARNING" and not manifest["image_qc"]["reason_codes"]:
        raise ValueError("MODULE02_QC_WARNING_REQUIRES_REASON_CODES")
    if qc_status not in {"PASS", "WARNING"}:
        raise ValueError(f"MODULE02_QC_{qc_status}_BLOCKS_TC04")

    image_meta = manifest["image"]
    roi_meta = manifest["breast_roi"]
    if image_meta["view_position"] == "MLO" and require_pectoral_exclusion:
        if roi_meta["pectoral_exclusion_status"] not in {"EXCLUDED", "NOT_APPLICABLE"}:
            raise ValueError("MODULE02_MLO_PECTORAL_EXCLUSION_NOT_ACCEPTED")
    spacing = manifest["pixel_spacing"]
    if spacing["validated"]:
        values = (spacing["row_mm"], spacing["column_mm"])
        if (
            any(value is None or not np.isfinite(float(value)) or float(value) <= 0 for value in values)
            or not spacing["source_tag"]
        ):
            raise ValueError("MODULE02_INVALID_VALIDATED_PIXEL_SPACING")
    if require_physical_geometry and not (
        spacing["validated"]
        and spacing["row_mm"] is not None
        and spacing["column_mm"] is not None
        and spacing["source_tag"]
    ):
        raise ValueError("VALIDATED_PIXEL_SPACING_REQUIRED_FOR_PHYSICAL_MEASUREMENTS")

    roi_ref = PurePosixPath(roi_meta["mask_ref"])
    if roi_ref.is_absolute() or ".." in roi_ref.parts or roi_meta["mask_ref"] in {".", ""} or "\\" in roi_meta["mask_ref"] or ":" in roi_meta["mask_ref"]:
        raise ValueError("MODULE02_ROI_MASK_REF_MUST_BE_RELATIVE_AND_CONFINED")

    candidates = manifest.get("candidate_references", [])
    if require_candidate_reference and not candidates:
        raise ValueError("MODULE03_CANDIDATE_REFERENCE_REQUIRED")
    for candidate in candidates:
        if candidate["source_image_sha256"] != image_meta["image_sha256"]:
            raise ValueError("MODULE03_CANDIDATE_SOURCE_IMAGE_MISMATCH")
        if candidate["geometry_type"] == "BBOX_2D":
            x0, y0, x1, y1 = candidate["bbox_xyxy"]
            if not (0 <= x0 < x1 <= image_meta["columns"] and 0 <= y0 < y1 <= image_meta["rows"]):
                raise ValueError("MODULE03_CANDIDATE_BBOX_OUT_OF_IMAGE_BOUNDS")
        if candidate["geometry_type"] == "MASK_2D":
            mask_ref = candidate["mask_ref"]
            mask_path = PurePosixPath(mask_ref)
            if mask_path.is_absolute() or ".." in mask_path.parts or mask_ref in {".", ""} or "\\" in mask_ref or ":" in mask_ref:
                raise ValueError("MODULE03_CANDIDATE_MASK_REF_MUST_BE_RELATIVE_AND_CONFINED")

    image = np.asarray(pixel_array)
    roi_raw = np.asarray(breast_roi_mask)
    if image.ndim != 2 or image.shape != (image_meta["rows"], image_meta["columns"]):
        raise ValueError("MODULE02_DECODED_IMAGE_GEOMETRY_MISMATCH")
    if image.dtype.kind not in {"b", "i", "u", "f"} or not np.isfinite(image).all():
        raise ValueError("MODULE02_DECODED_IMAGE_MUST_BE_FINITE_NUMERIC_2D")
    if roi_raw.shape != image.shape or roi_raw.ndim != 2:
        raise ValueError("MODULE02_BREAST_ROI_GEOMETRY_MISMATCH")
    if not np.isin(roi_raw, [0, 1, False, True]).all():
        raise ValueError("MODULE02_BREAST_ROI_MUST_BE_BINARY")
    roi = np.asarray(roi_raw, dtype=bool)
    if not roi.any():
        raise ValueError("MODULE02_BREAST_ROI_IS_EMPTY")
    if array_sha256(image) != image_meta["decoded_pixel_array_sha256"]:
        raise ValueError("MODULE02_DECODED_PIXEL_ARRAY_HASH_MISMATCH")
    if array_sha256(roi.astype(np.uint8)) != roi_meta["mask_sha256"]:
        raise ValueError("MODULE02_BREAST_ROI_HASH_MISMATCH")

    return ValidatedTC04Input(
        manifest=dict(manifest),
        pixel_array=image,
        breast_roi_mask=roi,
    )

def run_fcm_from_validated_input(
    validated_input: ValidatedTC04Input,
    *,
    config: Any = None,
    seeds: tuple[int, ...] = (42, 43, 44),
    perturbation_std: float = 0.005,
) -> tuple[Any, dict[str, Any]]:
    """Execute the existing FCM engine on an accepted Module 02 image/ROI bundle."""
    if not isinstance(validated_input, ValidatedTC04Input):
        raise TypeError("run_fcm_from_validated_input requires ValidatedTC04Input.")
    from bcqe.fcm import FCMConfig, evaluate_fcm_stability

    return evaluate_fcm_stability(
        validated_input.pixel_array,
        validated_input.breast_roi_mask,
        config or FCMConfig(),
        seeds=seeds,
        perturbation_std=perturbation_std,
    )
