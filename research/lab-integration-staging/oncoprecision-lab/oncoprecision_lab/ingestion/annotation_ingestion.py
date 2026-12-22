from __future__ import annotations

from collections import defaultdict

from oncoprecision_lab.canonical.annotation import AnnotationRecord
from oncoprecision_lab.canonical.snapshot import DatasetSnapshot


def annotation_index(snap: DatasetSnapshot) -> dict[str, list[AnnotationRecord]]:
    """image canonical id -> its annotations. An image absent from this index is NOT a negative:
    consult ImageRecord.localization_state for what the source actually asserts."""
    idx: dict[str, list[AnnotationRecord]] = defaultdict(list)
    for a in snap.annotations.values():
        idx[a.image_id].append(a)
    return dict(idx)


def coverage_table(snap: DatasetSnapshot) -> list[dict]:
    idx = annotation_index(snap)
    return [{"image": cid, "state": img.localization_state.value, "basis": img.localization_basis.value,
             "n_annotations": len(idx.get(cid, []))} for cid, img in sorted(snap.images.items())]
