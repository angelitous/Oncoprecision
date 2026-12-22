from __future__ import annotations

from typing import Optional

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.dataset_adapters.base import DatasetAdapter
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest


def attach_manifest_hashes(snap: DatasetSnapshot, manifest: DatasetManifest) -> int:
    """Fill ImageRecord.file_sha256 from the observed manifest when the source did not provide one.
    A hash the source DID provide is left untouched so a mismatch stays detectable."""
    by_path = manifest.by_path
    updates = {cid: by_path[img.original_file].sha256 for cid, img in snap.images.items()
               if img.file_sha256 is None and img.original_file in by_path}
    snap.replace_image_hashes(updates)
    return len(updates)


def ingest(adapter: DatasetAdapter, manifest: Optional[DatasetManifest] = None) -> DatasetSnapshot:
    snap = adapter.build_snapshot()
    if manifest is not None:
        attach_manifest_hashes(snap, manifest)
    return snap
