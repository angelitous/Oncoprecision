from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets import mammo_mx_remote as remote
from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.datasets.zenodo_zip_ranges import RemoteArchive
from oncoprecision.intake.engine import patient_pseudonym_from_source_token


class _FakeRangeFile:
    def __init__(self, url: str, archives: dict[str, bytes]) -> None:
        filename = next(name for name in archives if url.endswith(f"/{name}/content"))
        self.stream = io.BytesIO(archives[filename])

    def __enter__(self):
        return self.stream

    def __exit__(self, *_):
        self.stream.close()


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return stream.getvalue()


def _metadata_csv(path: Path) -> dict[str, str]:
    rows = [
        {
            "ImageID": "000001_R_CC_B0_D1",
            "Laterality": "R",
            "View": "CC",
            "BIRADS": "B0",
            "Breast Density": "D1",
            "Patient Age": "45",
            "Rows": "512",
            "Columns": "512",
        },
        {
            "ImageID": "000002_L_MLO_B1_D2",
            "Laterality": "L",
            "View": "MLO",
            "BIRADS": "B1",
            "Breast Density": "D2",
            "Patient Age": "51",
            "Rows": "640",
            "Columns": "480",
        },
        {
            "ImageID": "000003_R_MLO_B0_D3",
            "Laterality": "R",
            "View": "MLO",
            "BIRADS": "B0",
            "Breast Density": "D3",
            "Patient Age": "58",
            "Rows": "512",
            "Columns": "512",
        },
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return {
        "000001_R_CC_B0_D1": "B0.zip",
        "000002_L_MLO_B1_D2": "B1.zip",
        "000003_R_MLO_B0_D3": "B0.zip",
    }


def _dicom_bytes(patient_id: str, laterality: str, view: str, rows: int, columns: int) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
    dataset.SOPClassUID = meta.MediaStorageSOPClassUID
    dataset.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    dataset.StudyInstanceUID = generate_uid()
    dataset.SeriesInstanceUID = generate_uid()
    dataset.Modality = "MG"
    dataset.PatientID = patient_id
    dataset.PatientName = "ANON"
    dataset.ImageLaterality = laterality
    dataset.Laterality = laterality
    dataset.ViewPosition = view
    dataset.Rows = rows
    dataset.Columns = columns
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 12
    dataset.HighBit = 11
    dataset.PixelRepresentation = 0
    dataset.BurnedInAnnotation = "NO"
    pixels = (np.arange(rows * columns, dtype=np.uint32) % 4096).astype(np.uint16)
    dataset.PixelData = pixels.tobytes()
    target = io.BytesIO()
    dataset.save_as(target, enforce_file_format=True)
    return target.getvalue()


def _build_index(monkeypatch, tmp_path, member_bytes_by_id=None):
    metadata = tmp_path / "Metadata.csv"
    image_to_archive = _metadata_csv(metadata)
    member_bytes = member_bytes_by_id or {
        "000001_R_CC_B0_D1": b"DICOM-" + b"a" * 1024,
        "000002_L_MLO_B1_D2": b"DICOM-" + b"b" * 1024,
        "000003_R_MLO_B0_D3": b"DICOM-" + b"c" * 1024,
    }
    archives: dict[str, bytes] = {}
    for archive_name in remote.COHORT_ARCHIVES:
        members = {
            f"nested/cohort/{image_id}.dcm": member_bytes[image_id]
            for image_id, owner in image_to_archive.items()
            if owner == archive_name
        }
        archives[archive_name] = _zip_bytes(members)

    def fake_resolve(filename: str, *, timeout: float = 60.0):
        return RemoteArchive(
            filename=filename,
            url=f"https://zenodo.org/api/records/17740027/files/{filename}/content",
            size_bytes=len(archives[filename]),
            md5=remote.EXPECTED_ARCHIVE_MD5[filename],
            etag=None,
        )

    monkeypatch.setattr(remote, "resolve_remote_archive", fake_resolve)
    monkeypatch.setattr(
        remote,
        "HTTPRangeFile",
        lambda url, **kwargs: _FakeRangeFile(url, archives),
    )
    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.resolve_remote_archive",
        fake_resolve,
    )
    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.HTTPRangeFile",
        lambda url, **kwargs: _FakeRangeFile(url, archives),
    )

    from oncoprecision.datasets.mammo_mx import mammo_mx_dataset_record_template

    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(
        json.dumps(mammo_mx_dataset_record_template().to_dict()),
        encoding="utf-8",
    )
    identity_key = b"I" * 32
    locator_key = b"L" * 32
    catalog = remote.MammoMXRemoteLocatorCatalog(
        tmp_path / "private" / "locator.sqlite3",
        identity_key=identity_key,
        locator_encryption_key=locator_key,
    )
    manifest_path = tmp_path / "private" / "remote-manifest.json"
    manifest = remote.build_mammo_mx_remote_locator_index(
        metadata_csv=metadata,
        dataset_record_path=record_path,
        catalog=catalog,
        output_manifest_path=manifest_path,
    )
    return catalog, manifest, manifest_path, identity_key, locator_key, archives, member_bytes


