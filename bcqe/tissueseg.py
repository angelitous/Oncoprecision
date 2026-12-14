"""Expert tissue annotation intake and nnU-Net eligibility gates.

No anatomical classes are imposed here. A breast-radiologist-reviewed ontology
and pixel masks are prerequisites; BI-RADS density and lesion boxes are rejected.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import numpy as np

TISSUESEG_CONTRACT_ID = "TC04-TSEG-001"
TISSUESEG_ANNOTATION_SCHEMA = "TC04_TISSUE_ANNOTATION_1.0.0"


def _sha256(array: np.ndarray) -> str:
    value = np.ascontiguousarray(array)
    return hashlib.sha256(value.tobytes()).hexdigest()


def validate_tissue_ontology(ontology: dict[str, Any]) -> dict[str, Any]:
    required = {"ontology_id", "version", "approved_by_role", "classes"}
    missing = required - set(ontology)
    if missing:
        raise ValueError(f"Ontology missing fields {sorted(missing)}")
    if ontology["approved_by_role"] not in {"BREAST_RADIOLOGIST", "MULTIDISCIPLINARY_ADJUDICATION_PANEL"}:
        raise ValueError("Tissue ontology requires breast-radiologist or adjudication-panel approval.")
    classes = ontology["classes"]
    if not isinstance(classes, list) or len(classes) < 2:
        raise ValueError("At least two explicitly defined tissue classes are required.")
    ids, names = [], []
    for item in classes:
        if not {"label_id", "name", "definition"} <= set(item):
            raise ValueError("Each ontology class requires label_id, name, and definition.")
        label_id = int(item["label_id"])
        if label_id <= 0 or not str(item["name"]).strip() or not str(item["definition"]).strip():
            raise ValueError("Class IDs/names/definitions must be valid; zero is reserved for background.")
        ids.append(label_id)
        names.append(str(item["name"]).strip().casefold())
    if len(set(ids)) != len(ids) or len(set(names)) != len(names):
        raise ValueError("Ontology label IDs and class names must be unique.")
    if 0 in ids:
        raise ValueError("Label 0 is reserved for background.")
    return {
        "ontology_id": str(ontology["ontology_id"]),
        "version": str(ontology["version"]),
        "approved_by_role": ontology["approved_by_role"],
        "classes": sorted(classes, key=lambda x: int(x["label_id"])),
        "ontology_sha256": hashlib.sha256(
            json.dumps(ontology, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }


def validate_expert_tissue_mask(mask: np.ndarray, image_shape: tuple[int, int],
                                ontology: dict[str, Any],
                                source_type: str,
                                annotator_key: str,
                                annotation_protocol_id: str,
                                adjudication_status: str,
                                image_key: str,
                                image_sha256: str,
                                subject_key: str,
                                laterality: str,
                                view_position: str) -> dict[str, Any]:
    """Reject density labels, finding boxes, model-only masks, and misaligned pixels."""
    valid_ontology = validate_tissue_ontology(ontology)
    if source_type not in {"EXPERT_TISSUE_MASK", "ADJUDICATED_TISSUE_MASK"}:
        raise ValueError("TSEG requires pixel-level EXPERT_TISSUE_MASK or ADJUDICATED_TISSUE_MASK.")
    if adjudication_status not in {"ADJUDICATED", "CONSENSUS", "NOT_ADJUDICATED"}:
        raise ValueError("adjudication_status invalid.")
    if not annotator_key or not annotation_protocol_id:
        raise ValueError("Pseudonymous annotator_key and annotation_protocol_id are required.")
    if not isinstance(image_key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", image_key):
        raise ValueError("image_key must be the 64-character image SHA-256 or approved stable image hash.")
    if not isinstance(image_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", image_sha256):
        raise ValueError("image_sha256 must be a 64-character SHA-256.")
    if not isinstance(subject_key, str) or not subject_key.strip() or re.fullmatch(r"\d{6}", subject_key):
        raise ValueError("subject_key must be present and pseudonymous; raw six-digit Mammo-MX IDs are forbidden.")
    if laterality not in {"L", "R"} or view_position not in {"CC", "MLO"}:
        raise ValueError("laterality/view_position must be an explicit standard L/R and CC/MLO pair.")
    arr = np.asarray(mask)
    if arr.ndim != 2 or tuple(arr.shape) != tuple(image_shape):
        raise ValueError("Expert tissue mask must be 2D and aligned to original image shape.")
    if not np.issubdtype(arr.dtype, np.integer):
        raise ValueError("Tissue mask must use an integer class-ID encoding.")
    known = {0} | {int(x["label_id"]) for x in valid_ontology["classes"]}
    observed = set(np.unique(arr).astype(int).tolist())
    if not observed <= known:
        raise ValueError(f"Mask contains labels absent from frozen ontology: {sorted(observed-known)}")
    if len(observed - {0}) == 0:
        raise ValueError("Mask does not contain any annotated tissue class.")
    counts = {str(label_id): int(np.sum(arr == label_id)) for label_id in sorted(known)}
    record = {
        "annotation_schema": TISSUESEG_ANNOTATION_SCHEMA,
        "task_id": TISSUESEG_CONTRACT_ID,
        "source_type": source_type,
        "image_key": image_key.lower(),
        "image_sha256": image_sha256.lower(),
        "subject_key": subject_key,
        "laterality": laterality,
        "view_position": view_position,
        "annotator_key": annotator_key,
        "annotation_protocol_id": annotation_protocol_id,
        "adjudication_status": adjudication_status,
        "image_shape": [int(arr.shape[0]), int(arr.shape[1])],
        "mask_sha256": _sha256(arr),
        "ontology_id": valid_ontology["ontology_id"],
        "ontology_version": valid_ontology["version"],
        "ontology_sha256": valid_ontology["ontology_sha256"],
        "pixel_counts_by_label_id": counts,
        "pixel_annotation_only": True,
    }
    from bcqe.schema_validation import validate_contract
    validate_contract(record, "tc04-tissue-annotation.v1.schema.json")
    return record


def multiclass_mask_agreement(mask_a: np.ndarray, mask_b: np.ndarray,
                              ontology: dict[str, Any]) -> dict[str, Any]:
    valid = validate_tissue_ontology(ontology)
    a, b = np.asarray(mask_a), np.asarray(mask_b)
    if a.shape != b.shape or a.ndim != 2 or not np.issubdtype(a.dtype, np.integer) or not np.issubdtype(b.dtype, np.integer):
        raise ValueError("Reader masks must be aligned integer 2D arrays of equal shape.")
    known = {0} | {int(item["label_id"]) for item in valid["classes"]}
    if not set(np.unique(a).astype(int)) <= known or not set(np.unique(b).astype(int)) <= known:
        raise ValueError("Reader masks contain labels not declared in the frozen ontology.")
    labels = [0] + [int(x["label_id"]) for x in valid["classes"]]
    per_class = {}
    for label_id in labels:
        aa, bb = a == label_id, b == label_id
        intersection = int(np.sum(aa & bb))
        union = int(np.sum(aa | bb))
        dice_denom = int(aa.sum() + bb.sum())
        per_class[str(label_id)] = {
            "dice": 1.0 if dice_denom == 0 else 2.0*intersection/dice_denom,
            "iou": 1.0 if union == 0 else intersection/union,
            "pixels_reader_a": int(aa.sum()),
            "pixels_reader_b": int(bb.sum()),
        }
    return {
        "agreement_type": "PIXEL_MASK_INTERREADER_AGREEMENT",
        "ontology_id": valid["ontology_id"],
        "per_class": per_class,
        "semantic_limit": "Agreement does not prove that the ontology is biologically or clinically correct.",
    }


def nnunet_eligibility_gate(annotation_records: list[dict[str, Any]],
                            ontology: dict[str, Any],
                            patient_groups: list[str],
                            split_manifest: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Fail closed until expert masks, one ontology, and patient-level splits exist."""
    valid = validate_tissue_ontology(ontology)
    reasons = []
    if not annotation_records:
        reasons.append("NO_EXPERT_TISSUE_MASKS")
    for record in annotation_records:
        if record.get("source_type") not in {"EXPERT_TISSUE_MASK", "ADJUDICATED_TISSUE_MASK"}:
            reasons.append("NON_EXPERT_MASK_SOURCE")
        if record.get("ontology_sha256") != valid["ontology_sha256"]:
            reasons.append("ONTOLOGY_MISMATCH")
        if record.get("annotation_schema") != TISSUESEG_ANNOTATION_SCHEMA:
            reasons.append("ANNOTATION_SCHEMA_MISMATCH")
        if record.get("adjudication_status") == "NOT_ADJUDICATED":
            reasons.append("UNADJUDICATED_MASK_PRESENT")
    if not patient_groups:
        reasons.append("NO_PATIENT_GROUPS")
    record_subjects = {str(record.get("subject_key", "")) for record in annotation_records}
    if not record_subjects or record_subjects != set(map(str, patient_groups)):
        reasons.append("ANNOTATION_PATIENT_GROUP_SET_MISMATCH")
    if any(not key or re.fullmatch(r"\d{6}", key) for key in record_subjects):
        reasons.append("RAW_OR_MISSING_PATIENT_KEY")
    image_annotation_keys = {
        (str(record.get("image_key", "")), str(record.get("image_sha256", "")))
        for record in annotation_records
    }
    if any(not re.fullmatch(r"[a-fA-F0-9]{64}", image_key) or
           not re.fullmatch(r"[a-fA-F0-9]{64}", image_sha)
           for image_key, image_sha in image_annotation_keys):
        reasons.append("INVALID_IMAGE_IDENTITY_IN_ANNOTATION_SET")
    if split_manifest is None:
        reasons.append("PATIENT_LEVEL_SPLIT_MANIFEST_MISSING")
    else:
        train = split_manifest.get("train", [])
        validation = split_manifest.get("validation", [])
        test = split_manifest.get("test", [])
        if not train or not validation or not test:
            reasons.append("TRAIN_VALIDATION_TEST_SPLIT_INCOMPLETE")
        if set(train) & set(validation) or set(train) & set(test) or set(validation) & set(test):
            reasons.append("PATIENT_SPLIT_LEAKAGE")
        split_groups = set(train) | set(validation) | set(test)
        if set(patient_groups) != split_groups:
            reasons.append("PATIENT_GROUP_SET_MISMATCH")
        observed_labels = set()
        for record in annotation_records:
            observed_labels.update(
                int(key) for key, count in record.get("pixel_counts_by_label_id", {}).items()
                if int(key) > 0 and int(count) > 0
            )
        required_labels = {int(item["label_id"]) for item in valid["classes"]}
        if not required_labels <= observed_labels:
            reasons.append("ONTOLOGY_CLASSES_NOT_OBSERVED_IN_ANNOTATION_SET")
    eligible = len(reasons) == 0
    return {
        "task_id": TISSUESEG_CONTRACT_ID,
        "eligible_for_nnunet_training": eligible,
        "status": "ELIGIBLE_FOR_DATASET_EXPORT" if eligible else "BLOCKED_PENDING_EXPERT_ANNOTATIONS",
        "ontology_id": valid["ontology_id"],
        "ontology_sha256": valid["ontology_sha256"],
        "annotation_count": len(annotation_records),
        "patient_group_count": len(patient_groups),
        "blocking_reasons": sorted(set(reasons)),
        "model_training_started": False,
    }
