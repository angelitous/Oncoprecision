from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import json

import numpy as np
import pytest

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    DATASET_ID,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
)
from oncoprecision.datasets.mammo_mx_remote import MammoMXArchiveSpec, MammoMXRemoteMember
from oncoprecision.training.bcqe_fcm import build_bcqe_fcm_configuration
from oncoprecision.training.streamed_bcqe import ExperimentArtifactWriter, StreamedBCQEError
from oncoprecision.datasets.mammo_mx_remote_catalog import (
    MammoMXRemoteAssetMetadata,
    MammoMXRemoteMetadataLookup,
)
from oncoprecision.training.remote_bcqe import (
    RemoteBCQEError,
    RemoteMammoMXAssetIndex,
    RemoteMammoMXFeatureAsset,
    RemoteMammoMXCohortFeatureDataLoader,
    build_remote_bcqe_asset_index,
    open_remote_mammo_mx_validation_image,
    run_remote_bcqe_fcm,
    _remote_fcm_audit_report_is_eligible,
    _verify_remote_code_provenance,
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _patient(index: int) -> str:
    return "p_" + f"{index:032x}"


def _asset(index: int) -> str:
    return "mammo-mx-asset-hmac-sha256:" + f"{index:064x}"


class FakeJournal:
    def __init__(self, run, entries):
        self._run = run
        self._entries = entries

    def run_summary(self, run_id):
        assert run_id == self._run["run_id"]
        return self._run

    def entries(self, run_id):
        assert run_id == self._run["run_id"]
        return list(self._entries)


def _build_index_fixture():
    patients = [_patient(i) for i in range(3)]
    entries = []
    receipts = []
    for i, patient in enumerate(patients):
        image_hash = _sha(f"source-{i}")
        pixel_hash = _sha(f"pixels-{i}")
        entries.append(
            {
                "image_sha256": image_hash,
                "pixel_sha256": pixel_hash,
                "patient_internal_id": patient,
            }
        )
        receipts.append(
            {
                "asset_id": _asset(i + 1),
                "image_sha256": image_hash,
                "pixel_sha256": pixel_hash,
                "patient_internal_id": patient,
                "intake_status": "VALID",
                "laterality": "L" if i % 2 == 0 else "R",
                "view": "CC" if i % 2 == 0 else "MLO",
            }
        )
    manifest = {
        "schema_version": "1.0",
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "remote_catalog_sha256": _sha("catalog"),
        "metadata_sha256": _sha("metadata"),
        "acquisition_manifest_sha256": _sha("acquisition"),
        "patient_linkage_status": "SOURCE_FILENAME_GROUPING_PENDING_DICOM_AIME_CROSSCHECK",
        "label_scope_status": "IMAGE_ROW_ASSOCIATION_SCOPE_UNRESOLVED",
        "entries": entries,
    }
    manifest["manifest_sha256"] = hashlib.sha256(
        __import__("json").dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    groups = []
    for patient, partition in zip(patients, ("TRAIN", "VALIDATION", "TEST"), strict=True):
        groups.append(
            {
                "group_sha256": _sha(patient),
                "partition": partition,
            }
        )
    split = {
        "schema_version": "1.0",
        "split_id": "mammo-mx-remote-frozen-v1",
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": groups,
    }
    journal_run = {
        "run_id": "remote-audit-run",
        "run_state": "COMPLETED",
        "dataset_id": DATASET_ID,
        "source_version": EXPECTED_VERSION,
        "expected_image_count": 3,
        "catalog_sha256": manifest["remote_catalog_sha256"],
        "metadata_csv_sha256": manifest["metadata_sha256"],
        "acquisition_manifest_sha256": manifest["acquisition_manifest_sha256"],
        "code_manifest_sha256": _sha("audit-code-manifest"),
        "execution_config_sha256": _sha("audit-execution-config"),
    }
    split_bytes = json.dumps(split, sort_keys=True).encode("utf-8")
    split_sha256 = hashlib.sha256(split_bytes).hexdigest()
    journal = FakeJournal(journal_run, receipts)
    index = build_remote_bcqe_asset_index(
        dataset_manifest=manifest,
        audit_journal=journal,
        audit_run_id="remote-audit-run",
        frozen_split_manifest=split,
        frozen_split_manifest_bytes=split_bytes,
        frozen_split_sha256=split_sha256,
    )
    return index, patients, receipts, split, manifest, journal, split_bytes, split_sha256


def test_remote_asset_index_binds_audit_receipts_to_frozen_patient_split():
    index, patients, receipts, _split, manifest, _journal, _split_bytes, _split_sha = _build_index_fixture()

    assert index.dataset_manifest_sha256 == manifest["manifest_sha256"]
    assert index.audit_receipt_count == 3
    assert index.audit_code_manifest_sha256 == _sha("audit-code-manifest")
    assert index.audit_execution_config_sha256 == _sha("audit-execution-config")
    assert index.patient_counts_by_split == {
        "TRAIN": 1,
        "VALIDATION": 1,
        "TEST": 1,
    }
    assert index.image_counts_by_split == {
        "TRAIN": 1,
        "VALIDATION": 1,
        "TEST": 1,
    }
    train = index.by_patient("TRAIN")
    assert tuple(train) == (patients[0],)
    assert train[patients[0]][0].asset_id == receipts[0]["asset_id"]
    assert len(index.by_patient("VALIDATION")) == 1
    assert patients[2] not in index.by_patient("TRAIN")
    assert len(index.assets) == 2
    assert {item.asset_id for item in index.assets} == {
        receipts[0]["asset_id"],
        receipts[1]["asset_id"],
    }
    assert all(item.source_split != "TEST" for item in index.assets)
    assert index.image_counts_by_split["TEST"] == 1
    assert index.patient_counts_by_split["TEST"] == 1
    with pytest.raises(
        RemoteBCQEError,
        match="SEALED_TEST_ASSET_MUST_NOT_BE_INDEXED_FOR_PROCESSING",
    ):
        index.by_patient("TEST")


def test_remote_asset_index_rejects_audit_pixel_hash_drift():
    index, _patients, receipts, split, manifest, journal, split_bytes, split_sha = _build_index_fixture()
    changed = [dict(item) for item in receipts]
    changed[0]["pixel_sha256"] = _sha("different-pixels")
    drifted = FakeJournal(journal._run, changed)

    with pytest.raises(
        RemoteBCQEError,
        match="REMOTE_BCQE_AUDIT_RECEIPT_MANIFEST_ENTRY_DRIFT",
    ):
        build_remote_bcqe_asset_index(
            dataset_manifest=manifest,
            audit_journal=drifted,
            audit_run_id="remote-audit-run",
            frozen_split_manifest=split,
            frozen_split_manifest_bytes=split_bytes,
            frozen_split_sha256=split_sha,
        )


def test_remote_asset_index_rejects_incomplete_frozen_split():
    _index, _patients, _receipts, split, manifest, journal, _split_bytes, _split_sha = _build_index_fixture()
    invalid = dict(split)
    invalid["groups"] = split["groups"][:-1]
    invalid_bytes = json.dumps(invalid, sort_keys=True).encode("utf-8")
    invalid_sha256 = hashlib.sha256(invalid_bytes).hexdigest()

    with pytest.raises(
        RemoteBCQEError,
        match="REMOTE_BCQE_FROZEN_SPLIT_PATIENT_COVERAGE_MISMATCH",
    ):
        build_remote_bcqe_asset_index(
            dataset_manifest=manifest,
            audit_journal=journal,
            audit_run_id="remote-audit-run",
            frozen_split_manifest=invalid,
            frozen_split_manifest_bytes=invalid_bytes,
            frozen_split_sha256=invalid_sha256,
        )


def test_remote_train_loader_persists_features_before_releasing_source_lease():
    patient = _patient(1)
    asset = RemoteMammoMXFeatureAsset(
        asset_id=_asset(1),
        image_sha256=_sha("source"),
        pixel_sha256=_sha("pixels"),
        patient_internal_id=patient,
        source_split="TRAIN",
        laterality="L",
        view="CC",
    )
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="remote-audit",
        audit_receipt_count=1,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=(asset,),
    )
    archive = MammoMXArchiveSpec(
        name="B0.zip",
        size_bytes=4096,
        published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
        download_url="https://zenodo.org/records/17740027/files/B0.zip",
    )
    member = MammoMXRemoteMember(
        archive_name="B0.zip",
        member_name="B0/synthetic-image.dcm",
        image_id="synthetic-image",
        header_offset=100,
        compressed_size=128,
        uncompressed_size=256,
        crc32=12345,
        compression_method=8,
        archive_size_bytes=4096,
        archive_etag='"synthetic-etag"',
        archive_validator_mode="HTTP_STRONG_ETAG",
        archive_published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
    )
    state = {"active": False, "persisted": 0, "released": 0, "evicted": 0}

    class FakeCache:
        def contains(self, asset_id):
            assert asset_id == asset.asset_id
            return True

        def evict_asset(self, asset_id):
            assert asset_id == asset.asset_id
            assert state["active"] is False
            state["evicted"] += 1
            return True

    @contextmanager
    def fake_acquire(**kwargs):
        assert kwargs["asset_id"] == asset.asset_id
        assert kwargs["expected_member_sha256"] == asset.image_sha256
        state["active"] = True
        metadata = SimpleNamespace(
            rows=8,
            columns=8,
            pixel_padding_value=None,
            pixel_padding_range_limit=None,
            photometric_interpretation="MONOCHROME2",
        )
        pixels = np.arange(64, dtype=np.uint8).reshape(8, 8)
        image = SimpleNamespace(
            pixels=pixels,
            metadata=metadata,
            acquisition_support=SimpleNamespace(value="MAMMOGRAPHY_2D"),
            source_file_sha256=asset.image_sha256,
        )
        session = SimpleNamespace(
            patient_internal_id=patient,
            source_file_sha256=asset.image_sha256,
            dicom_image=image,
        )
        try:
            yield session
        finally:
            state["active"] = False
            state["released"] += 1

    class FakeWriter:
        def persist_result(self, asset_ref, run_id, stage, model_version, result):
            assert state["active"] is True
            assert asset_ref.asset_id == asset.asset_id
            assert asset_ref.dataset_id == DATASET_ID
            assert asset_ref.dataset_version == EXPECTED_VERSION
            assert asset_ref.source_split == "train"
            assert run_id == "experiment-run-1"
            assert stage == "bcqe-train-features"
            assert model_version
            assert result["label_fields_used"] == []
            assert result["source_sha256"] == asset.image_sha256
            assert set(result["_batch_features"]) == {"B0", "B1"}
            assert result["_batch_features"]["B0"].shape[1] == 1
            assert result["_batch_features"]["B1"].shape[1] == 3
            state["persisted"] += 1
            return "streamed_assets/feature-result.json"

    features = np.linspace(0.0, 1.0, 64, dtype=np.float32).reshape(8, 8)
    mean = np.ones((8, 8), dtype=np.float32) * 0.5
    std = np.ones((8, 8), dtype=np.float32) * 0.1
    valid = np.ones((8, 8), dtype=bool)

    loader = RemoteMammoMXCohortFeatureDataLoader(
        asset_index=index,
        train_patient_ids=[patient],
        archives_by_name={"B0.zip": archive},
        runtime_members_by_asset_id={asset.asset_id: member},
        metadata_lookup=object(),
        dataset_record=object(),
        identity_key=b"m" * 32,
        identity_key_version="remote-bcqe-test-v1",
        catalog=object(),
        provider=object(),
        cache=FakeCache(),
        artifact_writer=FakeWriter(),
        experiment_run_id="experiment-run-1",
        samples_per_patient=8,
        seed=20261214,
        image_batch_size=1,
        cache_retention_policy="EVICT_AFTER_USE",
    )
    with (
        patch(
            "oncoprecision.training.remote_bcqe.acquire_remote_mammo_mx_image",
            fake_acquire,
        ),
        patch(
            "oncoprecision.training.remote_bcqe._normalise_dicom_image_features",
            return_value=(features, mean, std, valid),
        ),
    ):
        batches = list(loader)

    assert len(batches) == 1
    batch = batches[0]
    assert batch.patient_group_key == patient
    assert batch.asset_ids == (asset.asset_id,)
    assert batch.b0_features.shape == (8, 1)
    assert batch.b1_features.shape == (8, 3)
    assert state == {
        "active": False,
        "persisted": 1,
        "released": 1,
        "evicted": 1,
    }


def test_remote_train_loader_rejects_test_patient_selection_before_network():
    patient = _patient(3)
    asset = RemoteMammoMXFeatureAsset(
        asset_id=_asset(3),
        image_sha256=_sha("test-source"),
        pixel_sha256=_sha("test-pixels"),
        patient_internal_id=patient,
        source_split="TEST",
        laterality="R",
        view="MLO",
    )
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="remote-audit",
        audit_receipt_count=1,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 0, "VALIDATION": 0, "TEST": 1},
        assets=(asset,),
    )

    with pytest.raises(
        RemoteBCQEError,
        match="REMOTE_BCQE_TRAIN_PATIENT_SELECTION_MISMATCH",
    ):
        RemoteMammoMXCohortFeatureDataLoader(
            asset_index=index,
            train_patient_ids=[patient],
            archives_by_name={},
            runtime_members_by_asset_id={},
            metadata_lookup=object(),
            dataset_record=object(),
            identity_key=b"m" * 32,
            identity_key_version="remote-bcqe-test-v1",
            catalog=object(),
            provider=object(),
            cache=object(),
            artifact_writer=object(),
            experiment_run_id="experiment-run-1",
        )