def _split_manifest(manifest: dict, patients: list[str]) -> dict:
    payload = {
        "schema_version": "1.0",
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "split_unit": "PATIENT",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "splits": {
            "train": [patients[0]],
            "validation": [patients[1]],
            "test": [patients[2]],
        },
    }
    payload["split_manifest_sha256"] = remote._canonical_sha256(payload)
    return payload


def test_remote_locator_index_pseudonymizes_and_encrypts_source_locators(monkeypatch, tmp_path):
    catalog, manifest, manifest_path, identity_key, locator_key, _, _ = _build_index(
        monkeypatch, tmp_path
    )
    summary = catalog.index_summary()
    assert summary["asset_count"] == 3
    assert summary["patient_count"] == 3
    assert summary["manifest_sha256"] == manifest["manifest_sha256"]
    assert manifest["source_mode"] == "ZENODO_ZIP_MEMBER_RANGE"
    assert manifest["full_cohort_archive_coverage"] is True
    assert manifest["pixel_bytes_downloaded"] == 0
    assert manifest["training_eligible"] is False

    patient = patient_pseudonym_from_source_token(
        identity_key,
        dataset_id=remote.DATASET_ID,
        source_token="000001",
    )
    first = next(asset for asset in catalog.list_assets() if asset.patient_internal_id == patient)
    member_path, source_patient_token = catalog.decrypt_locator(first)
    assert member_path == "nested/cohort/000001_R_CC_B0_D1.dcm"
    assert source_patient_token == "000001"

    database_bytes = catalog.path.read_bytes()
    manifest_bytes = manifest_path.read_bytes()
    assert b"nested/cohort/000001_R_CC_B0_D1.dcm" not in database_bytes
    assert b"nested/cohort/000001_R_CC_B0_D1.dcm" not in manifest_bytes
    assert b"000001" not in database_bytes
    assert b"000001" not in manifest_bytes
    assert locator_key not in database_bytes


def test_aime_and_fcm_patient_identity_are_identical(monkeypatch, tmp_path):
    catalog, _, _, identity_key, _, _, _ = _build_index(monkeypatch, tmp_path)
    from oncoprecision.training.bcqe_fcm import _patient_pseudonym_from_image_id

    expected = patient_pseudonym_from_source_token(
        identity_key,
        dataset_id=remote.DATASET_ID,
        source_token="000001",
    )
    assert _patient_pseudonym_from_image_id(
        "000001_R_CC_B0_D1", identity_key
    ) == expected
    assert any(asset.patient_internal_id == expected for asset in catalog.list_assets())


def test_remote_source_fetches_only_requested_member_into_bounded_cache(monkeypatch, tmp_path):
    catalog, manifest, _, _, _, _, member_bytes = _build_index(monkeypatch, tmp_path)
    patients = sorted({asset.patient_internal_id for asset in catalog.list_assets()})
    source = remote.MammoMXRemoteAssetSource(
        catalog=catalog,
        cache=BoundedAssetCache(tmp_path / "private" / "cache", max_bytes=1_000_000),
        split_manifest=_split_manifest(manifest, patients),
    )
    asset = next(
        item for item in catalog.list_assets()
        if item.patient_internal_id == source.patient_to_split.keys().__iter__().__next__()
    )
    member_name, _ = catalog.decrypt_locator(asset)
    image_id = Path(member_name).stem
    with source.open_asset(asset.asset_id, purpose="TRAINING") as opened:
        assert opened.path.read_bytes() == member_bytes[image_id]
        assert opened.sha256 == hashlib.sha256(member_bytes[image_id]).hexdigest()
        assert source.cache.stats().active_leases == 1
    assert source.cache.stats().active_leases == 0
    assert source.cache.stats().used_bytes == len(member_bytes[image_id])
    assert asset.asset_id not in source._used_asset_ids
    with pytest.raises(RuntimeError, match="synthetic processing failure"):
        with source.open_asset(asset.asset_id, purpose="TRAINING"):
            raise RuntimeError("synthetic processing failure")
    assert source.cache.stats().active_leases == 0
    assert source.cache.stats().used_bytes == 0


