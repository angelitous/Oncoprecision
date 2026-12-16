#!/usr/bin/env python3
"""Plan or sequentially execute the task-specific dataset campaign."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from oncoprecision.training.campaign import (
    DatasetCampaignError,
    execute_dataset_campaign,
    plan_dataset_campaign,
)


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate every registered dataset/task pair and, when explicitly requested, "
            "dispatch eligible task-specific training jobs sequentially."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)

    for name in ("plan", "run"):
        command = commands.add_parser(
            name,
            help=(
                "Build a full fail-closed eligibility report."
                if name == "plan"
                else "Execute only eligible, configured jobs one at a time."
            ),
        )
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--repo-root", type=Path, default=repository_root)
        command.add_argument("--output-json", type=Path, required=True)
        command.add_argument(
            "--allow-exploratory",
            action="store_true",
            help="Explicitly permit exploratory BCQE FCM jobs; these are not supervised tissue masks.",
        )
        if name == "run":
            command.add_argument(
                "--timeout-seconds",
                type=int,
                help="Optional per-task timeout; omitted means no automatic time cutoff.",
            )

    args = parser.parse_args(argv)
    if args.command == "plan":
        try:
            result = plan_dataset_campaign(
                campaign_path=args.config,
                repository_root=args.repo_root,
                allow_exploratory=args.allow_exploratory,
            )
            output = Path(args.output_json).expanduser()
            if not output.is_absolute():
                output = args.config.expanduser().resolve(strict=True).parent / output
            output = output.absolute()
            root = args.repo_root.expanduser().resolve(strict=True)
            if output == root or root in output.parents:
                raise DatasetCampaignError("CAMPAIGN_REPORT_INSIDE_REPOSITORY")
            if output.exists() or output.is_symlink():
                raise DatasetCampaignError("CAMPAIGN_REPORT_ALREADY_EXISTS")
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_name("." + output.name + ".tmp")
            temporary.write_text(
                json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            temporary.replace(output)
            result["report_path_written"] = True
            result["plan_status"] = "PLANNED"
            _print(result)
            return 0
        except (DatasetCampaignError, OSError, ValueError, TypeError) as exc:
            _print({
                "campaign_status": "BLOCKED",
                "reason_code": str(exc) if isinstance(exc, DatasetCampaignError) else type(exc).__name__,
            })
            return 2

    if args.timeout_seconds is not None and args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be greater than zero.")
    try:
        result, exit_code = execute_dataset_campaign(
            campaign_path=args.config,
            repository_root=args.repo_root,
            output_json=args.output_json,
            allow_exploratory=args.allow_exploratory,
            timeout_seconds=args.timeout_seconds,
        )
        _print(result)
        return exit_code
    except (DatasetCampaignError, OSError, ValueError, TypeError) as exc:
        _print({
            "campaign_status": "BLOCKED",
            "reason_code": str(exc) if isinstance(exc, DatasetCampaignError) else type(exc).__name__,
        })
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
