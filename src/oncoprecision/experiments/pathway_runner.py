"""Allowlisted deterministic pathway adapters for research-only execution.

The first adapter runs software-contract assertions against synthetic intake bundles.
It is not a mammography model, reader study, clinical performance benchmark or
physical metrology runner.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from oncoprecision.experiments.bundle import (
    build_split_audit,
    resolve_bundle_component_path,
    validate_experiment_bundle,
)
from oncoprecision.experiments.execution import (
    ExperimentResultError,
    build_execution_context,
    sha256_file,
)
from oncoprecision.experiments.registry import ExperimentManifest
from oncoprecision.experiments.input_snapshot import InputSnapshot, verify_input_snapshot
from oncoprecision.experiments.provenance import (
    ATTESTATION_FILENAME,
    ATTESTATION_ARTIFACT_ID,
    TRUST_STORE_FILENAME,
    TRUST_STORE_ARTIFACT_ID,
    ExecutionProvenanceSigner,
    create_execution_attestation,
)
from oncoprecision.intake.verification import verify_run


RUNNER_CONFIG_SCHEMA_VERSION = "1.0"
RUNNER_REPORT_SCHEMA_VERSION = "1.0"
SYNTHETIC_RUNNER_ID = "synthetic-contract-assertions-v1"
SYNTHETIC_RUNNER_VERSION = "1.0"
SUPPORTED_CHECKS = {
    "BUNDLE_MANIFEST_BINDING",
    "CONFIG_SEED_BINDING",
    "SPLIT_AUDIT_RECONCILIATION",
    "ENDPOINT_CONTRACT_BINDING",
    "INTAKE_RUN_VERIFIED",
}
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class PathwayExecutionError(ValueError):
    """Raised when a pathway runner cannot safely prepare or execute a run."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class PathwayRunnerPlan:
    """Resolved, hash-bound inputs for one allowlisted pathway runner."""

    manifest: ExperimentManifest
    manifest_path: Path
    bundle_path: Path
    intake_run_dir: Path
    source_dir: Path
    repository_root: Path
    config_path: Path
    config: dict[str, Any]
    runner_id: str
    runner_version: str
    assertions: tuple[dict[str, str], ...]
    bundle_report: dict[str, Any]
    input_snapshot_root: Path | None = None
    input_snapshot_sha256: str | None = None


def bind_pathway_plan_to_snapshot(
    plan: PathwayRunnerPlan,
    snapshot: InputSnapshot,
) -> PathwayRunnerPlan:
    """Rebind a validated plan to the captured workspace, never to live source paths."""
    verified = verify_input_snapshot(snapshot.root, expected_sha256=snapshot.sha256)
    try:
        manifest_relative = plan.manifest_path.relative_to(plan.repository_root)
        bundle_relative = plan.bundle_path.relative_to(plan.repository_root)
        repository_root = verified.repository_root
        manifest_path = repository_root / manifest_relative
        bundle_path = repository_root / bundle_relative
        manifest = ExperimentManifest.from_file(manifest_path)
        if manifest.sha256 != plan.manifest.sha256:
            raise PathwayExecutionError("SNAPSHOT_MANIFEST_BINDING_MISMATCH")
        config_path, config, runner_id, runner_version, assertions = (
            _load_runner_configuration(
                manifest=manifest,
                bundle_path=bundle_path,
                repository_root=repository_root,
            )
        )
        if sha256_file(bundle_path) != plan.bundle_report.get("bundle_sha256"):
            raise PathwayExecutionError("SNAPSHOT_BUNDLE_BINDING_MISMATCH")
    except PathwayExecutionError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise PathwayExecutionError("SNAPSHOT_PLAN_REBIND_FAILED") from exc
    return replace(
        plan,
        manifest=manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=verified.intake_run_dir,
        source_dir=verified.source_dir,
        repository_root=repository_root,
        config_path=config_path,
        config=config,
        runner_id=runner_id,
        runner_version=runner_version,
        assertions=assertions,
        input_snapshot_root=verified.root,
        input_snapshot_sha256=verified.sha256,
    )


