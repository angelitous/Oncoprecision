"""Patient-split-aware remote BCQE input adapters for Mammo-MX.

This module does not implement a second FCM algorithm. It resolves completed remote
AIME audit receipts into HMAC AssetRefs, binds them to a frozen patient split, then
calls the canonical local BCQE DICOM feature normalizer. Source DICOMs are processed
one at a time under bounded-cache leases.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator, Mapping, Protocol, Sequence

import numpy as np

from oncoprecision.datasets.mammo_mx import DATASET_ID, EXPECTED_VERSION
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_aime import (
    MammoMXRemoteAIMEError,
    acquire_remote_mammo_mx_image,
)
from oncoprecision.datasets.mammo_mx_remote_audit import RemoteMammoMXAuditJournal
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteMetadataLookup,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.training.bcqe_fcm import (
    BCQEFuzzyTrainingError,
    TASK_ID,
    _aggregate_summaries,
    _canonical_sha256,
    _feature_block,
    _fit_variant,
    _infer_image,
    _normalise_dicom_image_features,
    build_bcqe_fcm_configuration,
    _validate_fcm_protocol,
)
from oncoprecision.research_os import compute_protocol_sha256
from oncoprecision.experiments.bundle import resolve_bundle_component_path
from oncoprecision.experiments.execution import sha256_file
from oncoprecision.training.cohort_loader import CohortFeatureMiniBatch
from oncoprecision.training.streamed_bcqe import StreamedArtifactAssetRef


REMOTE_BCQE_FEATURE_VERSION = "remote-bcqe-b0-b1-features-1.0"
_REMOTE_ASSET_PREFIX = "mammo-mx-asset-hmac-sha256:"
_SHA256_RE = frozenset("0123456789abcdef")


class RemoteBCQEError(RuntimeError):
    """Fail-closed error at the remote BCQE source, split or lease boundary."""


class RemoteBCQEFeatureWriter(Protocol):
    """Durable Experiment Artifact Writer contract used before each lease is released."""

    def persist_result(
        self,
        asset: StreamedArtifactAssetRef,
        run_id: str,
        stage: str,
        model_version: str,
        result: Mapping[str, Any],
    ) -> str: ...


@dataclass(frozen=True)
class RemoteMammoMXFeatureAsset:
    """Sanitized audited reference; contains no raw ImageID or ZIP member path."""

    asset_id: str
    image_sha256: str
    pixel_sha256: str
    patient_internal_id: str
    source_split: str
    laterality: str
    view: str

    def __post_init__(self) -> None:
        digest = self.asset_id.removeprefix(_REMOTE_ASSET_PREFIX)
        if (
            not self.asset_id.startswith(_REMOTE_ASSET_PREFIX)
            or len(digest) != 64
            or any(char not in _SHA256_RE for char in digest)
        ):
            raise RemoteBCQEError("REMOTE_BCQE_ASSET_ID_INVALID")
        for value in (self.image_sha256, self.pixel_sha256):
            if (
                len(value) != 64
                or any(char not in _SHA256_RE for char in value)
            ):
                raise RemoteBCQEError("REMOTE_BCQE_SOURCE_HASH_INVALID")
        if (
            len(self.patient_internal_id) != 34
            or not self.patient_internal_id.startswith("p_")
            or any(char not in _SHA256_RE for char in self.patient_internal_id[2:])
        ):
            raise RemoteBCQEError("REMOTE_BCQE_PATIENT_PSEUDONYM_INVALID")
        if self.source_split not in {"TRAIN", "VALIDATION", "TEST"}:
            raise RemoteBCQEError("REMOTE_BCQE_SOURCE_SPLIT_INVALID")
        if self.laterality not in {"L", "R"} or self.view not in {"CC", "MLO"}:
            raise RemoteBCQEError("REMOTE_BCQE_SOURCE_VIEW_INVALID")


@dataclass(frozen=True)
class RemoteMammoMXAssetIndex:
    """Verified join of the canonical dataset manifest, journal and frozen split."""

    dataset_manifest_sha256: str
    audit_run_id: str
    audit_receipt_count: int
    frozen_split_sha256: str
    patient_counts_by_split: Mapping[str, int]
    image_counts_by_split: Mapping[str, int]
    assets: tuple[RemoteMammoMXFeatureAsset, ...]

    def by_patient(self, split: str) -> dict[str, tuple[RemoteMammoMXFeatureAsset, ...]]:
        if split not in {"TRAIN", "VALIDATION"}:
            raise RemoteBCQEError("SEALED_TEST_ASSET_MUST_NOT_BE_INDEXED_FOR_PROCESSING")
        groups: dict[str, list[RemoteMammoMXFeatureAsset]] = defaultdict(list)
        for asset in self.assets:
            if asset.source_split == split:
                groups[asset.patient_internal_id].append(asset)
        return {
            patient: tuple(sorted(items, key=lambda item: item.image_sha256))
            for patient, items in sorted(groups.items())
        }


@dataclass(frozen=True)
class RemoteMammoMXExperimentAssetRef:
    """Opaque structural reference accepted by ExperimentArtifactWriter."""

    asset_id: str
    dataset_id: str
    dataset_version: str
    source_split: str
    source_sha256: str | None


def _canonical_sha256(value: Any) -> str:
    import json

    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _digest(value: Any, error_code: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in _SHA256_RE for char in value)
    ):
        raise RemoteBCQEError(error_code)
    return value


def build_remote_bcqe_asset_index(
    *,
    dataset_manifest: Mapping[str, Any],
    audit_journal: RemoteMammoMXAuditJournal,
    audit_run_id: str,
    frozen_split_manifest: Mapping[str, Any],
    frozen_split_sha256: str,
) -> RemoteMammoMXAssetIndex:
    """Join manifest and journal by source hash, then map patient HMACs to frozen groups.

    BI-RADS and density fields are intentionally not inspected or returned. TEST
    identities remain represented by split counts, but no TEST AssetRef is exposed
    through the TRAIN/VALIDATION loader API.
    """
    manifest = dict(dataset_manifest)
    manifest_entries = manifest.get("entries")
    if not isinstance(manifest_entries, list) or not manifest_entries:
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_ENTRIES_MISSING")
    declared_manifest_sha256 = manifest.get("manifest_sha256")
    computed_manifest_sha256 = _canonical_sha256({
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    })
    if (
        declared_manifest_sha256 != computed_manifest_sha256
        or manifest.get("dataset_id") != DATASET_ID
        or manifest.get("source_version") != EXPECTED_VERSION
        or manifest.get("admission_status") != "ACCEPTED"
        or manifest.get("full_cohort_archive_coverage") is not True
        or manifest.get("patient_linkage_status")
        != "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK"
        or manifest.get("label_scope_status") != "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED"
    ):
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_MANIFEST_NOT_ELIGIBLE")

    split_digest = _digest(frozen_split_sha256, "FROZEN_SPLIT_SHA256_INVALID")
    split = dict(frozen_split_manifest)
    required_split_fields = {
        "schema_version",
        "split_id",
        "dataset_manifest_sha256",
        "data_scope",
        "split_unit",
        "split_strategy",
        "sealed_test_policy",
        "groups",
    }
    if (
        set(split) != required_split_fields
        or split.get("schema_version") != "1.0"
        or split.get("dataset_manifest_sha256") != declared_manifest_sha256
        or split.get("data_scope") != "RESEARCH_COHORT"
        or split.get("split_unit") != "PATIENT"
        or split.get("split_strategy") != "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        or split.get("sealed_test_policy") != "NO_TEST_ACCESS_BEFORE_FREEZE"
        or not isinstance(split.get("groups"), list)
        or not split["groups"]
    ):
        raise RemoteBCQEError("FROZEN_REMOTE_BCQE_SPLIT_CONTEXT_MISMATCH")

    run = audit_journal.run_summary(audit_run_id)
    receipts = audit_journal.entries(audit_run_id)
    if (
        run.get("run_state") != "COMPLETED"
        or run.get("dataset_id") != DATASET_ID
        or run.get("source_version") != EXPECTED_VERSION
        or run.get("expected_image_count") != len(manifest_entries)
        or len(receipts) != len(manifest_entries)
        or run.get("catalog_sha256") != manifest.get("remote_catalog_sha256")
        or run.get("metadata_csv_sha256") != manifest.get("metadata_sha256")
        or run.get("acquisition_manifest_sha256")
        != manifest.get("acquisition_manifest_sha256")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_RECEIPT_RUN_MISMATCH")

    entry_by_hash: dict[str, dict[str, Any]] = {}
    for entry in manifest_entries:
        if not isinstance(entry, dict):
            raise RemoteBCQEError("REMOTE_BCQE_DATASET_ENTRY_INVALID")
        image_hash = _digest(entry.get("image_sha256"), "REMOTE_BCQE_IMAGE_SHA256_INVALID")
        pixel_hash = _digest(entry.get("pixel_sha256"), "REMOTE_BCQE_PIXEL_SHA256_INVALID")
        patient = entry.get("patient_internal_id")
        if (
            not isinstance(patient, str)
            or len(patient) != 34
            or not patient.startswith("p_")
            or any(char not in _SHA256_RE for char in patient[2:])
            or image_hash in entry_by_hash
        ):
            raise RemoteBCQEError("REMOTE_BCQE_DATASET_ENTRY_IDENTITY_INVALID")
        entry_by_hash[image_hash] = {
            "image_sha256": image_hash,
            "pixel_sha256": pixel_hash,
            "patient_internal_id": patient,
        }

    receipt_by_hash: dict[str, dict[str, Any]] = {}
    for receipt in receipts:
        image_hash = _digest(
            receipt.get("image_sha256"),
            "REMOTE_BCQE_RECEIPT_IMAGE_SHA256_INVALID",
        )
        if image_hash in receipt_by_hash or receipt.get("intake_status") != "VALID":
            raise RemoteBCQEError("REMOTE_BCQE_AUDIT_RECEIPT_DUPLICATE_OR_INVALID")
        receipt_by_hash[image_hash] = receipt
    if set(receipt_by_hash) != set(entry_by_hash):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_MANIFEST_COVERAGE_MISMATCH")

    patients = sorted({item["patient_internal_id"] for item in entry_by_hash.values()})
    patient_digest_to_id = {
        hashlib.sha256(patient.encode("utf-8")).hexdigest(): patient
        for patient in patients
    }
    if len(patient_digest_to_id) != len(patients):
        raise RemoteBCQEError("REMOTE_BCQE_PATIENT_GROUP_HASH_COLLISION")

    group_to_split = {"TRAIN": "TRAIN", "VALIDATION": "VALIDATION", "TEST": "TEST"}
    split_by_patient: dict[str, str] = {}
    seen_groups: set[str] = set()
    for group in split["groups"]:
        if (
            not isinstance(group, dict)
            or set(group) != {"group_sha256", "partition"}
            or not isinstance(group.get("group_sha256"), str)
            or group["group_sha256"] in seen_groups
            or group.get("partition") not in group_to_split
        ):
            raise RemoteBCQEError("REMOTE_BCQE_FROZEN_SPLIT_GROUP_INVALID")
        patient = patient_digest_to_id.get(group["group_sha256"])
        if patient is None:
            raise RemoteBCQEError("REMOTE_BCQE_FROZEN_SPLIT_UNKNOWN_PATIENT")
        split_by_patient[patient] = group_to_split[group["partition"]]
        seen_groups.add(group["group_sha256"])
    if seen_groups != set(patient_digest_to_id):
        raise RemoteBCQEError("REMOTE_BCQE_FROZEN_SPLIT_PATIENT_COVERAGE_MISMATCH")
    if set(split_by_patient.values()) != {"TRAIN", "VALIDATION", "TEST"}:
        raise RemoteBCQEError("REMOTE_BCQE_FROZEN_SPLIT_HAS_EMPTY_PARTITION")

    result: list[RemoteMammoMXFeatureAsset] = []
    image_counts = {"TRAIN": 0, "VALIDATION": 0, "TEST": 0}
    patient_counts = {
        name: len({
            patient for patient, value in split_by_patient.items() if value == name
        })
        for name in ("TRAIN", "VALIDATION", "TEST")
    }
    for image_hash in sorted(entry_by_hash):
        manifest_entry = entry_by_hash[image_hash]
        receipt = receipt_by_hash[image_hash]
        if (
            receipt.get("pixel_sha256") != manifest_entry["pixel_sha256"]
            or receipt.get("patient_internal_id") != manifest_entry["patient_internal_id"]
        ):
            raise RemoteBCQEError("REMOTE_BCQE_AUDIT_RECEIPT_MANIFEST_ENTRY_DRIFT")
        asset_id = receipt.get("asset_id")
        patient = manifest_entry["patient_internal_id"]
        split_name = split_by_patient[patient]
        result.append(
            RemoteMammoMXFeatureAsset(
                asset_id=asset_id,
                image_sha256=image_hash,
                pixel_sha256=manifest_entry["pixel_sha256"],
                patient_internal_id=patient,
                source_split=split_name,
                laterality=receipt.get("laterality"),
                view=receipt.get("view"),
            )
        )
        image_counts[split_name] += 1

    return RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=str(declared_manifest_sha256),
        audit_run_id=audit_run_id,
        audit_receipt_count=len(receipts),
        frozen_split_sha256=split_digest,
        patient_counts_by_split=patient_counts,
        image_counts_by_split=image_counts,
        assets=tuple(result),
    )


class RemoteMammoMXCohortFeatureDataLoader:
    """TRAIN-only patient-balanced B0/B1 sampler using remote AIME sessions."""

    def __init__(
        self,
        *,
        asset_index: RemoteMammoMXAssetIndex,
        train_patient_ids: Sequence[str],
        archives_by_name: Mapping[str, MammoMXArchiveSpec],
        runtime_members_by_asset_id: Mapping[str, MammoMXRemoteMember],
        metadata_lookup: MammoMXRemoteMetadataLookup,
        dataset_record: DatasetRecord,
        identity_key: bytes,
        identity_key_version: str,
        catalog: MammoMXRemoteCatalog,
        provider: MammoMXRemoteZipProvider,
        cache: BoundedAssetCache,
        artifact_writer: RemoteBCQEFeatureWriter,
        experiment_run_id: str,
        samples_per_patient: int = 64,
        seed: int = 20261214,
        image_batch_size: int = 4,
    ) -> None:
        if (
            not train_patient_ids
            or len(train_patient_ids) != len(set(train_patient_ids))
            or samples_per_patient < 1
            or seed < 0
            or image_batch_size < 1
            or not experiment_run_id.strip()
        ):
            raise RemoteBCQEError("REMOTE_BCQE_TRAIN_LOADER_CONFIGURATION_INVALID")
        available_train_patients = {
            asset.patient_internal_id
            for asset in asset_index.assets
            if asset.source_split == "TRAIN"
        }
        if not set(train_patient_ids).issubset(available_train_patients):
            raise RemoteBCQEError("REMOTE_BCQE_TRAIN_PATIENT_SELECTION_MISMATCH")
        self.asset_index = asset_index
        self.train_patient_ids = tuple(sorted(train_patient_ids))
        self.entries_by_patient = asset_index.by_patient("TRAIN")
        self.archives_by_name = dict(archives_by_name)
        self.runtime_members_by_asset_id = dict(runtime_members_by_asset_id)
        self.metadata_lookup = metadata_lookup
        self.dataset_record = dataset_record
        self.identity_key = identity_key
        self.identity_key_version = identity_key_version
        self.catalog = catalog
        self.provider = provider
        self.cache = cache
        self.artifact_writer = artifact_writer
        self.experiment_run_id = experiment_run_id
        self.samples_per_patient = samples_per_patient
        self.seed = seed
        self.image_batch_size = image_batch_size

    def __iter__(self) -> Iterator[CohortFeatureMiniBatch]:
        rng = np.random.default_rng(self.seed)
        for patient in self.train_patient_ids:
            patient_entries = self.entries_by_patient.get(patient, ())
            if not patient_entries:
                raise RemoteBCQEError("REMOTE_BCQE_TRAIN_PATIENT_HAS_NO_ASSETS")
            per_image = [
                self.samples_per_patient // len(patient_entries)
            ] * len(patient_entries)
            for index in range(self.samples_per_patient % len(patient_entries)):
                per_image[index] += 1

            pending_ids: list[str] = []
            pending_b0: list[np.ndarray] = []
            pending_b1: list[np.ndarray] = []
            for asset, requested in zip(patient_entries, per_image, strict=True):
                if requested == 0:
                    continue
                member = self.runtime_members_by_asset_id.get(asset.asset_id)
                if member is None:
                    raise RemoteBCQEError("REMOTE_BCQE_RUNTIME_MEMBER_MISSING")
                archive = self.archives_by_name.get(member.archive_name)
                if archive is None:
                    raise RemoteBCQEError("REMOTE_BCQE_ARCHIVE_DESCRIPTOR_MISSING")
                try:
                    with acquire_remote_mammo_mx_image(
                        asset_id=asset.asset_id,
                        archive=archive,
                        member=member,
                        metadata_lookup=self.metadata_lookup,
                        dataset_record=self.dataset_record,
                        identity_key=self.identity_key,
                        identity_key_version=self.identity_key_version,
                        catalog=self.catalog,
                        provider=self.provider,
                        cache=self.cache,
                        expected_member_sha256=asset.image_sha256,
                    ) as session:
                        if session.patient_internal_id != asset.patient_internal_id:
                            raise RemoteBCQEError("REMOTE_BCQE_AIME_PATIENT_IDENTITY_MISMATCH")
                        if session.source_file_sha256 != asset.image_sha256:
                            raise RemoteBCQEError("REMOTE_BCQE_AIME_SOURCE_SHA256_MISMATCH")
                        expected = {
                            "image_sha256": asset.image_sha256,
                            "pixel_sha256": asset.pixel_sha256,
                        }
                        try:
                            intensity, local_mean, local_std, valid = (
                                _normalise_dicom_image_features(session.dicom_image, expected)
                            )
                        except BCQEFuzzyTrainingError as exc:
                            raise RemoteBCQEError(str(exc)) from exc

                        valid_indices = np.flatnonzero(valid)
                        if not valid_indices.size:
                            raise RemoteBCQEError("REMOTE_BCQE_IMAGE_HAS_NO_VALID_PIXELS")
                        selected_count = min(requested, valid_indices.size)
                        selected_indices = rng.choice(
                            valid_indices,
                            size=selected_count,
                            replace=False,
                        )
                        b0 = _feature_block(
                            "B0", intensity, local_mean, local_std, selected_indices
                        ).astype(np.float64, copy=False)
                        b1 = _feature_block(
                            "B1", intensity, local_mean, local_std, selected_indices
                        ).astype(np.float64, copy=False)

                        asset_ref = RemoteMammoMXExperimentAssetRef(
                            asset_id=asset.asset_id,
                            dataset_id=DATASET_ID,
                            dataset_version=EXPECTED_VERSION,
                            source_split="train",
                            source_sha256=asset.image_sha256,
                        )
                        result = {
                            "schema_version": "1.0",
                            "status": "REMOTE_BCQE_FEATURE_SAMPLE_PERSISTED",
                            "execution_scope": "TRAIN_ONLY_PATIENT_GROUPED",
                            "asset_id": asset.asset_id,
                            "patient_internal_id": asset.patient_internal_id,
                            "source_split": "TRAIN",
                            "source_sha256": asset.image_sha256,
                            "decoded_pixel_sha256": asset.pixel_sha256,
                            "sample_count": selected_count,
                            "valid_pixel_count": int(valid_indices.size),
                            "feature_profile": "BCQE_B0_B1_MODALITY_INTENSITY_LOCAL31",
                            "label_fields_used": [],
                            "_batch_features": {
                                "B0": b0.astype(np.float32, copy=False),
                                "B1": b1.astype(np.float32, copy=False),
                            },
                        }
                        result_reference = self.artifact_writer.persist_result(
                            asset_ref,
                            self.experiment_run_id,
                            "bcqe-train-features",
                            REMOTE_BCQE_FEATURE_VERSION,
                            result,
                        )
                        if (
                            not isinstance(result_reference, str)
                            or not result_reference.strip()
                        ):
                            raise RemoteBCQEError("REMOTE_BCQE_FEATURE_ARTIFACT_NOT_DURABLE")
                except MammoMXRemoteAIMEError as exc:
                    raise RemoteBCQEError(exc.code) from exc

                pending_ids.append(asset.asset_id)
                pending_b0.append(b0)
                pending_b1.append(b1)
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


@contextmanager
def open_remote_mammo_mx_research_image(
    *,
    asset: RemoteMammoMXFeatureAsset,
    allowed_splits: Sequence[str],
    archives_by_name: Mapping[str, MammoMXArchiveSpec],
    runtime_members_by_asset_id: Mapping[str, MammoMXRemoteMember],
    metadata_lookup: MammoMXRemoteMetadataLookup,
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
) -> Iterator[Any]:
    """Open one explicitly allowed TRAIN/VALIDATION asset under its cache lease."""
    allowed = set(allowed_splits)
    if not allowed or not allowed.issubset({"TRAIN", "VALIDATION"}):
        raise RemoteBCQEError("REMOTE_BCQE_ALLOWED_SPLITS_INVALID")
    if asset.source_split not in allowed:
        raise RemoteBCQEError("REMOTE_BCQE_ASSET_SPLIT_NOT_ALLOWED")
    member = runtime_members_by_asset_id.get(asset.asset_id)
    if member is None:
        raise RemoteBCQEError("REMOTE_BCQE_RUNTIME_MEMBER_MISSING")
    archive = archives_by_name.get(member.archive_name)
    if archive is None:
        raise RemoteBCQEError("REMOTE_BCQE_ARCHIVE_DESCRIPTOR_MISSING")
    try:
        with acquire_remote_mammo_mx_image(
            asset_id=asset.asset_id,
            archive=archive,
            member=member,
            metadata_lookup=metadata_lookup,
            dataset_record=dataset_record,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
            catalog=catalog,
            provider=provider,
            cache=cache,
            expected_member_sha256=asset.image_sha256,
        ) as session:
            if (
                session.patient_internal_id != asset.patient_internal_id
                or session.source_file_sha256 != asset.image_sha256
            ):
                raise RemoteBCQEError("REMOTE_BCQE_SOURCE_BINDING_MISMATCH")
            expected = {
                "image_sha256": asset.image_sha256,
                "pixel_sha256": asset.pixel_sha256,
            }
            try:
                feature_maps = _normalise_dicom_image_features(
                    session.dicom_image,
                    expected,
                )
            except BCQEFuzzyTrainingError as exc:
                raise RemoteBCQEError(str(exc)) from exc
            yield session, feature_maps
    except MammoMXRemoteAIMEError as exc:
        raise RemoteBCQEError(exc.code) from exc


@contextmanager
def open_remote_mammo_mx_validation_image(
    *,
    asset: RemoteMammoMXFeatureAsset,
    archives_by_name: Mapping[str, MammoMXArchiveSpec],
    runtime_members_by_asset_id: Mapping[str, MammoMXRemoteMember],
    metadata_lookup: MammoMXRemoteMetadataLookup,
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
) -> Iterator[Any]:
    """Open one VALIDATION image under lease; TEST references block before network."""
    if asset.source_split != "VALIDATION":
        raise RemoteBCQEError("SEALED_TEST_ASSET_MUST_NOT_BE_ACCESSED")
    with open_remote_mammo_mx_research_image(
        asset=asset,
        allowed_splits=("VALIDATION",),
        archives_by_name=archives_by_name,
        runtime_members_by_asset_id=runtime_members_by_asset_id,
        metadata_lookup=metadata_lookup,
        dataset_record=dataset_record,
        identity_key=identity_key,
        identity_key_version=identity_key_version,
        catalog=catalog,
        provider=provider,
        cache=cache,
    ) as session_and_features:
        yield session_and_features

