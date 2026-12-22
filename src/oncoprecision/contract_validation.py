"""Offline, PHI-minimizing validation for OncoPrecision v1 contracts."""
from __future__ import annotations

from functools import lru_cache
import json
from importlib import resources
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator, FormatChecker


SUPPORTED_CONTRACT_TYPES = ("DATASET", "IMAGE", "TASK", "EXPERIMENT", "RESULT")
_SCHEMA_FILES = {
    "DATASET": "dataset.schema.json",
    "IMAGE": "image.schema.json",
    "TASK": "task.schema.json",
    "EXPERIMENT": "experiment.schema.json",
    "RESULT": "result.schema.json",
}
_MAX_CONTRACT_BYTES = 16 * 1024 * 1024


class ContractInputError(ValueError):
    """Input is not a safe, readable contract JSON file."""


class _DuplicateJSONKey(ValueError):
    """A JSON object contains a repeated property name."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _reject_non_json_constant(value: str) -> None:
    raise ValueError(f"JSON_NON_FINITE_NUMBER:{value}")


def _read_schema(filename: str) -> dict[str, Any]:
    resource = (
        resources.files("oncoprecision")
        .joinpath("contract_schemas")
        .joinpath("v1")
        .joinpath(filename)
    )
    value = json.loads(
        resource.read_text(encoding="utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_non_json_constant,
    )
    if not isinstance(value, dict):
        raise ContractInputError("CONTRACT_SCHEMA_ROOT_NOT_OBJECT")
    return value


def _normalize_shared_definitions(value: Any) -> Any:
    """Normalize refs after common definitions are nested under $defs.shared."""
    if isinstance(value, list):
        return [_normalize_shared_definitions(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if (
                key == "$ref"
                and isinstance(item, str)
                and item.startswith("#/$defs/shared/")
            ):
                normalized[key] = item.replace("#/$defs/shared/", "#/$defs/", 1)
            else:
                normalized[key] = _normalize_shared_definitions(item)
        return normalized
    return value


@lru_cache(maxsize=1)
def _schema_catalog() -> dict[str, dict[str, Any]]:
    """Load and meta-validate all local, packaged Draft 2020-12 schemas."""
    common = _read_schema("common.schema.json")
    schemas = {
        contract_type: _read_schema(filename)
        for contract_type, filename in _SCHEMA_FILES.items()
    }
    Draft202012Validator.check_schema(common)
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
        embedded = _normalize_shared_definitions(
            schema.get("$defs", {}).get("shared")
        )
        if embedded != common.get("$defs"):
            raise ContractInputError("CONTRACT_SCHEMA_SHARED_DEFINITIONS_DRIFT")
    return schemas


def _pointer(parts: Iterable[object]) -> str:
    escaped = [str(part).replace("~", "~0").replace("/", "~1") for part in parts]
    return "/" + "/".join(escaped) if escaped else ""


def _add(
    errors: list[dict[str, str]],
    path: str,
    code: str,
    message: str,
) -> None:
    errors.append({"path": path, "code": code, "message": message})


def _unique(values: list[object]) -> bool:
    kept = [value for value in values if isinstance(value, (str, int, float))]
    return len(kept) == len(set(kept))


def _dataset_checks(value: dict[str, Any], errors: list[dict[str, str]]) -> None:
    access = value.get("access", {})
    governance = value.get("governance", {})
    identity = value.get("identity", {})

    if access.get("rights_status") == "AUTHORIZED":
        if (
            not access.get("license_reference")
            or str(access.get("license_id", "")).upper() == "UNKNOWN"
            or not access.get("evidence_refs")
        ):
            _add(
                errors, "/access", "RIGHTS_EVIDENCE_INCOMPLETE",
                "Authorized rights require a license reference and evidence.",
            )

    if value.get("record_status") == "ACCEPTED":
        gates = (
            access.get("rights_status") == "AUTHORIZED",
            governance.get("local_authorization_status") in {"APPROVED", "NOT_APPLICABLE"},
            governance.get("ethics_status") in {
                "APPROVED", "WAIVER_DOCUMENTED", "NOT_APPLICABLE"
            },
            governance.get("consent_status") in {
                "APPROVED", "WAIVER_DOCUMENTED", "NOT_APPLICABLE"
            },
            governance.get("privacy_review_status") == "APPROVED",
            governance.get("deidentification_status") in {"VERIFIED", "NOT_APPLICABLE"},
            identity.get("linkage_status") in {"VERIFIED", "NOT_APPLICABLE"},
        )
        if not all(gates):
            _add(
                errors, "/record_status", "DATASET_ACCEPTANCE_GATES_NOT_MET",
                "ACCEPTED requires resolved rights, governance, privacy and linkage gates.",
            )

    eligibility = value.get("task_eligibility", [])
    pair_ids = [
        f"{item.get('task_id')}@{item.get('task_version')}"
        for item in eligibility
    ]
    if not _unique(pair_ids):
        _add(
            errors, "/task_eligibility", "DUPLICATE_TASK_ELIGIBILITY",
            "Each task/version may appear only once.",
        )
    for index, item in enumerate(eligibility):
        if item.get("decision") == "ELIGIBLE" and item.get("blockers"):
            _add(
                errors, f"/task_eligibility/{index}/blockers",
                "ELIGIBLE_BINDING_HAS_BLOCKERS",
                "An eligible task binding cannot retain blockers.",
            )
    annotation_ids = [
        item.get("annotation_set_id") for item in value.get("annotation_sets", [])
    ]
    if not _unique(annotation_ids):
        _add(
            errors, "/annotation_sets", "DUPLICATE_ANNOTATION_SET_ID",
            "Annotation-set identifiers must be unique.",
        )


def _image_checks(value: dict[str, Any], errors: list[dict[str, str]]) -> None:
    rep = value.get("representation", {})
    frame = value.get("coordinate_frame", {})
    if frame.get("width") != rep.get("columns") or frame.get("height") != rep.get("rows"):
        _add(
            errors, "/coordinate_frame", "COORDINATE_FRAME_DIMENSIONS_MISMATCH",
            "Coordinate-frame dimensions must match the pixel representation.",
        )
    if rep.get("representation_role") in {"DERIVED_ANALYSIS", "DERIVED_DISPLAY"}:
        if not rep.get("parent_representation_id"):
            _add(
                errors, "/representation/parent_representation_id",
                "DERIVED_REPRESENTATION_PARENT_REQUIRED",
                "A derived representation must identify its parent.",
            )
    if (
        rep.get("parent_representation_id") is not None
        and rep.get("parent_representation_id") == rep.get("representation_id")
    ):
        _add(
            errors, "/representation/parent_representation_id",
            "REPRESENTATION_SELF_PARENT_FORBIDDEN",
            "A representation cannot be its own parent.",
        )
    allocated = rep.get("bits_allocated")
    stored = rep.get("bits_stored")
    high = rep.get("high_bit")
    if isinstance(allocated, int) and isinstance(stored, int) and stored > allocated:
        _add(
            errors, "/representation/bits_stored", "PIXEL_BIT_DEPTH_INCONSISTENT",
            "Bits Stored cannot exceed Bits Allocated.",
        )
    if isinstance(allocated, int) and isinstance(high, int) and high >= allocated:
        _add(
            errors, "/representation/high_bit", "PIXEL_HIGH_BIT_OUT_OF_RANGE",
            "High Bit must be below Bits Allocated.",
        )
    transform_ids = [item.get("transform_id") for item in value.get("transformations", [])]
    if not _unique(transform_ids):
        _add(
            errors, "/transformations", "DUPLICATE_TRANSFORM_ID",
            "Transformation identifiers must be unique.",
        )


def _task_checks(value: dict[str, Any], errors: list[dict[str, str]]) -> None:
    family = value.get("task_family")
    inputs = value.get("inputs", {})
    labels = value.get("labels", {})
    reference = value.get("reference_standard", {})
    split = value.get("split_policy", {})

    if family == "OBJECT_DETECTION":
        if inputs.get("requires_full_field") is not True:
            _add(
                errors, "/inputs/requires_full_field", "DETECTION_FULL_FIELD_REQUIRED",
                "Full-field detection must preserve the complete image search domain.",
            )
        if inputs.get("requires_coordinate_provenance") is not True:
            _add(
                errors, "/inputs/requires_coordinate_provenance",
                "DETECTION_COORDINATE_PROVENANCE_REQUIRED",
                "Detection requires source-coordinate provenance.",
            )
    if family in {"SEMANTIC_SEGMENTATION", "INSTANCE_SEGMENTATION"}:
        if "PIXEL_MASK" not in labels.get("annotation_types", []):
            _add(
                errors, "/labels/annotation_types", "SEGMENTATION_PIXEL_REFERENCE_REQUIRED",
                "Segmentation tasks require a pixel-mask annotation type.",
            )
    if reference.get("type") == "PATHOLOGY_LINKED_HISTOPATHOLOGY":
        if "PATHOLOGY_LINK" not in labels.get("annotation_types", []):
            _add(
                errors, "/labels/annotation_types", "PATHOLOGY_LINK_ANNOTATION_REQUIRED",
                "Pathology-linked tasks require a pathology-link annotation.",
            )
    if split.get("split_unit") == "PATIENT" and split.get("patient_linkage_required") is not True:
        _add(
            errors, "/split_policy/patient_linkage_required",
            "PATIENT_SPLIT_REQUIRES_VERIFIED_LINKAGE",
            "Patient-level partitioning requires patient-linkage evidence.",
        )
    pair_ids = [
        f"{item.get('dataset_id')}@{item.get('dataset_version')}"
        for item in value.get("dataset_eligibility", [])
    ]
    if not _unique(pair_ids):
        _add(
            errors, "/dataset_eligibility", "DUPLICATE_TASK_DATASET_BINDING",
            "Task/dataset version bindings must be unique.",
        )


def _experiment_checks(value: dict[str, Any], errors: list[dict[str, str]]) -> None:
    split = value.get("split", {})
    expected = {
        "RESEARCH_COHORT": (
            "PATIENT", "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
            "NO_TEST_ACCESS_BEFORE_FREEZE",
        ),
        "PHANTOM_MEASUREMENTS": (
            "ACQUISITION_BLOCK", "INDEPENDENT_ACQUISITION_BLOCKS", "NOT_APPLICABLE",
        ),
        "SYNTHETIC_SOFTWARE_FIXTURES": (
            "TEST_CASE", "NO_SPLIT_SOFTWARE_CONTRACT_TEST", "NO_CLINICAL_TEST_SET",
        ),
    }.get(value.get("data_scope"))
    if expected:
        actual = (
            split.get("split_unit"),
            split.get("strategy"),
            split.get("sealed_test_policy"),
        )
        if actual != expected:
            _add(
                errors, "/split", "EXPERIMENT_SPLIT_POLICY_SCOPE_MISMATCH",
                "Split unit, strategy and test policy must match data scope.",
            )
    dataset_ids = [item.get("dataset_id") for item in value.get("dataset_bindings", [])]
    endpoint_ids = [item.get("endpoint_id") for item in value.get("endpoints", [])]
    if not _unique(dataset_ids):
        _add(
            errors, "/dataset_bindings", "DUPLICATE_EXPERIMENT_DATASET_BINDING",
            "Dataset identifiers must be unique within the experiment.",
        )
    if not _unique(endpoint_ids):
        _add(
            errors, "/endpoints", "DUPLICATE_EXPERIMENT_ENDPOINT",
            "Endpoint identifiers must be unique within the experiment.",
        )


def _result_checks(value: dict[str, Any], errors: list[dict[str, str]]) -> None:
    outputs = value.get("outputs", [])
    output_ids = [item.get("output_id") for item in outputs]
    if not _unique(output_ids):
        _add(errors, "/outputs", "DUPLICATE_RESULT_OUTPUT_ID", "Output IDs must be unique.")

    for index, output in enumerate(outputs):
        base = f"/outputs/{index}"
        status = output.get("status")
        if status == "ABSTAINED" and not output.get("reason_codes"):
            _add(
                errors, f"{base}/reason_codes", "ABSTENTION_REASON_REQUIRED",
                "An abstained output requires a controlled reason code.",
            )
        if status == "PRODUCED" and not output.get("payload"):
            _add(
                errors, f"{base}/payload", "PRODUCED_OUTPUT_PAYLOAD_REQUIRED",
                "A produced output requires its typed payload.",
            )
        data = output.get("payload", {})
        if output.get("result_kind") == "DETECTION":
            for j, finding in enumerate(data.get("findings", [])):
                geometry = finding.get("geometry", {})
                coordinates = geometry.get("coordinates", [])
                path = f"{base}/payload/findings/{j}/geometry/coordinates"
                if geometry.get("shape") == "BOX_XYXY" and len(coordinates) == 4:
                    x1, y1, x2, y2 = coordinates
                    if x1 < 0 or y1 < 0 or x2 <= x1 or y2 <= y1:
                        _add(
                            errors, path, "DETECTION_BOX_GEOMETRY_INVALID",
                            "A box requires non-negative, strictly increasing XYXY coordinates.",
                        )
                if geometry.get("shape") == "POLYGON" and len(coordinates) % 2:
                    _add(
                        errors, path, "POLYGON_COORDINATE_PAIRS_REQUIRED",
                        "Polygon coordinates must contain x/y pairs.",
                    )
        if output.get("result_kind") == "MEASUREMENT":
            for j, metric in enumerate(data.get("measurements", [])):
                unit = str(metric.get("unit", "")).strip().lower()
                if unit in {"mm", "mm2", "mm^2", "cm", "cm2", "cm^2"} and metric.get(
                    "measurement_plane"
                ) in {"PIXEL", "UNKNOWN", "NOT_APPLICABLE"}:
                    _add(
                        errors, f"{base}/payload/measurements/{j}/measurement_plane",
                        "PHYSICAL_MEASUREMENT_PLANE_REQUIRED",
                        "Physical units require an explicit calibrated measurement plane.",
                    )

    artifacts = value.get("artifacts", [])
    if not _unique([item.get("artifact_id") for item in artifacts]):
        _add(errors, "/artifacts", "DUPLICATE_RESULT_ARTIFACT_ID", "Artifact IDs must be unique.")
    if not _unique([item.get("path") for item in artifacts]):
        _add(errors, "/artifacts", "DUPLICATE_RESULT_ARTIFACT_PATH", "Artifact paths must be unique.")


def _cross_field_errors(contract_type: str, payload: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    checks = {
        "DATASET": _dataset_checks,
        "IMAGE": _image_checks,
        "TASK": _task_checks,
        "EXPERIMENT": _experiment_checks,
        "RESULT": _result_checks,
    }
    checks[contract_type](payload, errors)
    return errors


def validate_contract_instance(
    payload: object,
    contract_type: str | None = None,
) -> dict[str, Any]:
    """Validate an in-memory contract and return a report without echoing source values."""
    actual_type = contract_type
    if actual_type is None and isinstance(payload, dict):
        candidate = payload.get("contract_type")
        actual_type = candidate if isinstance(candidate, str) else None

    if actual_type not in SUPPORTED_CONTRACT_TYPES:
        errors = [{
            "path": "/contract_type",
            "code": "UNSUPPORTED_CONTRACT_TYPE",
            "message": "Contract type must be one of the five supported v1 types.",
        }]
        return {
            "schema_version": "1.0", "validation_status": "FAIL",
            "contract_type": actual_type, "error_count": len(errors), "errors": errors,
        }
    if not isinstance(payload, dict):
        errors = [{
            "path": "", "code": "CONTRACT_ROOT_NOT_OBJECT",
            "message": "Contract root must be a JSON object.",
        }]
        return {
            "schema_version": "1.0", "validation_status": "FAIL",
            "contract_type": actual_type, "error_count": len(errors), "errors": errors,
        }

    schema = _schema_catalog()[actual_type]
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = [{
        "path": _pointer(error.absolute_path),
        "code": f"SCHEMA_{str(error.validator or 'INVALID').upper()}",
        "message": f"Contract violates JSON Schema rule '{error.validator}'.",
    } for error in validator.iter_errors(payload)]
    if not errors:
        errors = _cross_field_errors(actual_type, payload)
    errors.sort(key=lambda item: (item["path"], item["code"], item["message"]))
    return {
        "schema_version": "1.0",
        "validation_status": "PASS" if not errors else "FAIL",
        "contract_type": actual_type,
        "schema_id": schema.get("$id"),
        "error_count": len(errors),
        "errors": errors,
    }


def validate_contract_file(
    input_path: str | Path,
    contract_type: str | None = None,
) -> dict[str, Any]:
    """Validate one JSON file; reports contain only the basename and sanitized errors."""
    path = Path(input_path).expanduser()
    if path.is_symlink():
        code, message = "INPUT_SYMLINK_FORBIDDEN", "Contract input must be a regular file."
    else:
        try:
            if not path.is_file():
                raise ContractInputError("INPUT_FILE_NOT_FOUND")
            if path.stat().st_size > _MAX_CONTRACT_BYTES:
                raise ContractInputError("INPUT_FILE_TOO_LARGE")
            payload = json.loads(
                path.read_text(encoding="utf-8"),
                object_pairs_hook=_unique_object,
                parse_constant=_reject_non_json_constant,
            )
        except _DuplicateJSONKey:
            code, message = "JSON_DUPLICATE_KEY", "JSON objects must not repeat property names."
        except ContractInputError as exc:
            code, message = str(exc), "Contract input file did not meet file constraints."
        except (OSError, UnicodeDecodeError):
            code, message = "INPUT_FILE_UNREADABLE", "Contract input file could not be read."
        except (json.JSONDecodeError, ValueError):
            code, message = (
                "JSON_INPUT_INVALID",
                "Input must be valid UTF-8 JSON with finite numeric values.",
            )
        else:
            report = validate_contract_instance(payload, contract_type)
            report["input_name"] = path.name
            return report

    errors = [{"path": "", "code": code, "message": message}]
    return {
        "schema_version": "1.0", "validation_status": "FAIL",
        "contract_type": contract_type, "input_name": path.name,
        "error_count": 1, "errors": errors,
    }
