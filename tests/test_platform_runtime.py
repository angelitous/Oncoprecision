from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import oncoprecision.integration.runtime as runtime_module
from oncoprecision.contracts import ImageMetadata
from oncoprecision.experiments.registry import canonical_json
from oncoprecision.datasets.spatial import canonical_sha256 as spatial_canonical_sha256
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.intake.engine import ingest_directory
from oncoprecision.dicom.reader import AcquisitionSupport, DicomImage
from oncoprecision.integration.pathway_adapters import (
    BCQEAdapter,
    DetectionAdapter,
    EvaluationAdapter,
    ExperimentIntelligenceAdapter,
    MLLEAdapter,
    NVCEAdapter,
    QCOrchestratorAdapter,
    ResearchInterfaceAdapter,
    ROIAnatomyAdapter,
    ScannerPhysicsAdapter,
    UncertaintyAdapter,
)
from oncoprecision.integration.runtime import (
    DataIntelligenceAdapter,
    ImageIntelligenceAdapter,
    ImageQCAdapter,
    IntegrationRuntime,
    PortEnvelope,
    RuntimeContext,
    SourceInventoryRequest,
    TrustedPrivacyReviewer,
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


_DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"


def _synthetic_dataset_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="synthetic-e027",
        name="Synthetic E0.27 conformance dataset",
        source="OncoPrecision generated software test fixture",
        version="1.0",
        license_id="SYNTHETIC-TEST-LICENSE",
        license_reference="test://synthetic-fixture-license",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="OncoPrecision synthetic fixture authors",
        permitted_use_scope="Software integration verification only",
        redistribution_conditions="Retain within automated test environment",
        research_restrictions="No patient research, clinical use or external distribution",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="test://synthetic-authorization",
        responsible_for_intake="Automated conformance suite",
        version_hash="a" * 64,
    )


