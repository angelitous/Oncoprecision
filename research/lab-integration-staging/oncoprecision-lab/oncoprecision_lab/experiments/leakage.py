from __future__ import annotations

from collections import defaultdict
from typing import Mapping

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.experiments.manifest import ExperimentManifest, split_hash
from oncoprecision_lab.foundation.enums import Severity, Split, UseRole
from oncoprecision_lab.foundation.errors import LeakageError
from oncoprecision_lab.foundation.findings import Finding


def audit_leakage(m: ExperimentManifest, snapshots: Mapping[str, DatasetSnapshot]) -> list[Finding]:
    """Evaluation data must never reach anything that learns. Checked at three levels: declared roles,
    patient/alias overlap inside each dataset, and identical files across datasets."""
    out: list[Finding] = []
    err = lambda code, msg: out.append(Finding(code, Severity.ERROR, msg))
    uses = {u.dataset_id: u for u in m.datasets}
    for o in m.optimization_inputs:
        u = uses.get(o.dataset_id)
        if u is None:
            err("UNDECLARED_DATASET", f"{o.kind} reads {o.dataset_id!r}, which the manifest does not declare")
        elif u.split_roles.get(o.split, UseRole.NOT_USED) is not UseRole.OPTIMIZATION:
            err("OPTIMIZATION_ON_SEALED_SPLIT",
                f"{o.kind} learns from {o.dataset_id}:{o.split.value}, role {u.split_roles.get(o.split, UseRole.NOT_USED).value}")
    for u in m.datasets:
        if u.split_roles.get(Split.TEST) is UseRole.OPTIMIZATION:
            err("TEST_SPLIT_OPTIMIZED", f"{u.dataset_id}: the TEST split has the OPTIMIZATION role")
    opt_hashes: dict[str, str] = {}
    eval_hashes: dict[str, str] = {}
    for u in m.datasets:
        snap = snapshots.get(u.dataset_id)
        if snap is None:
            err("SNAPSHOT_MISSING", f"no snapshot supplied for {u.dataset_id}")
            continue
        if split_hash(snap) != u.split_hash:
            err("SPLIT_CHANGED", f"{u.dataset_id}: split differs from the one frozen in the manifest")
        by_role: dict[UseRole, set[str]] = defaultdict(set)
        for pid, a in snap.splits.items():
            by_role[u.split_roles.get(a.split, UseRole.NOT_USED)].add(pid)
        shared = by_role[UseRole.OPTIMIZATION] & by_role[UseRole.EVALUATION_SEALED]
        if shared:
            err("PATIENT_IN_OPTIMIZATION_AND_EVALUATION", f"{u.dataset_id}: {sorted(shared)[:5]}")
        alias_roles: dict[str, set[UseRole]] = defaultdict(set)
        for pid, p in snap.patients.items():
            role = u.split_roles.get(snap.splits[pid].split, UseRole.NOT_USED) if pid in snap.splits else None
            if role is None:
                continue
            for src in (p.source_record_id, *p.alternate_source_ids):
                alias_roles[src].add(role)
        for src, roles in alias_roles.items():
            if {UseRole.OPTIMIZATION, UseRole.EVALUATION_SEALED} <= roles:
                err("ALIAS_IN_OPTIMIZATION_AND_EVALUATION", f"{u.dataset_id}: participant id {src!r}")
        for img in snap.images.values():
            if not img.file_sha256:
                continue
            role = u.split_roles.get(snap.split_of_image(img), UseRole.NOT_USED)
            if role is UseRole.OPTIMIZATION:
                opt_hashes.setdefault(img.file_sha256, f"{u.dataset_id}:{img.canonical_id}")
            elif role is UseRole.EVALUATION_SEALED:
                eval_hashes.setdefault(img.file_sha256, f"{u.dataset_id}:{img.canonical_id}")
    for h in set(opt_hashes) & set(eval_hashes):
        err("IDENTICAL_IMAGE_ACROSS_ROLES", f"{opt_hashes[h]} == {eval_hashes[h]}")
    return out


def assert_no_leakage(findings: list[Finding]) -> None:
    errors = [x for x in findings if x.severity in (Severity.ERROR, Severity.CRITICAL)]
    if errors:
        raise LeakageError(errors)
