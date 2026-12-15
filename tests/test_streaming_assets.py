from __future__ import annotations

import csv
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    PhysioNetCLIProvider,
    SQLiteAssetRegistry,
    StreamingAssetEngine,
    StreamingAssetError,
    import_vindr_annotation_catalog,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


STUDY = "a" * 32
IMAGE = "b" * 32
TEST_STUDY = "c" * 32
TEST_IMAGE = "d" * 32


def _dataset_record() -> dict[str, object]:
    return DatasetRecord(
        dataset_id="vindr-mammo",
        name="Synthetic VinDr governance fixture",
        source="Synthetic test fixture",
        version="1.0.0",
        license_id="physionet-restricted-health-data-license-1.5.0",
        license_reference="https://physionet.org/content/vindr-mammo/1.0.0/",
        modality="2D FFDM DICOM MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="Synthetic fixture",
        permitted_use_scope="Synthetic software tests only",
        redistribution_conditions="No source bytes included",
        research_restrictions="No real data",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-15",
        authorization_evidence_reference="local://synthetic-test",
        responsible_for_intake="automated test",
    ).to_dict()


def _write_access_evidence(root: Path) -> tuple[Path, Path]:
    record = root / "dataset-record.json"
    record.write_text(json.dumps(_dataset_record()), encoding="utf-8")
    dua = root / "dua-attestation.json"
    dua.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "access_verified": True,
        "dua_version": "1.5.0",
        "dua_evidence_reference": "local://synthetic-dua",
        "credential_evidence_reference": "local://synthetic-credential",
        "verified_on": "2026-12-15",
        "verified_by_role": "automated test fixture",
    }), encoding="utf-8")
    return record, dua


def _register(registry: SQLiteAssetRegistry, *, study: str = STUDY, image: str = IMAGE,
              split: str = "training") -> str:
    return registry.register_asset(
        study_id=study,
        image_id=image,
        source_split=split,
        laterality="L",
        view_position="CC",
        breast_birads="4",
        breast_density="C",
        annotations={"findings": []},
    )


def _fake_runner_for(payload: bytes, access: bool = True):
    def runner(command, **kwargs):
        if command[1] == "access":
            stdout = json.dumps({
                "authenticated": access,
                "can_download": access,
                "requirements": [],
            })
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")
        if command[1] == "download":
            output = Path(command[command.index("--output") + 1])
            remote = command[command.index("--include") + 1]
            destination = output / remote
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)
            return subprocess.CompletedProcess(command, 0, stdout="downloaded", stderr="")
        raise AssertionError("Unexpected provider command.")

    return runner


