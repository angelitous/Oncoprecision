"""Container for everything one adapter extracted from one dataset release."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from oncoprecision_lab.canonical.acquisition import AcquisitionRecord
from oncoprecision_lab.canonical.annotation import AnnotationRecord
from oncoprecision_lab.canonical.base import CanonicalEntity
from oncoprecision_lab.canonical.breast import BreastRecord
from oncoprecision_lab.canonical.image import ImageRecord
from oncoprecision_lab.canonical.labels import LabelAssertion
from oncoprecision_lab.canonical.pathology import PathologyRecord
from oncoprecision_lab.canonical.patient import PatientRecord
from oncoprecision_lab.canonical.study import StudyRecord
from oncoprecision_lab.foundation.enums import Severity, Split, SplitOrigin
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import sha256_json

_STORE = {PatientRecord: "patients", StudyRecord: "studies", BreastRecord: "breasts",
          ImageRecord: "images", AcquisitionRecord: "acquisitions", AnnotationRecord: "annotations",
          LabelAssertion: "labels", PathologyRecord: "pathology"}


@dataclass(frozen=True)
class AdapterIssue:
    severity: Severity
    code: str
    message: str
    locator: Optional[str] = None
    check_id: Optional[str] = None


@dataclass(frozen=True)
class SplitAssignment:
    patient_id: str
    split: Split
    origin: SplitOrigin


@dataclass
class DatasetSnapshot:
    dataset_id: str
    release: str
    patients: dict[str, PatientRecord] = field(default_factory=dict)
    studies: dict[str, StudyRecord] = field(default_factory=dict)
    breasts: dict[str, BreastRecord] = field(default_factory=dict)
    images: dict[str, ImageRecord] = field(default_factory=dict)
    acquisitions: dict[str, AcquisitionRecord] = field(default_factory=dict)
    annotations: dict[str, AnnotationRecord] = field(default_factory=dict)
    labels: dict[str, LabelAssertion] = field(default_factory=dict)
    pathology: dict[str, PathologyRecord] = field(default_factory=dict)
    splits: dict[str, SplitAssignment] = field(default_factory=dict)
    issues: list[AdapterIssue] = field(default_factory=list)
    reader_status: dict[str, tuple[str, str]] = field(default_factory=dict)

    def _store(self, entity: CanonicalEntity) -> dict:
        attr = _STORE.get(type(entity))
        if attr is None:
            raise ContractError(f"unsupported entity type {type(entity).__name__}")
        if entity.dataset_id != self.dataset_id:
            raise ContractError(f"entity of dataset {entity.dataset_id!r} cannot enter snapshot of {self.dataset_id!r}")
        return getattr(self, attr)

    def add(self, entity: CanonicalEntity) -> None:
        store = self._store(entity)
        if entity.canonical_id in store:
            raise ContractError(f"DUPLICATE_CANONICAL_ID {entity.canonical_id}")
        store[entity.canonical_id] = entity

    def replace(self, entity: CanonicalEntity) -> None:
        store = self._store(entity)
        if entity.canonical_id not in store:
            raise ContractError(f"cannot replace unknown entity {entity.canonical_id}")
        store[entity.canonical_id] = entity

    def set_split(self, patient_id: str, split: Split, origin: SplitOrigin) -> None:
        current = self.splits.get(patient_id)
        if current is None:
            self.splits[patient_id] = SplitAssignment(patient_id, split, origin)
        elif current.split != split:
            self.issues.append(AdapterIssue(Severity.ERROR, "SPLIT_CONFLICT_WITHIN_PATIENT",
                                            f"{patient_id} assigned to {current.split} and {split}",
                                            check_id="SPLIT_LEAKAGE"))

    def split_of_image(self, image: ImageRecord) -> Split:
        a = self.splits.get(image.patient_id)
        if a is not None:
            return a.split
        return image.published_split

    def split_origin(self) -> SplitOrigin:
        origins = {a.origin for a in self.splits.values()}
        return SplitOrigin.PUBLISHED if SplitOrigin.PUBLISHED in origins else (
            SplitOrigin.GENERATED if origins else SplitOrigin.NONE)

    def images_in(self, splits: Iterable[Split]) -> list[ImageRecord]:
        wanted = set(splits)
        return [i for i in self.images.values() if self.split_of_image(i) in wanted]

    def content_hash(self) -> str:
        body: dict[str, Any] = {"dataset_id": self.dataset_id, "release": self.release}
        for attr in _STORE.values():
            body[attr] = getattr(self, attr)
        body["splits"] = self.splits
        return sha256_json(body)

    def summary(self) -> dict[str, int]:
        out = {attr: len(getattr(self, attr)) for attr in _STORE.values()}
        out["splits"] = len(self.splits)
        out["issues"] = len(self.issues)
        return out

    def replace_image_hashes(self, hashes: dict[str, str]) -> None:
        for cid, sha in hashes.items():
            self.images[cid] = dataclasses.replace(self.images[cid], file_sha256=sha)
