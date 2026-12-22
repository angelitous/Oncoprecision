#!/usr/bin/env python3
"""PHASE 0 helper: run it INSIDE your real OncoPrecision repository.

    python scripts/phase0_inventory.py /path/to/repo --out PHASE0_INVENTORY.json [--run-tests]

It records what can be OBSERVED (git state, tree, names, tests) and marks everything else UNKNOWN.
Finding a name proves a file exists, not that the capability works: only --run-tests upgrades a
statement to VERIFIED, and only for what the test run covers. Never overwrites or modifies the repo."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "build", "dist"}
COMPONENTS = {
    "AIME / DICOM ingestion": r"aime|dicom_ingest|dicom",
    "Image QC": r"\bqc\b|image_qc|quality_control",
    "Anatomy": r"anatomy|breast_segment",
    "BCQE": r"bcqe",
    "FCM / pattern atlas": r"\bfcm\b|pattern_atlas|atlas",
    "NVCE": r"nvce",
    "MLLE": r"mlle",
    "Detector / FullFieldDetector": r"detector|froc|full_?field",
    "DetectorPort / ExternalSegmenterPort": r"DetectorPort|ExternalSegmenterPort",
    "Pathology / LBSCR": r"pathology|lbscr",
    "Experiment registry": r"experiment_?registry|registry",
    "Dataset adapters / ingestion": r"adapter|ingest",
    "Storage / bounded cache": r"cache|bounded|storage",
    "Compatibility / routing": r"compatib|routing",
}
INTEGRATION_DIRS = ["foundation", "canonical", "dataset_registry", "dataset_adapters", "ingestion", "domain_validation",
                    "compatibility", "integration", "evaluation", "experiments"]
DEF = re.compile(r"^\s*(?:class|def)\s+(\w+)", re.M)


def git(repo: Path, *args: str):
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def py_files(repo: Path):
    for p in repo.rglob("*.py"):
        if not (set(p.relative_to(repo).parts) & SKIP):
            yield p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("--out", type=Path, default=Path("PHASE0_INVENTORY.json"))
    ap.add_argument("--run-tests", action="store_true", help="run `python -m pytest -q` and record the real result")
    a = ap.parse_args()
    repo = a.repo.resolve()
    files = list(py_files(repo))
    names = {p: DEF.findall(p.read_text(encoding="utf-8", errors="ignore")) for p in files}
    status = git(repo, "status", "--porcelain")
    report = {
        "repository": {
            "path_is_git_repo": git(repo, "rev-parse", "--is-inside-work-tree") == "true",
            "branch": git(repo, "rev-parse", "--abbrev-ref", "HEAD"), "commit": git(repo, "rev-parse", "HEAD"),
            "uncommitted_changes": None if status is None else status.splitlines(),
            "classification": "OBSERVED" if status is not None else "UNKNOWN",
        },
        "reconciliation_doc": {"docs/REPO_RECONCILIATION.md": (repo / "docs/REPO_RECONCILIATION.md").is_file()},
        "top_level": sorted(p.name for p in repo.iterdir() if p.name not in SKIP),
        "python_files": len(files),
        "merge_collisions": sorted({str(p.relative_to(repo)) for p in repo.rglob("*") if p.is_dir()
                                    and p.name in INTEGRATION_DIRS and p.parent.name == "oncoprecision_lab"}),
        "components": [],
    }
    test_files = [p for p in files if p.name.startswith("test_") or p.parent.name == "tests"]
    for name, rx in COMPONENTS.items():
        pat = re.compile(rx, re.I)
        hits = [(p, [n for n in names[p] if pat.search(n)]) for p in files if pat.search(p.stem) or any(pat.search(n) for n in names[p])]
        hits = [(p, ns) for p, ns in hits if p not in test_files]
        tests = [str(p.relative_to(repo)) for p in test_files if pat.search(p.stem)]
        report["components"].append({
            "component_name": name,
            "current_location": [str(p.relative_to(repo)) for p, _ in hits[:5]],
            "existing_implementation": sorted({n for _, ns in hits for n in ns})[:8],
            "verified_capabilities": [],
            "missing_capabilities": "UNKNOWN: read the code; a missing name is not a missing capability",
            "dependencies": "UNKNOWN",
            "tests": tests[:5],
            "proposed_action": "reuse through an EnginePort wrapper" if hits else "UNKNOWN: confirm manually before building anything",
            "risk": "UNKNOWN",
            "classification": "OBSERVED" if hits else "UNKNOWN",
        })
    cfg = {"pytest.ini": (repo / "pytest.ini").is_file(), "pyproject.toml": (repo / "pyproject.toml").is_file(),
           "Makefile": (repo / "Makefile").is_file(), "package.json": (repo / "package.json").is_file()}
    report["tests"] = {"test_files": len(test_files), "test_functions": sum(
        len(re.findall(r"^\s*def test_", p.read_text(encoding="utf-8", errors="ignore"), re.M)) for p in test_files),
        "config_files_present": cfg, "run": None}
    if a.run_tests:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=repo, capture_output=True, text=True, timeout=1800)
        report["tests"]["run"] = {"command": "python -m pytest -q", "returncode": r.returncode,
                                  "tail": r.stdout.strip().splitlines()[-5:], "classification": "VERIFIED"}
    a.out.write_text(json.dumps(report, indent=2))
    found = sum(c["classification"] == "OBSERVED" for c in report["components"])
    print(f"wrote {a.out}: {found}/{len(COMPONENTS)} component families OBSERVED by name; "
          f"collisions with the integration layer: {report['merge_collisions'] or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
