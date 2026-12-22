import hashlib
import json
from pathlib import Path
import sys
from dataclasses import replace
import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.cli import main as cli_main
from oncoprecision.intake.engine import (
    IntakeStatus,
    ingest_directory,
    ingest_single_file,
    patient_internal_id_from_source_override,
)
from oncoprecision.dicom.reader import DicomReadError
from oncoprecision.intake.artifacts import persist_pixel_representations
from oncoprecision.intake.verification import verify_run
from oncoprecision.pipeline import analyze_dataset_directory


DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"



def corrupt_media_storage_sop_instance_uid(path: Path) -> None:
    """Create a true Part 10 mismatch without pydicom rewriting file meta."""
    raw = bytearray(path.read_bytes())
    marker = b"\x02\x00\x03\x00UI"
    offset = raw.index(marker)
    value_length = int.from_bytes(raw[offset + 6:offset + 8], "little")
    value_start = offset + 8
    stored = bytes(raw[value_start:value_start + value_length]).rstrip(b"\x00 ")
    uid = stored.decode("ascii")
    replacement = (uid[:-1] + ("1" if uid[-1] != "1" else "2")).encode("ascii")
    assert len(replacement) == len(stored)
    raw[value_start:value_start + value_length] = replacement + raw[
        value_start + len(replacement):value_start + value_length
    ]
    path.write_bytes(raw)