def test_sealed_test_is_denied_before_any_remote_archive_request(monkeypatch, tmp_path):
    catalog, manifest, _, _, _, _, _ = _build_index(monkeypatch, tmp_path)
    patients = sorted({asset.patient_internal_id for asset in catalog.list_assets()})
    cache = BoundedAssetCache(tmp_path / "private" / "cache", max_bytes=1_000_000)
    source = remote.MammoMXRemoteAssetSource(
        catalog=catalog,
        cache=cache,
        split_manifest=_split_manifest(manifest, patients),
        expected_protocol_sha256="d" * 64,
        expected_code_commit_sha="e" * 40,
        expected_code_tree_sha="f" * 40,
    )
    test_asset = next(
        asset for asset in catalog.list_assets()
        if source.patient_to_split[asset.patient_internal_id] == "test"
    )
    with pytest.raises(remote.MammoMXRemoteError, match="SEALED_TEST_NOT_AUTHORIZED"):
        with source.open_asset(test_asset.asset_id, purpose="SEALED_TEST"):
            pytest.fail("sealed TEST must not be opened before the model/config receipt")
    receipt = {
        "schema_version": "1.0",
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "split_manifest_sha256": source.split_manifest_sha256,
        "best_model_sha256": "a" * 64,
        "configuration_sha256": "b" * 64,
        "protocol_sha256": source.expected_protocol_sha256,
        "code_commit_sha": source.expected_code_commit_sha,
        "code_tree_sha": source.expected_code_tree_sha,
        "purpose": "ONE_FINAL_SEALED_TEST_EVALUATION",
    }
    receipt["receipt_sha256"] = remote._canonical_sha256(receipt)
    receipt_file_bytes = (
        json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    receipt_file_sha256 = hashlib.sha256(receipt_file_bytes).hexdigest()
    source.authorize_sealed_test(
        receipt_payload=receipt,
        receipt_sha256=receipt_file_sha256,
    )
    assert catalog.sealed_test_is_authorized(
        source.split_manifest_sha256,
        protocol_sha256=source.expected_protocol_sha256,
        code_commit_sha=source.expected_code_commit_sha,
        code_tree_sha=source.expected_code_tree_sha,
    )
    with source.open_asset(test_asset.asset_id, purpose="SEALED_TEST") as opened:
        assert opened.path.is_file()
        assert opened.asset_id == test_asset.asset_id
    with pytest.raises(
        remote.MammoMXRemoteError,
        match="SEALED_TEST_ASSET_ALREADY_ACCESSED",
    ):
        with source.open_asset(test_asset.asset_id, purpose="SEALED_TEST"):
            pytest.fail("a sealed TEST asset must be readable only once")
    with pytest.raises(remote.MammoMXRemoteError, match="SEALED_TEST_ALREADY_ACCESSED"):
        source.authorize_sealed_test(
            receipt_payload=receipt,
            receipt_sha256=receipt_file_sha256,
        )


def test_split_manifest_tampering_and_duplicate_patients_are_rejected(monkeypatch, tmp_path):
    catalog, manifest, _, _, _, _, _ = _build_index(monkeypatch, tmp_path)
    patients = sorted({asset.patient_internal_id for asset in catalog.list_assets()})
    split = _split_manifest(manifest, patients)
    split["splits"]["test"] = split["splits"]["train"]
    with pytest.raises(remote.MammoMXRemoteError, match="REMOTE_SPLIT_MANIFEST_HASH_MISMATCH"):
        remote.MammoMXRemoteAssetSource(
            catalog=catalog,
            cache=BoundedAssetCache(tmp_path / "cache", max_bytes=1_000_000),
            split_manifest=split,
        )


def test_cache_purge_requires_verified_registry_result(monkeypatch, tmp_path):
    catalog, manifest, _, _, _, _, _ = _build_index(monkeypatch, tmp_path)
    patients = sorted({asset.patient_internal_id for asset in catalog.list_assets()})
    cache = BoundedAssetCache(tmp_path / "private" / "cache", max_bytes=1_000_000)
    source = remote.MammoMXRemoteAssetSource(
        catalog=catalog,
        cache=cache,
        split_manifest=_split_manifest(manifest, patients),
    )
    asset = catalog.list_assets()[0]
    payload = b"synthetic-already-audited-image-payload"
    staged = tmp_path / "synthetic.dcm"
    staged.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    cache.put(asset.asset_id, staged, expected_sha256=digest)
    catalog.bind_content(
        asset.asset_id,
        source_sha256=digest,
        pixel_sha256=hashlib.sha256(b"synthetic-pixel-array").hexdigest(),
        transfer_syntax_uid=None,
        photometric_interpretation=None,
        manufacturer=None,
        burned_in_annotation="UNKNOWN",
    )
    source._used_asset_ids.add(asset.asset_id)

    with pytest.raises(
        remote.MammoMXRemoteError,
        match="RAW_CACHE_PURGE_REQUIRES_VERIFIED_EXPERIMENT_RESULT",
    ):
        source.purge_after_verified_result({"status": "PENDING"})

    result = source.purge_after_verified_result({
        "status": "REGISTERED_AND_VERIFIED",
        "result_evidence": {"status": "PASS"},
    })
    assert result["evicted_asset_count"] == 1
    assert result["raw_cache_bytes_after"] == 0



def test_remote_dicom_verification_and_registry_gated_cache_purge(monkeypatch, tmp_path):
    rows = {
        "000001_R_CC_B0_D1": _dicom_bytes("000001", "R", "CC", 512, 512),
        "000002_L_MLO_B1_D2": _dicom_bytes("000002", "L", "MLO", 640, 480),
        "000003_R_MLO_B0_D3": _dicom_bytes("000003", "R", "MLO", 512, 512),
    }
    catalog, manifest, _, _, _, _, _ = _build_index(
        monkeypatch, tmp_path, member_bytes_by_id=rows
    )
    patients = sorted({asset.patient_internal_id for asset in catalog.list_assets()})
    cache = BoundedAssetCache(tmp_path / "private" / "cache", max_bytes=5_000_000)
    source = remote.MammoMXRemoteAssetSource(
        catalog=catalog,
        cache=cache,
        split_manifest=_split_manifest(manifest, patients),
    )
    train_asset = next(
        asset for asset in catalog.list_assets()
        if source.patient_to_split[asset.patient_internal_id] == "train"
    )
    from oncoprecision.dicom.reader import read_dicom

    with source.open_asset(train_asset.asset_id, purpose="TRAINING") as opened:
        image = read_dicom(opened.path)
        source.verify_decoded_image(train_asset.asset_id, image, path=opened.path)
        assert image.pixels.shape == (train_asset.rows, train_asset.columns)
    assert train_asset.asset_id in source._used_asset_ids

    receipt = source.finalize_task_receipt(
        tmp_path / "private" / "source-task-receipt.json",
        task_id="bcqe-reader-density-agreement",
        dataset_manifest_sha256=manifest["manifest_sha256"],
        protocol_sha256="a" * 64,
        configuration_sha256="b" * 64,
    )
    assert receipt["asset_count"] == 1
    assert receipt["assets"][0]["source_sha256"] == hashlib.sha256(
        rows[next(name for name in rows if name.startswith("000001"))]
    ).hexdigest() or receipt["assets"][0]["source_sha256"] in {
        hashlib.sha256(value).hexdigest() for value in rows.values()
    }
    assert cache.stats().used_bytes > 0

    with pytest.raises(
        remote.MammoMXRemoteError,
        match="RAW_CACHE_PURGE_REQUIRES_VERIFIED_EXPERIMENT_RESULT",
    ):
        source.purge_after_verified_result({"status": "PENDING"})
    purged = source.purge_after_verified_result({
        "status": "REGISTERED_AND_VERIFIED",
        "result_evidence": {"status": "PASS"},
    })
    assert purged["evicted_asset_count"] == 1
    assert purged["raw_cache_bytes_after"] == 0
