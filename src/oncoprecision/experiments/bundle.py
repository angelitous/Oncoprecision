"""Evidence-bound experiment bundle validation for the Research Operating System.

This module is a pre-registration gate. It never creates patient partitions, trains a
model, or infers missing references. It validates caller-supplied frozen inputs against
the verified intake run and the current source tree before the registry accepts them.
"""
from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
from typing import Any, Mapping

from oncoprecision import __version__
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistryError,
    canonical_sha256,
)
from oncoprecision.intake.verification import (
    VerificationIssue,
    safe_resolve_run_artifact,
    verify_run,
)
from oncoprecision.research_os import (
    ResearchOSValidationError,
    _canonical_record_hash,
    compute_protocol_sha256,
    validate_research_workspace,
)
from oncoprecision.research_sources import validate_source_audit_registry


BUNDLE_SCHEMA_VERSION = "1.0"
SPLIT_SCHEMA_VERSION = "1.0"
SPLIT_AUDIT_SCHEMA_VERSION = "1.0"
ENDPOINT_CONTRACT_SCHEMA_VERSION = "1.0"
PREPROCESSING_SCHEMA_VERSION = "1.0"
CONFIG_SCHEMA_VERSION = "1.0"
STATISTICAL_PLAN_SCHEMA_VERSION = "1.0"
BUNDLE_FIELDS = {
    "schema_version",
    "experiment_id",
    "manifest_sha256",
    "protocol_snapshot_path",
    "freeze_record_path",
    "pathway_path",
    "evidence_registry_path",
    "source_audit_registry_path",
    "validation_matrix_path",
    "endpoint_contract_path",
    "split_manifest_path",
    "split_audit_path",
    "preprocessing_path",
    "config_path",
    "statistical_analysis_plan_path",
}
SPLIT_FIELDS = {
    "schema_version",
    "split_id",
    "dataset_manifest_sha256",
    "data_scope",
    "split_unit",
    "split_strategy",
    "sealed_test_policy",
    "groups",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ABSOLUTE_WINDOWS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")
_FORBIDDEN_METADATA_KEYS = {
    "patientid",
    "patientinternalid",
    "patientname",
    "studyinstanceuid",
    "studyinternalid",
    "seriesinstanceuid",
    "seriesinternalid",
    "sopinstanceuid",
    "instanceinternalid",
    "originaluid",
    "originalinstanceuid",
    "originalstudyuid",
    "originalseriesuid",
    "dicomuid",
    "accessionnumber",
    "medicalrecordnumber",
    "mrn",
    "hmac",
    "hmackey",
    "secret",
    "password",
    "apikey",
    "absolutepath",
    "localpath",
    "datapath",
    "sourcepath",
    "imagepath",
    "datasetpath",
    "dicompath",
    "inputdir",
    "sourcedir",
    "filepath",
    "filename",
    "directory",
    "folder",
}
_REQUIRED_ARTIFACT_ROLES = {
    "experiment-bundle",
    "experiment-manifest",
    "protocol-snapshot",
    "protocol-freeze-record",
    "pathway",
    "evidence-registry",
    "source-audit-registry",
    "validation-matrix",
    "endpoint-contract",
    "split-manifest",
    "split-audit",
    "preprocessing",
    "configuration",
    "statistical-analysis-plan",
    "dataset-manifest",
    "intake-report",
    "run-integrity-manifest",
}


class ExperimentBundleError(ValueError):
    """Raised for a bundle that cannot prove the declared experiment context."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ExperimentBundleError("BUNDLE_ARTIFACT_UNREADABLE") from exc
    return digest.hexdigest()


def _strict_json(path: Path, reason_code: str = "BUNDLE_JSON_INVALID") -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ExperimentBundleError(reason_code)
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ExperimentBundleError(reason_code)
            ),
        )
    except ExperimentBundleError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ExperimentBundleError(reason_code) from exc
    if not isinstance(value, dict):
        raise ExperimentBundleError(reason_code)
    return value


def _safe_repo_file(root: Path, relative_path: object) -> Path:
    if (
        not isinstance(relative_path, str)
        or not relative_path
        or "\x00" in relative_path
        or "\\" in relative_path
        or ":" in relative_path
    ):
        raise ExperimentBundleError("BUNDLE_PATH_INVALID")
    relative = Path(relative_path)
    windows = PureWindowsPath(relative_path)
    if (
        relative.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or ".." in relative.parts
        or relative == Path(".")
    ):
        raise ExperimentBundleError("BUNDLE_PATH_INVALID")
    try:
        root_resolved = root.resolve(strict=True)
        current = root_resolved
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ExperimentBundleError("BUNDLE_PATH_INVALID")
        candidate = (root_resolved / relative).resolve(strict=True)
        candidate.relative_to(root_resolved)
    except ExperimentBundleError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise ExperimentBundleError("BUNDLE_PATH_INVALID") from exc
    if not candidate.is_file():
        raise ExperimentBundleError("BUNDLE_PATH_INVALID")
    return candidate


def _safe_metadata(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return False
            normalized = re.sub(r"[^a-z0-9]", "", key.lower())
            if normalized in _FORBIDDEN_METADATA_KEYS:
                return False
            if not _safe_metadata(item):
                return False
        return True
    if isinstance(value, list):
        return all(_safe_metadata(item) for item in value)
    if isinstance(value, str):
        stripped = value.strip()
        if (
            _ABSOLUTE_WINDOWS_RE.match(stripped)
            or stripped.startswith(("/", "~/", "file://"))
        ):
            return False
    return True


def _git_snapshot(repository_root: Path) -> dict[str, str]:
    try:
        commit = subprocess.run(
            ["git", "-C", str(repository_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "-C", str(repository_root), "rev-parse", "HEAD^{tree}"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExperimentBundleError("REPOSITORY_SNAPSHOT_UNAVAILABLE") from exc
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ExperimentBundleError("REPOSITORY_SNAPSHOT_UNAVAILABLE")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", tree):
        raise ExperimentBundleError("REPOSITORY_SNAPSHOT_UNAVAILABLE")
    return {"code_commit_sha": commit, "code_tree_sha": tree}


def _runtime_environment() -> dict[str, str]:
    return {
        "python_version": platform.python_version(),
        "platform": f"{sys.platform}-{platform.machine().lower()}",
        "oncoprecision_version": __version__,
    }


def _load_remote_verified_intake(
    intake_run_dir: str | Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Verify remote AIME/audit receipts without fabricating a local DICOM tree."""
    root = Path(intake_run_dir).expanduser().resolve(strict=True)
    required_names = (
        "bcqe_density_dataset_manifest.json",
        "bcqe_density_audit_report.json",
        "mammo_mx_remote_audit_receipt.json",
        "mammo_mx_acquisition_manifest.json",
    )
    try:
        paths = {
            name: safe_resolve_run_artifact(root, name)
            for name in required_names
        }
        dataset = _strict_json(paths["bcqe_density_dataset_manifest.json"], "REMOTE_DATASET_MANIFEST_INVALID")
        audit_report = _strict_json(paths["bcqe_density_audit_report.json"], "REMOTE_AUDIT_REPORT_INVALID")
        receipt = _strict_json(paths["mammo_mx_remote_audit_receipt.json"], "REMOTE_AUDIT_RECEIPT_INVALID")
        acquisition = _strict_json(paths["mammo_mx_acquisition_manifest.json"], "REMOTE_ACQUISITION_MANIFEST_INVALID")
    except (OSError, VerificationIssue, ExperimentBundleError) as exc:
        if isinstance(exc, ExperimentBundleError):
            raise
        raise ExperimentBundleError("REMOTE_AUDIT_EVIDENCE_INCOMPLETE") from exc

    manifest_payload = dict(dataset)
    observed_manifest_sha256 = manifest_payload.pop("manifest_sha256", None)
    if (
        not isinstance(observed_manifest_sha256, str)
        or not _SHA256_RE.fullmatch(observed_manifest_sha256)
        or canonical_sha256(manifest_payload) != observed_manifest_sha256
        or dataset.get("dataset_id") != "mammo-mx-17740027"
        or dataset.get("source_version") != "1.0.0"
        or dataset.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or dataset.get("full_cohort_archive_coverage") is not True
        or dataset.get("admission_status") != "ACCEPTED"
        or not isinstance(dataset.get("entries"), list)
        or not dataset["entries"]
    ):
        raise ExperimentBundleError("REMOTE_DATASET_MANIFEST_NOT_VERIFIED")

    report_sha256 = canonical_sha256(audit_report)
    if (
        audit_report.get("manifest_sha256") != observed_manifest_sha256
        or audit_report.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or audit_report.get("full_cohort_archive_coverage") is not True
        or audit_report.get("remote_fcm_eligible") is not True
        or audit_report.get("status") not in {"AUDITED", "CLASS_COVERAGE_INCOMPLETE"}
        or audit_report.get("admission_status") != "ACCEPTED"
        or receipt.get("status") != "COMPLETED"
        or receipt.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or receipt.get("manifest_sha256") != observed_manifest_sha256
        or receipt.get("remote_fcm_eligible") is not True
        or receipt.get("full_cohort_archive_coverage") is not True
        or receipt.get("audit_report_sha256") != report_sha256
        or receipt.get("acquisition_manifest_sha256") != dataset.get("acquisition_manifest_sha256")
        or receipt.get("metadata_csv_sha256") != dataset.get("metadata_sha256")
        or receipt.get("audit_implementation_manifest_sha256") != dataset.get("audit_implementation_manifest_sha256")
        or receipt.get("audit_execution_config_sha256") != dataset.get("audit_execution_config_sha256")
        or sha256_file(paths["mammo_mx_acquisition_manifest.json"]) != dataset.get("acquisition_manifest_sha256")
    ):
        raise ExperimentBundleError("REMOTE_AUDIT_REPORT_OR_RECEIPT_MISMATCH")

    entries = dataset["entries"]
    image_hashes: set[str] = set()
    patient_ids: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ExperimentBundleError("REMOTE_DATASET_ENTRY_INVALID")
        image_sha = entry.get("image_sha256")
        pixel_sha = entry.get("pixel_sha256")
        patient_id = entry.get("patient_internal_id")
        if (
            not isinstance(image_sha, str)
            or not _SHA256_RE.fullmatch(image_sha)
            or not isinstance(pixel_sha, str)
            or not _SHA256_RE.fullmatch(pixel_sha)
            or image_sha in image_hashes
            or not isinstance(patient_id, str)
            or not re.fullmatch(r"p_[0-9a-f]{32}", patient_id)
            or entry.get("patient_identity_source") != "IMAGE_ID_PATIENT_TOKEN_HMAC"
        ):
            raise ExperimentBundleError("REMOTE_DATASET_ENTRY_IDENTITY_OR_HASH_INVALID")
        image_hashes.add(image_sha)
        patient_ids.add(patient_id)

    intake_payload = {
        "schema_version": "1.0",
        "dataset_id": dataset["dataset_id"],
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "entries": [
            {
                "file_sha256": item["image_sha256"],
                "file_size_bytes": item["file_size_bytes"],
                "status": item["intake_status"],
                "reason_codes": item["intake_reason_codes"],
                "patient_internal_id": item["patient_internal_id"],
                "study_internal_id": item["study_internal_id"],
                "series_internal_id": item["series_internal_id"],
                "instance_internal_id": item["instance_internal_id"],
                "duplicate_count": 1,
            }
            for item in entries
        ],
    }
    if _canonical_record_hash(intake_payload) != dataset.get("intake_manifest_sha256"):
        raise ExperimentBundleError("REMOTE_AIME_INTAKE_MANIFEST_HASH_MISMATCH")

    manifest_file_sha256 = sha256_file(paths["bcqe_density_dataset_manifest.json"])
    receipt_file_sha256 = sha256_file(paths["mammo_mx_remote_audit_receipt.json"])
    intake_report = {
        "schema_version": "1.0",
        "status": audit_report["status"],
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "source_manifest_sha256": observed_manifest_sha256,
        "report_sha256": report_sha256,
        "verification_status": "VERIFIED_REMOTE_AUDIT",
        "source_verification": "MATCH",
        "failed_check_count": 0,
        "warning_count": 0,
    }
    integrity_manifest = {
        "schema_version": "1.0",
        "manifest_sha256": receipt_file_sha256,
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "remote_artifacts": {
            "dataset_manifest": "bcqe_density_dataset_manifest.json",
            "intake_report": "bcqe_density_audit_report.json",
            "run_integrity_manifest": "mammo_mx_remote_audit_receipt.json",
        },
    }
    validation = {
        "status": "PASS",
        "source_mode": "REMOTE_HTTP_RANGE_MEMBER",
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": True,
        "image_count": len(entries),
        "patient_count": len(patient_ids),
        "dataset_manifest_file_sha256": manifest_file_sha256,
        "audit_report_file_sha256": sha256_file(paths["bcqe_density_audit_report.json"]),
        "audit_receipt_file_sha256": receipt_file_sha256,
    }
    return dataset, intake_report, integrity_manifest, validation


def _load_verified_intake(
    intake_run_dir: str | Path,
    source_dir: str | Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    intake_root = Path(intake_run_dir).expanduser().resolve(strict=True)
    if (intake_root / "mammo_mx_remote_audit_receipt.json").is_file():
        return _load_remote_verified_intake(intake_root)
    report = verify_run(intake_run_dir, source_dir=source_dir)
    if (
        report.get("verification_status") != "VERIFIED"
        or report.get("source_verification") != "MATCH"
        or report.get("failed_check_count") != 0
        or report.get("warning_count") != 0
    ):
        raise ExperimentBundleError("INTAKE_RUN_NOT_VERIFIED")
    root = Path(intake_run_dir).resolve(strict=True)
    try:
        dataset = _strict_json(
            safe_resolve_run_artifact(root, "dataset_manifest.json")
        )
        intake_report = _strict_json(
            safe_resolve_run_artifact(root, "intake_report.json")
        )
        integrity_manifest = _strict_json(
            safe_resolve_run_artifact(root, "run_integrity_manifest.json")
        )
        validation = _strict_json(
            safe_resolve_run_artifact(root, "dataset_validation.json")
        )
    except (OSError, VerificationIssue, ExperimentBundleError) as exc:
        if isinstance(exc, ExperimentBundleError):
            raise
        raise ExperimentBundleError("INTAKE_RUN_NOT_VERIFIED") from exc
    return dataset, intake_report, integrity_manifest, validation


def _expected_groups(
    dataset_manifest: Mapping[str, Any],
    data_scope: str,
) -> set[str]:
    entries = dataset_manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ExperimentBundleError("DATASET_MANIFEST_INVALID")
    if data_scope == "PHANTOM_MEASUREMENTS":
        raise ExperimentBundleError("PHANTOM_ACQUISITION_BUNDLE_NOT_IMPLEMENTED")
    groups: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ExperimentBundleError("DATASET_MANIFEST_INVALID")
        if data_scope == "SYNTHETIC_SOFTWARE_FIXTURES":
            identity = entry.get("file_sha256")
        elif data_scope == "RESEARCH_COHORT":
            identity = entry.get("patient_internal_id")
            if not isinstance(identity, str) or not identity:
                raise ExperimentBundleError("PATIENT_GROUPING_UNAVAILABLE")
        else:
            raise ExperimentBundleError("DATA_SCOPE_UNSUPPORTED")
        if not isinstance(identity, str) or not identity:
            raise ExperimentBundleError("SPLIT_GROUP_IDENTITY_INVALID")
        groups.add(hashlib.sha256(identity.encode("utf-8")).hexdigest())
    return groups


def _validate_split(
    split_manifest: Mapping[str, Any],
    dataset_manifest: Mapping[str, Any],
    manifest: ExperimentManifest,
    protocol: Mapping[str, Any],
) -> dict[str, Any]:
    if set(split_manifest) != SPLIT_FIELDS:
        raise ExperimentBundleError("SPLIT_SCHEMA_INVALID")
    if split_manifest.get("schema_version") != SPLIT_SCHEMA_VERSION:
        raise ExperimentBundleError("SPLIT_SCHEMA_UNSUPPORTED")
    split_id = split_manifest.get("split_id")
    if not isinstance(split_id, str) or not _SLUG_RE.fullmatch(split_id):
        raise ExperimentBundleError("SPLIT_SCHEMA_INVALID")
    if (
        split_manifest.get("dataset_manifest_sha256") != dataset_manifest.get("manifest_sha256")
        or split_manifest.get("data_scope") != manifest.payload["data_scope"]
        or split_manifest.get("split_unit") != manifest.payload["split_unit"]
        or split_manifest.get("split_strategy") != manifest.payload["split_strategy"]
        or split_manifest.get("sealed_test_policy") != protocol.get("sealed_test_policy")
    ):
        raise ExperimentBundleError("SPLIT_CONTEXT_MISMATCH")
    groups = split_manifest.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ExperimentBundleError("SPLIT_SCHEMA_INVALID")
    observed: dict[str, str] = {}
    for item in groups:
        if not isinstance(item, dict) or set(item) != {"group_sha256", "partition"}:
            raise ExperimentBundleError("SPLIT_SCHEMA_INVALID")
        digest = item.get("group_sha256")
        partition = item.get("partition")
        if (
            not isinstance(digest, str)
            or not _SHA256_RE.fullmatch(digest)
            or digest in observed
        ):
            raise ExperimentBundleError("SPLIT_GROUP_DUPLICATED_OR_INVALID")
        if partition not in {"TRAIN", "VALIDATION", "TEST"}:
            raise ExperimentBundleError("SPLIT_PARTITION_INVALID")
        observed[digest] = partition
    expected = _expected_groups(dataset_manifest, manifest.payload["data_scope"])
    if set(observed) != expected:
        raise ExperimentBundleError("SPLIT_GROUP_COVERAGE_MISMATCH")

    from collections import Counter
    partition_counts = dict(sorted(Counter(observed.values()).items()))
    scope = manifest.payload["data_scope"]
    if scope == "SYNTHETIC_SOFTWARE_FIXTURES":
        if (
            manifest.payload["split_unit"] != "TEST_CASE"
            or manifest.payload["split_strategy"] != "NO_SPLIT_SOFTWARE_CONTRACT_TEST"
            or protocol.get("sealed_test_policy") != "NO_CLINICAL_TEST_SET"
            or set(observed.values()) != {"TEST"}
        ):
            raise ExperimentBundleError("SYNTHETIC_SPLIT_POLICY_MISMATCH")
        test_access_status = "NOT_APPLICABLE"
    else:
        if (
            manifest.payload["split_unit"] != "PATIENT"
            or manifest.payload["split_strategy"] != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
            or protocol.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
            or not all(partition_counts.get(partition, 0) > 0 for partition in ("TRAIN", "VALIDATION", "TEST"))
        ):
            raise ExperimentBundleError("PATIENT_SPLIT_POLICY_MISMATCH")
        test_access_status = "SEALED"

    return {
        "schema_version": SPLIT_AUDIT_SCHEMA_VERSION,
        "split_id": split_id,
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_manifest_sha256": None,
        "data_scope": scope,
        "split_unit": manifest.payload["split_unit"],
        "split_strategy": manifest.payload["split_strategy"],
        "group_count": len(observed),
        "source_group_count": len(expected),
        "partition_counts": partition_counts,
        "duplicate_group_count": len(groups) - len(observed),
        "leakage_count": 0,
        "test_access_status": test_access_status,
        "audit_status": "PASS",
    }


def build_split_audit(
    split_manifest_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
) -> dict[str, Any]:
    """Recompute group coverage and partition integrity from a verified intake run."""
    dataset, _, _, _ = _load_verified_intake(intake_run_dir, source_dir)
    split_path = Path(split_manifest_path)
    split = _strict_json(split_path, "SPLIT_JSON_INVALID")
    data_scope = split.get("data_scope")
    scope_unit = {
        "SYNTHETIC_SOFTWARE_FIXTURES": "TEST_CASE",
        "RESEARCH_COHORT": "PATIENT",
        "PHANTOM_MEASUREMENTS": "INDEPENDENT_ACQUISITION_BLOCK",
    }
    protocol_stub = {
        "sealed_test_policy": split.get("sealed_test_policy"),
    }
    manifest_stub = ExperimentManifest.from_dict({
        "schema_version": "1.0",
        "experiment_id": "split-audit-placeholder",
        "pathway_id": "split-audit",
        "protocol_id": "split-audit-protocol",
        "protocol_status": "FROZEN",
        "protocol_sha256": "a" * 64,
        "dataset_id": str(dataset.get("dataset_id", "unknown")),
        "dataset_version": "unresolved",
        "dataset_manifest_sha256": str(dataset.get("manifest_sha256", "")),
        "split_manifest_sha256": sha256_file(split_path),
        "split_audit_sha256": "b" * 64,
        "split_unit": str(split.get("split_unit", "")),
        "split_strategy": str(split.get("split_strategy", "")),
        "preprocessing_sha256": "c" * 64,
        "config_sha256": "d" * 64,
        "code_commit_sha": "1" * 40,
        "code_tree_sha": "2" * 40,
        "environment": {
            "python_version": "3.12.0",
            "platform": "test-platform",
            "oncoprecision_version": "0.1.0",
        },
        "random_seeds": {"test": 1},
        "endpoint_ids": ["split-audit"],
        "primary_endpoint_id": "split-audit",
        "reference_standard_id": "split-audit-reference",
        "statistical_analysis_plan_sha256": "e" * 64,
        "data_scope": str(data_scope),
        "created_utc": "2026-01-01T00:00:00+00:00",
    })
    if data_scope not in scope_unit or split.get("split_unit") != scope_unit[data_scope]:
        raise ExperimentBundleError("SPLIT_SCOPE_OR_UNIT_UNSUPPORTED")
    split_fields = dict(split)
    protocol_stub_value = {
        "sealed_test_policy": protocol_stub["sealed_test_policy"],
    }
    manifest_stub_value = manifest_stub
    # Use the same split validator as bundle registration; the stub is only for its
    # typed split fields and does not authorize experiment registration.
    audit = _validate_split(split_fields, dataset, manifest_stub_value, protocol_stub_value)
    audit["split_manifest_sha256"] = sha256_file(split_path)
    return audit


def _artifact_record(
    artifact_id: str,
    role: str,
    path: Path,
    media_type: str = "application/json",
) -> dict[str, Any]:
    return {
        "artifact_id": artifact_id,
        "artifact_sha256": sha256_file(path),
        "media_type": media_type,
        "byte_size": path.stat().st_size,
        "role": role,
    }


def _add_artifact(
    records: list[dict[str, Any]],
    artifact_id: str,
    role: str,
    path: Path,
) -> None:
    if not _SLUG_RE.fullmatch(artifact_id):
        raise ExperimentBundleError("BUNDLE_ARTIFACT_ID_INVALID")
    records.append(_artifact_record(artifact_id, role, path))


def resolve_bundle_component_path(
    bundle_path: str | Path,
    repository_root: str | Path,
    component_key: str,
) -> Path:
    """Resolve one allowlisted component path from a strict experiment bundle."""
    if component_key not in BUNDLE_FIELDS or not component_key.endswith("_path"):
        raise ExperimentBundleError("BUNDLE_COMPONENT_KEY_UNSUPPORTED")
    root = Path(repository_root).resolve(strict=True)
    bundle_input = Path(bundle_path)
    if bundle_input.is_absolute():
        try:
            relative_bundle = bundle_input.relative_to(root).as_posix()
        except ValueError as exc:
            raise ExperimentBundleError("BUNDLE_PATH_INVALID") from exc
    else:
        relative_bundle = bundle_input.as_posix()
    bundle_file = _safe_repo_file(root, relative_bundle)
    bundle = _strict_json(bundle_file, "BUNDLE_JSON_INVALID")
    if (
        set(bundle) != BUNDLE_FIELDS
        or bundle.get("schema_version") != BUNDLE_SCHEMA_VERSION
    ):
        raise ExperimentBundleError("BUNDLE_SCHEMA_UNSUPPORTED")
    return _safe_repo_file(root, bundle[component_key])


def _validate_bundle_inputs(
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
    repository_root: str | Path,
) -> dict[str, Any]:
    root = Path(repository_root).resolve(strict=True)
    manifest_file = _safe_repo_file(root, Path(manifest_path).relative_to(root).as_posix()
                                    if Path(manifest_path).is_absolute()
                                    else manifest_path)
    bundle_file = _safe_repo_file(root, Path(bundle_path).relative_to(root).as_posix()
                                  if Path(bundle_path).is_absolute()
                                  else bundle_path)
    manifest = ExperimentManifest.from_file(manifest_file)
    bundle = _strict_json(bundle_file, "BUNDLE_JSON_INVALID")
    if set(bundle) != BUNDLE_FIELDS or bundle.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise ExperimentBundleError("BUNDLE_SCHEMA_UNSUPPORTED")
    if (
        bundle.get("experiment_id") != manifest.experiment_id
        or bundle.get("manifest_sha256") != manifest.sha256
    ):
        raise ExperimentBundleError("BUNDLE_MANIFEST_MISMATCH")
    if not _safe_metadata(manifest.payload):
        raise ExperimentBundleError("SENSITIVE_OR_LOCAL_METADATA_FORBIDDEN")

    resolved = {
        key: _safe_repo_file(root, bundle[key])
        for key in BUNDLE_FIELDS
        if key.endswith("_path")
    }
    protocol = _strict_json(resolved["protocol_snapshot_path"], "PROTOCOL_SNAPSHOT_INVALID")
    freeze_record = _strict_json(resolved["freeze_record_path"], "PROTOCOL_FREEZE_RECORD_INVALID")
    pathway = _strict_json(resolved["pathway_path"], "PATHWAY_INVALID")
    evidence_registry = _strict_json(resolved["evidence_registry_path"], "EVIDENCE_REGISTRY_INVALID")
    source_audit_registry = _strict_json(
        resolved["source_audit_registry_path"], "SOURCE_AUDIT_REGISTRY_INVALID"
    )
    _strict_json(resolved["validation_matrix_path"], "VALIDATION_MATRIX_INVALID")
    endpoint_contract = _strict_json(
        resolved["endpoint_contract_path"], "ENDPOINT_CONTRACT_INVALID"
    )
    split_manifest = _strict_json(resolved["split_manifest_path"], "SPLIT_JSON_INVALID")
    split_audit = _strict_json(resolved["split_audit_path"], "SPLIT_AUDIT_INVALID")
    preprocessing = _strict_json(resolved["preprocessing_path"], "PREPROCESSING_INVALID")
    config = _strict_json(resolved["config_path"], "EXPERIMENT_CONFIG_INVALID")
    statistical_plan = _strict_json(
        resolved["statistical_analysis_plan_path"], "STATISTICAL_PLAN_INVALID"
    )
    if not all(_safe_metadata(item) for item in (
        endpoint_contract, split_manifest, split_audit,
        preprocessing, config, statistical_plan,
    )):
        raise ExperimentBundleError("SENSITIVE_OR_LOCAL_METADATA_FORBIDDEN")

    parameters = config.get("parameters")
    if isinstance(parameters, dict) and "training_result_adapter" in parameters:
        # Validate the task result mapping before the immutable bundle is
        # admitted or a training run starts. Keep this import local because
        # the adapter resolves bundle components using this module.
        from oncoprecision.experiments.training_result import (
            TrainingResultAdapterError,
            _load_adapter_configuration,
        )

        try:
            _, result_adapter = _load_adapter_configuration(
                bundle_path=bundle_file,
                repository_root=root,
                manifest=manifest,
            )
        except TrainingResultAdapterError as exc:
            raise ExperimentBundleError("TRAINING_RESULT_ADAPTER_NOT_VALID") from exc
        contract_endpoints = {
            item["endpoint_id"]: item
            for item in endpoint_contract.get("endpoints", [])
            if isinstance(item, dict) and isinstance(item.get("endpoint_id"), str)
        }
        if set(contract_endpoints) != set(manifest.payload["endpoint_ids"]):
            raise ExperimentBundleError("TRAINING_RESULT_ENDPOINT_CONTRACT_MISMATCH")
        for binding in result_adapter["endpoint_bindings"]:
            endpoint = contract_endpoints.get(binding["endpoint_id"])
            if (
                endpoint is None
                or endpoint.get("protocol_statement") != binding["protocol_statement"]
            ):
                raise ExperimentBundleError("TRAINING_RESULT_ENDPOINT_STATEMENT_MISMATCH")

    if pathway.get("status") == "BLOCKED":
        raise ExperimentBundleError("PATHWAY_BLOCKED")
    if pathway.get("status") != "READY_FOR_IMPLEMENTATION":
        raise ExperimentBundleError("PATHWAY_NOT_READY")
    if pathway.get("intended_use") != "RETROSPECTIVE_RESEARCH_ONLY":
        raise ExperimentBundleError("PATHWAY_INTENDED_USE_INVALID")
    if pathway.get("pathway_id") != manifest.payload["pathway_id"]:
        raise ExperimentBundleError("PATHWAY_EXPERIMENT_MISMATCH")
    if (
        protocol.get("pathway_id") != pathway.get("pathway_id")
        or protocol.get("protocol_id") != manifest.payload["protocol_id"]
        or protocol.get("status") not in {"FROZEN", "PREREGISTERED"}
        or protocol.get("status") != manifest.payload["protocol_status"]
        or protocol.get("data_scope") != manifest.payload["data_scope"]
        or protocol.get("protocol_sha256") != manifest.payload["protocol_sha256"]
        or compute_protocol_sha256(protocol) != manifest.payload["protocol_sha256"]
        or protocol.get("freeze_record_reference") != bundle["freeze_record_path"]
    ):
        raise ExperimentBundleError("FROZEN_PROTOCOL_MISMATCH")
    if (
        freeze_record.get("protocol_id") != protocol.get("protocol_id")
        or freeze_record.get("protocol_version") != protocol.get("version")
        or freeze_record.get("protocol_sha256") != protocol.get("protocol_sha256")
        or freeze_record.get("status") != protocol.get("status")
        or freeze_record.get("record_sha256") != _canonical_record_hash(freeze_record)
        or freeze_record.get("signature_status") != "UNSIGNED"
        or not isinstance(freeze_record.get("source_commit"), str)
        or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", freeze_record["source_commit"])
    ):
        raise ExperimentBundleError("PROTOCOL_FREEZE_RECEIPT_INVALID")
    if manifest.payload["data_scope"] == "PHANTOM_MEASUREMENTS":
        raise ExperimentBundleError("PHANTOM_ACQUISITION_BUNDLE_NOT_IMPLEMENTED")

    evidence_records = evidence_registry.get("evidence")
    if not isinstance(evidence_records, list):
        raise ExperimentBundleError("EVIDENCE_REGISTRY_INVALID")
    evidence_map = {
        item.get("evidence_id"): item
        for item in evidence_records
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
    }
    evidence_ids = set(evidence_map)
    source_errors = validate_source_audit_registry(
        source_audit_registry,
        evidence_ids,
        evidence_records=evidence_map,
    )
    if source_errors:
        raise ExperimentBundleError("SOURCE_AUDIT_NOT_VALID")
    workspace_report = validate_research_workspace(
        resolved["evidence_registry_path"],
        resolved["pathway_path"],
        resolved["protocol_snapshot_path"],
        repository_root=root,
        validation_matrix_path=resolved["validation_matrix_path"],
    )
    if workspace_report.get("status") != "PASS":
        raise ExperimentBundleError("RESEARCH_WORKSPACE_NOT_VALID")

    dataset_manifest, intake_report, integrity_manifest, _ = _load_verified_intake(
        intake_run_dir, source_dir
    )
    if (
        dataset_manifest.get("manifest_sha256") != manifest.payload["dataset_manifest_sha256"]
        or dataset_manifest.get("dataset_id") != manifest.payload["dataset_id"]
        or intake_report.get("source_manifest_sha256") != manifest.payload["dataset_manifest_sha256"]
    ):
        raise ExperimentBundleError("INTAKE_DATASET_BINDING_MISMATCH")

    protocol_split_unit = {
        "SYNTHETIC_SOFTWARE_FIXTURES": "TEST_CASE",
        "RESEARCH_COHORT": "PATIENT",
        "PHANTOM_MEASUREMENTS": "INDEPENDENT_ACQUISITION_BLOCK",
    }.get(protocol.get("data_scope"))
    if (
        manifest.payload["protocol_sha256"] != protocol["protocol_sha256"]
        or manifest.payload["split_unit"] != protocol_split_unit
        or manifest.payload["split_strategy"] != protocol["split_strategy"]
    ):
        raise ExperimentBundleError("MANIFEST_PROTOCOL_BINDING_MISMATCH")

    split_sha = sha256_file(resolved["split_manifest_path"])
    split_audit_sha = sha256_file(resolved["split_audit_path"])
    if (
        split_sha != manifest.payload["split_manifest_sha256"]
        or split_audit_sha != manifest.payload["split_audit_sha256"]
    ):
        raise ExperimentBundleError("SPLIT_ARTIFACT_HASH_MISMATCH")
    expected_audit = _validate_split(
        split_manifest, dataset_manifest, manifest, protocol
    )
    expected_audit["split_manifest_sha256"] = split_sha
    if split_audit != expected_audit:
        raise ExperimentBundleError("SPLIT_AUDIT_RECONCILIATION_FAILED")

    if (
        sha256_file(resolved["preprocessing_path"]) != manifest.payload["preprocessing_sha256"]
        or sha256_file(resolved["config_path"]) != manifest.payload["config_sha256"]
        or sha256_file(resolved["statistical_analysis_plan_path"])
        != manifest.payload["statistical_analysis_plan_sha256"]
    ):
        raise ExperimentBundleError("EXPERIMENT_CONFIGURATION_HASH_MISMATCH")

    if set(endpoint_contract) != {
        "schema_version", "protocol_sha256", "primary_endpoint_id", "endpoint_ids",
        "reference_standard_id", "reference_standard_statement", "endpoints",
    } or endpoint_contract.get("schema_version") != ENDPOINT_CONTRACT_SCHEMA_VERSION:
        raise ExperimentBundleError("ENDPOINT_CONTRACT_INVALID")
    if (
        endpoint_contract.get("protocol_sha256") != protocol["protocol_sha256"]
        or endpoint_contract.get("primary_endpoint_id") != manifest.payload["primary_endpoint_id"]
        or endpoint_contract.get("endpoint_ids") != manifest.payload["endpoint_ids"]
        or endpoint_contract.get("reference_standard_id") != manifest.payload["reference_standard_id"]
        or endpoint_contract.get("reference_standard_statement") != protocol.get("reference_standard")
    ):
        raise ExperimentBundleError("ENDPOINT_PROTOCOL_MISMATCH")
    endpoint_items = endpoint_contract.get("endpoints")
    if not isinstance(endpoint_items, list):
        raise ExperimentBundleError("ENDPOINT_CONTRACT_INVALID")
    endpoint_map: dict[str, dict[str, Any]] = {}
    for item in endpoint_items:
        if (
            not isinstance(item, dict)
            or set(item) != {"endpoint_id", "role", "protocol_statement"}
            or not isinstance(item.get("endpoint_id"), str)
            or not _SLUG_RE.fullmatch(item["endpoint_id"])
            or item.get("role") not in {"PRIMARY", "SECONDARY"}
            or not isinstance(item.get("protocol_statement"), str)
            or item["endpoint_id"] in endpoint_map
        ):
            raise ExperimentBundleError("ENDPOINT_CONTRACT_INVALID")
        endpoint_map[item["endpoint_id"]] = item
    if (
        set(endpoint_map) != set(manifest.payload["endpoint_ids"])
        or sum(item["role"] == "PRIMARY" for item in endpoint_map.values()) != 1
        or endpoint_map.get(manifest.payload["primary_endpoint_id"], {}).get("role") != "PRIMARY"
        or endpoint_map.get(manifest.payload["primary_endpoint_id"], {}).get("protocol_statement")
        != protocol.get("primary_endpoint")
        or any(
            item["role"] == "SECONDARY"
            and item["protocol_statement"] not in protocol.get("secondary_endpoints", [])
            for item in endpoint_map.values()
        )
    ):
        raise ExperimentBundleError("ENDPOINT_PROTOCOL_MISMATCH")

    if (
        preprocessing.get("schema_version") != PREPROCESSING_SCHEMA_VERSION
        or set(preprocessing) != {"schema_version", "steps"}
        or not isinstance(preprocessing.get("steps"), list)
        or not preprocessing["steps"]
    ):
        raise ExperimentBundleError("PREPROCESSING_INVALID")
    step_ids: set[str] = set()
    for item in preprocessing["steps"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"step_id", "operation", "parameters"}
            or not isinstance(item.get("step_id"), str)
            or not _SLUG_RE.fullmatch(item["step_id"])
            or item["step_id"] in step_ids
            or not isinstance(item.get("operation"), str)
            or not item["operation"].strip()
            or not isinstance(item.get("parameters"), dict)
        ):
            raise ExperimentBundleError("PREPROCESSING_INVALID")
        step_ids.add(item["step_id"])

    if (
        config.get("schema_version") != CONFIG_SCHEMA_VERSION
        or set(config) != {"schema_version", "random_seeds", "parameters"}
        or config.get("random_seeds") != manifest.payload["random_seeds"]
        or not isinstance(config.get("parameters"), dict)
    ):
        raise ExperimentBundleError("EXPERIMENT_CONFIG_INVALID")

    expected_analysis_unit = {
        "SYNTHETIC_SOFTWARE_FIXTURES": "TEST_CASE",
        "RESEARCH_COHORT": "PATIENT",
    }[manifest.payload["data_scope"]]
    if (
        statistical_plan.get("schema_version") != STATISTICAL_PLAN_SCHEMA_VERSION
        or set(statistical_plan) != {
            "schema_version", "protocol_sha256", "primary_endpoint_id",
            "endpoint_ids", "reference_standard_id", "statistical_analysis_plan",
            "analysis_unit", "uncertainty_method", "missingness_policy",
            "sealed_test_policy",
        }
        or statistical_plan.get("protocol_sha256") != protocol["protocol_sha256"]
        or statistical_plan.get("primary_endpoint_id") != manifest.payload["primary_endpoint_id"]
        or statistical_plan.get("endpoint_ids") != manifest.payload["endpoint_ids"]
        or statistical_plan.get("reference_standard_id") != manifest.payload["reference_standard_id"]
        or statistical_plan.get("statistical_analysis_plan") != protocol.get("statistical_analysis_plan")
        or statistical_plan.get("analysis_unit") != expected_analysis_unit
        or statistical_plan.get("sealed_test_policy") != protocol.get("sealed_test_policy")
        or not isinstance(statistical_plan.get("uncertainty_method"), str)
        or not statistical_plan["uncertainty_method"].strip()
        or not isinstance(statistical_plan.get("missingness_policy"), str)
        or not statistical_plan["missingness_policy"].strip()
    ):
        raise ExperimentBundleError("STATISTICAL_PLAN_PROTOCOL_MISMATCH")

    current_git = _git_snapshot(root)
    if (
        current_git["code_commit_sha"] != manifest.payload["code_commit_sha"]
        or current_git["code_tree_sha"] != manifest.payload["code_tree_sha"]
    ):
        raise ExperimentBundleError("CODE_SNAPSHOT_MISMATCH")
    if _runtime_environment() != manifest.payload["environment"]:
        raise ExperimentBundleError("RUNTIME_ENVIRONMENT_MISMATCH")

    records: list[dict[str, Any]] = []
    _add_artifact(records, "experiment-bundle", "experiment-bundle", bundle_file)
    _add_artifact(records, "experiment-manifest", "experiment-manifest", manifest_file)
    for artifact_id, role, key in (
        ("protocol-snapshot", "protocol-snapshot", "protocol_snapshot_path"),
        ("protocol-freeze-record", "protocol-freeze-record", "freeze_record_path"),
        ("pathway", "pathway", "pathway_path"),
        ("evidence-registry", "evidence-registry", "evidence_registry_path"),
        ("source-audit-registry", "source-audit-registry", "source_audit_registry_path"),
        ("validation-matrix", "validation-matrix", "validation_matrix_path"),
        ("endpoint-contract", "endpoint-contract", "endpoint_contract_path"),
        ("split-manifest", "split-manifest", "split_manifest_path"),
        ("split-audit", "split-audit", "split_audit_path"),
        ("preprocessing", "preprocessing", "preprocessing_path"),
        ("configuration", "configuration", "config_path"),
        ("statistical-analysis-plan", "statistical-analysis-plan", "statistical_analysis_plan_path"),
    ):
        _add_artifact(records, artifact_id, role, resolved[key])

    intake_root = Path(intake_run_dir).resolve(strict=True)
    if integrity_manifest.get("source_mode") == "REMOTE_HTTP_RANGE_MEMBER":
        remote_paths = integrity_manifest.get("remote_artifacts")
        if not isinstance(remote_paths, dict) or set(remote_paths) != {
            "dataset_manifest", "intake_report", "run_integrity_manifest"
        }:
            raise ExperimentBundleError("REMOTE_ARTIFACT_INVENTORY_INVALID")
        _add_artifact(
            records,
            "dataset-manifest",
            "dataset-manifest",
            safe_resolve_run_artifact(intake_root, remote_paths["dataset_manifest"]),
        )
        _add_artifact(
            records,
            "intake-report",
            "intake-report",
            safe_resolve_run_artifact(intake_root, remote_paths["intake_report"]),
        )
        _add_artifact(
            records,
            "run-integrity-manifest",
            "run-integrity-manifest",
            safe_resolve_run_artifact(intake_root, remote_paths["run_integrity_manifest"]),
        )
    else:
        _add_artifact(
            records,
            "dataset-manifest",
            "dataset-manifest",
            safe_resolve_run_artifact(intake_root, "dataset_manifest.json"),
        )
        _add_artifact(
            records,
            "intake-report",
            "intake-report",
            safe_resolve_run_artifact(intake_root, "intake_report.json"),
        )
        _add_artifact(
            records,
            "run-integrity-manifest",
            "run-integrity-manifest",
            safe_resolve_run_artifact(intake_root, "run_integrity_manifest.json"),
        )
    roles = {item["role"] for item in records}
    if roles != _REQUIRED_ARTIFACT_ROLES:
        raise ExperimentBundleError("BUNDLE_ARTIFACT_INVENTORY_INVALID")

    report_core = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "status": "PASS",
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "bundle_sha256": sha256_file(bundle_file),
        "protocol_sha256": protocol["protocol_sha256"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "intake_report_sha256": intake_report["report_sha256"],
        "run_integrity_manifest_sha256": integrity_manifest["manifest_sha256"],
        "split_manifest_sha256": split_sha,
        "split_audit_sha256": split_audit_sha,
        "source_verification": "MATCH",
        "intake_verification_status": "VERIFIED",
        "git_snapshot": current_git,
        "runtime_environment": _runtime_environment(),
        "artifact_count": len(records),
        "artifact_records": records,
        "limitations": [
            "Bundle verification proves consistency of the supplied local artifacts; it does not establish that external rights documents or source labels are authentic.",
            "dataset_version remains an operator-declared version because the current DICOM intake manifest stores dataset_id and content hashes but no independently audited source-release version.",
            "The freeze receipt and SQLite registry are unsigned local evidence, not WORM storage or trusted timestamps.",
            "RESEARCH_COHORT grouping checks that every pseudonymous patient in the intake manifest appears in exactly one partition; it does not validate external patient identity truth.",
            "PHANTOM_MEASUREMENTS bundles require a separate acquisition-block manifest and are not enabled by this DICOM-intake bundle contract.",
        ],
    }
    report_core["validation_report_sha256"] = canonical_sha256(report_core)
    return report_core


def validate_experiment_bundle(
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
    repository_root: str | Path = ".",
) -> dict[str, Any]:
    """Return a path-free validation report for an experiment's complete source bundle."""
    try:
        return _validate_bundle_inputs(
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run_dir,
            source_dir=source_dir,
            repository_root=repository_root,
        )
    except ExperimentBundleError as exc:
        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "status": "NOT_VALID",
            "reason_codes": [exc.reason_code],
            "limitations": [
                "No experiment is registered when bundle validation fails.",
                "A valid metadata hash alone does not establish external reference or scientific validity.",
            ],
        }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ResearchOSValidationError,
            ExperimentRegistryError, VerificationIssue) as exc:
        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "status": "NOT_VALID",
            "reason_codes": [f"BUNDLE_VALIDATION_ERROR_{type(exc).__name__.upper()}"],
            "limitations": [
                "No experiment is registered when bundle validation fails.",
                "Validation errors are sanitized; local paths and artifact contents are not included.",
            ],
        }


def make_bundle_event_payload(report: Mapping[str, Any]) -> dict[str, Any]:
    """Prepare the path-free, hash-linked event payload accepted by ExperimentRegistry."""
    if report.get("status") != "PASS":
        raise ExperimentBundleError("BUNDLE_NOT_VALID")
    return {
        "bundle_sha256": report["bundle_sha256"],
        "manifest_sha256": report["manifest_sha256"],
        "validation_report_sha256": report["validation_report_sha256"],
        "dataset_manifest_sha256": report["dataset_manifest_sha256"],
        "intake_report_sha256": report["intake_report_sha256"],
        "run_integrity_manifest_sha256": report["run_integrity_manifest_sha256"],
        "split_manifest_sha256": report["split_manifest_sha256"],
        "split_audit_sha256": report["split_audit_sha256"],
        "artifact_records": report["artifact_records"],
    }
