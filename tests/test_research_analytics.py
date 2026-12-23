from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from oncoprecision.training.research_analytics import (
    ResearchAnalyticsError,
    run_mlle_measurement_campaign,
    run_nvce_feature_campaign,
)


def _canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_canonical(value) + b"\n")


def _save_npy(path: Path, array: np.ndarray) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, array, allow_pickle=False)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _patient(index: int) -> str:
    return "p_" + f"{index:032x}"


def _fixture(tmp_path: Path, kind: str):
    data_root = tmp_path / "source-data"
    data_root.mkdir()
    repository = tmp_path / "repo"
    schema_directory = repository / "docs" / "schemas"
    schema_directory.mkdir(parents=True)
    canonical_schema = (
        Path(__file__).resolve().parents[1]
        / "docs" / "schemas" / "research-analytics-input-manifest.v1.schema.json"
    )
    (schema_directory / canonical_schema.name).write_bytes(canonical_schema.read_bytes())
    output = tmp_path / "runs"
    output.mkdir()
    protocol = tmp_path / "protocol.frozen.json"
    _write_json(
        protocol,
        {
            "schema_version": "1.0",
            "task_id": (
                "nvce-feature-stability"
                if kind == "NVCE_FEATURE_EXTRACTION"
                else "mlle-2d-measurement"
            ),
            "protocol_id": "synthetic-analytics-protocol-v1",
            "status": "FROZEN",
        },
    )
    split = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "split_unit": "PATIENT",
        "splits": {
            "train": [_patient(1)],
            "validation": [_patient(2)],
            "test": [_patient(3)],
        },
    }
    split_path = tmp_path / "patient-split.json"
    _write_json(split_path, split)
    entries = []
    for index, split_name in enumerate(("TRAIN", "VALIDATION", "TEST"), start=1):
        asset_id = hashlib.sha256(f"asset-{index}".encode()).hexdigest()
        entry = {
            "asset_id": asset_id,
            "patient_internal_id": _patient(index),
            "source_split": split_name,
        }
        if split_name == "TEST":
            # Deliberately point to a missing path. A compliant runner must not open it.
            if kind == "NVCE_FEATURE_EXTRACTION":
                entry.update({
                    "photometric_interpretation": "MONOCHROME2",
                    "signal_path": f"test/{asset_id}.npy",
                    "signal_sha256": "0" * 64,
                    "roi_mask_path": f"test/{asset_id}-roi.npy",
                    "roi_mask_sha256": "0" * 64,
                })
            else:
                entry.update({
                    "mask_path": f"test/{asset_id}.npy",
                    "mask_sha256": "0" * 64,
                })
            entries.append(entry)
            continue

        if kind == "NVCE_FEATURE_EXTRACTION":
            entry["photometric_interpretation"] = "MONOCHROME2"
            yy, xx = np.mgrid[:32, :40]
            roi = ((xx - 20) / 16) ** 2 + ((yy - 16) / 13) ** 2 <= 1
            signal = np.zeros((32, 40), dtype=np.float32)
            signal[roi] = np.clip(
                0.35 + 0.15 * np.sin(xx[roi] / 4) + 0.1 * np.cos(yy[roi] / 3),
                0,
                1,
            )
            clusters = np.full((32, 40), -1, dtype=np.int16)
            clusters[roi & (signal < 0.35)] = 0
            clusters[roi & (signal >= 0.35)] = 1
            entry["signal_path"] = f"images/{asset_id}.npy"
            entry["signal_sha256"] = _save_npy(data_root / entry["signal_path"], signal)
            entry["roi_mask_path"] = f"roi/{asset_id}.npy"
            entry["roi_mask_sha256"] = _save_npy(
                data_root / entry["roi_mask_path"], roi.astype(np.uint8)
            )
            entry["cluster_map_path"] = f"clusters/{asset_id}.npy"
            entry["cluster_map_sha256"] = _save_npy(
                data_root / entry["cluster_map_path"], clusters
            )
        else:
            mask = np.zeros((24, 32), dtype=np.uint8)
            mask[4:14, 7:23] = 1
            entry["mask_path"] = f"masks/{asset_id}.npy"
            entry["mask_sha256"] = _save_npy(data_root / entry["mask_path"], mask)
            entry["measurement_source_type"] = "ADJUDICATED_MASK"
            entry["pixel_spacing_mm"] = [0.5, 0.25]
            entry["pixel_spacing_validated"] = False
        entries.append(entry)

    manifest = {
        "schema_version": "1.0",
        "manifest_id": f"{kind.lower()}-synthetic-v1",
        "dataset_id": "mammo-mx-17740027",
        "dataset_version": "1.0.0",
        "admission_status": "ACCEPTED",
        "analysis_kind": kind,
        "source_manifest_sha256": _sha_bytes(b"canonical-source-manifest"),
        "split_manifest_sha256": _sha_bytes(split_path.read_bytes()),
        "entries": entries,
    }
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    manifest_path = tmp_path / f"{kind.lower()}-manifest.json"
    _write_json(manifest_path, manifest)
    return {
        "data_root": data_root,
        "repository": repository,
        "output": output,
        "protocol": protocol,
        "protocol_sha256": _sha_bytes(protocol.read_bytes()),
        "split": split_path,
        "manifest": manifest_path,
    }