def make_dicom(path: Path, patient_id: str = "SENSITIVE_PATIENT_ID") -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = DM_PRESENTATION
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = DM_PRESENTATION
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = patient_id
    ds.PatientName = "Sensitive^Name"
    ds.Modality = "MG"
    ds.Rows, ds.Columns = 8, 8
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    ds.PixelData = np.arange(64, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path

def authorized_synthetic_record(
    dataset_id: str = "synthetic",
    name: str = "Synthetic test dataset",
) -> DatasetRecord:
    """Explicit test-only rights record; fixtures contain no patient data."""
    return DatasetRecord(
        dataset_id=dataset_id,
        name=name,
        source="OncoPrecision generated synthetic fixtures",
        version="1.0",
        license_id="SYNTHETIC-TEST-LICENSE",
        license_reference="test://synthetic-fixture-license",
        modality="MG",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="OncoPrecision synthetic fixture authors",
        permitted_use_scope="Automated software verification only",
        redistribution_conditions="Test fixtures remain within this repository test suite",
        research_restrictions="No patient research, clinical use or external dataset substitution",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-12",
        authorization_evidence_reference="test://synthetic-fixture-authorization",
        responsible_for_intake="OncoPrecision automated test suite",
    )



def test_intake_manifest_uses_hashes_and_keyed_pseudonyms(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    (data / "duplicate.dcm").write_bytes((data / "one.dcm").read_bytes())
    record = DatasetRecord(dataset_id="synthetic", name="Synthetic test", modality="MG")
    result = ingest_directory(data, record, b"x" * 32)
    assert result.manifest.file_count == 2
    assert result.manifest.unique_content_count == 1
    assert result.manifest.entries[0].duplicate_count == 2
    assert result.manifest.entries[0].status is IntakeStatus.VALID
    serialized = json.dumps(result.manifest.to_dict())
    assert "SENSITIVE_PATIENT_ID" not in serialized
    assert "Sensitive^Name" not in serialized
    assert "StudyInstanceUID" not in serialized
    assert result.governance.deidentification_verified is False


def test_intake_classifies_file_meta_sop_instance_uid_mismatch(tmp_path):
    import pydicom

    data = tmp_path / "data"
    data.mkdir()
    path = make_dicom(data / "mismatch.dcm")
    corrupt_media_storage_sop_instance_uid(path)
    ds = pydicom.dcmread(path)
    assert ds.file_meta.MediaStorageSOPInstanceUID != ds.SOPInstanceUID

    record = DatasetRecord(dataset_id="uid-mismatch", name="UID mismatch test")
    result = ingest_directory(data, record, b"x" * 32)
    entry = result.manifest.entries[0]

    assert entry.status is IntakeStatus.INCOMPLETE
    assert "DICOM_UID_MISMATCH" in entry.reason_codes


def test_manifest_hash_is_stable_across_repeated_intake_runs(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    source = make_dicom(data / "one.dcm")
    (data / "duplicate.dcm").write_bytes(source.read_bytes())
    record = DatasetRecord(dataset_id="stable", name="Stable manifest test")

    first = ingest_directory(data, record, b"s" * 32)
    second = ingest_directory(data, record, b"s" * 32)

    assert first.manifest.created_utc != second.manifest.created_utc
    assert first.manifest.manifest_sha256 == second.manifest.manifest_sha256
    assert first.manifest.source_content_sha256 == second.manifest.source_content_sha256
    assert first.manifest.file_count == second.manifest.file_count == 2
    assert first.manifest.unique_content_count == second.manifest.unique_content_count == 1
    assert first.manifest.entries[0].duplicate_count == 2


def test_patient_study_series_instance_hierarchy_is_pseudonymized_and_linked(tmp_path):
    import pydicom

    data = tmp_path / "data"
    data.mkdir()
    first_path = make_dicom(data / "first.dcm", patient_id="SAME_PATIENT")
    second_path = make_dicom(data / "second.dcm", patient_id="SAME_PATIENT")
    second = pydicom.dcmread(second_path)
    second.PatientID = "SAME_PATIENT"
    second.save_as(second_path, enforce_file_format=True)

    result = ingest_directory(
        data,
        DatasetRecord(dataset_id="hierarchy", name="Identity hierarchy test"),
        b"h" * 32,
    )
    entries = sorted(result.manifest.entries, key=lambda item: item.file_sha256)
    first_digest = hashlib.sha256(first_path.read_bytes()).hexdigest()
    second_digest = hashlib.sha256(second_path.read_bytes()).hexdigest()
    first_entry = next(item for item in entries if item.file_sha256 == first_digest)
    second_entry = next(item for item in entries if item.file_sha256 == second_digest)

    assert first_entry.patient_internal_id == second_entry.patient_internal_id
    assert first_entry.study_internal_id != second_entry.study_internal_id
    assert first_entry.series_internal_id != second_entry.series_internal_id
    assert first_entry.instance_internal_id != second_entry.instance_internal_id
    serialized = json.dumps(result.manifest.to_dict())
    assert "SAME_PATIENT" not in serialized
    assert str(first_path) not in serialized
    assert str(second_path) not in serialized


def test_intake_marks_non_positive_number_of_frames_incomplete(tmp_path):
    import pydicom

    data = tmp_path / "data"
    data.mkdir()
    path = make_dicom(data / "zero-frames.dcm")
    ds = pydicom.dcmread(path)
    ds.NumberOfFrames = 0
    ds.save_as(path, enforce_file_format=True)

    result = ingest_directory(
        data,
        DatasetRecord(dataset_id="zero-frames", name="Invalid frame count"),
        b"f" * 32,
    )
    entry = result.manifest.entries[0]

    assert entry.status is IntakeStatus.INCOMPLETE
    assert "NUMBER_OF_FRAMES_INVALID" in entry.reason_codes


def test_keyed_pseudonym_changes_when_secret_changes(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(dataset_id="synthetic", name="Synthetic test")
    a = ingest_directory(data, record, b"a" * 32).manifest.entries[0].patient_internal_id
    b = ingest_directory(data, record, b"b" * 32).manifest.entries[0].patient_internal_id
    assert a != b


def test_dataset_pipeline_returns_structured_aime_output_without_phi(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = authorized_synthetic_record()
    result = analyze_dataset_directory(data, record, b"x" * 32, tmp_path / "registry.json")
    value = result.to_dict()
    serialized = json.dumps(value)
    assert len(result.images) == 1
    assert result.images[0].dicom_metadata is not None
    assert result.images[0].dicom_metadata.modality == "MG"
    assert value["images"][0]["dicom_metadata"]["sop_class_uid"] == DM_PRESENTATION
    assert value["images"][0]["representations"][0]["name"] == "stored_pixel_values_decoded"
    assert value["images"][0]["provenance"]
    assert "SENSITIVE_PATIENT_ID" not in serialized
    assert "Sensitive^Name" not in serialized
    assert value["governance"]["deidentification_verified"] is False
    assert result.qc_report.status.value == "REVIEW_REQUIRED"



def test_unknown_dataset_license_never_passes_research_use_gate(tmp_path):
    from oncoprecision.governance.contracts import DatasetValidationState, UsagePermission

    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(
        dataset_id="unverified", name="Unverified test", license_id="UNKNOWN",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
    )
    result = ingest_directory(data, record, b"x" * 32)
    assert result.validation.license_gate == "REVIEW_REQUIRED"
    assert result.validation.status.value == "REVIEW_REQUIRED"


def test_research_use_gate_requires_validation_license_reference_and_academic_permission():
    base = authorized_synthetic_record("gate-test", "Gate test")
    assert base.academic_research_use_gate == "PASS"
    assert base.admission_status.value == "ACCEPTED"
    assert replace(base, license_reference=None).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.UNKNOWN).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.REQUIRES_PERMISSION).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.PROHIBITED).academic_research_use_gate == "BLOCKED"
    assert replace(base, rights_holder="UNKNOWN").admission_status.value == "REQUIRES_REVIEW"
    assert replace(base, consent_status=GovernanceEvidenceStatus.UNKNOWN).admission_status.value == "REQUIRES_REVIEW"
    assert replace(base, ethics_status=GovernanceEvidenceStatus.REJECTED).admission_status.value == "REJECTED"
    assert replace(base, deidentification_status=DeidentificationStatus.REVIEW_REQUIRED).admission_status.value == "REQUIRES_REVIEW"
    assert replace(base, validation_status=DatasetValidationState.BLOCKED).academic_research_use_gate == "BLOCKED"


def test_pipeline_abstains_before_aime_when_research_rights_are_unknown(tmp_path, monkeypatch):
    import oncoprecision.pipeline as pipeline_module

    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(dataset_id="unknown-rights", name="Unknown rights")

    def fail_if_aime_runs(*args, **kwargs):
        raise AssertionError("AIME must not decode pixels before rights verification.")

    monkeypatch.setattr(pipeline_module, "read_dicom", fail_if_aime_runs)
    result = analyze_dataset_directory(data, record, b"x" * 32, tmp_path / "registry.json")

    assert result.images == ()
    assert result.validation["license_gate"] == "REVIEW_REQUIRED"
    assert result.qc_report.status.value == "ABSTAIN"
    gate = next(
        check for check in result.qc_report.checks
        if check.name == "academic_research_rights"
    )
    assert gate.status.value == "ABSTAIN"


def test_pipeline_abstains_when_academic_use_is_prohibited(tmp_path, monkeypatch):
    import oncoprecision.pipeline as pipeline_module

    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = replace(
        authorized_synthetic_record("prohibited-rights", "Prohibited rights"),
        academic_use=UsagePermission.PROHIBITED,
    )
    monkeypatch.setattr(
        pipeline_module,
        "read_dicom",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("AIME must not run for prohibited academic use.")
        ),
    )
    result = analyze_dataset_directory(data, record, b"x" * 32, tmp_path / "registry.json")

    assert result.images == ()
    assert result.validation["license_gate"] == "BLOCKED"
    assert result.validation["status"] == "ABSTAIN"
    assert result.qc_report.status.value == "ABSTAIN"


def test_cli_intake_runs_end_to_end_and_persists_structured_outputs(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = authorized_synthetic_record("cli-synthetic", "CLI synthetic dataset")
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    registry_path = tmp_path / "registry" / "datasets.json"
    output_dir = tmp_path / "output"
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", "k" * 48)
    monkeypatch.setattr(sys, "argv", [
        "oncoprecision", "intake",
        "--input-dir", str(data),
        "--dataset-record", str(record_path),
        "--registry", str(registry_path),
        "--output-dir", str(output_dir),
    ])

    exit_code = cli_main()
    stdout = capsys.readouterr().out

    assert exit_code == 0
    assert registry_path.is_file()
    assert {
        "dataset_manifest.json",
        "governance_report.json",
        "dataset_validation.json",
        "pixel_representation_manifest.json",
        "scanner_registry.json",
        "study_dossiers_manifest.json",
        "research_output.json",
        "intake_report.json",
    } <= {path.name for path in output_dir.iterdir()}
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    manifest = json.loads((output_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    governance = json.loads((output_dir / "governance_report.json").read_text(encoding="utf-8"))
    validation = json.loads((output_dir / "dataset_validation.json").read_text(encoding="utf-8"))
    artifact_manifest = json.loads(
        (output_dir / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    dossier_manifest = json.loads(
        (output_dir / "study_dossiers_manifest.json").read_text(encoding="utf-8")
    )
    scanner_registry = json.loads(
        (output_dir / "scanner_registry.json").read_text(encoding="utf-8")
    )
    intake_report = json.loads(
        (output_dir / "intake_report.json").read_text(encoding="utf-8")
    )
    output = json.loads((output_dir / "research_output.json").read_text(encoding="utf-8"))
    assert registry["datasets"][0]["dataset_id"] == "cli-synthetic"
    assert manifest["manifest_sha256"] == validation["manifest_sha256"]
    assert validation["license_gate"] == "PASS"
    assert validation["admission_status"] == "ACCEPTED"
    assert governance["deidentification_verified"] is False
    assert len(output["images"]) == 1
    assert output["file_processing_results"][0]["processing_status"] == "PROCESSED_WITH_REVIEW"
    assert dossier_manifest["dossier_count"] == 1
    assert len(dossier_manifest["dossiers"]) == 1
    dossier_path = output_dir / dossier_manifest["dossiers"][0]["artifact"]
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    assert dossier["analysis_unit"] == "STUDY"
    assert len(dossier["images"]) == 1
    assert dossier["dossier_sha256"] == dossier_manifest["dossiers"][0]["dossier_sha256"]
    assert scanner_registry["scanner_profile_count"] == 0
    assert scanner_registry["unresolved_image_count"] == 1
    assert intake_report["admission_status"] == "ACCEPTED"
    assert intake_report["aime_decoded_image_count"] == 1
    assert output["intake_report"] == intake_report
    report_hash_payload = {
        key: value
        for key, value in intake_report.items()
        if key not in ("generated_utc", "report_sha256")
    }
    expected_report_sha256 = hashlib.sha256(
        json.dumps(
            report_hash_payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    assert intake_report["report_sha256"] == expected_report_sha256
    assert output["images"][0]["provenance"]
    assert artifact_manifest["image_count"] == 1
    assert artifact_manifest["representation_count"] == 2
    assert artifact_manifest["unique_artifact_count"] == 1
    representations = output["images"][0]["representations"]
    assert len(representations) == 2
    assert all(item["artifact_relative_path"] for item in representations)
    assert all(
        not Path(item["artifact_relative_path"]).is_absolute()
        for item in representations
    )
    stored_path = output_dir / representations[0]["artifact_relative_path"]
    modality_path = output_dir / representations[1]["artifact_relative_path"]
    assert stored_path.is_file() and modality_path.is_file()
    stored_array = np.load(stored_path, allow_pickle=False)
    modality_array = np.load(modality_path, allow_pickle=False)
    assert np.array_equal(stored_array, np.arange(64, dtype=np.uint8).reshape(8, 8))
    assert np.array_equal(modality_array, stored_array)
    combined = json.dumps([
        registry, manifest, governance, validation, artifact_manifest,
        dossier_manifest, dossier, scanner_registry, intake_report, output, stdout
    ])
    assert "SENSITIVE_PATIENT_ID" not in combined
    assert "Sensitive^Name" not in combined
    assert str(data / "one.dcm") not in combined
    assert str(output_dir) not in combined
    assert "output_directory" not in stdout
    output_artifacts = set(json.loads(stdout)["artifacts"])
    assert {
        "dataset_manifest.json",
        "governance_report.json",
        "dataset_validation.json",
        "pixel_representation_manifest.json",
        "scanner_registry.json",
        "study_dossiers_manifest.json",
        "research_output.json",
        "intake_report.json",
    } <= output_artifacts
    assert any(item.startswith("study_dossiers/") for item in output_artifacts)


def test_pixel_artifact_writer_rejects_array_hash_mismatch_without_partial_output(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = authorized_synthetic_record(
        "artifact-integrity",
        "Artifact integrity test",
    )
    result = analyze_dataset_directory(
        data, record, b"p" * 32, tmp_path / "registry.json"
    )
    image = result.images[0]
    bad_stored = replace(image.stored_pixels, pixel_sha256="f" * 64)
    bad_image = replace(image, stored_pixels=bad_stored)
    output = tmp_path / "output"

    with pytest.raises(ValueError, match="SHA-256"):
        persist_pixel_representations((bad_image,), output)

    assert not (output / "pixel_representations").exists()


def test_cli_keeps_manifest_but_blocks_aime_when_license_is_unverified(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(dataset_id="cli-blocked", name="Unverified CLI dataset")
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    registry_path = tmp_path / "registry.json"
    output_dir = tmp_path / "output"
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", "k" * 48)
    monkeypatch.setattr(sys, "argv", [
        "oncoprecision", "intake",
        "--input-dir", str(data),
        "--dataset-record", str(record_path),
        "--registry", str(registry_path),
        "--output-dir", str(output_dir),
    ])

    exit_code = cli_main()
    capsys.readouterr()

    assert exit_code == 0
    output = json.loads((output_dir / "research_output.json").read_text(encoding="utf-8"))
    validation = json.loads((output_dir / "dataset_validation.json").read_text(encoding="utf-8"))
    manifest = json.loads((output_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    artifact_manifest = json.loads(
        (output_dir / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["file_count"] == 1
    assert output["images"] == []
    assert output["file_processing_results"][0]["processing_status"] == "NOT_ATTEMPTED"
    assert validation["admission_status"] == "REQUIRES_REVIEW"
    assert artifact_manifest["image_count"] == 0
    assert artifact_manifest["representation_count"] == 0
    assert artifact_manifest["unique_artifact_count"] == 0
    assert validation["license_gate"] == "REVIEW_REQUIRED"
    assert output["qc"]["status"] == "ABSTAIN"




def test_pipeline_groups_instances_into_reproducible_study_dossier(tmp_path):
    import pydicom

    data = tmp_path / "data"
    data.mkdir()
    first_path = make_dicom(data / "first.dcm", patient_id="SYNTHETIC_PATIENT")
    second_path = make_dicom(data / "second.dcm", patient_id="SYNTHETIC_PATIENT")
    first = pydicom.dcmread(first_path)
    second = pydicom.dcmread(second_path)
    second.StudyInstanceUID = first.StudyInstanceUID
    second.PixelData = (np.arange(64, dtype=np.uint8) * 2).tobytes()
    for ds in (first, second):
        ds.Manufacturer = "Synthetic Manufacturer"
        ds.ManufacturerModelName = "Synthetic Mammography Unit"
        ds.SoftwareVersions = ["synthetic-1"]
    first.save_as(first_path, enforce_file_format=True)
    second.save_as(second_path, enforce_file_format=True)

    record = authorized_synthetic_record("study-e2e", "Study dossier test")
    first_result = analyze_dataset_directory(
        data, record, b"study-key-" + b"a" * 24, tmp_path / "registry.json"
    )
    second_result = analyze_dataset_directory(
        data, record, b"study-key-" + b"a" * 24, tmp_path / "registry.json"
    )

    assert len(first_result.images) == 2
    assert len(first_result.study_dossiers) == 1
    dossier = first_result.study_dossiers[0]
    assert dossier["analysis_unit"] == "STUDY"
    assert dossier["patient_internal_id"]
    assert dossier["study_internal_id"]
    assert len(dossier["source_files"]) == 2
    assert len(dossier["images"]) == 2
    assert len(dossier["lineage"]["source_file_sha256s"]) == 2
    assert len(dossier["lineage"]["derived_pixel_sha256s"]) == 2
    assert len(first_result.scanner_registry) == 1
    assert len(first_result.scanner_registry[0]["image_internal_ids"]) == 2
    assert dossier["dossier_sha256"] == second_result.study_dossiers[0]["dossier_sha256"]
    serialized = json.dumps(first_result.to_dict())
    assert "SYNTHETIC_PATIENT" not in serialized
    assert str(data) not in serialized
    assert "Sensitive^Name" not in serialized


def test_pipeline_records_aime_failure_per_file_without_hiding_other_images(
    tmp_path,
    monkeypatch,
):
    import oncoprecision.pipeline as pipeline_module

    data = tmp_path / "data"
    data.mkdir()
    good_path = make_dicom(data / "good.dcm", patient_id="SYNTHETIC_PATIENT")
    bad_path = make_dicom(data / "decode-failure.dcm", patient_id="SYNTHETIC_PATIENT")
    import pydicom
    good_dataset = pydicom.dcmread(good_path)
    bad_dataset = pydicom.dcmread(bad_path)
    bad_dataset.StudyInstanceUID = good_dataset.StudyInstanceUID
    bad_dataset.save_as(bad_path, enforce_file_format=True)
    original_reader = pipeline_module.read_dicom
    bad_hash = hashlib.sha256(bad_path.read_bytes()).hexdigest()

    def selective_reader(path, *args, **kwargs):
        if Path(path).name == "decode-failure.dcm":
            raise DicomReadError("synthetic decoder fault", "PIXEL_DECODE_FAILED")
        return original_reader(path, *args, **kwargs)

    monkeypatch.setattr(pipeline_module, "read_dicom", selective_reader)
    result = analyze_dataset_directory(
        data,
        authorized_synthetic_record("partial-failure", "Partial failure fixture"),
        b"partial-failure-key-" + b"x" * 12,
        tmp_path / "registry.json",
    )

    by_hash = {item.file_sha256: item for item in result.file_processing_results}
    assert by_hash[bad_hash].processing_status.value == "ABSTAINED"
    assert by_hash[bad_hash].reason_codes == ("PIXEL_DECODE_FAILED",)
    good_hash = hashlib.sha256(good_path.read_bytes()).hexdigest()
    assert by_hash[good_hash].processing_status.value == "PROCESSED_WITH_REVIEW"
    assert len(result.images) == 1
    assert result.intake_report["file_processing_status_counts"]["ABSTAINED"] == 1
    assert result.intake_report["file_processing_status_counts"]["PROCESSED_WITH_REVIEW"] == 1
    failure_dossier = next(
        dossier for dossier in result.study_dossiers
        if bad_hash in dossier["lineage"]["source_file_sha256s"]
    )
    assert len(failure_dossier["source_files"]) == 2
    serialized = json.dumps(result.to_dict())
    assert "SYNTHETIC_PATIENT" not in serialized
    assert "decode-failure.dcm" not in serialized
    assert str(data) not in serialized


def test_legacy_registry_record_defaults_to_review_without_inventing_rights():
    legacy = DatasetRecord.from_dict({
        "dataset_id": "legacy-dataset",
        "name": "Legacy record",
        "license_id": "UNKNOWN",
        "license_reference": None,
        "validation_status": "PENDING",
        "commercial_use": "UNKNOWN",
        "academic_use": "UNKNOWN",
    })
    assert legacy.admission_status.value == "REQUIRES_REVIEW"
    assert legacy.authorization_date is None
    assert legacy.consent_status is GovernanceEvidenceStatus.UNKNOWN
    assert legacy.ethics_status is GovernanceEvidenceStatus.UNKNOWN
    assert legacy.deidentification_status is DeidentificationStatus.UNKNOWN


def test_unknown_authorization_date_deserializes_but_does_not_admit():
    legacy = DatasetRecord.from_dict({
        "dataset_id": "unknown-date",
        "name": "Unknown authorization date",
        "license_id": "SYNTHETIC-LICENSE",
        "license_reference": "test://license",
        "validation_status": "VALIDATED",
        "academic_use": "ALLOWED",
        "rights_holder": "Known holder",
        "permitted_use_scope": "Academic",
        "redistribution_conditions": "No redistribution",
        "research_restrictions": "Research only",
        "consent_status": "NOT_APPLICABLE",
        "ethics_status": "NOT_APPLICABLE",
        "deidentification_status": "SYNTHETIC_NO_PATIENT_DATA",
        "authorization_date": "UNKNOWN",
        "authorization_evidence_reference": "test://authorization",
        "responsible_for_intake": "Test suite",
    })
    assert legacy.admission_status.value == "REQUIRES_REVIEW"



def test_intake_hmacs_source_patient_token_when_dicom_patient_id_is_removed(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = make_dicom(data / "000123_R_CC_B0_D2.dcm")
    import pydicom
    ds = pydicom.dcmread(path)
    del ds.PatientID
    ds.save_as(path, enforce_file_format=True)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    record = DatasetRecord(dataset_id="source-pseudonym", name="Anonymized source test")

    result = ingest_directory(
        data,
        record,
        b"k" * 32,
        patient_identity_overrides_by_sha256={digest: "000123"},
    )
    entry = result.manifest.entries[0]
    assert entry.status is IntakeStatus.VALID
    assert entry.patient_internal_id is not None
    assert "000123" not in entry.patient_internal_id
    serialized = json.dumps(result.manifest.to_dict())
    assert "000123" not in serialized


def test_intake_rejects_identity_override_for_unknown_file_hash(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(dataset_id="source-pseudonym", name="Anonymized source test")

    with pytest.raises(ValueError, match="unknown source file hash"):
        ingest_directory(
            data,
            record,
            b"k" * 32,
            patient_identity_overrides_by_sha256={"a" * 64: "000123"},
        )



def test_source_patient_override_keeps_hmac_stable_when_dicom_patientid_varies(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    present = make_dicom(data / "000123_R_CC_B0_D2.dcm", patient_id="000123")
    absent = make_dicom(data / "000123_R_MLO_B0_D2.dcm", patient_id="000123")
    import pydicom
    ds = pydicom.dcmread(absent)
    del ds.PatientID
    ds.save_as(absent, enforce_file_format=True)
    hashes = {
        hashlib.sha256(path.read_bytes()).hexdigest(): "000123"
        for path in (present, absent)
    }
    result = ingest_directory(
        data,
        DatasetRecord(dataset_id="source-pseudonym", name="Anonymized source test"),
        b"k" * 32,
        patient_identity_overrides_by_sha256=hashes,
    )
    pseudonyms = {
        entry.patient_internal_id for entry in result.manifest.entries
    }
    assert len(pseudonyms) == 1
    assert next(iter(pseudonyms)) is not None
    assert "000123" not in next(iter(pseudonyms))



def test_source_patient_hmac_is_scoped_to_dataset_id(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = make_dicom(data / "000123_R_CC_B0_D2.dcm", patient_id="000123")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    key = b"cross-dataset-scope-test-key-32bytes"

    first = ingest_directory(
        data,
        DatasetRecord(dataset_id="mammo-source-a", name="Source A"),
        key,
        patient_identity_overrides_by_sha256={digest: "000123"},
    )
    second = ingest_directory(
        data,
        DatasetRecord(dataset_id="mammo-source-b", name="Source B"),
        key,
        patient_identity_overrides_by_sha256={digest: "000123"},
    )
    first_id = first.manifest.entries[0].patient_internal_id
    second_id = second.manifest.entries[0].patient_internal_id
    assert first_id is not None and second_id is not None
    assert first_id != second_id



def test_cli_intake_optionally_emits_dataset_image_task_contracts_in_integrity_bundle(
    tmp_path, monkeypatch, capsys
):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = authorized_synthetic_record(
        "local-expert-mask-cohort",
        "Synthetic local expert-mask cohort fixture",
    )
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    evidence_path = tmp_path / "contract-evidence.json"
    evidence_path.write_text(json.dumps({
        "evidence": {
            "local_authorization_approved": True,
            "privacy_reviewed": True,
            "dual_reader_annotation_available": True,
            "patient_linkage_verified": True,
            "source_access_verified": True,
            "source_integrity_verified": True,
            "rights_and_license_reviewed": True,
        },
        "evidence_refs": [{
            "ref_id": "synthetic-fixture-evidence",
            "kind": "SYNTHETIC_SOFTWARE_TEST",
            "sha256": "a" * 64,
        }],
    }), encoding="utf-8")
    registry_path = tmp_path / "registry" / "datasets.json"
    output_dir = tmp_path / "output"
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", "k" * 48)
    monkeypatch.setattr(sys, "argv", [
        "oncoprecision", "intake",
        "--input-dir", str(data),
        "--dataset-record", str(record_path),
        "--registry", str(registry_path),
        "--output-dir", str(output_dir),
        "--emit-contracts",
        "--identity-key-version", "synthetic-key-v1",
        "--contract-evidence-json", str(evidence_path),
    ])

    exit_code = cli_main()
    stdout = capsys.readouterr().out

    assert exit_code == 0
    summary = json.loads(stdout)
    assert summary["contract_bundle_status"] == "PASS"
    assert summary["contract_bundle_manifest_sha256"]
    contracts_root = output_dir / "contracts"
    dataset_contract = json.loads((contracts_root / "dataset.json").read_text(encoding="utf-8"))
    bundle_manifest = json.loads((contracts_root / "bundle_manifest.json").read_text(encoding="utf-8"))
    validation_report = json.loads((contracts_root / "validation_report.json").read_text(encoding="utf-8"))
    assert dataset_contract["contract_type"] == "DATASET"
    assert dataset_contract["record_status"] == "ACCEPTED"
    assert dataset_contract["identity"]["key_version"] == "synthetic-key-v1"
    assert validation_report["status"] == "PASS"
    assert bundle_manifest["bundle_status"] == "PASS"
    assert bundle_manifest["manifest_sha256"] == summary["contract_bundle_manifest_sha256"]
    assert len(bundle_manifest["contracts"]) == 1 + len(list((contracts_root / "images").glob("*.json"))) + len(list((contracts_root / "tasks").glob("*.json")))
    image_contract_paths = sorted((contracts_root / "images").glob("*.json"))
    assert len(image_contract_paths) == 1
    image_contract = json.loads(image_contract_paths[0].read_text(encoding="utf-8"))
    assert image_contract["contract_type"] == "IMAGE"
    assert image_contract["dicom"]["modality"] == "MG"
    assert image_contract["representation"]["decoded_pixel_sha256"]
    assert "SENSITIVE_PATIENT_ID" not in json.dumps(image_contract)
    assert "Sensitive^Name" not in json.dumps(image_contract)

    task_contract_paths = sorted((contracts_root / "tasks").glob("*.json"))
    assert task_contract_paths
    assert all(json.loads(path.read_text(encoding="utf-8"))["contract_type"] == "TASK" for path in task_contract_paths)
    intake_report = json.loads((output_dir / "intake_report.json").read_text(encoding="utf-8"))
    research_output = json.loads((output_dir / "research_output.json").read_text(encoding="utf-8"))
    assert intake_report["contract_bundle"]["manifest_sha256"] == bundle_manifest["manifest_sha256"]
    assert research_output["contract_bundle"]["manifest_sha256"] == bundle_manifest["manifest_sha256"]
    assert all(path in intake_report["artifacts"] for path in [
        "contracts/validation_report.json",
        "contracts/dataset.json",
        "contracts/bundle_manifest.json",
    ])
    assert any(path.startswith("contracts/images/") for path in intake_report["artifacts"])
    assert any(path.startswith("contracts/tasks/") for path in intake_report["artifacts"])

    verification = verify_run(output_dir)
    assert verification["verification_status"] in {"VERIFIED", "VERIFIED_WITH_WARNINGS"}

    combined = json.dumps([summary, dataset_contract, bundle_manifest, validation_report, intake_report, research_output])
    assert "SENSITIVE_PATIENT_ID" not in combined
    assert "Sensitive^Name" not in combined
    assert str(data / "one.dcm") not in combined
    assert str(output_dir) not in combined

def test_single_file_intake_reuses_canonical_aime_and_source_override_identity(tmp_path):
    path = make_dicom(tmp_path / "remote-member.dcm", patient_id="000001")
    key = b"m" * 32
    dataset = authorized_synthetic_record(dataset_id="mammo-mx-17740027")
    dataset = replace(dataset, version="1.0.0")
    record = ingest_single_file(
        path,
        dataset,
        key,
        patient_identity_override="000001",
        expected_source_patient_id="000001",
    )
    assert record.status is IntakeStatus.VALID
    assert record.patient_internal_id == patient_internal_id_from_source_override(
        key,
        dataset.dataset_id,
        "000001",
    )
    assert record.file_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    serialized = json.dumps(record.to_dict())
    assert "000001" not in serialized
    assert str(path) not in serialized
    assert "Sensitive^Name" not in serialized


def test_single_file_intake_blocks_source_patient_id_mismatch(tmp_path):
    path = make_dicom(tmp_path / "remote-member.dcm", patient_id="DICOM-PATIENT-A")
    record = ingest_single_file(
        path,
        authorized_synthetic_record(dataset_id="mammo-mx-17740027"),
        b"m" * 32,
        patient_identity_override="SOURCE-PATIENT-B",
        expected_source_patient_id="SOURCE-PATIENT-B",
    )
    assert record.status is IntakeStatus.INCOMPLETE
    assert "SOURCE_PATIENT_ID_MISMATCH" in record.reason_codes
    serialized = json.dumps(record.to_dict())
    assert "DICOM-PATIENT-A" not in serialized
    assert "SOURCE-PATIENT-B" not in serialized


def test_single_file_intake_rejects_symlink_source(tmp_path):
    source = make_dicom(tmp_path / "source.dcm")
    symlink = tmp_path / "member.dcm"
    try:
        symlink.symlink_to(source)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable in this test environment")
    with pytest.raises(ValueError, match="symlink"):
        ingest_single_file(
            symlink,
            authorized_synthetic_record(dataset_id="mammo-mx-17740027"),
            b"m" * 32,
        )

