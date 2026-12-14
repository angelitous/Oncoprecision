#!/usr/bin/env python3
"""Resolve a pathway task before invoking its task-specific runner."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from oncoprecision.training.orchestrator import (
    TrainingOrchestrationError,
    build_training_plan,
    list_training_adapters,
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
        help="FROZEN dataset-specific Research OS protocol required by the detection trainer.",
    )
    run.add_argument("--device", help="Optional Torch device for ML task adapters.")
    run.add_argument(
        "--experiment-id",
        help="Optional active Experiment Registry ID for automatic verified result registration.",
    )
    run.add_argument("--experiment-bundle", type=Path)
    run.add_argument("--experiment-registry", type=Path)
    run.add_argument("--trust-store", type=Path)
    run.add_argument("--result-report", default="result-report.json")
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
                    map_images_per_split=args.map_images_per_split,
                    map_side=args.map_side,
                    minimum_patients=args.minimum_patients,
                )
                _print({"preflight_status": plan["status"], "execution": result})
                return 0
            if args.task == "bcqe-reader-density-agreement":
                if args.dataset != "mammo-mx-17740027":
                    raise TrainingOrchestrationError("DENSITY_ADAPTER_DATASET_MISMATCH")
                if args.split_manifest is None:
                    raise TrainingOrchestrationError("DENSITY_SPLIT_MANIFEST_REQUIRED")
                from oncoprecision.training.density import train_density_model
                result = train_density_model(
                    data_root=args.data_root,
                    dataset_manifest_path=args.dataset_manifest,
                    split_manifest_path=args.split_manifest,
                    output_dir=args.output_dir,
                    repository_root=args.repo_root,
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
                _print({"preflight_status": plan["status"], "execution": result})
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
                    experiment_id=args.experiment_id,
                    experiment_bundle_path=args.experiment_bundle,
                    experiment_registry_path=args.experiment_registry,
                    experiment_trust_store_path=args.trust_store,
                    result_report_path=args.result_report,
                )
                _print({"preflight_status": plan["status"], "execution": result})
                registry_result = result.get("experiment_registry_registration")
                return 2 if isinstance(registry_result, dict) and registry_result.get("status") == "REGISTRATION_FAILED" else 0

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
