from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import Dataset

import oncoprecision.integration.runtime as runtime_module
from oncoprecision.contracts import ImageMetadata
from oncoprecision.dicom.reader import AcquisitionSupport, DicomImage
from oncoprecision.integration.runtime import (
    ImageIntelligenceAdapter,
    ImageQCAdapter,
    IntegrationRuntime,
    PortEnvelope,
    RuntimeContext,
)

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "integration" / "platform_module_registry.json"


def _context() -> RuntimeContext:
    return RuntimeContext(
        run_id="runtime-conformance-test",
        dataset_snapshot_sha256="a" * 64,
        frozen_protocol_sha256="b" * 64,
        code_commit_sha="c" * 40,
        seed=42,
    )


def _asset_envelope(path: Path, payload_hash: str | None = None) -> PortEnvelope:
    digest = payload_hash or hashlib.sha256(path.read_bytes()).hexdigest()
    payload = {
        "asset_id": "asset-test-001",
        "dataset_record_id": "dataset-test-001",
        "local_path": str(path),
        "source_asset_sha256": digest,
        "rights_evidence_reference": "evidence://rights/test",
        "privacy_review_status": "VERIFIED",
        "admission_status": "ACCEPTED",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
    }
    evidence = {
        "dataset_record_id": payload["dataset_record_id"],
        "source_asset_sha256": digest,
        "rights_evidence_reference": payload["rights_evidence_reference"],
        "privacy_review_status": payload["privacy_review_status"],
    }
    return PortEnvelope(
        "ADMITTED_IMAGE_ASSET",
        "1.0.0",
        "data_intelligence",
        payload,
        evidence,
    )


def _runtime(data_root: Path) -> IntegrationRuntime:
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    return IntegrationRuntime(
        registry,
        {
            "image_intelligence": ImageIntelligenceAdapter([data_root]),
            "image_qc": ImageQCAdapter(),
        },
    )


def _fake_dicom(path: Path) -> DicomImage:
    pixels = np.arange(64, dtype=np.uint16).reshape(8, 8)
    metadata = ImageMetadata(
        modality="MG",
        sop_class_uid="1.2.840.10008.5.1.4.1.1.1.2",
        transfer_syntax_uid="1.2.840.10008.1.2.1",
        rows=8,
        columns=8,
        bits_allocated=16,
        bits_stored=16,
        high_bit=15,
        pixel_representation=0,
        samples_per_pixel=1,
        pixel_spacing_mm=(0.1, 0.1),
        photometric_interpretation="MONOCHROME2",
        burned_in_annotation="NO",
    )
    return DicomImage(
        pixels=pixels,
        metadata=metadata,
        acquisition_support=AcquisitionSupport.MAMMOGRAPHY_2D,
        source_file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        _transform_context=Dataset(),
    )