def test_remote_validation_image_rejects_test_before_catalog_or_provider_access():
    patient = _patient(4)
    asset = RemoteMammoMXFeatureAsset(
        asset_id=_asset(4),
        image_sha256=_sha("test-source"),
        pixel_sha256=_sha("test-pixels"),
        patient_internal_id=patient,
        source_split="TEST",
        laterality="L",
        view="CC",
    )
    with pytest.raises(
        RemoteBCQEError,
        match="SEALED_TEST_ASSET_MUST_NOT_BE_ACCESSED",
    ):
        with open_remote_mammo_mx_validation_image(
            asset=asset,
            archives_by_name={},
            runtime_members_by_asset_id={},
            metadata_lookup=object(),
            dataset_record=object(),
            identity_key=b"m" * 32,
            identity_key_version="remote-bcqe-test-v1",
            catalog=object(),
            provider=object(),
            cache=object(),
        ):
            pytest.fail("The sealed TEST partition must never reach the network path")


def test_remote_fcm_runner_blocks_draft_protocol_before_registry_or_network_io(
    tmp_path,
):
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="completed-audit",
        audit_receipt_count=3,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=(),
        metadata_csv_sha256=_sha("metadata"),
        remote_catalog_sha256=_sha("catalog"),
        acquisition_manifest_sha256=_sha("acquisition"),
    )
    dataset_record = SimpleNamespace(
        dataset_id=DATASET_ID,
        version=EXPECTED_VERSION,
        admission_status=SimpleNamespace(value="ACCEPTED"),
        academic_research_use_gate="PASS",
        validate=lambda: None,
    )
    metadata_lookup = SimpleNamespace(
        identity_key_version="remote-bcqe-test-v1",
    )

    class RegistryMustNotBeRead:
        def get_active_run_context(self, _experiment_id):
            pytest.fail("A DRAFT protocol must block before Registry context or I/O")

    writer = SimpleNamespace(
        registry=RegistryMustNotBeRead(),
        experiment_id="bcqe-experiment",
        run_id="bcqe-run",
    )

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text("{}", encoding="utf-8")
    protocol_file = tmp_path / "FCM_PROTOCOL.json"
    protocol_file.write_text("{}", encoding="utf-8")
    with patch(
        "oncoprecision.training.remote_bcqe._validate_fcm_protocol",
        return_value=(
            {"protocol_id": "bcqe-fcm-exploratory-protocol-v1", "status": "DRAFT"},
            protocol_file,
            _sha("protocol-file"),
        ),
    ):
        with pytest.raises(
            RemoteBCQEError,
            match="REMOTE_BCQE_PROTOCOL_NOT_FROZEN",
        ):
            run_remote_bcqe_fcm(
                asset_index=index,
                archives_by_name={},
                runtime_members_by_asset_id={},
                metadata_lookup=metadata_lookup,
                dataset_record=dataset_record,
                identity_key=b"m" * 32,
                identity_key_version="remote-bcqe-test-v1",
                catalog=object(),
                provider=object(),
                cache=object(),
                artifact_writer=writer,
                bundle_path=bundle_file,
                repository_root=tmp_path,
                protocol_snapshot_path=protocol_file,
                split_audit_sha256=_sha("split-audit"),
            )