def _strict_json(path: Path, reason_code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise PathwayExecutionError(reason_code)
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                PathwayExecutionError(reason_code)
            ),
        )
    except PathwayExecutionError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise PathwayExecutionError(reason_code) from exc
    if not isinstance(value, dict):
        raise PathwayExecutionError(reason_code)
    return value


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> bytes:
    try:
        encoded = (
            json.dumps(
                payload,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        temporary = path.with_name(f".{path.name}.tmp")
        if temporary.exists() or temporary.is_symlink():
            raise PathwayExecutionError("RUN_OUTPUT_TEMPORARY_ALREADY_EXISTS")
        temporary.write_bytes(encoded)
        temporary.replace(path)
        return encoded
    except PathwayExecutionError:
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise PathwayExecutionError("RUN_OUTPUT_WRITE_FAILED") from exc


def validate_new_run_root_path(
    run_root: str | Path,
    *,
    protected_roots: tuple[str | Path, ...] = (),
) -> Path:
    """Check a future run directory, including protected inputs and symlinked parents."""
    candidate = Path(os.path.abspath(Path(run_root).expanduser()))
    for protected in protected_roots:
        protected_root = Path(protected).resolve(strict=True)
        if candidate == protected_root or protected_root in candidate.parents:
            raise PathwayExecutionError("RUN_ROOT_OVERLAPS_PROTECTED_INPUT")
    if candidate.exists() or candidate.is_symlink():
        raise PathwayExecutionError("RUN_ROOT_ALREADY_EXISTS")
    existing = candidate.parent
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    current = Path(existing.anchor)
    for part in existing.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PathwayExecutionError("RUN_ROOT_PARENT_SYMLINK_FORBIDDEN")
    if existing.is_symlink():
        raise PathwayExecutionError("RUN_ROOT_PARENT_SYMLINK_FORBIDDEN")
    return candidate


def validate_cli_output_path(
    output_path: str | Path | None,
    run_root: str | Path,
) -> None:
    """Keep the CLI summary outside the verified run and refuse to overwrite files."""
    if output_path is None:
        return
    output = Path(os.path.abspath(Path(output_path).expanduser()))
    run = Path(os.path.abspath(Path(run_root).expanduser()))
    resolved_output = output.parent.resolve(strict=False) / output.name
    resolved_run = run.resolve(strict=False)
    if (
        output == run
        or run in output.parents
        or resolved_output == resolved_run
        or resolved_run in resolved_output.parents
    ):
        raise PathwayExecutionError("CLI_OUTPUT_PATH_INSIDE_RUN_ROOT")
    if output.exists() or output.is_symlink():
        raise PathwayExecutionError("CLI_OUTPUT_PATH_ALREADY_EXISTS")


def ensure_run_root_available(run_root: str | Path) -> Path:
    """Create a new private run directory without traversing symlinked parents."""
    candidate = validate_new_run_root_path(run_root)
    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.mkdir(mode=0o700)
        resolved = candidate.resolve(strict=True)
        if resolved != candidate:
            raise PathwayExecutionError("RUN_ROOT_RESOLUTION_MISMATCH")
    except PathwayExecutionError:
        raise
    except OSError as exc:
        raise PathwayExecutionError("RUN_ROOT_CREATE_FAILED") from exc
    return resolved


def _load_runner_configuration(
    *,
    manifest: ExperimentManifest,
    bundle_path: Path,
    repository_root: Path,
) -> tuple[Path, dict[str, Any], str, str, tuple[dict[str, str], ...]]:
    try:
        config_path = resolve_bundle_component_path(
            bundle_path, repository_root, "config_path"
        )
    except (OSError, ValueError, TypeError) as exc:
        raise PathwayExecutionError("RUNNER_CONFIG_PATH_INVALID") from exc
    if sha256_file(config_path) != manifest.payload["config_sha256"]:
        raise PathwayExecutionError("RUNNER_CONFIG_HASH_MISMATCH")
    config = _strict_json(config_path, "RUNNER_CONFIG_INVALID")
    if (
        set(config) != {"schema_version", "random_seeds", "parameters"}
        or config.get("schema_version") != "1.0"
        or config.get("random_seeds") != manifest.payload["random_seeds"]
        or not isinstance(config.get("parameters"), dict)
        or set(config["parameters"]) != {"mode", "runner"}
        or config["parameters"].get("mode") != "synthetic-contract-only"
    ):
        raise PathwayExecutionError("RUNNER_CONFIG_CONTRACT_INVALID")

    runner = config["parameters"]["runner"]
    if (
        not isinstance(runner, dict)
        or set(runner) != {"runner_id", "runner_version", "assertions"}
        or runner.get("runner_id") != SYNTHETIC_RUNNER_ID
        or runner.get("runner_version") != SYNTHETIC_RUNNER_VERSION
        or not isinstance(runner.get("assertions"), list)
        or not runner["assertions"]
        or len(runner["assertions"]) > 32
    ):
        raise PathwayExecutionError("RUNNER_NOT_ALLOWLISTED")

    endpoint_ids = manifest.payload["endpoint_ids"]
    assertion_ids: set[str] = set()
    checks: list[dict[str, str]] = []
    endpoint_coverage: set[str] = set()
    check_ids: set[str] = set()
    for item in runner["assertions"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"assertion_id", "endpoint_id", "check_id"}
            or not isinstance(item.get("assertion_id"), str)
            or not _SLUG_RE.fullmatch(item["assertion_id"])
            or item["assertion_id"] in assertion_ids
            or not isinstance(item.get("endpoint_id"), str)
            or item["endpoint_id"] not in endpoint_ids
            or not isinstance(item.get("check_id"), str)
            or item["check_id"] not in SUPPORTED_CHECKS
            or item["check_id"] in check_ids
        ):
            raise PathwayExecutionError("RUNNER_ASSERTION_CONTRACT_INVALID")
        assertion_ids.add(item["assertion_id"])
        endpoint_coverage.add(item["endpoint_id"])
        check_ids.add(item["check_id"])
        checks.append({
            "assertion_id": item["assertion_id"],
            "endpoint_id": item["endpoint_id"],
            "check_id": item["check_id"],
        })
    if endpoint_coverage != set(endpoint_ids):
        raise PathwayExecutionError("RUNNER_ENDPOINT_COVERAGE_INCOMPLETE")
    return (
        config_path,
        config,
        runner["runner_id"],
        runner["runner_version"],
        tuple(checks),
    )


def prepare_pathway_runner(
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
    repository_root: str | Path = ".",
) -> PathwayRunnerPlan:
    """Revalidate the bundle and resolve the frozen allowlisted runner contract."""
    try:
        root = Path(repository_root).resolve(strict=True)
        manifest_input = Path(manifest_path)
        bundle_input = Path(bundle_path)
        manifest_relative = (
            manifest_input.relative_to(root)
            if manifest_input.is_absolute()
            else manifest_input
        )
        bundle_relative = (
            bundle_input.relative_to(root)
            if bundle_input.is_absolute()
            else bundle_input
        )
        manifest_file = root / manifest_relative
        bundle_file = root / bundle_relative
        manifest = ExperimentManifest.from_file(manifest_file)
        manifest.validate()
        intake_root = Path(intake_run_dir).resolve(strict=True)
        source_root = Path(source_dir).resolve(strict=True)
        if not intake_root.is_dir() or not source_root.is_dir():
            raise PathwayExecutionError("RUNNER_INPUT_DIRECTORY_INVALID")
    except PathwayExecutionError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise PathwayExecutionError("RUNNER_INPUT_CONTEXT_INVALID") from exc

    if (
        manifest.payload["data_scope"] != "SYNTHETIC_SOFTWARE_FIXTURES"
        or manifest.payload["pathway_id"] != "dataset-intake-governance"
    ):
        raise PathwayExecutionError("SYNTHETIC_RUNNER_SCOPE_UNSUPPORTED")

    bundle_report = validate_experiment_bundle(
        manifest_path=manifest_file,
        bundle_path=bundle_file,
        intake_run_dir=intake_root,
        source_dir=source_root,
        repository_root=root,
    )
    try:
        manifest_file = manifest_file.resolve(strict=True)
        bundle_file = bundle_file.resolve(strict=True)
        manifest_file.relative_to(root)
        bundle_file.relative_to(root)
    except (OSError, ValueError) as exc:
        raise PathwayExecutionError("RUNNER_INPUT_PATH_INVALID") from exc
    if (
        bundle_report.get("status") != "PASS"
        or bundle_report.get("manifest_sha256") != manifest.sha256
    ):
        raise PathwayExecutionError("RUNNER_BUNDLE_NOT_VALID")

    (
        config_path,
        config,
        runner_id,
        runner_version,
        assertions,
    ) = _load_runner_configuration(
        manifest=manifest,
        bundle_path=bundle_file,
        repository_root=root,
    )
    if bundle_report.get("bundle_sha256") != sha256_file(bundle_file):
        raise PathwayExecutionError("RUNNER_BUNDLE_HASH_CHANGED")

    return PathwayRunnerPlan(
        manifest=manifest,
        manifest_path=manifest_file,
        bundle_path=bundle_file,
        intake_run_dir=intake_root,
        source_dir=source_root,
        repository_root=root,
        config_path=config_path,
        config=config,
        runner_id=runner_id,
        runner_version=runner_version,
        assertions=assertions,
        bundle_report=bundle_report,
    )


def _evaluate_check(plan: PathwayRunnerPlan, check_id: str) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    manifest = plan.manifest
    bundle = _strict_json(plan.bundle_path, "RUNNER_BUNDLE_INVALID")
    if check_id == "BUNDLE_MANIFEST_BINDING":
        observed = {
            "bundle_experiment_id": bundle.get("experiment_id"),
            "bundle_manifest_sha256": bundle.get("manifest_sha256"),
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": sha256_file(plan.bundle_path),
        }
        expected = {
            "experiment_id": manifest.experiment_id,
            "manifest_sha256": manifest.sha256,
            "bundle_sha256": plan.bundle_report["bundle_sha256"],
        }
        passed = (
            observed["bundle_experiment_id"] == expected["experiment_id"]
            and observed["bundle_manifest_sha256"] == expected["manifest_sha256"]
            and observed["bundle_sha256"] == expected["bundle_sha256"]
        )
        return passed, observed, expected

    if check_id == "CONFIG_SEED_BINDING":
        current_config_hash = sha256_file(plan.config_path)
        observed = {
            "config_sha256": current_config_hash,
            "config_seeds_match_manifest": (
                plan.config.get("random_seeds") == manifest.payload["random_seeds"]
            ),
        }
        expected = {
            "config_sha256": manifest.payload["config_sha256"],
            "config_seeds_match_manifest": True,
        }
        passed = (
            observed["config_sha256"] == expected["config_sha256"]
            and observed["config_seeds_match_manifest"] is True
        )
        return passed, observed, expected

    if check_id == "SPLIT_AUDIT_RECONCILIATION":
        split_path = resolve_bundle_component_path(
            plan.bundle_path, plan.repository_root, "split_manifest_path"
        )
        saved_audit_path = resolve_bundle_component_path(
            plan.bundle_path, plan.repository_root, "split_audit_path"
        )
        saved_audit = _strict_json(saved_audit_path, "RUNNER_SPLIT_AUDIT_INVALID")
        recomputed = build_split_audit(
            split_path,
            plan.intake_run_dir,
            plan.source_dir,
        )
        observed = {
            "saved_audit_sha256": sha256_file(saved_audit_path),
            "recomputed_audit_matches": saved_audit == recomputed,
            "audit_status": saved_audit.get("audit_status"),
            "group_count": saved_audit.get("group_count"),
            "source_group_count": saved_audit.get("source_group_count"),
            "duplicate_group_count": saved_audit.get("duplicate_group_count"),
            "leakage_count": saved_audit.get("leakage_count"),
        }
        expected = {
            "audit_sha256": manifest.payload["split_audit_sha256"],
            "recomputed_audit_matches": True,
            "audit_status": "PASS",
            "duplicate_group_count": 0,
            "leakage_count": 0,
        }
        passed = (
            observed["saved_audit_sha256"] == expected["audit_sha256"]
            and observed["recomputed_audit_matches"] is True
            and observed["audit_status"] == expected["audit_status"]
            and observed["group_count"] == observed["source_group_count"]
            and observed["duplicate_group_count"] == expected["duplicate_group_count"]
            and observed["leakage_count"] == expected["leakage_count"]
        )
        return passed, observed, expected

    if check_id == "ENDPOINT_CONTRACT_BINDING":
        endpoint_path = resolve_bundle_component_path(
            plan.bundle_path, plan.repository_root, "endpoint_contract_path"
        )
        endpoint_contract = _strict_json(endpoint_path, "RUNNER_ENDPOINT_CONTRACT_INVALID")
        observed = {
            "endpoint_ids": endpoint_contract.get("endpoint_ids"),
            "primary_endpoint_id": endpoint_contract.get("primary_endpoint_id"),
            "reference_standard_id": endpoint_contract.get("reference_standard_id"),
            "protocol_sha256": endpoint_contract.get("protocol_sha256"),
        }
        expected = {
            "endpoint_ids": manifest.payload["endpoint_ids"],
            "primary_endpoint_id": manifest.payload["primary_endpoint_id"],
            "reference_standard_id": manifest.payload["reference_standard_id"],
            "protocol_sha256": manifest.payload["protocol_sha256"],
        }
        passed = observed == expected
        return passed, observed, expected

    if check_id == "INTAKE_RUN_VERIFIED":
        intake_report = verify_run(
            plan.intake_run_dir,
            source_dir=plan.source_dir,
        )
        observed = {
            "verification_status": intake_report.get("verification_status"),
            "source_verification": intake_report.get("source_verification"),
            "failed_check_count": intake_report.get("failed_check_count"),
            "warning_count": intake_report.get("warning_count"),
        }
        expected = {
            "verification_status": "VERIFIED",
            "source_verification": "MATCH",
            "failed_check_count": 0,
            "warning_count": 0,
        }
        passed = observed == expected
        return passed, observed, expected

    raise PathwayExecutionError("RUNNER_CHECK_NOT_ALLOWLISTED")


def execute_pathway_runner(
    plan: PathwayRunnerPlan,
    *,
    start_receipt: dict[str, Any],
    run_root: str | Path,
    provenance_signer: ExecutionProvenanceSigner | None = None,
    start_event_sha256: str | None = None,
) -> dict[str, Any]:
    """Run the deterministic synthetic adapter and write a result-report 1.0 bundle."""
    snapshot_enabled = plan.input_snapshot_root is not None
    if snapshot_enabled:
        if plan.input_snapshot_sha256 is None:
            raise PathwayExecutionError("INPUT_SNAPSHOT_RECEIPT_MISSING")
        try:
            verified_snapshot = verify_input_snapshot(
                plan.input_snapshot_root,
                expected_sha256=plan.input_snapshot_sha256,
            )
            resolved_run_root = Path(run_root).resolve(strict=True)
            if verified_snapshot.root.parent != resolved_run_root:
                raise PathwayExecutionError("INPUT_SNAPSHOT_RUN_ROOT_MISMATCH")
            expected_run_root_items = {"input-snapshot"}
            if provenance_signer is not None:
                expected_run_root_items.add(TRUST_STORE_FILENAME)
            if not resolved_run_root.is_dir() or {
                item.name for item in resolved_run_root.iterdir()
            } != expected_run_root_items:
                raise PathwayExecutionError("RUN_ROOT_RESERVED_CONTENT_INVALID")
            if provenance_signer is not None:
                if start_event_sha256 is None or not re.fullmatch(
                    r"[0-9a-f]{64}", start_event_sha256
                ):
                    raise PathwayExecutionError("RUNNER_START_EVENT_HASH_INVALID")
            elif start_event_sha256 is not None:
                raise PathwayExecutionError("RUNNER_START_EVENT_HASH_INVALID")
        except PathwayExecutionError:
            raise
        except (OSError, ValueError) as exc:
            raise PathwayExecutionError("INPUT_SNAPSHOT_INVALID") from exc
    else:
        if provenance_signer is not None or start_event_sha256 is not None:
            raise PathwayExecutionError("RUNNER_PROVENANCE_REQUIRES_INPUT_SNAPSHOT")
        validate_new_run_root_path(
            run_root,
            protected_roots=(plan.intake_run_dir, plan.source_dir),
        )
    try:
        expected_start = build_execution_context(
            plan.manifest,
            bundle_sha256=plan.bundle_report["bundle_sha256"],
            run_id=start_receipt["run_id"],
            runner=plan.runner_id,
            host_class=start_receipt["host_class"],
            started_utc=start_receipt["started_utc"],
            input_snapshot_sha256=plan.input_snapshot_sha256,
            executor_id=(
                None if provenance_signer is None else provenance_signer.executor_id
            ),
            executor_key_id=(
                None if provenance_signer is None else provenance_signer.key_id
            ),
            trust_store_sha256=(
                None if provenance_signer is None else provenance_signer.trust_store_sha256
            ),
            provenance_nonce=start_receipt.get("provenance_nonce"),
        )
    except (KeyError, TypeError, ValueError, ExperimentResultError) as exc:
        raise PathwayExecutionError("RUNNER_START_RECEIPT_INVALID") from exc
    if expected_start != start_receipt:
        raise PathwayExecutionError("RUNNER_START_RECEIPT_MISMATCH")

    try:
        (
            current_config_path,
            current_config,
            current_runner_id,
            current_runner_version,
            current_assertions,
        ) = _load_runner_configuration(
            manifest=plan.manifest,
            bundle_path=plan.bundle_path,
            repository_root=plan.repository_root,
        )
    except PathwayExecutionError as exc:
        if exc.reason_code == "RUNNER_CONFIG_HASH_MISMATCH":
            raise PathwayExecutionError("RUNNER_CONFIG_CHANGED_AFTER_START") from exc
        raise
    if (
        current_config_path != plan.config_path
        or current_config != plan.config
        or current_runner_id != plan.runner_id
        or current_runner_version != plan.runner_version
        or current_assertions != plan.assertions
    ):
        raise PathwayExecutionError("RUNNER_PLAN_CHANGED_AFTER_PREPARATION")

    if sha256_file(plan.config_path) != plan.manifest.payload["config_sha256"]:
        raise PathwayExecutionError("RUNNER_CONFIG_CHANGED_AFTER_START")
    if snapshot_enabled:
        verify_input_snapshot(
            plan.input_snapshot_root,
            expected_sha256=plan.input_snapshot_sha256,
        )
        if (
            ExperimentManifest.from_file(plan.manifest_path).sha256 != plan.manifest.sha256
            or sha256_file(plan.bundle_path) != start_receipt["bundle_sha256"]
        ):
            raise PathwayExecutionError("RUNNER_SNAPSHOT_INPUT_HASH_MISMATCH")
        current_bundle = {
            "status": "PASS",
            "bundle_sha256": start_receipt["bundle_sha256"],
            "manifest_sha256": plan.manifest.sha256,
        }
    else:
        current_bundle = validate_experiment_bundle(
            manifest_path=plan.manifest_path,
            bundle_path=plan.bundle_path,
            intake_run_dir=plan.intake_run_dir,
            source_dir=plan.source_dir,
            repository_root=plan.repository_root,
        )
        if (
            current_bundle.get("status") != "PASS"
            or current_bundle.get("bundle_sha256") != start_receipt["bundle_sha256"]
            or current_bundle.get("manifest_sha256") != plan.manifest.sha256
        ):
            raise PathwayExecutionError("RUNNER_BUNDLE_CHANGED_AFTER_START")

    evaluated: list[dict[str, Any]] = []
    for assertion in plan.assertions:
        passed, observed, expected = _evaluate_check(plan, assertion["check_id"])
        evaluated.append({
            "assertion_id": assertion["assertion_id"],
            "endpoint_id": assertion["endpoint_id"],
            "check_id": assertion["check_id"],
            "status": "PASS" if passed else "FAIL",
            "observed": observed,
            "expected": expected,
            "reason_code": None if passed else "ASSERTION_FAILED",
        })

    endpoint_results: list[dict[str, Any]] = []
    for endpoint_id in plan.manifest.payload["endpoint_ids"]:
        subset = [
            item for item in evaluated if item["endpoint_id"] == endpoint_id
        ]
        if not subset:
            raise PathwayExecutionError("RUNNER_ENDPOINT_RESULT_MISSING")
        pass_count = sum(item["status"] == "PASS" for item in subset)
        endpoint_results.append({
            "endpoint_id": endpoint_id,
            "status": "ESTIMATED",
            "value": pass_count / len(subset),
            "unit": "fraction",
            "sample_size": len(subset),
            "method": "deterministic-synthetic-software-assertions-v1",
            "reference_standard_id": plan.manifest.payload["reference_standard_id"],
            "uncertainty": None,
            "limitations": [],
        })

    if snapshot_enabled:
        verify_input_snapshot(
            plan.input_snapshot_root,
            expected_sha256=plan.input_snapshot_sha256,
        )

    outcome = (
        "ALL_ASSERTIONS_PASS"
        if all(item["status"] == "PASS" for item in evaluated)
        else "ASSERTION_FAILURES"
    )
    summary = {
        "schema_version": RUNNER_REPORT_SCHEMA_VERSION,
        "runner_id": plan.runner_id,
        "runner_version": plan.runner_version,
        "manifest_sha256": plan.manifest.sha256,
        "bundle_sha256": current_bundle["bundle_sha256"],
        "config_sha256": plan.manifest.payload["config_sha256"],
        "random_seeds": plan.manifest.payload["random_seeds"],
        "randomness_used": False,
        "assertion_results": evaluated,
        "endpoint_results": endpoint_results,
        "outcome": outcome,
        "scope_limit": (
            "Synthetic software-contract verification only; not diagnostic, clinical or physical performance evidence."
        ),
    }
    if snapshot_enabled:
        summary["input_snapshot_sha256"] = plan.input_snapshot_sha256
        if provenance_signer is not None:
            summary["executor_id"] = provenance_signer.executor_id
            summary["executor_key_id"] = provenance_signer.key_id
            summary["trust_store_sha256"] = provenance_signer.trust_store_sha256

    resolved_run_root = (
        Path(run_root).resolve(strict=True)
        if snapshot_enabled
        else ensure_run_root_available(run_root)
    )
    summary_path = resolved_run_root / "runner-summary.json"
    summary_bytes = _write_json_atomic(summary_path, summary)
    finished_utc = datetime.now(timezone.utc).isoformat()
    report = {
        "schema_version": "1.0",
        "experiment_id": plan.manifest.experiment_id,
        "run_id": start_receipt["run_id"],
        "manifest_sha256": plan.manifest.sha256,
        "bundle_sha256": start_receipt["bundle_sha256"],
        "execution_context_sha256": start_receipt["execution_context_sha256"],
        "data_scope": plan.manifest.payload["data_scope"],
        "protocol_sha256": plan.manifest.payload["protocol_sha256"],
        "dataset_manifest_sha256": plan.manifest.payload["dataset_manifest_sha256"],
        "split_manifest_sha256": plan.manifest.payload["split_manifest_sha256"],
        "split_audit_sha256": plan.manifest.payload["split_audit_sha256"],
        "preprocessing_sha256": plan.manifest.payload["preprocessing_sha256"],
        "config_sha256": plan.manifest.payload["config_sha256"],
        "statistical_analysis_plan_sha256": plan.manifest.payload[
            "statistical_analysis_plan_sha256"
        ],
        "code_commit_sha": plan.manifest.payload["code_commit_sha"],
        "code_tree_sha": plan.manifest.payload["code_tree_sha"],
        "runtime": plan.manifest.payload["environment"],
        "random_seeds": plan.manifest.payload["random_seeds"],
        "started_utc": start_receipt["started_utc"],
        "finished_utc": finished_utc,
        "result_status": "COMPLETE_WITH_LIMITATIONS",
        "endpoint_results": endpoint_results,
        "artifacts": [
            {
                "artifact_id": "runner-summary",
                "role": "synthetic-runner-summary",
                "path": "runner-summary.json",
                "media_type": "application/json",
                "sha256": hashlib.sha256(summary_bytes).hexdigest(),
                "byte_size": len(summary_bytes),
            }
        ],
        "limitations": [
            "Results are deterministic software-contract assertion fractions, not diagnostic accuracy, clinical performance, reference-label validity or physical equipment measurements.",
            "Random seeds are recorded from the frozen manifest but are not consumed because this adapter uses no stochastic algorithm.",
        ],
    }
    if snapshot_enabled:
        snapshot_manifest = plan.input_snapshot_root / "manifest.json"
        report["input_snapshot_sha256"] = plan.input_snapshot_sha256
        if provenance_signer is not None:
            report["executor_id"] = provenance_signer.executor_id
            report["executor_key_id"] = provenance_signer.key_id
            report["trust_store_sha256"] = provenance_signer.trust_store_sha256
        report["artifacts"].append({
            "artifact_id": "input-snapshot-manifest",
            "role": "input-snapshot-manifest",
            "path": "input-snapshot/manifest.json",
            "media_type": "application/json",
            "sha256": sha256_file(snapshot_manifest),
            "byte_size": snapshot_manifest.stat().st_size,
        })
        verify_input_snapshot(
            plan.input_snapshot_root,
            expected_sha256=plan.input_snapshot_sha256,
        )
        if provenance_signer is not None:
            trust_store_snapshot = resolved_run_root / TRUST_STORE_FILENAME
            report["artifacts"].append({
                "artifact_id": TRUST_STORE_ARTIFACT_ID,
                "role": "execution-provenance-trust-store",
                "path": TRUST_STORE_FILENAME,
                "media_type": "application/json",
                "sha256": sha256_file(trust_store_snapshot),
                "byte_size": trust_store_snapshot.stat().st_size,
            })
            report["limitations"].append(
                "Executor identity is operator-declared and authenticated by an administrator-enrolled Ed25519 key; signature time is local wall-clock time, not a trusted timestamp or hardware attestation."
            )
            attestation = create_execution_attestation(
                signer=provenance_signer,
                manifest=plan.manifest,
                bundle_receipt={"bundle_sha256": start_receipt["bundle_sha256"]},
                start_receipt=start_receipt,
                start_event_sha256=start_event_sha256,
                runner_id=plan.runner_id,
                runner_version=plan.runner_version,
                report_payload=report,
                output_artifacts=report["artifacts"],
            )
            attestation_path = resolved_run_root / ATTESTATION_FILENAME
            attestation_bytes = _write_json_atomic(attestation_path, attestation)
            report["artifacts"].append({
                "artifact_id": ATTESTATION_ARTIFACT_ID,
                "role": "execution-provenance-attestation",
                "path": ATTESTATION_FILENAME,
                "media_type": "application/json",
                "sha256": hashlib.sha256(attestation_bytes).hexdigest(),
                "byte_size": len(attestation_bytes),
            })

    report_path = resolved_run_root / "result-report.json"
    _write_json_atomic(report_path, report)
    if snapshot_enabled:
        verify_input_snapshot(
            plan.input_snapshot_root,
            expected_sha256=plan.input_snapshot_sha256,
        )
    return {
        "status": "RUNNER_COMPLETED",
        "runner_id": plan.runner_id,
        "runner_version": plan.runner_version,
        "input_snapshot_sha256": plan.input_snapshot_sha256,
        "executor_id": (
            None if provenance_signer is None else provenance_signer.executor_id
        ),
        "executor_key_id": (
            None if provenance_signer is None else provenance_signer.key_id
        ),
        "trust_store_sha256": (
            None if provenance_signer is None else provenance_signer.trust_store_sha256
        ),
        "outcome": outcome,
        "assertion_count": len(evaluated),
        "assertion_pass_count": sum(item["status"] == "PASS" for item in evaluated),
        "endpoint_results": endpoint_results,
        "report_path": report_path,
        "run_root": resolved_run_root,
        "summary": summary,
        "limitations": report["limitations"],
    }