def test_runtime_executes_admitted_dicom_to_image_qc_handoffs(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.dcm"
    source.write_bytes(b"synthetic-test-fixture-only")
    fake = _fake_dicom(source)
    monkeypatch.setattr(
        runtime_module,
        "read_dicom",
        lambda path, require_mammography=True: fake,
    )
    execution = _runtime(tmp_path).execute(
        {"data_intelligence": {"admitted_asset": _asset_envelope(source)}},
        _context(),
    )

    assert execution.module_results["image_intelligence"].status == "EXECUTED"
    assert execution.module_results["image_qc"].status == "EXECUTED"
    assert set(execution.outputs["image_intelligence"]) == {
        "image_representation", "image_metadata", "image_provenance"
    }
    assert set(execution.outputs["image_qc"]) == {
        "image_qc_report", "image_qc_decision"
    }
    qc_decision = execution.outputs["image_qc"]["image_qc_decision"].payload
    assert qc_decision["clinical_adequacy_assessed"] is False
    assert qc_decision["diagnostic_interpretation"] is False
    summary = execution.summary()
    assert summary["executed_module_count"] == 2
    assert summary["claims"]["clinical_interpretation"] is False
    verified = [
        status for edge, status in execution.edge_statuses.items()
        if edge.startswith("image_intelligence:") and "->image_qc:" in edge
    ]
    assert len(verified) == 2
    assert set(verified) == {"RUNTIME_CONFORMANCE_VERIFIED"}


def test_runtime_abstains_when_admission_evidence_is_missing(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.dcm"
    source.write_bytes(b"synthetic-test-fixture-only")
    envelope = _asset_envelope(source)
    incomplete = PortEnvelope(
        envelope.contract_type,
        envelope.contract_version,
        envelope.producer_module,
        envelope.payload,
        {"source_asset_sha256": envelope.evidence["source_asset_sha256"]},
    )
    called = False

    def should_not_read(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("DICOM reader must not run before admission evidence passes.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_read)
    execution = _runtime(tmp_path).execute(
        {"data_intelligence": {"admitted_asset": incomplete}},
        _context(),
    )
    result = execution.module_results["image_intelligence"]
    assert result.status == "ABSTAIN"
    assert result.reason_codes == ("EDGE_REQUIRED_EVIDENCE_MISSING",)
    assert not called


def test_runtime_rejects_source_hash_mismatch_before_dicom_decode(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.dcm"
    source.write_bytes(b"synthetic-test-fixture-only")
    called = False

    def should_not_read(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Hash mismatch must be detected before pixel decoding.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_read)
    execution = _runtime(tmp_path).execute(
        {
            "data_intelligence": {
                "admitted_asset": _asset_envelope(source, payload_hash="0" * 64)
            }
        },
        _context(),
    )
    result = execution.module_results["image_intelligence"]
    assert result.status == "ABSTAIN"
    assert result.reason_codes == ("SOURCE_ASSET_HASH_MISMATCH",)
    assert not called


def test_runtime_rejects_paths_outside_explicit_data_roots(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    source = outside / "synthetic.dcm"
    source.write_bytes(b"synthetic-test-fixture-only")
    called = False

    def should_not_read(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Out-of-root files must be rejected before DICOM decode.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_read)
    execution = _runtime(allowed).execute(
        {"data_intelligence": {"admitted_asset": _asset_envelope(source)}},
        _context(),
    )
    result = execution.module_results["image_intelligence"]
    assert result.status == "ABSTAIN"
    assert result.reason_codes == ("ADMITTED_ASSET_OUTSIDE_ALLOWED_ROOT",)
    assert not called


def test_runtime_rejects_unverified_governance_state(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.dcm"
    source.write_bytes(b"synthetic-test-fixture-only")
    envelope = _asset_envelope(source)
    payload = dict(envelope.payload)
    payload["admission_status"] = "PENDING"
    unverified = PortEnvelope(
        envelope.contract_type,
        envelope.contract_version,
        envelope.producer_module,
        payload,
        envelope.evidence,
    )
    called = False

    def should_not_read(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Pending admission must not be decoded.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_read)
    execution = _runtime(tmp_path).execute(
        {"data_intelligence": {"admitted_asset": unverified}},
        _context(),
    )
    result = execution.module_results["image_intelligence"]
    assert result.status == "ABSTAIN"
    assert result.reason_codes == ("ADMITTED_ASSET_GOVERNANCE_GATE_NOT_PASSED",)
    assert not called


def test_runtime_context_requires_frozen_protocol_and_snapshot_hashes():
    with pytest.raises(ValueError, match="RUNTIME_DATASET_SNAPSHOT_HASH_INVALID"):
        RuntimeContext(
            run_id="bad",
            dataset_snapshot_sha256="not-a-hash",
            frozen_protocol_sha256="b" * 64,
            code_commit_sha="c" * 40,
            seed=0,
        )


def test_runtime_refuses_adapter_contract_drift():
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))

    class IncorrectImageAdapter:
        module_id = "image_intelligence"
        input_contracts = {"admitted_asset": "RAW_DICOM"}
        output_contracts = ImageIntelligenceAdapter.output_contracts

        def execute(self, inputs, context):
            raise AssertionError("Contract drift must be rejected at construction.")

    with pytest.raises(ValueError, match="RUNTIME_ADAPTER_INPUT_CONTRACT_MISMATCH"):
        IntegrationRuntime(
            registry,
            {
                "image_intelligence": IncorrectImageAdapter(),
                "image_qc": ImageQCAdapter(),
            },
        )
