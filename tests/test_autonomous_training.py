from __future__ import annotations

import sqlite3
import time

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    PhysioNetCLIProvider,
    SQLiteAssetRegistry,
    StreamingAssetEngine,
)
from oncoprecision.training.autonomous import (
    AutonomousImageWorker,
    AutonomousQueue,
    AutonomousQueueError,
    DiskBudgetManager,
)
from oncoprecision.training.streamed_bcqe import (
    PROCESSOR_VERSION,
    StreamedBCQEConfig,
    StreamedBCQEImageProcessor,
    ExperimentArtifactWriter,
)
from tests.test_streaming_assets import (
    _fake_runner_for,
    _register,
    _write_access_evidence,
)


def _synthetic_dicom_bytes(path, seed: int = 17) -> bytes:
    rng = np.random.default_rng(seed)
    pixels = rng.integers(100, 3500, size=(48, 48), dtype=np.uint16)
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.SOPClassUID = file_meta.MediaStorageSOPClassUID
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.StudyInstanceUID = generate_uid()
    dataset.SeriesInstanceUID = generate_uid()
    dataset.PatientID = "SYNTHETIC_PATIENT"
    dataset.Modality = "MG"
    dataset.ImageLaterality = "L"
    dataset.Laterality = "L"
    dataset.ViewPosition = "CC"
    dataset.ImageType = ["ORIGINAL", "PRIMARY"]
    dataset.Rows = 48
    dataset.Columns = 48
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.BurnedInAnnotation = "NO"
    dataset.PixelSpacing = [0.1, 0.1]
    dataset.PixelData = pixels.tobytes(order="C")
    dataset.save_as(path, enforce_file_format=True)
    return path.read_bytes()


class _ActiveRunRegistry:
    def __init__(self, experiment_id: str, run_id: str) -> None:
        self.experiment_id = experiment_id
        self.run_id = run_id

    def get_active_run_context(self, experiment_id: str):
        assert experiment_id == self.experiment_id
        return {"start_receipt": {"run_id": self.run_id}}


def _build_worker(
    tmp_path,
    *,
    split: str = "training",
    cache_retention_policy: str = "RETAIN_UNTIL_PRESSURE",
):
    source_dir = tmp_path / "provider-source"
    source_dir.mkdir()
    dicom_path = source_dir / "authorized-synthetic.dcm"
    payload = _synthetic_dicom_bytes(dicom_path)
    record, dua = _write_access_evidence(tmp_path)
    asset_registry = SQLiteAssetRegistry(tmp_path / "asset-registry.sqlite3")
    asset_id = _register(asset_registry, split=split)
    cache = BoundedAssetCache(tmp_path / "image-cache", max_bytes=4 * 1024**2)
    provider = PhysioNetCLIProvider(
        runner=_fake_runner_for(payload),
        staging_root=tmp_path / "provider-staging",
    )
    engine = StreamingAssetEngine(
        registry=asset_registry,
        cache=cache,
        provider=provider,
        dataset_record_path=record,
        dua_attestation_path=dua,
    )
    experiment_id = "autonomous-synthetic-experiment"
    run_id = "autonomous-synthetic-run-001"
    registry = _ActiveRunRegistry(experiment_id, run_id)
    run_root = tmp_path / "experiment-run"
    run_root.mkdir()
    writer = ExperimentArtifactWriter(
        registry=registry,
        experiment_id=experiment_id,
        run_root=run_root,
    )
    queue = AutonomousQueue(tmp_path / "autonomous-queue.sqlite3")
    processor = StreamedBCQEImageProcessor(
        StreamedBCQEConfig(
            samples_per_image=256,
            max_iterations=30,
            inference_batch_pixels=512,
            preview_side=8,
            seed=20261215,
            uncertainty_threshold=0.80,
            require_burned_in_annotation_no=True,
            reject_private_tags=True,
        )
    )
    worker = AutonomousImageWorker(
        queue=queue,
        asset_registry=asset_registry,
        cache=cache,
        engine=engine,
        experiment_registry=registry,
        artifact_writer=writer,
        processor=processor,
        disk_budget=DiskBudgetManager(
            run_root=run_root,
            min_free_bytes=1,
            max_run_artifact_bytes=16 * 1024**2,
        ),
        worker_id="pytest-worker",
        lease_seconds=3600,
        retry_base_seconds=0,
        max_attempts=2,
        model_version=PROCESSOR_VERSION,
        cache_retention_policy=cache_retention_policy,
    )
    return worker, queue, cache, asset_registry, asset_id, run_root


def test_queue_enqueue_is_idempotent_and_claim_is_exclusive(tmp_path):
    queue = AutonomousQueue(tmp_path / "queue.sqlite3")
    first = queue.enqueue(
        experiment_id="exp", run_id="run", asset_id="asset-a",
        stage="BCQE_FCM", model_version="v1",
    )
    second = queue.enqueue(
        experiment_id="exp", run_id="run", asset_id="asset-a",
        stage="BCQE_FCM", model_version="v1",
    )
    assert first["created"] is True
    assert second["created"] is False
    claim = queue.claim_next(worker_id="worker-a", lease_seconds=60)
    assert claim is not None
    assert claim.asset_id == "asset-a"
    assert queue.claim_next(worker_id="worker-b", lease_seconds=60) is None
    queue.complete(claim, result_reference="run/artifact.json")
    assert queue.status()["counts"]["COMPLETED"] == 1


