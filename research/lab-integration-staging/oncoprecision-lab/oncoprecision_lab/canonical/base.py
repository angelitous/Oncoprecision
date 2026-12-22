"""Base contract shared by every canonical entity.

Identity is namespaced by dataset: two sources that happen to share an identifier never merge.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from oncoprecision_lab.foundation.enums import ValidationStatus
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import is_sha256
from oncoprecision_lab.foundation.provenance import Provenance

_DATASET_ID = re.compile(r"^[a-z][a-z0-9_]*$")


def make_canonical_id(dataset_id: str, kind: str, source_record_id: str) -> str:
    return f"{dataset_id}/{kind}/{source_record_id}"


def parse_canonical_id(cid: str) -> tuple[str, str, str]:
    parts = cid.split("/", 2)
    if len(parts) != 3 or not all(parts):
        raise ContractError(f"malformed canonical id: {cid!r}")
    return parts[0], parts[1], parts[2]


def check_ref(owner_dataset: str, ref: str, kind: str, field_name: str) -> None:
    d, k, _ = parse_canonical_id(ref)
    if d != owner_dataset:
        raise ContractError(f"{field_name}: cross-dataset reference {ref!r} (owner dataset {owner_dataset!r})")
    if k != kind:
        raise ContractError(f"{field_name}: expected a {kind!r} reference, got {k!r}")


@dataclass(frozen=True, kw_only=True)
class CanonicalEntity:
    KIND: ClassVar[str] = "entity"

    dataset_id: str
    source_record_id: str
    source_version: str
    source_hash: str
    provenance: Provenance
    canonical_id: str = ""
    validation_status: ValidationStatus = ValidationStatus.NOT_VALIDATED

    def __post_init__(self) -> None:
        if not isinstance(self.dataset_id, str) or not _DATASET_ID.match(self.dataset_id):
            raise ContractError(f"invalid dataset_id: {self.dataset_id!r}")
        for name in ("source_record_id", "source_version"):
            v = getattr(self, name)
            if not isinstance(v, str) or not v.strip():
                raise ContractError(f"{name} is required")
        if not is_sha256(self.source_hash):
            raise ContractError("source_hash must be a lowercase SHA-256 hex digest")
        expected = make_canonical_id(self.dataset_id, self.KIND, self.source_record_id)
        if self.canonical_id and self.canonical_id != expected:
            raise ContractError(f"canonical_id {self.canonical_id!r} does not match namespace {expected!r}")
        object.__setattr__(self, "canonical_id", expected)
