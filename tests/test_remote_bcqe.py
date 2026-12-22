from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import json

import numpy as np
import pytest

from oncoprecision.datasets.mammo_mx import (
    DATASET_ID,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
)
from oncoprecision.datasets.mammo_mx_remote import MammoMXArchiveSpec, MammoMXRemoteMember
from oncoprecision.training.remote_bcqe import (
    RemoteBCQEError,
    RemoteMammoMXAssetIndex,
    RemoteMammoMXFeatureAsset,
    RemoteMammoMXCohortFeatureDataLoader,
    build_remote_bcqe_asset_index,
    open_remote_mammo_mx_validation_image,
    run_remote_bcqe_fcm,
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
    )
    state = {"active": False, "persisted": 0, "released": 0}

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
        cache=object(),
        artifact_writer=FakeWriter(),
        experiment_run_id="experiment-run-1",
        samples_per_patient=8,
        seed=20261214,
        image_batch_size=1,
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
    assert state == {"active": False, "persisted": 1, "released": 1}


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

