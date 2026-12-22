from __future__ import annotations

from collections import Counter
from typing import Optional

from oncoprecision_lab.canonical.snapshot import DatasetSnapshot
from oncoprecision_lab.dataset_registry.manifests import DatasetSourceProfile
from oncoprecision_lab.domain_validation.base import evidence, sample
from oncoprecision_lab.foundation.enums import AcquisitionType, Check, EvidenceStatus

PLAUSIBLE_SPACING_MM = (0.01, 1.0)


def check_acquisition_type(snap: DatasetSnapshot, profile: Optional[DatasetSourceProfile] = None):
    method = "domain_validation.acquisition.type@0.1"
    if not snap.acquisitions:
        return evidence(Check.ACQUISITION_TYPE, snap, EvidenceStatus.NOT_VERIFIED, "no acquisition records", method=method)
    types = {a.acquisition_type for a in snap.acquisitions.values()}
    value = next(iter(types)).value if len(types) == 1 else "MIXED"
    details = {"acquisition_type": value, "basis": "adapter_declared_from_profile",
               "counts": dict(Counter(a.acquisition_type.value for a in snap.acquisitions.values()))}
    if profile is not None and types != {profile.acquisition_type}:
        return evidence(Check.ACQUISITION_TYPE, snap, EvidenceStatus.FAILED, "records contradict the source profile",
                        method=method, n_checked=len(snap.acquisitions), n_failed=len(snap.acquisitions),
                        details={**details, "profile": profile.acquisition_type.value})
    return evidence(Check.ACQUISITION_TYPE, snap, EvidenceStatus.VERIFIED,
                    f"acquisition type {value} is consistent across records (declared, not DICOM-derived)",
                    method=method, n_checked=len(snap.acquisitions), details=details)


def check_pixel_spacing(snap: DatasetSnapshot):
    method = "domain_validation.acquisition.pixel_spacing@0.1"
    if not snap.images:
        return evidence(Check.PIXEL_SPACING, snap, EvidenceStatus.NOT_VERIFIED, "snapshot has no images", method=method)
    known = [i for i in snap.images.values() if i.scale.known]
    implausible = [i.canonical_id for i in known
                   if not (PLAUSIBLE_SPACING_MM[0] <= i.scale.row_mm <= PLAUSIBLE_SPACING_MM[1]
                           and PLAUSIBLE_SPACING_MM[0] <= i.scale.col_mm <= PLAUSIBLE_SPACING_MM[1])]
    anisotropic = sum(abs(i.scale.row_mm - i.scale.col_mm) > 1e-6 for i in known)
    n = len(snap.images)
    details = {"known_fraction": len(known) / n, "n_known": len(known), "n_anisotropic": anisotropic,
               "implausible": sample(implausible)}
    if implausible:
        return evidence(Check.PIXEL_SPACING, snap, EvidenceStatus.FAILED, "implausible pixel spacing values",
                        method=method, n_checked=n, n_failed=len(implausible), details=details)
    return evidence(Check.PIXEL_SPACING, snap, EvidenceStatus.VERIFIED,
                    f"pixel spacing known for {len(known)}/{n} images", method=method, n_checked=n, details=details)


def check_acquisition_domain(snap: DatasetSnapshot):
    method = "domain_validation.acquisition.domain@0.1"
    if not snap.acquisitions:
        return evidence(Check.ACQUISITION_DOMAIN, snap, EvidenceStatus.NOT_VERIFIED, "no acquisition records", method=method)
    n = len(snap.acquisitions)
    incomplete = sum(not a.domain_is_complete for a in snap.acquisitions.values())
    domains = dict(Counter(a.domain_key for a in snap.acquisitions.values()))
    return evidence(Check.ACQUISITION_DOMAIN, snap, EvidenceStatus.VERIFIED,
                    f"{len(domains)} acquisition domain(s); {incomplete} record(s) with incomplete domain",
                    method=method, n_checked=n,
                    details={"domains": domains, "unknown_fraction": incomplete / n})
