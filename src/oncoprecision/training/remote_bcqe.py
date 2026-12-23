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
import tempfile
from typing import Any, Iterator, Mapping, Protocol, Sequence

import numpy as np

from oncoprecision.datasets.mammo_mx import COHORT_ARCHIVES, DATASET_ID, EXPECTED_VERSION
from oncoprecision.datasets.mammo_mx_remote import (
    MammoMXArchiveSpec,
    MammoMXRemoteError,
    MammoMXRemoteMember,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.mammo_mx_remote_aime import (
    MammoMXRemoteAIMEError,
    acquire_remote_mammo_mx_image,
)
from oncoprecision.datasets.mammo_mx_remote_audit import (
    RemoteMammoMXAuditJournal,
    _execution_configuration,
    _implementation_manifest,
    _safe_output_directory,
)
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteCatalog,
    MammoMXRemoteCatalogError,
    MammoMXRemoteMetadataLookup,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)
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
    _git_provenance,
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


def _remote_fcm_audit_report_is_eligible(
    report: Mapping[str, Any],
    receipt: Mapping[str, Any],
) -> bool:
    """Keep unsupervised FCM eligibility separate from supervised D1-D4 support."""
    return (
        report.get("status") in {"AUDITED", "CLASS_COVERAGE_INCOMPLETE"}
        and report.get("full_cohort_archive_coverage") is True
        and report.get("remote_fcm_eligible") is True
        and receipt.get("full_cohort_archive_coverage") is True
        and receipt.get("remote_fcm_eligible") is True
    )


def _evict_remote_asset_after_use(
    cache: BoundedAssetCache,
    asset_id: str,
    retention_policy: str,
) -> None:
    if retention_policy != "EVICT_AFTER_USE" or not cache.contains(asset_id):
        return
    try:
        cache.evict_asset(asset_id)
    except StreamingAssetError as exc:
        if str(exc) != "CACHE_ASSET_HAS_ACTIVE_LEASE":
            raise RemoteBCQEError("REMOTE_BCQE_CACHE_EVICTION_FAILED") from exc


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

    def load_result(
        self,
        asset: StreamedArtifactAssetRef,
        stage: str,
        model_version: str,
    ) -> dict[str, Any] | None: ...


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
        if not isinstance(self.asset_id, str):
            raise RemoteBCQEError("REMOTE_BCQE_ASSET_ID_INVALID")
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
    """TRAIN/VALIDATION AssetRefs plus aggregate counts for the sealed TEST partition.

    Raw TEST AssetRefs are deliberately discarded during index construction; only
    TEST patient/image counts survive so coverage can be audited without exposing
    TEST asset identifiers to downstream loaders.
    """

    dataset_manifest_sha256: str
    audit_run_id: str
    audit_receipt_count: int
    frozen_split_sha256: str
    patient_counts_by_split: Mapping[str, int]
    image_counts_by_split: Mapping[str, int]
    assets: tuple[RemoteMammoMXFeatureAsset, ...]
    metadata_csv_sha256: str = ""
    remote_catalog_sha256: str = ""
    acquisition_manifest_sha256: str = ""
    audit_code_manifest_sha256: str = ""
    audit_execution_config_sha256: str = ""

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
    frozen_split_manifest_bytes: bytes,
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
    if not isinstance(frozen_split_manifest_bytes, bytes) or not frozen_split_manifest_bytes:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_BYTES_INVALID")
    if hashlib.sha256(frozen_split_manifest_bytes).hexdigest() != split_digest:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_FILE_HASH_MISMATCH")
    try:
        serialized_split = json.loads(frozen_split_manifest_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_BYTES_INVALID") from exc
    split = dict(frozen_split_manifest)
    if not isinstance(serialized_split, dict) or serialized_split != split:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_BYTES_CONTENT_MISMATCH")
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
    run_catalog_sha256 = _digest(
        run.get("catalog_sha256"),
        "REMOTE_BCQE_AUDIT_CATALOG_SHA256_INVALID",
    )
    declared_catalog_sha256 = manifest.get("remote_catalog_sha256")
    if (
        run.get("run_state") != "COMPLETED"
        or run.get("dataset_id") != DATASET_ID
        or run.get("source_version") != EXPECTED_VERSION
        or run.get("expected_image_count") != len(manifest_entries)
        or len(receipts) != len(manifest_entries)
        or (
            declared_catalog_sha256 is not None
            and declared_catalog_sha256 != run_catalog_sha256
        )
        or run.get("metadata_csv_sha256") != manifest.get("metadata_sha256")
        or run.get("acquisition_manifest_sha256")
        != manifest.get("acquisition_manifest_sha256")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_RECEIPT_RUN_MISMATCH")

    audit_code_manifest_sha256 = _digest(
        run.get("code_manifest_sha256"),
        "REMOTE_BCQE_AUDIT_CODE_MANIFEST_SHA256_INVALID",
    )
    audit_execution_config_sha256 = _digest(
        run.get("execution_config_sha256"),
        "REMOTE_BCQE_AUDIT_EXECUTION_CONFIG_SHA256_INVALID",
    )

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
        image_counts[split_name] += 1
        if split_name == "TEST":
            # Preserve split coverage counts, not TEST HMAC AssetRefs.
            continue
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

    return RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=str(declared_manifest_sha256),
        audit_run_id=audit_run_id,
        audit_receipt_count=len(receipts),
        frozen_split_sha256=split_digest,
        patient_counts_by_split=patient_counts,
        image_counts_by_split=image_counts,
        assets=tuple(result),
        metadata_csv_sha256=str(manifest["metadata_sha256"]),
        remote_catalog_sha256=run_catalog_sha256,
        acquisition_manifest_sha256=str(manifest["acquisition_manifest_sha256"]),
        audit_code_manifest_sha256=audit_code_manifest_sha256,
        audit_execution_config_sha256=audit_execution_config_sha256,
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
        cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
    ) -> None:
        if (
            not train_patient_ids
            or len(train_patient_ids) != len(set(train_patient_ids))
            or samples_per_patient < 1
            or seed < 0
            or image_batch_size < 1
            or cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}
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
        self.cache_retention_policy = cache_retention_policy

    def __iter__(self) -> Iterator[CohortFeatureMiniBatch]:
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
                asset_ref = RemoteMammoMXExperimentAssetRef(
                    asset_id=asset.asset_id,
                    dataset_id=DATASET_ID,
                    dataset_version=EXPECTED_VERSION,
                    source_split="train",
                    source_sha256=asset.image_sha256,
                )
                load_result = getattr(self.artifact_writer, "load_result", None)
                cached = (
                    load_result(
                        asset_ref,
                        "bcqe-train-features",
                        REMOTE_BCQE_FEATURE_VERSION,
                    )
                    if callable(load_result)
                    else None
                )
                if cached is not None:
                    summary = cached.get("summary")
                    arrays = cached.get("arrays")
                    if (
                        not isinstance(summary, Mapping)
                        or not isinstance(arrays, Mapping)
                        or summary.get("status") != "REMOTE_BCQE_FEATURE_SAMPLE_PERSISTED"
                        or summary.get("execution_scope") != "TRAIN_ONLY_PATIENT_GROUPED"
                        or summary.get("asset_id") != asset.asset_id
                        or summary.get("patient_internal_id") != asset.patient_internal_id
                        or summary.get("source_split") != "TRAIN"
                        or summary.get("source_sha256") != asset.image_sha256
                        or summary.get("decoded_pixel_sha256") != asset.pixel_sha256
                        or isinstance(summary.get("valid_pixel_count"), bool)
                        or not isinstance(summary.get("valid_pixel_count"), int)
                        or summary["valid_pixel_count"] < 1
                        or summary.get("sample_count") != min(requested, summary["valid_pixel_count"])
                        or set(arrays) != {"B0", "B1"}
                    ):
                        raise RemoteBCQEError("REMOTE_BCQE_CACHED_FEATURE_CONTEXT_MISMATCH")
                    selected_count = int(summary["sample_count"])
                    b0 = np.asarray(arrays["B0"], dtype=np.float64)
                    b1 = np.asarray(arrays["B1"], dtype=np.float64)
                    if (
                        selected_count < 1
                        or b0.shape != (selected_count, 1)
                        or b1.shape != (selected_count, 3)
                        or not np.isfinite(b0).all()
                        or not np.isfinite(b1).all()
                    ):
                        raise RemoteBCQEError("REMOTE_BCQE_CACHED_FEATURE_SHAPE_INVALID")
                else:
                    member = self.runtime_members_by_asset_id.get(asset.asset_id)
                    if member is None:
                        raise RemoteBCQEError("REMOTE_BCQE_RUNTIME_MEMBER_MISSING")
                    archive = self.archives_by_name.get(member.archive_name)
                    if archive is None:
                        raise RemoteBCQEError("REMOTE_BCQE_ARCHIVE_DESCRIPTOR_MISSING")
                    cache_lease_acquired = False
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
                            cache_lease_acquired = True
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
                            asset_seed = int(asset.image_sha256[:16], 16)
                            image_rng = np.random.default_rng(
                                np.random.SeedSequence([self.seed, asset_seed])
                            )
                            selected_indices = image_rng.choice(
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
                                "sampling_seed": self.seed,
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
                            if not isinstance(result_reference, str) or not result_reference.strip():
                                raise RemoteBCQEError("REMOTE_BCQE_FEATURE_ARTIFACT_NOT_DURABLE")
                    except MammoMXRemoteAIMEError as exc:
                        raise RemoteBCQEError(exc.code) from exc
                    finally:
                        if cache_lease_acquired:
                            _evict_remote_asset_after_use(
                                self.cache,
                                asset.asset_id,
                                self.cache_retention_policy,
                            )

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
    cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
) -> Iterator[Any]:
    """Open one explicitly allowed TRAIN/VALIDATION asset under its cache lease."""
    if cache_retention_policy not in {"RETAIN_UNTIL_PRESSURE", "EVICT_AFTER_USE"}:
        raise RemoteBCQEError("REMOTE_BCQE_CACHE_RETENTION_POLICY_INVALID")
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
    cache_lease_acquired = False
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
            cache_lease_acquired = True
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
    finally:
        if cache_lease_acquired:
            _evict_remote_asset_after_use(cache, asset.asset_id, cache_retention_policy)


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
    cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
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
        cache_retention_policy=cache_retention_policy,
    ) as session_and_features:
        yield session_and_features



