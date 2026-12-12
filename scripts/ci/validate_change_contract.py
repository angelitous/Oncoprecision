"""PR change-traceability and repository artifact guard."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
from typing import Iterable


REQUIRED_SOURCE_CHANGE_PATHS = (
    "docs/STATE.md",
    "docs/architecture/MASTER_PIPELINE_AND_PHASES.md",
    "docs/validation/master_validation_matrix.json",
)
FORBIDDEN_SUFFIXES = {
    ".dcm", ".dicom", ".ima", ".pt", ".pth", ".ckpt", ".onnx",
    ".npy", ".npz", ".pem", ".key",
}
SOURCE_PREFIXES = ("src/oncoprecision/", "scripts/")


def validate_changed_paths(changed_paths: Iterable[str]) -> list[str]:
    paths = {Path(item.replace("\\", "/")).as_posix() for item in changed_paths}
    violations: list[str] = []

    forbidden = sorted(
        path for path in paths if Path(path).suffix.lower() in FORBIDDEN_SUFFIXES
    )
    for path in forbidden:
        violations.append(
            f"Forbidden data/weight/secret artifact is included in the PR: {path}"
        )

    source_changes = {
        path for path in paths
        if path.startswith(SOURCE_PREFIXES) and path.endswith(".py")
    }
    if source_changes:
        if not any(path.startswith("tests/") and path.endswith(".py") for path in paths):
            violations.append("Source changes require at least one relevant Python test change.")
        for required in REQUIRED_SOURCE_CHANGE_PATHS:
            if required not in paths:
                violations.append(f"Source changes require updating {required} in the same PR.")

    if "pyproject.toml" in paths:
        has_adr = any(
            path.startswith("docs/decisions/ADR-") and path.endswith(".md")
            for path in paths
        )
        if not has_adr:
            violations.append(
                "Dependency/build-system changes in pyproject.toml require an ADR in the same PR."
            )

    return violations


def changed_paths_from_git(base: str, head: str) -> list[str]:
    if not base or not head:
        raise ValueError("Both base and head commits are required.")
    result = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=ACMR", f"{base}...{head}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Base commit SHA from the pull request.")
    parser.add_argument("--head", required=True, help="Head commit SHA from the pull request.")
    args = parser.parse_args()

    try:
        paths = changed_paths_from_git(args.base, args.head)
        violations = validate_changed_paths(paths)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Change-contract check failed ({type(exc).__name__}).", file=sys.stderr)
        return 2

    print(f"Inspected {len(paths)} changed repository paths.")
    if violations:
        for violation in violations:
            print(f"ERROR: {violation}", file=sys.stderr)
        return 1
    print("PR change traceability and repository artifact policy passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