def test_remote_fcm_runner_blocks_catalog_release_mismatch_before_feature_loader():
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="completed-audit",
        audit_receipt_count=3,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=(),
        metadata_csv_sha256=_sha("metadata"),
        remote_catalog_sha256=_sha("catalog"),
        acquisition_manifest_sha256=_sha("acquisition"),
    )
    dataset_record = SimpleNamespace(
        dataset_id=DATASET_ID,
        version=EXPECTED_VERSION,
        admission_status=SimpleNamespace(value="ACCEPTED"),
        academic_research_use_gate="PASS",
        validate=lambda: None,
    )
    metadata_lookup = SimpleNamespace(
        identity_key_version="remote-bcqe-test-v1",
        metadata_csv_sha256=_sha("metadata"),
        catalog_sha256=_sha("different-catalog"),
    )
    writer = SimpleNamespace(
        registry=object(),
        experiment_id="bcqe-experiment",
        run_id="bcqe-run",
    )
    fake_manifest = {
        "dataset_manifest_sha256": index.dataset_manifest_sha256,
        "split_manifest_sha256": index.frozen_split_sha256,
        "split_audit_sha256": _sha("split-audit"),
    }
    with patch(
        "oncoprecision.training.remote_bcqe._validate_remote_fcm_bundle",
        return_value=(
            {"manifest": fake_manifest},
            {"status": "FROZEN", "protocol_id": "bcqe-fcm"},
            {"parameters": {}},
            _sha("protocol-file"),
            {},
        ),
    ):
        with pytest.raises(
            RemoteBCQEError,
            match="REMOTE_BCQE_REMOTE_RELEASE_BINDING_MISMATCH",
        ):
            run_remote_bcqe_fcm(
                asset_index=index,
                archives_by_name={},
                runtime_members_by_asset_id={},
                metadata_lookup=metadata_lookup,
                dataset_record=dataset_record,
                identity_key=b"m" * 32,
                identity_key_version="remote-bcqe-test-v1",
                catalog=object(),
                provider=object(),
                cache=object(),
                artifact_writer=writer,
                bundle_path="experiments/bcqe/bundle.json",
                repository_root=".",
                protocol_snapshot_path="docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json",
                split_audit_sha256=_sha("split-audit"),
            )