def _nested_value(value: Mapping[str, Any], path: Sequence[str]) -> Any:
    current: Any = value
    for part in path:
        if not isinstance(current, Mapping) or part not in current:
            raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_CONFIGURATION_PATH_MISSING")
        current = current[part]
    return current


def _set_nested_value(target: dict[str, Any], path: Sequence[str], value: Any) -> None:
    if not path or any(not isinstance(part, str) or not part for part in path):
        raise RemoteBCQEError("REMOTE_BCQE_RUN_BINDING_PATH_INVALID")
    current = target
    for part in path[:-1]:
        child = current.get(part)
        if child is None:
            child = {}
            current[part] = child
        if not isinstance(child, dict):
            raise RemoteBCQEError("REMOTE_BCQE_RUN_BINDING_PATH_CONFLICT")
        current = child
    leaf = path[-1]
    if leaf in current and current[leaf] != value:
        raise RemoteBCQEError("REMOTE_BCQE_RUN_BINDING_VALUE_CONFLICT")
    current[leaf] = value


def _write_remote_json(path: Path, payload: Mapping[str, Any]) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise RemoteBCQEError("REMOTE_BCQE_OUTPUT_SYMLINK_REJECTED")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                dict(payload),
                stream,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_remote_code_provenance(
    repository_root: Path,
    experiment_manifest: Any,
) -> None:
    """Require the exact clean source commit/tree frozen in the active experiment bundle."""
    try:
        observed_commit_sha, observed_tree_sha = _git_provenance(repository_root)
    except BCQEFuzzyTrainingError as exc:
        raise RemoteBCQEError(str(exc)) from exc
    payload = experiment_manifest.payload
    if (
        observed_commit_sha != payload.get("code_commit_sha")
        or observed_tree_sha != payload.get("code_tree_sha")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_EXECUTED_CODE_PROVENANCE_MISMATCH")


def _validate_remote_fcm_bundle(
    *,
    experiment_writer: Any,
    bundle_path: str | Path,
    repository_root: str | Path,
    protocol_snapshot_path: str | Path,
    asset_index: RemoteMammoMXAssetIndex,
    split_audit_sha256: str,
    bcqe_configuration_path: Sequence[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Validate all bundle, protocol, source, split and endpoint bindings before I/O."""
    from oncoprecision.experiments.registry import ExperimentManifest
    from oncoprecision.experiments.training_result import _load_adapter_configuration

    repository = Path(repository_root).expanduser().resolve(strict=True)
    bundle_candidate = Path(bundle_path).expanduser()
    if bundle_candidate.is_absolute():
        try:
            bundle_relative = bundle_candidate.relative_to(repository)
        except ValueError as exc:
            raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_OUTSIDE_REPOSITORY") from exc
    else:
        bundle_relative = bundle_candidate
    unresolved_bundle_file = repository / bundle_relative
    if unresolved_bundle_file.is_symlink() or any(
        parent.is_symlink() for parent in unresolved_bundle_file.parents
    ):
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_PATH_SYMLINK")
    bundle_file = unresolved_bundle_file.resolve(strict=True)
    try:
        bundle_file.relative_to(repository)
    except ValueError as exc:
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_PATH_INVALID") from exc

    try:
        protocol, protocol_path, protocol_file_sha256 = _validate_fcm_protocol(
            repository,
            protocol_snapshot_path=protocol_snapshot_path,
        )
    except BCQEFuzzyTrainingError as exc:
        raise RemoteBCQEError(str(exc)) from exc
    if protocol.get("status") not in {"FROZEN", "PREREGISTERED"}:
        raise RemoteBCQEError("REMOTE_BCQE_PROTOCOL_NOT_FROZEN")
    protocol_sha256 = compute_protocol_sha256(protocol)

    context = experiment_writer.registry.get_active_run_context(
        experiment_writer.experiment_id
    )
    manifest = ExperimentManifest.from_dict(dict(context["manifest"]))
    _verify_remote_code_provenance(repository, manifest)
    bundle_receipt = context.get("bundle_receipt")
    start_receipt = context.get("start_receipt")
    if (
        not isinstance(bundle_receipt, Mapping)
        or not isinstance(start_receipt, Mapping)
        or context.get("experiment_id") != experiment_writer.experiment_id
        or start_receipt.get("run_id") != getattr(experiment_writer, "run_id", None)
        or bundle_receipt.get("manifest_sha256") != manifest.sha256
        or start_receipt.get("manifest_sha256") != manifest.sha256
        or start_receipt.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
        or sha256_file(bundle_file) != bundle_receipt.get("bundle_sha256")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_ACTIVE_REGISTRY_BUNDLE_RECEIPT_MISMATCH")
    if (
        manifest.payload["protocol_id"] != protocol.get("protocol_id")
        or manifest.payload["protocol_status"] not in {"FROZEN", "PREREGISTERED"}
        or manifest.payload["protocol_sha256"] != protocol_sha256
        or manifest.payload["dataset_id"] != DATASET_ID
        or manifest.payload["dataset_version"] != EXPECTED_VERSION
        or manifest.payload["dataset_manifest_sha256"] != asset_index.dataset_manifest_sha256
        or manifest.payload["split_manifest_sha256"] != asset_index.frozen_split_sha256
        or manifest.payload["split_audit_sha256"] != split_audit_sha256
        or manifest.payload["split_unit"] != "PATIENT"
        or manifest.payload["data_scope"] != "RESEARCH_COHORT"
    ):
        raise RemoteBCQEError("REMOTE_BCQE_EXPERIMENT_MANIFEST_CONTEXT_MISMATCH")
    if (
        not isinstance(split_audit_sha256, str)
        or len(split_audit_sha256) != 64
        or any(char not in _SHA256_RE for char in split_audit_sha256)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_SPLIT_AUDIT_SHA256_INVALID")

    config_path = resolve_bundle_component_path(
        bundle_relative,
        repository,
        "config_path",
    )
    if sha256_file(config_path) != manifest.payload["config_sha256"]:
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_CONFIGURATION_HASH_MISMATCH")
    try:
        bundle_config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_CONFIGURATION_INVALID") from exc
    if (
        not isinstance(bundle_config, dict)
        or bundle_config.get("schema_version") != "1.0"
        or set(bundle_config) != {"schema_version", "random_seeds", "parameters"}
        or bundle_config.get("random_seeds") != manifest.payload["random_seeds"]
        or not isinstance(bundle_config.get("parameters"), dict)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_CONFIGURATION_SCHEMA_INVALID")
    declared_configuration = _nested_value(bundle_config, bcqe_configuration_path)
    if not isinstance(declared_configuration, dict):
        raise RemoteBCQEError("REMOTE_BCQE_FCM_CONFIGURATION_NOT_OBJECT")

    required_configuration = set(build_bcqe_fcm_configuration(frozen_split=True))
    if set(declared_configuration) != required_configuration:
        raise RemoteBCQEError("REMOTE_BCQE_FCM_CONFIGURATION_FIELDS_MISMATCH")
    try:
        expected_configuration = build_bcqe_fcm_configuration(
            seed=declared_configuration["seed"],
            samples_per_patient=declared_configuration["samples_per_patient"],
            max_iterations=declared_configuration["max_iterations"],
            stability_repeats=declared_configuration["stability_repeats"],
            inference_batch_pixels=declared_configuration["inference_batch_pixels"],
            uncertain_threshold=declared_configuration["uncertain_membership_threshold"],
            map_images_per_split=declared_configuration["map_images_per_split"],
            map_side=declared_configuration["map_side"],
            minimum_patients=declared_configuration["minimum_patients"],
            frozen_split=True,
            image_batch_size=declared_configuration["image_batch_size"],
            cache_retention_policy=declared_configuration["cache_retention_policy"],
        )
    except (TypeError, ValueError, KeyError) as exc:
        raise RemoteBCQEError("REMOTE_BCQE_FCM_CONFIGURATION_INVALID") from exc
    if declared_configuration != expected_configuration:
        raise RemoteBCQEError("REMOTE_BCQE_FCM_CONFIGURATION_NOT_CANONICAL")
    seeds = manifest.payload["random_seeds"]
    if (
        seeds.get("fcm") != declared_configuration["seed"]
        or seeds.get("b1") != declared_configuration["seed"] + 1000
    ):
        raise RemoteBCQEError("REMOTE_BCQE_FROZEN_RANDOM_SEED_MISMATCH")
    if set(asset_index.patient_counts_by_split) != {"TRAIN", "VALIDATION", "TEST"}:
        raise RemoteBCQEError("REMOTE_BCQE_PATIENT_SPLIT_INVENTORY_INVALID")
    if set(asset_index.image_counts_by_split) != {"TRAIN", "VALIDATION", "TEST"}:
        raise RemoteBCQEError("REMOTE_BCQE_IMAGE_SPLIT_INVENTORY_INVALID")
    if (
        min(asset_index.patient_counts_by_split.values()) < 1
        or sum(asset_index.patient_counts_by_split.values())
        < declared_configuration["minimum_patients"]
    ):
        raise RemoteBCQEError("REMOTE_BCQE_PATIENT_SPLIT_NOT_FEASIBLE")

    result_adapter = bundle_config["parameters"].get("training_result_adapter")
    if not isinstance(result_adapter, dict):
        raise RemoteBCQEError("REMOTE_BCQE_TRAINING_RESULT_ADAPTER_NOT_PREREGISTERED")
    endpoint_bindings = result_adapter.get("endpoint_bindings")
    endpoint_ids = [item.get("endpoint_id") for item in endpoint_bindings or [] if isinstance(item, dict)]
    if set(endpoint_ids) != set(manifest.payload["endpoint_ids"]):
        raise RemoteBCQEError("REMOTE_BCQE_ENDPOINT_BINDINGS_DO_NOT_MATCH_EXPERIMENT")
    supported_metrics = {
        "B0_train_stability_ari_mean",
        "B0_train_stability_ari_min",
        "B1_train_stability_ari_mean",
        "B1_train_stability_ari_min",
        "B0_validation_cluster_0_fraction",
        "B0_validation_cluster_1_fraction",
        "B0_validation_uncertain_pixel_fraction",
        "B0_validation_mean_normalized_membership_entropy",
        "B1_validation_cluster_0_fraction",
        "B1_validation_cluster_1_fraction",
        "B1_validation_uncertain_pixel_fraction",
        "B1_validation_mean_normalized_membership_entropy",
    }
    supported_sample_sizes = {
        "training_patients",
        "validation_patients",
        "training_images",
        "validation_images",
        "training_valid_pixels",
        "validation_valid_pixels",
    }
    if not isinstance(endpoint_bindings, list) or not endpoint_bindings:
        raise RemoteBCQEError("REMOTE_BCQE_ENDPOINT_BINDINGS_INVALID")
    for binding in endpoint_bindings:
        if (
            not isinstance(binding, dict)
            or not isinstance(binding.get("metric_path"), list)
            or binding["metric_path"][:1] != ["metrics"]
            or binding["metric_path"][-1] not in supported_metrics
            or not isinstance(binding.get("sample_size_path"), list)
            or binding["sample_size_path"][:1] != ["sample_sizes"]
            or binding["sample_size_path"][-1] not in supported_sample_sizes
            or binding.get("uncertainty") is not None
        ):
            raise RemoteBCQEError("REMOTE_BCQE_PREREGISTERED_ENDPOINT_NOT_SUPPORTED_BY_FCM")
    try:
        _validated_config, validated_adapter = _load_adapter_configuration(
            bundle_path=bundle_relative,
            repository_root=repository,
            manifest=manifest,
        )
    except ValueError as exc:
        raise RemoteBCQEError("REMOTE_BCQE_TRAINING_RESULT_ADAPTER_INVALID") from exc
    return context, protocol, bundle_config, protocol_file_sha256, validated_adapter


@dataclass(frozen=True)
class RemoteMammoMXBCQEExecutionContext:
    """Fully reconciled, in-memory source context prepared from one completed audit."""

    asset_index: RemoteMammoMXAssetIndex
    archives_by_name: Mapping[str, MammoMXArchiveSpec]
    runtime_members_by_asset_id: Mapping[str, MammoMXRemoteMember]
    metadata_lookup: MammoMXRemoteMetadataLookup
    audit_receipt: Mapping[str, Any]
    audit_report: Mapping[str, Any]
    acquisition_manifest: Mapping[str, Any]
    dataset_manifest_path: Path
    audit_output_directory: Path
    frozen_split_manifest_path: Path
    frozen_split_manifest_bytes_sha256: str


def _read_remote_json(path: Path, error_code: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise RemoteBCQEError(error_code)
            value[key] = item
        return value

    try:
        value = json.loads(
            path.read_bytes(),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(
                RemoteBCQEError(error_code)
            ),
        )
    except RemoteBCQEError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteBCQEError(error_code) from exc
    if not isinstance(value, dict):
        raise RemoteBCQEError(error_code)
    return value


def _resolve_remote_external_file(
    path: str | Path,
    repository_root: Path,
    error_code: str,
) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise RemoteBCQEError(f"{error_code}_SYMLINK_REJECTED")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(repository_root)
    except ValueError as exc:
        raise RemoteBCQEError(f"{error_code}_MUST_BE_OUTSIDE_REPOSITORY") from exc
    except OSError as exc:
        raise RemoteBCQEError(f"{error_code}_NOT_FOUND") from exc
    if not resolved.is_file():
        raise RemoteBCQEError(f"{error_code}_NOT_REGULAR_FILE")
    return resolved


def _preflight_remote_bcqe_preregistration(
    *,
    experiment_writer: Any,
    bundle_path: str | Path,
    repository_root: str | Path,
    protocol_snapshot_path: str | Path,
    frozen_split_manifest_path: str | Path,
    frozen_split_manifest_sha256: str,
) -> tuple[Path, Path, dict[str, Any], dict[str, Any], bytes]:
    """Validate protocol, code, bundle and exact split bytes before any Range request."""
    from oncoprecision.experiments.registry import ExperimentManifest
    from oncoprecision.experiments.training_result import _load_adapter_configuration

    try:
        repository = Path(repository_root).expanduser().resolve(strict=True)
    except OSError as exc:
        raise RemoteBCQEError("REMOTE_BCQE_REPOSITORY_ROOT_INVALID") from exc
    if not repository.is_dir():
        raise RemoteBCQEError("REMOTE_BCQE_REPOSITORY_ROOT_INVALID")

    split_file = _resolve_remote_external_file(
        frozen_split_manifest_path,
        repository,
        "REMOTE_BCQE_FROZEN_SPLIT_FILE",
    )
    split_bytes = split_file.read_bytes()
    split_sha256 = _digest(
        frozen_split_manifest_sha256,
        "FROZEN_SPLIT_SHA256_INVALID",
    )
    if hashlib.sha256(split_bytes).hexdigest() != split_sha256:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_FILE_HASH_MISMATCH")
    try:
        split_value = json.loads(split_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_BYTES_INVALID") from exc
    if not isinstance(split_value, dict):
        raise RemoteBCQEError("FROZEN_SPLIT_MANIFEST_BYTES_INVALID")

    try:
        protocol, _protocol_path, _protocol_file_sha256 = _validate_fcm_protocol(
            repository,
            protocol_snapshot_path=protocol_snapshot_path,
        )
    except BCQEFuzzyTrainingError as exc:
        raise RemoteBCQEError(str(exc)) from exc
    if protocol.get("status") not in {"FROZEN", "PREREGISTERED"}:
        raise RemoteBCQEError("REMOTE_BCQE_PROTOCOL_NOT_FROZEN")

    bundle_candidate = Path(bundle_path).expanduser()
    if bundle_candidate.is_absolute():
        try:
            bundle_relative = bundle_candidate.relative_to(repository)
        except ValueError as exc:
            raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_OUTSIDE_REPOSITORY") from exc
    else:
        bundle_relative = bundle_candidate
    unresolved_bundle = repository / bundle_relative
    if unresolved_bundle.is_symlink() or any(
        parent.is_symlink() for parent in unresolved_bundle.parents
    ):
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_PATH_SYMLINK")
    try:
        bundle_file = unresolved_bundle.resolve(strict=True)
        bundle_file.relative_to(repository)
    except (OSError, ValueError) as exc:
        raise RemoteBCQEError("REMOTE_BCQE_BUNDLE_PATH_INVALID") from exc

    context = experiment_writer.registry.get_active_run_context(
        experiment_writer.experiment_id
    )
    manifest = ExperimentManifest.from_dict(dict(context["manifest"]))
    try:
        observed_commit, observed_tree = _git_provenance(repository)
    except BCQEFuzzyTrainingError as exc:
        raise RemoteBCQEError(str(exc)) from exc

    bundle_receipt = context.get("bundle_receipt")
    start_receipt = context.get("start_receipt")
    if (
        observed_commit != manifest.payload["code_commit_sha"]
        or observed_tree != manifest.payload["code_tree_sha"]
        or not isinstance(bundle_receipt, Mapping)
        or not isinstance(start_receipt, Mapping)
        or context.get("experiment_id") != experiment_writer.experiment_id
        or start_receipt.get("run_id") != getattr(experiment_writer, "run_id", None)
        or bundle_receipt.get("manifest_sha256") != manifest.sha256
        or start_receipt.get("manifest_sha256") != manifest.sha256
        or start_receipt.get("bundle_sha256") != bundle_receipt.get("bundle_sha256")
        or sha256_file(bundle_file) != bundle_receipt.get("bundle_sha256")
        or manifest.payload["protocol_id"] != protocol.get("protocol_id")
        or manifest.payload["protocol_status"] not in {"FROZEN", "PREREGISTERED"}
        or manifest.payload["protocol_sha256"] != compute_protocol_sha256(protocol)
        or manifest.payload["dataset_id"] != DATASET_ID
        or manifest.payload["dataset_version"] != EXPECTED_VERSION
        or manifest.payload["split_manifest_sha256"] != split_sha256
        or manifest.payload["split_unit"] != "PATIENT"
        or manifest.payload["data_scope"] != "RESEARCH_COHORT"
    ):
        raise RemoteBCQEError("REMOTE_BCQE_ACTIVE_REGISTRY_OR_PROTOCOL_BINDING_MISMATCH")

    try:
        _config, _adapter = _load_adapter_configuration(
            bundle_path=bundle_relative,
            repository_root=repository,
            manifest=manifest,
        )
    except ValueError as exc:
        raise RemoteBCQEError("REMOTE_BCQE_TRAINING_RESULT_ADAPTER_INVALID") from exc
    return repository, bundle_file, manifest.payload, split_value, split_bytes


def prepare_remote_mammo_mx_bcqe_context(
    *,
    metadata_csv_path: str | Path,
    archives: Sequence[MammoMXArchiveSpec],
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
    journal_path: str | Path,
    audit_output_directory: str | Path,
    frozen_split_manifest_path: str | Path,
    frozen_split_manifest_sha256: str,
    experiment_writer: Any,
    bundle_path: str | Path,
    repository_root: str | Path,
    protocol_snapshot_path: str | Path,
) -> RemoteMammoMXBCQEExecutionContext:
    """Reconstruct one completed audit's remote AssetRefs before a BCQE campaign.

    Order is intentional:
      1. Validate the frozen protocol, exact bundle/Registry receipts, code/tree and split bytes.
      2. Validate external audit receipts, manifests, journal and release hashes.
      3. Parse Metadata.csv once into an in-memory HMAC lookup.
      4. Only then issue Range reads for the thirteen ZIP central directories and bind
         their locators to the persistent privacy-preserving catalog.
      5. Join the completed journal receipts to the frozen patient split.

    No image member body is fetched during preparation. The first DICOM member request
    happens later in run_remote_bcqe_fcm(), after the same preflight is repeated.
    """
    try:
        dataset_record.validate()
    except (TypeError, ValueError) as exc:
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if (
        dataset_record.dataset_id != DATASET_ID
        or dataset_record.version != EXPECTED_VERSION
        or dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
    ):
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_GOVERNANCE_NOT_ACCEPTED")
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise RemoteBCQEError("REMOTE_BCQE_IDENTITY_KEY_INVALID")
    if (
        not isinstance(identity_key_version, str)
        or metadata_csv_path is None
        or not identity_key_version.strip()
    ):
        raise RemoteBCQEError("REMOTE_BCQE_PREPARATION_INPUT_INVALID")

    (
        repository,
        _bundle_file,
        _experiment_manifest,
        frozen_split,
        frozen_split_bytes,
    ) = _preflight_remote_bcqe_preregistration(
        experiment_writer=experiment_writer,
        bundle_path=bundle_path,
        repository_root=repository_root,
        protocol_snapshot_path=protocol_snapshot_path,
        frozen_split_manifest_path=frozen_split_manifest_path,
        frozen_split_manifest_sha256=frozen_split_manifest_sha256,
    )

    metadata_file = _resolve_remote_external_file(
        metadata_csv_path,
        repository,
        "REMOTE_BCQE_METADATA_CSV",
    )
    journal_file = _resolve_remote_external_file(
        journal_path,
        repository,
        "REMOTE_BCQE_AUDIT_JOURNAL",
    )
    split_file = _resolve_remote_external_file(
        frozen_split_manifest_path,
        repository,
        "REMOTE_BCQE_FROZEN_SPLIT_FILE",
    )
    audit_output = _safe_output_directory(audit_output_directory)
    if not audit_output.is_dir():
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_OUTPUT_DIRECTORY_INVALID")

    metadata_bytes = metadata_file.read_bytes()
    metadata_sha256 = hashlib.sha256(metadata_bytes).hexdigest()
    split_sha256 = hashlib.sha256(frozen_split_bytes).hexdigest()
    archive_sequence = tuple(archives)
    archives_by_name = {item.name: item for item in archive_sequence}
    if (
        len(archives_by_name) != len(archive_sequence)
        or set(archives_by_name) != set(COHORT_ARCHIVES)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_REMOTE_ARCHIVE_SET_INCOMPLETE")

    manifest_path = audit_output / "bcqe_density_dataset_manifest.json"
    receipt_path = audit_output / "mammo_mx_remote_audit_receipt.json"
    report_path = audit_output / "bcqe_density_audit_report.json"
    acquisition_path = audit_output / "mammo_mx_acquisition_manifest.json"
    implementation_path = audit_output / "mammo_mx_audit_implementation_manifest.json"
    execution_config_path = audit_output / "mammo_mx_audit_execution_config.json"
    for required in (
        manifest_path,
        receipt_path,
        report_path,
        acquisition_path,
        implementation_path,
        execution_config_path,
    ):
        if required.is_symlink() or not required.is_file():
            raise RemoteBCQEError("REMOTE_BCQE_AUDIT_OUTPUT_FILE_MISSING_OR_SYMLINK")

    manifest = _read_remote_json(
        manifest_path,
        "REMOTE_BCQE_DATASET_MANIFEST_INVALID",
    )
    receipt = _read_remote_json(
        receipt_path,
        "REMOTE_BCQE_AUDIT_RECEIPT_INVALID",
    )
    report = _read_remote_json(
        report_path,
        "REMOTE_BCQE_AUDIT_REPORT_INVALID",
    )
    acquisition = _read_remote_json(
        acquisition_path,
        "REMOTE_BCQE_ACQUISITION_MANIFEST_INVALID",
    )
    implementation = _read_remote_json(
        implementation_path,
        "REMOTE_BCQE_AUDIT_IMPLEMENTATION_MANIFEST_INVALID",
    )
    execution_config = _read_remote_json(
        execution_config_path,
        "REMOTE_BCQE_AUDIT_EXECUTION_CONFIG_INVALID",
    )

    declared_manifest_sha256 = manifest.get("manifest_sha256")
    manifest_payload = {
        key: value for key, value in manifest.items() if key != "manifest_sha256"
    }
    if (
        declared_manifest_sha256 != _canonical_sha256(manifest_payload)
        or manifest.get("dataset_id") != DATASET_ID
        or manifest.get("source_version") != EXPECTED_VERSION
        or manifest.get("admission_status") != "ACCEPTED"
        or manifest.get("full_cohort_archive_coverage") is not True
        or manifest.get("metadata_sha256") != metadata_sha256
        or manifest.get("audit_implementation_manifest_sha256")
        != receipt.get("audit_implementation_manifest_sha256")
        or manifest.get("audit_execution_config_sha256")
        != receipt.get("audit_execution_config_sha256")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_DATASET_MANIFEST_DRIFT")

    implementation_payload = {
        key: value for key, value in implementation.items() if key != "manifest_sha256"
    }
    execution_payload = {
        key: value for key, value in execution_config.items() if key != "config_sha256"
    }
    if (
        implementation.get("manifest_sha256") != _canonical_sha256(implementation_payload)
        or receipt.get("audit_implementation_manifest_sha256")
        != implementation.get("manifest_sha256")
        or execution_config.get("config_sha256") != _canonical_sha256(execution_payload)
        or receipt.get("audit_execution_config_sha256") != execution_config.get("config_sha256")
        or _implementation_manifest() != implementation
        or _execution_configuration(provider, cache) != execution_config
    ):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_IMPLEMENTATION_OR_CONFIG_DRIFT")

    acquisition_manifest_sha256 = hashlib.sha256(
        acquisition_path.read_bytes()
    ).hexdigest()
    if (
        receipt.get("schema_version") != "1.0"
        or receipt.get("status") != "COMPLETED"
        or receipt.get("source_mode") != "REMOTE_HTTP_RANGE_MEMBER"
        or receipt.get("full_cohort_archive_coverage") is not True
        or receipt.get("whole_archive_md5_verified") is not False
        or receipt.get("manifest_sha256") != declared_manifest_sha256
        or receipt.get("metadata_csv_sha256") != metadata_sha256
        or receipt.get("acquisition_manifest_sha256") != acquisition_manifest_sha256
        or receipt.get("acquisition_manifest_sha256")
        != manifest.get("acquisition_manifest_sha256")
        or acquisition.get("dataset_id") != DATASET_ID
        or acquisition.get("version") != EXPECTED_VERSION
        or acquisition.get("full_cohort_archive_coverage") is not True
        or acquisition.get("transfer_mode") != "SELECTIVE_HTTP_RANGE_MEMBER_ONLY"
        or acquisition.get("metadata_csv_sha256") != metadata_sha256
        or acquisition.get("remote_catalog_sha256") != receipt.get("catalog_sha256")
        or acquisition.get("metadata_csv_sha256") != receipt.get("metadata_csv_sha256")
        or acquisition.get("implementation_manifest_sha256")
        != receipt.get("audit_implementation_manifest_sha256")
        or acquisition.get("execution_config_sha256")
        != receipt.get("audit_execution_config_sha256")
        or acquisition.get("manifest_sha256")
        != _canonical_sha256({
            key: value for key, value in acquisition.items() if key != "manifest_sha256"
        })
        or report.get("manifest_sha256") != declared_manifest_sha256
        or _canonical_sha256(report) != receipt.get("audit_report_sha256")
        or not _remote_fcm_audit_report_is_eligible(report, receipt)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_AUDIT_RECEIPT_OR_REPORT_MISMATCH")

    try:
        release_summary = catalog.release_summary()
    except MammoMXRemoteCatalogError as exc:
        raise RemoteBCQEError(exc.code) from exc
    if (
        release_summary.get("dataset_id") != DATASET_ID
        or release_summary.get("source_version") != EXPECTED_VERSION
        or release_summary.get("metadata_csv_sha256") != metadata_sha256
        or release_summary.get("catalog_sha256") != receipt.get("catalog_sha256")
        or release_summary.get("identity_key_version") != identity_key_version
        or int(release_summary.get("image_count", -1)) != int(receipt.get("completed_image_count", -2))
    ):
        raise RemoteBCQEError("REMOTE_BCQE_PERSISTED_CATALOG_RELEASE_MISMATCH")

    journal = RemoteMammoMXAuditJournal(journal_file)
    run = journal.run_summary(str(receipt["run_id"]))
    entries = journal.entries(str(receipt["run_id"]))
    if (
        run.get("run_state") != "COMPLETED"
        or run.get("dataset_id") != DATASET_ID
        or run.get("source_version") != EXPECTED_VERSION
        or run.get("expected_image_count") != receipt.get("completed_image_count")
        or run.get("catalog_sha256") != receipt.get("catalog_sha256")
        or run.get("metadata_csv_sha256") != metadata_sha256
        or run.get("acquisition_manifest_sha256") != receipt.get("acquisition_manifest_sha256")
        or run.get("code_manifest_sha256") != receipt.get("audit_implementation_manifest_sha256")
        or run.get("execution_config_sha256") != receipt.get("audit_execution_config_sha256")
        or len(entries) != receipt.get("completed_image_count")
    ):
        raise RemoteBCQEError("REMOTE_BCQE_COMPLETED_JOURNAL_BINDING_MISMATCH")

    try:
        lookup = catalog.build_metadata_lookup(
            metadata_csv_bytes=metadata_bytes,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
        )
        members_by_image_id = provider.build_release_index(archive_sequence)
        runtime_members = catalog.bind_runtime_members(
            members_by_image_id=members_by_image_id,
            identity_key=identity_key,
            identity_key_version=identity_key_version,
        )
    except MammoMXRemoteCatalogError as exc:
        raise RemoteBCQEError(exc.code) from exc
    except MammoMXRemoteError as exc:
        raise RemoteBCQEError(exc.code) from exc
    if (
        len(lookup) != int(receipt["completed_image_count"])
        or len(members_by_image_id) != int(receipt["completed_image_count"])
        or len(runtime_members) != int(receipt["completed_image_count"])
        or set(runtime_members) != {item["asset_id"] for item in entries}
    ):
        raise RemoteBCQEError("REMOTE_BCQE_RUNTIME_MEMBER_JOURNAL_COVERAGE_MISMATCH")

    asset_index = build_remote_bcqe_asset_index(
        dataset_manifest=manifest,
        audit_journal=journal,
        audit_run_id=str(receipt["run_id"]),
        frozen_split_manifest=frozen_split,
        frozen_split_manifest_bytes=frozen_split_bytes,
        frozen_split_sha256=split_sha256,
    )
    expected_research_member_count = (
        asset_index.image_counts_by_split["TRAIN"]
        + asset_index.image_counts_by_split["VALIDATION"]
    )
    visible_asset_ids = {asset.asset_id for asset in asset_index.assets}
    if (
        asset_index.audit_code_manifest_sha256 != receipt["audit_implementation_manifest_sha256"]
        or asset_index.audit_execution_config_sha256 != receipt["audit_execution_config_sha256"]
        or asset_index.metadata_csv_sha256 != metadata_sha256
        or asset_index.remote_catalog_sha256 != receipt["catalog_sha256"]
        or len(asset_index.assets) != expected_research_member_count
        or not visible_asset_ids.issubset(runtime_members)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_PREPARED_EXECUTION_CONTEXT_MISMATCH")

    research_runtime_members = {
        asset_id: member
        for asset_id, member in runtime_members.items()
        if asset_id in visible_asset_ids
    }
    if set(research_runtime_members) != visible_asset_ids:
        raise RemoteBCQEError("REMOTE_BCQE_RESEARCH_MEMBER_LOCATOR_COVERAGE_MISMATCH")
    try:
        research_metadata_lookup = lookup.restricted_to(sorted(visible_asset_ids))
    except MammoMXRemoteCatalogError as exc:
        raise RemoteBCQEError(exc.code) from exc

    return RemoteMammoMXBCQEExecutionContext(
        asset_index=asset_index,
        archives_by_name=archives_by_name,
        runtime_members_by_asset_id=research_runtime_members,
        metadata_lookup=research_metadata_lookup,
        audit_receipt=receipt,
        audit_report=report,
        acquisition_manifest=acquisition,
        dataset_manifest_path=manifest_path,
        audit_output_directory=audit_output,
        frozen_split_manifest_path=split_file,
        frozen_split_manifest_bytes_sha256=split_sha256,
    )


def run_remote_bcqe_fcm_from_audit(
    *,
    metadata_csv_path: str | Path,
    archives: Sequence[MammoMXArchiveSpec],
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
    journal_path: str | Path,
    audit_output_directory: str | Path,
    frozen_split_manifest_path: str | Path,
    frozen_split_manifest_sha256: str,
    artifact_writer: Any,
    bundle_path: str | Path,
    repository_root: str | Path,
    protocol_snapshot_path: str | Path,
    trust_store_path: str | Path | None = None,
) -> dict[str, Any]:
    """Prepare all remote references safely, then run the preregistered BCQE campaign."""
    prepared = prepare_remote_mammo_mx_bcqe_context(
        metadata_csv_path=metadata_csv_path,
        archives=archives,
        dataset_record=dataset_record,
        identity_key=identity_key,
        identity_key_version=identity_key_version,
        catalog=catalog,
        provider=provider,
        cache=cache,
        journal_path=journal_path,
        audit_output_directory=audit_output_directory,
        frozen_split_manifest_path=frozen_split_manifest_path,
        frozen_split_manifest_sha256=frozen_split_manifest_sha256,
        experiment_writer=artifact_writer,
        bundle_path=bundle_path,
        repository_root=repository_root,
        protocol_snapshot_path=protocol_snapshot_path,
    )
    return run_remote_bcqe_fcm(
        asset_index=prepared.asset_index,
        archives_by_name=prepared.archives_by_name,
        runtime_members_by_asset_id=prepared.runtime_members_by_asset_id,
        metadata_lookup=prepared.metadata_lookup,
        dataset_record=dataset_record,
        identity_key=identity_key,
        identity_key_version=identity_key_version,
        catalog=catalog,
        provider=provider,
        cache=cache,
        artifact_writer=artifact_writer,
        bundle_path=bundle_path,
        repository_root=repository_root,
        protocol_snapshot_path=protocol_snapshot_path,
        split_audit_sha256=artifact_writer.registry.get_active_run_context(
            artifact_writer.experiment_id
        )["manifest"]["split_audit_sha256"],
        trust_store_path=trust_store_path,
    )


def run_remote_bcqe_fcm(
    *,
    asset_index: RemoteMammoMXAssetIndex,
    archives_by_name: Mapping[str, MammoMXArchiveSpec],
    runtime_members_by_asset_id: Mapping[str, MammoMXRemoteMember],
    metadata_lookup: MammoMXRemoteMetadataLookup,
    dataset_record: DatasetRecord,
    identity_key: bytes,
    identity_key_version: str,
    catalog: MammoMXRemoteCatalog,
    provider: MammoMXRemoteZipProvider,
    cache: BoundedAssetCache,
    artifact_writer: Any,
    bundle_path: str | Path,
    repository_root: str | Path,
    protocol_snapshot_path: str | Path,
    split_audit_sha256: str,
    bcqe_configuration_path: Sequence[str] = ("parameters", "bcqe_fcm"),
    trust_store_path: str | Path | None = None,
) -> dict[str, Any]:
    """Fit remote B0/B1 on TRAIN, fixed-center infer VALIDATION, never touch TEST.

    All remote image reads use the bounded-cache lease. Per-image feature sampling
    and inference receipts are persisted through the existing Experiment Artifact
    Writer before the corresponding lease exits. Final result registration consumes
    only the preregistered bundle endpoint/configuration bindings.
    """
    try:
        dataset_record.validate()
    except (TypeError, ValueError) as exc:
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_GOVERNANCE_RECORD_INVALID") from exc
    if (
        dataset_record.dataset_id != DATASET_ID
        or dataset_record.version != EXPECTED_VERSION
        or dataset_record.admission_status.value != "ACCEPTED"
        or dataset_record.academic_research_use_gate != "PASS"
    ):
        raise RemoteBCQEError("REMOTE_BCQE_DATASET_GOVERNANCE_NOT_ACCEPTED")
    if not isinstance(identity_key, bytes) or len(identity_key) < 32:
        raise RemoteBCQEError("REMOTE_BCQE_IDENTITY_KEY_INVALID")
    if metadata_lookup.identity_key_version != identity_key_version:
        raise RemoteBCQEError("REMOTE_BCQE_IDENTITY_KEY_VERSION_MISMATCH")

    if (
        not isinstance(bundle_path, (str, Path))
        or not isinstance(bcqe_configuration_path, Sequence)
        or isinstance(bcqe_configuration_path, (str, bytes))
        or not bcqe_configuration_path
        or any(not isinstance(part, str) or not part for part in bcqe_configuration_path)
    ):
        raise RemoteBCQEError("REMOTE_BCQE_RUNNER_INPUT_INVALID")

    run_started_utc = datetime.now(timezone.utc).isoformat()
    context, protocol, bundle_config, protocol_file_sha256, result_adapter = _validate_remote_fcm_bundle(
        experiment_writer=artifact_writer,
        bundle_path=bundle_path,
        repository_root=repository_root,
        protocol_snapshot_path=protocol_snapshot_path,
        asset_index=asset_index,
        split_audit_sha256=split_audit_sha256,
        bcqe_configuration_path=bcqe_configuration_path,
    )
    manifest = context["manifest"]
    expected_asset_ids = {asset.asset_id for asset in asset_index.assets}
    runtime_asset_ids = set(runtime_members_by_asset_id)
    if (
        not expected_asset_ids
        or not expected_asset_ids.issubset(runtime_asset_ids)
        or set(archives_by_name) != set(COHORT_ARCHIVES)
        or metadata_lookup.metadata_csv_sha256 != asset_index.metadata_csv_sha256
        or metadata_lookup.catalog_sha256 != asset_index.remote_catalog_sha256
        or not asset_index.acquisition_manifest_sha256
    ):
        raise RemoteBCQEError("REMOTE_BCQE_REMOTE_RELEASE_BINDING_MISMATCH")

    # The completed source audit includes TEST receipts, but the frozen BCQE
    # AssetIndex intentionally retains only TRAIN and VALIDATION AssetRefs.
    # Drop every other runtime locator and raw-patient-token lookup entry before
    # constructing any downstream loader or image-access context.
    runtime_members_by_asset_id = {
        asset_id: runtime_members_by_asset_id[asset_id]
        for asset_id in expected_asset_ids
    }
    try:
        metadata_lookup = metadata_lookup.restricted_to(
            tuple(sorted(expected_asset_ids))
        )
    except MammoMXRemoteCatalogError as exc:
        raise RemoteBCQEError(
            "REMOTE_BCQE_REMOTE_RELEASE_BINDING_MISMATCH"
        ) from exc
    if len(metadata_lookup) != len(expected_asset_ids):
        raise RemoteBCQEError("REMOTE_BCQE_REMOTE_RELEASE_BINDING_MISMATCH")
    if metadata_lookup.identity_key_version != identity_key_version:
        raise RemoteBCQEError("REMOTE_BCQE_IDENTITY_KEY_VERSION_MISMATCH")
    if (
        manifest["dataset_manifest_sha256"] != asset_index.dataset_manifest_sha256
        or manifest["split_manifest_sha256"] != asset_index.frozen_split_sha256
        or manifest["split_audit_sha256"] != split_audit_sha256
    ):
        raise RemoteBCQEError("REMOTE_BCQE_ACTIVE_EXPERIMENT_SOURCE_BINDING_MISMATCH")
    configuration = _nested_value(bundle_config, bcqe_configuration_path)
    seed = int(configuration["seed"])
    samples_per_patient = int(configuration["samples_per_patient"])
    max_iterations = int(configuration["max_iterations"])
    stability_repeats = int(configuration["stability_repeats"])
    inference_batch_pixels = int(configuration["inference_batch_pixels"])
    uncertain_threshold = float(configuration["uncertain_membership_threshold"])
    map_images_per_split = int(configuration["map_images_per_split"])
    map_side = int(configuration["map_side"])
    image_batch_size = int(configuration["image_batch_size"])
    cache_retention_policy = str(configuration.get("cache_retention_policy", "RETAIN_UNTIL_PRESSURE"))
    train_patients = sorted(
        asset.patient_internal_id
        for asset in asset_index.assets
        if asset.source_split == "TRAIN"
    )
    train_patients = sorted(set(train_patients))
    loader = RemoteMammoMXCohortFeatureDataLoader(
        asset_index=asset_index,
        train_patient_ids=train_patients,
        archives_by_name=archives_by_name,
        runtime_members_by_asset_id=runtime_members_by_asset_id,
        metadata_lookup=metadata_lookup,
        dataset_record=dataset_record,
        identity_key=identity_key,
        identity_key_version=identity_key_version,
        catalog=catalog,
        provider=provider,
        cache=cache,
        artifact_writer=artifact_writer,
        experiment_run_id=artifact_writer.run_id,
        samples_per_patient=samples_per_patient,
        seed=seed,
        image_batch_size=image_batch_size,
        cache_retention_policy=cache_retention_policy,
    )
    train_b0_parts: list[np.ndarray] = []
    train_b1_parts: list[np.ndarray] = []
    for batch in loader:
        train_b0_parts.append(batch.b0_features)
        train_b1_parts.append(batch.b1_features)
    if not train_b0_parts:
        raise RemoteBCQEError("REMOTE_BCQE_NO_TRAINING_FEATURES")
    train_b0 = np.concatenate(train_b0_parts, axis=0).astype(np.float64, copy=False)
    train_b1 = np.concatenate(train_b1_parts, axis=0).astype(np.float64, copy=False)
    if train_b0.shape[0] < 100 or train_b1.shape[0] != train_b0.shape[0]:
        raise RemoteBCQEError("REMOTE_BCQE_INSUFFICIENT_OR_MISALIGNED_TRAINING_FEATURES")

    b0_model, b0_runtime = _fit_variant(
        "B0",
        train_b0,
        seed=seed,
        max_iter=max_iterations,
        stability_repeats=stability_repeats,
    )
    b1_model, b1_runtime = _fit_variant(
        "B1",
        train_b1,
        seed=seed + 1000,
        max_iter=max_iterations,
        stability_repeats=stability_repeats,
    )

    run_root = Path(artifact_writer.run_root).expanduser().resolve(strict=True)
    repository = Path(repository_root).expanduser().resolve(strict=True)
    try:
        run_root.relative_to(repository)
    except ValueError:
        pass
    else:
        raise RemoteBCQEError("REMOTE_BCQE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    output_root = run_root / "remote_bcqe"
    if output_root.is_symlink() or any(parent.is_symlink() for parent in output_root.parents):
        raise RemoteBCQEError("REMOTE_BCQE_OUTPUT_SYMLINK_REJECTED")
    output_root.mkdir(parents=True, exist_ok=True)
    campaign_state_path = output_root / "campaign_state.json"
    campaign_identity = {
        "schema_version": "1.0",
        "experiment_id": artifact_writer.experiment_id,
        "run_id": artifact_writer.run_id,
        "dataset_id": DATASET_ID,
        "dataset_version": EXPECTED_VERSION,
        "dataset_manifest_sha256": asset_index.dataset_manifest_sha256,
        "remote_audit_run_id": asset_index.audit_run_id,
        "remote_audit_receipt_count": asset_index.audit_receipt_count,
        "remote_audit_code_manifest_sha256": asset_index.audit_code_manifest_sha256,
        "remote_audit_execution_config_sha256": asset_index.audit_execution_config_sha256,
        "remote_catalog_sha256": manifest.get("remote_catalog_sha256"),
        "metadata_csv_sha256": manifest.get("metadata_sha256"),
        "protocol_id": protocol["protocol_id"],
        "protocol_sha256": compute_protocol_sha256(protocol),
        "protocol_file_sha256": protocol_file_sha256,
        "freeze_record_sha256": protocol.get("freeze_record_sha256"),
        "split_manifest_sha256": asset_index.frozen_split_sha256,
        "split_audit_sha256": split_audit_sha256,
        "preprocessing_sha256": manifest["preprocessing_sha256"],
        "config_sha256": manifest["config_sha256"],
        "statistical_analysis_plan_sha256": manifest["statistical_analysis_plan_sha256"],
        "code_commit_sha": manifest["code_commit_sha"],
        "code_tree_sha": manifest["code_tree_sha"],
        "random_seeds": manifest["random_seeds"],
        "configuration": configuration,
        "patient_counts_by_split": dict(asset_index.patient_counts_by_split),
        "image_counts_by_split": dict(asset_index.image_counts_by_split),
    }
    campaign_identity_sha256 = _canonical_sha256(campaign_identity)
    if campaign_state_path.exists():
        if campaign_state_path.is_symlink():
            raise RemoteBCQEError("REMOTE_BCQE_CAMPAIGN_STATE_SYMLINK_REJECTED")
        try:
            existing_state = json.loads(campaign_state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RemoteBCQEError("REMOTE_BCQE_CAMPAIGN_STATE_INVALID") from exc
        if (
            not isinstance(existing_state, dict)
            or existing_state.get("schema_version") != "1.0"
            or existing_state.get("campaign_identity_sha256") != campaign_identity_sha256
        ):
            raise RemoteBCQEError("REMOTE_BCQE_CAMPAIGN_RECOVERY_CONTEXT_MISMATCH")
    elif any(output_root.iterdir()):
        raise RemoteBCQEError("REMOTE_BCQE_PARTIAL_OUTPUT_WITHOUT_RECOVERY_STATE")
    else:
        _write_remote_json(
            campaign_state_path,
            {
                "schema_version": "1.0",
                "status": "IN_PROGRESS",
                "phase": "FEATURES_AND_TRAINING",
                "campaign_identity_sha256": campaign_identity_sha256,
                "campaign_identity": campaign_identity,
            },
        )

    split_payload = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "dataset_manifest_sha256": asset_index.dataset_manifest_sha256,
        "protocol_id": protocol["protocol_id"],
        "protocol_sha256": compute_protocol_sha256(protocol),
        "protocol_file_sha256": protocol_file_sha256,
        "split_unit": "PATIENT",
        "split_strategy": protocol["split_strategy"],
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "source_split_manifest_sha256": asset_index.frozen_split_sha256,
        "patient_counts_by_split": dict(asset_index.patient_counts_by_split),
        "image_counts_by_split": dict(asset_index.image_counts_by_split),
        "groups": [
            {
                "group_sha256": hashlib.sha256(patient.encode("utf-8")).hexdigest(),
                "partition": partition,
            }
            for partition in ("TRAIN", "VALIDATION", "TEST")
            for patient in sorted({
                asset.patient_internal_id
                for asset in asset_index.assets
                if asset.source_split == partition
            })
        ],
    }
    split_payload["split_execution_manifest_sha256"] = _canonical_sha256(split_payload)
    _write_remote_json(output_root / "split_manifest.json", split_payload)
    _write_remote_json(output_root / "B0_model.json", b0_model)
    _write_remote_json(output_root / "B1_model.json", b1_model)

    reporting_splits = ("TRAIN", "VALIDATION")
    map_candidates = {
        split_name: {
            item.image_sha256
            for item in sorted(
                (
                    asset for asset in asset_index.assets
                    if asset.source_split == split_name
                ),
                key=lambda asset: asset.image_sha256,
            )[:map_images_per_split]
        }
        for split_name in reporting_splits
    }
    summaries_by_method: dict[str, dict[str, list[dict[str, Any]]]] = {
        method: {split_name: [] for split_name in reporting_splits}
        for method in ("B0", "B1")
    }
    image_summary_path = output_root / "image_summaries.jsonl"
    inference_count = 0
    with image_summary_path.open("w", encoding="utf-8", newline="\n") as summary_stream:
        for asset in sorted(
            (
                item for item in asset_index.assets
                if item.source_split in reporting_splits
            ),
            key=lambda item: (
                0 if item.source_split == "TRAIN" else 1,
                item.image_sha256,
            ),
        ):
            asset_ref = RemoteMammoMXExperimentAssetRef(
                asset_id=asset.asset_id,
                dataset_id=DATASET_ID,
                dataset_version=EXPECTED_VERSION,
                source_split=asset.source_split.lower(),
                source_sha256=asset.image_sha256,
            )
            load_result = getattr(artifact_writer, "load_result", None)
            cached_inference = (
                load_result(
                    asset_ref,
                    "bcqe-fcm-inference",
                    REMOTE_BCQE_FEATURE_VERSION,
                )
                if callable(load_result)
                else None
            )
            if cached_inference is not None:
                cached_summary = cached_inference.get("summary")
                if (
                    not isinstance(cached_summary, Mapping)
                    or cached_summary.get("status") != "REMOTE_BCQE_FIXED_CENTER_INFERENCE_COMPLETE"
                    or cached_summary.get("execution_scope") != asset.source_split
                    or cached_summary.get("source_sha256") != asset.image_sha256
                    or cached_summary.get("patient_internal_id") != asset.patient_internal_id
                    or cached_summary.get("test_access_status") != "NOT_ACCESSED"
                    or not isinstance(cached_summary.get("B0"), Mapping)
                    or not isinstance(cached_summary.get("B1"), Mapping)
                    or cached_inference.get("arrays")
                ):
                    raise RemoteBCQEError("REMOTE_BCQE_CACHED_INFERENCE_CONTEXT_MISMATCH")
                per_image: dict[str, Any] = {
                    "image_sha256": asset.image_sha256,
                    "split": asset.source_split.lower(),
                }
                for method in ("B0", "B1"):
                    summary = dict(cached_summary[method])
                    if (
                        summary.get("image_sha256") != asset.image_sha256
                        or summary.get("split") != asset.source_split.lower()
                        or isinstance(summary.get("valid_pixel_count"), bool)
                        or not isinstance(summary.get("valid_pixel_count"), int)
                        or summary["valid_pixel_count"] < 1
                    ):
                        raise RemoteBCQEError("REMOTE_BCQE_CACHED_INFERENCE_SUMMARY_INVALID")
                    preview = summary.get("membership_preview")
                    if preview is not None:
                        if not isinstance(preview, Mapping):
                            raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_INVALID")
                        for path_key, hash_key in (
                            ("path", "sha256"),
                            ("valid_mask_path", "valid_mask_sha256"),
                        ):
                            relative_value = preview.get(path_key)
                            digest = preview.get(hash_key)
                            if (
                                not isinstance(relative_value, str)
                                or not relative_value
                                or "\\" in relative_value
                                or not isinstance(digest, str)
                                or len(digest) != 64
                                or any(char not in "0123456789abcdef" for char in digest)
                            ):
                                raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_INVALID")
                            relative_path = Path(relative_value)
                            if relative_path.is_absolute() or ".." in relative_path.parts:
                                raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_PATH_INVALID")
                            target = output_root / relative_path
                            if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
                                raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_SYMLINK_REJECTED")
                            try:
                                resolved = target.resolve(strict=True)
                                resolved.relative_to(output_root.resolve(strict=True))
                            except (OSError, ValueError) as exc:
                                raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_PATH_INVALID") from exc
                            if not resolved.is_file() or _sha256_path(resolved) != digest:
                                raise RemoteBCQEError("REMOTE_BCQE_CACHED_MEMBERSHIP_PREVIEW_INTEGRITY_MISMATCH")
                    summaries_by_method[method][asset.source_split].append(summary)
                    per_image[method] = {
                        "cluster_0_fraction": summary["cluster_0_fraction"],
                        "cluster_1_fraction": summary["cluster_1_fraction"],
                        "uncertain_pixel_fraction": summary["uncertain_pixel_fraction"],
                        "mean_normalized_membership_entropy": summary[
                            "mean_normalized_membership_entropy"
                        ],
                        "membership_preview": preview,
                    }
                summary_stream.write(json.dumps(
                    per_image,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ) + "\n")
                summary_stream.flush()
                os.fsync(summary_stream.fileno())
                inference_count += 1
                continue

            with open_remote_mammo_mx_research_image(
                asset=asset,
                allowed_splits=reporting_splits,
                archives_by_name=archives_by_name,
                runtime_members_by_asset_id=runtime_members_by_asset_id,
                metadata_lookup=metadata_lookup,
                dataset_record=dataset_record,
                identity_key=identity_key,
                identity_key_version=identity_key_version,
                catalog=catalog,
                provider=provider,
                cache=cache,
                cache_retention_policy=cache_retention_policy,
            ) as (session, feature_maps):
                if session.source_file_sha256 != asset.image_sha256:
                    raise RemoteBCQEError("REMOTE_BCQE_INFERENCE_SOURCE_SHA256_MISMATCH")
                if session.patient_internal_id != asset.patient_internal_id:
                    raise RemoteBCQEError("REMOTE_BCQE_INFERENCE_PATIENT_HMAC_MISMATCH")
                per_image: dict[str, Any] = {
                    "image_sha256": asset.image_sha256,
                    "split": asset.source_split.lower(),
                }
                inference_results: dict[str, dict[str, Any]] = {}
                for method, runtime in (("B0", b0_runtime), ("B1", b1_runtime)):
                    try:
                        summary = _infer_image(
                            method,
                            runtime,
                            feature_maps,
                            image_sha256=asset.image_sha256,
                            split_name=asset.source_split.lower(),
                            batch_pixels=inference_batch_pixels,
                            uncertain_threshold=uncertain_threshold,
                            selected_for_map=asset.image_sha256 in map_candidates[asset.source_split],
                            map_side=map_side,
                            output_root=output_root,
                        )
                    except BCQEFuzzyTrainingError as exc:
                        raise RemoteBCQEError(str(exc)) from exc
                    summaries_by_method[method][asset.source_split].append(summary)
                    per_image[method] = {
                        "cluster_0_fraction": summary["cluster_0_fraction"],
                        "cluster_1_fraction": summary["cluster_1_fraction"],
                        "uncertain_pixel_fraction": summary["uncertain_pixel_fraction"],
                        "mean_normalized_membership_entropy": summary[
                            "mean_normalized_membership_entropy"
                        ],
                        "membership_preview": summary["membership_preview"],
                    }
                    inference_results[method] = summary

                summary_stream.write(json.dumps(
                    per_image,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ) + "\n")
                summary_stream.flush()
                os.fsync(summary_stream.fileno())
                asset_ref = RemoteMammoMXExperimentAssetRef(
                    asset_id=asset.asset_id,
                    dataset_id=DATASET_ID,
                    dataset_version=EXPECTED_VERSION,
                    source_split=asset.source_split.lower(),
                    source_sha256=asset.image_sha256,
                )
                persisted = artifact_writer.persist_result(
                    asset_ref,
                    artifact_writer.run_id,
                    "bcqe-fcm-inference",
                    REMOTE_BCQE_FEATURE_VERSION,
                    {
                        "schema_version": "1.0",
                        "status": "REMOTE_BCQE_FIXED_CENTER_INFERENCE_COMPLETE",
                        "execution_scope": asset.source_split,
                        "source_sha256": asset.image_sha256,
                        "patient_internal_id": asset.patient_internal_id,
                        "B0": inference_results["B0"],
                        "B1": inference_results["B1"],
                        "test_access_status": "NOT_ACCESSED",
                        "label_fields_used": [],
                    },
                )
                if not isinstance(persisted, str) or not persisted.strip():
                    raise RemoteBCQEError("REMOTE_BCQE_INFERENCE_ARTIFACT_NOT_DURABLE")
            inference_count += 1

    aggregate = {
        method: {
            split_name.lower(): _aggregate_summaries(
                summaries_by_method[method][split_name]
            )
            for split_name in reporting_splits
        }
        for method in ("B0", "B1")
    }
    sample_sizes = {
        "training_patients": asset_index.patient_counts_by_split["TRAIN"],
        "validation_patients": asset_index.patient_counts_by_split["VALIDATION"],
        "training_images": asset_index.image_counts_by_split["TRAIN"],
        "validation_images": asset_index.image_counts_by_split["VALIDATION"],
        "training_valid_pixels": sum(
            item["valid_pixel_count"]
            for method in ("B0",)
            for item in summaries_by_method[method]["TRAIN"]
        ),
        "validation_valid_pixels": aggregate["B0"]["validation"]["valid_pixel_count"],
    }
    metrics = {
        "B0_train_stability_ari_mean": b0_model["stability_ari_vs_primary_mean"],
        "B0_train_stability_ari_min": b0_model["stability_ari_vs_primary_min"],
        "B1_train_stability_ari_mean": b1_model["stability_ari_vs_primary_mean"],
        "B1_train_stability_ari_min": b1_model["stability_ari_vs_primary_min"],
        "B0_validation_cluster_0_fraction": aggregate["B0"]["validation"]["cluster_0_fraction"],
        "B0_validation_cluster_1_fraction": aggregate["B0"]["validation"]["cluster_1_fraction"],
        "B0_validation_uncertain_pixel_fraction": aggregate["B0"]["validation"]["uncertain_pixel_fraction"],
        "B0_validation_mean_normalized_membership_entropy": aggregate["B0"]["validation"]["mean_normalized_membership_entropy"],
        "B1_validation_cluster_0_fraction": aggregate["B1"]["validation"]["cluster_0_fraction"],
        "B1_validation_cluster_1_fraction": aggregate["B1"]["validation"]["cluster_1_fraction"],
        "B1_validation_uncertain_pixel_fraction": aggregate["B1"]["validation"]["uncertain_pixel_fraction"],
        "B1_validation_mean_normalized_membership_entropy": aggregate["B1"]["validation"]["mean_normalized_membership_entropy"],
    }
    if any(value is None or not np.isfinite(float(value)) for value in metrics.values()):
        raise RemoteBCQEError("REMOTE_BCQE_PREREGISTERED_METRIC_NOT_ESTIMATED")

    evaluation = {
        "schema_version": "1.0",
        "status": "EXPLORATORY_CLUSTERING_COMPLETE",
        "task_id": TASK_ID,
        "dataset_id": DATASET_ID,
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": compute_protocol_sha256(protocol),
        "protocol_file_sha256": protocol_file_sha256,
        "reference_standard": "NONE_UNSUPERVISED_EXPLORATORY",
        "split_manifest_sha256": asset_index.frozen_split_sha256,
        "test_split": {
            "status": "NOT_ACCESSED",
            "patient_count": asset_index.patient_counts_by_split["TEST"],
            "image_count": asset_index.image_counts_by_split["TEST"],
            "reason": "The remote cohort runner performs TRAIN fitting and VALIDATION fixed-center inference only; sealed-test evaluation is a separate governed operation.",
        },
        "methods": ["B0", "B1"],
        "aggregate_by_method_and_patient_split": aggregate,
        "model_stability": {
            "B0_ari_vs_primary_mean": b0_model["stability_ari_vs_primary_mean"],
            "B0_ari_vs_primary_min": b0_model["stability_ari_vs_primary_min"],
            "B1_ari_vs_primary_mean": b1_model["stability_ari_vs_primary_mean"],
            "B1_ari_vs_primary_min": b1_model["stability_ari_vs_primary_min"],
        },
        "uncertainty_definition": {
            "name": "FUZZY_MEMBERSHIP_AMBIGUITY",
            "uncertain_when_max_membership_below": uncertain_threshold,
            "interpretation": "Algorithmic membership ambiguity only; not epistemic, diagnostic or calibrated probability uncertainty.",
        },
        "image_summary_count": inference_count,
        "map_preview_policy": {
            "images_per_split_per_method": map_images_per_split,
            "map_side": map_side,
            "sampling": "DETERMINISTIC_UNIFORM_GRID_NEAREST_SAMPLE",
            "purpose": "Visualization preview only; all aggregate values use original valid pixels.",
        },
        "limitations": [
            "Density categories and BI-RADS fields were not used as fitting targets, split strata or evaluation references.",
            "Test patients were partitioned but no test DICOM pixels were hashed, decoded, inferred or visualized by this runner.",
            "Cluster indices are ordered by normalized intensity and are not assigned to adipose or fibroglandular tissue.",
            "No pixel tissue masks, whole-breast masks, histology or pathology reference is available in Mammo-MX.",
            "Fuzzy memberships are not calibrated probabilities and this output is not clinically validated.",
            "A two-cluster intensity model can separate background, anatomy, acquisition or tissue-related contrast; these factors are not identifiable without independent references.",
            "B0/B1 stability across seeds is software/model stability, not biological validity or reader agreement.",
            "The first feature profile uses a fixed 31-pixel local window; physical scale and vendor-domain effects require separate analysis.",
            "Modality LUT/Rescale is applied; VOI display transforms are not applied in this analytical feature profile.",
            "This remote execution used selective HTTP Range member retrieval; whole-archive MD5 values were not verified by downloading entire ZIP files.",
        ],
    }
    _write_remote_json(output_root / "evaluation.json", evaluation)
    _write_remote_json(
        campaign_state_path,
        {
            "schema_version": "1.0",
            "status": "READY_TO_REGISTER",
            "phase": "TRAINING_AND_VALIDATION_ARTIFACTS_VERIFIED",
            "campaign_identity_sha256": campaign_identity_sha256,
            "campaign_identity": campaign_identity,
            "inference_image_count": inference_count,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
        },
    )
    artifact_paths = [
        campaign_state_path,
        output_root / "split_manifest.json",
        output_root / "B0_model.json",
        output_root / "B1_model.json",
        output_root / "evaluation.json",
        image_summary_path,
    ]
    for method in ("B0", "B1"):
        artifact_paths.extend(sorted((output_root / method / "membership_maps").glob("*.npy")))
    artifacts = [
        {
            "path": path.relative_to(run_root).as_posix(),
            "sha256": _sha256_path(path),
            "byte_size": path.stat().st_size,
        }
        for path in artifact_paths
    ]
    finished_utc = datetime.now(timezone.utc).isoformat()
    manifest_payload = dict(manifest)
    run_manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": artifact_writer.run_id,
        "status": "EXPLORATORY_CLUSTERING_COMPLETE",
        "created_utc": run_started_utc,
        "task_id": TASK_ID,
        "dataset_id": DATASET_ID,
        "dataset_version": EXPECTED_VERSION,
        "dataset_manifest_sha256": asset_index.dataset_manifest_sha256,
        "remote_audit_run_id": asset_index.audit_run_id,
        "remote_audit_receipt_count": asset_index.audit_receipt_count,
        "remote_audit_code_manifest_sha256": asset_index.audit_code_manifest_sha256,
        "remote_audit_execution_config_sha256": asset_index.audit_execution_config_sha256,
        "remote_catalog_sha256": manifest_payload.get("remote_catalog_sha256"),
        "metadata_csv_sha256": manifest_payload.get("metadata_sha256"),
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": manifest["protocol_sha256"],
        "protocol_file_sha256": protocol_file_sha256,
        "freeze_record_sha256": protocol.get("freeze_record_sha256"),
        "split_manifest_sha256": asset_index.frozen_split_sha256,
        "split_audit_sha256": split_audit_sha256,
        "preprocessing_sha256": manifest["preprocessing_sha256"],
        "config_sha256": manifest["config_sha256"],
        "statistical_analysis_plan_sha256": manifest["statistical_analysis_plan_sha256"],
        "code_commit_sha": manifest["code_commit_sha"],
        "code_tree_sha": manifest["code_tree_sha"],
        "runtime": manifest["environment"],
        "random_seeds": manifest["random_seeds"],
        "configuration": configuration,
        "patient_counts_by_split": dict(asset_index.patient_counts_by_split),
        "image_counts_by_split": dict(asset_index.image_counts_by_split),
        "sample_sizes": sample_sizes,
        "cache_retention_policy": cache_retention_policy,
        "metrics": metrics,
        "aggregate_by_method_and_patient_split": aggregate,
        "training_models": {
            "B0": {
                "training_sample_count": b0_model["training_sample_count"],
                "stability_ari_mean": b0_model["stability_ari_vs_primary_mean"],
                "stability_ari_min": b0_model["stability_ari_vs_primary_min"],
            },
            "B1": {
                "training_sample_count": b1_model["training_sample_count"],
                "stability_ari_mean": b1_model["stability_ari_vs_primary_mean"],
                "stability_ari_min": b1_model["stability_ari_vs_primary_min"],
            },
        },
        "test_access_status": "NOT_ACCESSED",
        "test_access_policy": "NO_TEST_PIXEL_ACCESS_DURING_THIS_COHORT_RUN",
        "finished_utc": finished_utc,
        "limitations": list(evaluation["limitations"]),
        "artifacts": artifacts,
    }

    for expected_key, binding_path in result_adapter["provenance_bindings"].items():
        _set_nested_value(run_manifest, binding_path, manifest[expected_key])
    for runtime_key, binding_path in result_adapter["runtime_bindings"].items():
        _set_nested_value(run_manifest, binding_path, manifest["environment"][runtime_key])
    for seed_key, binding_path in result_adapter["random_seed_bindings"].items():
        _set_nested_value(run_manifest, binding_path, manifest["random_seeds"][seed_key])
    for binding in result_adapter["configuration_bindings"]:
        bound_value = _nested_value(bundle_config, binding["config_path"])
        _set_nested_value(run_manifest, binding["run_manifest_path"], bound_value)
    for binding in result_adapter["endpoint_bindings"]:
        metric_name = binding["metric_path"][-1]
        sample_name = binding["sample_size_path"][-1]
        if metric_name not in metrics or sample_name not in sample_sizes:
            raise RemoteBCQEError("REMOTE_BCQE_RESULT_ENDPOINT_UNBOUND")
        _set_nested_value(run_manifest, binding["metric_path"], metrics[metric_name])
        _set_nested_value(
            run_manifest,
            binding["sample_size_path"],
            sample_sizes[sample_name],
        )
    _set_nested_value(
        run_manifest,
        result_adapter["finished_utc_path"],
        finished_utc,
    )
    _set_nested_value(
        run_manifest,
        result_adapter["limitations_path"],
        evaluation["limitations"],
    )
    _set_nested_value(
        run_manifest,
        result_adapter["artifact_manifest_path"],
        artifacts,
    )
    run_manifest["run_manifest_sha256"] = _canonical_sha256(run_manifest)
    _write_remote_json(run_root / "run_manifest.json", run_manifest)

    return artifact_writer.record_completed_run(
        bundle_path=bundle_path,
        repository_root=repository_root,
        trust_store_path=trust_store_path,
    )

