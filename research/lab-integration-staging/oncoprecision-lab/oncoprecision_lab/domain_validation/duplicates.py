from __future__ import annotations

from collections import defaultdict
from typing import Mapping, Optional, Sequence

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import Check, EvidenceStatus


def dhash(pixels: Sequence[Sequence[float]], size: int = 8) -> int:
    """Difference hash of a 2-D grid (pure Python, no numpy). Needs >= (size+1) x size pixels."""
    rows, cols = len(pixels), len(pixels[0])
    if rows < size or cols < size + 1:
        raise ValueError("image too small for dhash")
    def block(r: int, c: int) -> float:
        r0, r1 = r * rows // size, max((r + 1) * rows // size, r * rows // size + 1)
        c0, c1 = c * cols // (size + 1), max((c + 1) * cols // (size + 1), c * cols // (size + 1) + 1)
        vals = [pixels[i][j] for i in range(r0, r1) for j in range(c0, c1)]
        return sum(vals) / len(vals)
    bits = 0
    for r in range(size):
        for c in range(size):
            bits = (bits << 1) | (1 if block(r, c) > block(r, c + 1) else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def check_duplicates(snap: DatasetSnapshot, others: Sequence[DatasetSnapshot] = (),
                     perceptual: Optional[Mapping[str, int]] = None, hamming_threshold: int = 4):
    method = "domain_validation.duplicates@0.1"
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    hashed = 0
    for s in (snap, *others):
        for img in s.images.values():
            h = img.file_sha256 or img.pixel_sha256
            if h:
                groups[h].append((s.dataset_id, img.canonical_id))
                if s is snap:
                    hashed += 1
    if hashed == 0:
        return evidence(Check.DUPLICATES, snap, EvidenceStatus.NOT_VERIFIED,
                        "no image hashes available: duplicates cannot be detected", method=method)
    exact = [g for g in groups.values() if len(g) > 1]
    cross = [g for g in exact if len({d for d, _ in g}) > 1]
    near = []
    if perceptual:
        ids = sorted(perceptual)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                if hamming(perceptual[a], perceptual[b]) <= hamming_threshold:
                    near.append((a, b))
    details = {"exact_groups": sample([[c for _, c in g] for g in exact]), "cross_dataset_groups": len(cross),
               "near_duplicate_pairs": sample(near), "n_hashed": hashed,
               "n_unhashed": len(snap.images) - hashed}
    failed = len(exact) + len(near)
    if failed:
        return evidence(Check.DUPLICATES, snap, EvidenceStatus.FAILED, "duplicate images detected", method=method,
                        n_checked=hashed, n_failed=failed, details=details)
    if details["n_unhashed"]:
        return evidence(Check.DUPLICATES, snap, EvidenceStatus.NOT_VERIFIED,
                        f"{details['n_unhashed']} image(s) have no hash", method=method, n_checked=hashed, details=details)
    return evidence(Check.DUPLICATES, snap, EvidenceStatus.VERIFIED, "no duplicate images found", method=method,
                    n_checked=hashed, details=details)