def test_remote_asset_index_rejects_split_manifest_bytes_hash_mismatch():
    _index, _patients, _receipts, split, manifest, journal, split_bytes, split_sha = (
        _build_index_fixture()
    )
    changed_bytes = split_bytes + b" "
    with pytest.raises(
        RemoteBCQEError,
        match="FROZEN_SPLIT_MANIFEST_FILE_HASH_MISMATCH",
    ):
        build_remote_bcqe_asset_index(
            dataset_manifest=manifest,
            audit_journal=journal,
            audit_run_id="remote-audit-run",
            frozen_split_manifest=split,
            frozen_split_manifest_bytes=changed_bytes,
            frozen_split_sha256=split_sha,
        )


def test_remote_fcm_runner_uses_train_and_validation_then_completes_registry(
    tmp_path,
):
    patients = [_patient(index) for index in range(3)]
    audit_assets = tuple(
        RemoteMammoMXFeatureAsset(
            asset_id=_asset(index + 1),
            image_sha256=_sha(f"runner-source-{index}"),
            pixel_sha256=_sha(f"runner-pixels-{index}"),
            patient_internal_id=patients[index],
            source_split=split,
            laterality="L" if index % 2 == 0 else "R",
            view="CC" if index % 2 == 0 else "MLO",
        )
        for index, split in enumerate(("TRAIN", "VALIDATION", "TEST"))
    )
    # The full audit covers TEST, but the BCQE index must never retain its AssetRef.
    assets = audit_assets[:2]
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("runner-manifest"),
        audit_run_id="runner-audit",
        audit_receipt_count=3,
        frozen_split_sha256=_sha("runner-split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=assets,
        metadata_csv_sha256=_sha("runner-metadata"),
        remote_catalog_sha256=_sha("runner-catalog"),
        acquisition_manifest_sha256=_sha("runner-acquisition"),
        audit_code_manifest_sha256=_sha("audit-code"),
        audit_execution_config_sha256=_sha("audit-config"),
    )
    configuration = build_bcqe_fcm_configuration(frozen_split=True)
    manifest = {
        "dataset_manifest_sha256": index.dataset_manifest_sha256,
        "split_manifest_sha256": index.frozen_split_sha256,
        "split_audit_sha256": _sha("split-audit"),
        "protocol_sha256": _sha("protocol-canonical"),
        "preprocessing_sha256": _sha("preprocessing"),
        "config_sha256": _sha("configuration"),
        "statistical_analysis_plan_sha256": _sha("sap"),
        "code_commit_sha": "a" * 40,
        "code_tree_sha": "b" * 40,
        "environment": {
            "python_version": "3.12.16",
            "platform": "linux",
            "oncoprecision_version": "0.1.0",
        },
        "random_seeds": {
            "fcm": configuration["seed"],
            "b1": configuration["seed"] + 1000,
        },
        "endpoint_ids": ["bcqe-b0-train-stability"],
        "created_utc": "2026-12-22T10:00:00+00:00",
    }
    protocol = {
        "protocol_id": "bcqe-fcm-exploratory-protocol-v1",
        "status": "FROZEN",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "freeze_record_sha256": _sha("freeze-record"),
    }
    adapter = {
        "provenance_bindings": {},
        "runtime_bindings": {},
        "random_seed_bindings": {},
        "configuration_bindings": [],
        "endpoint_bindings": [
            {
                "endpoint_id": "bcqe-b0-train-stability",
                "metric_path": ["metrics", "B0_train_stability_ari_mean"],
                "sample_size_path": ["sample_sizes", "training_patients"],
                "uncertainty": None,
            }
        ],
        "finished_utc_path": ["finished_utc"],
        "limitations_path": ["limitations"],
        "artifact_manifest_path": ["artifacts"],
    }
    bundle_config = {
        "schema_version": "1.0",
        "random_seeds": manifest["random_seeds"],
        "parameters": {
            "bcqe_fcm": configuration,
            "training_result_adapter": adapter,
        },
    }
    state = {
        "active": False,
        "persisted": [],
        "completed": False,
        "opened_splits": [],
    }
    archive_names = sorted(COHORT_ARCHIVES)
    archives_by_name = {
        name: MammoMXArchiveSpec(
            name=name,
            size_bytes=20_000 + index,
            published_md5=EXPECTED_SOURCE_MD5[name],
            download_url=f"https://zenodo.org/records/17740027/files/{name}?download=1",
        )
        for index, name in enumerate(archive_names)
    }
    runtime_members = {
        asset.asset_id: MammoMXRemoteMember(
            archive_name=archive_names[index],
            member_name=f"cohort/{asset.asset_id}.dcm",
            image_id=f"synthetic-{index}",
            header_offset=100 + index,
            compressed_size=100,
            uncompressed_size=256,
            crc32=index + 1,
            compression_method=8,
            archive_size_bytes=20_000 + index,
            archive_etag=f'"synthetic-{index}-etag"',
            archive_validator_mode="HTTP_STRONG_ETAG",
            archive_published_md5=EXPECTED_SOURCE_MD5[archive_names[index]],
        )
        for index, asset in enumerate(audit_assets)
    }

    class FakeMetadataLookup:
        identity_key_version = "remote-bcqe-test-v1"
        metadata_csv_sha256 = index.metadata_csv_sha256
        catalog_sha256 = index.remote_catalog_sha256

        def __init__(self, asset_ids):
            self.asset_ids = frozenset(asset_ids)

        def __len__(self):
            return len(self.asset_ids)

        def restricted_to(self, asset_ids):
            selected = frozenset(asset_ids)
            assert selected == {assets[0].asset_id, assets[1].asset_id}
            return FakeMetadataLookup(selected)

    class FakeWriter:
        run_id = "remote-bcqe-run"
        experiment_id = "remote-bcqe-experiment"
        run_root = tmp_path / "artifact-run"

        def __init__(self):
            self.run_root.mkdir(parents=True, exist_ok=True)

        def persist_result(self, asset_ref, run_id, stage, model_version, result):
            assert state["active"] is True
            assert asset_ref.dataset_id == DATASET_ID
            assert asset_ref.dataset_version == EXPECTED_VERSION
            assert asset_ref.source_split in {"train", "validation"}
            assert run_id == self.run_id
            assert result["label_fields_used"] == [] or result["test_access_status"] == "NOT_ACCESSED"
            state["persisted"].append((asset_ref.asset_id, stage, asset_ref.source_split))
            return f"artifacts/{len(state['persisted'])}.json"

        def record_completed_run(self, **kwargs):
            assert kwargs["bundle_path"] == "experiments/bcqe/bundle.json"
            assert (self.run_root / "run_manifest.json").is_file()
            state["completed"] = True
            return {"status": "RECORDED", "run_id": self.run_id}

    writer = FakeWriter()

    class FakeLoader:
        def __init__(self, **kwargs):
            campaign_state_path = writer.run_root / "remote_bcqe" / "campaign_state.json"
            assert campaign_state_path.is_file()
            campaign_state = json.loads(campaign_state_path.read_text(encoding="utf-8"))
            assert campaign_state["schema_version"] == "1.0"
            assert campaign_state["status"] == "IN_PROGRESS"
            identity_bytes = json.dumps(
                campaign_state["campaign_identity"],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
            assert campaign_state["campaign_identity_sha256"] == hashlib.sha256(identity_bytes).hexdigest()
            state["campaign_state_verified_before_loader"] = True
            assert kwargs["train_patient_ids"] == [patients[0]]
            assert kwargs["samples_per_patient"] == configuration["samples_per_patient"]
            assert kwargs["seed"] == configuration["seed"]
            assert set(kwargs["runtime_members_by_asset_id"]) == {
                assets[0].asset_id,
                assets[1].asset_id,
            }
            assert len(kwargs["metadata_lookup"]) == 2

        def __iter__(self):
            yield SimpleNamespace(
                patient_group_key=patients[0],
                asset_ids=(assets[0].asset_id,),
                b0_features=np.linspace(0.0, 1.0, 256, dtype=np.float64)[:, None],
                b1_features=np.column_stack((
                    np.linspace(0.0, 1.0, 256, dtype=np.float64),
                    np.linspace(1.0, 2.0, 256, dtype=np.float64),
                    np.linspace(2.0, 3.0, 256, dtype=np.float64),
                )),
            )

    model = {
        "training_sample_count": 256,
        "stability_ari_vs_primary_mean": 0.91,
        "stability_ari_vs_primary_min": 0.88,
        "method": "B0",
    }
    summary = {
        "valid_pixel_count": 100,
        "cluster_0_fraction": 0.4,
        "cluster_1_fraction": 0.6,
        "uncertain_pixel_fraction": 0.1,
        "mean_normalized_membership_entropy": 0.5,
        "membership_preview": None,
    }

    @contextmanager
    def fake_open(asset, **kwargs):
        assert asset.source_split in {"TRAIN", "VALIDATION"}
        state["active"] = True
        state["opened_splits"].append(asset.source_split)
        try:
            yield (
                SimpleNamespace(
                    source_file_sha256=asset.image_sha256,
                    patient_internal_id=asset.patient_internal_id,
                ),
                (np.ones((8, 8)), np.ones((8, 8)), np.ones((8, 8)), np.ones((8, 8), dtype=bool)),
            )
        finally:
            state["active"] = False

    with (
        patch(
            "oncoprecision.training.remote_bcqe._validate_remote_fcm_bundle",
            return_value=(
                {"manifest": manifest},
                protocol,
                bundle_config,
                _sha("protocol-file"),
                adapter,
            ),
        ),
        patch(
            "oncoprecision.training.remote_bcqe.RemoteMammoMXCohortFeatureDataLoader",
            FakeLoader,
        ),
        patch(
            "oncoprecision.training.remote_bcqe._fit_variant",
            side_effect=[(dict(model, method="B0"), {}), (dict(model, method="B1"), {})],
        ) as fit_variant,
        patch(
            "oncoprecision.training.remote_bcqe.open_remote_mammo_mx_research_image",
            fake_open,
        ),
        patch(
            "oncoprecision.training.remote_bcqe._infer_image",
            return_value=summary,
        ),
    ):
        result = run_remote_bcqe_fcm(
            asset_index=index,
            archives_by_name=archives_by_name,
            runtime_members_by_asset_id=runtime_members,
            metadata_lookup=FakeMetadataLookup(asset.asset_id for asset in audit_assets),
            dataset_record=SimpleNamespace(
                validate=lambda: None,
                dataset_id=DATASET_ID,
                version=EXPECTED_VERSION,
                admission_status=SimpleNamespace(value="ACCEPTED"),
                academic_research_use_gate="PASS",
            ),
            identity_key=b"m" * 32,
            identity_key_version="remote-bcqe-test-v1",
            catalog=object(),
            provider=object(),
            cache=object(),
            artifact_writer=writer,
            bundle_path="experiments/bcqe/bundle.json",
            repository_root=".",
            protocol_snapshot_path="docs/research/pathways/bcqe-composition/FCM_PROTOCOL.json",
            split_audit_sha256=manifest["split_audit_sha256"],
        )

    assert result == {"status": "RECORDED", "run_id": "remote-bcqe-run"}
    assert fit_variant.call_count == 2
    assert state["completed"] is True
    assert state["active"] is False
    assert state["campaign_state_verified_before_loader"] is True
    assert state["opened_splits"] == ["TRAIN", "VALIDATION"]
    assert state["persisted"] == [
        (assets[0].asset_id, "bcqe-fcm-inference", "train"),
        (assets[1].asset_id, "bcqe-fcm-inference", "validation"),
    ]
    run_manifest = __import__("json").loads(
        (writer.run_root / "run_manifest.json").read_text(encoding="utf-8")
    )
    assert run_manifest["test_access_status"] == "NOT_ACCESSED"
    assert run_manifest["remote_audit_code_manifest_sha256"] == index.audit_code_manifest_sha256
    assert run_manifest["remote_audit_execution_config_sha256"] == index.audit_execution_config_sha256


def test_real_experiment_artifact_writer_persists_hmac_asset_b0_b1_arrays(tmp_path):
    run_root = tmp_path / "experiment-run"
    run_root.mkdir()

    class FakeRegistry:
        def get_active_run_context(self, experiment_id):
            assert experiment_id == "remote-bcqe-experiment"
            return {
                "start_receipt": {"run_id": "remote-bcqe-run"},
                "manifest": {"schema_version": "1.0"},
            }

    writer = ExperimentArtifactWriter(
        registry=FakeRegistry(),
        experiment_id="remote-bcqe-experiment",
        run_root=run_root,
    )
    asset_ref = SimpleNamespace(
        asset_id=_asset(123),
        dataset_id=DATASET_ID,
        dataset_version=EXPECTED_VERSION,
        source_split="train",
        source_sha256=_sha("hmac-writer-source"),
    )
    reference = writer.persist_result(
        asset_ref,
        "remote-bcqe-run",
        "bcqe-train-features",
        "remote-bcqe-test-version",
        {
            "schema_version": "1.0",
            "status": "REMOTE_BCQE_FEATURE_SAMPLE_PERSISTED",
            "source_sha256": asset_ref.source_sha256,
            "label_fields_used": [],
            "_batch_features": {
                "B0": np.arange(16, dtype=np.float32).reshape(16, 1),
                "B1": np.arange(48, dtype=np.float32).reshape(16, 3),
            },
        },
    )

    assert reference.endswith("/result.json")
    manifest_path = run_root / "streamed_assets" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["assets"]) == 1
    record = manifest["assets"][0]
    assert record["asset_key"] == asset_ref.asset_id
    assert record["source_split"] == "train"
    assert record["input_sha256"] == asset_ref.source_sha256
    roles = {item["role"] for item in record["artifacts"]}
    assert roles == {
        "bcqe-training-feature-batch",
        "bcqe-streamed-image-result",
    }
    arrays = [
        run_root / item["path"]
        for item in record["artifacts"]
        if item["path"].endswith(".npy")
    ]
    assert len(arrays) == 2
    b0, b1 = (np.load(path, allow_pickle=False) for path in sorted(arrays))
    assert b0.shape == (16, 1)
    assert b1.shape == (16, 3)
    assert all(path.is_file() for path in arrays)

    restored = writer.load_result(
        asset_ref,
        "bcqe-train-features",
        "remote-bcqe-test-version",
    )
    assert restored is not None
    assert restored["summary"]["source_sha256"] == asset_ref.source_sha256
    np.testing.assert_array_equal(restored["arrays"]["B0"], b0)
    np.testing.assert_array_equal(restored["arrays"]["B1"], b1)

    arrays[0].write_bytes(b"corrupted")
    with pytest.raises(
        StreamedBCQEError,
        match="STREAMED_ASSET_ARTIFACT_INTEGRITY_MISMATCH",
    ):
        writer.load_result(
            asset_ref,
            "bcqe-train-features",
            "remote-bcqe-test-version",
        )


