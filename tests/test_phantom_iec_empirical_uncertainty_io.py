from dataclasses import asdict
import json

import pytest

from oncoprecision.phantom.iec_empirical_uncertainty import IECEmpiricalUncertaintyState
from oncoprecision.phantom.iec_empirical_uncertainty_io import (
    IEC_DQE_EMPIRICAL_MANIFEST_SCHEMA_VERSION,
    load_iec_dqe_repeat_manifest,
)
from tests.test_phantom_iec_empirical_uncertainty import make_block, make_config


def make_manifest(block_count=5):
    config = asdict(make_config(monte_carlo_draws=1000))
    blocks = []
    for index in range(block_count):
        block = asdict(make_block(index))
        blocks.append(block)
    return {
        "schema_version": IEC_DQE_EMPIRICAL_MANIFEST_SCHEMA_VERSION,
        "config": config,
        "blocks": blocks,
    }


def write_manifest(tmp_path, payload, filename="study.json"):
    path = tmp_path / filename
    path.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
    return path


def test_manifest_loader_builds_typed_complete_blocks_and_hashes_input(tmp_path):
    payload = make_manifest()
    path = write_manifest(tmp_path, payload)

    manifest = load_iec_dqe_repeat_manifest(path)

    assert manifest.schema_version == 1
    assert len(manifest.input_manifest_sha256) == 64
    assert len(manifest.blocks) == 5
    assert manifest.blocks[0].horizontal_mtf.axis.value == "HORIZONTAL"
    assert isinstance(manifest.blocks[0].stp_calibration_artifact_references, tuple)
    assert len(manifest.blocks[0].stp_calibration_artifact_references) == 3
    assert len(manifest.blocks[0].nps_levels) == 7
    assert manifest.config.reference_first_hvl_mm_al == pytest.approx(0.74035)


def test_manifest_loader_rejects_unknown_fields_instead_of_silently_ignoring_them(tmp_path):
    payload = make_manifest()
    payload["blocks"][0]["patient_name"] = "not-allowed"
    path = write_manifest(tmp_path, payload)

    with pytest.raises(ValueError, match="unknown field"):
        load_iec_dqe_repeat_manifest(path)


def test_manifest_loader_rejects_duplicate_json_object_keys(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text(
        '{"schema_version": 1, "schema_version": 1, "config": {}, "blocks": []}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate object key"):
        load_iec_dqe_repeat_manifest(path)


def test_manifest_loader_rejects_unknown_schema_version(tmp_path):
    payload = make_manifest()
    payload["schema_version"] = 2
    path = write_manifest(tmp_path, payload)

    with pytest.raises(ValueError, match="schema_version"):
        load_iec_dqe_repeat_manifest(path)


def test_manifest_loader_rejects_unknown_root_keys(tmp_path):
    payload = make_manifest()
    payload["original_patient_ids"] = ["must-not-be-here"]
    path = write_manifest(tmp_path, payload)

    with pytest.raises(ValueError, match="root fields are invalid"):
        load_iec_dqe_repeat_manifest(path)


def test_loaded_manifest_runs_empirical_engine(tmp_path):
    from oncoprecision.phantom.iec_empirical_uncertainty import (
        analyze_iec_dqe_empirical_uncertainty,
    )

    manifest = load_iec_dqe_repeat_manifest(
        write_manifest(tmp_path, make_manifest())
    )
    result = analyze_iec_dqe_empirical_uncertainty(
        manifest.blocks,
        manifest.config,
    )

    assert result.state is IECEmpiricalUncertaintyState.ESTIMATED
    assert result.independent_block_count == 5
    assert len(result.curves) == 14
