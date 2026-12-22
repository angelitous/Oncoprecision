from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot


def stratify_images(snap: DatasetSnapshot, images: Iterable = None) -> dict[str, list[str]]:
    """acquisition-domain key -> image canonical ids."""
    out: dict[str, list[str]] = defaultdict(list)
    for img in (images if images is not None else snap.images.values()):
        acq = snap.acquisitions.get(img.acquisition_id) if img.acquisition_id else None
        out[acq.domain_key if acq else "UNKNOWN|UNKNOWN|UNKNOWN|UNKNOWN"].append(img.canonical_id)
    return dict(out)


def missing_strata(snap: DatasetSnapshot, reported: Mapping[str, object], images: Iterable = None) -> list[str]:
    """Domains that contain images but have no reported result: a pooled number may hide them."""
    return sorted(set(stratify_images(snap, images)) - set(reported))
