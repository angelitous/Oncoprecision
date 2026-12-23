"""Evidence-bound Experiment Registry bundles for NVCE and MLLE analytics.

The bundle binds an already prepared analytics input manifest to its original source
manifest, patient split, accepted DatasetRecord, external governance attestations,
task-frozen protocol, repository code tree and descriptive endpoint contract. It
does not open source DICOM or mask arrays and it does not authenticate external
institutional approvals.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import math
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import statistics
import subprocess
import sys
import tempfile
from typing import Any, Mapping

from oncoprecision import __version__
from oncoprecision.experiments.bundle import BUNDLE_FIELDS, resolve_bundle_component_path
from oncoprecision.experiments.execution import sha256_file
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    _REQUIRED_BUNDLE_ARTIFACT_ROLES,
)
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.research_os import _canonical_record_hash, compute_protocol_sha256
from oncoprecision.training.research_analytics import (
    ResearchAnalyticsError,
    _canonical_bytes,
    _read_json as _analytics_read_json,
    _validate_manifest,
)

_SHA = re.compile(r"^[0-9a-f]{64}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_COMMON_GATES = (
    "rights_and_license_reviewed",
    "local_authorization_approved",
    "privacy_and_deidentification_reviewed",
    "source_integrity_verified",
    "patient_linkage_verified",
    "patient_grouped_partition_verified",
)
_TASK_GATES = {
    "nvce-feature-stability": (),
    "mlle-2d-measurement": (
        "mask_reader_adjudication_verified",
        "pixel_mask_semantics_verified",
    ),
}
_TASK_CONTRACTS = {
    "nvce-feature-stability": {
        "pathway_id": "nvce",
        "protocol_id": "nvce-feature-stability-protocol-v1",
        "analysis_kind": "NVCE_FEATURES",
        "endpoint_id": "nvce-single-image-perturbation-sensitivity",
        "metric_key": "median_absolute_relative_feature_change",
        "sample_size_key": "train_patients",
        "unit": "relative change (dimensionless)",
        "method": (
            "Median absolute relative feature change across the frozen, single-image "
            "noise perturbations on eligible TRAIN images; descriptive sensitivity only."
        ),
        "role_paths": {
            "nvce_feature_catalog.json": "feature-catalog",
            "nvce_features.jsonl": "feature-records",
        },
        "reference_standard_id": "NONE_SINGLE_IMAGE_PERTURBATION_ONLY",
        "limitations": [
            "Single-image synthetic perturbation sensitivity is not test-retest reliability, population repeatability or scanner reproducibility.",
            "No nested patient-grouped cross-validation, feature-selection calibration or external-domain validation is performed by this campaign.",
            "Otsu/largest-component ROI candidates remain heuristic and visibly require review; they are not adjudicated anatomy.",
            "FCM occupancy, where present, is an unsupervised descriptor and not tissue truth.",
            "No biological biomarker, diagnosis or clinical performance claim is made.",
            "TEST arrays are not opened by this campaign.",
        ],
    },
    "mlle-2d-measurement": {
        "pathway_id": "mlle",
        "protocol_id": "mlle-2d-measurement-protocol-v1",
        "analysis_kind": "MLLE_2D_MEASUREMENT",
        "endpoint_id": "mlle-2d-measurement-completeness",
        "metric_key": "measurement_completeness_fraction",
        "sample_size_key": "train_patients",
        "unit": "fraction",
        "method": (
            "Fraction of eligible TRAIN 2D geometry entries with a deterministic "
            "measurement record emitted; this is processing completeness, not "
            "anatomical accuracy or reader agreement."
        ),
        "role_paths": {
            "mlle_measurements.jsonl": "measurement-records",
        },
        "reference_standard_id": "NONE_NO_PHANTOM_OR_READER_AGREEMENT_CLAIM",
        "limitations": [
            "The endpoint measures processing completeness only, not geometric accuracy, diagnostic performance or reader agreement.",
            "Mask contour measurements and bounding-box extents remain distinct measurement types.",
            "Pixel units are the default; physical units require independently reviewed, matching geometry evidence.",
            "Two-dimensional measurements do not estimate three-dimensional tumor volume.",
            "No known-geometry phantom agreement or formal uncertainty budget is established by this campaign.",
            "TEST geometry arrays are not opened by this campaign.",
        ],
    },
}


class AnalyticsExperimentBundleError(ValueError):
    """Reason-coded analytics experiment bundle error."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical_sha256(value: Any) -> str:
    try:
        return hashlib.sha256(_canonical_bytes(value)).hexdigest()
    except (TypeError, ValueError) as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_CANONICAL_JSON_INVALID") from exc


def _read(path: Path, code: str) -> dict[str, Any]:
    try:
        value = _analytics_read_json(path, code)
    except (ResearchAnalyticsError, OSError, ValueError, TypeError) as exc:
        raise AnalyticsExperimentBundleError(getattr(exc, "code", code)) from exc
    if not isinstance(value, dict):
        raise AnalyticsExperimentBundleError(code)
    return value


def _root(value: str | Path) -> Path:
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except OSError as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_REPOSITORY_ROOT_INVALID") from exc
    if not (root / "pyproject.toml").is_file() or not (root / "src" / "oncoprecision").is_dir():
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_REPOSITORY_ROOT_INVALID")
    return root


def _path(value: str | Path, root: Path, code: str, *, inside: bool) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = (root if inside else Path.cwd()) / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise AnalyticsExperimentBundleError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise AnalyticsExperimentBundleError(code + "_NOT_FOUND") from exc
    try:
        resolved.relative_to(root)
        is_inside = True
    except ValueError:
        is_inside = False
    if is_inside != inside or not resolved.is_file():
        raise AnalyticsExperimentBundleError(
            code + ("_MUST_BE_REPOSITORY_FILE" if inside else "_MUST_BE_EXTERNAL_FILE")
        )
    return resolved