def test_remote_train_loader_reuses_verified_feature_receipt_without_source_access():
    patient = _patient(7)
    asset = RemoteMammoMXFeatureAsset(
        asset_id=_asset(7),
        image_sha256=_sha("resumable-source"),
        pixel_sha256=_sha("resumable-pixels"),
        patient_internal_id=patient,
        source_split="TRAIN",
        laterality="L",
        view="CC",
    )
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="remote-audit",
        audit_receipt_count=1,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=(asset,),
    )
    archive = MammoMXArchiveSpec(
        name="B0.zip",
        size_bytes=4096,
        published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
        download_url="https://zenodo.org/records/17740027/files/B0.zip",
    )
    member = MammoMXRemoteMember(
        archive_name="B0.zip",
        member_name="B0/resumable-image.dcm",
        image_id="resumable-image",
        header_offset=100,
        compressed_size=128,
        uncompressed_size=256,
        crc32=12345,
        compression_method=8,
        archive_size_bytes=4096,
        archive_etag='"synthetic-etag"',
        archive_validator_mode="HTTP_STRONG_ETAG",
        archive_published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
    )
    b0 = np.arange(8, dtype=np.float32).reshape(8, 1)
    b1 = np.arange(24, dtype=np.float32).reshape(8, 3)

    class CachedWriter:
        def __init__(self):
            self.loaded = []

        def load_result(self, asset_ref, stage, model_version):
            self.loaded.append((asset_ref.asset_id, stage, model_version))
            return {
                "summary": {
                    "status": "REMOTE_BCQE_FEATURE_SAMPLE_PERSISTED",
                    "execution_scope": "TRAIN_ONLY_PATIENT_GROUPED",
                    "asset_id": asset.asset_id,
                    "patient_internal_id": patient,
                    "source_split": "TRAIN",
                    "source_sha256": asset.image_sha256,
                    "decoded_pixel_sha256": asset.pixel_sha256,
                    "sample_count": 8,
                    "valid_pixel_count": 64,
                },
                "arrays": {"B0": b0.copy(), "B1": b1.copy()},
            }

        def persist_result(self, *_args, **_kwargs):
            raise AssertionError("verified cached features must not be written again")

    class NoSourceCache:
        def contains(self, _asset_id):
            raise AssertionError("source cache must not be accessed")

        def evict_asset(self, _asset_id):
            raise AssertionError("source cache must not be evicted")

    writer = CachedWriter()
    loader = RemoteMammoMXCohortFeatureDataLoader(
        asset_index=index,
        train_patient_ids=[patient],
        archives_by_name={"B0.zip": archive},
        runtime_members_by_asset_id={asset.asset_id: member},
        metadata_lookup=object(),
        dataset_record=object(),
        identity_key=b"m" * 32,
        identity_key_version="remote-bcqe-test-v1",
        catalog=object(),
        provider=object(),
        cache=NoSourceCache(),
        artifact_writer=writer,
        experiment_run_id="experiment-run-1",
        samples_per_patient=8,
        seed=20261214,
        image_batch_size=1,
    )
    with patch(
        "oncoprecision.training.remote_bcqe.acquire_remote_mammo_mx_image",
        side_effect=AssertionError("source DICOM must not be re-downloaded or decoded"),
    ):
        batches = list(loader)

    assert len(batches) == 1
    assert batches[0].asset_ids == (asset.asset_id,)
    np.testing.assert_array_equal(batches[0].b0_features, b0)
    np.testing.assert_array_equal(batches[0].b1_features, b1)
    assert writer.loaded == [
        (asset.asset_id, "bcqe-train-features", "remote-bcqe-b0-b1-features-1.0")
    ]


