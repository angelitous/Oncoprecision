"""DatasetSourceProfile (what a source is EXPECTED to offer) and DatasetManifest (what a release
actually contains, as observed file-by-file). A profile is never evidence; evidence comes from
domain validation against an actual snapshot."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from oncoprecision_lab.foundation.enums import (
    AcquisitionType, Availability, DicomConformance, IngestionStatus, LabelScope, LinkageStatus,
    ProfileStatus, StorageMode)
from oncoprecision_lab.foundation.errors import ContractError
from oncoprecision_lab.foundation.hashing import is_sha256, sha256_json
from oncoprecision_lab.foundation.provenance import is_unsafe_path

CAP_BIRADS = "birads"
CAP_DENSITY = "breast_density"
CAP_BBOX = "bounding_boxes"
CAP_CONTOURS = "lesion_contours"
CAP_MASKS = "lesion_masks"
CAP_PATHOLOGY = "pathology"
CAP_MOLECULAR = "molecular_subtype"


@dataclass(frozen=True, kw_only=True)
class CapabilityDeclaration:
    availability: Availability = Availability.UNKNOWN
    scope: LabelScope = LabelScope.UNKNOWN
    note: str = ""


@dataclass(frozen=True, kw_only=True)
class DatasetSourceProfile:
    dataset_id: str
    display_name: str
    reference_releases: tuple[str, ...] = ()
    source: str = ""
    doi: Optional[str] = None
    modality: str = "MG"
    acquisition_type: AcquisitionType = AcquisitionType.UNKNOWN
    manufacturers: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    country: Optional[str] = None
    institutions: tuple[str, ...] = ()
    unit_of_analysis: str = "patient"            # "patient" | "study" | "image"
    views: tuple[str, ...] = ("CC", "MLO")
    patient_linkage: LinkageStatus = LinkageStatus.UNVERIFIED
    original_image_ids: Availability = Availability.UNKNOWN
    published_split: Availability = Availability.UNKNOWN
    dicom_conformance: DicomConformance = DicomConformance.UNKNOWN
    capabilities: dict[str, CapabilityDeclaration] = field(default_factory=dict)
    acquisition_metadata: dict[str, Availability] = field(default_factory=dict)
    storage_mode: StorageMode = StorageMode.BOUNDED_CACHE
    preserve_original: bool = False              # policy decision, not a data attribute
    preserve_hashes: bool = True
    preserve_manifests: bool = True
    known_limitations: tuple[str, ...] = ()
    claims_origin: str = ""
    profile_status: ProfileStatus = ProfileStatus.REQUIRES_VALIDATION
    ingestion_status: IngestionStatus = IngestionStatus.NONE

    def __post_init__(self) -> None:
        if not self.dataset_id or not self.display_name:
            raise ContractError("dataset_id and display_name are required")
        if self.unit_of_analysis not in ("patient", "study", "image"):
            raise ContractError(f"unit_of_analysis {self.unit_of_analysis!r} not supported")

    def capability(self, name: str) -> CapabilityDeclaration:
        return self.capabilities.get(name, CapabilityDeclaration())

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "DatasetSourceProfile":
        caps = {k: CapabilityDeclaration(availability=Availability(v.get("availability", "UNKNOWN")),
                                         scope=LabelScope(v.get("scope", "UNKNOWN")), note=v.get("note", ""))
                for k, v in d.get("capabilities", {}).items()}
        meta = {k: Availability(v) for k, v in d.get("acquisition_metadata", {}).items()}
        st = d.get("storage", {})
        return cls(
            dataset_id=d["dataset_id"], display_name=d.get("display_name", d["dataset_id"]),
            reference_releases=tuple(d.get("reference_releases", ())), source=d.get("source", ""),
            doi=d.get("doi"), modality=d.get("modality", "MG"),
            acquisition_type=AcquisitionType(d.get("acquisition_type", "UNKNOWN")),
            manufacturers=tuple(d.get("manufacturers", ())), models=tuple(d.get("models", ())),
            country=d.get("country"), institutions=tuple(d.get("institutions", ())),
            unit_of_analysis=d.get("unit_of_analysis", "patient"), views=tuple(d.get("views", ("CC", "MLO"))),
            patient_linkage=LinkageStatus(d.get("patient_linkage", "UNVERIFIED")),
            original_image_ids=Availability(d.get("original_image_ids", "UNKNOWN")),
            published_split=Availability(d.get("published_split", "UNKNOWN")),
            dicom_conformance=DicomConformance(d.get("dicom_conformance", "UNKNOWN")),
            capabilities=caps, acquisition_metadata=meta,
            storage_mode=StorageMode(st.get("mode", "BOUNDED_CACHE")),
            preserve_original=bool(st.get("preserve_original", False)),
            preserve_hashes=bool(st.get("preserve_hashes", True)),
            preserve_manifests=bool(st.get("preserve_manifests", True)),
            known_limitations=tuple(d.get("known_limitations", ())), claims_origin=d.get("claims_origin", ""),
            profile_status=ProfileStatus(d.get("profile_status", "REQUIRES_VALIDATION")),
            ingestion_status=IngestionStatus(d.get("ingestion_status", "NONE")),
        )


@dataclass(frozen=True, kw_only=True)
class FileEntry:
    path: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        if is_unsafe_path(self.path):
            raise ContractError("manifest paths must be safe relative paths")
        if self.size < 0 or not is_sha256(self.sha256):
            raise ContractError("invalid manifest entry")


@dataclass(frozen=True, kw_only=True)
class DatasetManifest:
    """Immutable observed inventory of one release. Its hash freezes the release for experiments."""
    dataset_id: str
    release: str
    files: tuple[FileEntry, ...]
    manifest_hash: str = ""

    def __post_init__(self) -> None:
        paths = [f.path for f in self.files]
        if len(set(paths)) != len(paths):
            raise ContractError("duplicate paths in manifest")
        ordered = tuple(sorted(self.files, key=lambda f: f.path))
        object.__setattr__(self, "files", ordered)
        object.__setattr__(self, "manifest_hash", sha256_json(
            {"dataset_id": self.dataset_id, "release": self.release, "files": ordered}))

    @property
    def by_path(self) -> dict[str, FileEntry]:
        return {f.path: f for f in self.files}

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def to_dict(self) -> dict[str, Any]:
        return {"dataset_id": self.dataset_id, "release": self.release, "manifest_hash": self.manifest_hash,
                "files": [{"path": f.path, "size": f.size, "sha256": f.sha256} for f in self.files]}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "DatasetManifest":
        m = cls(dataset_id=d["dataset_id"], release=d["release"],
                files=tuple(FileEntry(**f) for f in d["files"]))
        if d.get("manifest_hash") and d["manifest_hash"] != m.manifest_hash:
            raise ContractError("manifest_hash does not match file entries (tampered or corrupted)")
        return m