def _make_intake_dicom(path: Path) -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = _DM_PRESENTATION
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = _DM_PRESENTATION
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = "SYNTHETIC-PATIENT-001"
    ds.PatientName = "SYNTHETIC^TEST"
    ds.Modality = "MG"
    ds.Rows, ds.Columns = 8, 8
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    ds.BurnedInAnnotation = "NO"
    ds.PixelData = np.arange(64, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path


def _signed_privacy_review(
    private_key: Ed25519PrivateKey,
    reviewer_id: str,
    authority_id: str,
    dataset_id: str,
    manifest_sha256: str,
    source_asset_sha256: str,
    direct_identifier_status: str = "REMOVED_OR_POLICY_APPROVED_PSEUDONYMIZED",
) -> tuple[str, TrustedPrivacyReviewer, dict]:
    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_id = hashlib.sha256(public_bytes).hexdigest()
    reviewer = TrustedPrivacyReviewer(
        reviewer_id=reviewer_id,
        authority_id=authority_id,
        public_key_raw=public_bytes,
    )
    issued = datetime.now(timezone.utc).replace(microsecond=0)
    statement = {
        "schema_version": "1.0",
        "reviewer_id": reviewer_id,
        "authority_id": authority_id,
        "dataset_id": dataset_id,
        "dataset_manifest_sha256": manifest_sha256,
        "source_asset_sha256": source_asset_sha256,
        "review_artifact_sha256": "d" * 64,
        "review_artifact_reference": "evidence://privacy-review/synthetic-fixture-001",
        "review_scope": "DICOM_DIRECT_IDENTIFIERS_PRIVATE_TAGS_PIXEL_OVERLAYS_BURNED_IN_TEXT",
        "direct_identifier_review_status": direct_identifier_status,
        "private_tag_review_status": "ABSENT_OR_REVIEWED_SAFE",
        "burned_in_text_review_status": "NO_PHI_DETECTED",
        "decision": "APPROVED_FOR_RETROSPECTIVE_RESEARCH",
        "issued_at_utc": issued.isoformat().replace("+00:00", "Z"),
        "expires_at_utc": (issued + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
    }
    canonical = canonical_json(statement).encode("utf-8")
    attestation = {
        "schema_version": "1.0",
        "algorithm": "Ed25519",
        "key_id": key_id,
        "statement": statement,
        "statement_sha256": hashlib.sha256(canonical).hexdigest(),
        "signature_base64": base64.b64encode(private_key.sign(canonical)).decode("ascii"),
    }
    return key_id, reviewer, attestation


def _data_runtime(
    data_root: Path,
    privacy_key: Ed25519PrivateKey,
) -> tuple[IntegrationRuntime, DatasetRecord]:
    dataset = _synthetic_dataset_record()
    public_bytes = privacy_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_id = hashlib.sha256(public_bytes).hexdigest()
    return (
        IntegrationRuntime(
            json.loads(REGISTRY.read_text(encoding="utf-8")),
            {
                "data_intelligence": DataIntelligenceAdapter(
                    [data_root],
                    {
                        key_id: TrustedPrivacyReviewer(
                            "reviewer-test-001", "test-institution", public_bytes
                        )
                    },
                ),
                "image_intelligence": ImageIntelligenceAdapter([data_root]),
                "image_qc": ImageQCAdapter(),
            },
        ),
        dataset,
    )


def _source_inventory_envelope(
    data_root: Path,
    dataset: DatasetRecord,
    source_hash: str,
    attestation: dict | None,
    spatial_manifest: PortEnvelope | None = None,
) -> PortEnvelope:
    return PortEnvelope(
        "SOURCE_INVENTORY",
        "1.0.0",
        "external_input",
        SourceInventoryRequest(
            dataset_root=str(data_root),
            dataset_record=dataset,
            identity_key=b"i" * 32,
            selected_asset_sha256=source_hash,
            privacy_review_attestation=attestation,
            spatial_manifest=spatial_manifest,
        ),
        {"operator_action": "EXPLICIT_LOCAL_DATASET_INTAKE"},
    )


def test_data_intelligence_signed_review_executes_end_to_end_image_qc(tmp_path, monkeypatch):
    data_root = tmp_path / "dataset"
    data_root.mkdir()
    source = _make_intake_dicom(data_root / "one.dcm")
    dataset = _synthetic_dataset_record()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    intake = ingest_directory(data_root, dataset, b"i" * 32)
    private_key = Ed25519PrivateKey.generate()
    key_id, reviewer, attestation = _signed_privacy_review(
        private_key,
        "reviewer-test-001",
        "test-institution",
        dataset.dataset_id,
        intake.manifest.manifest_sha256,
        source_hash,
    )
    runtime = IntegrationRuntime(
        json.loads(REGISTRY.read_text(encoding="utf-8")),
        {
            "data_intelligence": DataIntelligenceAdapter([tmp_path], {key_id: reviewer}),
            "image_intelligence": ImageIntelligenceAdapter([tmp_path]),
            "image_qc": ImageQCAdapter(),
        },
    )
    fake = _fake_dicom(source)
    monkeypatch.setattr(
        runtime_module,
        "read_dicom",
        lambda path, require_mammography=True: fake,
    )
    execution = runtime.execute(
        {},
        _context(),
        initial_inputs={
            "data_intelligence": {
                "source_inventory": _source_inventory_envelope(
                    data_root, dataset, source_hash, attestation,
                    spatial_manifest=_synthetic_spatial_manifest(dataset),
                )
            }
        },
    )

    assert execution.module_results["data_intelligence"].status == "EXECUTED"
    assert execution.module_results["image_intelligence"].status == "EXECUTED"
    assert execution.module_results["image_qc"].status == "EXECUTED"
    assert "admitted_asset" in execution.outputs["data_intelligence"]
    snapshot = execution.outputs["data_intelligence"]["dataset_snapshot"].payload
    assert snapshot["dataset_level_deidentification_verified"] is False
    assert snapshot["selected_asset_admission_decision"] == "ACCEPTED"
    asset = execution.outputs["data_intelligence"]["admitted_asset"]
    assert asset.evidence["privacy_review_status"] == "VERIFIED"
    assert asset.evidence["privacy_attestation_statement_sha256"] == attestation["statement_sha256"]
    assert execution.edge_statuses[
        "data_intelligence:admitted_asset->image_intelligence:admitted_asset:ADMITTED_IMAGE_ASSET"
    ] == "RUNTIME_CONFORMANCE_VERIFIED"
    assert execution.edge_statuses[
        "image_intelligence:image_representation->image_qc:image_representation:IMAGE_REPRESENTATION"
    ] == "RUNTIME_CONFORMANCE_VERIFIED"
    serialized = json.dumps(execution.summary())
    assert str(data_root) not in serialized
    assert "SYNTHETIC-PATIENT-001" not in serialized
    assert "SYNTHETIC^TEST" not in serialized


def test_data_intelligence_without_signed_review_emits_snapshot_but_no_admitted_asset(tmp_path, monkeypatch):
    data_root = tmp_path / "dataset"
    data_root.mkdir()
    source = _make_intake_dicom(data_root / "one.dcm")
    dataset = _synthetic_dataset_record()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    private_key = Ed25519PrivateKey.generate()
    runtime, _ = _data_runtime(tmp_path, private_key)
    called = False

    def should_not_decode(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("No pixel decoder call is allowed without signed privacy review.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_decode)
    execution = runtime.execute(
        {},
        _context(),
        initial_inputs={
            "data_intelligence": {
                "source_inventory": _source_inventory_envelope(
                    data_root, dataset, source_hash, None
                )
            }
        },
    )

    assert execution.module_results["data_intelligence"].status == "EXECUTED"
    assert "dataset_snapshot" in execution.outputs["data_intelligence"]
    assert "admitted_asset" not in execution.outputs["data_intelligence"]
    assert execution.module_results["image_intelligence"].status == "ABSTAIN"
    assert "UPSTREAM_OUTPUT_MISSING" in execution.module_results["image_intelligence"].reason_codes
    assert not called


def test_data_intelligence_rejects_attestation_bound_to_another_manifest(tmp_path, monkeypatch):
    data_root = tmp_path / "dataset"
    data_root.mkdir()
    source = _make_intake_dicom(data_root / "one.dcm")
    dataset = _synthetic_dataset_record()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    private_key = Ed25519PrivateKey.generate()
    wrong_manifest = "0" * 64
    key_id, reviewer, attestation = _signed_privacy_review(
        private_key,
        "reviewer-test-001",
        "test-institution",
        dataset.dataset_id,
        wrong_manifest,
        source_hash,
    )
    runtime = IntegrationRuntime(
        json.loads(REGISTRY.read_text(encoding="utf-8")),
        {
            "data_intelligence": DataIntelligenceAdapter([tmp_path], {key_id: reviewer}),
            "image_intelligence": ImageIntelligenceAdapter([tmp_path]),
            "image_qc": ImageQCAdapter(),
        },
    )
    called = False

    def should_not_decode(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Mismatched attestation must abstain before pixel decoding.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_decode)
    execution = runtime.execute(
        {},
        _context(),
        initial_inputs={
            "data_intelligence": {
                "source_inventory": _source_inventory_envelope(
                    data_root, dataset, source_hash, attestation
                )
            }
        },
    )

    snapshot = execution.outputs["data_intelligence"]["dataset_snapshot"].payload
    assert snapshot["selected_asset_admission_decision"] == "REQUIRES_REVIEW"
    assert "PRIVACY_REVIEW_SCOPE_HASH_MISMATCH" in snapshot["reason_codes"]
    assert "admitted_asset" not in execution.outputs["data_intelligence"]
    assert not called


def test_runtime_rejects_adapter_with_required_output_not_in_output_contracts(tmp_path):
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))

    class InvalidAdapter:
        module_id = "image_qc"
        input_contracts = ImageQCAdapter.input_contracts
        output_contracts = ImageQCAdapter.output_contracts
        required_output_ports = frozenset({"missing_port"})

        def execute(self, inputs, context):
            return {}

    with pytest.raises(ValueError, match="RUNTIME_ADAPTER_REQUIRED_OUTPUTS_INVALID"):
        IntegrationRuntime(
            registry,
            {
                "image_intelligence": ImageIntelligenceAdapter([tmp_path]),
                "image_qc": InvalidAdapter(),
            },
        )


def test_data_intelligence_rejects_unreviewed_direct_patient_identifiers(tmp_path, monkeypatch):
    data_root = tmp_path / "dataset"
    data_root.mkdir()
    source = _make_intake_dicom(data_root / "one.dcm")
    dataset = _synthetic_dataset_record()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    intake = ingest_directory(data_root, dataset, b"i" * 32)
    private_key = Ed25519PrivateKey.generate()
    key_id, reviewer, attestation = _signed_privacy_review(
        private_key,
        "reviewer-test-001",
        "test-institution",
        dataset.dataset_id,
        intake.manifest.manifest_sha256,
        source_hash,
        direct_identifier_status="NOT_REVIEWED",
    )
    runtime = IntegrationRuntime(
        json.loads(REGISTRY.read_text(encoding="utf-8")),
        {
            "data_intelligence": DataIntelligenceAdapter([tmp_path], {key_id: reviewer}),
            "image_intelligence": ImageIntelligenceAdapter([tmp_path]),
            "image_qc": ImageQCAdapter(),
        },
    )
    called = False

    def should_not_decode(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Direct patient identifiers must be reviewed before pixel decoding.")

    monkeypatch.setattr(runtime_module, "read_dicom", should_not_decode)
    execution = runtime.execute(
        {},
        _context(),
        initial_inputs={
            "data_intelligence": {
                "source_inventory": _source_inventory_envelope(
                    data_root, dataset, source_hash, attestation
                )
            }
        },
    )

    snapshot = execution.outputs["data_intelligence"]["dataset_snapshot"].payload
    assert snapshot["selected_asset_admission_decision"] == "REQUIRES_REVIEW"
    assert "PRIVACY_REVIEW_SCOPE_OR_DECISION_INVALID" in snapshot["reason_codes"]
    assert "admitted_asset" not in execution.outputs["data_intelligence"]
    assert not called



def _synthetic_spatial_manifest(dataset: DatasetRecord) -> PortEnvelope:
    images = []
    for patient_index in range(20):
        patient_hash = spatial_canonical_sha256({"synthetic_patient": patient_index})
        positive_uid = spatial_canonical_sha256({"synthetic_image": patient_index, "state": "POSITIVE"})
        negative_uid = spatial_canonical_sha256({"synthetic_image": patient_index, "state": "KNOWN_NEGATIVE"})
        for uid, state in ((positive_uid, "POSITIVE"), (negative_uid, "KNOWN_NEGATIVE")):
            images.append({
                "image_uid": uid,
                "patient_group_hmac_sha256": patient_hash,
                "relative_path": f"synthetic/{uid}.dcm",
                "image_sha256": spatial_canonical_sha256({"bytes": uid}),
                "pixel_sha256": spatial_canonical_sha256({"pixels": uid}),
                "width": 64,
                "height": 64,
                "annotation_state": state,
                "boxes": (
                    [{
                        "category_id": 1,
                        "bbox_xyxy": [8.0, 8.0, 24.0, 24.0],
                        "annotation_type": "READER_ADJUDICATED_BOX",
                        "annotation_source": "SYNTHETIC_FIXTURE_ONLY",
                        "reader_count": 2,
                    }]
                    if state == "POSITIVE" else []
                ),
                "negative_evidence": (
                    {
                        "evidence_type": "SYNTHETIC_EXPLICIT_NEGATIVE_FIXTURE",
                        "evidence_sha256": spatial_canonical_sha256({"negative": uid}),
                        "policy_id": "SYNTHETIC_TEST_ONLY",
                    }
                    if state == "KNOWN_NEGATIVE" else None
                ),
            })
    manifest = {
        "schema_version": "1.0",
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.version,
        "source_domain": "SYNTHETIC_RUNTIME_FIXTURE",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "aime_admission_status": "ACCEPTED",
        "rights_status": "ACCEPTED",
        "aime_record_sha256": dataset.version_hash,
        "rights_evidence_sha256": spatial_canonical_sha256("synthetic-rights"),
        "source_integrity_status": "VERIFIED",
        "full_cohort_archive_coverage": True,
        "patient_identity_status": "VERIFIED",
        "patient_linkage_evidence_sha256": spatial_canonical_sha256("synthetic-patient-linkage"),
        "coordinate_system": "SOURCE_PIXEL_XYXY",
        "coordinate_semantics_verified": True,
        "coordinate_semantics_evidence_sha256": spatial_canonical_sha256("synthetic-coordinate-semantics"),
        "negative_policy_verified": True,
        "negative_policy_evidence_sha256": spatial_canonical_sha256("synthetic-negative-policy"),
        "source_manifest_sha256": spatial_canonical_sha256("synthetic-source-manifest"),
        "annotation_manifest_sha256": spatial_canonical_sha256("synthetic-annotation-manifest"),
        "label_map": {"Mass": 1},
        "images": images,
    }
    manifest["manifest_sha256"] = spatial_canonical_sha256(manifest)
    evidence = {
        "spatial_manifest_sha256": manifest["manifest_sha256"],
        "aime_record_sha256": manifest["aime_record_sha256"],
        "rights_evidence_sha256": manifest["rights_evidence_sha256"],
        "source_manifest_sha256": manifest["source_manifest_sha256"],
        "annotation_manifest_sha256": manifest["annotation_manifest_sha256"],
        "patient_linkage_evidence_sha256": manifest["patient_linkage_evidence_sha256"],
        "coordinate_semantics_evidence_sha256": manifest["coordinate_semantics_evidence_sha256"],
        "negative_policy_evidence_sha256": manifest["negative_policy_evidence_sha256"],
    }
    return PortEnvelope(
        "SPATIAL_MANIFEST",
        "1.0.0",
        "synthetic_spatial_source_adapter",
        manifest,
        evidence,
    )

def test_all_non_malignancy_edges_execute_through_one_runtime(tmp_path, monkeypatch):
    data_root = tmp_path / "dataset"
    data_root.mkdir()
    source = _make_intake_dicom(data_root / "one.dcm")
    dataset = _synthetic_dataset_record()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    intake = ingest_directory(data_root, dataset, b"i" * 32)
    private_key = Ed25519PrivateKey.generate()
    key_id, reviewer, attestation = _signed_privacy_review(
        private_key,
        "reviewer-test-001",
        "test-institution",
        dataset.dataset_id,
        intake.manifest.manifest_sha256,
        source_hash,
    )
    fake = _fake_dicom(source)
    monkeypatch.setattr(
        runtime_module,
        "read_dicom",
        lambda path, require_mammography=True: fake,
    )
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    adapters = {
        "data_intelligence": DataIntelligenceAdapter([tmp_path], {key_id: reviewer}),
        "image_intelligence": ImageIntelligenceAdapter([tmp_path]),
        "scanner_physics": ScannerPhysicsAdapter(),
        "image_qc": ImageQCAdapter(),
        "roi_anatomy": ROIAnatomyAdapter(),
        "bcqe": BCQEAdapter(),
        "nvce": NVCEAdapter(),
        "mlle": MLLEAdapter(),
        "detection": DetectionAdapter(),
        "uncertainty": UncertaintyAdapter(),
        "qc_orchestrator": QCOrchestratorAdapter(),
        "evaluation": EvaluationAdapter(),
        "experiment_intelligence": ExperimentIntelligenceAdapter(),
        "research_interface": ResearchInterfaceAdapter(),
    }
    runtime = IntegrationRuntime(registry, adapters)

    external_inputs = {
        "data_intelligence": {
            "source_inventory": _source_inventory_envelope(
                data_root, dataset, source_hash, attestation,
                spatial_manifest=_synthetic_spatial_manifest(dataset),
            )
        },
        "experiment_intelligence": {
            "dataset_snapshot": PortEnvelope(
                "DATASET_SNAPSHOT", "1.0.0", "external_input",
                {"dataset_id": dataset.dataset_id, "status": "SYNTHETIC_TEST_ONLY"},
                {"dataset_snapshot_sha256": "a" * 64},
            ),
            "task_definition": PortEnvelope(
                "TASK", "1.0.0", "external_input",
                {"task_id": "detection-lesion-localization", "experiment_id": "synthetic-runtime-test"},
                {"task_id": "detection-lesion-localization"},
            ),
            "frozen_protocol": PortEnvelope(
                "FROZEN_PROTOCOL", "1.0.0", "external_input",
                {"protocol_id": "synthetic-protocol-v1", "status": "FROZEN"},
                {"frozen_protocol_sha256": "b" * 64},
            ),
            "execution_adapter": PortEnvelope(
                "ALLOWLISTED_ADAPTER", "1.0.0", "external_input",
                {"adapter_id": "synthetic-no-op", "allowlisted": True, "entrypoint": "test:synthetic"},
                {"execution_adapter_id": "synthetic-no-op"},
            ),
        },
    }
    execution = runtime.execute({}, _context(), initial_inputs=external_inputs)

    assert execution.module_results["data_intelligence"].status == "EXECUTED"
    for module_id in (
        "image_intelligence", "scanner_physics", "image_qc", "roi_anatomy",
        "bcqe", "nvce", "mlle", "detection", "uncertainty",
        "qc_orchestrator", "evaluation", "experiment_intelligence",
        "research_interface",
    ):
        assert execution.module_results[module_id].status == "EXECUTED", (
            module_id, execution.module_results[module_id]
        )

    active = {
        key: status for key, status in execution.edge_statuses.items()
        if status != "BLOCKED_BY_POLICY"
    }
    assert len(active) == 30
    assert set(active.values()) == {"RUNTIME_CONFORMANCE_VERIFIED"}
    assert sum(value == "RUNTIME_CONFORMANCE_VERIFIED" for value in active.values()) == 30
    assert execution.outputs["data_intelligence"]["annotation_set"].payload["images"]
    assert execution.outputs["data_intelligence"]["patient_split"].payload["split_unit"] == "PATIENT"
    assert execution.outputs["data_intelligence"]["annotation_set"].payload["source_paths_included"] is False
    assert sum(value == "BLOCKED_BY_POLICY" for value in execution.edge_statuses.values()) == 3
    assert execution.module_results["malignancy"].status == "BLOCKED"
    assert "malignancy" not in execution.outputs
    assert execution.outputs["roi_anatomy"]["anatomy_mask"].payload["accepted_anatomical_reference"] is False
    assert execution.outputs["bcqe"]["composition_map"].payload["membership_semantics"].startswith("UNSUPERVISED")
    assert execution.outputs["nvce"]["feature_set"].payload["tissue_truth_inferred"] is False
    measurement = execution.outputs["mlle"]["measurement_set"].payload
    assert measurement["measurement_scope"] == "2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE"
    assert measurement["physical_units_valid"] is False
    assert execution.outputs["detection"]["detection_result"].payload["roi_restriction"] is False
    assert execution.outputs["evaluation"]["evaluation_report"].payload["malignancy"]["status"] == "BLOCKED"
    assert execution.outputs["research_interface"]["research_dossier"].payload["malignancy"]["status"] == "BLOCKED"
