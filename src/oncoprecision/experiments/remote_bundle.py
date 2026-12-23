"""Evidence-bound remote Mammo-MX FCM experiment bundles (no local archive mirror)."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import shutil
from typing import Any, Mapping

from oncoprecision import __version__
from oncoprecision.datasets.mammo_mx import COHORT_ARCHIVES, DATASET_ID, EXPECTED_VERSION
from oncoprecision.experiments.bundle import BUNDLE_FIELDS, resolve_bundle_component_path
from oncoprecision.experiments.execution import sha256_file
from oncoprecision.experiments.registry import (
    ExperimentManifest, _REQUIRED_BUNDLE_ARTIFACT_ROLES,
)
from oncoprecision.research_os import _canonical_record_hash, compute_protocol_sha256
from oncoprecision.training.bcqe_fcm import BCQEFuzzyTrainingError, build_bcqe_fcm_configuration, _validate_fcm_protocol
from oncoprecision.experiments.training_result import TrainingResultAdapterError, _load_adapter_configuration

_SHA = re.compile(r"^[0-9a-f]{64}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AUDIT_NAMES = {
    "dataset_manifest": "bcqe_density_dataset_manifest.json",
    "audit_report": "bcqe_density_audit_report.json",
    "audit_receipt": "mammo_mx_remote_audit_receipt.json",
    "acquisition_manifest": "mammo_mx_acquisition_manifest.json",
    "implementation_manifest": "mammo_mx_audit_implementation_manifest.json",
    "execution_config": "mammo_mx_audit_execution_config.json",
}


class RemoteExperimentBundleError(ValueError):
    """Reason-coded remote experiment bundle failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_CANONICAL_JSON_INVALID") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _read(path: Path, code: str) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise RemoteExperimentBundleError("REMOTE_BUNDLE_DUPLICATE_JSON_KEY")
            result[key] = value
        return result
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(RemoteExperimentBundleError("REMOTE_BUNDLE_NONFINITE_JSON")),
        )
    except RemoteExperimentBundleError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteExperimentBundleError(code) from exc
    if not isinstance(value, dict):
        raise RemoteExperimentBundleError(code)
    return value


def _root(value: str | Path) -> Path:
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except OSError as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_REPOSITORY_ROOT_INVALID") from exc
    if not (root / "pyproject.toml").is_file() or not (root / "src/oncoprecision").is_dir():
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_REPOSITORY_ROOT_INVALID")
    return root


def _repo_file(root: Path, value: str | Path, code: str) -> Path:
    item = Path(value).expanduser()
    candidate = item if item.is_absolute() else root / item
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteExperimentBundleError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise RemoteExperimentBundleError(code + "_MUST_BE_EXISTING_REPOSITORY_FILE") from exc
    if not resolved.is_file():
        raise RemoteExperimentBundleError(code + "_NOT_REGULAR_FILE")
    return resolved


def _external_file(root: Path, value: str | Path, code: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteExperimentBundleError(code + "_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise RemoteExperimentBundleError(code + "_NOT_FOUND") from exc
    try:
        resolved.relative_to(root)
    except ValueError:
        pass
    else:
        raise RemoteExperimentBundleError(code + "_MUST_BE_OUTSIDE_REPOSITORY")
    if not resolved.is_file():
        raise RemoteExperimentBundleError(code + "_NOT_REGULAR_FILE")
    return resolved


def _repo_rel(root: Path, path: Path) -> str:
    try:
        return path.resolve(strict=True).relative_to(root).as_posix()
    except (OSError, ValueError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_COMPONENT_OUTSIDE_REPOSITORY") from exc


def _git_snapshot(root: Path) -> dict[str, str]:
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=15).stdout.strip()
        tree = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD^{tree}"], check=True, capture_output=True, text=True, timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_GIT_PROVENANCE_UNAVAILABLE") from exc
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", tree):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_GIT_PROVENANCE_INVALID")
    return {"code_commit_sha": commit, "code_tree_sha": tree}