def test_expired_lease_is_recovered_and_retry_exhaustion_is_terminal(tmp_path):
    queue = AutonomousQueue(tmp_path / "queue.sqlite3")
    queue.enqueue(
        experiment_id="exp", run_id="run", asset_id="asset-a",
        stage="BCQE_FCM", model_version="v1", max_attempts=2,
    )
    first = queue.claim_next(worker_id="worker-a", lease_seconds=60)
    assert first is not None
    with sqlite3.connect(queue.path) as connection:
        connection.execute(
            "UPDATE jobs SET lease_expires_at=? WHERE job_id=?",
            (time.time() - 1, first.job_id),
        )
    second = queue.claim_next(worker_id="worker-b", lease_seconds=60)
    assert second is not None
    assert second.attempt_count == 2
    state = queue.fail(second, reason_code="SYNTHETIC_FAILURE", retry_base_seconds=0)
    assert state == "FAILED"
    assert queue.status()["counts"]["FAILED"] == 1


def test_queue_never_accepts_sealed_test_assets(tmp_path):
    asset_registry = SQLiteAssetRegistry(tmp_path / "assets.sqlite3")
    test_asset_id = _register(asset_registry, split="test")
    queue = AutonomousQueue(tmp_path / "queue.sqlite3")
    with pytest.raises(AutonomousQueueError, match="SEALED_OR_NONTRAINING"):
        queue.enqueue_assets(
            asset_registry=asset_registry,
            experiment_id="exp",
            run_id="run",
            asset_ids=[test_asset_id],
            stage="BCQE_FCM",
            model_version="v1",
        )
    assert queue.status()["total_jobs"] == 0


def test_disk_budget_cleans_only_unleased_cache_objects(tmp_path, monkeypatch):
    run_root = tmp_path / "run-root"
    run_root.mkdir()
    retained_result = run_root / "checkpoint.json"
    retained_result.write_text('{"retained":true}', encoding="utf-8")
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=4 * 1024**2)
    source = tmp_path / "temporary-source.dcm"
    source.write_bytes(b"x" * (2 * 1024**2))
    cache.put("asset-cache-only", source)
    before = cache.stats()
    assert before.used_bytes == source.stat().st_size

    import shutil
    from oncoprecision.training import autonomous as autonomous_module

    # Use deterministic disk-usage readings. A live runner may free space between
    # the initial measurement and the budget check, making a free+1 threshold flaky.
    usage_type = type(shutil.disk_usage(run_root))
    free_before = 100
    free_after = free_before + source.stat().st_size + 1
    readings = iter((
        usage_type(total=1024**3, used=1024**3 - free_before, free=free_before),
        usage_type(total=1024**3, used=1024**3 - free_after, free=free_after),
    ))
    monkeypatch.setattr(
        autonomous_module.shutil,
        "disk_usage",
        lambda _path: next(readings),
    )
    manager = DiskBudgetManager(
        run_root=run_root,
        min_free_bytes=free_before + 1,
        max_run_artifact_bytes=1024,
    )
    report = manager.ensure_capacity(cache)
    assert report.status == "CAPACITY_AVAILABLE"
    assert report.cache_cleanup is not None
    assert cache.stats().used_bytes == 0
    assert source.is_file()
    assert retained_result.read_text(encoding="utf-8") == '{"retained":true}'


def test_autonomous_worker_retains_verified_cache_between_training_passes(tmp_path):
    worker, queue, cache, asset_registry, asset_id, run_root = _build_worker(tmp_path)
    enqueue = worker.enqueue_catalog_training_assets()
    assert enqueue == {"requested": 1, "created": 1, "already_registered": 0}

    result = worker.run_once()
    assert result["status"] == "COMPLETED"
    assert result["asset_key"] == asset_id
    assert result["input_sha256"] == asset_registry.get_asset(asset_id).source_sha256
    assert len(result["output_sha256"]) == 64
    assert result["cache_retained"] is True
    assert result["cache_retention_policy"] == "RETAIN_UNTIL_PRESSURE"
    assert cache.contains(asset_id) is True
    metrics = cache.stats()
    assert metrics.bytes_downloaded > 0
    assert metrics.cache_misses == 1

    persisted = list((run_root / "streamed_assets").rglob("result.json"))
    assert len(persisted) == 1
    body = persisted[0].read_text(encoding="utf-8")
    assert "ONE_IMAGE_EXPLORATORY_FIT_NOT_COHORT_TRAINING" in body
    assert "DICOM_2D_DECODED" in body

    with sqlite3.connect(asset_registry.path) as connection:
        uses = connection.execute(
            "SELECT COUNT(*) FROM processing_uses WHERE asset_id=?",
            (asset_id,),
        ).fetchone()[0]
    assert uses == 1
    assert queue.status()["counts"]["COMPLETED"] == 1

    # Re-enqueue after a restart does not duplicate or repeat a completed image.
    second_enqueue = worker.enqueue_catalog_training_assets()
    assert second_enqueue["already_registered"] == 1
    assert worker.run_once()["status"] == "IDLE"


def test_autonomous_worker_can_evict_after_use_when_explicitly_configured(tmp_path):
    worker, queue, cache, asset_registry, asset_id, _run_root = _build_worker(
        tmp_path,
        cache_retention_policy="EVICT_AFTER_USE",
    )
    worker.enqueue_catalog_training_assets()
    result = worker.run_once()
    assert result["status"] == "COMPLETED"
    assert result["cache_retention_policy"] == "EVICT_AFTER_USE"
    assert result["cache_retained"] is False
    assert not cache.contains(asset_id)
    assert cache.stats().bytes_downloaded > 0