def _repo_relative(root: Path, path: Path) -> str:
    try:
        return path.resolve(strict=True).relative_to(root).as_posix()
    except (OSError, ValueError) as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_COMPONENT_OUTSIDE_REPOSITORY") from exc


def _write_new_bytes(path: Path, value: bytes) -> str:
    if path.exists() or path.is_symlink():
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_OUTPUT_ALREADY_EXISTS")
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_OUTPUT_PARENT_INVALID")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_OUTPUT_ALREADY_EXISTS") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(value).hexdigest()


def _write_new_json(path: Path, value: Mapping[str, Any]) -> str:
    raw = (
        json.dumps(dict(value), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    return _write_new_bytes(path, raw)


def _git_snapshot(root: Path) -> dict[str, str]:
    try:
        dirty = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if dirty:
            raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_GIT_WORKTREE_DIRTY")
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
    except AnalyticsExperimentBundleError:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_GIT_PROVENANCE_UNAVAILABLE") from exc
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit) or not re.fullmatch(
        r"(?:[0-9a-f]{40}|[0-9a-f]{64})", tree
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_GIT_PROVENANCE_INVALID")
    return {"code_commit_sha": commit, "code_tree_sha": tree}


def _validate_source_manifest(source: Mapping[str, Any], expected_sha: str) -> None:
    declared = source.get("manifest_sha256")
    unsigned = {key: value for key, value in source.items() if key != "manifest_sha256"}
    if (
        not isinstance(declared, str)
        or not _SHA.fullmatch(declared)
        or declared != expected_sha
        or _canonical_sha256(unsigned) != declared
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_SOURCE_MANIFEST_SHA256_MISMATCH")


def _validate_protocol(root: Path, protocol_path: Path, task_id: str) -> dict[str, Any]:
    protocol = _read(protocol_path, "ANALYTICS_PROTOCOL_INVALID")
    contract = _TASK_CONTRACTS[task_id]
    if (
        protocol.get("status") != "FROZEN"
        or protocol.get("task_id") != task_id
        or protocol.get("pathway_id") != contract["pathway_id"]
        or protocol.get("protocol_id") != contract["protocol_id"]
        or protocol.get("protocol_sha256") != compute_protocol_sha256(protocol)
        or not isinstance(protocol.get("freeze_record_reference"), str)
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_PROTOCOL_NOT_FROZEN_FOR_TASK")
    freeze_path = root / protocol["freeze_record_reference"]
    if freeze_path.is_symlink() or any(parent.is_symlink() for parent in freeze_path.parents):
        raise AnalyticsExperimentBundleError("ANALYTICS_PROTOCOL_FREEZE_RECEIPT_SYMLINK")
    try:
        freeze_path = freeze_path.resolve(strict=True)
        freeze_path.relative_to(root)
    except (OSError, ValueError) as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_PROTOCOL_FREEZE_RECEIPT_INVALID") from exc
    freeze = _read(freeze_path, "ANALYTICS_PROTOCOL_FREEZE_RECEIPT_INVALID")
    unsigned = {key: value for key, value in freeze.items() if key != "record_sha256"}
    if (
        freeze.get("protocol_id") != protocol.get("protocol_id")
        or freeze.get("protocol_version") != protocol.get("version")
        or freeze.get("protocol_sha256") != protocol.get("protocol_sha256")
        or freeze.get("status") != protocol.get("status")
        or freeze.get("record_sha256") != _canonical_record_hash(unsigned)
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_PROTOCOL_FREEZE_RECEIPT_BINDING_MISMATCH")
    return {"protocol": protocol, "freeze_path": freeze_path}


def _validate_evidence(
    evidence: Mapping[str, Any],
    task_id: str,
) -> list[str]:
    missing = [
        gate for gate in (*_COMMON_GATES, *_TASK_GATES[task_id])
        if evidence.get(gate) is not True
    ]
    if missing:
        raise AnalyticsExperimentBundleError(
            "ANALYTICS_EXTERNAL_GOVERNANCE_GATES_MISSING:" + ",".join(missing)
        )
    return [*_COMMON_GATES, *_TASK_GATES[task_id]]


def _split_summary(
    manifest: Mapping[str, Any],
    split: Mapping[str, Any],
) -> dict[str, Any]:
    groups = split.get("splits")
    if not isinstance(groups, dict):
        raise AnalyticsExperimentBundleError("ANALYTICS_SPLIT_GROUPS_INVALID")
    patient_ids = {
        name: set(groups[name])
        for name in ("train", "validation", "test")
    }
    if any(not patient_ids[name] for name in patient_ids):
        raise AnalyticsExperimentBundleError("ANALYTICS_SPLIT_PARTITION_EMPTY")
    counts = {
        name.upper(): sum(
            entry.get("patient_internal_id") in patient_ids[name]
            for entry in manifest["entries"]
        )
        for name in ("train", "validation", "test")
    }
    return {
        "schema_version": "1.0",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "patient_counts_by_split": {name.upper(): len(patient_ids[name]) for name in patient_ids},
        "asset_counts_by_split": counts,
        "patient_overlap_count": 0,
        "source_patient_coverage": "EXACT",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "test_pixel_access": "NOT_ACCESSED",
    }


def _build_adapter(
    task_id: str,
    endpoint_statement: str,
) -> dict[str, Any]:
    contract = _TASK_CONTRACTS[task_id]
    return {
        "schema_version": "1.0",
        "finished_utc_path": ["finished_utc"],
        "limitations_path": ["limitations"],
        "provenance_bindings": {
            "protocol_sha256": ["protocol_sha256"],
            "dataset_manifest_sha256": ["dataset_manifest_sha256"],
            "split_manifest_sha256": ["split_manifest_sha256"],
            "code_commit_sha": ["code_commit_sha"],
            "code_tree_sha": ["code_tree_sha"],
        },
        "runtime_bindings": {
            "python_version": ["runtime", "python_version"],
            "platform": ["runtime", "platform"],
            "oncoprecision_version": ["runtime", "oncoprecision_version"],
        },
        "random_seed_bindings": {"primary": ["random_seeds", "primary"]},
        "configuration_bindings": [{
            "config_path": ["parameters", "analytics"],
            "run_manifest_path": ["configuration"],
        }],
        "endpoint_bindings": [{
            "endpoint_id": contract["endpoint_id"],
            "protocol_statement": endpoint_statement,
            "metric_path": ["metrics", contract["metric_key"]],
            "sample_size_path": ["sample_sizes", contract["sample_size_key"]],
            "unit": contract["unit"],
            "method": contract["method"],
            "uncertainty": None,
            "not_evaluable_limitations": [
                "The primary endpoint is a descriptive software output and is not clinical accuracy, biological validity or diagnostic performance."
            ],
        }],
        "artifact_manifest_path": ["artifacts"],
        "artifact_roles": contract["role_paths"],
        "auxiliary_artifacts": [],
        "limitations": list(contract["limitations"]),
    }


def _source_context(
    *,
    root: Path,
    task_id: str,
    dataset_record_path: str | Path,
    evidence_path: str | Path,
    analytics_manifest_path: str | Path,
    source_manifest_path: str | Path,
    split_manifest_path: str | Path,
    protocol_snapshot_path: str | Path,
) -> dict[str, Any]:
    contract = _TASK_CONTRACTS[task_id]
    record_file = _path(dataset_record_path, root, "ANALYTICS_DATASET_RECORD", inside=False)
    evidence_file = _path(evidence_path, root, "ANALYTICS_EVIDENCE_FILE", inside=False)
    analytics_file = _path(analytics_manifest_path, root, "ANALYTICS_INPUT_MANIFEST", inside=False)
    source_file = _path(source_manifest_path, root, "ANALYTICS_SOURCE_MANIFEST", inside=False)
    split_file = _path(split_manifest_path, root, "ANALYTICS_SPLIT_MANIFEST", inside=False)
    protocol_file = _path(protocol_snapshot_path, root, "ANALYTICS_PROTOCOL_SNAPSHOT", inside=True)

    record_payload = _read(record_file, "ANALYTICS_DATASET_RECORD_INVALID")
    try:
        record = DatasetRecord.from_dict(record_payload)
        record.validate()
    except (TypeError, ValueError) as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_DATASET_RECORD_INVALID") from exc
    evidence = _read(evidence_file, "ANALYTICS_EVIDENCE_INVALID")
    analytics_manifest = _read(analytics_file, "ANALYTICS_INPUT_MANIFEST_INVALID")
    source_manifest = _read(source_file, "ANALYTICS_SOURCE_MANIFEST_INVALID")
    split = _read(split_file, "ANALYTICS_SPLIT_MANIFEST_INVALID")
    task_expected = _TASK_CONTRACTS[task_id]["analysis_kind"]
    if (
        record.dataset_id != analytics_manifest.get("dataset_id")
        or record.version != analytics_manifest.get("dataset_version")
        or record.admission_status.value != "ACCEPTED"
        or record.academic_research_use_gate != "PASS"
        or analytics_manifest.get("admission_status") != "ACCEPTED"
        or analytics_manifest.get("analysis_kind") != task_expected
        or analytics_manifest.get("source_manifest_sha256") != source_manifest.get("manifest_sha256")
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_DATASET_GOVERNANCE_OR_SOURCE_BINDING_MISMATCH")
    _validate_source_manifest(source_manifest, str(analytics_manifest.get("source_manifest_sha256")))
    gates = _validate_evidence(evidence, task_id)
    try:
        validated_manifest, manifest_sha, split_sha = _validate_manifest(
            analytics_file,
            expected_dataset_id=record.dataset_id,
            expected_kind=task_expected,
            split_path=split_file,
            repository_root=root,
        )
    except ResearchAnalyticsError as exc:
        raise AnalyticsExperimentBundleError(getattr(exc, "code", "ANALYTICS_INPUT_MANIFEST_INVALID")) from exc
    frozen = _validate_protocol(root, protocol_file, task_id)
    if (
        split.get("dataset_id") != record.dataset_id
        or split.get("dataset_manifest_sha256") != validated_manifest.get("source_manifest_sha256")
        or split.get("split_unit") != "PATIENT"
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_SPLIT_SOURCE_BINDING_MISMATCH")
    return {
        "record_file": record_file,
        "record": record,
        "record_payload": record_payload,
        "record_sha256": _canonical_sha256(record_payload),
        "evidence_file": evidence_file,
        "evidence": evidence,
        "evidence_sha256": sha256_file(evidence_file),
        "evidence_gates": gates,
        "analytics_file": analytics_file,
        "analytics_manifest": validated_manifest,
        "manifest_sha256": manifest_sha,
        "source_file": source_file,
        "source_manifest": source_manifest,
        "source_manifest_sha256": source_manifest["manifest_sha256"],
        "split_file": split_file,
        "split": split,
        "split_sha256": split_sha,
        "split_summary": _split_summary(validated_manifest, split),
        "protocol_file": protocol_file,
        "frozen": frozen,
        "task_id": task_id,
    }


def prepare_analytics_experiment(
    *,
    task_id: str,
    dataset_record_path: str | Path,
    evidence_path: str | Path,
    analytics_manifest_path: str | Path,
    source_manifest_path: str | Path,
    split_manifest_path: str | Path,
    protocol_snapshot_path: str | Path,
    repository_root: str | Path,
    experiment_id: str,
    random_seed: int,
    training_parameters: Mapping[str, Any],
    output_root: str | Path = ".oncoprecision/analytics-experiments",
) -> dict[str, Any]:
    root = _root(repository_root)
    if task_id not in _TASK_CONTRACTS:
        raise AnalyticsExperimentBundleError("ANALYTICS_TASK_NOT_REGISTERED")
    if not isinstance(experiment_id, str) or not _SLUG.fullmatch(experiment_id):
        raise AnalyticsExperimentBundleError("ANALYTICS_EXPERIMENT_ID_INVALID")
    if isinstance(random_seed, bool) or not isinstance(random_seed, int) or random_seed < 0:
        raise AnalyticsExperimentBundleError("ANALYTICS_RANDOM_SEED_INVALID")
    source = _source_context(
        root=root,
        task_id=task_id,
        dataset_record_path=dataset_record_path,
        evidence_path=evidence_path,
        analytics_manifest_path=analytics_manifest_path,
        source_manifest_path=source_manifest_path,
        split_manifest_path=split_manifest_path,
        protocol_snapshot_path=protocol_snapshot_path,
    )
    contract = _TASK_CONTRACTS[task_id]
    protocol = source["frozen"]["protocol"]
    code = _git_snapshot(root)
    output = Path(output_root).expanduser()
    if not output.is_absolute():
        output = root / output
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_OUTPUT_ROOT_SYMLINK_REJECTED")
    output = output.resolve(strict=False)
    try:
        output.relative_to(root)
    except ValueError as exc:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_OUTPUT_ROOT_MUST_BE_IN_REPOSITORY") from exc
    output.mkdir(parents=True, exist_ok=True)
    target = output / task_id / experiment_id
    if target.exists() or target.is_symlink():
        # Idempotent prepare is allowed only when the stored bundle still validates
        # against the exact same immutable inputs and source receipt.
        manifest_candidate = target / "experiment-manifest.json"
        bundle_candidate = target / "experiment.bundle.json"
        if not manifest_candidate.is_file() or not bundle_candidate.is_file():
            raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_EXISTING_OUTPUT_INCOMPLETE")
        validation = validate_analytics_experiment(
            task_id=task_id,
            manifest_path=manifest_candidate,
            bundle_path=bundle_candidate,
            dataset_record_path=dataset_record_path,
            evidence_path=evidence_path,
            analytics_manifest_path=analytics_manifest_path,
            source_manifest_path=source_manifest_path,
            split_manifest_path=split_manifest_path,
            protocol_snapshot_path=protocol_snapshot_path,
            repository_root=root,
        )
        return {
            **validation,
            "manifest_path": str(manifest_candidate),
            "bundle_path": str(bundle_candidate),
            "output_directory": str(target),
        }
    target.mkdir(parents=True, exist_ok=False)
    try:
        bundle_dir = target / "bundle"
        bundle_dir.mkdir()
        endpoint_id = contract["endpoint_id"]
        endpoint_statement = str(protocol["primary_endpoint"])
        seeds = {"primary": random_seed}
        analytics_parameters = dict(training_parameters)
        config = {
            "schema_version": "1.0",
            "random_seeds": seeds,
            "parameters": {
                "analytics": analytics_parameters,
                "training_result_adapter": _build_adapter(task_id, endpoint_statement),
            },
        }
        endpoint_contract = {
            "schema_version": "1.0",
            "protocol_sha256": compute_protocol_sha256(protocol),
            "primary_endpoint_id": endpoint_id,
            "endpoint_ids": [endpoint_id],
            "reference_standard_id": contract["reference_standard_id"],
            "reference_standard_statement": protocol.get("reference_standard"),
            "endpoints": [{
                "endpoint_id": endpoint_id,
                "role": "PRIMARY",
                "protocol_statement": endpoint_statement,
            }],
        }
        preprocessing = {
            "schema_version": "1.0",
            "task_id": task_id,
            "analysis_kind": contract["analysis_kind"],
            "method": protocol.get("method"),
            "normalization": protocol.get("normalization"),
            "coordinate_policy": protocol.get("coordinate_policy"),
            "source_manifest_sha256": source["source_manifest_sha256"],
            "limitations": list(contract["limitations"]),
        }
        statistical_plan = {
            "schema_version": "1.0",
            "protocol_sha256": compute_protocol_sha256(protocol),
            "primary_endpoint_id": endpoint_id,
            "endpoint_ids": [endpoint_id],
            "analysis_unit": "PATIENT",
            "split_unit": "PATIENT",
            "split_strategy": protocol["split_strategy"],
            "sealed_test_policy": protocol["sealed_test_policy"],
            "analysis_plan": protocol["statistical_analysis_plan"],
            "missingness_policy": "REPORT_UNAVAILABLE_AS_NOT_EVALUABLE; DO_NOT_IMPUTE",
        }
        split_audit = {
            "schema_version": "1.0",
            "audit_id": f"{task_id}-{experiment_id}",
            "dataset_manifest_sha256": source["manifest_sha256"],
            "source_manifest_sha256": source["source_manifest_sha256"],
            "split_manifest_sha256": source["split_sha256"],
            "split_unit": "PATIENT",
            "split_strategy": protocol["split_strategy"],
            **source["split_summary"],
            "audit_status": "PASS",
            "test_pixel_access": "NOT_ACCESSED",
        }
        components = {
            "split-manifest.json": source["split_file"].read_bytes(),
            "split-audit.json": (
                json.dumps(split_audit, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8"),
            "endpoint-contract.json": (
                json.dumps(endpoint_contract, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8"),
            "preprocessing.json": (
                json.dumps(preprocessing, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8"),
            "configuration.json": (
                json.dumps(config, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8"),
            "statistical-analysis-plan.json": (
                json.dumps(statistical_plan, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8"),
        }
        for filename, raw in components.items():
            _write_new_bytes(bundle_dir / filename, raw)

        experiment_payload = {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "pathway_id": contract["pathway_id"],
            "protocol_id": protocol["protocol_id"],
            "protocol_status": protocol["status"],
            "protocol_sha256": compute_protocol_sha256(protocol),
            "dataset_id": source["analytics_manifest"]["dataset_id"],
            "dataset_version": source["analytics_manifest"]["dataset_version"],
            "dataset_manifest_sha256": source["manifest_sha256"],
            "split_manifest_sha256": source["split_sha256"],
            "split_audit_sha256": sha256_file(bundle_dir / "split-audit.json"),
            "split_unit": "PATIENT",
            "split_strategy": protocol["split_strategy"],
            "preprocessing_sha256": sha256_file(bundle_dir / "preprocessing.json"),
            "config_sha256": sha256_file(bundle_dir / "configuration.json"),
            "code_commit_sha": code["code_commit_sha"],
            "code_tree_sha": code["code_tree_sha"],
            "environment": {
                "python_version": sys.version.split()[0],
                "platform": platform.platform(),
                "oncoprecision_version": __version__,
            },
            "random_seeds": seeds,
            "endpoint_ids": [endpoint_id],
            "primary_endpoint_id": endpoint_id,
            "reference_standard_id": contract["reference_standard_id"],
            "statistical_analysis_plan_sha256": sha256_file(bundle_dir / "statistical-analysis-plan.json"),
            "data_scope": "RESEARCH_COHORT",
            "created_utc": datetime.now(timezone.utc).isoformat(),
        }
        experiment_manifest = ExperimentManifest.from_dict(experiment_payload)
        manifest_file = target / "experiment-manifest.json"
        _write_new_json(manifest_file, experiment_payload)

        pathway_file = _path(
            root / "docs" / "research" / "pathways" / contract["pathway_id"] / "PATHWAY.json",
            root, "ANALYTICS_PATHWAY", inside=True
        )
        evidence_registry = _path(
            root / "docs" / "research" / "registry" / "evidence_registry.json",
            root, "ANALYTICS_EVIDENCE_REGISTRY", inside=True
        )
        source_audit = _path(
            root / "docs" / "research" / "registry" / "source_audit_registry.json",
            root, "ANALYTICS_SOURCE_AUDIT_REGISTRY", inside=True
        )
        validation_matrix = _path(
            root / "docs" / "validation" / "master_validation_matrix.json",
            root, "ANALYTICS_VALIDATION_MATRIX", inside=True
        )
        bundle = {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "manifest_sha256": experiment_manifest.sha256,
            "protocol_snapshot_path": _repo_relative(root, source["protocol_file"]),
            "freeze_record_path": _repo_relative(root, source["frozen"]["freeze_path"]),
            "pathway_path": _repo_relative(root, pathway_file),
            "evidence_registry_path": _repo_relative(root, evidence_registry),
            "source_audit_registry_path": _repo_relative(root, source_audit),
            "validation_matrix_path": _repo_relative(root, validation_matrix),
            "endpoint_contract_path": _repo_relative(root, bundle_dir / "endpoint-contract.json"),
            "split_manifest_path": _repo_relative(root, bundle_dir / "split-manifest.json"),
            "split_audit_path": _repo_relative(root, bundle_dir / "split-audit.json"),
            "preprocessing_path": _repo_relative(root, bundle_dir / "preprocessing.json"),
            "config_path": _repo_relative(root, bundle_dir / "configuration.json"),
            "statistical_analysis_plan_path": _repo_relative(root, bundle_dir / "statistical-analysis-plan.json"),
        }
        bundle_file = target / "experiment.bundle.json"
        _write_new_json(bundle_file, bundle)
        # External receipt files are copied by digest into the bundle directory.
        intake_report = {
            "schema_version": "1.0",
            "status": "ACCEPTED_WITH_EXTERNAL_OPERATOR_ATTESTATIONS",
            "dataset_record_sha256": source["record_sha256"],
            "analytics_manifest_sha256": source["manifest_sha256"],
            "source_manifest_sha256": source["source_manifest_sha256"],
            "evidence_sha256": source["evidence_sha256"],
            "required_evidence_gates": source["evidence_gates"],
            "external_approval_authenticated": False,
            "clinical_use_authorized": False,
        }
        _write_new_json(bundle_dir / "intake-report.json", intake_report)
        integrity = {
            "schema_version": "1.0",
            "analytics_manifest_sha256": source["manifest_sha256"],
            "source_manifest_sha256": source["source_manifest_sha256"],
            "source_manifest_file_sha256": sha256_file(source["source_file"]),
            "split_manifest_sha256": source["split_sha256"],
            "protocol_file_sha256": sha256_file(source["protocol_file"]),
            "protocol_sha256": compute_protocol_sha256(protocol),
            "code_commit_sha": code["code_commit_sha"],
            "code_tree_sha": code["code_tree_sha"],
            "test_pixel_access": "NOT_ACCESSED",
            "clinical_use_authorized": False,
        }
        _write_new_json(bundle_dir / "run-integrity-manifest.json", integrity)
        validation = validate_analytics_experiment(
            task_id=task_id,
            manifest_path=manifest_file,
            bundle_path=bundle_file,
            dataset_record_path=dataset_record_path,
            evidence_path=evidence_path,
            analytics_manifest_path=analytics_manifest_path,
            source_manifest_path=source_manifest_path,
            split_manifest_path=split_manifest_path,
            protocol_snapshot_path=protocol_snapshot_path,
            repository_root=root,
        )
        return {
            **validation,
            "manifest_path": str(manifest_file),
            "bundle_path": str(bundle_file),
            "output_directory": str(target),
        }
    except Exception:
        # Never leave a partial bundle that could be mistaken for an immutable prepare.
        import shutil
        shutil.rmtree(target, ignore_errors=True)
        raise



def finalize_analytics_run_manifest(
    *,
    task_id: str,
    manifest_path: str | Path,
    bundle_path: str | Path,
    split_manifest_path: str | Path,
    run_root: str | Path,
    run_context: Mapping[str, Any],
    repository_root: str | Path,
) -> dict[str, Any]:
    """Bind an existing NVCE/MLLE result to the registered run and standard adapter."""
    root = _root(repository_root)
    contract = _TASK_CONTRACTS.get(task_id)
    if contract is None:
        raise AnalyticsExperimentBundleError("ANALYTICS_TASK_NOT_REGISTERED")
    manifest_file = _path(manifest_path, root, "ANALYTICS_EXPERIMENT_MANIFEST", inside=True)
    bundle_file = _path(bundle_path, root, "ANALYTICS_EXPERIMENT_BUNDLE", inside=True)
    input_manifest_file = _path(
        run_context["analytics_manifest_path"], root, "ANALYTICS_INPUT_MANIFEST", inside=False
    )
    split_file = _path(split_manifest_path, root, "ANALYTICS_SPLIT_MANIFEST", inside=False)
    run_dir = Path(run_root).expanduser().resolve(strict=True)
    if not run_dir.is_dir() or run_dir.is_symlink():
        raise AnalyticsExperimentBundleError("ANALYTICS_RUN_DIRECTORY_INVALID")
    experiment_manifest = ExperimentManifest.from_file(manifest_file)
    bundle = _read(bundle_file, "ANALYTICS_EXPERIMENT_BUNDLE_INVALID")
    config_path = resolve_bundle_component_path(bundle_file, root, "config_path")
    config = _read(config_path, "ANALYTICS_EXPERIMENT_CONFIG_INVALID")
    input_manifest = _read(input_manifest_file, "ANALYTICS_INPUT_MANIFEST_INVALID")
    start_receipt = dict(run_context["start_receipt"])
    if (
        bundle.get("manifest_sha256") != experiment_manifest.sha256
        or run_context.get("manifest_sha256") != experiment_manifest.sha256
        or start_receipt.get("run_id") != run_context.get("start_receipt", {}).get("run_id")
        or not isinstance(start_receipt.get("started_utc"), str)
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_RUN_REGISTRY_CONTEXT_MISMATCH")
    expected_config = config.get("parameters", {}).get("analytics")
    if not isinstance(expected_config, dict):
        raise AnalyticsExperimentBundleError("ANALYTICS_RUN_CONFIG_INVALID")

    run_manifest_path = run_dir / "run_manifest.json"
    run_manifest = _read(run_manifest_path, "ANALYTICS_RUN_MANIFEST_INVALID")
    artifacts = run_manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise AnalyticsExperimentBundleError("ANALYTICS_RUN_ARTIFACT_INVENTORY_MISSING")
    for artifact in artifacts:
        if (
            not isinstance(artifact, dict)
            or not isinstance(artifact.get("path"), str)
            or not _SHA.fullmatch(str(artifact.get("sha256", "")))
            or not isinstance(artifact.get("byte_size"), int)
        ):
            raise AnalyticsExperimentBundleError("ANALYTICS_RUN_ARTIFACT_RECORD_INVALID")
        relative = PurePosixPath(artifact["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise AnalyticsExperimentBundleError("ANALYTICS_RUN_ARTIFACT_PATH_INVALID")
        artifact_path = run_dir.joinpath(*relative.parts)
        if artifact_path.is_symlink() or any(parent.is_symlink() for parent in artifact_path.parents):
            raise AnalyticsExperimentBundleError("ANALYTICS_RUN_ARTIFACT_SYMLINK_REJECTED")
        if (
            not artifact_path.is_file()
            or sha256_file(artifact_path) != artifact["sha256"]
            or artifact_path.stat().st_size != artifact["byte_size"]
        ):
            raise AnalyticsExperimentBundleError("ANALYTICS_RUN_ARTIFACT_HASH_MISMATCH")

    seed = experiment_manifest.payload["random_seeds"]["primary"]
    train_entries = [
        entry for entry in input_manifest["entries"]
        if entry.get("source_split") == "TRAIN"
    ]
    train_patients = {
        entry["patient_internal_id"] for entry in train_entries
    }
    if not train_entries or not train_patients:
        raise AnalyticsExperimentBundleError("ANALYTICS_RUN_TRAIN_SUPPORT_EMPTY")
    if task_id == "nvce-feature-stability":
        records_path = run_dir / "nvce_features.jsonl"
        stability_values: list[float] = []
        try:
            with records_path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    record = json.loads(line)
                    if record.get("source_split") != "TRAIN":
                        continue
                    feature_stability = (
                        record.get("perturbation_stability", {}).get("feature_stability", {})
                    )
                    for item in feature_stability.values():
                        value = item.get("median_absolute_relative_change")
                        if (
                            item.get("status") == "EVALUATED_SINGLE_IMAGE_PERTURBATION_ONLY"
                            and isinstance(value, (int, float))
                            and not isinstance(value, bool)
                            and math.isfinite(float(value))
                        ):
                            stability_values.append(float(value))
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError) as exc:
            raise AnalyticsExperimentBundleError("ANALYTICS_NVCE_STABILITY_ARTIFACT_INVALID") from exc
        if not stability_values:
            raise AnalyticsExperimentBundleError("ANALYTICS_NVCE_PRIMARY_ENDPOINT_NOT_ESTIMABLE")
        metric_value = float(statistics.median(stability_values))
        metric_name = contract["metric_key"]
        metric_denominator = len(stability_values)
    else:
        records_path = run_dir / "mlle_measurements.jsonl"
        measured_train = 0
        try:
            with records_path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    record = json.loads(line)
                    if record.get("source_split") == "TRAIN":
                        measured_train += 1
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
            raise AnalyticsExperimentBundleError("ANALYTICS_MLLE_MEASUREMENT_ARTIFACT_INVALID") from exc
        metric_value = float(measured_train / len(train_entries))
        metric_name = contract["metric_key"]
        metric_denominator = len(train_entries)
    if not math.isfinite(metric_value):
        raise AnalyticsExperimentBundleError("ANALYTICS_PRIMARY_METRIC_NONFINITE")

    run_manifest.update({
        "status": "COMPLETE_WITH_LIMITATIONS",
        "experiment_id": experiment_manifest.experiment_id,
        "run_id": start_receipt["run_id"],
        "protocol_sha256": experiment_manifest.payload["protocol_sha256"],
        "dataset_manifest_sha256": experiment_manifest.payload["dataset_manifest_sha256"],
        "split_manifest_sha256": experiment_manifest.payload["split_manifest_sha256"],
        "code_commit_sha": experiment_manifest.payload["code_commit_sha"],
        "code_tree_sha": experiment_manifest.payload["code_tree_sha"],
        "runtime": {
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
            "oncoprecision_version": __version__,
        },
        "random_seeds": {"primary": seed},
        "configuration": expected_config,
        "metrics": {metric_name: metric_value},
        "sample_sizes": {"train_patients": len(train_patients), "metric_denominator": metric_denominator},
        "started_utc": start_receipt["started_utc"],
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "limitations": list(dict.fromkeys([
            *(run_manifest.get("limitations", []) if isinstance(run_manifest.get("limitations"), list) else []),
            *contract["limitations"],
            "Experiment Registry verification proves provenance and schema integrity, not scientific validity or clinical performance.",
        ])),
        "test_pixel_access": "NOT_ACCESSED",
        "clinical_deployment": "BLOCKED",
    })
    run_manifest.pop("run_manifest_sha256", None)
    run_manifest["run_manifest_sha256"] = _canonical_sha256(run_manifest)
    raw = (
        json.dumps(run_manifest, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".run_manifest.", suffix=".tmp", dir=run_dir
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, run_manifest_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {
        "status": "FINALIZED_FOR_EXPERIMENT_REGISTRY",
        "experiment_id": experiment_manifest.experiment_id,
        "run_id": start_receipt["run_id"],
        "run_manifest_path": str(run_manifest_path),
        "run_manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "primary_endpoint_id": contract["endpoint_id"],
        "primary_metric": metric_value,
        "primary_metric_name": metric_name,
        "train_patient_count": len(train_patients),
        "test_pixel_access": "NOT_ACCESSED",
        "clinical_deployment": "BLOCKED",
    }



def validate_analytics_experiment(
    *,
    task_id: str,
    manifest_path: str | Path,
    bundle_path: str | Path,
    dataset_record_path: str | Path,
    evidence_path: str | Path,
    analytics_manifest_path: str | Path,
    source_manifest_path: str | Path,
    split_manifest_path: str | Path,
    protocol_snapshot_path: str | Path,
    repository_root: str | Path,
) -> dict[str, Any]:
    root = _root(repository_root)
    contract = _TASK_CONTRACTS.get(task_id)
    if contract is None:
        raise AnalyticsExperimentBundleError("ANALYTICS_TASK_NOT_REGISTERED")
    manifest_file = _path(manifest_path, root, "ANALYTICS_EXPERIMENT_MANIFEST", inside=True)
    bundle_file = _path(bundle_path, root, "ANALYTICS_EXPERIMENT_BUNDLE", inside=True)
    manifest = ExperimentManifest.from_file(manifest_file)
    bundle = _read(bundle_file, "ANALYTICS_EXPERIMENT_BUNDLE_INVALID")
    if (
        set(bundle) != BUNDLE_FIELDS
        or bundle.get("schema_version") != "1.0"
        or bundle.get("experiment_id") != manifest.experiment_id
        or bundle.get("manifest_sha256") != manifest.sha256
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_EXPERIMENT_BUNDLE_MANIFEST_MISMATCH")
    source = _source_context(
        root=root, task_id=task_id,
        dataset_record_path=dataset_record_path, evidence_path=evidence_path,
        analytics_manifest_path=analytics_manifest_path, source_manifest_path=source_manifest_path,
        split_manifest_path=split_manifest_path, protocol_snapshot_path=protocol_snapshot_path,
    )
    protocol = source["frozen"]["protocol"]
    code = _git_snapshot(root)
    if (
        manifest.payload["pathway_id"] != contract["pathway_id"]
        or manifest.payload["protocol_id"] != protocol["protocol_id"]
        or manifest.payload["protocol_status"] != "FROZEN"
        or manifest.payload["protocol_sha256"] != compute_protocol_sha256(protocol)
        or manifest.payload["dataset_id"] != source["analytics_manifest"]["dataset_id"]
        or manifest.payload["dataset_version"] != source["analytics_manifest"]["dataset_version"]
        or manifest.payload["dataset_manifest_sha256"] != source["manifest_sha256"]
        or manifest.payload["split_manifest_sha256"] != source["split_sha256"]
        or manifest.payload["code_commit_sha"] != code["code_commit_sha"]
        or manifest.payload["code_tree_sha"] != code["code_tree_sha"]
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_EXPERIMENT_PROVENANCE_MISMATCH")
    components = {
        key: resolve_bundle_component_path(bundle_file, root, key)
        for key in BUNDLE_FIELDS if key.endswith("_path")
    }
    for key, path in (
        ("protocol_snapshot_path", source["protocol_file"]),
        ("freeze_record_path", source["frozen"]["freeze_path"]),
        ("pathway_path", root / "docs" / "research" / "pathways" / contract["pathway_id"] / "PATHWAY.json"),
        ("evidence_registry_path", root / "docs" / "research" / "registry" / "evidence_registry.json"),
        ("source_audit_registry_path", root / "docs" / "research" / "registry" / "source_audit_registry.json"),
        ("validation_matrix_path", root / "docs" / "validation" / "master_validation_matrix.json"),
    ):
        if components[key] != path.resolve(strict=True):
            raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_COMPONENT_SOURCE_MISMATCH:" + key)
    if (
        sha256_file(components["split_manifest_path"]) != source["split_sha256"]
        or sha256_file(components["split_audit_path"]) != manifest.payload["split_audit_sha256"]
        or sha256_file(components["preprocessing_path"]) != manifest.payload["preprocessing_sha256"]
        or sha256_file(components["config_path"]) != manifest.payload["config_sha256"]
        or sha256_file(components["statistical_analysis_plan_path"]) != manifest.payload["statistical_analysis_plan_sha256"]
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_COMPONENT_HASH_MISMATCH")
    config = _read(components["config_path"], "ANALYTICS_BUNDLE_CONFIG_INVALID")
    endpoint = _read(components["endpoint_contract_path"], "ANALYTICS_BUNDLE_ENDPOINT_INVALID")
    if (
        config.get("random_seeds") != manifest.payload["random_seeds"]
        or not isinstance(config.get("parameters"), dict)
        or config["parameters"].get("training_result_adapter") != _build_adapter(
            task_id, str(protocol["primary_endpoint"])
        )
        or endpoint.get("primary_endpoint_id") != contract["endpoint_id"]
        or endpoint.get("endpoint_ids") != manifest.payload["endpoint_ids"]
        or endpoint.get("protocol_sha256") != manifest.payload["protocol_sha256"]
        or not isinstance(endpoint.get("endpoints"), list)
        or len(endpoint["endpoints"]) != 1
        or endpoint["endpoints"][0].get("protocol_statement") != protocol["primary_endpoint"]
    ):
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_ENDPOINT_OR_CONFIG_MISMATCH")

    directory = bundle_file.parent / "bundle"
    inventory_files = [
        ("experiment-bundle", bundle_file),
        ("experiment-manifest", manifest_file),
        ("protocol-snapshot", source["protocol_file"]),
        ("protocol-freeze-record", source["frozen"]["freeze_path"]),
        ("pathway", components["pathway_path"]),
        ("evidence-registry", components["evidence_registry_path"]),
        ("source-audit-registry", components["source_audit_registry_path"]),
        ("validation-matrix", components["validation_matrix_path"]),
        ("endpoint-contract", components["endpoint_contract_path"]),
        ("split-manifest", components["split_manifest_path"]),
        ("split-audit", components["split_audit_path"]),
        ("preprocessing", components["preprocessing_path"]),
        ("configuration", components["config_path"]),
        ("statistical-analysis-plan", components["statistical_analysis_plan_path"]),
        ("dataset-manifest", source["analytics_file"]),
        ("intake-report", directory / "intake-report.json"),
        ("run-integrity-manifest", directory / "run-integrity-manifest.json"),
    ]
    artifact_records = [{
        "artifact_id": role,
        "artifact_sha256": sha256_file(path),
        "media_type": "application/json" if path.suffix == ".json" else "application/x-ndjson",
        "byte_size": path.stat().st_size,
        "role": role,
    } for role, path in inventory_files]
    if {item["role"] for item in artifact_records} != _REQUIRED_BUNDLE_ARTIFACT_ROLES:
        raise AnalyticsExperimentBundleError("ANALYTICS_BUNDLE_ARTIFACT_INVENTORY_INCOMPLETE")
    payload = {
        "status": "PASS",
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": sha256_file(bundle_file),
        "dataset_manifest_sha256": source["manifest_sha256"],
        "intake_report_sha256": sha256_file(directory / "intake-report.json"),
        "run_integrity_manifest_sha256": sha256_file(directory / "run-integrity-manifest.json"),
        "split_manifest_sha256": source["split_sha256"],
        "split_audit_sha256": sha256_file(components["split_audit_path"]),
        "artifact_records": artifact_records,
        "clinical_use_authorized": False,
        "test_pixel_access": "NOT_ACCESSED",
        "limitations": list(contract["limitations"]),
    }
    return {**payload, "validation_report_sha256": _canonical_sha256(payload)}