def test_nvce_campaign_uses_two_cluster_catalog_and_never_opens_test(tmp_path):
    f = _fixture(tmp_path, "NVCE_FEATURE_EXTRACTION")
    result = run_nvce_feature_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "nvce",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
        noise_levels=(0.001, 0.002),
        stability_seed=17,
    )
    assert result["processed_assets"] == 2
    assert result["test_assets_not_accessed"] == 1
    catalog = json.loads((f["output"] / "nvce" / "nvce_feature_catalog.json").read_text())
    feature_ids = {item["feature_id"] for item in catalog["definitions"]}
    assert "fcm_cluster_01_intensity_rank_fraction" in feature_ids
    assert "fcm_cluster_01_fraction_grid_r6_c6" in feature_ids
    assert "fcm_cluster_02_intensity_rank_fraction" not in feature_ids
    records = [
        json.loads(line)
        for line in (f["output"] / "nvce" / "nvce_features.jsonl").read_text().splitlines()
    ]
    assert len(records) == 2
    assert all(record["source_split"] in {"TRAIN", "VALIDATION"} for record in records)
    assert all(record["roi_review_required"] is True for record in records)
    assert all(record["roi_origin"] == "EXTERNAL_HASH_BOUND_BINARY_MASK" for record in records)


def test_nvce_campaign_rejects_changed_npy_bytes_before_extraction(tmp_path):
    f = _fixture(tmp_path, "NVCE_FEATURE_EXTRACTION")
    manifest = json.loads(f["manifest"].read_text())
    first = manifest["entries"][0]
    (f["data_root"] / first["signal_path"]).write_bytes(b"tampered")
    with pytest.raises(ResearchAnalyticsError, match="SHA256"):
        run_nvce_feature_campaign(
            data_root=f["data_root"],
            manifest_path=f["manifest"],
            split_manifest_path=f["split"],
            protocol_path=f["protocol"],
            protocol_sha256=f["protocol_sha256"],
            output_dir=f["output"] / "nvce-tampered",
            repository_root=f["repository"],
            dataset_id="mammo-mx-17740027",
        )


def test_mlle_campaign_keeps_pixels_without_geometry_approval_and_skips_test(tmp_path):
    f = _fixture(tmp_path, "MLLE_2D_MEASUREMENT")
    result = run_mlle_measurement_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "mlle",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
    )
    assert result["processed_assets"] == 2
    assert result["test_assets_not_accessed"] == 1
    assert result["physical_units_emitted"] is False
    records = [
        json.loads(line)
        for line in (f["output"] / "mlle" / "mlle_measurements.jsonl").read_text().splitlines()
    ]
    assert all(record["measurement"]["physical_units_valid"] is False for record in records)
    assert all(record["measurement"]["components"][0]["area_mm2"] is None for record in records)


