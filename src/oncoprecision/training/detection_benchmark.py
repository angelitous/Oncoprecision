"""Leakage-safe detector-family screening and one-time selected-model test release."""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Mapping

import numpy as np

from oncoprecision.dicom.reader import AcquisitionSupport, read_dicom

from oncoprecision.datasets.spatial import (
    canonical_sha256,
    load_spatial_manifest,
    validate_detection_split,
    validate_spatial_image_file,
)
from oncoprecision.governance.contracts import DatasetRecord


SUPPORTED_FAMILIES = {
    "FASTER_RCNN_MOBILENET_V3_LARGE_FPN",
    "FASTER_RCNN_RESNET50_FPN_V2",
    "RETINANET_RESNET50_FPN_V2",
}
REQUIRED_COHORT_ROLES = {"dataset_record", "spatial_manifest", "split_manifest"}
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class DetectionBenchmarkError(RuntimeError):
    """Raised when paired family screening is unsafe or not reproducible."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path, code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DetectionBenchmarkError("JSON_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                DetectionBenchmarkError("JSON_NONFINITE_VALUE")
            ),
        )
    except DetectionBenchmarkError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DetectionBenchmarkError(code) from exc
    if not isinstance(value, dict):
        raise DetectionBenchmarkError(code)
    return value


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    if path.exists():
        raise DetectionBenchmarkError("BENCHMARK_OUTPUT_ALREADY_EXISTS")
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DetectionBenchmarkError("BENCHMARK_OUTPUT_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _resolve(plan_dir: Path, value: Any, *, must_exist: bool = True) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise DetectionBenchmarkError("BENCHMARK_PATH_EMPTY")
    raw = Path(value).expanduser()
    if not raw.is_absolute():
        raw = plan_dir / raw
    raw = raw.absolute()
    if raw.is_symlink() or any(parent.is_symlink() for parent in raw.parents):
        raise DetectionBenchmarkError("BENCHMARK_PATH_SYMLINK_REJECTED")
    try:
        resolved = raw.resolve(strict=must_exist)
    except OSError as exc:
        raise DetectionBenchmarkError(f"BENCHMARK_PATH_UNRESOLVED:{raw.name}") from exc
    return resolved


def _require_external(path: Path, *, label: str) -> None:
    try:
        path.relative_to(_PROJECT_ROOT)
    except ValueError:
        return
    raise DetectionBenchmarkError(f"{label}_MUST_REMAIN_OUTSIDE_GIT")


def _read_plan_files(
    plan_path: Path,
    plan: Mapping[str, Any],
) -> tuple[dict[str, Path], list[dict[str, str]]]:
    files = plan.get("cohort_input_files")
    if not isinstance(files, list):
        raise DetectionBenchmarkError("BENCHMARK_COHORT_INPUT_FILES_REQUIRED")
    roles: dict[str, Path] = {}
    receipts: list[dict[str, str]] = []
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {"role", "path"}:
            raise DetectionBenchmarkError("BENCHMARK_COHORT_FILE_RECORD_INVALID")
        role = entry.get("role")
        if not isinstance(role, str) or role in roles:
            raise DetectionBenchmarkError("BENCHMARK_COHORT_FILE_ROLE_INVALID")
        path = _resolve(plan_path.parent, entry.get("path", ""))
        if not path.is_file():
            raise DetectionBenchmarkError(f"BENCHMARK_COHORT_INPUT_NOT_FILE:{role}")
        _require_external(path, label=f"BENCHMARK_INPUT_{role.upper()}")
        roles[role] = path
        receipts.append({"role": role, "sha256": _sha256_file(path)})
    missing = REQUIRED_COHORT_ROLES - set(roles)
    if missing:
        raise DetectionBenchmarkError(
            "BENCHMARK_COHORT_INPUT_ROLES_MISSING:" + ",".join(sorted(missing))
        )
    return roles, receipts


def _trainer() -> Callable[..., Any]:
    from oncoprecision.training.detection import train_spatial_detector

    if not callable(train_spatial_detector):
        raise DetectionBenchmarkError("DETECTION_TRAINER_ENTRYPOINT_NOT_FOUND")
    return train_spatial_detector


def _validate_plan(
    plan_path: Path,
    *,
    allow_existing_candidate_outputs: bool = False,
) -> tuple[dict[str, Any], str, list[dict[str, Any]], dict[str, Path], list[dict[str, str]]]:
    plan_path = plan_path.expanduser().resolve(strict=True)
    _require_external(plan_path, label="BENCHMARK_PLAN")
    plan = _read_json(plan_path, "BENCHMARK_PLAN_UNREADABLE_OR_INVALID")
    if (
        plan.get("schema_version") != "1.0"
        or plan.get("status") not in {"FROZEN", "READY_FOR_REVIEW", None}
    ):
        raise DetectionBenchmarkError("BENCHMARK_PLAN_SCHEMA_OR_STATUS_INVALID")
    candidates = plan.get("candidates")
    if not isinstance(candidates, list) or len(candidates) < 2:
        raise DetectionBenchmarkError("BENCHMARK_REQUIRES_AT_LEAST_TWO_CANDIDATES")
    roles, input_receipts = _read_plan_files(plan_path, plan)

    families: set[str] = set()
    candidate_ids: set[str] = set()
    protocol_paths: set[Path] = set()
    output_paths: set[Path] = set()
    validated: list[dict[str, Any]] = []
    common_kwargs: dict[str, Any] | None = None
    common_protocol: dict[str, Any] | None = None
    signature = inspect.signature(_trainer())

    for item in candidates:
        if not isinstance(item, dict):
            raise DetectionBenchmarkError("BENCHMARK_CANDIDATE_INVALID")
        candidate_id = item.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id or candidate_id in candidate_ids:
            raise DetectionBenchmarkError("BENCHMARK_CANDIDATE_ID_INVALID")
        candidate_ids.add(candidate_id)
        family = item.get("model_family")
        if family not in SUPPORTED_FAMILIES or family in families:
            raise DetectionBenchmarkError("BENCHMARK_MODEL_FAMILY_INVALID_OR_DUPLICATE")
        families.add(family)
        if not Path(str(item.get("protocol_path", ""))).expanduser().is_absolute():
            raise DetectionBenchmarkError("DETECTION_PROTOCOL_PATH_MUST_BE_ABSOLUTE")
        protocol_path = _resolve(plan_path.parent, item.get("protocol_path", ""))
        try:
            protocol_path.relative_to(_PROJECT_ROOT)
        except ValueError as exc:
            raise DetectionBenchmarkError("DETECTION_PROTOCOL_MUST_BE_VERSIONED_IN_REPOSITORY") from exc
        protocol = _read_json(protocol_path, "BENCHMARK_PROTOCOL_UNREADABLE")
        if protocol.get("status") != "FROZEN":
            raise DetectionBenchmarkError(f"BENCHMARK_PROTOCOL_NOT_FROZEN:{candidate_id}")
        if protocol.get("dataset_id") != _read_json(roles["dataset_record"], "DATASET_RECORD_INVALID").get("dataset_id"):
            raise DetectionBenchmarkError("BENCHMARK_PROTOCOL_DATASET_MISMATCH")
        if (
            not isinstance(protocol.get("model"), dict)
            or protocol["model"].get("family") != family
        ):
            raise DetectionBenchmarkError("BENCHMARK_PROTOCOL_MODEL_FAMILY_MISMATCH")
        if protocol_path in protocol_paths:
            raise DetectionBenchmarkError("BENCHMARK_PROTOCOL_FILES_MUST_BE_DISTINCT")
        protocol_paths.add(protocol_path)

        protocol_base = {
            key: value
            for key, value in protocol.items()
            if key not in {
                "protocol_id", "version", "status", "protocol_sha256",
                "freeze_record_sha256", "freeze_record_reference",
            }
        }
        protocol_model = dict(protocol_base.get("model", {}))
        protocol_model.pop("family", None)
        protocol_base["model"] = protocol_model
        if common_protocol is None:
            common_protocol = protocol_base
        elif protocol_base != common_protocol:
            raise DetectionBenchmarkError("BENCHMARK_PROTOCOLS_MUST_SHARE_COHORT_TRAINING_AND_EVALUATION")

        kwargs = item.get("trainer_kwargs")
        if not isinstance(kwargs, dict):
            raise DetectionBenchmarkError("BENCHMARK_TRAINER_KWARGS_INVALID")
        if "protocol_path" in kwargs or "output_dir" in kwargs:
            raise DetectionBenchmarkError("BENCHMARK_PROTOCOL_AND_OUTPUT_ARGS_ARE_PLAN_CONTROLLED")
        for key in (
            "data_root", "spatial_manifest_path", "split_manifest_path",
            "dataset_record_path", "repository_root",
        ):
            if key not in kwargs or not isinstance(kwargs[key], str) or not kwargs[key].strip():
                raise DetectionBenchmarkError(f"BENCHMARK_REQUIRED_TRAINER_ARGUMENT_MISSING:{key}")
            if not Path(kwargs[key]).expanduser().is_absolute():
                raise DetectionBenchmarkError(f"BENCHMARK_ARGUMENT_PATH_MUST_BE_ABSOLUTE:{key}")
        for role, arg in (
            ("dataset_record", "dataset_record_path"),
            ("spatial_manifest", "spatial_manifest_path"),
            ("split_manifest", "split_manifest_path"),
        ):
            role_path = roles[role].resolve()
            arg_path = _resolve(plan_path.parent, kwargs[arg])
            if role_path != arg_path:
                raise DetectionBenchmarkError(f"BENCHMARK_ROLE_ARGUMENT_PATH_MISMATCH:{role}")
        data_root = _resolve(plan_path.parent, kwargs["data_root"])
        if not data_root.is_dir():
            raise DetectionBenchmarkError("BENCHMARK_DATA_ROOT_INVALID")
        _require_external(data_root, label="DETECTION_DATA")
        repository_root = _resolve(plan_path.parent, kwargs["repository_root"])
        if repository_root != _PROJECT_ROOT:
            raise DetectionBenchmarkError("BENCHMARK_REPOSITORY_ROOT_MISMATCH")

        protocol_arg = dict(kwargs)
        for arg in ("protocol_path", "output_dir", "evaluate_sealed_test", "expected_checkpoint_sha256"):
            protocol_arg.pop(arg, None)
        if common_kwargs is None:
            common_kwargs = protocol_arg
        elif protocol_arg != common_kwargs:
            raise DetectionBenchmarkError("BENCHMARK_CANDIDATES_DO_NOT_SHARE_IDENTICAL_TRAINING_INPUTS")
        if not Path(str(item.get("output_dir", ""))).expanduser().is_absolute():
            raise DetectionBenchmarkError("BENCHMARK_OUTPUT_PATH_MUST_BE_ABSOLUTE")
        output_dir = _resolve(plan_path.parent, item.get("output_dir", ""), must_exist=False)
        _require_external(output_dir, label="BENCHMARK_CANDIDATE_OUTPUT")
        try:
            output_dir.relative_to(data_root)
        except ValueError:
            pass
        else:
            raise DetectionBenchmarkError("BENCHMARK_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
        if output_dir in output_paths:
            raise DetectionBenchmarkError("BENCHMARK_OUTPUT_DIRECTORIES_MUST_BE_DISTINCT")
        output_paths.add(output_dir)
        if (
            not allow_existing_candidate_outputs
            and output_dir.exists()
            and (not output_dir.is_dir() or any(output_dir.iterdir()))
        ):
            raise DetectionBenchmarkError(f"BENCHMARK_OUTPUT_DIRECTORY_NOT_EMPTY:{candidate_id}")
        call_kwargs = dict(kwargs)
        call_kwargs["protocol_path"] = str(protocol_path)
        call_kwargs["output_dir"] = str(output_dir)
        call_kwargs["evaluate_sealed_test"] = False
        try:
            signature.bind(**call_kwargs)
        except TypeError as exc:
            raise DetectionBenchmarkError(f"BENCHMARK_TRAINER_ARGUMENTS_INVALID:{exc}") from exc
        validated.append({
            **item,
            "protocol": protocol,
            "protocol_path_resolved": str(protocol_path),
            "protocol_file_sha256": _sha256_file(protocol_path),
            "output_dir_resolved": str(output_dir),
            "trainer_kwargs": kwargs,
        })

    if len(families) < 2:
        raise DetectionBenchmarkError("BENCHMARK_REQUIRES_DISTINCT_MODEL_FAMILIES")
    if not Path(str(plan.get("selection_output", ""))).expanduser().is_absolute():
        raise DetectionBenchmarkError("BENCHMARK_SELECTION_OUTPUT_PATH_MUST_BE_ABSOLUTE")
    selection_path = _resolve(
        plan_path.parent,
        plan.get("selection_output", ""),
        must_exist=False,
    )
    _require_external(selection_path, label="BENCHMARK_SELECTION_OUTPUT")
    return plan, _sha256_file(plan_path), validated, roles, input_receipts


def validate_benchmark_plan(plan_path: Path) -> dict[str, Any]:
    """No-GPU preflight including dataset governance, pixel manifest and split integrity."""
    plan, plan_hash, candidates, roles, receipts = _validate_plan(plan_path)
    spatial = load_spatial_manifest(roles["spatial_manifest"])
    dataset_record = DatasetRecord.from_dict(
        _read_json(roles["dataset_record"], "DATASET_RECORD_INVALID")
    )
    if (
        dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
        or dataset_record.dataset_id != spatial["dataset_id"]
        or dataset_record.version != spatial["dataset_version"]
    ):
        raise DetectionBenchmarkError("AIME_DATASET_RECORD_NOT_ADMITTED_FOR_BENCHMARK")
    if _sha256_file(roles["dataset_record"]) != spatial["aime_record_sha256"]:
        raise DetectionBenchmarkError("AIME_DATASET_RECORD_HASH_MISMATCH")
    split = _read_json(roles["split_manifest"], "DETECTION_SPLIT_MANIFEST_INVALID")
    errors = validate_detection_split(split, spatial)
    if errors:
        raise DetectionBenchmarkError("DETECTION_SPLIT_INVALID:" + ";".join(errors))
    data_root = _resolve(
        Path(plan_path).resolve().parent,
        candidates[0]["trainer_kwargs"]["data_root"],
    )
    patient_to_split = {
        patient: split_name
        for split_name, patients in split["splits"].items()
        for patient in patients
    }
    verified_pixel_counts = {"train": 0, "validation": 0}
    for entry in spatial["images"]:
        split_name = patient_to_split[entry["patient_group_hmac_sha256"]]
        if (
            split_name not in {"train", "validation"}
            or entry["annotation_state"] not in {"POSITIVE", "KNOWN_NEGATIVE"}
        ):
            continue
        image_path = validate_spatial_image_file(entry, data_root=data_root, verify_hash=True)
        try:
            decoded = read_dicom(image_path)
        except Exception as exc:
            raise DetectionBenchmarkError("DETECTION_PREFLIGHT_DICOM_DECODE_FAILED") from exc
        if (
            decoded.acquisition_support is not AcquisitionSupport.MAMMOGRAPHY_2D
            or decoded.source_file_sha256 != entry["image_sha256"]
            or decoded.pixels.shape != (entry["height"], entry["width"])
        ):
            raise DetectionBenchmarkError("DETECTION_PREFLIGHT_DICOM_METADATA_MISMATCH")
        pixel_hash = hashlib.sha256(
            np.ascontiguousarray(decoded.pixels).tobytes(order="C")
        ).hexdigest()
        if pixel_hash != entry["pixel_sha256"]:
            raise DetectionBenchmarkError("DETECTION_PREFLIGHT_PIXEL_HASH_MISMATCH")
        verified_pixel_counts[split_name] += 1
    if not all(verified_pixel_counts.values()):
        raise DetectionBenchmarkError("DETECTION_PREFLIGHT_TRAIN_OR_VALIDATION_PIXELS_MISSING")
    for candidate in candidates:
        from oncoprecision.training.detection import _validate_protocol
        _validate_protocol(
            Path(candidate["protocol_path_resolved"]),
            spatial["dataset_id"],
            _PROJECT_ROOT,
        )
        from oncoprecision.research_os import validate_research_workspace
        research = validate_research_workspace(
            _PROJECT_ROOT / "docs" / "research" / "registry" / "evidence_registry.json",
            _PROJECT_ROOT / "docs" / "research" / "pathways" / "full-field-detection" / "PATHWAY.json",
            Path(candidate["protocol_path_resolved"]),
            repository_root=_PROJECT_ROOT,
            validation_matrix_path=_PROJECT_ROOT / "docs" / "validation" / "master_validation_matrix.json",
        )
        if research.get("status") != "PASS":
            raise DetectionBenchmarkError("DETECTION_PROTOCOL_NOT_VALID_IN_RESEARCH_OS")
    return {
        "status": "BENCHMARK_PLAN_PREFLIGHT_PASS",
        "plan_sha256": plan_hash,
        "candidate_count": len(candidates),
        "model_families": [item["model_family"] for item in candidates],
        "cohort_input_sha256": receipts,
        "patient_counts_by_split": split.get("patient_counts_by_split"),
        "image_counts_by_split": split.get("image_counts_by_split"),
        "annotation_state_counts_by_split": split.get("annotation_state_counts_by_split"),
        "train_validation_pixel_integrity_verified": verified_pixel_counts,
        "test_images_opened": 0,
        "sealed_test_accessed": False,
        "gpu_loaded": False,
    }


def _validate_candidate_manifest(path: Path) -> dict[str, Any]:
    manifest = _read_json(path, "DETECTION_CANDIDATE_MANIFEST_INVALID")
    declared = manifest.get("candidate_manifest_sha256")
    payload = {
        key: value for key, value in manifest.items()
        if key != "candidate_manifest_sha256"
    }
    if (
        not isinstance(declared, str)
        or canonical_sha256(payload) != declared
        or manifest.get("status") != "DETECTION_CANDIDATE_VALIDATION_ONLY"
        or manifest.get("sealed_test_accessed") is not False
        or manifest.get("test_access_receipt_created") is not False
    ):
        raise DetectionBenchmarkError("DETECTION_CANDIDATE_MANIFEST_INVALID_OR_TEST_ACCESSED")
    checkpoint = manifest.get("checkpoint")
    if not isinstance(checkpoint, dict) or not isinstance(checkpoint.get("sha256"), str):
        raise DetectionBenchmarkError("DETECTION_CANDIDATE_CHECKPOINT_RECEIPT_MISSING")
    checkpoint_name = checkpoint.get("path")
    if not isinstance(checkpoint_name, str) or Path(checkpoint_name).name != checkpoint_name:
        raise DetectionBenchmarkError("DETECTION_CANDIDATE_CHECKPOINT_PATH_INVALID")
    checkpoint_path = path.parent / checkpoint_name
    if (
        not checkpoint_path.is_file()
        or checkpoint_path.is_symlink()
        or _sha256_file(checkpoint_path) != checkpoint["sha256"]
    ):
        raise DetectionBenchmarkError("DETECTION_CANDIDATE_CHECKPOINT_HASH_MISMATCH")
    return manifest


def run_validation_benchmark(plan_path: Path) -> dict[str, Any]:
    preflight = validate_benchmark_plan(plan_path)
    plan, plan_hash, candidates, roles, input_receipts = _validate_plan(plan_path)
    plan_path = plan_path.resolve(strict=True)
    selection_path = _resolve(plan_path.parent, plan.get("selection_output", ""), must_exist=False)
    if selection_path.exists():
        raise DetectionBenchmarkError("BENCHMARK_SELECTION_ALREADY_EXISTS")
    trainer = _trainer()
    results: list[dict[str, Any]] = []
    for candidate in candidates:
        kwargs = dict(candidate["trainer_kwargs"])
        kwargs["protocol_path"] = candidate["protocol_path_resolved"]
        kwargs["output_dir"] = candidate["output_dir_resolved"]
        kwargs["evaluate_sealed_test"] = False
        result = trainer(**kwargs)
        manifest_path = Path(candidate["output_dir_resolved"]) / "candidate_manifest.json"
        manifest = _validate_candidate_manifest(manifest_path)
        if (
            result.get("status") != "DETECTION_CANDIDATE_VALIDATION_ONLY"
            or manifest.get("model_family") != candidate["model_family"]
            or manifest.get("protocol_file_sha256") != candidate["protocol_file_sha256"]
            or manifest.get("dataset_manifest_sha256") != _read_json(
                roles["spatial_manifest"], "SPATIAL_MANIFEST_INVALID"
            ).get("manifest_sha256")
        ):
            raise DetectionBenchmarkError(f"DETECTION_CANDIDATE_RUN_RECEIPT_MISMATCH:{candidate['candidate_id']}")
        results.append({
            "candidate_id": candidate["candidate_id"],
            "model_family": candidate["model_family"],
            "protocol_path": candidate["protocol_path_resolved"],
            "protocol_file_sha256": candidate["protocol_file_sha256"],
            "candidate_manifest_path": str(manifest_path),
            "candidate_manifest_sha256": manifest["candidate_manifest_sha256"],
            "checkpoint_sha256": manifest["checkpoint"]["sha256"],
            "validation_selection_score": float(manifest["validation_selection_score"]),
            "best_epoch": int(manifest["best_epoch"]),
            "sealed_test_accessed": False,
        })
    _, _, _, _, final_input_receipts = _validate_plan(plan_path)
    if final_input_receipts != input_receipts:
        raise DetectionBenchmarkError("BENCHMARK_COHORT_INPUT_CHANGED_DURING_SCREENING")
    results.sort(
        key=lambda item: (-item["validation_selection_score"], item["candidate_id"])
    )
    selected = results[0]
    selection: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "VALIDATION_SELECTION_ONLY_NO_TEST_ACCESS",
        "benchmark_id": plan.get("benchmark_id", "detection-benchmark"),
        "plan_sha256": plan_hash,
        "cohort_input_sha256": input_receipts,
        "preflight_status": preflight["status"],
        "selection_rule": "MAXIMUM_MACRO_MEAN_VALIDATION_SENSITIVITY_AT_FROZEN_FP_IMAGE_TARGETS",
        "candidate_results": results,
        "selected_candidate_id": selected["candidate_id"],
        "selected_model_family": selected["model_family"],
        "selected_candidate_manifest_sha256": selected["candidate_manifest_sha256"],
        "selected_checkpoint_sha256": selected["checkpoint_sha256"],
        "sealed_test_accessed": False,
        "test_release_allowed": True,
        "interpretation": (
            "Validation-only family selection. Test performance is not claimed until the "
            "selected candidate is reproduced exactly and released once on the sealed test."
        ),
    }
    selection["selection_manifest_sha256"] = canonical_sha256(selection)
    _atomic_json(selection_path, selection)
    return {
        "status": selection["status"],
        "selection_path": str(selection_path),
        "selected_candidate_id": selected["candidate_id"],
        "selected_model_family": selected["model_family"],
        "selected_checkpoint_sha256": selected["checkpoint_sha256"],
        "sealed_test_accessed": False,
    }


def finalize_selected_candidate(
    *,
    plan_path: Path,
    selection_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    plan, plan_hash, candidates, roles, input_receipts = _validate_plan(
        plan_path,
        allow_existing_candidate_outputs=True,
    )
    validate_benchmark_plan(plan_path)
    selection_file = selection_path.expanduser().resolve(strict=True)
    _require_external(selection_file, label="DETECTION_SELECTION")
    expected_selection_file = _resolve(
        Path(plan_path).resolve().parent,
        plan["selection_output"],
    )
    if selection_file != expected_selection_file:
        raise DetectionBenchmarkError("DETECTION_SELECTION_PATH_DIFFERS_FROM_PLAN")
    selection = _read_json(selection_file, "DETECTION_SELECTION_INVALID")
    selection_payload = {
        key: value for key, value in selection.items()
        if key != "selection_manifest_sha256"
    }
    if (
        selection.get("status") != "VALIDATION_SELECTION_ONLY_NO_TEST_ACCESS"
        or selection.get("selection_manifest_sha256") != canonical_sha256(selection_payload)
        or selection.get("plan_sha256") != plan_hash
        or selection.get("cohort_input_sha256") != input_receipts
        or selection.get("sealed_test_accessed") is not False
    ):
        raise DetectionBenchmarkError("DETECTION_SELECTION_OR_COHORT_HASH_MISMATCH")
    selected_id = selection.get("selected_candidate_id")
    candidate = next((item for item in candidates if item["candidate_id"] == selected_id), None)
    if candidate is None:
        raise DetectionBenchmarkError("DETECTION_SELECTED_CANDIDATE_NOT_IN_PLAN")
    selected_result = next(
        (item for item in selection.get("candidate_results", []) if item.get("candidate_id") == selected_id),
        None,
    )
    if not isinstance(selected_result, dict):
        raise DetectionBenchmarkError("DETECTION_SELECTED_CANDIDATE_RESULT_MISSING")
    ranked = selection.get("candidate_results")
    if (
        not isinstance(ranked, list)
        or not ranked
        or ranked[0].get("candidate_id") != selected_id
        or len(ranked) != len(candidates)
    ):
        raise DetectionBenchmarkError("DETECTION_SELECTION_RANKING_OR_CANDIDATE_COUNT_INVALID")
    candidate_manifest_path = Path(candidate["output_dir_resolved"]) / "candidate_manifest.json"
    if Path(str(selected_result.get("candidate_manifest_path", ""))).expanduser().resolve() != candidate_manifest_path.resolve():
        raise DetectionBenchmarkError("DETECTION_SELECTED_CANDIDATE_MANIFEST_PATH_MISMATCH")
    candidate_manifest = _validate_candidate_manifest(candidate_manifest_path)
    spatial = load_spatial_manifest(roles["spatial_manifest"])
    split = _read_json(roles["split_manifest"], "DETECTION_SPLIT_MANIFEST_INVALID")
    if (
        candidate_manifest.get("dataset_id") != spatial["dataset_id"]
        or candidate_manifest.get("dataset_version") != spatial["dataset_version"]
        or candidate_manifest.get("dataset_manifest_sha256") != spatial["manifest_sha256"]
        or candidate_manifest.get("split_manifest_sha256") != split.get("split_manifest_sha256")
        or candidate_manifest.get("aime_record_sha256") != _sha256_file(roles["dataset_record"])
        or candidate_manifest.get("protocol_sha256") != candidate["protocol"].get("protocol_sha256")
        or candidate_manifest.get("freeze_record_sha256") != candidate["protocol"].get("freeze_record_sha256")
    ):
        raise DetectionBenchmarkError("DETECTION_CANDIDATE_MANIFEST_COHORT_OR_PROTOCOL_MISMATCH")
    if (
        candidate_manifest["candidate_manifest_sha256"] != selection["selected_candidate_manifest_sha256"]
        or candidate_manifest["checkpoint"]["sha256"] != selection["selected_checkpoint_sha256"]
        or candidate_manifest["protocol_file_sha256"] != candidate["protocol_file_sha256"]
        or candidate["model_family"] != selection["selected_model_family"]
        or float(candidate_manifest["validation_selection_score"]) != float(
            selected_result.get("validation_selection_score", float("nan"))
        )
        or candidate_manifest["best_epoch"] != selected_result.get("best_epoch")
    ):
        raise DetectionBenchmarkError("DETECTION_SELECTED_CANDIDATE_CHANGED")

    final_output = output_dir.expanduser().absolute()
    _require_external(final_output, label="DETECTION_FINAL_OUTPUT")
    data_root = _resolve(Path(plan_path).resolve().parent, candidate["trainer_kwargs"]["data_root"])
    try:
        final_output.resolve().relative_to(data_root)
    except ValueError:
        pass
    else:
        raise DetectionBenchmarkError("DETECTION_FINAL_OUTPUT_MUST_REMAIN_OUTSIDE_DATA_ROOT")
    if final_output.exists() and (not final_output.is_dir() or any(final_output.iterdir())):
        raise DetectionBenchmarkError("DETECTION_FINAL_OUTPUT_DIRECTORY_NOT_EMPTY")

    trainer = _trainer()
    kwargs = dict(candidate["trainer_kwargs"])
    kwargs["protocol_path"] = candidate["protocol_path_resolved"]
    kwargs["output_dir"] = str(final_output)
    kwargs["evaluate_sealed_test"] = True
    kwargs["expected_checkpoint_sha256"] = candidate_manifest["checkpoint"]["sha256"]
    try:
        inspect.signature(trainer).bind(**kwargs)
    except TypeError as exc:
        raise DetectionBenchmarkError(f"DETECTION_FINALIZE_ARGUMENTS_INVALID:{exc}") from exc
    result = trainer(**kwargs)
    if (
        result.get("status") != "DETECTION_RESEARCH_BASELINE_COMPLETE"
        or result.get("checkpoint_sha256") != candidate_manifest["checkpoint"]["sha256"]
        or not isinstance(result.get("test_access_receipt_sha256"), str)
        or len(result["test_access_receipt_sha256"]) != 64
    ):
        raise DetectionBenchmarkError("DETECTION_FINAL_TEST_RELEASE_OR_CHECKPOINT_REPRODUCTION_FAILED")
    release: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "SELECTED_DETECTOR_TEST_RELEASE_COMPLETE",
        "plan_sha256": plan_hash,
        "selection_manifest_sha256": selection["selection_manifest_sha256"],
        "selected_candidate_id": selected_id,
        "model_family": candidate["model_family"],
        "candidate_checkpoint_sha256": candidate_manifest["checkpoint"]["sha256"],
        "final_checkpoint_sha256": result["checkpoint_sha256"],
        "checkpoint_reproduced_exactly": True,
        "test_access_receipt_sha256": result["test_access_receipt_sha256"],
        "run_manifest_sha256": result["run_manifest_sha256"],
        "test_metrics": result["test_metrics"],
        "test_detection_confidence_calibration": result.get("test_detection_confidence_calibration"),
        "sealed_test_accessed": True,
    }
    release["release_manifest_sha256"] = canonical_sha256(release)
    record_path = final_output / "benchmark_test_release.json"
    _atomic_json(record_path, release)
    return {
        "status": release["status"],
        "release_path": str(record_path),
        "model_family": candidate["model_family"],
        "test_access_receipt_sha256": result["test_access_receipt_sha256"],
        "checkpoint_reproduced_exactly": True,
    }


def _template_plan(trainer: Callable[..., Any]) -> dict[str, Any]:
    signature = inspect.signature(trainer)
    parameters = {
        name: parameter
        for name, parameter in signature.parameters.items()
        if name not in {"evaluate_sealed_test", "expected_checkpoint_sha256"}
    }
    defaults = {
        "data_root": "__SET_ABSOLUTE_DATA_ROOT__",
        "spatial_manifest_path": "__SET_ABSOLUTE_SPATIAL_MANIFEST_PATH__",
        "split_manifest_path": "__SET_ABSOLUTE_SPLIT_MANIFEST_PATH__",
        "dataset_record_path": "__SET_ABSOLUTE_DATASET_RECORD_PATH__",
        "repository_root": str(_PROJECT_ROOT),
        "device_name": None,
    }
    candidates = []
    families = sorted(SUPPORTED_FAMILIES)
    for family in families:
        kwargs: dict[str, Any] = {}
        for name, parameter in parameters.items():
            if name == "protocol_path" or name == "output_dir":
                continue
            if name in defaults:
                kwargs[name] = defaults[name]
            elif parameter.default is inspect.Parameter.empty:
                kwargs[name] = f"__SET_{name.upper()}__"
            else:
                default = parameter.default
                kwargs[name] = default if isinstance(default, (str, int, float, bool)) or default is None else str(default)
        candidates.append({
            "candidate_id": family.lower().replace("_", "-"),
            "model_family": family,
            "protocol_path": str(
                _PROJECT_ROOT
                / "docs" / "research" / "pathways" / "full-field-detection"
                / "protocol-freezes" / f"full-field-detection-{family.lower().replace('_', '-')}" / "1.0.0" / "protocol.json"
            ),
            "output_dir": f"__SET_ABSOLUTE_EXTERNAL_OUTPUT_FOR_{family}__",
            "trainer_kwargs": kwargs,
        })
    return {
        "schema_version": "1.0",
        "benchmark_id": "full-field-detection-family-screening-v1",
        "cohort_input_files": [
            {"role": "dataset_record", "path": "__SET_ABSOLUTE_DATASET_RECORD_PATH__"},
            {"role": "spatial_manifest", "path": "__SET_ABSOLUTE_SPATIAL_MANIFEST_PATH__"},
            {"role": "split_manifest", "path": "__SET_ABSOLUTE_SPLIT_MANIFEST_PATH__"},
        ],
        "selection_output": "__SET_ABSOLUTE_EXTERNAL_SELECTION_OUTPUT_PATH__",
        "candidates": candidates,
        "protocol_freeze_requirements": [
            "Create one DRAFT protocol per model family and bind all three to the same admitted dataset/version and patient split.",
            "Freeze each protocol only after reviewing the cohort, transforms, optimization budget and evaluation grid.",
            "Only model family may differ between candidates; do not tune on the sealed test.",
            "Candidate screening uses validation only. The selected model is retrained and checkpoint-hash checked before one final test release.",
        ],
    }


def candidates_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Leakage-safe paired detector-family screening.")
    parser.add_argument("--init-plan", type=Path, help="Write an editable benchmark-plan template.")
    parser.add_argument("--plan", type=Path, help="Run or preflight a configured benchmark plan.")
    parser.add_argument("--preflight-only", action="store_true", help="Validate governance, source hashes, protocols and split without GPU training.")
    args = parser.parse_args(argv)
    try:
        if args.init_plan:
            trainer = _trainer()
            path = args.init_plan.expanduser().absolute()
            _require_external(path, label="BENCHMARK_PLAN")
            _atomic_json(path, _template_plan(trainer))
            print(json.dumps({"status": "BENCHMARK_PLAN_TEMPLATE_CREATED", "path": str(path)}, indent=2))
            return 0
        if not args.plan:
            parser.error("Provide --init-plan or --plan.")
        result = (
            validate_benchmark_plan(args.plan)
            if args.preflight_only
            else run_validation_benchmark(args.plan)
        )
        print(json.dumps(result, indent=2))
        return 0
    except (DetectionBenchmarkError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, indent=2))
        return 2


def finalize_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release the sealed test once for the validation-selected detector.")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--selection", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = finalize_selected_candidate(
            plan_path=args.plan,
            selection_path=args.selection,
            output_dir=args.output_dir,
        )
        print(json.dumps(result, indent=2))
        return 0
    except (DetectionBenchmarkError, OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, indent=2))
        return 2
