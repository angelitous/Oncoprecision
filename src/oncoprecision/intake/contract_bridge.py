"""Dataset/Image/Task interoperability bridge over AIME and the canonical DataCatalog."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from oncoprecision.contract_validation import validate_contract_instance
from oncoprecision.datasets.catalog import evaluate_data_eligibility, load_data_catalog
from oncoprecision.governance.contracts import (
    DatasetAdmissionStatus, DatasetRecord, DeidentificationStatus,
    GovernanceEvidenceStatus, UsagePermission,
)


class ContractBridgeError(ValueError):
    """An intake or catalog record cannot be represented without inference."""


_TASK_FAMILIES = {
    "ORDINAL_IMAGE_CLASSIFICATION": "ORDINAL_CLASSIFICATION",
    "MULTICLASS_CLASSIFICATION": "MULTICLASS_CLASSIFICATION",
    "BINARY_CLASSIFICATION": "BINARY_CLASSIFICATION",
    "LESION_CLASSIFICATION": "BINARY_CLASSIFICATION",
    "OBJECT_DETECTION": "OBJECT_DETECTION",
    "SEMANTIC_SEGMENTATION": "SEMANTIC_SEGMENTATION",
    "MULTICLASS_SEMANTIC_SEGMENTATION": "SEMANTIC_SEGMENTATION",
    "INSTANCE_OR_SEMANTIC_SEGMENTATION": "INSTANCE_SEGMENTATION",
    "UNSUPERVISED_CLUSTERING": "UNSUPERVISED_CLUSTERING",
    "FEATURE_EXTRACTION_AND_STABILITY": "FEATURE_STABILITY",
    "DETERMINISTIC_MEASUREMENT": "DETERMINISTIC_MEASUREMENT",
    "PHYSICAL_MEASUREMENT_NOT_ML_TRAINING": "PHYSICAL_MEASUREMENT",
    "CALIBRATION_AND_OUT_OF_DISTRIBUTION": "CALIBRATION_OOD",
}


def _str(value: Any, fallback: str = "UNKNOWN") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else fallback


def _contract_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = re.sub(r"[^A-Za-z0-9.:-]+", "-", value.strip())
    return normalized[:128] or None


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _str(value, "item").lower()).strip("-")[:96]


def _eligibility_decision(
    result: Mapping[str, Any],
    *,
    accepted: bool,
    dataset_ready: bool,
) -> str:
    decision = result.get("decision")
    if isinstance(decision, str) and decision.startswith("BLOCKED"):
        return "BLOCKED"
    if decision == "EXPLORATORY_ONLY":
        return "NOT_ASSESSED"
    if decision == "READY_FOR_TASK_ADAPTER" and accepted and dataset_ready:
        return "ELIGIBLE"
    return "POTENTIAL_AFTER_AUDIT"


def _eligibility_blockers(result: Mapping[str, Any], decision: str) -> list[str]:
    blockers = list(result.get("missing_evidence", []))
    if decision != "ELIGIBLE":
        blockers.append(_str(result.get("decision"), "NOT_ELIGIBLE"))
    if decision == "NOT_ASSESSED":
        blockers.append("EXPLORATORY_ONLY")
    return sorted(set(str(item) for item in blockers if str(item)))


def _reference(value: Any) -> str:
    raw = _str(value, "").upper()
    if "NONE" in raw or "EXPLORATORY" in raw:
        return "NONE_EXPLORATORY"
    if "PATHOLOGY" in raw or "HISTOPATHOLOGY" in raw:
        return "PATHOLOGY_LINKED_HISTOPATHOLOGY"
    if "TISSUE_MASK" in raw:
        return "EXPERT_TISSUE_MASK"
    if "PIXEL_MASK" in raw:
        return "DUAL_READER_ADJUDICATED_MASK"
    if any(term in raw for term in ("SPATIAL", "BOX", "CONTOUR")):
        return "READER_ADJUDICATED_SPATIAL_ANNOTATION"
    if "DENSITY" in raw or "READER" in raw:
        return "SOURCE_READER_LABEL"
    if "TRACEABLE" in raw or "DOSIMETRY" in raw or "PHYSICAL_MEASUREMENT" in raw:
        return "TRACEABLE_PHYSICAL_MEASUREMENT"
    if "PHANTOM" in raw or "GEOMETRY" in raw:
        return "KNOWN_GEOMETRY_PHANTOM"
    if "REPEAT_ACQUISITION" in raw:
        return "REPEAT_ACQUISITION"
    return "NONE_EXPLORATORY"


def _annotation_types(reference_type: str) -> list[str]:
    return {
        "NONE_EXPLORATORY": ["OTHER"],
        "SOURCE_READER_LABEL": ["READER_CATEGORY"],
        "DUAL_READER_ADJUDICATED_MASK": ["PIXEL_MASK"],
        "EXPERT_TISSUE_MASK": ["PIXEL_MASK"],
        "READER_ADJUDICATED_SPATIAL_ANNOTATION": ["BOUNDING_BOX"],
        "PATHOLOGY_LINKED_HISTOPATHOLOGY": ["PATHOLOGY_LINK"],
        "KNOWN_GEOMETRY_PHANTOM": ["PHANTOM_MEASUREMENT"],
        "REPEAT_ACQUISITION": ["OTHER"],
        "TRACEABLE_PHYSICAL_MEASUREMENT": ["PHANTOM_MEASUREMENT"],
    }[reference_type]


def _analysis_unit(family: str, target: str) -> str:
    family, target = family.upper(), target.upper()
    if family == "OBJECT_DETECTION":
        return "FINDING"
    if "SEGMENTATION" in family or "MASK" in target or "CLUSTER" in family:
        return "PIXEL"
    if "LESION" in target:
        return "FINDING"
    if "PHYSICAL" in family or "PHANTOM" in target:
        return "ACQUISITION_BLOCK"
    if "MEASUREMENT" in family:
        return "IMAGE"
    if "FEATURE" in family:
        return "FEATURE"
    return "IMAGE"


def _split_policy(split_unit: str) -> dict[str, Any]:
    value = split_unit.upper()
    if value.startswith("PATIENT"):
        return {
            "split_unit": "PATIENT",
            "required_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
            "patient_linkage_required": True,
            "sealed_test_required": True,
        }
    if "ACQUISITION_BLOCK" in value or "MEASUREMENT_BLOCK" in value:
        return {
            "split_unit": "ACQUISITION_BLOCK",
            "required_strategy": "INDEPENDENT_ACQUISITION_BLOCKS",
            "patient_linkage_required": False,
            "sealed_test_required": False,
        }
    return {
        "split_unit": "TEST_CASE",
        "required_strategy": "NO_SPLIT_SOFTWARE_CONTRACT_TEST",
        "patient_linkage_required": False,
        "sealed_test_required": False,
    }


def _task_contract(
    task: Mapping[str, Any],
    bindings: Sequence[Mapping[str, Any]],
    policy_version: str,
) -> dict[str, Any]:
    task_id = _str(task.get("task_id"), "")
    family_raw = _str(task.get("family"), "").upper()
    family = _TASK_FAMILIES.get(family_raw)
    if not task_id or family is None:
        raise ContractBridgeError("TASK_ID_OR_FAMILY_NOT_MAPPED")
    reference = _reference(task.get("reference_standard"))
    reference_id = f"{task_id}-reference-v1"
    metrics = task.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        metrics = ["NOT_APPLICABLE"]
    endpoints = [
        {
            "endpoint_id": f"{task_id}-{_slug(metric)}"[:128],
            "role": "PRIMARY" if index == 0 else "SECONDARY",
            "metric": str(metric),
            "reference_standard_id": reference_id,
        }
        for index, metric in enumerate(metrics)
    ]
    reference_required = reference != "NONE_EXPLORATORY"
    annotation_types = _annotation_types(reference)
    raw_reference = _str(task.get("reference_standard"), "").upper()
    if "CONTOUR" in raw_reference:
        annotation_types = ["CONTOUR"]
    if family in {"SEMANTIC_SEGMENTATION", "INSTANCE_SEGMENTATION"}:
        annotation_types = sorted(set([*annotation_types, "PIXEL_MASK"]))
    coordinate_required = family in {
        "OBJECT_DETECTION", "SEMANTIC_SEGMENTATION", "INSTANCE_SEGMENTATION"
    } or any(token in _str(task.get("reference_standard"), "").upper() for token in ("SPATIAL", "CONTOUR", "LESION"))
    full_field = _str(task.get("requires_full_field"), "").upper() in {
        "YES", "TILED_WITH_INVERTIBLE_COORDINATES_IF_NEEDED", "NO_VALIDATED_ROI"
    }
    return {
        "schema_version": "1.0",
        "contract_type": "TASK",
        "task_id": task_id,
        "task_version": "1.0.0",
        "pathway_id": _str(task.get("pathway")),
        "task_family": family,
        "target": {
            "name": _str(task.get("target"), task_id),
            "description": (
                f"Registry target: {_str(task.get('target'))}. "
                f"Candidate method: {_str(task.get('candidate_method'))}. "
                f"Loss: {_str(task.get('loss'))}."
            ),
            "analysis_unit": _analysis_unit(family_raw, _str(task.get("target"), "")),
            "claim_boundary": "Retrospective research only; not a medical device and not for clinical use.",
        },
        "inputs": {
            "required_contracts": ["DATASET"] if family == "PHYSICAL_MEASUREMENT" else ["DATASET", "IMAGE"],
            "accepted_representation_roles": ["NATIVE_FOR_PROCESSING"],
            "requires_full_field": full_field,
            "requires_coordinate_provenance": coordinate_required,
        },
        "labels": {
            "ontology_id": f"{task_id}-ontology-v1",
            "annotation_types": annotation_types,
            "missing_annotation_semantics": "UNKNOWN_NOT_NEGATIVE" if reference_required else "NOT_APPLICABLE",
            "negative_states": ["POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"],
        },
        "reference_standard": {
            "reference_standard_id": reference_id,
            "type": reference,
            "adjudication_status": "REQUIRES_REVIEW" if reference_required else "NOT_APPLICABLE",
            "minimum_evidence": [
                f"Registry reference standard: {_str(task.get('reference_standard'))}.",
                "Source annotation, coordinate and patient-linkage semantics require independent audit.",
            ],
        },
        "dataset_eligibility": [
            {
                "dataset_id": binding["dataset_id"],
                "dataset_version": binding["dataset_version"],
                "decision": binding["decision"],
                "registry_version": policy_version,
                "reference_standard_id": reference_id,
                "evidence_refs": [],
                "blockers": list(binding["blockers"]),
            }
            for binding in bindings
        ],
        "split_policy": _split_policy(_str(task.get("split_unit"), "PATIENT")),
        "endpoints": endpoints,
        "status": "SPECIFIED",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _image_contract(
    image: Any,
    manifest: Mapping[str, Any],
    dataset_id: str,
    dataset_version: str,
    created_at: str,
) -> dict[str, Any]:
    meta = getattr(image, "dicom_metadata", None)
    if meta is None:
        raise ContractBridgeError("IMAGE_DICOM_METADATA_UNAVAILABLE")
    image_id = _contract_id(getattr(image, "image_internal_id", None))
    file_hash = _str(getattr(image, "source_file_sha256", None), "")
    if not image_id or image_id == "UNKNOWN" or not re.fullmatch(r"[0-9a-f]{64}", file_hash):
        raise ContractBridgeError("IMAGE_PSEUDONYM_OR_SOURCE_HASH_INVALID")
    manifest_entries = manifest.get("entries")
    if not isinstance(manifest_entries, list):
        raise ContractBridgeError("INTAKE_MANIFEST_ENTRIES_MISSING")
    entry = next(
        (item for item in manifest_entries if isinstance(item, Mapping) and item.get("file_sha256") == file_hash),
        None,
    )
    if entry is None:
        raise ContractBridgeError("IMAGE_SOURCE_NOT_IN_INTAKE_MANIFEST")
    pixels = image.stored_pixels
    if len(pixels.shape) != 2 or min(int(value) for value in pixels.shape) < 1:
        raise ContractBridgeError("IMAGE_PIXEL_SHAPE_INVALID")
    rows, columns = int(pixels.shape[0]), int(pixels.shape[1])
    bits_allocated, bits_stored = int(meta.bits_allocated or 0), int(meta.bits_stored or 0)
    samples_per_pixel = meta.samples_per_pixel
    if samples_per_pixel is None or int(samples_per_pixel) < 1:
        raise ContractBridgeError("IMAGE_SAMPLES_PER_PIXEL_INVALID")
    byte_size = entry.get("file_size_bytes")
    if not isinstance(byte_size, int) or isinstance(byte_size, bool) or byte_size < 1:
        raise ContractBridgeError("IMAGE_SOURCE_BYTE_SIZE_INVALID")
    high_bit = int(meta.high_bit if meta.high_bit is not None else bits_stored - 1)
    if bits_allocated not in {8, 16, 32} or bits_stored < 1:
        raise ContractBridgeError("IMAGE_PIXEL_BIT_METADATA_INVALID")
    view = _str(meta.view_position, "UNKNOWN").upper()
    if view not in {"CC", "MLO", "LMLO", "RMLO", "ML", "LM", "RM", "XCCL", "XCCM", "UNKNOWN"}:
        view = "UNKNOWN"
    laterality = _str(meta.laterality, "UNKNOWN").upper()
    if laterality not in {"L", "R", "B", "U", "UNKNOWN"}:
        laterality = "UNKNOWN"
    spacing = None
    if meta.pixel_spacing_mm:
        values = [float(meta.pixel_spacing_mm[0]), float(meta.pixel_spacing_mm[1])]
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ContractBridgeError("IMAGE_PIXEL_SPACING_INVALID")
        spacing = {
            "value_mm": values,
            "source_tag": "PixelSpacing",
            "measurement_plane": "PATIENT_OBJECT",
        }
    elif meta.imager_pixel_spacing_mm:
        values = [float(meta.imager_pixel_spacing_mm[0]), float(meta.imager_pixel_spacing_mm[1])]
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ContractBridgeError("IMAGE_IMAGER_PIXEL_SPACING_INVALID")
        spacing = {
            "value_mm": values,
            "source_tag": "ImagerPixelSpacing",
            "measurement_plane": "DETECTOR",
        }
    checks = getattr(image.qc_report, "checks", ())
    reasons = sorted({
        re.sub(r"[^A-Z0-9_]+", "_", _str(getattr(check, "rule_id", None) or getattr(check, "name", None), "QC_REVIEW")).strip("_")
        for check in checks
        if _str(getattr(getattr(check, "status", None), "value", getattr(check, "status", None)), "PASS") != "PASS"
    })
    representation_id = _contract_id(pixels.representation_id)
    input_representation_id = _contract_id(pixels.input_representation_id) or "source-pixel-data"
    if representation_id is None:
        raise ContractBridgeError("IMAGE_REPRESENTATION_ID_INVALID")
    pixel_representation = (
        "SIGNED" if meta.pixel_representation == 1 else
        "UNSIGNED" if meta.pixel_representation == 0 else "UNKNOWN"
    )
    photo = _str(meta.photometric_interpretation, "UNKNOWN").upper()
    if photo not in {"MONOCHROME1", "MONOCHROME2", "RGB", "PALETTE_COLOR", "UNKNOWN"}:
        photo = "UNKNOWN"
    qc_status = _str(getattr(getattr(image.qc_report, "status", None), "value", getattr(image.qc_report, "status", None)), "NOT_ASSESSED")
    if qc_status not in {"PASS", "WARNING", "REVIEW_REQUIRED", "ABSTAIN", "NOT_ASSESSED"}:
        qc_status = "NOT_ASSESSED"
    contract = {
        "schema_version": "1.0",
        "contract_type": "IMAGE",
        "image_id": image_id,
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "source_asset": {
            "asset_ref": f"asset:{file_hash}",
            "sha256": file_hash,
            "byte_size": byte_size,
            "media_type": "application/dicom",
        },
        "dicom": {
            "modality": _str(meta.modality),
            "sop_class_uid": meta.sop_class_uid,
            "transfer_syntax_uid": meta.transfer_syntax_uid,
            "view_position": view,
            "laterality": laterality,
        },
        "representation": {
            "representation_id": representation_id,
            "representation_role": "NATIVE_FOR_PROCESSING",
            "parent_representation_id": None,
            "rows": rows,
            "columns": columns,
            "samples_per_pixel": int(samples_per_pixel),
            "bits_allocated": bits_allocated,
            "bits_stored": bits_stored,
            "high_bit": high_bit,
            "pixel_representation": pixel_representation,
            "photometric_interpretation": photo,
            "decoded_dtype": _str(pixels.dtype),
            "decoded_pixel_sha256": _str(pixels.pixel_sha256),
        },
        "coordinate_frame": {
            "frame_id": f"{image_id}:source-grid"[:128],
            "coordinate_system": "IMAGE_PIXEL_XY",
            "origin": "UPPER_LEFT",
            "indexing": "ZERO_BASED",
            "box_convention": "XYXY_HALF_OPEN",
            "width": columns,
            "height": rows,
        },
        "pixel_spacing": spacing,
        "transformations": [{
            "transform_id": f"{representation_id}-decode"[:128],
            "transform_type": "OTHER",
            "input_representation_id": input_representation_id,
            "output_representation_id": representation_id,
            "input_frame_id": f"{image_id}:source-grid"[:128],
            "output_frame_id": f"{image_id}:source-grid"[:128],
            "parameters_sha256": hashlib.sha256(json.dumps({
                "transform_name": _str(pixels.transform_name),
                "algorithm_version": _str(pixels.algorithm_version),
                "parameters": pixels.parameters,
                "input_representation_id": input_representation_id,
                "potentially_lossy": pixels.potentially_lossy,
            }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest(),
            "invertible": True,
        }],
        "quality": {
            "decode_status": "DECODED",
            "qc_status": qc_status,
            "reason_codes": reasons,
        },
        "created_at": created_at,
    }
    patient_key = _contract_id(getattr(image, "patient_internal_id", None))
    exam_key = _contract_id(getattr(image, "study_internal_id", None))
    if patient_key is not None:
        contract["patient_key"] = patient_key
    if exam_key is not None:
        contract["exam_key"] = exam_key
    return contract


def build_contract_bundle(
    dataset_record: DatasetRecord,
    research_output: Any,
    *,
    evidence: Mapping[str, Any] | None = None,
    evidence_refs: Sequence[Mapping[str, Any]] = (),
    identity_key_version: str = "UNKNOWN",
    dataset_record_path: str | Path | None = None,
    catalog: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate Dataset → Image → Task contracts from a completed intake run.

    When a DatasetRecord path is supplied, the DataCatalog reads that exact
    persisted record through its authoritative admission interface. The
    persisted record must match the in-memory record used by AIME.
    """
    dataset_record.validate()
    if dataset_record_path is not None:
        try:
            persisted_record = DatasetRecord.from_dict(
                json.loads(Path(dataset_record_path).read_text(encoding="utf-8"))
            )
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError, KeyError) as exc:
            raise ContractBridgeError("DATASET_RECORD_PATH_INVALID") from exc
        if persisted_record.to_dict() != dataset_record.to_dict():
            raise ContractBridgeError("DATASET_RECORD_PATH_MISMATCH")
    source_catalog = dict(catalog) if catalog is not None else load_data_catalog()
    evidence_values = dict(evidence or {})
    refs = [dict(item) for item in evidence_refs]
    if any(set(item) != {"ref_id", "kind", "sha256"} for item in refs):
        raise ContractBridgeError("DATASET_EVIDENCE_REFERENCE_FIELDS_INVALID")
    profiles, tasks = source_catalog.get("datasets"), source_catalog.get("tasks")
    if not isinstance(profiles, list) or not isinstance(tasks, list):
        raise ContractBridgeError("DATA_CATALOG_SHAPE_INVALID")
    profile = next((p for p in profiles if isinstance(p, Mapping) and p.get("dataset_id") == dataset_record.dataset_id), None)
    if profile is None:
        raise ContractBridgeError("DATASET_NOT_IN_SOURCE_CATALOG")
    manifest = research_output.manifest
    if not isinstance(manifest, Mapping) or not re.fullmatch(r"[0-9a-f]{64}", _str(manifest.get("manifest_sha256"), "")):
        raise ContractBridgeError("INTAKE_MANIFEST_INVALID")
    created_at = _str(manifest.get("created_utc"), datetime.now(timezone.utc).isoformat())
    version = _str(dataset_record.version)
    policy_version = _str(source_catalog.get("policy_version"), "UNKNOWN")
    source_gates = profile.get("required_evidence", [])
    if not isinstance(source_gates, list):
        raise ContractBridgeError("SOURCE_EVIDENCE_GATES_INVALID")
    source_evidence_complete = all(evidence_values.get(gate) is True for gate in source_gates)
    accepted = dataset_record.admission_status is DatasetAdmissionStatus.ACCEPTED
    intake_governance = research_output.governance
    synthetic = dataset_record.deidentification_status is DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA
    deid_verified = (
        synthetic
        or (
            dataset_record.deidentification_status is DeidentificationStatus.VERIFIED_FOR_RESEARCH
            and isinstance(intake_governance, Mapping)
            and intake_governance.get("deidentification_verified") is True
            and evidence_values.get("privacy_reviewed") is True
        )
    )
    linkage_na = (
        dataset_record.dataset_id == "mammography-phantom-repeat-blocks"
        and evidence_values.get("patient_linkage_not_applicable") is True
    )
    linkage_verified = evidence_values.get("patient_linkage_verified") is True or linkage_na
    rights_authorized = (
        accepted
        and dataset_record.academic_research_use_gate == "PASS"
        and source_evidence_complete
        and bool(refs)
        and (evidence_values.get("rights_and_license_reviewed") is True or evidence_values.get("source_rights_verified") is True)
        and evidence_values.get("local_authorization_approved") is True
    )
    if dataset_record.deidentification_status is DeidentificationStatus.REJECTED:
        deid_status = "FAILED"
    elif synthetic:
        deid_status = "NOT_APPLICABLE"
    elif deid_verified:
        deid_status = "VERIFIED"
    else:
        deid_status = "REQUIRES_REVIEW"
    if linkage_na:
        grouping, scheme, linkage = "ACQUISITION_BLOCK", "NOT_APPLICABLE", "NOT_APPLICABLE"
    else:
        grouping, scheme = "PATIENT", "HMAC_SHA256"
        manifest_entries = manifest.get("entries", [])
        has_pseudonyms = any(isinstance(item, Mapping) and bool(item.get("patient_internal_id")) for item in manifest_entries)
        linkage = "VERIFIED" if linkage_verified else "PARTIAL" if has_pseudonyms else "UNVERIFIED"
    local_auth = (
        "APPROVED"
        if evidence_values.get("local_authorization_approved") is True and dataset_record.authorization_evidence_reference
        else "REQUIRES_REVIEW"
    )
    ethics = (
        "DENIED" if dataset_record.ethics_status is GovernanceEvidenceStatus.REJECTED
        else "NOT_APPLICABLE" if dataset_record.ethics_status is GovernanceEvidenceStatus.NOT_APPLICABLE
        else "APPROVED" if dataset_record.ethics_status is GovernanceEvidenceStatus.APPROVED and evidence_values.get("ethics_approval_verified") is True
        else "REQUIRES_REVIEW"
    )
    consent = (
        "DENIED" if dataset_record.consent_status is GovernanceEvidenceStatus.REJECTED
        else "NOT_APPLICABLE" if dataset_record.consent_status is GovernanceEvidenceStatus.NOT_APPLICABLE
        else "APPROVED" if dataset_record.consent_status is GovernanceEvidenceStatus.APPROVED and evidence_values.get("consent_status_verified") is True
        else "REQUIRES_REVIEW"
    )
    privacy = "APPROVED" if deid_verified and (synthetic or evidence_values.get("privacy_reviewed") is True) else "REQUIRES_REVIEW"
    profile_rights = _str(profile.get("rights_status"), "").upper()
    if rights_authorized:
        rights = "AUTHORIZED"
    elif (
        dataset_record.academic_use is UsagePermission.PROHIBITED
        or "PROHIBIT" in profile_rights
    ):
        rights = "PROHIBITED"
    elif "RESTRICT" in profile_rights:
        rights = "RESTRICTED"
    else:
        rights = "REQUIRES_REVIEW"
    ready = (
        accepted and rights == "AUTHORIZED" and local_auth == "APPROVED"
        and ethics in {"APPROVED", "NOT_APPLICABLE"}
        and consent in {"APPROVED", "NOT_APPLICABLE"}
        and privacy == "APPROVED" and deid_status in {"VERIFIED", "NOT_APPLICABLE"}
        and linkage in {"VERIFIED", "NOT_APPLICABLE"}
    )
    dataset_status = (
        "BLOCKED" if dataset_record.admission_status is DatasetAdmissionStatus.REJECTED
        else "ACCEPTED" if ready else "UNDER_REVIEW"
    )
    access_policy = _str(profile.get("access_policy"), "").upper()
    access_model = (
        "LOCAL_GENERATED" if "LOCAL" in access_policy or "GENERATED" in access_policy
        else "CREDENTIALED" if any(word in access_policy for word in ("CREDENTIAL", "DUA", "REGISTERED"))
        else "INSTITUTIONAL" if "INSTITUTION" in access_policy
        else "PUBLIC" if "OPEN" in access_policy or "PUBLIC" in access_policy
        else "UNKNOWN"
    )
    license_id = dataset_record.license_id if _str(dataset_record.license_id).upper() != "UNKNOWN" else _str(profile.get("license_id"))
    if _str(dataset_record.permitted_use_scope).upper() != "UNKNOWN":
        permitted_scope = [dataset_record.permitted_use_scope]
    elif dataset_record.academic_use is UsagePermission.ALLOWED:
        permitted_scope = ["RETROSPECTIVE_RESEARCH"]
    else:
        permitted_scope = []
    entries = manifest.get("entries") if isinstance(manifest.get("entries"), list) else []
    modality_scope = sorted({_str(item.get("modality")) for item in entries if isinstance(item, Mapping)})
    if not modality_scope:
        modality_scope = [dataset_record.modality if dataset_record.modality != "UNKNOWN" else "UNKNOWN"]
    representation_scope = ["2D_FFDM"] if any(isinstance(item, Mapping) and item.get("acquisition_support") == "MAMMOGRAPHY_2D" for item in entries) else ["UNKNOWN"]

    task_evaluations: dict[tuple[str, str], dict[str, Any]] = {}
    dataset_task_eligibility = []
    for pair in profile.get("task_bindings", []):
        task_id = _str(pair.get("task_id"), "")
        if not task_id:
            continue
        evaluation = evaluate_data_eligibility(
            task_id=task_id,
            dataset_id=dataset_record.dataset_id,
            evidence=evidence_values,
            dataset_record_path=dataset_record_path,
        )
        task_evaluations[(task_id, dataset_record.dataset_id)] = evaluation
        decision = _eligibility_decision(evaluation, accepted=accepted, dataset_ready=ready)
        blockers = list(evaluation.get("missing_evidence", []))
        if decision != "ELIGIBLE":
            blockers.append(_str(evaluation.get("decision"), "NOT_ELIGIBLE"))
        if decision == "NOT_ASSESSED":
            blockers.append("EXPLORATORY_ONLY")
        dataset_task_eligibility.append({
            "task_id": task_id,
            "task_version": "1.0.0",
            "registry_version": policy_version,
            "decision": decision,
            "reference_standard_id": f"{task_id}-reference-v1",
            "evidence_refs": refs,
            "blockers": sorted(set(blockers)),
        })

    dataset_contract = {
        "schema_version": "1.0", "contract_type": "DATASET",
        "dataset_id": dataset_record.dataset_id, "dataset_version": version,
        "source": {
            "publisher": _str(profile.get("name")),
            "title": _str(profile.get("name")),
            "release": version,
            "citation": _str(profile.get("source_reference")),
            "access_reference": _str(profile.get("source_identifier")),
        },
        "access": {
            "access_model": access_model, "rights_status": rights, "license_id": license_id,
            "license_reference": dataset_record.license_reference,
            "permitted_use_scope": permitted_scope,
            "redistribution": _str(dataset_record.redistribution_conditions),
            "dua_required": any(word in access_policy for word in ("DUA", "CREDENTIAL", "REGISTERED", "INSTITUTION")),
            "evidence_refs": refs,
        },
        "governance": {
            "local_authorization_status": local_auth, "ethics_status": ethics,
            "consent_status": consent, "privacy_review_status": privacy,
            "deidentification_status": deid_status,
            "permitted_environments": ["CONTROLLED_LOCAL"], "evidence_refs": refs,
        },
        "identity": {
            "grouping_unit": grouping, "pseudonymization_scheme": scheme,
            "key_version": _str(identity_key_version), "linkage_status": linkage,
            "uniqueness_scope": "SOURCE_DATASET_VERSION",
        },
        "inventory": {
            "manifest_ref": "dataset_manifest.json",
            "manifest_sha256": manifest["manifest_sha256"],
            "expected_asset_count": int(manifest.get("expected_file_count", 0)),
            "observed_asset_count": int(manifest.get("file_count", len(entries))),
            "modality_scope": modality_scope, "representation_scope": representation_scope,
        },
        "annotation_sets": [], "task_eligibility": dataset_task_eligibility,
        "record_status": dataset_status, "created_at": created_at, "updated_at": created_at,
    }

    images = [
        _image_contract(image, manifest, dataset_record.dataset_id, version, created_at)
        for image in research_output.images
    ]
    profile_by_id = {
        item["dataset_id"]: item for item in profiles
        if isinstance(item, Mapping) and isinstance(item.get("dataset_id"), str)
    }
    task_contracts = []
    for task in tasks:
        if not isinstance(task, Mapping):
            continue
        task_id = _str(task.get("task_id"), "")
        if not task_id:
            continue
        bindings = []
        for dataset_profile in profile_by_id.values():
            target_dataset_id = dataset_profile["dataset_id"]
            if task_id not in dataset_profile.get("candidate_tasks", []):
                bindings.append({
                    "dataset_id": target_dataset_id,
                    "dataset_version": (
                        version
                        if target_dataset_id == dataset_record.dataset_id
                        else _str(dataset_profile.get("source_version"))
                    ),
                    "decision": "BLOCKED",
                    "blockers": ["TASK_DATASET_PAIR_NOT_REGISTERED"],
                })
                continue
            evaluation = task_evaluations.get((task_id, target_dataset_id))
            if evaluation is None:
                evaluation = evaluate_data_eligibility(
                    task_id=task_id,
                    dataset_id=target_dataset_id,
                    evidence=evidence_values,
                    dataset_record_path=(
                        dataset_record_path
                        if target_dataset_id == dataset_record.dataset_id
                        else None
                    ),
                )
            binding_decision = _eligibility_decision(
                evaluation,
                accepted=accepted if target_dataset_id == dataset_record.dataset_id else False,
                dataset_ready=ready if target_dataset_id == dataset_record.dataset_id else False,
            )
            blockers = list(evaluation.get("missing_evidence", []))
            if binding_decision != "ELIGIBLE":
                blockers.append(_str(evaluation.get("decision"), "NOT_ELIGIBLE"))
            if binding_decision == "NOT_ASSESSED":
                blockers.append("EXPLORATORY_ONLY")
            bindings.append({
                "dataset_id": target_dataset_id,
                "dataset_version": (
                    version
                    if target_dataset_id == dataset_record.dataset_id
                    else _str(dataset_profile.get("source_version"))
                ),
                "decision": binding_decision,
                "blockers": sorted(set(blockers)),
            })
        task_contracts.append(_task_contract(task, bindings, policy_version))

    reports = {
        "dataset": validate_contract_instance(dataset_contract, "DATASET"),
        "images": [validate_contract_instance(item, "IMAGE") for item in images],
        "tasks": [validate_contract_instance(item, "TASK") for item in task_contracts],
    }
    errors = []
    if reports["dataset"]["validation_status"] != "PASS":
        errors.extend(f"DATASET:{item['code']}:{item['path']}" for item in reports["dataset"]["errors"])
    for key in ("images", "tasks"):
        for index, report in enumerate(reports[key]):
            if report["validation_status"] != "PASS":
                errors.extend(f"{key.upper()}[{index}]:{item['code']}:{item['path']}" for item in report["errors"])

    # Enforce cross-document references after the independent schema checks.
    dataset_id = dataset_contract["dataset_id"]
    dataset_version = dataset_contract["dataset_version"]
    image_ids = [item["image_id"] for item in images]
    if len(image_ids) != len(set(image_ids)):
        errors.append("BUNDLE:DUPLICATE_IMAGE_ID")
    for index, image_contract in enumerate(images):
        if image_contract["dataset_id"] != dataset_id or image_contract["dataset_version"] != dataset_version:
            errors.append(f"BUNDLE:IMAGE_DATASET_BINDING_MISMATCH:{index}")
    dataset_task_map = {
        item["task_id"]: item
        for item in dataset_task_eligibility
    }
    if len(dataset_task_map) != len(dataset_task_eligibility):
        errors.append("BUNDLE:DUPLICATE_DATASET_TASK_BINDING")
    task_id_map = {item["task_id"]: item for item in task_contracts}
    if len(task_id_map) != len(task_contracts):
        errors.append("BUNDLE:DUPLICATE_TASK_ID")
    if set(dataset_task_map) - set(task_id_map):
        errors.append("BUNDLE:DATASET_TASK_NOT_IN_TASK_CATALOG")
    for task_id, task_contract in task_id_map.items():
        task_bindings = [
            item for item in task_contract["dataset_eligibility"]
            if item["dataset_id"] == dataset_id
        ]
        if len(task_bindings) > 1:
            errors.append(f"BUNDLE:DUPLICATE_TASK_DATASET_BINDING:{task_id}")
        if task_id in dataset_task_map and task_bindings:
            if task_bindings[0]["decision"] != dataset_task_map[task_id]["decision"]:
                errors.append(f"BUNDLE:TASK_DATASET_DECISION_MISMATCH:{task_id}")
            if task_bindings[0]["dataset_version"] != dataset_version:
                errors.append(f"BUNDLE:TASK_DATASET_VERSION_MISMATCH:{task_id}")

    return {
        "schema_version": "1.0",
        "bundle_status": "PASS" if not errors else "FAIL",
        "dataset_contract": dataset_contract,
        "image_contracts": images,
        "task_contracts": task_contracts,
        "validation_report": {
            "status": "PASS" if not errors else "FAIL",
            "contract_counts": {"dataset": 1, "image": len(images), "task": len(task_contracts)},
            "errors": errors,
            "limitations": [
                "Structural validation does not grant data-use rights or replace AIME DatasetRecord admission.",
                "Task eligibility remains governed by the canonical DataCatalog and its source/task evidence gates.",
                "HMAC pseudonyms are not proof of anonymity or verified patient linkage.",
                "No annotations or labels are created by this bridge; absent references remain unknown.",
                "The AIME manifest has no independent expected-asset count; expected_asset_count=0 means not declared, not an expected empty dataset.",
                "A contract PASS is not model training, external validation or clinical performance evidence.",
            ],
        },
    }