def test_mlle_campaign_requires_two_independent_geometry_gates_for_mm_units(tmp_path):
    f = _fixture(tmp_path, "MLLE_2D_MEASUREMENT")
    manifest = json.loads(f["manifest"].read_text())
    for entry in manifest["entries"][:2]:
        entry["pixel_spacing_validated"] = True
        entry["geometry_ref"] = "synthetic-phantom-reference"
        entry["geometry_evidence_sha256"] = _sha_bytes(b"reviewed-geometry-evidence")
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    _write_json(f["manifest"], manifest)

    with pytest.raises(ResearchAnalyticsError, match="EVIDENCE_NOT_ADMITTED"):
        run_mlle_measurement_campaign(
            data_root=f["data_root"],
            manifest_path=f["manifest"],
            split_manifest_path=f["split"],
            protocol_path=f["protocol"],
            protocol_sha256=f["protocol_sha256"],
            output_dir=f["output"] / "mlle-blocked",
            repository_root=f["repository"],
            dataset_id="mammo-mx-17740027",
            allow_validated_spacing=False,
        )

    result = run_mlle_measurement_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "mlle-approved",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
        allow_validated_spacing=True,
        geometry_evidence_sha256=_sha_bytes(b"reviewed-geometry-evidence"),
    )
    assert result["physical_units_emitted"] is True


def test_mlle_bbox_remains_distinct_from_contour_measurement(tmp_path):
    f = _fixture(tmp_path, "MLLE_2D_MEASUREMENT")
    manifest = json.loads(f["manifest"].read_text())
    for entry in manifest["entries"][:2]:
        entry.pop("mask_path")
        entry.pop("mask_sha256")
        entry.pop("measurement_source_type")
        entry["box_xyxy"] = [3, 4, 13, 19]
        entry["image_shape"] = [24, 32]
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    _write_json(f["manifest"], manifest)
    result = run_mlle_measurement_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "mlle-box",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
    )
    records = [
        json.loads(line)
        for line in (f["output"] / "mlle-box" / "mlle_measurements.jsonl").read_text().splitlines()
    ]
    assert result["processed_assets"] == 2
    assert records[0]["measurement"]["measurement_geometry"] == "BOUNDING_BOX"
    assert records[0]["measurement"]["lesion_contour_area_px2"] is None


def test_nvce_generates_reviewable_roi_candidate_when_no_mask_is_supplied(tmp_path):
    f = _fixture(tmp_path, "NVCE_FEATURE_EXTRACTION")
    manifest = json.loads(f["manifest"].read_text())
    for entry in manifest["entries"][:2]:
        entry.pop("roi_mask_path")
        entry.pop("roi_mask_sha256")
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    _write_json(f["manifest"], manifest)
    result = run_nvce_feature_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "nvce-otsu-roi",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
        roi_foreground_polarity="bright",
    )
    assert result["processed_assets"] == 2
    records = [
        json.loads(line)
        for line in (f["output"] / "nvce-otsu-roi" / "nvce_features.jsonl").read_text().splitlines()
    ]
    assert all(record["roi_origin"] == "OTSU_LARGEST_COMPONENT_HEURISTIC_CANDIDATE" for record in records)
    assert all(record["roi_review_required"] is True for record in records)
    assert all(record["roi_mask_sha256"] is None for record in records)


def test_nvce_external_roi_is_not_adjudicated_by_hash_alone(tmp_path):
    f = _fixture(tmp_path, "NVCE_FEATURE_EXTRACTION")
    result = run_nvce_feature_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "nvce-unreviewed",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
    )
    records = [
        json.loads(line)
        for line in (f["output"] / "nvce-unreviewed" / "nvce_features.jsonl").read_text().splitlines()
    ]
    assert result["processed_assets"] == 2
    assert all(record["roi_review_required"] is True for record in records)