def test_remote_train_loader_rejects_cached_feature_source_drift_before_network():
    patient = _patient(8)
    asset = RemoteMammoMXFeatureAsset(
        asset_id=_asset(8),
        image_sha256=_sha("correct-source"),
        pixel_sha256=_sha("correct-pixels"),
        patient_internal_id=patient,
        source_split="TRAIN",
        laterality="R",
        view="MLO",
    )
    index = RemoteMammoMXAssetIndex(
        dataset_manifest_sha256=_sha("manifest"),
        audit_run_id="remote-audit",
        audit_receipt_count=1,
        frozen_split_sha256=_sha("split"),
        patient_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        image_counts_by_split={"TRAIN": 1, "VALIDATION": 1, "TEST": 1},
        assets=(asset,),
    )
    archive = MammoMXArchiveSpec(
        name="B0.zip",
        size_bytes=4096,
        published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
        download_url="https://zenodo.org/records/17740027/files/B0.zip",
    )
    member = MammoMXRemoteMember(
        archive_name="B0.zip",
        member_name="B0/source-drift.dcm",
        image_id="source-drift",
        header_offset=100,
        compressed_size=128,
        uncompressed_size=256,
        crc32=12345,
        compression_method=8,
        archive_size_bytes=4096,
        archive_etag='"synthetic-etag"',
        archive_validator_mode="HTTP_STRONG_ETAG",
        archive_published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
    )

    class DriftedWriter:
        def load_result(self, *_args):
            return {
                "summary": {
                    "status": "REMOTE_BCQE_FEATURE_SAMPLE_PERSISTED",
                    "execution_scope": "TRAIN_ONLY_PATIENT_GROUPED",
                    "asset_id": asset.asset_id,
                    "patient_internal_id": patient,
                    "source_split": "TRAIN",
                    "source_sha256": _sha("old-source"),
                    "decoded_pixel_sha256": asset.pixel_sha256,
                    "sample_count": 8,
                    "valid_pixel_count": 64,
                },
                "arrays": {
                    "B0": np.ones((8, 1), dtype=np.float32),
                    "B1": np.ones((8, 3), dtype=np.float32),
                },
            }

    loader = RemoteMammoMXCohortFeatureDataLoader(
        asset_index=index,
        train_patient_ids=[patient],
        archives_by_name={"B0.zip": archive},
        runtime_members_by_asset_id={asset.asset_id: member},
        metadata_lookup=object(),
        dataset_record=object(),
        identity_key=b"m" * 32,
        identity_key_version="remote-bcqe-test-v1",
        catalog=object(),
        provider=object(),
        cache=object(),
        artifact_writer=DriftedWriter(),
        experiment_run_id="experiment-run-1",
        samples_per_patient=8,
        seed=20261214,
        image_batch_size=1,
    )
    with patch(
        "oncoprecision.training.remote_bcqe.acquire_remote_mammo_mx_image",
        side_effect=AssertionError("drift must not trigger a silent source re-fetch"),
    ):
        with pytest.raises(
            RemoteBCQEError,
            match="REMOTE_BCQE_CACHED_FEATURE_CONTEXT_MISMATCH",
        ):
            list(loader)


