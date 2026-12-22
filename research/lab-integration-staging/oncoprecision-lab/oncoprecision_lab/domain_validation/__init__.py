from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from oncoprecision_lab.canonical.evidence import EvidenceRecord
from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest, DatasetSourceProfile
from oncoprecision_lab.domain_validation.acquisition import (
    check_acquisition_domain, check_acquisition_type, check_pixel_spacing)
from oncoprecision_lab.domain_validation.annotation_coverage import check_annotation_coverage
from oncoprecision_lab.domain_validation.distribution import check_split_leakage
from oncoprecision_lab.domain_validation.duplicates import check_duplicates
from oncoprecision_lab.domain_validation.geometry import check_geometry
from oncoprecision_lab.domain_validation.identity import check_laterality_view, check_patient_identity
from oncoprecision_lab.domain_validation.integrity import (
    check_file_integrity, check_metadata_image_correspondence)
from oncoprecision_lab.domain_validation.labels import check_label_scope
from oncoprecision_lab.domain_validation.pathology import check_pathology_linkage


@dataclass(frozen=True)
class ValidationReport:
    dataset_id: str
    release: str
    evidence: tuple[EvidenceRecord, ...]

    def by_check(self) -> dict[str, EvidenceRecord]:
        return {e.check_id: e for e in self.evidence}

    def failed(self) -> list[EvidenceRecord]:
        return [e for e in self.evidence if e.status.value == "FAILED"]

    def summary(self) -> dict[str, str]:
        return {e.check_id: e.status.value for e in self.evidence}


class DomainValidator:
    def __init__(self, profile: Optional[DatasetSourceProfile] = None) -> None:
        self.profile = profile

    def run(self, snap: DatasetSnapshot, manifest: Optional[DatasetManifest] = None, root: Optional[Path] = None,
            other_snapshots: Sequence[DatasetSnapshot] = ()) -> ValidationReport:
        ev = (
            check_file_integrity(snap, manifest, root),
            check_metadata_image_correspondence(snap, manifest),
            check_patient_identity(snap),
            check_laterality_view(snap),
            check_acquisition_type(snap, self.profile),
            check_pixel_spacing(snap),
            check_acquisition_domain(snap),
            check_geometry(snap),
            check_annotation_coverage(snap),
            check_label_scope(snap),
            check_pathology_linkage(snap),
            check_duplicates(snap, other_snapshots),
            check_split_leakage(snap),
        )
        return ValidationReport(snap.dataset_id, snap.release, ev)
