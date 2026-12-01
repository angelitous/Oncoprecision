#!/usr/bin/env python3
"""Fail-closed G0 acceptance and annotated Git tag creation."""
from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_CONTROLS = (
    "source_integrity", "static_extraction", "quarantine_persisted",
    "backup_physical_independence", "backup_content_integrity",
    "backup_git_bundle", "backup_restore_test", "backup_ejected",
    "sandbox_real", "sandbox_network_isolation", "sandbox_host_filesystem_isolation",
    "legacy_tests", "evidence_complete", "git_integrity",
)

def evaluate(controls: dict[str, bool], critical_failures: list[str] | None = None) -> dict[str, Any]:
    failures = list(critical_failures or [])
    missing = [key for key in REQUIRED_CONTROLS if key not in controls]
    incomplete = [key for key in REQUIRED_CONTROLS if key in controls and controls[key] is not True]
    gate = "FAIL" if failures else ("PASS" if not missing and not incomplete else "INCOMPLETE")
    return {
        "schema_version": "1.0", "created_utc": datetime.now(timezone.utc).isoformat(),
        "gate": gate, "controls": {key: controls.get(key) is True for key in REQUIRED_CONTROLS},
        "missing_controls": missing, "incomplete_controls": incomplete,
        "critical_failures": failures,
        "tag_creation_allowed": gate == "PASS",
    }

def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False
    )
    if check and result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "Git operation failed").strip())
    return result

def create_g0_tag(repo: Path, commit: str, acceptance: dict[str, Any]) -> dict[str, Any]:
    if acceptance.get("gate") != "PASS" or acceptance.get("tag_creation_allowed") is not True:
        return {"status": "BLOCKED", "reason": "G0_GATE_NOT_PASS"}
    repo = repo.resolve()
    branch = _git(repo, "branch", "--show-current").stdout.strip()
    if branch != "sprint/S0":
        return {"status": "BLOCKED", "reason": "WRONG_BRANCH"}
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if head != commit:
        return {"status": "BLOCKED", "reason": "COMMIT_CHANGED"}
    if _git(repo, "status", "--porcelain").stdout.strip():
        return {"status": "BLOCKED", "reason": "WORKTREE_NOT_CLEAN"}

    tag_ref = "refs/tags/G0"
    peeled_ref = "refs/tags/G0^{}"
    remote = _git(repo, "ls-remote", "--tags", "origin", tag_ref, peeled_ref, check=False)
    if remote.returncode:
        return {"status": "INCOMPLETE", "reason": "REMOTE_TAG_LOOKUP_FAILED"}
    remote_refs = {}
    for line in remote.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2:
            remote_refs[fields[1]] = fields[0]
    remote_peeled = remote_refs.get(peeled_ref)
    if remote_peeled and remote_peeled != commit:
        return {"status": "FAIL", "reason": "REMOTE_G0_TAG_POINTS_TO_DIFFERENT_COMMIT"}
    if tag_ref in remote_refs and not remote_peeled:
        return {"status": "FAIL", "reason": "REMOTE_G0_TAG_IS_NOT_ANNOTATED"}

    local = _git(repo, "rev-parse", "--verify", "refs/tags/G0^{commit}", check=False)
    if local.returncode == 0:
        if local.stdout.strip() != commit:
            return {"status": "FAIL", "reason": "LOCAL_G0_TAG_POINTS_TO_DIFFERENT_COMMIT"}
        tag_type = _git(repo, "cat-file", "-t", "refs/tags/G0").stdout.strip()
        if tag_type != "tag":
            return {"status": "FAIL", "reason": "LOCAL_G0_TAG_IS_NOT_ANNOTATED"}
    else:
        _git(repo, "tag", "-a", "G0", commit, "-m", f"OncoPrecision G0 sealed: {commit}")

    if not remote_peeled:
        pushed = _git(repo, "push", "origin", "refs/tags/G0", check=False)
        if pushed.returncode:
            return {"status": "INCOMPLETE", "reason": "REMOTE_TAG_PUSH_FAILED"}

    verified = _git(repo, "ls-remote", "--tags", "origin", tag_ref, peeled_ref, check=False)
    remote_refs = {}
    for line in verified.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2:
            remote_refs[fields[1]] = fields[0]
    if verified.returncode or remote_refs.get(peeled_ref) != commit or tag_ref not in remote_refs:
        return {"status": "INCOMPLETE", "reason": "REMOTE_TAG_VERIFICATION_FAILED"}
    return {
        "status": "PASS", "tag": "G0", "commit": commit,
        "remote_verified": True, "annotated": True,
        "created_utc": datetime.now(timezone.utc).isoformat(),
    }