def _engine(tmp_path: Path, registry: SQLiteAssetRegistry, *, payload: bytes = b"synthetic DICOM bytes"):
    record, dua = _write_access_evidence(tmp_path)
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)
    provider = PhysioNetCLIProvider(runner=_fake_runner_for(payload))
    return StreamingAssetEngine(
        registry=registry,
        cache=cache,
        provider=provider,
        dataset_record_path=record,
        dua_attestation_path=dua,
    ), cache


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_registry_persists_retrieval_reference_without_image_bytes(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    asset = registry.get_asset(asset_id)

    assert asset.remote_path == f"images/{STUDY}/{IMAGE}.dicom"
    assert asset.source_sha256 is None
    assert registry.catalog_summary()["pixel_bytes_stored_in_registry"] == 0


def test_registry_rejects_immutable_annotation_or_split_drift(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    _register(registry)
    with pytest.raises(StreamingAssetError, match="IMMUTABLE_METADATA_CONFLICT"):
        registry.register_asset(
            study_id=STUDY,
            image_id=IMAGE,
            source_split="training",
            laterality="L",
            view_position="CC",
            breast_birads="5",
            breast_density="C",
            annotations={"findings": []},
        )


def test_import_vindr_catalog_indexes_csv_and_seals_test_rows(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    record, dua = _write_access_evidence(tmp_path)
    breast = tmp_path / "breast-level_annotations.csv"
    finding = tmp_path / "finding_annotations.csv"
    _write_csv(
        breast,
        [
            "image_id", "study_id", "series_id", "laterality", "view_position",
            "height", "width", "breast_birads", "breast_density", "split",
        ],
        [
            {
                "image_id": IMAGE, "study_id": STUDY, "series_id": "e" * 32,
                "laterality": "L", "view_position": "CC", "height": 64, "width": 64,
                "breast_birads": "4", "breast_density": "C", "split": "training",
            },
            {
                "image_id": TEST_IMAGE, "study_id": TEST_STUDY, "series_id": "f" * 32,
                "laterality": "R", "view_position": "MLO", "height": 64, "width": 64,
                "breast_birads": "5", "breast_density": "D", "split": "test",
            },
        ],
    )
    _write_csv(
        finding,
        [
            "image_id", "study_id", "series_id", "laterality", "breast_birads",
            "finding_categories", "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
        ],
        [{
            "image_id": IMAGE, "study_id": STUDY, "series_id": "e" * 32,
            "laterality": "L", "breast_birads": "4", "finding_categories": '["Mass"]',
            "finding_birads": "BI-RADS 4A", "xmin": 1, "ymin": 2,
            "xmax": 30, "ymax": 40, "split": "training",
        }, {
            "image_id": TEST_IMAGE, "study_id": TEST_STUDY, "series_id": "f" * 32,
            "laterality": "R", "breast_birads": "5", "finding_categories": "NOT_PARSED",
            "finding_birads": "NOT_PARSED", "xmin": "NOT_PARSED", "ymin": "NOT_PARSED",
            "xmax": "NOT_PARSED", "ymax": "NOT_PARSED", "split": "test",
        }],
    )

    result = import_vindr_annotation_catalog(
        breast_annotations_csv=breast,
        finding_annotations_csv=finding,
        registry=registry,
        dataset_record_path=record,
        dua_attestation_path=dua,
    )

    assert result["registered_training_assets"] == 1
    assert result["registered_sealed_test_assets"] == 1
    assert result["pixel_bytes_downloaded"] == 0
    assert result["patient_level_training_eligibility"].startswith("BLOCKED")
    train = registry.find_asset(study_id=STUDY, image_id=IMAGE)
    sealed = registry.find_asset(study_id=TEST_STUDY, image_id=TEST_IMAGE)
    assert train.annotations["findings"][0]["categories"] == ["Mass"]
    assert sealed.annotations == {"sealed": True}
    assert sealed.breast_birads == "SEALED"


def test_import_requires_accepted_governance_and_dua(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    record, dua = _write_access_evidence(tmp_path)
    value = json.loads(dua.read_text(encoding="utf-8"))
    value["access_verified"] = False
    dua.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(StreamingAssetError, match="ATTESTATION_NOT_VERIFIED"):
        import_vindr_annotation_catalog(
            breast_annotations_csv=tmp_path / "missing.csv",
            finding_annotations_csv=tmp_path / "missing2.csv",
            registry=registry,
            dataset_record_path=record,
            dua_attestation_path=dua,
        )


def test_physionet_provider_uses_single_exact_file_and_requires_real_access(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    asset = registry.get_asset(asset_id)
    calls = []
    payload = b"synthetic image"

    def runner(command, **kwargs):
        calls.append(command)
        return _fake_runner_for(payload)(command, **kwargs)

    provider = PhysioNetCLIProvider(runner=runner, staging_root=tmp_path / "stage")
    with provider.retrieve(asset) as downloaded:
        assert downloaded.read_bytes() == payload
        assert downloaded.name == f"{IMAGE}.dicom"

    download = next(command for command in calls if command[1] == "download")
    assert download[download.index("--include") + 1] == asset.remote_path
    assert download[download.index("--jobs") + 1] == "1"
    assert "--password" not in download


def test_physionet_provider_blocks_when_access_is_pending(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset = registry.get_asset(_register(registry))
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        return _fake_runner_for(b"unused", access=False)(command, **kwargs)

    provider = PhysioNetCLIProvider(runner=runner)
    with pytest.raises(StreamingAssetError, match="ACCESS_OR_DUA_NOT_APPROVED"):
        with provider.retrieve(asset):
            pass
    assert len(calls) == 1
    assert calls[0][1] == "access"


def test_process_fetches_verifies_processes_records_and_evicts(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    engine, cache = _engine(tmp_path, registry, payload=b"synthetic pixels")
    calls = {"count": 0}

    def processor(path, asset):
        calls["count"] += 1
        assert path.read_bytes() == b"synthetic pixels"
        return {"status": "ENGINEERING_TEST_COMPLETE", "asset_id": asset.asset_id}

    persisted = {}

    def persist_result(asset, run_id, stage, model_version, result):
        # The lease must still hold the image until the durable result receipt exists.
        assert cache.contains(asset.asset_id)
        reference = f"synthetic://results/{run_id}/{asset.asset_id}"
        persisted[run_id] = dict(result)
        return reference

    first = engine.process_asset(
        asset_id=asset_id,
        experiment_run_id="synthetic-run-001",
        stage="BCQE_SMOKE",
        model_version="synthetic-v0",
        processor=processor,
        persist_result=persist_result,
        evict_after_use=True,
    )
    assert first.input_sha256 == registry.get_asset(asset_id).source_sha256
    assert first.output_sha256
    assert first.result_reference == "synthetic://results/synthetic-run-001/" + asset_id
    assert "synthetic-run-001" in persisted
    assert not cache.contains(asset_id)

    # A later run can resolve the same stable asset key and fetch it again.
    second = engine.process_asset(
        asset_id=asset_id,
        experiment_run_id="synthetic-run-002",
        stage="BCQE_SMOKE",
        model_version="synthetic-v0",
        processor=processor,
        persist_result=persist_result,
        evict_after_use=True,
    )
    assert second.input_sha256 == first.input_sha256
    assert second.result_reference == "synthetic://results/synthetic-run-002/" + asset_id
    assert calls["count"] == 2
    assert not cache.contains(asset_id)
    with sqlite3.connect(registry.path) as connection:
        rows = connection.execute(
            "SELECT result_reference FROM processing_uses ORDER BY experiment_run_id"
        ).fetchall()
    assert [row[0] for row in rows] == [
        first.result_reference, second.result_reference
    ]


def test_failed_result_persistence_prevents_eviction_and_provenance(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    engine, cache = _engine(tmp_path, registry, payload=b"synthetic pixels")

    def fail_persist(*args):
        raise RuntimeError("synthetic durable store failure")

    with pytest.raises(RuntimeError, match="durable store failure"):
        engine.process_asset(
            asset_id=asset_id,
            experiment_run_id="synthetic-run-failed",
            stage="BCQE_SMOKE",
            model_version="synthetic-v0",
            processor=lambda path, asset: {"ok": True},
            persist_result=fail_persist,
            evict_after_use=True,
        )

    assert cache.contains(asset_id)
    with sqlite3.connect(registry.path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM processing_uses").fetchone()[0]
    assert count == 0


def test_process_blocks_sealed_test_before_remote_call(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    test_asset = _register(registry, study=TEST_STUDY, image=TEST_IMAGE, split="test")
    engine, cache = _engine(tmp_path, registry)
    with pytest.raises(StreamingAssetError, match="SEALED_TEST_ASSET"):
        engine.process_asset(
            asset_id=test_asset,
            experiment_run_id="must-not-run",
            stage="SMOKE",
            model_version="synthetic",
            processor=lambda path, asset: {"ok": True},
            persist_result=lambda asset, run_id, stage, model_version, result: "synthetic://sealed",
        )
    assert not cache.contains(test_asset)


def test_cache_reconciles_orphan_files_and_missing_indexed_objects(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=64)
    source = tmp_path / "source.bin"
    source.write_bytes(b"registered")
    cache.put("asset-a", source)

    with cache._connect() as connection:
        object_path = Path(connection.execute(
            "SELECT object_path FROM cache_objects"
        ).fetchone()[0])
    object_path.unlink()

    orphan_dir = cache.objects_root / "ff"
    orphan_dir.mkdir()
    orphan = orphan_dir / ("f" * 64)
    orphan.write_bytes(b"orphan")
    partial = orphan_dir / ".asset-interrupted.part"
    partial.write_bytes(b"partial")

    reconciled = BoundedAssetCache(cache.root, max_bytes=64)

    assert not reconciled.contains("asset-a")
    assert not orphan.exists()
    assert not partial.exists()
    assert reconciled.stats().used_bytes == 0


def test_engine_refetches_a_corrupted_cache_copy(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    engine, cache = _engine(tmp_path, registry, payload=b"original pixels")
    def persist(asset, run_id, stage, model, result):
        return f"synthetic://{run_id}/{stage}"

    first = engine.process_asset(
        asset_id=asset_id,
        experiment_run_id="synthetic-corruption-run-1",
        stage="BCQE",
        model_version="synthetic-v0",
        processor=lambda path, asset: {"bytes": path.read_bytes().decode("ascii")},
        persist_result=persist,
        evict_after_use=False,
    )
    assert cache.contains(asset_id)
    duplicate_source = tmp_path / "duplicate-reference.dicom"
    duplicate_source.write_bytes(b"original pixels")
    cache.put("synthetic-shared-asset-reference", duplicate_source)
    assert cache.stats().object_count == 1

    with cache._connect() as connection:
        object_path = Path(connection.execute(
            "SELECT o.object_path FROM cache_objects o "
            "JOIN cache_assets a ON a.sha256=o.sha256 WHERE a.asset_id=?",
            (asset_id,),
        ).fetchone()[0])
    object_path.write_bytes(b"tampered--pixels")

    second = engine.process_asset(
        asset_id=asset_id,
        experiment_run_id="synthetic-corruption-run-2",
        stage="BCQE",
        model_version="synthetic-v0",
        processor=lambda path, asset: {"bytes": path.read_bytes().decode("ascii")},
        persist_result=persist,
        evict_after_use=False,
    )

    assert first.input_sha256 == second.input_sha256
    assert cache.contains(asset_id)
    assert not cache.contains("synthetic-shared-asset-reference")
    with cache.acquire(asset_id) as cached:
        assert cached.path.read_bytes() == b"original pixels"


def test_cache_content_deduplicates_across_asset_ids(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=64)
    first, second = tmp_path / "first.dicom", tmp_path / "second.dicom"
    first.write_bytes(b"same bytes")
    second.write_bytes(b"same bytes")
    a = cache.put("asset-a", first)
    b = cache.put("asset-b", second)
    assert a.sha256 == b.sha256
    stats = cache.stats()
    assert stats.object_count == 1
    assert stats.asset_count == 2
    cache.evict_asset("asset-a")
    with cache.acquire("asset-b") as lease:
        assert lease.path.read_bytes() == b"same bytes"


def test_cache_evicts_lru_unleased_object_to_respect_hard_limit(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=5)
    first, second = tmp_path / "first.bin", tmp_path / "second.bin"
    first.write_bytes(b"12345")
    second.write_bytes(b"abcde")
    cache.put("asset-a", first)
    cache.put("asset-b", second)
    assert not cache.contains("asset-a")
    assert cache.contains("asset-b")
    assert cache.stats().used_bytes == 5


def test_cache_can_atomically_pin_object_at_publication(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=5)
    first, second = tmp_path / "first.bin", tmp_path / "second.bin"
    first.write_bytes(b"12345")
    second.write_bytes(b"abcde")

    pinned = cache.put("asset-a", first, pin=True)
    assert pinned.lease_id
    with pytest.raises(StreamingAssetError, match="CAPACITY_PINNED"):
        cache.put("asset-b", second)

    cache.release_lease(pinned.lease_id)
    cache.put("asset-b", second)
    assert not cache.contains("asset-a")
    assert cache.contains("asset-b")


def test_cache_never_evicts_active_lease_to_make_room(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=5)
    first, second = tmp_path / "first.bin", tmp_path / "second.bin"
    first.write_bytes(b"12345")
    second.write_bytes(b"abcde")
    cache.put("asset-a", first)
    with cache.acquire("asset-a"):
        with pytest.raises(StreamingAssetError, match="CAPACITY_PINNED"):
            cache.put("asset-b", second)
    assert cache.contains("asset-a")
    assert not cache.contains("asset-b")


def test_cache_rejects_content_hash_mismatch(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=64)
    source = tmp_path / "image.dicom"
    source.write_bytes(b"original")
    with pytest.raises(StreamingAssetError, match="SOURCE_HASH_MISMATCH"):
        cache.put("asset-a", source, expected_sha256="0" * 64)


def test_cache_cleanup_is_dry_run_unless_execute_is_explicit(tmp_path):
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=64)
    source = tmp_path / "image.dicom"
    source.write_bytes(b"payload")
    cache.put("asset-a", source)
    preview = cache.cleanup(target_bytes=0)
    assert preview["executed"] is False
    assert cache.contains("asset-a")
    executed = cache.cleanup(target_bytes=0, execute=True)
    assert executed["executed"] is True
    assert not cache.contains("asset-a")


def test_cache_reuses_verified_image_across_training_passes_and_tracks_transfer(tmp_path):
    registry = SQLiteAssetRegistry(tmp_path / "registry.sqlite3")
    asset_id = _register(registry)
    payload = b"synthetic bytes reused by repeated epochs"
    engine, cache = _engine(tmp_path, registry, payload=payload)

    for epoch in (1, 2):
        engine.process_asset(
            asset_id=asset_id,
            experiment_run_id=f"synthetic-epoch-{epoch}",
            stage="BCQE_FCM",
            model_version="synthetic-v1",
            processor=lambda path, asset: {"byte_count": path.stat().st_size},
            persist_result=lambda asset, run_id, stage, model, result: (
                f"synthetic://{run_id}/{stage}"
            ),
            evict_after_use=False,
        )

    stats = cache.stats()
    assert cache.contains(asset_id)
    assert stats.cache_misses == 1
    assert stats.cache_hits == 1
    assert stats.bytes_downloaded == len(payload)
    assert stats.eviction_count == 0
    assert stats.bytes_evicted == 0
