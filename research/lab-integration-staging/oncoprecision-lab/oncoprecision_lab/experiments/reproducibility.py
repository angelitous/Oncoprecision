from __future__ import annotations

import re
from pathlib import Path
from typing import Mapping, Optional

from oncoprecision_lab.experiments.manifest import ExperimentManifest
from oncoprecision_lab.foundation.enums import CodeState, Severity, Task
from oncoprecision_lab.foundation.errors import ReproducibilityError
from oncoprecision_lab.foundation.findings import Finding
from oncoprecision_lab.foundation.hashing import sha256_file, sha256_text
from oncoprecision_lab.compatibility.restrictions import config_hash

_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
_BAD = {"", "unknown", "none", "null", "latest"}
EVALUATION_TASKS = {Task.DETECTION_EVAL, Task.SEGMENTATION_VALIDATION, Task.ASSOCIATION_EVAL, Task.PATHOLOGY_CONCORDANCE}


def derive_seed(base_seed: int, name: str) -> int:
    """Independent, reproducible seed per component."""
    return int(sha256_text(f"{base_seed}:{name}")[:8], 16)


def audit_manifest(m: ExperimentManifest, *, current_manifest_hashes: Optional[Mapping[tuple[str, str], str]] = None,
                   checkpoint_paths: Optional[Mapping[str, Path]] = None) -> list[Finding]:
    f: list[Finding] = []
    err = lambda code, msg: f.append(Finding(code, Severity.ERROR, msg))
    if not _COMMIT.match(m.code_commit or ""):
        err("NO_CODE_COMMIT", "code_commit must be a git commit hash")
    if m.code_state is not CodeState.CLEAN:
        err("CODE_NOT_CLEAN", f"code state is {m.code_state.value}; results cannot be tied to a commit")
    for label, versions in (("engine", m.engine_versions), ("preprocessing", m.preprocessing_versions)):
        if not versions or any(str(v).strip().lower() in _BAD for v in versions.values()):
            err(f"{label.upper()}_VERSIONS_MISSING", f"every {label} needs an explicit version")
    if config_hash(m.config) != m.config_hash:
        err("CONFIG_HASH_MISMATCH", "config does not match its recorded hash")
    if not m.seeds:
        err("NO_SEEDS", "random seeds were not recorded")
    if not m.decision_hashes:
        err("NO_COMPATIBILITY_DECISION", "no compatibility decision authorizes this experiment")
    evaluates = bool(set(m.tasks) & EVALUATION_TASKS)
    if evaluates and (m.evaluation_protocol is None or not m.evaluation_protocol.protocol_hash):
        err("NO_EVALUATION_PROTOCOL", "an experiment that evaluates needs a frozen protocol hash")
    ids = {u.dataset_id for u in m.datasets}
    for a in m.artifacts:
        if not a.source_dataset_ids or not set(a.source_dataset_ids) <= ids:
            err("ARTIFACT_PROVENANCE", f"artifact {a.name!r} has missing or undeclared source datasets")
    if current_manifest_hashes is not None:
        for u in m.datasets:
            if current_manifest_hashes.get((u.dataset_id, u.release)) != u.manifest_hash:
                err("DATASET_CHANGED", f"{u.dataset_id}/{u.release} differs from the frozen manifest")
    for a in (x for x in m.artifacts if x.kind == "checkpoint"):
        if checkpoint_paths is None:
            f.append(Finding("CHECKPOINT_NOT_CHECKED", Severity.WARNING, f"checkpoint {a.name!r} was not re-hashed"))
        elif a.name not in checkpoint_paths or not Path(checkpoint_paths[a.name]).is_file():
            err("CHECKPOINT_MISSING", f"checkpoint {a.name!r} not found")
        elif sha256_file(Path(checkpoint_paths[a.name])) != a.sha256:
            err("CHECKPOINT_CORRUPT", f"checkpoint {a.name!r} does not match its recorded hash")
    return f


def assert_reproducible(findings: list[Finding]) -> None:
    errors = [x for x in findings if x.severity in (Severity.ERROR, Severity.CRITICAL)]
    if errors:
        raise ReproducibilityError("; ".join(f"{x.code}: {x.message}" for x in errors))
