#!/usr/bin/env python3
"""Resolve a pathway task before invoking its task-specific runner."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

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
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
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
