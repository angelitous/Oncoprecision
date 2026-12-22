"""DatasetAdapter: uniform ACCESS structure, never uniform science.

A reader that the source cannot support returns UNAVAILABLE or UNKNOWN. It never returns an empty
list that downstream code could mistake for "checked, nothing there"."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Generic, Mapping, Optional, TypeVar

from oncoprecision_lab.canonical.snapshot import AdapterIssue, DatasetSnapshot
from oncoprecision_lab.foundation.enums import ResultStatus, Severity, Split, SplitOrigin
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.dataset_registry.versioning import validate_release

T = TypeVar("T")


@dataclass(frozen=True)
class AdapterResult(Generic[T]):
    status: ResultStatus
    value: Optional[T] = None
    reason: str = ""

    @classmethod
    def ok(cls, value: T) -> "AdapterResult[T]":
        return cls(ResultStatus.OK, value)

    @classmethod
    def unavailable(cls, reason: str) -> "AdapterResult[T]":
        return cls(ResultStatus.UNAVAILABLE, None, reason)

    @classmethod
    def unknown(cls, reason: str) -> "AdapterResult[T]":
        return cls(ResultStatus.UNKNOWN, None, reason)


@dataclass(frozen=True)
class AdapterConfig:
    root: Path
    release: str
    metadata_csv: Optional[str] = None
    column_overrides: Mapping[str, str] = field(default_factory=dict)
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root))
        validate_release(self.release)


class DatasetAdapter(ABC):
    dataset_id: ClassVar[str] = ""
    parser_version: ClassVar[str] = "0.1.0"
    # SCHEMA_ASSUMPTION: the column/XML layout is an assumption exercised ONLY on synthetic fixtures.
    # Check it against the real release (inspect_columns) before trusting any snapshot. No adapter in this
    # package has been run against real data, so none may claim a higher level yet.
    implementation_level: ClassVar[str] = "SCHEMA_ASSUMPTION"

    def __init__(self, config: AdapterConfig) -> None:
        self.config = config
        self.issues: list[AdapterIssue] = []

    @property
    def parser_id(self) -> str:
        return f"{self.dataset_id}.adapter@{self.parser_version}"

    def issue(self, severity: Severity, code: str, message: str, locator: Optional[str] = None,
              check_id: Optional[str] = None) -> None:
        self.issues.append(AdapterIssue(severity, code, message, locator, check_id))

    # ---- mandatory readers -------------------------------------------------------------
    @abstractmethod
    def discover(self) -> AdapterResult[list[str]]: ...

    @abstractmethod
    def read_metadata(self) -> AdapterResult[list[dict]]: ...

    @abstractmethod
    def validate_source_integrity(self) -> AdapterResult[list[AdapterIssue]]: ...

    @abstractmethod
    def resolve_patient_identity(self) -> AdapterResult[list]: ...

    @abstractmethod
    def read_studies(self) -> AdapterResult[list]: ...

    @abstractmethod
    def read_images(self) -> AdapterResult[list]: ...

    # ---- optional readers: default is "this source cannot provide it" -------------------
    def read_breasts(self) -> AdapterResult[list]:
        return AdapterResult.unavailable("breast records not provided by this adapter")

    def read_acquisitions(self) -> AdapterResult[list]:
        return AdapterResult.unavailable("acquisition records not provided by this adapter")

    def read_labels(self) -> AdapterResult[list]:
        return AdapterResult.unavailable("label assertions not provided by this adapter")

    def read_annotations(self) -> AdapterResult[list]:
        return AdapterResult.unavailable("annotations not provided by this source")

    def read_pathology(self) -> AdapterResult[list]:
        return AdapterResult.unavailable("pathology not provided by this source")

    def read_split_assignments(self) -> AdapterResult[list[tuple[str, Split, SplitOrigin]]]:
        return AdapterResult.unavailable("no published split")

    # ---- orchestration -------------------------------------------------------------------
    _ORDER = ("resolve_patient_identity", "read_studies", "read_breasts", "read_acquisitions",
              "read_images", "read_annotations", "read_labels", "read_pathology")

    def build_snapshot(self) -> DatasetSnapshot:
        snap = DatasetSnapshot(self.dataset_id, self.config.release)
        for name in self._ORDER:
            res = getattr(self, name)()
            snap.reader_status[name] = (res.status.value, res.reason)
            if res.status is ResultStatus.OK:
                for entity in res.value:
                    try:
                        snap.add(entity)
                    except ContractError as exc:
                        if "DUPLICATE_CANONICAL_ID" not in str(exc):
                            raise
                        self.issue(Severity.ERROR, "DUPLICATE_SOURCE_RECORD", str(exc),
                                   check_id="METADATA_IMAGE_CORRESPONDENCE")
        sp = self.read_split_assignments()
        snap.reader_status["read_split_assignments"] = (sp.status.value, sp.reason)
        if sp.status is ResultStatus.OK:
            for pid, split, origin in sp.value:
                snap.set_split(pid, split, origin)
        snap.issues.extend(self.issues)
        return snap