def test_nvce_adjudicated_roi_requires_review_record_and_digest(tmp_path):
    f = _fixture(tmp_path, "NVCE_FEATURE_EXTRACTION")
    manifest = json.loads(f["manifest"].read_text())
    for entry in manifest["entries"][:2]:
        entry["roi_mask_review_status"] = "ADJUDICATED"
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    _write_json(f["manifest"], manifest)
    with pytest.raises(ResearchAnalyticsError, match="SCHEMA_REJECTED"):
        run_nvce_feature_campaign(
            data_root=f["data_root"],
            manifest_path=f["manifest"],
            split_manifest_path=f["split"],
            protocol_path=f["protocol"],
            protocol_sha256=f["protocol_sha256"],
            output_dir=f["output"] / "nvce-adjudicated-missing",
            repository_root=f["repository"],
            dataset_id="mammo-mx-17740027",
        )

    manifest = json.loads(f["manifest"].read_text())
    for entry in manifest["entries"][:2]:
        entry["roi_mask_adjudication_evidence_sha256"] = _sha_bytes(b"reader-adjudication")
        entry["roi_mask_review_reference"] = "local://synthetic-reader-review"
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = _sha_bytes(_canonical(manifest))
    _write_json(f["manifest"], manifest)
    run_nvce_feature_campaign(
        data_root=f["data_root"],
        manifest_path=f["manifest"],
        split_manifest_path=f["split"],
        protocol_path=f["protocol"],
        protocol_sha256=f["protocol_sha256"],
        output_dir=f["output"] / "nvce-adjudicated-valid",
        repository_root=f["repository"],
        dataset_id="mammo-mx-17740027",
    )
    records = [
        json.loads(line)
        for line in (f["output"] / "nvce-adjudicated-valid" / "nvce_features.jsonl").read_text().splitlines()
    ]
    assert all(record["roi_review_required"] is False for record in records)
    assert all(record["roi_mask_adjudication_evidence_sha256"] == _sha_bytes(b"reader-adjudication") for record in records)


def test_frozen_protocol_accepts_supervisor_canonical_digest_and_rejects_modified_content(tmp_path):
    from oncoprecision.training.research_analytics import (
        _validate_frozen_task_protocol,
    )

    protocol = {
        "schema_version": "1.0",
        "protocol_id": "nvce-protocol-canonical-digest-v1",
        "task_id": "nvce-feature-stability",
        "status": "FROZEN",
    }
    path = tmp_path / "protocol.json"
    _write_json(path, protocol)
    canonical_digest = _sha_bytes(_canonical(protocol))
    checked = _validate_frozen_task_protocol(
        path,
        canonical_digest,
        "nvce-feature-stability",
    )
    assert checked == protocol

    changed = dict(protocol)
    changed["roi_foreground_polarity"] = "dark"
    wrong_digest = _sha_bytes(_canonical(changed))
    with pytest.raises(ResearchAnalyticsError, match="PROTOCOL_SHA256_MISMATCH"):
        _validate_frozen_task_protocol(
            path,
            wrong_digest,
            "nvce-feature-stability",
        )


def test_nvce_excludes_pixel_padding_after_linear_rescale_transform():
    from oncoprecision.training.research_analytics import _normalize_nvce_signal

    raw = np.asarray(
        [[-100.0, -98.0, -96.0], [-94.0, -92.0, -90.0]],
        dtype=np.float32,
    )
    normalized, valid = _normalize_nvce_signal(
        raw,
        {
            "photometric_interpretation": "MONOCHROME2",
            "pixel_padding_value": 0,
            "pixel_padding_range_limit": 0,
            "rescale_slope": 2.0,
            "rescale_intercept": -100.0,
            "modality_lut_present": False,
        },
    )
    assert valid[0, 0] is False or not bool(valid[0, 0])
    assert bool(valid[0, 1:].all())
    assert normalized[0, 0] == 0.0


def test_nvce_fails_closed_when_modality_lut_padding_cannot_be_reconciled():
    from oncoprecision.training.research_analytics import (
        ResearchAnalyticsError,
        _normalize_nvce_signal,
    )

    raw = np.arange(16, dtype=np.float32).reshape(4, 4)
    with pytest.raises(ResearchAnalyticsError, match="MODALITY_LUT_PADDING_MASK_NOT_AVAILABLE"):
        _normalize_nvce_signal(
            raw,
            {
                "photometric_interpretation": "MONOCHROME2",
                "pixel_padding_value": 0,
                "modality_lut_present": True,
            },
        )
