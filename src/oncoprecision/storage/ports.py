"""Stable persistence interfaces; implementations are provider-specific."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable


@dataclass(frozen=True)
class ObjectReference:
    object_id: str
    sha256: str
    byte_size: int
    media_type: str


@dataclass(frozen=True)
class MetadataReference:
    namespace: str
    record_id: str
    schema_version: str
    sha256: str


@dataclass(frozen=True)
class AuditEvent:
    event_id: str
    occurred_at: str
    actor_ref: str
    action: str
    resource_ref: str
    outcome: str
    reason_codes: tuple[str, ...] = ()


@runtime_checkable
class ObjectStore(Protocol):
    """Immutable binary object port for DICOM, arrays, masks and run artifacts."""

    def put_bytes(self, payload: bytes, media_type: str) -> ObjectReference: ...
    def get_bytes(self, reference: ObjectReference) -> bytes: ...
    def verify(self, reference: ObjectReference) -> bool: ...


@runtime_checkable
class MetadataRepository(Protocol):
    """Metadata persistence port; does not store DICOM PixelData or secrets."""

    def get(self, namespace: str, record_id: str) -> Mapping[str, Any] | None: ...
    def create_if_absent(
        self,
        namespace: str,
        record_id: str,
        schema_version: str,
        record: Mapping[str, Any],
    ) -> MetadataReference: ...


@runtime_checkable
class IdentityVault(Protocol):
    """Custody boundary for keys and authorized identity crosswalks."""

    def pseudonymize(self, scope: str, source_identifier: str) -> str: ...
    def resolve_authorized_link(self, linkage_ref: str, purpose: str) -> str | None: ...


@runtime_checkable
class DicomArchive(Protocol):
    """DICOM archive gateway mapped to institutional DICOMweb operations."""

    def query_studies(self, query: Mapping[str, str]) -> Sequence[Mapping[str, Any]]: ...
    def retrieve_instance(self, sop_instance_ref: str) -> bytes: ...
    def store_instances(self, instances: Sequence[bytes]) -> Sequence[str]: ...


@runtime_checkable
class AuditEventSink(Protocol):
    """Append-only audit interface for accesses, exports and policy decisions."""

    def append(self, event: AuditEvent) -> None: ...
