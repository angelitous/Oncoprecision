"""Command-line entry point for research-only DICOM and dataset intake."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import numpy as np
from oncoprecision import __version__
from oncoprecision.contract_validation import (
    SUPPORTED_CONTRACT_TYPES,
    validate_contract_file,
)
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.artifacts import persist_pixel_representations
from oncoprecision.intake.contract_bridge import build_contract_bundle
from oncoprecision.intake.verification import (
    build_run_integrity_manifest,
    canonical_json_sha256,
    verify_run,
)
from oncoprecision.pipeline import analyze_dataset_directory, analyze_dicom_file
from oncoprecision.phantom.iec_uncertainty_design import (
    IECDQERepeatStudyDesignConfig,
    plan_iec_dqe_repeat_study,
)
from oncoprecision.phantom.iec_empirical_uncertainty import (
    IECEmpiricalUncertaintyState,
    analyze_iec_dqe_empirical_uncertainty,
    assess_iec_dqe_pilot_blocks,
)
from oncoprecision.phantom.iec_dqe_pilot_kit import (
    assemble_iec_dqe_pilot_capture,
    create_iec_dqe_pilot_kit,
    verify_iec_dqe_pilot_capture_provenance,
)
from oncoprecision.phantom.iec_empirical_uncertainty_io import (
    load_iec_dqe_repeat_manifest,
)
from oncoprecision.phantom.iec_gum_uncertainty import (
    IECDQEGUMState,
    analyze_iec_dqe_gum_budget,
)
from oncoprecision.phantom.iec_gum_uncertainty_io import (
    load_iec_dqe_gum_budget_manifest,
)
from oncoprecision.phantom.iec_dqe_type_b_inventory import (
    build_iec_dqe_gum_budget_manifest_from_inventory,
    verify_iec_dqe_gum_inventory_provenance,
)
from oncoprecision.research_os import (
    freeze_protocol,
    validate_research_catalog,
    validate_research_workspace,
)
from oncoprecision.research_sources import retrieve_source_metadata
from oncoprecision.experiments.bundle import (
    build_split_audit,
    validate_experiment_bundle,
)
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
)
from oncoprecision.experiments.training_result import record_training_result
from oncoprecision.experiments.replication_analysis import analyze_replication_campaign
from oncoprecision.experiments.replication import (
    ReplicationCampaign,
    ReplicationCampaignError,
)
from oncoprecision.experiments.pathway_runner import (
    PathwayExecutionError,
    execute_pathway_runner,
    prepare_pathway_runner,
    validate_cli_output_path,
    validate_new_run_root_path,
    ensure_run_root_available,
    bind_pathway_plan_to_snapshot,
)
from oncoprecision.experiments.input_snapshot import (
    capture_input_snapshot,
    assert_snapshot_matches_sources,
)
from oncoprecision.experiments.provenance import (
    TRUST_STORE_FILENAME,
    ExecutionProvenanceError,
    generate_executor_keypair,
    trust_executor_key,
    revoke_executor_key,
    load_execution_signer,
    snapshot_trust_store,
)
from oncoprecision.validation.matrix import (
    MVP_RELEASE_TIER_IDS,
    evaluate_master_validation_matrix,
)


def _validate_provenance_files_outside_snapshot(
    *,
    private_key_path: Path,
    trust_store_path: Path,
    protected_roots: tuple[Path, ...],
    run_root: Path,
) -> None:
    """Reject key/policy files from every tree captured into a run snapshot."""
    private_candidate = private_key_path.expanduser().absolute()
    trust_candidate = trust_store_path.expanduser().absolute()
    if private_candidate == trust_candidate:
        raise ExecutionProvenanceError("PROVENANCE_PRIVATE_KEY_TRUST_STORE_PATH_COLLISION")

    candidates = (
        (private_candidate, "PROVENANCE_PRIVATE_KEY_INSIDE_SNAPSHOT_INPUT"),
        (trust_candidate, "PROVENANCE_TRUST_STORE_INSIDE_SNAPSHOT_INPUT"),
    )
    for candidate, reason in candidates:
        if any(part.is_symlink() for part in (candidate, *candidate.parents)):
            raise ExecutionProvenanceError("PROVENANCE_FILE_SYMLINK_FORBIDDEN")
        try:
            resolved = candidate.resolve(strict=True)
            if not resolved.is_file():
                raise ExecutionProvenanceError("PROVENANCE_FILE_NOT_REGULAR")
            for protected in protected_roots:
                protected_root = protected.resolve(strict=True)
                if resolved == protected_root or protected_root in resolved.parents:
                    raise ExecutionProvenanceError(reason)
            normalized_run_root = run_root.expanduser().absolute()
            if (
                resolved == normalized_run_root
                or normalized_run_root in resolved.parents
            ):
                raise ExecutionProvenanceError(reason)
        except ExecutionProvenanceError:
            raise
        except OSError as exc:
            raise ExecutionProvenanceError("PROVENANCE_FILE_INVALID") from exc


def _write_json_atomic(path: Path, payload: object) -> None:
    """Write one JSON artifact atomically; a missing final report means no completed run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision")
    parser.add_argument("--version", action="version", version=f"OncoPrecision {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    inspect = subparsers.add_parser(
        "inspect", help="Run research-only DICOM characterization and ROI candidate."
    )
    inspect.add_argument("dicom_path", type=Path)
    inspect.add_argument("--foreground-polarity", choices=("bright", "dark"), required=True)
    inspect.add_argument("--output-dir", type=Path)

    intake = subparsers.add_parser(
        "intake", help="Create or independently verify a persisted dataset-intake run."
    )
    # Legacy flat intake arguments remain available when no intake subcommand is selected.
    intake.add_argument("--input-dir", type=Path)
    intake.add_argument("--dataset-record", type=Path,
                        help="JSON file containing verified/unknown dataset registry metadata.")
    intake.add_argument("--registry", type=Path)
    intake.add_argument("--output-dir", type=Path)
    intake.add_argument("--identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")
    intake.add_argument(
        "--emit-contracts",
        action="store_true",
        help="Emit validated Dataset/Image/Task v1 contracts as integrity-bound intake artifacts.",
    )
    intake.add_argument(
        "--identity-key-version",
        default="UNKNOWN",
        help="Non-secret identity-key version label recorded in the Dataset contract.",
    )
    intake.add_argument(
        "--contract-evidence-json",
        type=Path,
        help="Optional JSON object with audited boolean evidence and SHA-256 evidence references.",
    )
    intake_commands = intake.add_subparsers(dest="intake_command")
    verify_run_parser = intake_commands.add_parser(
        "verify-run",
        help="Verify persisted manifests, dossiers, NPY artifacts and optional source-folder correspondence.",
    )
    verify_run_parser.add_argument("--run-dir", type=Path, required=True)
    verify_run_parser.add_argument("--source-dir", type=Path)
    verify_run_parser.add_argument("--output-json", type=Path, required=True)

    local_run = subparsers.add_parser(
        "local-run",
        help="Run local dataset intake and independent integrity verification in one supervised workflow.",
    )
    local_run.add_argument("--input-dir", type=Path, required=True)
    local_run.add_argument("--dataset-record", type=Path, required=True)
    local_run.add_argument("--registry", type=Path, required=True)
    local_run.add_argument("--output-dir", type=Path, required=True)
    local_run.add_argument("--workflow-report", type=Path)
    local_run.add_argument("--repo-root", type=Path, default=Path.cwd())
    local_run.add_argument("--identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")
    local_run.add_argument("--identity-key-version", default="LOCAL_V1")
    local_run.add_argument("--emit-contracts", action="store_true")
    local_run.add_argument("--contract-evidence-json", type=Path)
    local_run.add_argument(
        "--preflight-only",
        action="store_true",
        help="Validate local paths, governance metadata and key availability without decoding pixels or writing files.",
    )

    validate_contract = subparsers.add_parser(
        "validate-contract",
        help="Validate a Dataset, Image, Task, Experiment or Result v1 interoperability contract.",
    )
    validate_contract.add_argument("--input", type=Path, required=True)
    validate_contract.add_argument(
        "--contract-type",
        choices=SUPPORTED_CONTRACT_TYPES,
        help="Optional explicit type; otherwise inferred from contract_type in the JSON document.",
    )
    validate_contract.add_argument("--output-json", type=Path)

    design = subparsers.add_parser(
        "plan-iec-dqe-repeat-study",
        help="Plan independent IEC DQE repeat blocks for a target correlation precision.",
    )
    design.add_argument("--study-id", required=True)
    design.add_argument(
        "--target-correlation-half-width",
        type=float,
        required=True,
        help="Target absolute Pearson-r confidence-interval half-width, e.g. 0.20.",
    )
    design.add_argument("--confidence-level", type=float, default=0.95)
    design.add_argument(
        "--curve-count",
        type=int,
        default=1,
        help="Number of prespecified DQE direction/exposure curves in the comparison family.",
    )
    design.add_argument(
        "--frequency-bins-per-curve",
        type=int,
        default=1,
        help="Number of prespecified frequency bins per curve in the comparison family.",
    )
    design.add_argument(
        "--familywise-error-control",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Apply Bonferroni correction across declared curve/frequency/component-pair comparisons.",
    )
    design.add_argument("--minimum-blocks", type=int, default=5)
    design.add_argument("--maximum-blocks", type=int, default=10000)
    design.add_argument("--output-json", type=Path)

    analyze_uncertainty = subparsers.add_parser(
        "analyze-iec-dqe-repeat-study",
        help="Analyze a pseudonymized complete-block IEC DQE repeat-study manifest.",
    )
    analyze_uncertainty.add_argument("--manifest", type=Path, required=True)
    analyze_uncertainty.add_argument("--output-dir", type=Path, required=True)

    analyze_pilot = subparsers.add_parser(
        "analyze-iec-dqe-pilot-repeat-study",
        help="Verify capture provenance and block preflight before running the IEC DQE pilot estimator.",
    )
    analyze_pilot.add_argument("--manifest", type=Path, required=True)
    analyze_pilot.add_argument("--kit-dir", type=Path, required=True)
    analyze_pilot.add_argument("--output-dir", type=Path, required=True)

    create_pilot_kit = subparsers.add_parser(
        "create-iec-dqe-pilot-kit",
        help="Create blank capture sheets and a randomized IEC DQE pilot acquisition schedule.",
    )
    create_pilot_kit.add_argument("--study-id", required=True)
    create_pilot_kit.add_argument("--output-dir", type=Path, required=True)
    create_pilot_kit.add_argument("--randomization-seed", type=int, required=True)
    create_pilot_kit.add_argument("--pilot-block-count", type=int, default=5)

    assemble_pilot = subparsers.add_parser(
        "assemble-iec-dqe-pilot-capture",
        help="Assemble completed pilot CSV capture sheets into the strict repeat-study JSON manifest.",
    )
    assemble_pilot.add_argument("--kit-dir", type=Path, required=True)
    assemble_pilot.add_argument("--output-manifest", type=Path, required=True)

    preflight_pilot = subparsers.add_parser(
        "preflight-iec-dqe-pilot",
        help="Assess every pilot block as accept, quarantine or reject before empirical analysis.",
    )
    preflight_pilot.add_argument("--manifest", type=Path, required=True)
    preflight_pilot.add_argument(
        "--kit-dir",
        type=Path,
        required=True,
        help="Original capture-kit directory; every input file is SHA-256 checked against the manifest sidecar.",
    )
    preflight_pilot.add_argument("--output-json", type=Path, required=True)

    analyze_gum = subparsers.add_parser(
        "analyze-iec-dqe-gum-budget",
        help="Evaluate one IEC DQE point with a Type A/B GUM budget and JCGM 101 Monte Carlo.",
    )
    analyze_gum.add_argument("--manifest", type=Path, required=True)
    analyze_gum.add_argument(
        "--inventory-provenance",
        type=Path,
        required=True,
        help="SHA-256 sidecar created by build-iec-dqe-gum-budget-from-inventory.",
    )
    analyze_gum.add_argument("--kit-dir", type=Path, required=True)
    analyze_gum.add_argument("--repeat-manifest", type=Path, required=True)
    analyze_gum.add_argument(
        "--type-a-analysis",
        type=Path,
        required=True,
        help="SHA-256-linked empirical repeat-study result JSON used for the selected DQE point.",
    )
    analyze_gum.add_argument(
        "--design-plan",
        type=Path,
        required=True,
        help="SHA-256-linked prospective Fisher-z design JSON that fixes confirmatory block count.",
    )
    analyze_gum.add_argument("--output-dir", type=Path, required=True)

    build_gum_from_inventory = subparsers.add_parser(
        "build-iec-dqe-gum-budget-from-inventory",
        help="Build a strict pilot GUM manifest from an approved Type B capture inventory and hash-linked Type A/design results.",
    )
    build_gum_from_inventory.add_argument("--kit-dir", type=Path, required=True)
    build_gum_from_inventory.add_argument("--repeat-manifest", type=Path, required=True)
    build_gum_from_inventory.add_argument("--type-a-analysis", type=Path, required=True)
    build_gum_from_inventory.add_argument("--design-plan", type=Path, required=True)
    build_gum_from_inventory.add_argument("--output-manifest", type=Path, required=True)
    build_gum_from_inventory.add_argument("--evaluation-reference", required=True)
    build_gum_from_inventory.add_argument(
        "--axis", choices=("HORIZONTAL", "VERTICAL"), required=True
    )
    build_gum_from_inventory.add_argument(
        "--exposure-multiplier",
        type=float,
        choices=(0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0),
        required=True,
    )
    build_gum_from_inventory.add_argument(
        "--frequency-cycles-per-mm", type=float, required=True
    )
    build_gum_from_inventory.add_argument(
        "--type-a-estimator",
        choices=("SINGLE_BLOCK", "MEAN_OF_INDEPENDENT_BLOCKS"),
        required=True,
    )
    build_gum_from_inventory.add_argument(
        "--dependence-assessment-reference", required=True
    )
    build_gum_from_inventory.add_argument(
        "--monte-carlo-draws", type=int, default=100000
    )
    build_gum_from_inventory.add_argument(
        "--random-seed", type=int, default=20261212
    )
    build_gum_from_inventory.add_argument(
        "--coverage-probability", type=float, default=0.95
    )
    build_gum_from_inventory.add_argument(
        "--first-order-comparison-tolerance-percent", type=float
    )
    build_gum_from_inventory.add_argument(
        "--monte-carlo-stability-tolerance-percent", type=float, default=2.0
    )

    validate_matrix = subparsers.add_parser(
        "validate-master-validation-matrix",
        help="Validate matrix structure, repository evidence paths and release readiness.",
    )
    validate_matrix.add_argument(
        "--matrix", type=Path,
        default=Path("docs/validation/master_validation_matrix.json"),
    )
    validate_matrix.add_argument("--output-json", type=Path)
    validate_matrix.add_argument(
        "--target-tier",
        choices=("FULL_PLATFORM", *MVP_RELEASE_TIER_IDS),
        default="FULL_PLATFORM",
        help="Evaluate a staged MVP release or the complete future platform.",
    )

    research = subparsers.add_parser(
        "research", help="Validate machine-readable Research Operating System records."
    )
    research_commands = research.add_subparsers(dest="research_command", required=True)
    validate_research = research_commands.add_parser(
        "validate-workspace",
        help="Validate evidence registry, pathway, protocol and master-matrix traceability.",
    )
    validate_research.add_argument("--evidence-registry", type=Path, required=True)
    validate_research.add_argument("--pathway", type=Path, required=True)
    validate_research.add_argument("--protocol", type=Path, required=True)
    validate_research.add_argument(
        "--matrix", type=Path,
        default=Path("docs/validation/master_validation_matrix.json"),
    )
    validate_research.add_argument("--repo-root", type=Path, default=Path("."))
    validate_research.add_argument("--output-json", type=Path)

    validate_catalog = research_commands.add_parser(
        "validate-catalog",
        help="Validate all research pathways, protocols, source audits and matrix traceability.",
    )
    validate_catalog.add_argument(
        "--evidence-registry", type=Path,
        default=Path("docs/research/registry/evidence_registry.json"),
    )
    validate_catalog.add_argument(
        "--source-audit-registry", type=Path,
        default=Path("docs/research/registry/source_audit_registry.json"),
    )
    validate_catalog.add_argument(
        "--pathways-root", type=Path, default=Path("docs/research/pathways"),
    )
    validate_catalog.add_argument(
        "--matrix", type=Path,
        default=Path("docs/validation/master_validation_matrix.json"),
    )
    validate_catalog.add_argument("--repo-root", type=Path, default=Path("."))
    validate_catalog.add_argument("--output-json", type=Path)

    retrieve_source = research_commands.add_parser(
        "retrieve-source",
        help="Fetch bounded publisher metadata from an HTTPS allowlist; never download datasets or PDFs.",
    )
    retrieve_source.add_argument("--url", required=True)
    retrieve_source.add_argument("--output-json", type=Path, required=True)

    freeze = research_commands.add_parser(
        "freeze-protocol",
        help="Create a new immutable protocol snapshot and freeze receipt; never overwrite a version.",
    )
    freeze.add_argument("--protocol", type=Path, required=True)
    freeze.add_argument("--repo-root", type=Path, default=Path("."))
    freeze.add_argument("--source-commit", required=True)
    freeze.add_argument("--rationale", required=True)
    freeze.add_argument("--approver-role", required=True)
    freeze.add_argument("--status", choices=("FROZEN", "PREREGISTERED"), default="FROZEN")
    freeze.add_argument("--preregistration-reference")

    experiment = subparsers.add_parser(
        "experiment", help="Register immutable experiment manifests and append run evidence."
    )
    experiment_commands = experiment.add_subparsers(dest="experiment_command", required=True)
    experiment_register = experiment_commands.add_parser("register")
    experiment_register.add_argument("--manifest", type=Path, required=True)
    experiment_start = experiment_commands.add_parser(
        "start",
        help="Legacy metadata-only start marker; use start-verified for reproducible execution.",
    )
    experiment_start.add_argument("--experiment-id", required=True)
    experiment_start.add_argument("--runner")
    experiment_artifact = experiment_commands.add_parser("record-artifact")
    experiment_artifact.add_argument("--experiment-id", required=True)
    experiment_artifact.add_argument("--artifact-id", required=True)
    experiment_artifact.add_argument("--artifact-sha256", required=True)
    experiment_artifact.add_argument("--media-type", required=True)
    experiment_artifact.add_argument("--byte-size", type=int, required=True)
    experiment_artifact.add_argument("--role", required=True)
    experiment_deviation = experiment_commands.add_parser("record-deviation")
    experiment_deviation.add_argument("--experiment-id", required=True)
    experiment_deviation.add_argument("--payload", type=Path, required=True)
    experiment_finish = experiment_commands.add_parser("finish")
    experiment_finish.add_argument("--experiment-id", required=True)
    experiment_finish.add_argument(
        "--outcome", choices=("RUN_FAILED", "RUN_ABORTED"), required=True
    )
    experiment_finish.add_argument("--payload", type=Path, required=True)
    experiment_verify = experiment_commands.add_parser("verify")
    experiment_verify.add_argument("--experiment-id")
    experiment_verify.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )

    experiment_audit_split = experiment_commands.add_parser(
        "audit-split",
        help="Recompute a split audit from a verified intake run and a path-free group manifest.",
    )
    experiment_audit_split.add_argument("--split-manifest", type=Path, required=True)
    experiment_audit_split.add_argument("--intake-run-dir", type=Path, required=True)
    experiment_audit_split.add_argument("--source-dir", type=Path, required=True)
    experiment_audit_split.add_argument("--output-json", type=Path, required=True)

    def add_bundle_arguments(command_parser: argparse.ArgumentParser) -> None:
        command_parser.add_argument("--manifest", type=Path, required=True)
        command_parser.add_argument("--bundle", type=Path, required=True)
        command_parser.add_argument("--intake-run-dir", type=Path, required=True)
        command_parser.add_argument("--source-dir", type=Path, required=True)
        command_parser.add_argument("--repo-root", type=Path, default=Path("."))
        command_parser.add_argument("--output-json", type=Path)

    experiment_create_replication = experiment_commands.add_parser(
        "create-replication-campaign",
        help="Create an immutable bounded multi-run campaign from a verified synthetic experiment bundle.",
    )
    add_bundle_arguments(experiment_create_replication)
    experiment_create_replication.add_argument("--campaign-dir", type=Path, required=True)
    experiment_create_replication.add_argument("--max-replicates", type=int, default=3)
    experiment_create_replication.add_argument("--max-attempts-per-replicate", type=int, default=2)
    experiment_create_replication.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )

    experiment_verify_replication = experiment_commands.add_parser(
        "verify-replication-campaign",
        help="Verify the campaign hash chain and every linked per-attempt registry.",
    )
    experiment_verify_replication.add_argument("--campaign-dir", type=Path, required=True)
    experiment_verify_replication.add_argument("--trust-store", type=Path)
    experiment_verify_replication.add_argument("--output-json", type=Path)

    experiment_analyze_replication = experiment_commands.add_parser(
        "analyze-replication-campaign",
        help="Verify a replication campaign and compute only its preregistered primary-endpoint analysis.",
    )
    experiment_analyze_replication.add_argument("--campaign-dir", type=Path, required=True)
    experiment_analyze_replication.add_argument("--manifest", type=Path, required=True)
    experiment_analyze_replication.add_argument(
        "--analysis-plan",
        type=Path,
        help="Required for scientific scopes; must match the manifest's statistical-analysis-plan SHA-256.",
    )
    experiment_analyze_replication.add_argument("--trust-store", type=Path, required=True)
    experiment_analyze_replication.add_argument("--output-json", type=Path)

    experiment_authorize_retry = experiment_commands.add_parser(
        "authorize-replication-retry",
        help="Authorize exactly one bounded retry after a failed attempt.",
    )
    experiment_authorize_retry.add_argument("--campaign-dir", type=Path, required=True)
    experiment_authorize_retry.add_argument("--replicate-index", type=int, required=True)
    experiment_authorize_retry.add_argument("--reason-code", required=True)
    experiment_authorize_retry.add_argument("--authorized-by-role", required=True)

    experiment_recover_attempt = experiment_commands.add_parser(
        "recover-replication-attempt",
        help="Reconcile a crashed attempt; active runs require explicit stopped-process confirmation.",
    )
    experiment_recover_attempt.add_argument("--campaign-dir", type=Path, required=True)
    experiment_recover_attempt.add_argument("--attempt-id", required=True)
    experiment_recover_attempt.add_argument(
        "--confirm-executor-stopped",
        action="store_true",
        help="Explicitly confirm that no executor process is still running this attempt.",
    )
    experiment_recover_attempt.add_argument(
        "--failure-code",
        default="OPERATOR_CONFIRMED_EXECUTOR_STOPPED",
    )

    experiment_recover_attempt.add_argument(
        "--trust-store",
        type=Path,
        help="Current administrator trust store required to reconcile a signed completed attempt.",
    )

    experiment_validate_bundle = experiment_commands.add_parser(
        "validate-bundle",
        help="Fail-closed validation of frozen protocol, source, split, preprocessing, config and code bindings.",
    )
    add_bundle_arguments(experiment_validate_bundle)

    experiment_register_verified = experiment_commands.add_parser(
        "register-verified",
        help="Register an experiment only after its complete bundle passes independent validation.",
    )
    add_bundle_arguments(experiment_register_verified)
    experiment_register_verified.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )

    experiment_start_verified = experiment_commands.add_parser(
        "start-verified",
        help="Revalidate a registered bundle and start a uniquely identified execution.",
    )
    add_bundle_arguments(experiment_start_verified)
    experiment_start_verified.add_argument("--run-id", required=True)
    experiment_start_verified.add_argument("--runner", required=True)
    experiment_start_verified.add_argument("--host-class", required=True)
    experiment_start_verified.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )

    experiment_record_results = experiment_commands.add_parser(
        "record-results",
        help="Verify endpoint results and artifact hashes, then atomically close the run.",
    )
    experiment_record_results.add_argument("--experiment-id", required=True)
    experiment_record_results.add_argument("--result-report", type=Path, required=True)
    experiment_record_results.add_argument("--run-root", type=Path, required=True)
    experiment_record_results.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )
    experiment_record_results.add_argument("--output-json", type=Path)

    experiment_verify_results = experiment_commands.add_parser(
        "verify-results",
        help="Re-open a recorded result report and re-hash its artifact files.",
    )
    experiment_verify_results.add_argument("--experiment-id", required=True)
    experiment_verify_results.add_argument("--result-report", type=Path, required=True)
    experiment_verify_results.add_argument("--run-root", type=Path, required=True)
    experiment_verify_results.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )
    experiment_verify_results.add_argument("--output-json", type=Path)
    experiment_verify_results.add_argument(
        "--trust-store",
        type=Path,
        help="Current administrator-managed executor trust store required for signed runs.",
    )

    experiment_record_training_result = experiment_commands.add_parser(
        "record-training-result",
        help=(
            "Map a completed task-specific training run through frozen endpoint bindings "
            "and register its hash-verified outputs in the Experiment Registry."
        ),
    )
    experiment_record_training_result.add_argument("--experiment-id", required=True)
    experiment_record_training_result.add_argument("--bundle", type=Path, required=True)
    experiment_record_training_result.add_argument("--repo-root", type=Path, default=Path("."))
    experiment_record_training_result.add_argument("--run-root", type=Path, required=True)
    experiment_record_training_result.add_argument("--run-manifest", default="run_manifest.json")
    experiment_record_training_result.add_argument("--result-report", default="result-report.json")
    experiment_record_training_result.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )
    experiment_record_training_result.add_argument("--trust-store", type=Path)
    experiment_record_training_result.add_argument("--output-json", type=Path)

    experiment_generate_executor_key = experiment_commands.add_parser(
        "generate-executor-key",
        help="Generate an Ed25519 executor keypair; keep the private key outside the repository and run artifacts.",
    )
    experiment_generate_executor_key.add_argument("--private-key", type=Path, required=True)
    experiment_generate_executor_key.add_argument("--public-key", type=Path, required=True)
    experiment_generate_executor_key.add_argument(
        "--passphrase-env",
        help="Environment variable containing a private-key passphrase (minimum 12 characters).",
    )

    experiment_trust_executor_key = experiment_commands.add_parser(
        "trust-executor-key",
        help="Enroll one Ed25519 public key into an explicit executor/runner trust policy.",
    )
    experiment_trust_executor_key.add_argument("--public-key", type=Path, required=True)
    experiment_trust_executor_key.add_argument("--trust-store", type=Path, required=True)
    experiment_trust_executor_key.add_argument("--executor-id", required=True)
    experiment_trust_executor_key.add_argument(
        "--allowed-runner", action="append", required=True,
        help="Allowlisted runner ID; repeat for every permitted runner.",
    )
    experiment_trust_executor_key.add_argument("--not-before-utc")
    experiment_trust_executor_key.add_argument("--not-after-utc")

    experiment_revoke_executor_key = experiment_commands.add_parser(
        "revoke-executor-key",
        help="Revoke a trusted Ed25519 executor key in the current trust store.",
    )
    experiment_revoke_executor_key.add_argument("--trust-store", type=Path, required=True)
    experiment_revoke_executor_key.add_argument("--key-id", required=True)

    experiment_run_pathway = experiment_commands.add_parser(
        "run-pathway",
        help="Start an allowlisted pathway runner, execute it and record verified result evidence.",
    )
    add_bundle_arguments(experiment_run_pathway)
    experiment_run_pathway.add_argument("--run-id", required=True)
    experiment_run_pathway.add_argument("--host-class", required=True)
    experiment_run_pathway.add_argument("--run-root", type=Path)
    experiment_run_pathway.add_argument(
        "--campaign-dir",
        type=Path,
        help="Use isolated per-attempt registries inside an existing replication campaign.",
    )
    experiment_run_pathway.add_argument(
        "--replicate-index",
        type=int,
        help="1-based replicate index; required together with --campaign-dir.",
    )
    experiment_run_pathway.add_argument(
        "--snapshot-max-bytes",
        type=int,
        default=2 * 1024 * 1024 * 1024,
        help="Maximum total captured input bytes (default: 2 GiB); exceeding it aborts before RUN_STARTED.",
    )
    experiment_run_pathway.add_argument(
        "--executor-id",
        required=True,
        help="Operator-administered executor identity slug; never inferred from hostname or username.",
    )
    experiment_run_pathway.add_argument(
        "--signing-key", type=Path, required=True,
        help="Ed25519 private key file outside the repository and run root.",
    )
    experiment_run_pathway.add_argument(
        "--trust-store", type=Path, required=True,
        help="Administrator-managed public-key trust store; current revocation state is checked.",
    )
    experiment_run_pathway.add_argument(
        "--signing-key-passphrase-env",
        help="Environment variable containing the private-key passphrase; the secret is never read from CLI arguments.",
    )
    experiment_run_pathway.add_argument(
        "--registry", type=Path, default=Path(".oncoprecision/experiments.sqlite3")
    )

    args = parser.parse_args(argv)

    if args.command == "local-run":
        from oncoprecision.local_workflow import LocalWorkflowError, run_local_workflow

        try:
            report = run_local_workflow(
                input_dir=args.input_dir,
                dataset_record_path=args.dataset_record,
                registry_path=args.registry,
                output_dir=args.output_dir,
                identity_key_env=args.identity_key_env,
                identity_key_version=args.identity_key_version,
                emit_contracts=args.emit_contracts,
                contract_evidence_path=args.contract_evidence_json,
                workflow_report_path=args.workflow_report,
                repo_root=args.repo_root,
                preflight_only=args.preflight_only,
                command_runner=main,
            )
        except (LocalWorkflowError, OSError, ValueError, TypeError) as exc:
            parser.error(f"Local workflow rejected ({type(exc).__name__}); keys, patient identifiers and paths are not logged.")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return int(report.get("exit_code", 1))

    if args.command == "validate-contract":
        report = validate_contract_file(args.input, contract_type=args.contract_type)
        if args.output_json is not None:
            _write_json_atomic(args.output_json, report)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["validation_status"] == "PASS" else 2

    if args.command == "research" and args.research_command == "validate-workspace":
        report = validate_research_workspace(
            args.evidence_registry,
            args.pathway,
            args.protocol,
            repository_root=args.repo_root,
            validation_matrix_path=args.matrix,
        )
        if args.output_json is not None:
            _write_json_atomic(args.output_json, report)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["status"] == "PASS" else 2

    if args.command == "research" and args.research_command == "validate-catalog":
        report = validate_research_catalog(
            args.evidence_registry,
            args.source_audit_registry,
            args.pathways_root,
            repository_root=args.repo_root,
            validation_matrix_path=args.matrix,
        )
        if args.output_json is not None:
            _write_json_atomic(args.output_json, report)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["status"] == "PASS" else 2

    if args.command == "research" and args.research_command == "retrieve-source":
        try:
            report = retrieve_source_metadata(args.url)
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"Research source retrieval failed ({type(exc).__name__}); URL details are not logged."
            )
        _write_json_atomic(args.output_json, report)
        print(json.dumps({
            "retrieval_status": report["retrieval_status"],
            "publisher_domain": report["publisher_domain"],
            "content_type": report["content_type"],
            "content_length": report["content_length"],
            "source_content_sha256": report["source_content_sha256"],
            "output_file": args.output_json.name,
            "limitations": report["limitations"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.command == "research" and args.research_command == "freeze-protocol":
        try:
            report = freeze_protocol(
                args.protocol,
                repository_root=args.repo_root,
                source_commit=args.source_commit,
                rationale=args.rationale,
                approver_role=args.approver_role,
                status=args.status,
                preregistration_reference=args.preregistration_reference,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"Protocol freeze failed ({type(exc).__name__}); protocol contents are not logged."
            )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if args.command == "experiment":
        if args.experiment_command == "analyze-replication-campaign":
            try:
                report = analyze_replication_campaign(
                    campaign_dir=args.campaign_dir,
                    manifest_path=args.manifest,
                    trust_store_path=args.trust_store,
                    analysis_plan_path=args.analysis_plan,
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                reason = type(exc).__name__
                parser.error(
                    f"Replication analysis failed ({reason}); evidence contents are not logged."
                )
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0 if report.get("status") in {
                "DESCRIPTIVE_ONLY", "INFERENTIAL_ESTIMATE_READY"
            } else 2

        registry = ExperimentRegistry(
            getattr(args, "registry", Path(".oncoprecision/experiments.sqlite3"))
        )
        try:
            if args.experiment_command == "generate-executor-key":
                passphrase = (
                    os.environ.get(args.passphrase_env)
                    if args.passphrase_env else None
                )
                if args.passphrase_env and passphrase is None:
                    raise ExecutionProvenanceError("PROVENANCE_KEY_PASSPHRASE_ENV_MISSING")
                report = generate_executor_keypair(
                    private_key_path=args.private_key,
                    public_key_path=args.public_key,
                    passphrase=passphrase,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0
            if args.experiment_command == "trust-executor-key":
                report = trust_executor_key(
                    public_key_path=args.public_key,
                    trust_store_path=args.trust_store,
                    executor_id=args.executor_id,
                    allowed_runner_ids=args.allowed_runner,
                    not_before_utc=args.not_before_utc,
                    not_after_utc=args.not_after_utc,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0
            if args.experiment_command == "revoke-executor-key":
                report = revoke_executor_key(
                    trust_store_path=args.trust_store,
                    key_id=args.key_id,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0
            if args.experiment_command == "audit-split":
                report = build_split_audit(
                    args.split_manifest,
                    args.intake_run_dir,
                    args.source_dir,
                )
                _write_json_atomic(args.output_json, report)
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0

            if args.experiment_command == "create-replication-campaign":
                manifest = ExperimentManifest.from_file(args.manifest)
                campaign_target = Path(os.path.abspath(args.campaign_dir.expanduser()))
                if any(
                    path.is_symlink()
                    for path in (*campaign_target.parents, campaign_target)
                ):
                    raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_SYMLINK_REJECTED")
                protected_roots = (
                    args.repo_root.resolve(strict=True),
                    args.source_dir.resolve(strict=True),
                    args.intake_run_dir.resolve(strict=True),
                )
                for protected in protected_roots:
                    if (
                        campaign_target == protected
                        or campaign_target in protected.parents
                        or protected in campaign_target.parents
                    ):
                        raise ReplicationCampaignError(
                            "CAMPAIGN_DIRECTORY_OVERLAPS_PROTECTED_INPUT"
                        )
                registry.register_verified(
                    manifest,
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                )
                campaign = ReplicationCampaign.create(
                    campaign_target,
                    manifest=manifest,
                    bundle_registry=registry,
                    max_replicates=args.max_replicates,
                    max_attempts_per_replicate=args.max_attempts_per_replicate,
                )
                report = campaign.creation_report
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0

            if args.experiment_command == "verify-replication-campaign":
                report = ReplicationCampaign(args.campaign_dir).verify(
                    trust_store_path=args.trust_store
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0 if report.get("status") == "PASS" else 2

            if args.experiment_command == "authorize-replication-retry":
                report = ReplicationCampaign(args.campaign_dir).authorize_retry(
                    replicate_index=args.replicate_index,
                    reason_code=args.reason_code,
                    authorized_by_role=args.authorized_by_role,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0

            if args.experiment_command == "recover-replication-attempt":
                report = ReplicationCampaign(args.campaign_dir).recover_attempt(
                    attempt_id=args.attempt_id,
                    close_uncertain=args.confirm_executor_stopped,
                    failure_code=args.failure_code,
                    trust_store_path=args.trust_store,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0 if report.get("status") != "NOT_VALID" else 2
            if args.experiment_command == "validate-bundle":
                report = validate_experiment_bundle(
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0 if report.get("status") == "PASS" else 2
            if args.experiment_command == "register-verified":
                manifest = ExperimentManifest.from_file(args.manifest)
                report = registry.register_verified(
                    manifest,
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
                print(json.dumps(report, indent=2, ensure_ascii=False))
                return 0
            if args.experiment_command == "register":
                parser.error(
                    "Metadata-only registration cannot start a run. "
                    "Use 'experiment register-verified' with a complete verified bundle."
                )
            elif args.experiment_command == "start-verified":
                manifest = ExperimentManifest.from_file(args.manifest)
                report = registry.start_verified_run(
                    manifest,
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                    run_id=args.run_id,
                    runner=args.runner,
                    host_class=args.host_class,
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            elif args.experiment_command == "run-pathway":
                manifest = ExperimentManifest.from_file(args.manifest)
                plan = prepare_pathway_runner(
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                )
                campaign = None
                attempt = None
                if args.campaign_dir is not None:
                    if args.replicate_index is None:
                        raise ReplicationCampaignError("REPLICATE_INDEX_REQUIRED")
                    campaign_candidate = Path(os.path.abspath(args.campaign_dir.expanduser()))
                    if any(
                        path.is_symlink()
                        for path in (*campaign_candidate.parents, campaign_candidate)
                    ):
                        raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_SYMLINK_REJECTED")
                    campaign_root = campaign_candidate.resolve(strict=True)
                    protected_roots = (
                        plan.intake_run_dir.resolve(strict=True),
                        plan.source_dir.resolve(strict=True),
                        plan.repository_root.resolve(strict=True),
                    )
                    for protected in protected_roots:
                        if (
                            campaign_root == protected
                            or campaign_root in protected.parents
                            or protected in campaign_root.parents
                        ):
                            raise ReplicationCampaignError("CAMPAIGN_DIRECTORY_OVERLAPS_PROTECTED_INPUT")
                    campaign = ReplicationCampaign(campaign_root)
                    attempt = campaign.reserve_attempt(
                        replicate_index=args.replicate_index,
                        run_id=args.run_id,
                    )
                    if attempt.get("status") != "RESERVED":
                        raise ReplicationCampaignError("RUN_ID_ALREADY_RESERVED_NO_RERUN")
                    run_root_argument = campaign_root / attempt["run_root_relpath"]
                    registry = ExperimentRegistry(
                        campaign_root / attempt["registry_relpath"]
                    )
                else:
                    if args.replicate_index is not None:
                        raise ReplicationCampaignError("CAMPAIGN_DIR_REQUIRED_FOR_REPLICATE_INDEX")
                    if args.run_root is None:
                        raise PathwayExecutionError("RUN_ROOT_REQUIRED_OUTSIDE_CAMPAIGN_MODE")
                    run_root_argument = args.run_root

                validate_new_run_root_path(
                    run_root_argument,
                    protected_roots=(
                        plan.intake_run_dir, plan.source_dir, plan.repository_root
                    ),
                )
                _validate_provenance_files_outside_snapshot(
                    private_key_path=args.signing_key,
                    trust_store_path=args.trust_store,
                    protected_roots=(
                        plan.intake_run_dir, plan.source_dir, plan.repository_root
                    ),
                    run_root=run_root_argument,
                )
                validate_cli_output_path(args.output_json, run_root_argument)
                run_root = ensure_run_root_available(run_root_argument)
                snapshot = capture_input_snapshot(
                    manifest_path=plan.manifest_path,
                    bundle_path=plan.bundle_path,
                    intake_run_dir=plan.intake_run_dir,
                    source_dir=plan.source_dir,
                    repository_root=plan.repository_root,
                    snapshot_root=run_root / "input-snapshot",
                    experiment_id=manifest.experiment_id,
                    run_id=args.run_id,
                    max_total_bytes=args.snapshot_max_bytes,
                )
                assert_snapshot_matches_sources(
                    snapshot,
                    manifest_path=plan.manifest_path,
                    bundle_path=plan.bundle_path,
                    intake_run_dir=plan.intake_run_dir,
                    source_dir=plan.source_dir,
                    repository_root=plan.repository_root,
                )
                snapshot_plan = bind_pathway_plan_to_snapshot(plan, snapshot)
                signing_passphrase = (
                    os.environ.get(args.signing_key_passphrase_env)
                    if args.signing_key_passphrase_env else None
                )
                if args.signing_key_passphrase_env and signing_passphrase is None:
                    raise ExecutionProvenanceError("PROVENANCE_KEY_PASSPHRASE_ENV_MISSING")
                signer = load_execution_signer(
                    private_key_path=args.signing_key,
                    trust_store_path=args.trust_store,
                    executor_id=args.executor_id,
                    runner_id=plan.runner_id,
                    passphrase=signing_passphrase,
                )
                trust_snapshot = snapshot_trust_store(
                    trust_store_path=args.trust_store,
                    signer=signer,
                    destination=run_root / TRUST_STORE_FILENAME,
                )
                provenance_nonce = secrets.token_hex(32)
                bundle_registration = registry.register_verified(
                    manifest,
                    manifest_path=args.manifest,
                    bundle_path=args.bundle,
                    intake_run_dir=args.intake_run_dir,
                    source_dir=args.source_dir,
                    repository_root=args.repo_root,
                )
                started_run = False
                started = None
                execution = None
                registration = None
                reverified = None
                try:
                    started = registry.start_verified_run(
                        manifest,
                        manifest_path=args.manifest,
                        bundle_path=args.bundle,
                        intake_run_dir=args.intake_run_dir,
                        source_dir=args.source_dir,
                        repository_root=args.repo_root,
                        run_id=args.run_id,
                        runner=plan.runner_id,
                        host_class=args.host_class,
                        input_snapshot_sha256=snapshot.sha256,
                        executor_id=signer.executor_id,
                        executor_key_id=signer.key_id,
                        trust_store_sha256=signer.trust_store_sha256,
                        provenance_nonce=provenance_nonce,
                    )
                    started_run = True
                    if campaign is not None and attempt is not None:
                        campaign.record_started(
                            attempt_id=attempt["attempt_id"],
                            run_id=args.run_id,
                            start_event_sha256=started["event_sha256"],
                            executor_id=signer.executor_id,
                            executor_key_id=signer.key_id,
                            trust_store_sha256=signer.trust_store_sha256,
                            input_snapshot_sha256=snapshot.sha256,
                        )
                    execution = execute_pathway_runner(
                        snapshot_plan,
                        start_receipt=started["payload"],
                        run_root=run_root,
                        provenance_signer=signer,
                        start_event_sha256=started["event_sha256"],
                    )
                    registration = registry.record_verified_results(
                        manifest.experiment_id,
                        report_path=execution["report_path"],
                        run_root=execution["run_root"],
                        trust_store_path=args.trust_store,
                    )
                    reverified = registry.verify_result_evidence(
                        manifest.experiment_id,
                        report_path=execution["report_path"],
                        run_root=execution["run_root"],
                        trust_store_path=args.trust_store,
                    )
                    if reverified.get("status") != "PASS":
                        raise PathwayExecutionError("RUNNER_RESULT_REVERIFICATION_FAILED")
                    if campaign is not None and attempt is not None:
                        campaign.record_completed(
                            attempt_id=attempt["attempt_id"],
                            run_id=args.run_id,
                            result_report_sha256=registration["result_report_sha256"],
                            completion_event_sha256=registration["last_event_sha256"],
                            result_status=registration["result_status"],
                        )
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    if started_run:
                        registry_state = registry.verify(manifest.experiment_id)
                        events = registry_state.get("experiments", [{}])[0]
                        if events.get("last_event_type") not in {
                            "RUN_COMPLETED", "RUN_FAILED", "RUN_ABORTED"
                        }:
                            failure_code = (
                                exc.reason_code
                                if isinstance(exc, PathwayExecutionError)
                                else f"RUNNER_EXECUTION_ERROR_{type(exc).__name__.upper()}"
                            )
                            registry.record_event(
                                manifest.experiment_id,
                                "RUN_FAILED",
                                {
                                    "failure_code": failure_code,
                                    "runner_id": plan.runner_id,
                                    "failed_utc": datetime.now(timezone.utc).isoformat(),
                                },
                            )
                    if campaign is not None and attempt is not None:
                        campaign_plan, campaign_events = campaign._load()
                        campaign_attempts, campaign_errors = campaign._derive_state(
                            campaign_plan, campaign_events
                        )
                        current_attempt = campaign_attempts.get(attempt["attempt_id"])
                        if not campaign_errors and current_attempt is not None and current_attempt["status"] in {
                            "RESERVED", "STARTED"
                        }:
                            if started_run and current_attempt["status"] == "RESERVED" and started is not None:
                                campaign.record_started(
                                    attempt_id=attempt["attempt_id"],
                                    run_id=args.run_id,
                                    start_event_sha256=started["event_sha256"],
                                    executor_id=signer.executor_id,
                                    executor_key_id=signer.key_id,
                                    trust_store_sha256=signer.trust_store_sha256,
                                    input_snapshot_sha256=snapshot.sha256,
                                )
                                current_attempt["status"] = "STARTED"
                            failure_code = (
                                exc.reason_code
                                if isinstance(exc, PathwayExecutionError)
                                else f"RUNNER_EXECUTION_ERROR_{type(exc).__name__.upper()}"
                            )
                            terminal_hash = None
                            if started_run:
                                with registry._connect() as connection:
                                    terminal_row = connection.execute(
                                        "SELECT event_type,payload_json,event_sha256 FROM run_events "
                                        "WHERE experiment_id=? ORDER BY sequence_number DESC LIMIT 1",
                                        (manifest.experiment_id,),
                                    ).fetchone()
                                    result_row = connection.execute(
                                        "SELECT payload_json FROM run_events "
                                        "WHERE experiment_id=? AND event_type='RESULTS_RECORDED' "
                                        "ORDER BY sequence_number DESC LIMIT 1",
                                        (manifest.experiment_id,),
                                    ).fetchone()
                                if terminal_row is not None and terminal_row[0] == "RUN_COMPLETED":
                                    if result_row is None:
                                        raise ReplicationCampaignError(
                                            "COMPLETED_RUN_RESULT_RECEIPT_MISSING"
                                        ) from exc
                                    result_payload = json.loads(result_row[0])
                                    completion_payload = json.loads(terminal_row[1])
                                    campaign.record_completed(
                                        attempt_id=attempt["attempt_id"],
                                        run_id=args.run_id,
                                        result_report_sha256=result_payload["result_report_sha256"],
                                        completion_event_sha256=terminal_row[2],
                                        result_status=completion_payload["result_status"],
                                    )
                                    terminal_hash = None
                                else:
                                    if terminal_row is None or terminal_row[0] not in {
                                        "RUN_FAILED", "RUN_ABORTED"
                                    }:
                                        failed_event = registry.record_event(
                                            manifest.experiment_id,
                                            "RUN_FAILED",
                                            {
                                                "failure_code": failure_code,
                                                "runner_id": plan.runner_id,
                                                "failed_utc": datetime.now(timezone.utc).isoformat(),
                                            },
                                        )
                                        terminal_hash = failed_event["event_sha256"]
                                    else:
                                        terminal_hash = terminal_row[2]
                                    campaign.record_failed(
                                        attempt_id=attempt["attempt_id"],
                                        run_id=args.run_id,
                                        failure_code=failure_code,
                                        terminal_event_sha256=terminal_hash,
                                    )
                            else:
                                campaign.record_failed(
                                    attempt_id=attempt["attempt_id"],
                                    run_id=args.run_id,
                                    failure_code=failure_code,
                                    terminal_event_sha256=None,
                                )
                    raise
                report = {
                    "status": "RECORDED",
                    "experiment_id": manifest.experiment_id,
                    "run_id": args.run_id,
                    "runner_id": execution["runner_id"],
                    "runner_version": execution["runner_version"],
                    "input_snapshot_sha256": execution["input_snapshot_sha256"],
                    "executor_id": execution["executor_id"],
                    "executor_key_id": execution["executor_key_id"],
                    "trust_store_sha256": execution["trust_store_sha256"],
                    "execution_attestation_sha256": registration["execution_attestation_sha256"],
                    "trust_store_snapshot_sha256": trust_snapshot["trust_store_sha256"],
                    "bundle_registration": bundle_registration["status"],
                    "assertion_outcome": execution["outcome"],
                    "assertion_count": execution["assertion_count"],
                    "assertion_pass_count": execution["assertion_pass_count"],
                    "endpoint_results": execution["endpoint_results"],
                    "result_status": registration["result_status"],
                    "result_report_sha256": registration["result_report_sha256"],
                    "evidence_reverification": reverified["status"],
                    "limitations": execution["limitations"],
                }
                if campaign is not None and attempt is not None:
                    report.update({
                        "campaign_id": campaign._load()[0]["campaign_id"],
                        "replicate_id": attempt["replicate_id"],
                        "attempt_id": attempt["attempt_id"],
                        "attempt_number": attempt["attempt_number"],
                        "campaign_attempt_status": "COMPLETED",
                    })
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            elif args.experiment_command == "record-results":
                report = registry.record_verified_results(
                    args.experiment_id,
                    report_path=args.result_report,
                    run_root=args.run_root,
                    trust_store_path=getattr(args, "trust_store", None),
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            elif args.experiment_command == "record-training-result":
                report = record_training_result(
                    registry=registry,
                    experiment_id=args.experiment_id,
                    bundle_path=args.bundle,
                    repository_root=args.repo_root,
                    run_root=args.run_root,
                    run_manifest_path=args.run_manifest,
                    report_path=args.result_report,
                    trust_store_path=args.trust_store,
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            elif args.experiment_command == "verify-results":
                report = registry.verify_result_evidence(
                    args.experiment_id,
                    report_path=args.result_report,
                    run_root=args.run_root,
                    trust_store_path=getattr(args, "trust_store", None),
                )
                if args.output_json is not None:
                    _write_json_atomic(args.output_json, report)
            elif args.experiment_command == "start":
                payload = {"runner": args.runner} if args.runner else {}
                report = registry.record_event(args.experiment_id, "RUN_STARTED", payload)
            elif args.experiment_command == "record-artifact":
                report = registry.record_event(args.experiment_id, "ARTIFACT_RECORDED", {
                    "artifact_id": args.artifact_id,
                    "artifact_sha256": args.artifact_sha256,
                    "media_type": args.media_type,
                    "byte_size": args.byte_size,
                    "role": args.role,
                })
            elif args.experiment_command == "record-deviation":
                payload = json.loads(args.payload.read_text(encoding="utf-8"))
                report = registry.record_event(args.experiment_id, "PROTOCOL_DEVIATION", payload)
            elif args.experiment_command == "finish":
                payload = json.loads(args.payload.read_text(encoding="utf-8"))
                report = registry.record_event(args.experiment_id, args.outcome, payload)
            else:
                report = registry.verify(args.experiment_id)
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            reason = (
                exc.reason_code
                if isinstance(exc, PathwayExecutionError)
                else type(exc).__name__
            )
            parser.error(
                f"Experiment registry action failed ({reason}); payload contents are not logged."
            )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if report.get("assertion_outcome") == "ASSERTION_FAILURES":
            return 1
        return 0 if report.get("status", "PASS") not in {"NOT_VALID", "NOT_FOUND"} else 2

    if args.command == "validate-master-validation-matrix":
        try:
            report = evaluate_master_validation_matrix(
                args.matrix, Path.cwd(), target_tier=args.target_tier
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"Master validation matrix check failed ({type(exc).__name__}); "
                "matrix contents and local paths are not logged."
            )
        if args.output_json is not None:
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            args.output_json.write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if not report["missing_evidence_paths"] else 2

    if args.command == "plan-iec-dqe-repeat-study":
        result = plan_iec_dqe_repeat_study(IECDQERepeatStudyDesignConfig(
            study_id=args.study_id,
            target_absolute_correlation_ci_half_width=(
                args.target_correlation_half_width
            ),
            confidence_level=args.confidence_level,
            curve_count=args.curve_count,
            frequency_bins_per_curve=args.frequency_bins_per_curve,
            familywise_error_control=args.familywise_error_control,
            minimum_independent_blocks=args.minimum_blocks,
            maximum_independent_blocks=args.maximum_blocks,
        ))
        payload = result.to_dict()
        if args.output_json is not None:
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            args.output_json.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0 if result.estimable else 2

    if args.command == "create-iec-dqe-pilot-kit":
        try:
            result = create_iec_dqe_pilot_kit(
                args.study_id,
                args.output_dir,
                randomization_seed=args.randomization_seed,
                pilot_block_count=args.pilot_block_count,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE pilot kit creation failed ({type(exc).__name__}); "
                "study identifiers and paths are not logged."
            )
        print(json.dumps({
            "use": "research_only",
            "study_id": result["study_id"],
            "pilot_block_count": result["pilot_block_count"],
            "planned_acquisition_count": result["planned_acquisition_count"],
            "type_b_candidate_count": result["type_b_candidate_count"],
            "files": result["files"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.command == "assemble-iec-dqe-pilot-capture":
        try:
            result = assemble_iec_dqe_pilot_capture(
                args.kit_dir,
                args.output_manifest,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE pilot capture assembly failed ({type(exc).__name__}); "
                "study identifiers and paths are not logged."
            )
        print(json.dumps({
            "use": "research_only",
            "study_id": result["study_id"],
            "assembled_block_count": result["assembled_block_count"],
            "manifest_sha256": result["manifest_sha256"],
            "capture_provenance_file": result["capture_provenance_file"],
            "capture_provenance_sha256": result["capture_provenance_sha256"],
            "schema_version": result["schema_version"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.command == "preflight-iec-dqe-pilot":
        try:
            capture_provenance = verify_iec_dqe_pilot_capture_provenance(
                args.manifest,
                args.kit_dir,
            )
            manifest = load_iec_dqe_repeat_manifest(args.manifest)
            result = assess_iec_dqe_pilot_blocks(
                manifest.blocks,
                manifest.config,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE pilot preflight failed ({type(exc).__name__}); "
                "manifest contents and identifiers are not logged."
            )
        payload = result.to_dict()
        payload["input_manifest_sha256"] = manifest.input_manifest_sha256
        payload["capture_provenance"] = capture_provenance
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "use": "research_only",
            "study_id": result.study_id,
            "study_status": result.study_status,
            "submitted_block_count": result.submitted_block_count,
            "accepted_block_count": result.accepted_block_count,
            "quarantined_block_count": result.quarantined_block_count,
            "rejected_block_count": result.rejected_block_count,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "capture_provenance_sha256": capture_provenance["capture_provenance_sha256"],
            "artifacts": [args.output_json.name],
        }, indent=2, ensure_ascii=False))
        return 0 if result.study_status == "READY_FOR_PILOT_ANALYSIS" else 2

    if args.command == "analyze-iec-dqe-pilot-repeat-study":
        try:
            capture_provenance = verify_iec_dqe_pilot_capture_provenance(
                args.manifest,
                args.kit_dir,
            )
            manifest = load_iec_dqe_repeat_manifest(args.manifest)
            preflight = assess_iec_dqe_pilot_blocks(
                manifest.blocks,
                manifest.config,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE pilot analysis preflight failed ({type(exc).__name__}); "
                "manifest contents and identifiers are not logged."
            )
        args.output_dir.mkdir(parents=True, exist_ok=True)
        preflight_payload = preflight.to_dict()
        preflight_payload["input_manifest_sha256"] = manifest.input_manifest_sha256
        preflight_payload["capture_provenance"] = capture_provenance
        if preflight.study_status != "READY_FOR_PILOT_ANALYSIS":
            preflight_artifact = "iec_dqe_pilot_preflight.json"
            (args.output_dir / preflight_artifact).write_text(
                json.dumps(preflight_payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(json.dumps({
                "use": "research_only",
                "study_id": preflight.study_id,
                "study_status": preflight.study_status,
                "submitted_block_count": preflight.submitted_block_count,
                "accepted_block_count": preflight.accepted_block_count,
                "quarantined_block_count": preflight.quarantined_block_count,
                "rejected_block_count": preflight.rejected_block_count,
                "input_manifest_sha256": manifest.input_manifest_sha256,
                "artifacts": [preflight_artifact],
            }, indent=2, ensure_ascii=False))
            return 2
        try:
            result = analyze_iec_dqe_empirical_uncertainty(
                manifest.blocks,
                manifest.config,
            )
        except (ValueError, TypeError, FloatingPointError) as exc:
            parser.error(
                f"IEC DQE pilot empirical analysis failed ({type(exc).__name__}); "
                "manifest contents and identifiers are not logged."
            )
        artifact_name = "iec_dqe_empirical_uncertainty.json"
        payload = {
            "schema_version": 1,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "capture_provenance": capture_provenance,
            "pilot_preflight": preflight_payload,
            "analysis": result.to_dict(),
        }
        (args.output_dir / artifact_name).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "use": "research_only",
            "state": result.state.value,
            "qc_status": result.qc_report.status.value,
            "independent_block_count": result.independent_block_count,
            "monte_carlo_draws": result.monte_carlo_draws,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "capture_provenance_sha256": capture_provenance["capture_provenance_sha256"],
            "pilot_status": preflight.study_status,
            "artifacts": [artifact_name],
        }, indent=2, ensure_ascii=False))
        return 0 if result.state is IECEmpiricalUncertaintyState.ESTIMATED else 2

    if args.command == "analyze-iec-dqe-repeat-study":
        try:
            manifest = load_iec_dqe_repeat_manifest(args.manifest)
            result = analyze_iec_dqe_empirical_uncertainty(
                manifest.blocks,
                manifest.config,
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE repeat-study analysis failed ({type(exc).__name__}); "
                "manifest contents and identifiers are not logged."
            )
        args.output_dir.mkdir(parents=True, exist_ok=True)
        artifact_name = "iec_dqe_empirical_uncertainty.json"
        payload = {
            "schema_version": 1,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "analysis": result.to_dict(),
        }
        (args.output_dir / artifact_name).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "use": "research_only",
            "state": result.state.value,
            "qc_status": result.qc_report.status.value,
            "independent_block_count": result.independent_block_count,
            "monte_carlo_draws": result.monte_carlo_draws,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "artifacts": [artifact_name],
        }, indent=2, ensure_ascii=False))
        return 0 if result.state is IECEmpiricalUncertaintyState.ESTIMATED else 2

    if args.command == "build-iec-dqe-gum-budget-from-inventory":
        try:
            result = build_iec_dqe_gum_budget_manifest_from_inventory(
                args.kit_dir,
                args.repeat_manifest,
                args.type_a_analysis,
                args.design_plan,
                args.output_manifest,
                evaluation_reference=args.evaluation_reference,
                axis=args.axis,
                exposure_multiplier=args.exposure_multiplier,
                frequency_cycles_per_mm=args.frequency_cycles_per_mm,
                type_a_estimator=args.type_a_estimator,
                dependence_assessment_reference=args.dependence_assessment_reference,
                monte_carlo_draws=args.monte_carlo_draws,
                random_seed=args.random_seed,
                coverage_probability=args.coverage_probability,
                first_order_comparison_tolerance_percent=(
                    args.first_order_comparison_tolerance_percent
                ),
                monte_carlo_stability_tolerance_percent=(
                    args.monte_carlo_stability_tolerance_percent
                ),
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE GUM inventory build failed ({type(exc).__name__}); "
                "source identifiers and evidence contents are not logged."
            )
        print(json.dumps({
            "use": "research_only",
            "study_id": result["study_id"],
            "gum_manifest_sha256": result["gum_manifest_sha256"],
            "provenance_sidecar": result["provenance_sidecar"],
            "provenance_sha256": result["provenance_sha256"],
            "included_type_b_source_count": result["included_type_b_source_count"],
            "excluded_inventory_source_ids": result["excluded_inventory_source_ids"],
            "type_a_block_count": result["type_a_block_count"],
            "planned_independent_block_count": result["planned_independent_block_count"],
            "evaluation_point": result["evaluation_point"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.command == "analyze-iec-dqe-gum-budget":
        try:
            inventory_provenance = verify_iec_dqe_gum_inventory_provenance(
                args.manifest,
                args.inventory_provenance,
                kit_dir=args.kit_dir,
                repeat_manifest_path=args.repeat_manifest,
                type_a_analysis_path=args.type_a_analysis,
                design_plan_path=args.design_plan,
            )
            manifest = load_iec_dqe_gum_budget_manifest(
                args.manifest,
                type_a_result_path=args.type_a_analysis,
                design_plan_path=args.design_plan,
            )
            result = analyze_iec_dqe_gum_budget(manifest.config)
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"IEC DQE GUM budget analysis failed ({type(exc).__name__}); "
                "manifest contents and identifiers are not logged."
            )
        args.output_dir.mkdir(parents=True, exist_ok=True)
        artifact_name = "iec_dqe_gum_budget.json"
        payload = {
            "schema_version": manifest.schema_version,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "inventory_provenance": inventory_provenance,
            "analysis": result.to_dict(),
        }
        (args.output_dir / artifact_name).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "use": "research_only",
            "state": result.state.value,
            "qc_status": result.qc_report.status.value,
            "input_manifest_sha256": manifest.input_manifest_sha256,
            "inventory_provenance_sha256": inventory_provenance["inventory_provenance_sha256"],
            "artifacts": [artifact_name],
        }, indent=2, ensure_ascii=False))
        return 0 if result.state in (
            IECDQEGUMState.PILOT_ONLY,
            IECDQEGUMState.EVALUATED,
        ) else 2

    if args.command == "inspect":
        result = analyze_dicom_file(args.dicom_path, args.foreground_polarity)
        summary = result.to_summary()
        if args.output_dir is not None:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            if result.roi_candidate is not None:
                np.save(args.output_dir / "roi_candidate_mask.npy", result.roi_candidate.mask)
            (args.output_dir / "summary.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "intake" and args.intake_command == "verify-run":
        try:
            verification_report = verify_run(
                args.run_dir,
                source_dir=args.source_dir,
            )
            _write_json_atomic(args.output_json, verification_report)
        except (OSError, ValueError, TypeError) as exc:
            parser.error(
                f"Run verification failed ({type(exc).__name__}); artifact contents and paths are not logged."
            )
        print(json.dumps(verification_report, indent=2, ensure_ascii=False))
        if verification_report["verification_status"] in {"VERIFIED", "VERIFIED_WITH_WARNINGS"}:
            return 0
        if verification_report["verification_status"] == "FAILED":
            return 1
        return 2

    if args.command == "intake" and args.intake_command is None:
        if any(value is None for value in (
            args.input_dir, args.dataset_record, args.registry, args.output_dir
        )):
            parser.error(
                "intake requires --input-dir, --dataset-record, --registry and --output-dir."
            )
        secret = os.environ.get(args.identity_key_env)
        if secret is None or len(secret.encode("utf-8")) < 32:
            parser.error(f"Environment variable {args.identity_key_env} must contain at least 32 bytes.")
        try:
            record_data = json.loads(args.dataset_record.read_text(encoding="utf-8"))
            record = DatasetRecord.from_dict(record_data)
            result = analyze_dataset_directory(
                args.input_dir, record, secret.encode("utf-8"), args.registry
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(f"Intake failed ({type(exc).__name__}); identifiers and paths are not logged.")

        contract_bundle = None
        contract_bundle_error = None
        contract_failure = False
        if args.emit_contracts:
            try:
                contract_evidence: dict[str, bool] = {}
                contract_evidence_refs: list[dict[str, str]] = []
                if args.contract_evidence_json is not None:
                    evidence_payload = json.loads(
                        args.contract_evidence_json.read_text(encoding="utf-8")
                    )
                    if (
                        not isinstance(evidence_payload, dict)
                        or not set(evidence_payload).issubset({"evidence", "evidence_refs"})
                    ):
                        raise ValueError("CONTRACT_EVIDENCE_ROOT_INVALID")
                    contract_evidence = evidence_payload.get("evidence", {})
                    contract_evidence_refs = evidence_payload.get("evidence_refs", [])
                    if not isinstance(contract_evidence, dict) or not isinstance(contract_evidence_refs, list):
                        raise ValueError("CONTRACT_EVIDENCE_SHAPE_INVALID")
                    if any(type(value) is not bool for value in contract_evidence.values()):
                        raise ValueError("CONTRACT_EVIDENCE_GATES_MUST_BE_BOOLEAN")
                    if any(not isinstance(item, dict) for item in contract_evidence_refs):
                        raise ValueError("CONTRACT_EVIDENCE_REFERENCES_MUST_BE_OBJECTS")
                contract_bundle = build_contract_bundle(
                    record,
                    result,
                    evidence=contract_evidence,
                    evidence_refs=contract_evidence_refs,
                    identity_key_version=args.identity_key_version,
                    dataset_record_path=args.dataset_record,
                )
                contract_failure = contract_bundle["bundle_status"] != "PASS"
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
                contract_failure = True
                contract_bundle_error = type(exc).__name__

        args.output_dir.mkdir(parents=True, exist_ok=True)
        final_report_path = args.output_dir / "intake_report.json"
        # Invalidate a previous completion marker before replacing the run artifacts.
        final_report_path.unlink(missing_ok=True)
        pixel_artifact_paths, pixel_artifact_manifest = persist_pixel_representations(
            result.images,
            args.output_dir,
        )
        _write_json_atomic(args.output_dir / "dataset_manifest.json", result.manifest)
        _write_json_atomic(args.output_dir / "governance_report.json", result.governance)
        _write_json_atomic(args.output_dir / "dataset_validation.json", result.validation)
        _write_json_atomic(
            args.output_dir / "pixel_representation_manifest.json",
            pixel_artifact_manifest,
        )
        _write_json_atomic(
            args.output_dir / "scanner_registry.json",
            {
                "schema_version": "1.0",
                "scanner_profile_count": sum(
                    1 for profile in result.scanner_registry
                    if profile["scanner_profile_id"] is not None
                ),
                "unresolved_image_count": sum(
                    1 for profile in result.scanner_registry
                    if profile["scanner_profile_id"] is None
                ),
                "profiles": list(result.scanner_registry),
            },
        )

        dossier_directory = args.output_dir / "study_dossiers"
        dossier_directory.mkdir(parents=True, exist_ok=True)
        dossier_manifest_records = []
        dossier_artifacts = []
        for dossier in result.study_dossiers:
            filename = f"{dossier['dossier_id']}.json"
            relative_path = f"study_dossiers/{filename}"
            _write_json_atomic(dossier_directory / filename, dossier)
            dossier_artifacts.append(relative_path)
            dossier_manifest_records.append({
                "dossier_id": dossier["dossier_id"],
                "artifact": relative_path,
                "dossier_sha256": dossier["dossier_sha256"],
                "analysis_unit": dossier["analysis_unit"],
                "source_file_count": len(dossier["source_files"]),
                "image_count": len(dossier["images"]),
                "qc_status": dossier["qc"]["status"],
            })
        _write_json_atomic(
            args.output_dir / "study_dossiers_manifest.json",
            {
                "schema_version": "1.0",
                "dossier_count": len(dossier_manifest_records),
                "dossiers": dossier_manifest_records,
            },
        )

        contract_artifacts: list[str] = []
        contract_summary: dict[str, object] | None = None
        if args.emit_contracts:
            contract_root = args.output_dir / "contracts"
            if contract_root.is_symlink():
                raise ValueError("CONTRACT_OUTPUT_ROOT_MUST_NOT_BE_SYMLINK")
            contract_root.mkdir(parents=True, exist_ok=True)
            if contract_root.resolve().parent != args.output_dir.resolve():
                raise ValueError("CONTRACT_OUTPUT_ROOT_ESCAPES_INTAKE_DIRECTORY")
            report_relative = "contracts/validation_report.json"
            if contract_bundle is None:
                contract_validation_report = {
                    "status": "FAIL",
                    "contract_counts": {"dataset": 0, "image": 0, "task": 0},
                    "errors": [{
                        "code": "CONTRACT_BRIDGE_FAILED",
                        "error_type": contract_bundle_error or "UNKNOWN",
                    }],
                    "limitations": [
                        "No contract documents were written because the bridge failed before validation."
                    ],
                }
            else:
                contract_validation_report = contract_bundle["validation_report"]
            _write_json_atomic(contract_root / "validation_report.json", contract_validation_report)
            contract_artifact_records = [{
                "contract_type": "VALIDATION_REPORT",
                "path": report_relative,
                "sha256": hashlib.sha256(
                    (contract_root / "validation_report.json").read_bytes()
                ).hexdigest(),
            }]
            if contract_bundle is not None and contract_bundle["bundle_status"] == "PASS":
                contract_documents = [
                    ("DATASET", "contracts/dataset.json", contract_bundle["dataset_contract"])
                ]
                image_directory = contract_root / "images"
                task_directory = contract_root / "tasks"
                if image_directory.is_symlink() or task_directory.is_symlink():
                    raise ValueError("CONTRACT_OUTPUT_SUBDIRECTORY_MUST_NOT_BE_SYMLINK")
                image_directory.mkdir(parents=True, exist_ok=True)
                task_directory.mkdir(parents=True, exist_ok=True)
                for index, image_contract in enumerate(contract_bundle["image_contracts"], start=1):
                    contract_documents.append((
                        "IMAGE",
                        f"contracts/images/image-{index:06d}.json",
                        image_contract,
                    ))
                for index, task_contract in enumerate(contract_bundle["task_contracts"], start=1):
                    contract_documents.append((
                        "TASK",
                        f"contracts/tasks/task-{index:03d}.json",
                        task_contract,
                    ))
                for contract_type, relative_path, payload in contract_documents:
                    destination = args.output_dir / relative_path
                    if destination.is_symlink():
                        raise ValueError("CONTRACT_OUTPUT_FILE_MUST_NOT_BE_SYMLINK")
                    _write_json_atomic(destination, payload)
                    contract_artifact_records.append({
                        "contract_type": contract_type,
                        "path": relative_path,
                        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                    })
            bundle_manifest_payload = {
                "schema_version": "1.0",
                "bundle_status": "FAIL" if contract_failure else "PASS",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "validation_report_path": report_relative,
                "validation_report_sha256": contract_artifact_records[0]["sha256"],
                "contracts": contract_artifact_records[1:],
                "limitations": [
                    "A structural contract PASS does not grant rights or replace DatasetRecord/AIME admission.",
                    "Task compatibility and data eligibility remain governed by the canonical DataCatalog.",
                ],
            }
            bundle_manifest_payload["manifest_sha256"] = canonical_json_sha256(bundle_manifest_payload)
            bundle_manifest_path = contract_root / "bundle_manifest.json"
            if bundle_manifest_path.is_symlink():
                raise ValueError("CONTRACT_BUNDLE_MANIFEST_MUST_NOT_BE_SYMLINK")
            _write_json_atomic(bundle_manifest_path, bundle_manifest_payload)
            contract_artifacts = [
                item["path"] for item in contract_artifact_records
            ] + ["contracts/bundle_manifest.json"]
            contract_summary = {
                "status": bundle_manifest_payload["bundle_status"],
                "manifest_path": "contracts/bundle_manifest.json",
                "manifest_sha256": bundle_manifest_payload["manifest_sha256"],
                "contract_counts": contract_validation_report.get("contract_counts", {}),
            }

        artifacts = [
            "dataset_manifest.json",
            "governance_report.json",
            "dataset_validation.json",
            "pixel_representation_manifest.json",
            "scanner_registry.json",
            "study_dossiers_manifest.json",
            "research_output.json",
            *dossier_artifacts,
            *sorted(set(pixel_artifact_paths.values())),
            *contract_artifacts,
            "run_integrity_manifest.json",
            "intake_report.json",
        ]
        # Research output embeds the report's stable base payload. The final report
        # adds the sidecar hash and its own hash after the sidecar is created.
        report_base = {
            **result.intake_report,
            "artifacts": artifacts,
        }
        if contract_summary is not None:
            report_base["contract_bundle"] = contract_summary
        report_base.pop("report_sha256", None)
        report_base.pop("integrity_manifest_sha256", None)
        report_generated_utc = report_base.pop("generated_utc", None)
        research_payload = result.to_dict(pixel_artifact_paths)
        if contract_summary is not None:
            research_payload["contract_bundle"] = contract_summary
        research_payload["intake_report"] = report_base
        _write_json_atomic(args.output_dir / "research_output.json", research_payload)

        integrity_manifest = build_run_integrity_manifest(
            args.output_dir,
            artifacts,
            report_base,
        )
        _write_json_atomic(
            args.output_dir / "run_integrity_manifest.json",
            integrity_manifest,
        )
        final_intake_report = {
            **report_base,
            "generated_utc": report_generated_utc,
            "integrity_manifest_sha256": integrity_manifest["manifest_sha256"],
        }
        report_hash_payload = {
            key: value
            for key, value in final_intake_report.items()
            if key not in ("generated_utc", "report_sha256")
        }
        final_intake_report["report_sha256"] = canonical_json_sha256(report_hash_payload)
        # Preserve the pre-existing contract: research_output embeds the final
        # report verbatim. The integrity sidecar hashes the remaining research
        # payload separately because the report base is already anchored there.
        research_payload["intake_report"] = final_intake_report
        _write_json_atomic(args.output_dir / "research_output.json", research_payload)
        # The final report is written last and is the run-completion marker.
        _write_json_atomic(final_report_path, final_intake_report)
        print(json.dumps({
            "use": "research_only",
            "run_status": result.intake_report["run_status"],
            "admission_status": result.intake_report["admission_status"],
            "file_count": result.manifest["file_count"],
            "unique_content_count": result.manifest["unique_content_count"],
            "aime_images": len(result.images),
            "processing_status_counts": result.intake_report["file_processing_status_counts"],
            "study_dossiers": len(result.study_dossiers),
            "scanner_profiles": result.intake_report["scanner_class_count"],
            "scanner_unresolved_images": result.intake_report["scanner_unresolved_image_count"],
            "pixel_representation_artifacts": len(pixel_artifact_paths),
            "qc_status": result.qc_report.status.value,
            "contract_bundle_status": None if contract_summary is None else contract_summary["status"],
            "contract_bundle_manifest_sha256": None if contract_summary is None else contract_summary["manifest_sha256"],
            "report_sha256": final_intake_report["report_sha256"],
            "artifacts": artifacts,
        }, indent=2, ensure_ascii=False))
        return 2 if contract_failure else 0

    parser.print_help()
    return 0
