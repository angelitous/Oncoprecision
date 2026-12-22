from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from oncoprecision_lab.dataset_registry.manifests import DatasetManifest, DatasetSourceProfile, FileEntry
from oncoprecision_lab.foundation.enums import EvidenceClass
from oncoprecision_lab.foundation.hashing import sha256_file


@dataclass(frozen=True)
class ManifestIssue:
    code: str      # MISSING_FILE | SIZE_MISMATCH | HASH_MISMATCH
    path: str
    detail: str = ""


def build_file_manifest(root: Path, dataset_id: str, release: str,
                        ignore_suffixes: Iterable[str] = (".tmp", ".part")) -> DatasetManifest:
    root = Path(root)
    entries = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix not in set(ignore_suffixes):
            entries.append(FileEntry(path=p.relative_to(root).as_posix(), size=p.stat().st_size,
                                     sha256=sha256_file(p)))
    return DatasetManifest(dataset_id=dataset_id, release=release, files=tuple(entries))


def verify_manifest(manifest: DatasetManifest, root: Path, rehash: bool = True) -> list[ManifestIssue]:
    root = Path(root)
    issues: list[ManifestIssue] = []
    for f in manifest.files:
        p = root / f.path
        if not p.is_file():
            issues.append(ManifestIssue("MISSING_FILE", f.path))
            continue
        if p.stat().st_size != f.size:
            issues.append(ManifestIssue("SIZE_MISMATCH", f.path, f"{p.stat().st_size} != {f.size}"))
        elif rehash and sha256_file(p) != f.sha256:
            issues.append(ManifestIssue("HASH_MISMATCH", f.path))
    return issues


def build_inventory(entries: Iterable[tuple[DatasetSourceProfile, Optional[DatasetManifest], Optional[dict]]]) -> dict:
    """DATASET_INVENTORY.json: one row per dataset. Only observed manifests count as OBSERVED."""
    rows = []
    for profile, manifest, snapshot_summary in entries:
        rows.append({
            "dataset_id": profile.dataset_id,
            "profile_status": profile.profile_status.value,
            "reference_releases": list(profile.reference_releases),
            "profile_claims_class": EvidenceClass.PROPOSED.value,
            "manifest": None if manifest is None else {
                "release": manifest.release, "n_files": len(manifest.files),
                "total_bytes": manifest.total_bytes, "manifest_hash": manifest.manifest_hash},
            "manifest_class": (EvidenceClass.OBSERVED if manifest else EvidenceClass.UNKNOWN).value,
            "snapshot_summary": snapshot_summary,
        })
    return {"inventory_version": 1, "datasets": rows}
