#!/usr/bin/env python3
"""Inspect the OncoPrecision multi-task dataset compatibility registry."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.compatibility import (
    TrainingCompatibilityError,
    evaluate_task_dataset_eligibility,
    load_compatibility_registry,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check task/dataset reference compatibility before preparing a training adapter."
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=Path("docs/research/registry/task_dataset_compatibility.json"),
    )
    parser.add_argument("--task", required=True)
    parser.add_argument("--dataset", required=True)
    parser.add_argument(
        "--evidence",
        type=Path,
        help="Optional JSON object with required gate IDs set to literal true.",
    )
    args = parser.parse_args(argv)

    try:
        registry = load_compatibility_registry(args.registry)
        evidence: dict[str, object] = {}
        if args.evidence is not None:
            loaded = json.loads(args.evidence.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise TrainingCompatibilityError("EVIDENCE_FILE_ROOT_NOT_OBJECT")
            evidence = loaded
        result = evaluate_task_dataset_eligibility(
            registry,
            task_id=args.task,
            dataset_id=args.dataset,
            evidence=evidence,
        )
    except TrainingCompatibilityError as exc:
        reason_code = str(exc)
    except OSError:
        reason_code = "INPUT_FILE_UNREADABLE"
    except json.JSONDecodeError:
        reason_code = "INPUT_JSON_INVALID"

    if "reason_code" in locals():
        print(
            json.dumps(
                {
                    "decision": "BLOCKED",
                    "reason_code": reason_code,
                    "message": "Task/dataset eligibility was not established; local paths and data contents are not logged.",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if result["decision"] == "READY_FOR_TASK_ADAPTER" else 2


if __name__ == "__main__":
    raise SystemExit(main())