def test_remote_fcm_accepts_complete_source_audit_with_incomplete_density_classes():
    report = {
        "status": "CLASS_COVERAGE_INCOMPLETE",
        "training_eligible": False,
        "density_classifier_eligible": False,
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": True,
    }
    receipt = {
        "status": "COMPLETED",
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": True,
    }

    assert _remote_fcm_audit_report_is_eligible(report, receipt)


def test_remote_fcm_rejects_class_incomplete_audit_without_fcm_eligibility():
    report = {
        "status": "CLASS_COVERAGE_INCOMPLETE",
        "training_eligible": False,
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": False,
    }
    receipt = {
        "status": "COMPLETED",
        "full_cohort_archive_coverage": True,
        "remote_fcm_eligible": False,
    }

    assert not _remote_fcm_audit_report_is_eligible(report, receipt)


def test_remote_runner_requires_exact_clean_code_commit_and_tree(monkeypatch, tmp_path):
    from oncoprecision.training.bcqe_fcm import BCQEFuzzyTrainingError

    payload = {
        "code_commit_sha": "a" * 40,
        "code_tree_sha": "b" * 40,
    }
    manifest = SimpleNamespace(payload=payload)
    monkeypatch.setattr(
        "oncoprecision.training.remote_bcqe._git_provenance",
        lambda _root: ("a" * 40, "b" * 40),
    )
    _verify_remote_code_provenance(tmp_path, manifest)

    monkeypatch.setattr(
        "oncoprecision.training.remote_bcqe._git_provenance",
        lambda _root: ("c" * 40, "b" * 40),
    )
    with pytest.raises(
        RemoteBCQEError,
        match="REMOTE_BCQE_EXECUTED_CODE_PROVENANCE_MISMATCH",
    ):
        _verify_remote_code_provenance(tmp_path, manifest)

    def dirty_checkout(_root):
        raise BCQEFuzzyTrainingError("GIT_WORKTREE_DIRTY")

    monkeypatch.setattr(
        "oncoprecision.training.remote_bcqe._git_provenance",
        dirty_checkout,
    )
    with pytest.raises(RemoteBCQEError, match="GIT_WORKTREE_DIRTY"):
        _verify_remote_code_provenance(tmp_path, manifest)


