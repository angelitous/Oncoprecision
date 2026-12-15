"""Typed adapters for the non-malignancy OncoPrecision research pathways.

Adapters reuse canonical scientific modules. Outputs describe software
conformance only; they do not create clinical labels, calibrated probabilities,
physical equipment acceptance, or Experiment Registry records.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

import numpy as np

from oncoprecision.anatomy.fcm import fuzzy_c_means
from oncoprecision.anatomy.roi_candidate import generate_roi_candidate
from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.features.nvce import NVCE_SCHEMA_ID, catalog_payload, extract_nvce_features
from oncoprecision.integration.runtime import (
    CONTRACT_VERSION,
    ImageRepresentationBundle,
    PortEnvelope,
    RuntimeContext,
    RuntimeIntegrationError,
)
from oncoprecision.measurements.mlle import MLLE_SCHEMA_ID, measure_mask_2d
from oncoprecision.qc.engine import build_qc_report
from oncoprecision.qc.orchestrator import aggregate_stage_reports
from oncoprecision.scanner.characterization import characterize_scanner
from oncoprecision.uncertainty.fuzzy import normalized_fuzzy_entropy


def _sha256_array(value: np.ndarray) -> str:
    array = np.ascontiguousarray(value)
    return hashlib.sha256(array.view(np.uint8)).hexdigest()


def _base_evidence(inputs: Mapping[str, PortEnvelope], context: RuntimeContext,
                   extra: Mapping[str, Any] | None = None) -> dict[str, str]:
    result = context.evidence()
    for envelope in inputs.values():
        for key, value in envelope.evidence.items():
            result.setdefault(key, value)
    if extra:
        for key, value in extra.items():
            if value is not None:
                result[str(key)] = str(value)
    return result


def _envelope(module_id: str, contract_type: str, payload: Any,
              evidence: Mapping[str, str]) -> PortEnvelope:
    return PortEnvelope(contract_type, CONTRACT_VERSION, module_id, payload, evidence)


def _image_bundle(envelope: PortEnvelope) -> ImageRepresentationBundle:
    value = envelope.payload
    if not isinstance(value, ImageRepresentationBundle):
        raise RuntimeIntegrationError("IMAGE_REPRESENTATION_PAYLOAD_INVALID")
    if value.stored_pixels.shape != value.modality_pixels.shape:
        raise RuntimeIntegrationError("IMAGE_REPRESENTATION_GEOMETRY_MISMATCH")
    if value.stored_pixels.pixels.ndim != 2:
        raise RuntimeIntegrationError("IMAGE_REPRESENTATION_NOT_2D")
    return value


def _normalise_signal(pixels: np.ndarray) -> tuple[np.ndarray, str]:
    image = np.asarray(pixels, dtype=np.float64)
    if image.ndim != 2 or image.size == 0:
        raise RuntimeIntegrationError("QUANTITATIVE_IMAGE_NOT_2D")
    finite = np.isfinite(image)
    if int(finite.sum()) < 2:
        raise RuntimeIntegrationError("QUANTITATIVE_IMAGE_HAS_TOO_FEW_FINITE_PIXELS")
    values = image[finite]
    low, high = np.quantile(values, [0.005, 0.995])
    if not np.isfinite(low) or not np.isfinite(high) or high <= low:
        raise RuntimeIntegrationError("QUANTITATIVE_IMAGE_DYNAMIC_RANGE_INVALID")
    normalised = np.zeros(image.shape, dtype=np.float64)
    normalised[finite] = np.clip((image[finite] - low) / (high - low), 0.0, 1.0)
    normalised.setflags(write=False)
    transform = (
        "FINITE_PIXELS_QUANTILE_0.005_0.995_MINMAX_CLIP_0_1;"
        f"low={float(low):.12g};high={float(high):.12g}"
    )
    return normalised, transform


def _mask_payload(envelope: PortEnvelope) -> Mapping[str, Any]:
    payload = envelope.payload
    if not isinstance(payload, Mapping) or "mask" not in payload:
        raise RuntimeIntegrationError("ANATOMY_MASK_PAYLOAD_INVALID")
    mask = np.asarray(payload["mask"], dtype=bool)
    if mask.ndim != 2 or not mask.any():
        raise RuntimeIntegrationError("ANATOMY_MASK_EMPTY_OR_NOT_2D")
    return {**dict(payload), "mask": mask}


def _qc_evidence(report: QCReport) -> dict[str, str]:
    encoded = json.dumps(report.to_dict(), sort_keys=True, separators=(",", ":"), default=str)
    reasons = [
        check.rule_id or check.name
        for check in report.checks
        if check.status in {QCStatus.ABSTAIN, QCStatus.REVIEW_REQUIRED}
    ]
    return {
        "ruleset_id": "ONCOPRECISION_TECHNICAL_QC",
        "ruleset_version": report.ruleset_version,
        "rule_results": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "decision_and_reason_codes": json.dumps(
            {"decision": report.status.value, "reason_codes": reasons},
            sort_keys=True,
            separators=(",", ":"),
        ),
    }


class ScannerPhysicsAdapter:
    """Characterize DICOM-declared scanner facts, not physical performance."""

    module_id = "scanner_physics"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "image_metadata": "IMAGE_METADATA",
    }
    output_contracts = {
        "scanner_profile": "SCANNER_PROFILE",
        "acquisition_profile": "ACQUISITION_PROFILE",
        "physics_evidence": "PHYSICS_QA_EVIDENCE",
    }
    required_output_ports = frozenset({"scanner_profile", "acquisition_profile"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        bundle = _image_bundle(inputs["image_representation"])
        metadata = inputs["image_metadata"].payload
        if not isinstance(metadata, ImageMetadata):
            raise RuntimeIntegrationError("IMAGE_METADATA_PAYLOAD_INVALID")
        if inputs["image_metadata"].evidence.get("source_asset_sha256") != bundle.source_asset_sha256:
            raise RuntimeIntegrationError("SCANNER_IMAGE_LINEAGE_MISMATCH")
        result = characterize_scanner(metadata)
        profile = result.to_dict()
        facts = [item.to_dict() for item in result.facts]
        base = _base_evidence(inputs, context, {
            "scanner_profile_id": result.scanner_profile_id or "UNRESOLVED",
            "identity_scope": result.identity_scope,
        })
        return {
            "scanner_profile": _envelope(self.module_id, "SCANNER_PROFILE", profile, base),
            "acquisition_profile": _envelope(
                self.module_id, "ACQUISITION_PROFILE",
                {"facts": facts, "fact_count": len(facts), "evidence_type": "DICOM_DECLARED"},
                base,
            ),
            "physics_evidence": _envelope(
                self.module_id, "PHYSICS_QA_EVIDENCE",
                {
                    "status": "NOT_AVAILABLE",
                    "reason_code": "NO_TRACEABLE_PHANTOM_ACQUISITION_BOUND_TO_THIS_IMAGE",
                    "physical_performance_estimated": False,
                    "equipment_acceptance": False,
                },
                base,
            ),
        }


class ROIAnatomyAdapter:
    """Emit a review-required breast-region candidate, never accepted anatomy."""

    module_id = "roi_anatomy"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "image_qc_report": "QC_REPORT",
    }
    output_contracts = {"anatomy_mask": "ANATOMY_MASK", "roi_geometry": "ROI_GEOMETRY"}
    required_output_ports = frozenset({"anatomy_mask"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        bundle = _image_bundle(inputs["image_representation"])
        qc = inputs["image_qc_report"].payload
        if not isinstance(qc, QCReport):
            raise RuntimeIntegrationError("IMAGE_QC_REPORT_PAYLOAD_INVALID")
        if qc.status is QCStatus.ABSTAIN:
            raise RuntimeIntegrationError("ROI_BLOCKED_BY_IMAGE_QC_ABSTAIN")
        signal, transform = _normalise_signal(bundle.modality_pixels.pixels)
        candidate = generate_roi_candidate(signal, foreground_polarity="bright")
        mask = np.asarray(candidate.mask, dtype=bool)
        if not mask.any():
            raise RuntimeIntegrationError("ROI_CANDIDATE_EMPTY")
        mask_hash = _sha256_array(mask)
        frame = "IMAGE_PIXEL_ROW_COLUMN_ZERO_BASED"
        payload = {
            "mask": mask,
            "mask_sha256": mask_hash,
            "image_representation_id": bundle.modality_pixels.representation_id,
            "coordinate_frame": frame,
            "candidate_status": "REVIEW_REQUIRED_NOT_ADJUDICATED",
            "accepted_anatomical_reference": False,
            "threshold": float(candidate.threshold),
            "component_count": int(candidate.component_count),
            "area_fraction": float(candidate.area_fraction),
            "touches_image_border": bool(candidate.touches_image_border),
            "qc_report": candidate.qc_report.to_dict(),
            "normalisation": transform,
        }
        evidence = _base_evidence(inputs, context, {
            "image_representation_id": bundle.modality_pixels.representation_id,
            "coordinate_frame": frame,
            "mask_sha256": mask_hash,
            "reference_semantics": "UNADJUDICATED_ROI_CANDIDATE_NOT_EXPERT_REFERENCE",
        })
        return {
            "anatomy_mask": _envelope(self.module_id, "ANATOMY_MASK", payload, evidence),
            "roi_geometry": _envelope(
                self.module_id, "ROI_GEOMETRY",
                {"shape": list(mask.shape), "coordinate_frame": frame, "mask_sha256": mask_hash},
                evidence,
            ),
        }


class BCQEAdapter:
    """Run deterministic single-image FCM on the unadjudicated ROI candidate."""

    module_id = "bcqe"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "anatomy_mask": "ANATOMY_MASK",
    }
    output_contracts = {
        "composition_map": "COMPOSITION_MAP",
        "fuzzy_membership": "FUZZY_MEMBERSHIP",
        "tissue_mask": "TISSUE_MASK",
    }
    required_output_ports = frozenset({"composition_map", "fuzzy_membership"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        bundle = _image_bundle(inputs["image_representation"])
        anatomy = _mask_payload(inputs["anatomy_mask"])
        signal, transform = _normalise_signal(bundle.modality_pixels.pixels)
        roi = anatomy["mask"]
        if roi.shape != signal.shape:
            raise RuntimeIntegrationError("BCQE_ROI_IMAGE_SHAPE_MISMATCH")
        values = signal[roi]
        if values.size < 3:
            raise RuntimeIntegrationError("BCQE_TOO_FEW_PIXELS_FOR_THREE_CLUSTERS")
        fit = fuzzy_c_means(values.reshape(-1, 1), n_clusters=3, seed=context.seed)
        order = np.argsort(fit.centers[:, 0])
        memberships = fit.memberships[:, order]
        labels = np.argmax(memberships, axis=1)
        cluster_map = np.full(signal.shape, -1, dtype=np.int8)
        cluster_map[roi] = labels.astype(np.int8)
        payload = {
            "method": "FUZZY_C_MEANS",
            "method_version": "oncoprecision.anatomy.fcm",
            "centers_intensity_ranked": fit.centers[order, 0].tolist(),
            "memberships": memberships,
            "cluster_map": cluster_map,
            "roi_mask": roi,
            "roi_mask_sha256": anatomy["mask_sha256"],
            "image_representation_id": bundle.modality_pixels.representation_id,
            "fuzzifier": 2.0,
            "seed": context.seed,
            "iterations": fit.iterations,
            "converged": fit.converged,
            "fit_scope": "SINGLE_IMAGE_UNSUPERVISED_ROI_PIXELS",
            "membership_semantics": "UNSUPERVISED_FUZZY_PARTITION_NOT_TISSUE_TRUTH_OR_PROBABILITY",
            "normalisation": transform,
        }
        evidence = _base_evidence(inputs, context, {
            "image_representation_id": bundle.modality_pixels.representation_id,
            "method_and_version": "FUZZY_C_MEANS_ONCOPRECISION_1.0",
            "membership_or_class_semantics": "UNSUPERVISED_CLUSTER_MEMBERSHIP_NOT_TISSUE_LABEL",
        })
        return {
            "composition_map": _envelope(self.module_id, "COMPOSITION_MAP", payload, evidence),
            "fuzzy_membership": _envelope(
                self.module_id, "FUZZY_MEMBERSHIP",
                {"memberships": memberships, "semantics": payload["membership_semantics"]},
                evidence,
            ),
            "tissue_mask": _envelope(
                self.module_id, "TISSUE_MASK",
                {"status": "NOT_AVAILABLE", "reason_code": "NO_ADJUDICATED_TISSUE_REFERENCE"},
                evidence,
            ),
        }


class NVCEAdapter:
    """Extract versioned NVCE descriptors; outputs are not pathological truth."""

    module_id = "nvce"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "composition_map": "COMPOSITION_MAP",
    }
    output_contracts = {"feature_set": "FEATURE_SET", "calibration_report": "CALIBRATION_REPORT"}
    required_output_ports = frozenset({"feature_set"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        bundle = _image_bundle(inputs["image_representation"])
        composition = inputs["composition_map"].payload
        if not isinstance(composition, Mapping):
            raise RuntimeIntegrationError("BCQE_COMPOSITION_MAP_PAYLOAD_INVALID")
        signal, transform = _normalise_signal(bundle.modality_pixels.pixels)
        roi = np.asarray(composition.get("roi_mask"), dtype=bool)
        labels = np.asarray(composition.get("cluster_map"))
        if roi.shape != signal.shape or labels.shape != signal.shape:
            raise RuntimeIntegrationError("NVCE_COMPOSITION_GEOMETRY_MISMATCH")
        result = extract_nvce_features(signal, roi, cluster_map=labels)
        payload = {
            **result,
            "catalog": catalog_payload(),
            "transform_provenance": transform,
            "fit_scope": "SINGLE_IMAGE_DESCRIPTIVE_NO_OUTCOME_FITTING",
            "tissue_truth_inferred": False,
            "calibration_status": "NOT_CALIBRATED",
        }
        evidence = _base_evidence(inputs, context, {
            "feature_definition_version": NVCE_SCHEMA_ID,
            "units": "PER_FEATURE_UNITS_IN_VERSIONED_CATALOG",
            "transform_provenance": hashlib.sha256(transform.encode("utf-8")).hexdigest(),
            "fit_scope": payload["fit_scope"],
        })
        return {
            "feature_set": _envelope(self.module_id, "FEATURE_SET", payload, evidence),
            "calibration_report": _envelope(
                self.module_id, "CALIBRATION_REPORT",
                {"status": "NOT_CALIBRATED", "reason_code": "NO_EXTERNAL_FEATURE_REFERENCE_STANDARD"},
                evidence,
            ),
        }


class MLLEAdapter:
    """Measure planar ROI candidate geometry; no lesion or 3D tumor claim."""

    module_id = "mlle"
    input_contracts = {
        "anatomy_mask": "ANATOMY_MASK",
        "composition_map": "COMPOSITION_MAP",
        "feature_set": "FEATURE_SET",
        "image_metadata": "IMAGE_METADATA",
    }
    output_contracts = {"measurement_set": "MEASUREMENT_SET"}
    required_output_ports = frozenset({"measurement_set"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        anatomy = _mask_payload(inputs["anatomy_mask"])
        metadata = inputs["image_metadata"].payload
        composition = inputs["composition_map"].payload
        features = inputs["feature_set"].payload
        if not isinstance(metadata, ImageMetadata) or not isinstance(composition, Mapping) or not isinstance(features, Mapping):
            raise RuntimeIntegrationError("MLLE_INPUT_PAYLOAD_INVALID")
        measured = measure_mask_2d(
            anatomy["mask"],
            pixel_spacing_mm=metadata.pixel_spacing_mm,
            pixel_spacing_validated=False,
            measurement_source_type="UNVERIFIED_ANATOMY_CANDIDATE_MASK",
            geometry_ref=str(anatomy["mask_sha256"]),
        )
        payload = {
            **measured,
            "physical_units_valid": False,
            "unit": "PIXEL",
            "pixel_spacing_used": False,
            "input_feature_schema": features.get("feature_schema_id", NVCE_SCHEMA_ID),
            "composition_semantics": composition.get("membership_semantics"),
            "clinical_lesion_size_claim": False,
        }
        evidence = _base_evidence(inputs, context, {
            "method_version": MLLE_SCHEMA_ID,
            "measurement_plane": "2D_IMAGE_PLANE",
            "pixel_spacing_evidence": "NOT_VALIDATED_NOT_USED",
            "unit": "PIXEL",
            "uncertainty": "NOT_ESTIMATED",
        })
        return {"measurement_set": _envelope(self.module_id, "MEASUREMENT_SET", payload, evidence)}


class DetectionAdapter:
    """Connect full-field detector inputs while abstaining without a frozen model."""

    module_id = "detection"
    input_contracts = {
        "image_representation": "IMAGE_REPRESENTATION",
        "image_qc_report": "QC_REPORT",
        "annotation_set": "ANNOTATION_SET",
        "patient_split": "PATIENT_SPLIT",
    }
    output_contracts = {
        "detection_result": "DETECTION_RESULT",
        "lesion_candidates": "LESION_CANDIDATE_SET",
    }
    required_output_ports = frozenset({"detection_result"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        bundle = _image_bundle(inputs["image_representation"])
        annotation = inputs["annotation_set"].payload
        split = inputs["patient_split"].payload
        qc = inputs["image_qc_report"].payload
        if not isinstance(annotation, Mapping) or not isinstance(split, Mapping) or not isinstance(qc, QCReport):
            raise RuntimeIntegrationError("DETECTION_GOVERNANCE_INPUT_INVALID")
        split_hash = inputs["patient_split"].evidence["split_manifest_sha256"]
        task_id = str(annotation.get("task_id", "detection-lesion-localization"))
        frame = "IMAGE_PIXEL_XY_ZERO_BASED_HALF_OPEN"
        payload = {
            "status": "NOT_AVAILABLE",
            "availability": "NOT_AVAILABLE_NO_FROZEN_MODEL_BUNDLE",
            "reason_codes": ["NO_FROZEN_DETECTOR_MODEL_BUNDLE"],
            "task_id": task_id,
            "image_representation_id": bundle.modality_pixels.representation_id,
            "coordinate_frame": frame,
            "predictions": [],
            "full_field_search": True,
            "roi_restriction": False,
            "annotation_reference_available": True,
            "patient_split_available": True,
            "dataset_split_hash": split_hash,
            "diagnostic_interpretation": False,
        }
        evidence = _base_evidence(inputs, context, {
            "task_id": task_id,
            "model_and_version": "NO_FROZEN_MODEL_BUNDLE",
            "image_representation_id": bundle.modality_pixels.representation_id,
            "coordinate_frame": frame,
            "score_semantics": "NO_MODEL_NO_SCORE",
            "dataset_split_hash": split_hash,
        })
        return {
            "detection_result": _envelope(self.module_id, "DETECTION_RESULT", payload, evidence),
            "lesion_candidates": _envelope(
                self.module_id, "LESION_CANDIDATE_SET",
                {"status": "NOT_AVAILABLE", "reason_code": "DETECTION_MODEL_NOT_AVAILABLE"},
                evidence,
            ),
        }


class UncertaintyAdapter:
    """Report FCM membership ambiguity separately from missing model uncertainty."""

    module_id = "uncertainty"
    input_contracts = {
        "detection_result": "DETECTION_RESULT",
        "composition_map": "COMPOSITION_MAP",
        "measurement_set": "MEASUREMENT_SET",
    }
    output_contracts = {
        "uncertainty_report": "UNCERTAINTY_REPORT",
        "abstention_decision": "ABSTENTION_DECISION",
    }
    required_output_ports = frozenset({"uncertainty_report"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        detection = inputs["detection_result"].payload
        composition = inputs["composition_map"].payload
        measurement = inputs["measurement_set"].payload
        if not isinstance(detection, Mapping) or not isinstance(composition, Mapping) or not isinstance(measurement, Mapping):
            raise RuntimeIntegrationError("UNCERTAINTY_INPUT_PAYLOAD_INVALID")
        memberships = np.asarray(composition.get("memberships"), dtype=np.float64)
        _, mean_entropy = normalized_fuzzy_entropy(memberships)
        report = {
            "status": "PARTIAL",
            "components": [{
                "component_type": "FCM_MEMBERSHIP_AMBIGUITY",
                "method_version": "NORMALIZED_FUZZY_ENTROPY_1.0",
                "mean_normalized_entropy": mean_entropy,
                "semantics": "FUZZY_PARTITION_AMBIGUITY_NOT_PREDICTIVE_UNCERTAINTY",
            }],
            "detector_uncertainty": "NOT_AVAILABLE_NO_FROZEN_MODEL",
            "measurement_uncertainty": measurement.get("uncertainty", "NOT_ESTIMATED"),
            "calibrated_probability": False,
            "clinical_risk_probability": False,
        }
        evidence = _base_evidence(inputs, context, {
            "uncertainty_component_type": "FCM_MEMBERSHIP_AMBIGUITY",
            "method_version": "NORMALIZED_FUZZY_ENTROPY_1.0",
            "reference_and_calibration_scope": "SINGLE_IMAGE_UNSUPERVISED_PARTITION_NOT_CALIBRATED",
        })
        return {
            "uncertainty_report": _envelope(self.module_id, "UNCERTAINTY_REPORT", report, evidence),
            "abstention_decision": _envelope(
                self.module_id, "ABSTENTION_DECISION",
                {"decision": "ABSTAIN_ON_DETECTION", "reason_code": "NO_FROZEN_DETECTOR_MODEL_BUNDLE"},
                evidence,
            ),
        }


class QCOrchestratorAdapter:
    """Aggregate image QC and uncertainty limitations without rerunning models."""

    module_id = "qc_orchestrator"
    input_contracts = {
        "image_qc_report": "QC_REPORT",
        "uncertainty_report": "UNCERTAINTY_REPORT",
    }
    output_contracts = {"pipeline_qc_report": "QC_REPORT", "pipeline_decision": "QC_DECISION"}
    required_output_ports = frozenset({"pipeline_qc_report"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        image_report = inputs["image_qc_report"].payload
        uncertainty = inputs["uncertainty_report"].payload
        if not isinstance(image_report, QCReport) or not isinstance(uncertainty, Mapping):
            raise RuntimeIntegrationError("PIPELINE_QC_INPUT_INVALID")
        check = QCCheck(
            name="predictive_uncertainty_available",
            status=QCStatus.REVIEW_REQUIRED,
            message="Only FCM membership ambiguity is available; predictive uncertainty is not calibrated.",
            details={
                "membership_ambiguity_available": True,
                "detector_uncertainty": uncertainty.get("detector_uncertainty"),
                "calibrated_probability": False,
            },
            rule_id="PREDICTIVE_UNCERTAINTY_NOT_CALIBRATED",
        )
        uncertainty_qc = build_qc_report("uncertainty", [check])
        report = aggregate_stage_reports([image_report, uncertainty_qc], stage="integrated_pipeline")
        evidence = _base_evidence(inputs, context, _qc_evidence(report))
        decision = {
            "decision": report.status.value,
            "reason_codes": [
                item.rule_id or item.name
                for item in report.checks
                if item.status in {QCStatus.ABSTAIN, QCStatus.REVIEW_REQUIRED}
            ],
            "clinical_adequacy_assessed": False,
            "diagnostic_interpretation": False,
        }
        return {
            "pipeline_qc_report": _envelope(self.module_id, "QC_REPORT", report, evidence),
            "pipeline_decision": _envelope(self.module_id, "QC_DECISION", decision, evidence),
        }


class EvaluationAdapter:
    """Emit explicit non-availability until model, reference and frozen split exist."""

    module_id = "evaluation"
    input_contracts = {
        "detection_result": "DETECTION_RESULT",
        "measurement_set": "MEASUREMENT_SET",
        "pipeline_qc_report": "QC_REPORT",
    }
    output_contracts = {
        "evaluation_report": "EVALUATION_REPORT",
        "external_test_report": "EXTERNAL_TEST_REPORT",
    }
    required_output_ports = frozenset({"evaluation_report"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        detection = inputs["detection_result"].payload
        measurement = inputs["measurement_set"].payload
        qc = inputs["pipeline_qc_report"].payload
        if not isinstance(detection, Mapping) or not isinstance(measurement, Mapping) or not isinstance(qc, QCReport):
            raise RuntimeIntegrationError("EVALUATION_INPUT_PAYLOAD_INVALID")
        split_hash = str(detection.get("dataset_split_hash", "NOT_AVAILABLE"))
        report = {
            "status": "NOT_AVAILABLE",
            "reason_codes": ["NO_FROZEN_MODEL_OR_ADJUDICATED_REFERENCE"],
            "metrics": {},
            "confidence_intervals": "NOT_AVAILABLE",
            "reference_standard": "NOT_AVAILABLE_NO_APPROVED_ANNOTATION_REFERENCE",
            "analysis_unit": "IMAGE",
            "metric_definitions": "NOT_AVAILABLE_NO_EVALUABLE_MODEL_OUTPUT",
            "dataset_split_hash": split_hash,
            "measurement_summary": {
                "scope": measurement.get("measurement_scope"),
                "physical_units_valid": False,
            },
            "qc_status": qc.status.value,
            "malignancy": {
                "status": "BLOCKED",
                "decision": "NOT_AVAILABLE",
                "reason_code": "NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE",
            },
        }
        evidence = _base_evidence(inputs, context, {
            "reference_standard": report["reference_standard"],
            "analysis_unit": report["analysis_unit"],
            "metric_definitions": report["metric_definitions"],
            "confidence_intervals": "NOT_AVAILABLE",
            "dataset_split_hash": split_hash,
        })
        return {
            "evaluation_report": _envelope(self.module_id, "EVALUATION_REPORT", report, evidence),
            "external_test_report": _envelope(
                self.module_id, "EXTERNAL_TEST_REPORT",
                {"status": "NOT_AVAILABLE", "reason_code": "NO_FROZEN_EXTERNAL_TEST_EVIDENCE"},
                evidence,
            ),
        }


class ExperimentIntelligenceAdapter:
    """Bind the control-plane handoff; never creates or completes Registry records."""

    module_id = "experiment_intelligence"
    input_contracts = {
        "dataset_snapshot": "DATASET_SNAPSHOT",
        "task_definition": "TASK",
        "frozen_protocol": "FROZEN_PROTOCOL",
        "execution_adapter": "ALLOWLISTED_ADAPTER",
    }
    output_contracts = {
        "run_manifest": "RUN_MANIFEST",
        "result_bundle": "RESULT_BUNDLE",
        "artifact_manifest": "ARTIFACT_MANIFEST",
    }
    required_output_ports = frozenset({"result_bundle"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        dataset = inputs["dataset_snapshot"].payload
        task = inputs["task_definition"].payload
        protocol = inputs["frozen_protocol"].payload
        execution = inputs["execution_adapter"].payload
        if not all(isinstance(item, Mapping) for item in (dataset, task, protocol, execution)):
            raise RuntimeIntegrationError("EXPERIMENT_CONTROL_INPUT_INVALID")
        experiment_id = str(task.get("experiment_id", context.run_id))
        protocol_status = str(protocol.get("status", "UNKNOWN"))
        receipt = execution.get("verified_result_receipt")
        verified = isinstance(receipt, Mapping) and bool(receipt.get("run_manifest_sha256"))
        status = "VERIFIED_RESULT_AVAILABLE" if verified else "NOT_AVAILABLE"
        reason = None if verified else "NO_VERIFIED_EXPERIMENT_REGISTRY_RESULT_RECEIPT"
        payload = {
            "schema_version": "1.0",
            "status": status,
            "experiment_id": experiment_id,
            "run_id": context.run_id,
            "dataset_snapshot_sha256": context.dataset_snapshot_sha256,
            "frozen_protocol_sha256": context.frozen_protocol_sha256,
            "protocol_status": protocol_status,
            "allowlisted_adapter": execution.get("allowlisted") is True,
            "run_manifest_sha256": receipt.get("run_manifest_sha256") if verified else None,
            "artifact_hashes": list(receipt.get("artifact_hashes", [])) if verified else [],
            "typed_result_contract": "RESULT_BUNDLE.v1",
            "reason_code": reason,
            "registry_lifecycle_mutated": False,
        }
        context_hash = hashlib.sha256(
            json.dumps(context.evidence(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        evidence = _base_evidence(inputs, context, {
            "experiment_id": experiment_id,
            "typed_result_contract": "RESULT_BUNDLE.v1",
            "execution_context_sha256": context_hash,
        })
        return {
            "run_manifest": _envelope(
                self.module_id, "RUN_MANIFEST",
                {"status": "NOT_AVAILABLE", "reason_code": "NO_VERIFIED_RUN_MANIFEST"},
                evidence,
            ),
            "result_bundle": _envelope(self.module_id, "RESULT_BUNDLE", payload, evidence),
            "artifact_manifest": _envelope(
                self.module_id, "ARTIFACT_MANIFEST",
                {"status": "NOT_AVAILABLE", "artifacts": []},
                evidence,
            ),
        }


class ResearchInterfaceAdapter:
    """Prepare a path-free research dossier with task availability and limitations."""

    module_id = "research_interface"
    input_contracts = {
        "result_bundle": "RESULT_BUNDLE",
        "pipeline_qc_report": "QC_REPORT",
        "evaluation_report": "EVALUATION_REPORT",
    }
    output_contracts = {"research_dossier": "RESEARCH_DOSSIER"}
    required_output_ports = frozenset({"research_dossier"})

    def execute(self, inputs: Mapping[str, PortEnvelope],
                context: RuntimeContext) -> Mapping[str, PortEnvelope]:
        result = inputs["result_bundle"].payload
        qc = inputs["pipeline_qc_report"].payload
        evaluation = inputs["evaluation_report"].payload
        if not isinstance(result, Mapping) or not isinstance(qc, QCReport) or not isinstance(evaluation, Mapping):
            raise RuntimeIntegrationError("RESEARCH_DOSSIER_INPUT_INVALID")
        dossier = {
            "schema_version": "1.0",
            "run_id": context.run_id,
            "experiment_status": result.get("status", "NOT_AVAILABLE"),
            "pipeline_qc_status": qc.status.value,
            "evaluation_status": evaluation.get("status", "NOT_AVAILABLE"),
            "malignancy": {
                "status": "BLOCKED",
                "result": "NOT_AVAILABLE",
                "reason_code": "NO_VALID_LESION_LINKED_HISTOPATHOLOGY_REFERENCE",
            },
            "clinical_use": False,
            "diagnostic_interpretation": False,
            "source_paths_included": False,
            "patient_identifiers_included": False,
        }
        evidence = _base_evidence(inputs, context, {
            "dossier_schema": "RESEARCH_DOSSIER.v1",
            "malignancy_status": "BLOCKED",
        })
        return {"research_dossier": _envelope(self.module_id, "RESEARCH_DOSSIER", dossier, evidence)}