def _frozen_protocol(root: Path, value: str | Path) -> dict[str, Any]:
    try:
        protocol, protocol_path, protocol_file_sha = _validate_fcm_protocol(root, protocol_snapshot_path=value)
    except BCQEFuzzyTrainingError as exc:
        raise RemoteExperimentBundleError(str(exc)) from exc
    if (
        protocol.get("status") not in {"FROZEN", "PREREGISTERED"}
        or protocol.get("protocol_id") != "bcqe-fcm-exploratory-protocol-v1"
        or protocol.get("pathway_id") != "bcqe-composition"
        or protocol.get("data_scope") != "RESEARCH_COHORT"
        or protocol.get("patient_grouping_key") != "PATIENT"
        or protocol.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or protocol.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
        or protocol.get("protocol_sha256") != compute_protocol_sha256(protocol)
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_PROTOCOL_NOT_FROZEN_OR_SCOPE_INVALID")
    freeze_ref = protocol.get("freeze_record_reference")
    if not isinstance(freeze_ref, str) or not freeze_ref:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_FREEZE_RECEIPT_REFERENCE_MISSING")
    freeze_path = _repo_file(root, freeze_ref, "REMOTE_BUNDLE_FREEZE_RECEIPT")
    freeze = _read(freeze_path, "REMOTE_BUNDLE_FREEZE_RECEIPT_INVALID")
    if (
        freeze.get("protocol_id") != protocol.get("protocol_id")
        or freeze.get("protocol_version") != protocol.get("version")
        or freeze.get("protocol_sha256") != protocol.get("protocol_sha256")
        or freeze.get("status") != protocol.get("status")
        or freeze.get("record_sha256") != _canonical_record_hash({k: v for k, v in freeze.items() if k != "record_sha256"})
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_FREEZE_RECEIPT_BINDING_MISMATCH")
    pathway = _repo_file(root, Path("docs/research/pathways") / str(protocol["pathway_id"]) / "PATHWAY.json", "REMOTE_BUNDLE_PATHWAY")
    evidence = _repo_file(root, "docs/research/registry/evidence_registry.json", "REMOTE_BUNDLE_EVIDENCE_REGISTRY")
    source_audit = _repo_file(root, "docs/research/registry/source_audit_registry.json", "REMOTE_BUNDLE_SOURCE_AUDIT_REGISTRY")
    matrix = _repo_file(root, "docs/validation/master_validation_matrix.json", "REMOTE_BUNDLE_VALIDATION_MATRIX")
    return {
        "protocol": protocol, "protocol_path": protocol_path, "protocol_file_sha256": protocol_file_sha,
        "freeze_path": freeze_path, "freeze": freeze, "pathway": pathway,
        "evidence": evidence, "source_audit": source_audit, "matrix": matrix,
    }


def _validate_acquisition_manifest(
    *,
    acquisition_path: Path,
    acquisition: Mapping[str, Any],
    dataset_manifest: Mapping[str, Any],
    implementation_manifest: Mapping[str, Any],
    execution_config: Mapping[str, Any],
) -> None:
    """Verify both the embedded canonical content hash and serialized file hash.

    The remote audit records SHA-256 of the exact pretty-printed acquisition file
    in the dataset manifest/receipt, while the acquisition file's own manifest_sha256
    covers its canonical JSON payload excluding that field. These hashes are distinct
    by design and must never be compared to each other.
    """
    unsigned = {key: value for key, value in acquisition.items() if key != "manifest_sha256"}
    if (
        acquisition.get("manifest_sha256") != _digest(unsigned)
        or sha256_file(acquisition_path) != dataset_manifest.get("acquisition_manifest_sha256")
        or acquisition.get("record_id") != 17740027
        or acquisition.get("doi") != "10.5281/zenodo.17740027"
        or acquisition.get("version") != EXPECTED_VERSION
        or acquisition.get("metadata_csv_sha256") != dataset_manifest.get("metadata_sha256")
        or acquisition.get("implementation_manifest_sha256")
        != implementation_manifest.get("manifest_sha256")
        or acquisition.get("execution_config_sha256") != execution_config.get("config_sha256")
        or acquisition.get("data_stored_in_git") is not False
        or acquisition.get("full_archive_downloaded") is not False
        or acquisition.get("whole_archive_md5_verified") is not False
        or acquisition.get("transfer_mode") != "SELECTIVE_HTTP_RANGE_MEMBER_ONLY"
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_ACQUISITION_MANIFEST_MISMATCH")


def _source_inputs(
    root: Path, dataset_record_path: str | Path, audit_output_dir: str | Path, split_manifest_path: str | Path
) -> dict[str, Any]:
    from oncoprecision.governance.contracts import DatasetRecord

    record_path = _external_file(root, dataset_record_path, "REMOTE_BUNDLE_DATASET_RECORD")
    audit_dir = Path(audit_output_dir).expanduser()
    if not audit_dir.is_absolute():
        audit_dir = Path.cwd() / audit_dir
    if audit_dir.is_symlink() or any(parent.is_symlink() for parent in audit_dir.parents):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_DIRECTORY_SYMLINK_REJECTED")
    try:
        audit_dir = audit_dir.resolve(strict=True)
        audit_dir.relative_to(root)
    except ValueError:
        pass
    except OSError as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_DIRECTORY_NOT_FOUND") from exc
    else:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_DIRECTORY_MUST_BE_EXTERNAL")
    if not audit_dir.is_dir():
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_DIRECTORY_INVALID")
    split_path = _external_file(root, split_manifest_path, "REMOTE_BUNDLE_SPLIT")
    audit_files = {key: audit_dir / name for key, name in _AUDIT_NAMES.items()}
    if any(path.is_symlink() or not path.is_file() for path in audit_files.values()):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_OUTPUT_INCOMPLETE")

    try:
        record = DatasetRecord.from_dict(_read(record_path, "REMOTE_BUNDLE_DATASET_RECORD_INVALID"))
        record.validate()
    except (TypeError, ValueError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_DATASET_RECORD_INVALID") from exc
    if (
        record.dataset_id != DATASET_ID or record.version != EXPECTED_VERSION
        or record.admission_status.value != "ACCEPTED" or record.academic_research_use_gate != "PASS"
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_DATASET_GOVERNANCE_NOT_ACCEPTED")

    manifest = _read(audit_files["dataset_manifest"], "REMOTE_BUNDLE_DATASET_MANIFEST_INVALID")
    report = _read(audit_files["audit_report"], "REMOTE_BUNDLE_AUDIT_REPORT_INVALID")
    receipt = _read(audit_files["audit_receipt"], "REMOTE_BUNDLE_AUDIT_RECEIPT_INVALID")
    acquisition = _read(audit_files["acquisition_manifest"], "REMOTE_BUNDLE_ACQUISITION_MANIFEST_INVALID")
    implementation = _read(audit_files["implementation_manifest"], "REMOTE_BUNDLE_IMPLEMENTATION_MANIFEST_INVALID")
    execution = _read(audit_files["execution_config"], "REMOTE_BUNDLE_EXECUTION_CONFIG_INVALID")
    split = _read(split_path, "REMOTE_BUNDLE_SPLIT_MANIFEST_INVALID")

    declared = manifest.get("manifest_sha256")
    canonical_manifest = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    entries = manifest.get("entries")
    if (
        not isinstance(declared, str) or not _SHA.fullmatch(declared) or _digest(canonical_manifest) != declared
        or manifest.get("dataset_id") != DATASET_ID or manifest.get("source_version") != EXPECTED_VERSION
        or manifest.get("admission_status") != "ACCEPTED"
        or manifest.get("full_cohort_archive_coverage") is not True
        or set(manifest.get("selected_cohort_archives", [])) != set(COHORT_ARCHIVES)
        or not isinstance(entries, list) or not entries
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_DATASET_MANIFEST_NOT_ELIGIBLE")

    impl_hash = implementation.get("manifest_sha256")
    impl_payload = {k: v for k, v in implementation.items() if k != "manifest_sha256"}
    execution_hash = execution.get("config_sha256")
    execution_payload = {k: v for k, v in execution.items() if k != "config_sha256"}
    if (
        impl_hash != _digest(impl_payload) or execution_hash != _digest(execution_payload)
        or manifest.get("audit_code_manifest_sha256", manifest.get("audit_implementation_manifest_sha256")) != impl_hash
        or manifest.get("audit_execution_config_sha256") != execution_hash
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_CONTROL_HASH_MISMATCH")

    if (
        report.get("dataset_id") != DATASET_ID or report.get("source_version") != EXPECTED_VERSION
        or report.get("status") not in {"AUDITED", "CLASS_COVERAGE_INCOMPLETE"}
        or report.get("admission_status") != "ACCEPTED"
        or report.get("full_cohort_archive_coverage") is not True
        or report.get("remote_fcm_eligible") is not True or report.get("manifest_sha256") != declared
        or report.get("decoded_image_count") != len(entries) or report.get("matched_image_count") != len(entries)
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_REPORT_NOT_FCM_ELIGIBLE")
    if (
        receipt.get("status") != "COMPLETED" or not isinstance(receipt.get("run_id"), str)
        or not receipt.get("run_id") or receipt.get("manifest_sha256") != declared
        or receipt.get("remote_fcm_eligible") is not True or receipt.get("full_cohort_archive_coverage") is not True
        or receipt.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or receipt.get("whole_archive_md5_verified") is not False
        or receipt.get("audit_report_sha256") != _digest(report)
        or receipt.get("audit_code_manifest_sha256", receipt.get("audit_implementation_manifest_sha256")) != impl_hash
        or receipt.get("audit_execution_config_sha256") != execution_hash
        or receipt.get("metadata_csv_sha256") != manifest.get("metadata_sha256")
        or receipt.get("acquisition_manifest_sha256") != manifest.get("acquisition_manifest_sha256")
        or receipt.get("completed_image_count") != len(entries)
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_RECEIPT_NOT_ELIGIBLE")
    _validate_acquisition_manifest(
        acquisition_path=audit_files["acquisition_manifest"],
        acquisition=acquisition,
        dataset_manifest=manifest,
        implementation_manifest=implementation,
        execution_config=execution,
    )

    patient_hashes: set[str] = set()
    image_hashes: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise RemoteExperimentBundleError("REMOTE_BUNDLE_DATASET_ENTRY_INVALID")
        patient, image_sha, pixel_sha = item.get("patient_internal_id"), item.get("image_sha256"), item.get("pixel_sha256")
        if (
            not isinstance(patient, str) or not re.fullmatch(r"p_[0-9a-f]{32}", patient)
            or not isinstance(image_sha, str) or not _SHA.fullmatch(image_sha) or image_sha in image_hashes
            or not isinstance(pixel_sha, str) or not _SHA.fullmatch(pixel_sha)
            or item.get("patient_identity_source") != "IMAGE_ID_PATIENT_TOKEN_HMAC"
        ):
            raise RemoteExperimentBundleError("REMOTE_BUNDLE_DATASET_ENTRY_IDENTITY_INVALID")
        patient_hashes.add(hashlib.sha256(patient.encode("utf-8")).hexdigest())
        image_hashes.add(image_sha)
    if report.get("patient_count") != len(patient_hashes):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_AUDIT_PATIENT_COUNT_MISMATCH")

    if (
        set(split) != {"schema_version", "split_id", "dataset_manifest_sha256", "data_scope", "split_unit", "split_strategy", "sealed_test_policy", "groups"}
        or split.get("schema_version") != "1.0" or split.get("dataset_manifest_sha256") != declared
        or split.get("data_scope") != "RESEARCH_COHORT" or split.get("split_unit") != "PATIENT"
        or split.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or split.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
        or not isinstance(split.get("groups"), list)
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_SPLIT_CONTEXT_INVALID")
    group_hashes: set[str] = set()
    split_counts = {"TRAIN": 0, "VALIDATION": 0, "TEST": 0}
    for item in split["groups"]:
        if (
            not isinstance(item, dict) or set(item) != {"group_sha256", "partition"}
            or not isinstance(item.get("group_sha256"), str) or not _SHA.fullmatch(item["group_sha256"])
            or item["group_sha256"] in group_hashes or item.get("partition") not in split_counts
        ):
            raise RemoteExperimentBundleError("REMOTE_BUNDLE_SPLIT_GROUP_INVALID")
        group_hashes.add(item["group_sha256"])
        split_counts[item["partition"]] += 1
    if group_hashes != patient_hashes or min(split_counts.values()) < 1 or len(patient_hashes) < 20:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_SPLIT_PATIENT_COVERAGE_INVALID")
    return {
        "record_path": record_path, "audit_dir": audit_dir, "audit_files": audit_files,
        "manifest": manifest, "report": report, "receipt": receipt, "split": split,
        "split_path": split_path, "split_sha256": sha256_file(split_path),
        "split_counts": split_counts, "patient_count": len(patient_hashes), "image_count": len(image_hashes),
    }


def _write_new_bytes(path: Path, raw: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_OUTPUT_ALREADY_EXISTS")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_OUTPUT_ALREADY_EXISTS") from exc
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def _write_new_json(path: Path, value: Mapping[str, Any]) -> str:
    raw = (json.dumps(dict(value), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    return _write_new_bytes(path, raw)


def prepare_remote_fcm_experiment(
    *,
    dataset_record_path: str | Path,
    audit_output_dir: str | Path,
    split_manifest_path: str | Path,
    protocol_snapshot_path: str | Path,
    repository_root: str | Path = ".",
    experiment_id: str,
    seed: int = 20261214,
    samples_per_patient: int = 64,
    minimum_patients: int = 20,
    cache_retention_policy: str = "EVICT_AFTER_USE",
    output_root: str | Path = ".oncoprecision/remote-bcqe-experiments",
) -> dict[str, Any]:
    """Prepare exact remote FCM manifest, bundle, config, split audit and endpoints."""
    root = _root(repository_root)
    if not isinstance(experiment_id, str) or not _SLUG.fullmatch(experiment_id):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_EXPERIMENT_ID_INVALID")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_SEED_INVALID")
    if isinstance(samples_per_patient, bool) or not isinstance(samples_per_patient, int) or samples_per_patient < 8:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_SAMPLES_PER_PATIENT_INVALID")
    if isinstance(minimum_patients, bool) or not isinstance(minimum_patients, int) or minimum_patients < 20:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_MINIMUM_PATIENTS_INVALID")
    if cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_CACHE_POLICY_INVALID")

    source = _source_inputs(root, dataset_record_path, audit_output_dir, split_manifest_path)
    frozen = _frozen_protocol(root, protocol_snapshot_path)
    protocol = frozen["protocol"]
    if source["split"]["split_strategy"] != protocol["split_strategy"]:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_PROTOCOL_SPLIT_STRATEGY_MISMATCH")

    raw_output = Path(output_root).expanduser()
    if not raw_output.is_absolute():
        raw_output = root / raw_output
    if raw_output.is_symlink() or any(parent.is_symlink() for parent in raw_output.parents):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_OUTPUT_ROOT_SYMLINK_REJECTED")
    output_root_path = raw_output.resolve(strict=False)
    try:
        output_root_path.relative_to(root)
    except ValueError as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_OUTPUT_ROOT_MUST_BE_INSIDE_REPOSITORY") from exc
    output_root_path.mkdir(parents=True, exist_ok=True)
    target = output_root_path / experiment_id
    if target.exists() or target.is_symlink():
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_EXPERIMENT_DIRECTORY_ALREADY_EXISTS")
    target.mkdir()

    try:
        bundle_dir = target / "bundle"
        bundle_dir.mkdir()
        endpoint_id = "bcqe-b0-train-stability"
        endpoint_statement = str(protocol["primary_endpoint"])
        random_seeds = {"fcm": seed, "b1": seed + 1000}
        fcm_config = build_bcqe_fcm_configuration(
            seed=seed, samples_per_patient=samples_per_patient, minimum_patients=minimum_patients,
            frozen_split=True, cache_retention_policy=cache_retention_policy,
        )
        adapter = {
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
            "random_seed_bindings": {
                "fcm": ["random_seeds", "fcm"], "b1": ["random_seeds", "b1"],
            },
            "configuration_bindings": [
                {"config_path": ["parameters", "bcqe_fcm"], "run_manifest_path": ["configuration"]}
            ],
            "endpoint_bindings": [{
                "endpoint_id": endpoint_id,
                "protocol_statement": endpoint_statement,
                "metric_path": ["metrics", "B0_train_stability_ari_mean"],
                "sample_size_path": ["sample_sizes", "training_patients"],
                "unit": "ARI (dimensionless)",
                "method": "Mean adjusted Rand index across preregistered TRAIN initializations versus the primary B0 fit.",
                "uncertainty": None,
                "not_evaluable_limitations": [
                    "This is an unsupervised model-stability measure, not a biological reference or diagnostic endpoint.",
                    "A successful run does not establish tissue identity, clinical performance or calibrated uncertainty.",
                ],
            }],
            "artifact_manifest_path": ["artifacts"],
            "artifact_roles": {
                "remote_bcqe/B0_model.json": "b0-model-parameters",
                "remote_bcqe/B1_model.json": "b1-model-parameters",
                "remote_bcqe/evaluation.json": "fcm-evaluation",
                "remote_bcqe/split_manifest.json": "execution-split-manifest",
                "remote_bcqe/image_summaries.jsonl": "per-image-summaries",
            },
            "auxiliary_artifacts": [],
            "limitations": [
                "B0/B1 are exploratory unsupervised feature partitions, not tissue labels.",
                "The remote executor fits TRAIN and performs fixed-center VALIDATION inference; TEST DICOM pixels are not accessed.",
                "This result is not clinically validated and cannot be promoted for clinical use.",
            ],
        }
        config = {
            "schema_version": "1.0",
            "random_seeds": random_seeds,
            "parameters": {"bcqe_fcm": fcm_config, "training_result_adapter": adapter},
        }
        split = source["split"]
        split_copy = bundle_dir / "split-manifest.json"
        _write_new_bytes(split_copy, source["split_path"].read_bytes())
        split_audit = {
            "schema_version": "1.0",
            "audit_id": "remote-mammo-mx-" + experiment_id,
            "dataset_manifest_sha256": source["manifest"]["manifest_sha256"],
            "split_manifest_sha256": source["split_sha256"],
            "split_unit": "PATIENT",
            "split_strategy": split["split_strategy"],
            "patient_count": source["patient_count"],
            "patient_counts_by_split": source["split_counts"],
            "patient_group_count": len(split["groups"]),
            "patient_overlap_count": 0,
            "source_patient_coverage": "EXACT",
            "sealed_test_access": "NOT_ACCESSED",
            "audit_status": "PASS",
            "dicom_pixels_read": False,
        }
        split_audit_path = bundle_dir / "split-audit.json"
        _write_new_json(split_audit_path, split_audit)
        endpoint_contract = {
            "schema_version": "1.0",
            "protocol_sha256": compute_protocol_sha256(protocol),
            "primary_endpoint_id": endpoint_id,
            "endpoint_ids": [endpoint_id],
            "reference_standard_id": "NONE_UNSUPERVISED_EXPLORATORY",
            "reference_standard_statement": protocol["reference_standard"],
            "endpoints": [{"endpoint_id": endpoint_id, "role": "PRIMARY", "protocol_statement": endpoint_statement}],
        }
        _write_new_json(bundle_dir / "endpoint-contract.json", endpoint_contract)
        preprocessing = {
            "schema_version": "1.0",
            "steps": [
                {"step_id": "dicom-modality-transform", "operation": "APPLY_MODALITY_LUT_AND_RESCALE", "parameters": {"VOI_LUT": "NOT_APPLIED"}},
                {"step_id": "robust-image-normalization", "operation": "PER_IMAGE_PERCENTILE_NORMALIZATION", "parameters": {"lower_percentile": 0.5, "upper_percentile": 99.5, "monochrome1_polarity_normalized": True}},
                {"step_id": "b1-local-features", "operation": "LOCAL_MEAN_STD", "parameters": {"window_pixels": 31, "physical_scale_harmonized": False}},
            ],
        }
        _write_new_json(bundle_dir / "preprocessing.json", preprocessing)
        _write_new_json(bundle_dir / "configuration.json", config)
        sap = {
            "schema_version": "1.0",
            "protocol_sha256": compute_protocol_sha256(protocol),
            "primary_endpoint_id": endpoint_id,
            "endpoint_ids": [endpoint_id],
            "analysis_unit": "PATIENT",
            "sampling_unit": "IMAGE_PIXEL_WITH_PATIENT_GROUPED_SPLITS",
            "uncertainty": "DESCRIPTIVE_SEED_STABILITY_ONLY",
            "missingness_policy": "NOT_ESTIMABLE_ENDPOINTS_MUST_NOT_BE_IMPUTED",
            "test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
            "analysis_plan": protocol["statistical_analysis_plan"],
        }
        _write_new_json(bundle_dir / "statistical-analysis-plan.json", sap)

        code = _git_snapshot(root)
        manifest_payload = {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "pathway_id": str(protocol["pathway_id"]),
            "protocol_id": str(protocol["protocol_id"]),
            "protocol_status": str(protocol["status"]),
            "protocol_sha256": compute_protocol_sha256(protocol),
            "dataset_id": DATASET_ID,
            "dataset_version": EXPECTED_VERSION,
            "dataset_manifest_sha256": source["manifest"]["manifest_sha256"],
            "split_manifest_sha256": source["split_sha256"],
            "split_audit_sha256": sha256_file(split_audit_path),
            "split_unit": "PATIENT",
            "split_strategy": str(protocol["split_strategy"]),
            "preprocessing_sha256": sha256_file(bundle_dir / "preprocessing.json"),
            "config_sha256": sha256_file(bundle_dir / "configuration.json"),
            "code_commit_sha": code["code_commit_sha"],
            "code_tree_sha": code["code_tree_sha"],
            "environment": {"python_version": sys.version.split()[0], "platform": platform.platform(), "oncoprecision_version": __version__},
            "random_seeds": random_seeds,
            "endpoint_ids": [endpoint_id],
            "primary_endpoint_id": endpoint_id,
            "reference_standard_id": "NONE_UNSUPERVISED_EXPLORATORY",
            "statistical_analysis_plan_sha256": sha256_file(bundle_dir / "statistical-analysis-plan.json"),
            "data_scope": "RESEARCH_COHORT",
            "created_utc": datetime.now(timezone.utc).isoformat(),
        }
        manifest = ExperimentManifest.from_dict(manifest_payload)
        manifest_path = target / "experiment-manifest.json"
        _write_new_json(manifest_path, manifest_payload)
        bundle_value = {
            "schema_version": "1.0",
            "experiment_id": experiment_id,
            "manifest_sha256": manifest.sha256,
            "protocol_snapshot_path": _repo_rel(root, frozen["protocol_path"]),
            "freeze_record_path": _repo_rel(root, frozen["freeze_path"]),
            "pathway_path": _repo_rel(root, frozen["pathway"]),
            "evidence_registry_path": _repo_rel(root, frozen["evidence"]),
            "source_audit_registry_path": _repo_rel(root, frozen["source_audit"]),
            "validation_matrix_path": _repo_rel(root, frozen["matrix"]),
            "endpoint_contract_path": _repo_rel(root, bundle_dir / "endpoint-contract.json"),
            "split_manifest_path": _repo_rel(root, split_copy),
            "split_audit_path": _repo_rel(root, split_audit_path),
            "preprocessing_path": _repo_rel(root, bundle_dir / "preprocessing.json"),
            "config_path": _repo_rel(root, bundle_dir / "configuration.json"),
            "statistical_analysis_plan_path": _repo_rel(root, bundle_dir / "statistical-analysis-plan.json"),
        }
        bundle_path = target / "experiment.bundle.json"
        _write_new_json(bundle_path, bundle_value)
        validation = validate_remote_fcm_experiment(
            manifest_path=manifest_path, bundle_path=bundle_path,
            dataset_record_path=source["record_path"], audit_output_dir=source["audit_dir"],
            split_manifest_path=source["split_path"], repository_root=root,
        )
        return {
            "schema_version": "1.0",
            "status": "PREPARED",
            "experiment_id": experiment_id,
            "manifest_path": str(manifest_path),
            "bundle_path": str(bundle_path),
            "bundle_directory": str(bundle_dir),
            "split_manifest_path": str(source["split_path"]),
            "split_manifest_sha256": source["split_sha256"],
            "dataset_manifest_sha256": source["manifest"]["manifest_sha256"],
            "patient_count": source["patient_count"],
            "patient_counts_by_split": source["split_counts"],
            "validation": validation,
            "dicom_pixels_opened": False,
            "test_pixels_accessed": False,
            "whole_archive_downloaded": False,
            "clinical_validation": False,
        }
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def validate_remote_fcm_experiment(
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    dataset_record_path: str | Path,
    audit_output_dir: str | Path,
    split_manifest_path: str | Path,
    repository_root: str | Path = ".",
) -> dict[str, Any]:
    """Return the registry-compatible remote bundle validation receipt."""
    root = _root(repository_root)
    manifest_file = _repo_file(root, manifest_path, "REMOTE_BUNDLE_MANIFEST")
    bundle_file = _repo_file(root, bundle_path, "REMOTE_BUNDLE")
    manifest = ExperimentManifest.from_file(manifest_file)
    bundle = _read(bundle_file, "REMOTE_BUNDLE_INVALID")
    if set(bundle) != BUNDLE_FIELDS or bundle.get("schema_version") != "1.0" or bundle.get("experiment_id") != manifest.experiment_id or bundle.get("manifest_sha256") != manifest.sha256:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_MANIFEST_BINDING_MISMATCH")
    source = _source_inputs(root, dataset_record_path, audit_output_dir, split_manifest_path)
    frozen = _frozen_protocol(root, bundle["protocol_snapshot_path"])
    protocol = frozen["protocol"]
    code = _git_snapshot(root)
    if (
        manifest.payload["protocol_id"] != protocol["protocol_id"]
        or manifest.payload["protocol_status"] != protocol["status"]
        or manifest.payload["protocol_sha256"] != compute_protocol_sha256(protocol)
        or manifest.payload["dataset_id"] != DATASET_ID
        or manifest.payload["dataset_version"] != EXPECTED_VERSION
        or manifest.payload["dataset_manifest_sha256"] != source["manifest"]["manifest_sha256"]
        or manifest.payload["split_manifest_sha256"] != source["split_sha256"]
        or manifest.payload["split_unit"] != "PATIENT"
        or manifest.payload["split_strategy"] != protocol["split_strategy"]
        or manifest.payload["data_scope"] != "RESEARCH_COHORT"
        or manifest.payload["code_commit_sha"] != code["code_commit_sha"]
        or manifest.payload["code_tree_sha"] != code["code_tree_sha"]
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_EXPERIMENT_MANIFEST_BINDING_MISMATCH")
    components = {key: resolve_bundle_component_path(bundle_file, root, key) for key in BUNDLE_FIELDS if key.endswith("_path")}
    for key, expected in (
        ("protocol_snapshot_path", frozen["protocol_path"]), ("freeze_record_path", frozen["freeze_path"]),
        ("pathway_path", frozen["pathway"]), ("evidence_registry_path", frozen["evidence"]),
        ("source_audit_registry_path", frozen["source_audit"]), ("validation_matrix_path", frozen["matrix"]),
    ):
        if components[key] != expected:
            raise RemoteExperimentBundleError("REMOTE_BUNDLE_COMPONENT_SOURCE_MISMATCH:" + key)
    if (
        sha256_file(components["split_manifest_path"]) != source["split_sha256"]
        or _read(components["split_manifest_path"], "REMOTE_BUNDLE_SPLIT_COPY_INVALID") != source["split"]
        or sha256_file(components["preprocessing_path"]) != manifest.payload["preprocessing_sha256"]
        or sha256_file(components["statistical_analysis_plan_path"]) != manifest.payload["statistical_analysis_plan_sha256"]
        or sha256_file(components["split_audit_path"]) != manifest.payload["split_audit_sha256"]
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_COMPONENT_HASH_OR_COPY_MISMATCH")
    try:
        config, adapter = _load_adapter_configuration(
            bundle_path=bundle_file.relative_to(root), repository_root=root, manifest=manifest
        )
    except (TrainingResultAdapterError, ValueError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_RESULT_ADAPTER_INVALID") from exc
    declared_fcm = config["parameters"]["bcqe_fcm"]
    try:
        canonical_fcm = build_bcqe_fcm_configuration(
            seed=declared_fcm["seed"], samples_per_patient=declared_fcm["samples_per_patient"],
            max_iterations=declared_fcm["max_iterations"], stability_repeats=declared_fcm["stability_repeats"],
            inference_batch_pixels=declared_fcm["inference_batch_pixels"],
            uncertain_threshold=declared_fcm["uncertain_membership_threshold"],
            map_images_per_split=declared_fcm["map_images_per_split"], map_side=declared_fcm["map_side"],
            minimum_patients=declared_fcm["minimum_patients"], frozen_split=True,
            image_batch_size=declared_fcm["image_batch_size"],
            cache_retention_policy=declared_fcm["cache_retention_policy"],
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_FCM_CONFIGURATION_INVALID") from exc
    if declared_fcm != canonical_fcm or manifest.payload["random_seeds"].get("b1") != declared_fcm["seed"] + 1000:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_FCM_CONFIGURATION_NOT_CANONICAL")
    endpoint_contract = _read(components["endpoint_contract_path"], "REMOTE_BUNDLE_ENDPOINT_CONTRACT_INVALID")
    if (
        endpoint_contract.get("protocol_sha256") != manifest.payload["protocol_sha256"]
        or endpoint_contract.get("endpoint_ids") != manifest.payload["endpoint_ids"]
        or endpoint_contract.get("primary_endpoint_id") != manifest.payload["primary_endpoint_id"]
        or not isinstance(endpoint_contract.get("endpoints"), list)
        or len(endpoint_contract["endpoints"]) != 1
        or endpoint_contract["endpoints"][0].get("protocol_statement") != protocol["primary_endpoint"]
    ):
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_ENDPOINT_CONTRACT_MISMATCH")
    roles = [
        ("experiment-bundle", bundle_file), ("experiment-manifest", manifest_file),
        ("protocol-snapshot", frozen["protocol_path"]), ("protocol-freeze-record", frozen["freeze_path"]),
        ("pathway", frozen["pathway"]), ("evidence-registry", frozen["evidence"]),
        ("source-audit-registry", frozen["source_audit"]), ("validation-matrix", frozen["matrix"]),
        ("endpoint-contract", components["endpoint_contract_path"]), ("split-manifest", components["split_manifest_path"]),
        ("split-audit", components["split_audit_path"]), ("preprocessing", components["preprocessing_path"]),
        ("configuration", components["config_path"]), ("statistical-analysis-plan", components["statistical_analysis_plan_path"]),
        ("dataset-manifest", source["audit_files"]["dataset_manifest"]), ("intake-report", source["audit_files"]["audit_report"]),
        ("run-integrity-manifest", source["audit_files"]["audit_receipt"]),
    ]
    artifact_records = [{
        "artifact_id": role, "artifact_sha256": sha256_file(file_path),
        "media_type": "application/json", "byte_size": file_path.stat().st_size, "role": role,
    } for role, file_path in roles]
    if {item["role"] for item in artifact_records} != _REQUIRED_BUNDLE_ARTIFACT_ROLES:
        raise RemoteExperimentBundleError("REMOTE_BUNDLE_ARTIFACT_INVENTORY_INCOMPLETE")
    payload = {
        "status": "PASS", "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256, "bundle_sha256": sha256_file(bundle_file),
        "dataset_manifest_sha256": source["manifest"]["manifest_sha256"],
        "intake_report_sha256": sha256_file(source["audit_files"]["audit_report"]),
        "run_integrity_manifest_sha256": sha256_file(source["audit_files"]["audit_receipt"]),
        "split_manifest_sha256": source["split_sha256"],
        "split_audit_sha256": sha256_file(components["split_audit_path"]),
        "artifact_records": artifact_records,
        "remote_source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "whole_archive_downloaded": False, "test_pixels_accessed": False,
        "clinical_use_authorized": False,
        "limitations": [
            "External license, ethics, privacy and institutional approval documents are not authenticated by this software.",
            "D1-D4 and BI-RADS fields are not FCM fitting targets or tissue reference standards.",
            "B0/B1 are exploratory unsupervised partitions, not tissue identity or clinical performance.",
            "The TEST split is represented by group hashes only; no TEST DICOM pixel was opened during bundle preparation.",
        ],
    }
    return {**payload, "validation_report_sha256": _digest(payload)}
