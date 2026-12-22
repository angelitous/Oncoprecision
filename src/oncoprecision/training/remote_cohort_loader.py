"""Patient-balanced remote Mammo-MX BCQE feature batches.

Each HMAC-addressed image is acquired through the canonical remote AIME/DICOM
session, sampled into B0/B1 features while its bounded-cache lease is active,
then released before the next image is requested.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Sequence

import numpy as np

from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_aime import (
    MammoMXRemoteAIMEError,
    acquire_remote_mammo_mx_image,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteMetadataLookup,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.training.cohort_loader import (
    CohortDataLoaderError,
    CohortFeatureMiniBatch,
)

_REMOTE_ASSET_ID_PREFIX = "mammo-mx-asset-hmac-sha256:"
_PATIENT_ID_PREFIX = "p_"


class RemoteCohortDataLoaderError(RuntimeError):
    """Raised when a patient-grouped remote BCQE batch violates source contracts."""


RemoteFeatureExtractor = Callable[
    [Any, dict[str, Any]],
    tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
]


def _validate_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _validate_asset_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith(_REMOTE_ASSET_ID_PREFIX)
        and _validate_sha256(value[len(_REMOTE_ASSET_ID_PREFIX):])
    )


def _validate_patient_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith(_PATIENT_ID_PREFIX)
        and len(value) == 34
        and all(character in "0123456789abcdef" for character in value[2:])
    )


@dataclass(frozen=True)
class RemoteCohortLoaderStats:
    patients_started: int
    patients_completed: int
    images_acquired: int
    images_skipped_no_valid_pixels: int
    batches_yielded: int
    cache_max_bytes: int
    cache_retention_policy: str


class MammoMXRemoteCohortFeatureDataLoader:
    """Stream remote DICOMs into patient-balanced B0/B1 feature mini-batches.

    Only train_patient_ids are iterated. Validation and sealed-test groups cannot be
    accessed through this loader. Each image is fetched and processed within one
    cache lease; only sampled feature arrays survive after that lease is released.
    """

    def __init__(
        self,
        *,
        entries_by_patient: Mapping[str, Sequence[Mapping[str, Any]]],
        train_patient_ids: Sequence[str],
        members_by_asset_id: Mapping[str, MammoMXRemoteMember],
        archives_by_name: Mapping[str, MammoMXArchiveSpec],
        dataset_record: DatasetRecord,
        identity_key: bytes,
        identity_key_version: str,
        catalog: MammoMXRemoteCatalog,
        metadata_lookup: MammoMXRemoteMetadataLookup,
        provider: MammoMXRemoteZipProvider,
        cache: BoundedAssetCache,
        samples_per_patient: int,
        seed: int,
        image_batch_size: int,
        feature_extractor: RemoteFeatureExtractor,
        cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
    ) -> None:
        if (
            isinstance(samples_per_patient, bool)
            or not isinstance(samples_per_patient, int)
            or samples_per_patient < 1
            or isinstance(image_batch_size, bool)
            or not isinstance(image_batch_size, int)
            or image_batch_size < 1
            or isinstance(seed, bool)
            or not isinstance(seed, int)
            or seed < 0
            or not isinstance(identity_key, bytes)
            or len(identity_key) < 32
            or not isinstance(identity_key_version, str)
            or not identity_key_version.strip()
            or cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}
        ):
            raise RemoteCohortDataLoaderError("REMOTE_COHORT_CONFIGURATION_INVALID")
        if not train_patient_ids or len(train_patient_ids) != len(set(train_patient_ids)):
            raise RemoteCohortDataLoaderError("REMOTE_TRAIN_PATIENT_SELECTION_INVALID")
        if any(not _validate_patient_id(patient) for patient in train_patient_ids):
            raise RemoteCohortDataLoaderError("REMOTE_TRAIN_PATIENT_PSEUDONYM_INVALID")
        if not members_by_asset_id:
            raise RemoteCohortDataLoaderError("REMOTE_MEMBER_LOCATOR_MAP_EMPTY")
        if not archives_by_name:
            raise RemoteCohortDataLoaderError("REMOTE_ARCHIVE_MAP_INVALID")
        if metadata_lookup.identity_key_version != identity_key_version:
            raise RemoteCohortDataLoaderError("REMOTE_METADATA_LOOKUP_KEY_VERSION_MISMATCH")
        if len(metadata_lookup) < 1:
            raise RemoteCohortDataLoaderError("REMOTE_METADATA_LOOKUP_EMPTY")

        selected_entries: dict[str, tuple[dict[str, Any], ...]] = {}
        seen_assets: set[str] = set()
        seen_images: set[str] = set()
        for patient in train_patient_ids:
            raw_items = entries_by_patient.get(patient)
            if not raw_items:
                raise RemoteCohortDataLoaderError("REMOTE_TRAIN_PATIENT_HAS_NO_ASSETS")
            items: list[dict[str, Any]] = []
            for raw_item in raw_items:
                item = dict(raw_item)
                asset_id = item.get("asset_id")
                image_sha256 = item.get("image_sha256")
                pixel_sha256 = item.get("pixel_sha256")
                if not _validate_asset_id(asset_id):
                    raise RemoteCohortDataLoaderError("REMOTE_ASSET_ID_INVALID")
                if not _validate_sha256(image_sha256) or not _validate_sha256(pixel_sha256):
                    raise RemoteCohortDataLoaderError("REMOTE_IMAGE_OR_PIXEL_HASH_INVALID")
                if item.get("patient_internal_id") != patient:
                    raise RemoteCohortDataLoaderError("REMOTE_ASSET_PATIENT_GROUP_MISMATCH")
                if asset_id in seen_assets or image_sha256 in seen_images:
                    raise RemoteCohortDataLoaderError("REMOTE_ASSET_OR_IMAGE_DUPLICATE")
                member = members_by_asset_id.get(asset_id)
                if not isinstance(member, MammoMXRemoteMember):
                    raise RemoteCohortDataLoaderError("REMOTE_MEMBER_LOCATOR_MISSING")
                archive = archives_by_name.get(member.archive_name)
                if archive is None or archive.size_bytes != member.archive_size_bytes:
                    raise RemoteCohortDataLoaderError("REMOTE_MEMBER_ARCHIVE_REFERENCE_INVALID")
                seen_assets.add(asset_id)
                seen_images.add(image_sha256)
                items.append(item)
            selected_entries[patient] = tuple(
                sorted(items, key=lambda entry: entry["image_sha256"])
            )

        self.entries_by_patient = selected_entries
        self.train_patient_ids = tuple(train_patient_ids)
        self.members_by_asset_id = dict(members_by_asset_id)
        self.archives_by_name = dict(archives_by_name)
        self.dataset_record = dataset_record
        self.identity_key = identity_key
        self.identity_key_version = identity_key_version
        self.catalog = catalog
        self.metadata_lookup = metadata_lookup
        self.provider = provider
        self.cache = cache
        self.samples_per_patient = samples_per_patient
        self.seed = seed
        self.image_batch_size = image_batch_size
        self.feature_extractor = feature_extractor
        self.cache_retention_policy = cache_retention_policy
        self._stats = {
            "patients_started": 0,
            "patients_completed": 0,
            "images_acquired": 0,
            "images_skipped_no_valid_pixels": 0,
            "batches_yielded": 0,
        }

    @property
    def stats(self) -> RemoteCohortLoaderStats:
        return RemoteCohortLoaderStats(
            patients_started=self._stats["patients_started"],
            patients_completed=self._stats["patients_completed"],
            images_acquired=self._stats["images_acquired"],
            images_skipped_no_valid_pixels=self._stats["images_skipped_no_valid_pixels"],
            batches_yielded=self._stats["batches_yielded"],
            cache_max_bytes=self.cache.max_bytes,
            cache_retention_policy=self.cache_retention_policy,
        )

    def __iter__(self) -> Iterator[CohortFeatureMiniBatch]:
        rng = np.random.default_rng(self.seed)
        for patient in self.train_patient_ids:
            self._stats["patients_started"] += 1
            patient_entries = self.entries_by_patient[patient]
            per_image = [self.samples_per_patient // len(patient_entries)] * len(patient_entries)
            for index in range(self.samples_per_patient % len(patient_entries)):
                per_image[index] += 1

            pending_ids: list[str] = []
            pending_b0: list[np.ndarray] = []
            pending_b1: list[np.ndarray] = []
            for item, requested in zip(patient_entries, per_image, strict=True):
                if requested == 0:
                    continue
                asset_id = str(item["asset_id"])
                member = self.members_by_asset_id[asset_id]
                archive = self.archives_by_name[member.archive_name]
                try:
                    with acquire_remote_mammo_mx_image(
                        asset_id=asset_id,
                        archive=archive,
                        member=member,
                        metadata_lookup=self.metadata_lookup,
                        dataset_record=self.dataset_record,
                        identity_key=self.identity_key,
                        identity_key_version=self.identity_key_version,
                        catalog=self.catalog,
                        provider=self.provider,
                        cache=self.cache,
                        expected_member_sha256=str(item["image_sha256"]),
                    ) as session:
                        if (
                            session.asset_id != asset_id
                            or session.patient_internal_id != patient
                            or session.source_file_sha256 != item["image_sha256"]
                        ):
                            raise RemoteCohortDataLoaderError(
                                "REMOTE_SESSION_ASSET_OR_PATIENT_BINDING_MISMATCH"
                            )
                        intensity, local_mean, local_std, valid = self.feature_extractor(
                            session.dicom_image,
                            dict(item),
                        )
                        arrays = tuple(
                            np.asarray(value)
                            for value in (intensity, local_mean, local_std, valid)
                        )
                        shape = tuple(session.dicom_image.pixels.shape)
                        if any(array.shape != shape for array in arrays):
                            raise RemoteCohortDataLoaderError(
                                "REMOTE_FEATURE_MAP_SHAPE_MISMATCH"
                            )
                        intensity, local_mean, local_std = arrays[:3]
                        valid = arrays[3].astype(bool, copy=False)
                        if not (
                            np.isfinite(intensity).all()
                            and np.isfinite(local_mean).all()
                            and np.isfinite(local_std).all()
                        ):
                            raise RemoteCohortDataLoaderError(
                                "REMOTE_FEATURE_MAP_NONFINITE"
                            )
                        valid_indices = np.flatnonzero(valid)
                        if not valid_indices.size:
                            self._stats["images_skipped_no_valid_pixels"] += 1
                            continue
                        selected_count = min(requested, valid_indices.size)
                        selected_indices = rng.choice(
                            valid_indices,
                            size=selected_count,
                            replace=False,
                        )
                        b0 = intensity.ravel()[selected_indices, None]
                        b1 = np.column_stack(
                            (
                                intensity.ravel()[selected_indices],
                                local_mean.ravel()[selected_indices],
                                local_std.ravel()[selected_indices],
                            )
                        )
                        self._stats["images_acquired"] += 1
                except MammoMXRemoteAIMEError as exc:
                    raise RemoteCohortDataLoaderError(exc.code) from exc
                except CohortDataLoaderError as exc:
                    raise RemoteCohortDataLoaderError(str(exc)) from exc

                # Feature arrays are now in memory; the raw image is no longer needed.
                if self.cache_retention_policy == "EVICT_AFTER_USE":
                    try:
                        self.cache.evict_asset(asset_id)
                    except StreamingAssetError as exc:
                        raise RemoteCohortDataLoaderError(
                            "REMOTE_CACHE_EVICTION_AFTER_LEASE_FAILED"
                        ) from exc

                pending_ids.append(asset_id)
                pending_b0.append(b0.astype(np.float64, copy=False))
                pending_b1.append(b1.astype(np.float64, copy=False))
                if len(pending_ids) >= self.image_batch_size:
                    self._stats["batches_yielded"] += 1
                    yield CohortFeatureMiniBatch(
                        patient_group_key=patient,
                        asset_ids=tuple(pending_ids),
                        b0_features=np.concatenate(pending_b0, axis=0),
                        b1_features=np.concatenate(pending_b1, axis=0),
                    )
                    pending_ids, pending_b0, pending_b1 = [], [], []

            if pending_ids:
                self._stats["batches_yielded"] += 1
                yield CohortFeatureMiniBatch(
                    patient_group_key=patient,
                    asset_ids=tuple(pending_ids),
                    b0_features=np.concatenate(pending_b0, axis=0),
                    b1_features=np.concatenate(pending_b1, axis=0),
                )
            self._stats["patients_completed"] += 1
