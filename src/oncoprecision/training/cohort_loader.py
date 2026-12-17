"""Patient-balanced, bounded mini-batch loading for the Mammo-MX cohort FCM pathway.

The source dataset remains authoritative on its original volume. This loader copies
only requested DICOMs into the shared content-addressed cache and processes them under
leases. By default, verified images remain reusable until LRU/disk pressure evicts an
unleased copy; immediate eviction remains an explicit policy.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Callable, ContextManager, Iterator, Mapping, Sequence

import numpy as np

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)


class CohortDataLoaderError(RuntimeError):
    """Raised when a cohort mini-batch cannot meet source/cache invariants."""


@dataclass(frozen=True)
class CohortFeatureMiniBatch:
    """In-memory mini-batch for one patient group; never persisted with patient key."""

    patient_group_key: str
    asset_ids: tuple[str, ...]
    b0_features: np.ndarray
    b1_features: np.ndarray


def cohort_asset_key(dataset_id: str, dataset_version: str, image_sha256: str) -> str:
    if (
        not isinstance(image_sha256, str)
        or len(image_sha256) != 64
        or any(char not in "0123456789abcdef" for char in image_sha256)
    ):
        raise CohortDataLoaderError("COHORT_IMAGE_SHA256_INVALID")
    token = "\x00".join((dataset_id, dataset_version, image_sha256)).encode("utf-8")
    return "asset-sha256:" + hashlib.sha256(token).hexdigest()


@contextmanager
def cached_dicom_path(
    *,
    cache: BoundedAssetCache | None,
    source_path: str | Path,
    dataset_id: str,
    dataset_version: str,
    expected_sha256: str,
    evict_after_use: bool = True,
) -> Iterator[Path]:
    """Yield a verified local DICOM path under a lease; evict only the temp cache copy."""
    source = Path(source_path).expanduser()
    if source.is_symlink() or not source.is_file():
        raise CohortDataLoaderError("COHORT_SOURCE_IMAGE_MISSING_OR_SYMLINK")
    if cache is None:
        yield source
        return

    asset_id = cohort_asset_key(dataset_id, dataset_version, expected_sha256)
    try:
        with ExitStack() as stack:
            try:
                lease = stack.enter_context(cache.acquire(asset_id))
            except StreamingAssetError as exc:
                reason = str(exc)
                if reason == "CACHE_MISS":
                    pass
                elif reason in {
                    "CACHE_OBJECT_INTEGRITY_FAILURE",
                    "CACHE_OBJECT_MISSING_OR_SYMLINK",
                }:
                    cache.invalidate_object_for_asset(asset_id)
                else:
                    raise
                lease = cache.put(
                    asset_id,
                    source,
                    expected_sha256=expected_sha256,
                    pin=True,
                )
                if lease.lease_id is not None:
                    stack.callback(cache.release_lease, lease.lease_id)
            yield lease.path
    finally:
        if evict_after_use and cache.contains(asset_id):
            try:
                cache.evict_asset(asset_id)
            except StreamingAssetError as exc:
                if str(exc) != "CACHE_ASSET_HAS_ACTIVE_LEASE":
                    raise


class MammoMXCohortFeatureDataLoader:
    """Generate patient-balanced B0/B1 feature mini-batches from local AIME DICOMs."""

    def __init__(
        self,
        *,
        entries_by_patient: Mapping[str, Sequence[Mapping[str, Any]]],
        train_patient_ids: Sequence[str],
        source_paths: Mapping[str, Path],
        dataset_id: str,
        dataset_version: str,
        samples_per_patient: int,
        seed: int,
        image_batch_size: int = 4,
        cache: BoundedAssetCache | None = None,
        feature_extractor: Callable[[Path, dict[str, Any]], tuple[np.ndarray, ...]],
        cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
        source_context_factory: Callable[[Mapping[str, Any], bool], ContextManager[Any]] | None = None,
    ) -> None:
        if (
            samples_per_patient < 1
            or image_batch_size < 1
            or seed < 0
            or not dataset_id.strip()
            or not dataset_version.strip()
            or cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}
        ):
            raise CohortDataLoaderError("COHORT_DATALOADER_CONFIGURATION_INVALID")
        self.entries_by_patient = entries_by_patient
        self.train_patient_ids = tuple(train_patient_ids)
        self.source_paths = source_paths
        self.dataset_id = dataset_id
        self.dataset_version = dataset_version
        self.samples_per_patient = samples_per_patient
        self.seed = seed
        self.image_batch_size = image_batch_size
        self.cache = cache
        self.feature_extractor = feature_extractor
        self.cache_retention_policy = cache_retention_policy
        self.source_context_factory = source_context_factory

    def __iter__(self) -> Iterator[CohortFeatureMiniBatch]:
        rng = np.random.default_rng(self.seed)
        for patient in self.train_patient_ids:
            patient_entries = sorted(
                self.entries_by_patient[patient],
                key=lambda item: str(item.get("asset_id") or item.get("image_sha256") or ""),
            )
            if not patient_entries:
                continue
            per_image = [
                self.samples_per_patient // len(patient_entries)
            ] * len(patient_entries)
            for index in range(self.samples_per_patient % len(patient_entries)):
                per_image[index] += 1

            pending_ids: list[str] = []
            pending_b0: list[np.ndarray] = []
            pending_b1: list[np.ndarray] = []
            for item, requested in zip(patient_entries, per_image, strict=True):
                if requested == 0:
                    continue
                evict_after_use = self.cache_retention_policy == "EVICT_AFTER_USE"
                enriched_item = dict(item)
                if self.source_context_factory is not None:
                    with self.source_context_factory(item, evict_after_use) as source:
                        cached_path = Path(source.path)
                        enriched_item["source_sha256"] = str(source.sha256)
                        intensity, local_mean, local_std, valid = self.feature_extractor(
                            cached_path,
                            enriched_item,
                        )
                else:
                    image_sha256 = str(item.get("image_sha256") or "")
                    source_path = self.source_paths.get(image_sha256)
                    if not image_sha256 or source_path is None:
                        raise CohortDataLoaderError("COHORT_SOURCE_IMAGE_REFERENCE_MISSING")
                    with cached_dicom_path(
                        cache=self.cache,
                        source_path=source_path,
                        dataset_id=self.dataset_id,
                        dataset_version=self.dataset_version,
                        expected_sha256=image_sha256,
                        evict_after_use=evict_after_use,
                    ) as cached_path:
                        intensity, local_mean, local_std, valid = self.feature_extractor(
                            cached_path,
                            enriched_item,
                        )
                    valid_indices = np.flatnonzero(valid)
                    if not valid_indices.size:
                        continue
                    selected_count = min(requested, valid_indices.size)
                    selected_indices = rng.choice(
                        valid_indices,
                        size=selected_count,
                        replace=False,
                    )
                    b0 = intensity.ravel()[selected_indices, None]
                    b1 = np.column_stack((
                        intensity.ravel()[selected_indices],
                        local_mean.ravel()[selected_indices],
                        local_std.ravel()[selected_indices],
                    ))
                if isinstance(item.get("asset_id"), str):
                    pending_ids.append(str(item["asset_id"]))
                else:
                    pending_ids.append(cohort_asset_key(
                        self.dataset_id,
                        self.dataset_version,
                        str(item["image_sha256"]),
                    ))
                pending_b0.append(b0.astype(np.float64, copy=False))
                pending_b1.append(b1.astype(np.float64, copy=False))
                if len(pending_ids) >= self.image_batch_size:
                    yield CohortFeatureMiniBatch(
                        patient_group_key=patient,
                        asset_ids=tuple(pending_ids),
                        b0_features=np.concatenate(pending_b0, axis=0),
                        b1_features=np.concatenate(pending_b1, axis=0),
                    )
                    pending_ids, pending_b0, pending_b1 = [], [], []

            if pending_ids:
                yield CohortFeatureMiniBatch(
                    patient_group_key=patient,
                    asset_ids=tuple(pending_ids),
                    b0_features=np.concatenate(pending_b0, axis=0),
                    b1_features=np.concatenate(pending_b1, axis=0),
                )