def test_remote_metadata_lookup_restricted_to_train_validation_discards_test_patient_token():
    train_asset = _asset(101)
    validation_asset = _asset(102)
    test_asset = _asset(103)
    def metadata(asset_id, patient):
        return MammoMXRemoteAssetMetadata(
            asset_id=asset_id,
            patient_internal_id=patient,
            laterality="L",
            view="CC",
            birads_code="B1",
            density_code="D2",
            density_index=1,
            rows=1024,
            cols=1024,
        )
    lookup = MammoMXRemoteMetadataLookup(
        metadata_csv_sha256=_sha("metadata"),
        catalog_sha256=_sha("catalog"),
        identity_key_version="remote-bcqe-test-v1",
        entries={
            train_asset: ("PATIENT-TRAIN", metadata(train_asset, _patient(1))),
            validation_asset: (
                "PATIENT-VALIDATION",
                metadata(validation_asset, _patient(2)),
            ),
            test_asset: ("PATIENT-TEST-RAW-TOKEN", metadata(test_asset, _patient(3))),
        },
    )

    restricted = lookup.restricted_to((train_asset, validation_asset))
    assert len(restricted) == 2
    assert restricted.resolve_source_patient_token(train_asset) == "PATIENT-TRAIN"
    assert restricted.resolve_source_patient_token(validation_asset) == "PATIENT-VALIDATION"
    assert "PATIENT-TEST-RAW-TOKEN" not in repr(restricted)
    with pytest.raises(
        ValueError,
        match="REMOTE_ASSET_METADATA_MATCH_NOT_FOUND",
    ):
        restricted.resolve_source_patient_token(test_asset)

