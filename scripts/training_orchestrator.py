#!/usr/bin/env python3
"""Resolve a pathway task before invoking its task-specific runner."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import subprocess
import sys

from oncoprecision.training.orchestrator import (
    TrainingOrchestrationError,
    build_training_plan,
    list_training_adapters,
)
from oncoprecision.experiments.registry import ExperimentRegistry, ExperimentRegistryError
from oncoprecision.experiments.training_result import (
    TrainingResultAdapterError,
    record_training_result,
)


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Inspect the multi-pathway adapter registry or resolve a task/dataset "
            "against reference compatibility and AIME governance."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)

    catalog = commands.add_parser("catalog", help="List all pathway adapter implementation states.")
    catalog.add_argument("--repo-root", type=Path, default=repo_root)
    catalog.add_argument(
        "--compatibility-registry",
        type=Path,
        default=repo_root / "docs/research/registry/task_dataset_compatibility.json",
    )
    catalog.add_argument(
        "--adapter-registry",
        type=Path,
        default=repo_root / "docs/research/registry/training_adapter_registry.json",
    )

    plan = commands.add_parser("plan", help="Build a fail-closed task execution plan.")
    plan.add_argument("--task", required=True)
    plan.add_argument("--dataset", required=True)
    plan.add_argument("--repo-root", type=Path, default=repo_root)
    plan.add_argument(
        "--compatibility-registry",
        type=Path,
        default=repo_root / "docs/research/registry/task_dataset_compatibility.json",
    )
    plan.add_argument(
        "--adapter-registry",
        type=Path,
        default=repo_root / "docs/research/registry/training_adapter_registry.json",
    )
    plan.add_argument(
        "--dataset-record",
        type=Path,
        help="Accepted AIME DatasetRecord JSON for patient-image research tasks.",
    )
    plan.add_argument(
        "--evidence",
        type=Path,
        help="JSON object with required evidence-gate IDs set to literal true.",
    )

    run = commands.add_parser(
        "run",
        help=(
            "Preflight and dispatch an explicitly implemented task-specific research adapter. "
            "FCM also requires the same ONCOPRECISION_IDENTITY_KEY used during AIME intake."
        ),
    )
    run.add_argument("--task", required=True)
    run.add_argument("--dataset", required=True)
    run.add_argument("--repo-root", type=Path, default=repo_root)
    run.add_argument(
        "--compatibility-registry",
        type=Path,
        default=repo_root / "docs/research/registry/task_dataset_compatibility.json",
    )
    run.add_argument(
        "--adapter-registry",
        type=Path,
        default=repo_root / "docs/research/registry/training_adapter_registry.json",
    )
    run.add_argument("--data-root", type=Path, required=True)
    run.add_argument("--dataset-manifest", type=Path, required=True)
    run.add_argument("--dataset-record", type=Path, required=True)
    run.add_argument("--split-manifest", type=Path)
    run.add_argument(
        "--protocol",
        type=Path,
        help="FROZEN dataset-specific Research OS protocol required by density/detection Registry runs.",
    )
    run.add_argument("--device", help="Optional Torch device for ML task adapters.")
    run.add_argument("--output-dir", type=Path, required=True)
    run.add_argument("--evidence", type=Path, required=True)
    run.add_argument("--seed", type=int, default=20261214)
    run.add_argument("--image-size", type=int, default=512)
    run.add_argument("--batch-size", type=int, default=8)
    run.add_argument("--max-epochs", type=int, default=30)
    run.add_argument("--patience", type=int, default=7)
    run.add_argument("--learning-rate", type=float, default=0.001)
    run.add_argument("--weight-decay", type=float, default=0.0001)
    run.add_argument("--label-smoothing", type=float, default=0.03)
    run.add_argument("--bootstrap-draws", type=int, default=1000)
    run.add_argument("--samples-per-patient", type=int, default=64)
    run.add_argument("--max-iterations", type=int, default=150)
    run.add_argument("--stability-repeats", type=int, default=3)
    run.add_argument("--map-images-per-split", type=int, default=4)
    run.add_argument("--map-side", type=int, default=512)
    run.add_argument("--minimum-patients", type=int, default=20)
    run.add_argument("--inference-batch-pixels", type=int, default=200_000)
    run.add_argument("--image-batch-size", type=int, default=4)
    run.add_argument("--uncertain-threshold", type=float, default=0.80)
    cache_base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    default_resource_cache = (
        Path(cache_base).expanduser() if cache_base
        else Path.home() / ".cache"
    ) / "OncoPrecision" / "assets"
    run.add_argument("--resource-cache-dir", type=Path, default=default_resource_cache)
    run.add_argument("--resource-cache-max-gb", type=float, default=2.0)
    default_artifact_archive = default_resource_cache.parent / "artifacts"
    run.add_argument("--artifact-archive-dir", type=Path, default=default_artifact_archive,
                     help="External local immutable archive for validated model checkpoints.")
    run.add_argument("--remote-locator-db", type=Path,
                     help="Private Mammo-MX encrypted locator SQLite catalog; enables HTTP-range source mode.")
    run.add_argument("--remote-identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")
    run.add_argument("--remote-locator-key-env", default="ONCOPRECISION_LOCATOR_ENCRYPTION_KEY")
    run.add_argument("--minimum-free-gb", type=float, default=10.0)
    run.add_argument("--max-run-artifact-gb", type=float, default=50.0)
    run.add_argument("--experiment-id",
                     help="Optional active verified Experiment Registry ID for result registration.")
    run.add_argument("--experiment-registry", type=Path,
                     default=repo_root / ".oncoprecision" / "experiments.sqlite3")
    run.add_argument("--experiment-bundle", type=Path,
                     help="Exact pre-registered bundle bound to the active Experiment Registry run.")
    run.add_argument("--experiment-run-root", type=Path,
                     help="Existing active Registry run root; cohort outputs are written under it.")
    run.add_argument("--experiment-trust-store", type=Path,
                     help="Current executor trust store for E0.17 signed runs.")

    args = parser.parse_args(argv)
    try:
        if args.command == "catalog":
            result = list_training_adapters(
                compatibility_registry_path=args.compatibility_registry,
                adapter_registry_path=args.adapter_registry,
                repository_root=args.repo_root,
            )
            _print(result)
            return 0

        if args.command == "run":
            registry_arguments = (
                args.experiment_id,
                args.experiment_bundle,
                args.experiment_run_root,
            )
            if any(value is not None for value in registry_arguments) and not all(
                value is not None for value in registry_arguments
            ):
                raise TrainingOrchestrationError(
                    "REGISTRY_RESULT_BINDING_REQUIRES_EXPERIMENT_ID_BUNDLE_AND_RUN_ROOT"
                )
            registered_registry = None
            registered_run_root = None
            registered_output_relative = None
            registered_bundle_path = None
            frozen_split_path = args.split_manifest
            frozen_split_audit_path = None
            frozen_protocol_path = None
            if args.experiment_id is not None:
                if args.task not in {
                    "bcqe-unsupervised-composition",
                    "bcqe-reader-density-agreement",
                }:
                    raise TrainingOrchestrationError(
                        "REGISTRY_RESULT_ADAPTER_NOT_YET_ENABLED_FOR_THIS_TASK"
                    )
                registered_registry = ExperimentRegistry(args.experiment_registry)
                active_context = registered_registry.get_active_run_context(args.experiment_id)
                active_manifest = active_context["manifest"]
                if active_manifest.get("dataset_id") != args.dataset:
                    raise TrainingOrchestrationError("EXPERIMENT_REGISTRY_DATASET_MISMATCH")
                from oncoprecision.experiments.bundle import (
                    resolve_bundle_component_path,
                    sha256_file as bundle_file_sha256,
                )
                bundle_input_path = args.experiment_bundle.expanduser()
                if not bundle_input_path.is_absolute():
                    bundle_input_path = args.repo_root / bundle_input_path
                bundle_input_path = bundle_input_path.absolute()
                if bundle_input_path.is_symlink() or any(
                    parent.is_symlink() for parent in bundle_input_path.parents
                ):
                    raise TrainingOrchestrationError("EXPERIMENT_BUNDLE_SYMLINK_REJECTED")
                registered_bundle_path = bundle_input_path.resolve(strict=True)
                try:
                    registered_bundle_path.relative_to(args.repo_root.resolve(strict=True))
                except ValueError as exc:
                    raise TrainingOrchestrationError(
                        "EXPERIMENT_BUNDLE_OUTSIDE_REPOSITORY"
                    ) from exc
                bundle_digest = bundle_file_sha256(registered_bundle_path)
                if bundle_digest != active_context["bundle_receipt"].get("bundle_sha256"):
                    raise TrainingOrchestrationError("EXPERIMENT_BUNDLE_DIFFERS_FROM_ACTIVE_RECEIPT")
                frozen_protocol_path = resolve_bundle_component_path(
                    registered_bundle_path, args.repo_root, "protocol_snapshot_path"
                )
                frozen_split_path = resolve_bundle_component_path(
                    registered_bundle_path, args.repo_root, "split_manifest_path"
                )
                frozen_split_audit_path = resolve_bundle_component_path(
                    registered_bundle_path, args.repo_root, "split_audit_path"
                )
                if bundle_file_sha256(frozen_split_path) != active_manifest.get("split_manifest_sha256"):
                    raise TrainingOrchestrationError("FROZEN_SPLIT_HASH_DIFFERS_FROM_EXPERIMENT_MANIFEST")
                if bundle_file_sha256(frozen_split_audit_path) != active_manifest.get("split_audit_sha256"):
                    raise TrainingOrchestrationError("FROZEN_SPLIT_AUDIT_HASH_DIFFERS_FROM_EXPERIMENT_MANIFEST")
                if args.split_manifest is not None and (
                    args.split_manifest.expanduser().resolve(strict=True) != frozen_split_path.resolve(strict=True)
                ):
                    raise TrainingOrchestrationError("CLI_SPLIT_DIFFERS_FROM_VERIFIED_BUNDLE")
                frozen_config_path = resolve_bundle_component_path(
                    registered_bundle_path, args.repo_root, "config_path"
                )
                frozen_config = json.loads(frozen_config_path.read_text(encoding="utf-8"))
                if args.task == "bcqe-unsupervised-composition":
                    expected_configuration = __import__(
                        "oncoprecision.training.bcqe_fcm",
                        fromlist=["build_bcqe_fcm_configuration"],
                    ).build_bcqe_fcm_configuration(
                        seed=args.seed,
                        samples_per_patient=args.samples_per_patient,
                        max_iterations=args.max_iterations,
                        stability_repeats=args.stability_repeats,
                        inference_batch_pixels=args.inference_batch_pixels,
                        uncertain_threshold=args.uncertain_threshold,
                        map_images_per_split=args.map_images_per_split,
                        map_side=args.map_side,
                        minimum_patients=args.minimum_patients,
                        frozen_split=True,
                        image_batch_size=args.image_batch_size,
                    )
                    config_parameter_key = "bcqe_fcm"
                    expected_seeds = {"fcm": args.seed, "b1": args.seed + 1000}
                else:
                    expected_configuration = __import__(
                        "oncoprecision.training.density",
                        fromlist=["build_bcqe_density_configuration"],
                    ).build_bcqe_density_configuration(
                        image_size=args.image_size,
                        batch_size=args.batch_size,
                        max_epochs=args.max_epochs,
                        patience=args.patience,
                        learning_rate=args.learning_rate,
                        weight_decay=args.weight_decay,
                        label_smoothing=args.label_smoothing,
                        seed=args.seed,
                        bootstrap_draws=args.bootstrap_draws,
                    )
                    config_parameter_key = "bcqe_density"
                    expected_seeds = {
                        "python": args.seed,
                        "numpy": args.seed,
                        "torch": args.seed,
                        "bootstrap": args.seed + 1,
                    }
                if frozen_config.get("parameters", {}).get(config_parameter_key) != expected_configuration:
                    raise TrainingOrchestrationError("TASK_PARAMETERS_DIFFER_FROM_FROZEN_BUNDLE")
                if (
                    frozen_config.get("random_seeds") != expected_seeds
                    or active_manifest.get("random_seeds") != expected_seeds
                ):
                    raise TrainingOrchestrationError("BCQE_RANDOM_SEEDS_DIFFER_FROM_FROZEN_BUNDLE")
                current_environment = {
                    "python_version": platform.python_version(),
                    "platform": f"{sys.platform}-{platform.machine().lower()}",
                    "oncoprecision_version": __import__("oncoprecision").__version__,
                }
                if active_manifest.get("environment") != current_environment:
                    raise TrainingOrchestrationError("BCQE_RUNTIME_DIFFERS_FROM_FROZEN_EXPERIMENT")
                git_commit = subprocess.run(
                    ["git", "-C", str(args.repo_root.resolve()), "rev-parse", "HEAD"],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()
                git_tree = subprocess.run(
                    ["git", "-C", str(args.repo_root.resolve()), "rev-parse", "HEAD^{tree}"],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()
                dirty = subprocess.run(
                    ["git", "-C", str(args.repo_root.resolve()), "status", "--porcelain"],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()
                if dirty or git_commit != active_manifest.get("code_commit_sha") or git_tree != active_manifest.get("code_tree_sha"):
                    raise TrainingOrchestrationError("BCQE_CODE_TREE_DIFFERS_FROM_FROZEN_EXPERIMENT")
                dataset_input = json.loads(args.dataset_manifest.read_text(encoding="utf-8"))
                if dataset_input.get("manifest_sha256") != active_manifest.get("dataset_manifest_sha256"):
                    raise TrainingOrchestrationError("BCQE_DATASET_MANIFEST_DIFFERS_FROM_FROZEN_EXPERIMENT")
                registered_run_input = args.experiment_run_root.expanduser().absolute()
                if registered_run_input.is_symlink() or any(
                    parent.is_symlink() for parent in registered_run_input.parents
                ):
                    raise TrainingOrchestrationError("EXPERIMENT_RUN_ROOT_SYMLINK_REJECTED")
                registered_run_root = registered_run_input.resolve(strict=True)
                try:
                    registered_run_root.relative_to(args.repo_root.resolve(strict=True))
                except ValueError:
                    pass
                else:
                    raise TrainingOrchestrationError("EXPERIMENT_RUN_ROOT_MUST_BE_OUTSIDE_REPOSITORY")
                try:
                    registered_run_root.relative_to(args.data_root.expanduser().resolve(strict=True))
                except ValueError:
                    pass
                else:
                    raise TrainingOrchestrationError("EXPERIMENT_RUN_ROOT_MUST_BE_OUTSIDE_SOURCE_DATA")
                output_candidate = args.output_dir.expanduser().absolute()
                try:
                    registered_output_relative = output_candidate.resolve(strict=False).relative_to(
                        registered_run_root
                    )
                except ValueError as exc:
                    raise TrainingOrchestrationError(
                        "BCQE_OUTPUT_DIRECTORY_MUST_BE_INSIDE_EXPERIMENT_RUN_ROOT"
                    ) from exc
                if not registered_output_relative.parts:
                    raise TrainingOrchestrationError(
                        "BCQE_OUTPUT_DIRECTORY_MUST_BE_A_DEDICATED_RUN_SUBDIRECTORY"
                    )
                if registered_run_root.is_symlink() or any(
                    parent.is_symlink() for parent in registered_run_root.parents
                ):
                    raise TrainingOrchestrationError("EXPERIMENT_RUN_ROOT_SYMLINK_REJECTED")

            loaded = json.loads(args.evidence.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise TrainingOrchestrationError("EVIDENCE_FILE_ROOT_NOT_OBJECT")
            plan = build_training_plan(
                task_id=args.task,
                dataset_id=args.dataset,
                repository_root=args.repo_root,
                compatibility_registry_path=args.compatibility_registry,
                adapter_registry_path=args.adapter_registry,
                dataset_record_path=args.dataset_record,
                evidence=loaded,
            )
            if not plan["can_execute"]:
                _print({
                    "status": plan["status"],
                    "can_execute": False,
                    "preflight": plan,
                    "message": "The requested task has no fully eligible executable adapter.",
                })
                return 2

            if args.task == "bcqe-unsupervised-composition":
                if args.dataset != "mammo-mx-17740027":
                    raise TrainingOrchestrationError("FCM_ADAPTER_DATASET_MISMATCH")
                from oncoprecision.training.bcqe_fcm import run_bcqe_fcm
                disk_report_before = None
                disk_budget = None
                resource_cache = None
                remote_source = None
                if registered_registry is not None or args.remote_locator_db is not None:
                    from oncoprecision.datasets.streaming_assets import BoundedAssetCache
                    if not math.isfinite(args.resource_cache_max_gb) or args.resource_cache_max_gb <= 0:
                        raise TrainingOrchestrationError("COHORT_CACHE_CONFIGURATION_INVALID")
                    resource_cache = BoundedAssetCache(
                        args.resource_cache_dir,
                        max_bytes=int(args.resource_cache_max_gb * 1024**3),
                    )
                if registered_registry is not None:
                    from oncoprecision.training.autonomous import DiskBudgetManager
                    if args.minimum_free_gb <= 0 or args.max_run_artifact_gb <= 0:
                        raise TrainingOrchestrationError("COHORT_DISK_BUDGET_CONFIGURATION_INVALID")
                    disk_budget = DiskBudgetManager(
                        run_root=registered_run_root,
                        min_free_bytes=int(args.minimum_free_gb * 1024**3),
                        max_run_artifact_bytes=int(args.max_run_artifact_gb * 1024**3),
                    )
                    disk_report_before = disk_budget.ensure_capacity(resource_cache)
                if args.remote_locator_db is not None:
                    if frozen_split_path is None:
                        raise TrainingOrchestrationError("REMOTE_SOURCE_REQUIRES_FROZEN_PATIENT_SPLIT")
                    from oncoprecision.datasets.mammo_mx_remote import (
                        MammoMXRemoteAssetSource,
                        MammoMXRemoteLocatorCatalog,
                        decode_locator_key,
                    )
                    identity_secret = os.environ.get(args.remote_identity_key_env)
                    locator_secret = os.environ.get(args.remote_locator_key_env)
                    if identity_secret is None or len(identity_secret.encode("utf-8")) < 32:
                        raise TrainingOrchestrationError("REMOTE_IDENTITY_KEY_MISSING_OR_TOO_SHORT")
                    if not locator_secret:
                        raise TrainingOrchestrationError("REMOTE_LOCATOR_KEY_MISSING")
                    locator_catalog = MammoMXRemoteLocatorCatalog(
                        args.remote_locator_db,
                        identity_key=identity_secret.encode("utf-8"),
                        locator_encryption_key=decode_locator_key(locator_secret),
                    )
                    split_payload_for_source = json.loads(
                        frozen_split_path.expanduser().read_text(encoding="utf-8")
                    )
                    if not isinstance(split_payload_for_source, dict):
                        raise TrainingOrchestrationError("REMOTE_SPLIT_MANIFEST_ROOT_INVALID")
                    remote_source = MammoMXRemoteAssetSource(
                        catalog=locator_catalog,
                        cache=resource_cache,
                        split_manifest=split_payload_for_source,
                        split_manifest_sha256=(
                            active_manifest.get("split_manifest_sha256")
                            if registered_registry is not None else None
                        ),
                    )
                result = run_bcqe_fcm(
                    data_root=args.data_root,
                    dataset_manifest_path=args.dataset_manifest,
                    dataset_record_path=args.dataset_record,
                    output_dir=args.output_dir,
                    repository_root=args.repo_root,
                    registry_path=args.compatibility_registry,
                    seed=args.seed,
                    samples_per_patient=args.samples_per_patient,
                    max_iterations=args.max_iterations,
                    stability_repeats=args.stability_repeats,
                    inference_batch_pixels=args.inference_batch_pixels,
                    uncertain_threshold=args.uncertain_threshold,
                    map_images_per_split=args.map_images_per_split,
                    map_side=args.map_side,
                    minimum_patients=args.minimum_patients,
                    split_manifest_path=frozen_split_path,
                    split_audit_path=frozen_split_audit_path,
                    protocol_snapshot_path=frozen_protocol_path,
                    asset_cache=resource_cache,
                    image_batch_size=args.image_batch_size,
                    remote_source=remote_source,
                    evidence=loaded,
                )
                registration = None
                disk_report_after = None
                if registered_registry is not None:
                    disk_report_after = disk_budget.ensure_capacity(resource_cache)
                    task_run_manifest = (
                        registered_output_relative / "run_manifest.json"
                    ).as_posix()
                    registration = record_training_result(
                        registry=registered_registry,
                        experiment_id=args.experiment_id,
                        bundle_path=registered_bundle_path,
                        repository_root=args.repo_root,
                        run_root=registered_run_root,
                        run_manifest_path=task_run_manifest,
                        trust_store_path=args.experiment_trust_store,
                    )
                    if remote_source is not None:
                        remote_cache_purge = remote_source.purge_after_verified_result(registration)
                    else:
                        remote_cache_purge = None
                _print({
                    "preflight_status": plan["status"],
                    "execution": result,
                    "disk_budget_before": (
                        disk_report_before.__dict__ if disk_report_before is not None else None
                    ),
                    "disk_budget_after": (
                        disk_report_after.__dict__ if disk_report_after is not None else None
                    ),
                    "experiment_registration": registration,
                    "remote_cache_purge": remote_cache_purge if registered_registry is not None else None,
                })
                return 0
            if args.task == "bcqe-reader-density-agreement":
                if args.dataset != "mammo-mx-17740027":
                    raise TrainingOrchestrationError("DENSITY_ADAPTER_DATASET_MISMATCH")
                if args.split_manifest is None and registered_registry is None:
                    raise TrainingOrchestrationError("DENSITY_SPLIT_MANIFEST_REQUIRED")
                if registered_registry is not None and frozen_protocol_path is None:
                    raise TrainingOrchestrationError("DENSITY_FROZEN_PROTOCOL_REQUIRED")
                from oncoprecision.datasets.streaming_assets import BoundedAssetCache
                from oncoprecision.training.density import train_density_model
                from oncoprecision.training.autonomous import DiskBudgetManager

                remote_source = None
                resource_cache = None
                disk_budget = None
                disk_report_before = None
                if registered_registry is not None or args.remote_locator_db is not None:
                    if not math.isfinite(args.resource_cache_max_gb) or args.resource_cache_max_gb <= 0:
                        raise TrainingOrchestrationError("DENSITY_CACHE_CONFIGURATION_INVALID")
                    resource_cache = BoundedAssetCache(
                        args.resource_cache_dir,
                        max_bytes=int(args.resource_cache_max_gb * 1024**3),
                    )
                if registered_registry is not None:
                    if args.minimum_free_gb <= 0 or args.max_run_artifact_gb <= 0:
                        raise TrainingOrchestrationError("DENSITY_DISK_BUDGET_CONFIGURATION_INVALID")
                    disk_budget = DiskBudgetManager(
                        run_root=registered_run_root,
                        min_free_bytes=int(args.minimum_free_gb * 1024**3),
                        max_run_artifact_bytes=int(args.max_run_artifact_gb * 1024**3),
                    )
                    disk_report_before = disk_budget.ensure_capacity(resource_cache)
                if args.remote_locator_db is not None:
                    if frozen_split_path is None:
                        raise TrainingOrchestrationError("REMOTE_SOURCE_REQUIRES_FROZEN_PATIENT_SPLIT")
                    if registered_registry is None and args.protocol is None:
                        raise TrainingOrchestrationError("REMOTE_DENSITY_REQUIRES_FROZEN_PROTOCOL")
                    from oncoprecision.datasets.mammo_mx_remote import (
                        MammoMXRemoteAssetSource,
                        MammoMXRemoteLocatorCatalog,
                        decode_locator_key,
                    )
                    identity_secret = os.environ.get(args.remote_identity_key_env)
                    locator_secret = os.environ.get(args.remote_locator_key_env)
                    if identity_secret is None or len(identity_secret.encode("utf-8")) < 32:
                        raise TrainingOrchestrationError("REMOTE_IDENTITY_KEY_MISSING_OR_TOO_SHORT")
                    if not locator_secret:
                        raise TrainingOrchestrationError("REMOTE_LOCATOR_KEY_MISSING")
                    locator_catalog = MammoMXRemoteLocatorCatalog(
                        args.remote_locator_db,
                        identity_key=identity_secret.encode("utf-8"),
                        locator_encryption_key=decode_locator_key(locator_secret),
                    )
                    split_payload_for_source = json.loads(
                        frozen_split_path.expanduser().read_text(encoding="utf-8")
                    )
                    if not isinstance(split_payload_for_source, dict):
                        raise TrainingOrchestrationError("REMOTE_SPLIT_MANIFEST_ROOT_INVALID")
                    remote_source = MammoMXRemoteAssetSource(
                        catalog=locator_catalog,
                        cache=resource_cache,
                        split_manifest=split_payload_for_source,
                        split_manifest_sha256=(
                            active_manifest.get("split_manifest_sha256")
                            if registered_registry is not None else None
                        ),
                    )

                result = train_density_model(
                    data_root=args.data_root,
                    dataset_manifest_path=args.dataset_manifest,
                    split_manifest_path=frozen_split_path or args.split_manifest,
                    output_dir=args.output_dir,
                    repository_root=args.repo_root,
                    dataset_record_path=args.dataset_record,
                    evidence=loaded,
                    image_size=args.image_size,
                    batch_size=args.batch_size,
                    max_epochs=args.max_epochs,
                    patience=args.patience,
                    learning_rate=args.learning_rate,
                    weight_decay=args.weight_decay,
                    label_smoothing=args.label_smoothing,
                    seed=args.seed,
                    bootstrap_draws=args.bootstrap_draws,
                    remote_source=remote_source,
                    protocol_snapshot_path=frozen_protocol_path or args.protocol,
                    verified_split_manifest_sha256=(
                        active_manifest.get("split_manifest_sha256")
                        if registered_registry is not None else None
                    ),
                )
                registration = None
                checkpoint_archive_receipt = None
                remote_cache_purge = None
                disk_report_after = None
                if registered_registry is not None:
                    if resource_cache is not None:
                        disk_report_after = disk_budget.ensure_capacity(resource_cache)
                    from oncoprecision.storage.artifacts import LocalArtifactArchive
                    archive = LocalArtifactArchive(
                        object_root=args.artifact_archive_dir / "objects",
                        catalog_path=args.artifact_archive_dir / "catalog.sqlite3",
                    )
                    run_context = registered_registry.get_active_run_context(args.experiment_id)
                    registry_run_id = str(run_context["start_receipt"]["run_id"])
                    task_output_dir = Path(result["output_dir"]).resolve(strict=True)
                    checkpoint_path = task_output_dir / "best_model.pt"
                    run_manifest_path = task_output_dir / "run_manifest.json"
                    run_manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
                    protocol_digest = run_manifest.get("protocol_sha256")
                    if not isinstance(protocol_digest, str) or len(protocol_digest) != 64:
                        raise TrainingOrchestrationError("DENSITY_PROTOCOL_HASH_MISSING_FROM_RUN")
                    checkpoint_record = archive.put_checkpoint(
                        checkpoint_path,
                        experiment_id=args.experiment_id,
                        run_id=registry_run_id,
                        model_version="BCQECNN-4stage-global-average-v1",
                        selected=True,
                        metadata={
                            "checkpoint_role": "BEST_VALIDATION_CHECKPOINT",
                            "selection_reason": "Minimum validation cross-entropy loss under frozen patience policy.",
                            "epoch": int(result["best_epoch"]),
                            "selection_metric": float(run_manifest["best_validation_loss"]),
                            "selection_direction": "MINIMIZE",
                            "config_sha256": str(run_manifest["configuration_sha256"]),
                            "protocol_sha256": protocol_digest,
                            "split_manifest_sha256": str(run_manifest["split_manifest_sha256"]),
                        },
                    )
                    checkpoint_archive_receipt = {
                        "schema_version": "1.0",
                        "artifact_id": checkpoint_record.artifact_id,
                        "experiment_id": checkpoint_record.experiment_id,
                        "registry_run_id": checkpoint_record.run_id,
                        "artifact_kind": checkpoint_record.artifact_kind,
                        "retention_class": checkpoint_record.retention_class,
                        "object_id": checkpoint_record.object_reference.object_id,
                        "sha256": checkpoint_record.object_reference.sha256,
                        "byte_size": checkpoint_record.object_reference.byte_size,
                        "model_version": "BCQECNN-4stage-global-average-v1",
                    }
                    receipt_path = task_output_dir / "selected_checkpoint_archive.json"
                    receipt_path.write_text(
                        json.dumps(checkpoint_archive_receipt, sort_keys=True, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    run_manifest["artifacts"].append({
                        "path": "selected_checkpoint_archive.json",
                        "sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
                        "byte_size": receipt_path.stat().st_size,
                    })
                    run_manifest.pop("run_manifest_sha256", None)
                    from oncoprecision.experiments.registry import canonical_sha256
                    run_manifest["run_manifest_sha256"] = canonical_sha256(run_manifest)
                    run_manifest_path.write_text(
                        json.dumps(run_manifest, sort_keys=True, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    result["run_manifest_sha256"] = run_manifest["run_manifest_sha256"]
                    task_run_manifest = (
                        registered_output_relative / "run_manifest.json"
                    ).as_posix()
                    registration = record_training_result(
                        registry=registered_registry,
                        experiment_id=args.experiment_id,
                        bundle_path=registered_bundle_path,
                        repository_root=args.repo_root,
                        run_root=registered_run_root,
                        run_manifest_path=task_run_manifest,
                        trust_store_path=args.experiment_trust_store,
                    )
                    if remote_source is not None:
                        remote_cache_purge = remote_source.purge_after_verified_result(registration)
                _print({
                    "preflight_status": plan["status"],
                    "execution": result,
                    "disk_budget_before": (
                        disk_report_before.__dict__ if disk_report_before is not None else None
                    ),
                    "disk_budget_after": (
                        disk_report_after.__dict__ if disk_report_after is not None else None
                    ),
                    "experiment_registration": registration,
                    "selected_checkpoint_archive": checkpoint_archive_receipt,
                    "remote_cache_purge": remote_cache_purge,
                })
                return 0
            if args.task == "detection-lesion-localization":
                if args.split_manifest is None:
                    raise TrainingOrchestrationError("DETECTION_SPLIT_MANIFEST_REQUIRED")
                if args.protocol is None:
                    raise TrainingOrchestrationError("DETECTION_FROZEN_PROTOCOL_REQUIRED")
                from oncoprecision.training.detection import train_spatial_detector
                result = train_spatial_detector(
                    data_root=args.data_root,
                    spatial_manifest_path=args.dataset_manifest,
                    split_manifest_path=args.split_manifest,
                    dataset_record_path=args.dataset_record,
                    protocol_path=args.protocol,
                    output_dir=args.output_dir,
                    repository_root=args.repo_root,
                    device_name=args.device,
                )
                _print({"preflight_status": plan["status"], "execution": result})
                return 0

            mask_tasks = {
                "roi-anatomy-segmentation",
                "bcqe-supervised-tissue-segmentation",
                "lesion-segmentation",
            }
            if args.task in mask_tasks:
                if args.split_manifest is None:
                    raise TrainingOrchestrationError("MASK_SPLIT_MANIFEST_REQUIRED")
                if args.protocol is None:
                    raise TrainingOrchestrationError("MASK_FROZEN_PROTOCOL_REQUIRED")
                from oncoprecision.training.segmentation import train_mask_unet
                result = train_mask_unet(
                    data_root=args.data_root,
                    mask_manifest_path=args.dataset_manifest,
                    split_manifest_path=args.split_manifest,
                    dataset_record_path=args.dataset_record,
                    protocol_path=args.protocol,
                    output_dir=args.output_dir,
                    repository_root=args.repo_root,
                    device_name=args.device,
                )
                _print({"preflight_status": plan["status"], "execution": result})
                return 0

            raise TrainingOrchestrationError("TASK_HAS_NO_DIRECT_EXECUTION_DISPATCH")

        evidence: dict[str, object] = {}
        if args.evidence is not None:
            loaded = json.loads(args.evidence.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise TrainingOrchestrationError("EVIDENCE_FILE_ROOT_NOT_OBJECT")
            evidence = loaded
        result = build_training_plan(
            task_id=args.task,
            dataset_id=args.dataset,
            repository_root=args.repo_root,
            compatibility_registry_path=args.compatibility_registry,
            adapter_registry_path=args.adapter_registry,
            dataset_record_path=args.dataset_record,
            evidence=evidence,
        )
    except (ExperimentRegistryError, TrainingResultAdapterError) as exc:
        _print({
            "status": "BLOCKED",
            "reason_code": str(exc),
            "message": "The active verified experiment could not register the task run; the Registry remains non-completed.",
        })
        return 2
    except TrainingOrchestrationError as exc:
        _print({
            "status": "BLOCKED",
            "reason_code": str(exc),
            "message": "No task adapter was selected; local paths and data contents are not logged.",
        })
        return 2
    except (OSError, ValueError, TypeError, RuntimeError, json.JSONDecodeError) as exc:
        _print({
            "status": "BLOCKED",
            "reason_code": type(exc).__name__,
            "message": "Training preflight could not complete; local paths and data contents are not logged.",
        })
        return 2

    _print(result)
    return 0 if result["can_execute"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
