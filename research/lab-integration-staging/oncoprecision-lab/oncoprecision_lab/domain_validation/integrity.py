from __future__ import annotations

from pathlib import Path
from typing import Optional

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.dataset_registry.inventory import verify_manifest
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import Check, EvidenceStatus, Severity

_REFERENCE_CODES = {"DUPLICATE_SOURCE_RECORD", "ORPHAN_ANNOTATION", "ORPHAN_LABEL", "BROKEN_REFERENCE",
                    "MISSING_IMAGE_ID", "MISSING_FILE", "XML_PARSE_ERROR"}


def check_file_integrity(snap: DatasetSnapshot, manifest: Optional[DatasetManifest], root: Optional[Path]):
    method = "domain_validation.integrity.file_hashes@0.1"
    if manifest is None:
        return evidence(Check.FILE_INTEGRITY, snap, EvidenceStatus.NOT_VERIFIED, "no manifest supplied", method=method)
    if manifest.dataset_id != snap.dataset_id or manifest.release != snap.release:
        return evidence(Check.FILE_INTEGRITY, snap, EvidenceStatus.FAILED,
                        "manifest belongs to another dataset/release", method=method, n_checked=1, n_failed=1,
                        details={"manifest": [manifest.dataset_id, manifest.release]})
    if root is None:
        return evidence(Check.FILE_INTEGRITY, snap, EvidenceStatus.NOT_VERIFIED,
                        "files were not re-hashed (no root supplied)", method=method,
                        details={"manifest_hash": manifest.manifest_hash})
    issues = verify_manifest(manifest, root, rehash=True)
    n = len(manifest.files)
    if issues:
        return evidence(Check.FILE_INTEGRITY, snap, EvidenceStatus.FAILED, f"{len(issues)} file(s) fail the manifest",
                        method=method, n_checked=n, n_failed=len(issues),
                        details={"examples": sample([[i.code, i.path] for i in issues]), "manifest_hash": manifest.manifest_hash})
    return evidence(Check.FILE_INTEGRITY, snap, EvidenceStatus.VERIFIED, "all files match the manifest",
                    method=method, n_checked=n, details={"manifest_hash": manifest.manifest_hash})


def check_metadata_image_correspondence(snap: DatasetSnapshot, manifest: Optional[DatasetManifest]):
    method = "domain_validation.integrity.correspondence@0.1"
    bad_issues = [i for i in snap.issues if i.code in _REFERENCE_CODES or i.check_id == Check.METADATA_IMAGE_CORRESPONDENCE
                  and i.severity in (Severity.ERROR, Severity.CRITICAL)]
    if manifest is None:
        return evidence(Check.METADATA_IMAGE_CORRESPONDENCE, snap, EvidenceStatus.NOT_VERIFIED,
                        "no manifest supplied: image files cannot be matched", method=method,
                        details={"adapter_issues": sample([i.code for i in bad_issues])})
    by_path = manifest.by_path
    missing, mismatched, no_path = [], [], 0
    for img in snap.images.values():
        if img.original_file is None:
            no_path += 1
            continue
        entry = by_path.get(img.original_file)
        if entry is None:
            missing.append(img.canonical_id)
        elif img.file_sha256 is not None and img.file_sha256 != entry.sha256:
            mismatched.append(img.canonical_id)
    n = len(snap.images)
    failed = len(missing) + len(mismatched) + len(bad_issues)
    details = {"images_without_path": no_path, "missing_in_manifest": sample(missing),
               "hash_mismatch": sample(mismatched), "adapter_issues": sample([i.code for i in bad_issues])}
    if n == 0:
        return evidence(Check.METADATA_IMAGE_CORRESPONDENCE, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images",
                        method=method, details=details)
    if failed:
        return evidence(Check.METADATA_IMAGE_CORRESPONDENCE, snap, EvidenceStatus.FAILED,
                        "metadata and files do not correspond", method=method, n_checked=n, n_failed=failed, details=details)
    if no_path == n:
        return evidence(Check.METADATA_IMAGE_CORRESPONDENCE, snap, EvidenceStatus.NOT_VERIFIED,
                        "no image carries a file path", method=method, n_checked=n, details=details)
    return evidence(Check.METADATA_IMAGE_CORRESPONDENCE, snap, EvidenceStatus.VERIFIED,
                    "every referenced image file is in the manifest", method=method, n_checked=n, details=details)
