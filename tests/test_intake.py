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
    DatasetRecord, DatasetValidationState, UsagePermission,
)
from oncoprecision.cli import main as cli_main
from oncoprecision.intake.engine import IntakeStatus, ingest_directory
from oncoprecision.intake.artifacts import persist_pixel_representations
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
    record = DatasetRecord(
        dataset_id="synthetic", name="Synthetic test",
        license_id="SYNTHETIC-TEST-LICENSE",
        license_reference="test://synthetic-license-record",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
    )
    result = analyze_dataset_directory(data, record, b"x" * 32, tmp_path / "registry.json")
    value = result.to_dict()
    serialized = json.dumps(value)
    assert len(result.images) == 1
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
    base = DatasetRecord(
        dataset_id="gate-test", name="Gate test",
        license_id="SYNTHETIC-LICENSE",
        license_reference="test://license",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
    )
    assert base.academic_research_use_gate == "PASS"
    assert replace(base, license_reference=None).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.UNKNOWN).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.REQUIRES_PERMISSION).academic_research_use_gate == "REVIEW_REQUIRED"
    assert replace(base, academic_use=UsagePermission.PROHIBITED).academic_research_use_gate == "BLOCKED"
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
    record = DatasetRecord(
        dataset_id="prohibited-rights", name="Prohibited rights",
        license_id="SYNTHETIC-LICENSE",
        license_reference="test://license",
        validation_status=DatasetValidationState.VALIDATED,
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
    record = DatasetRecord(
        dataset_id="cli-synthetic", name="CLI synthetic dataset",
        license_id="SYNTHETIC-TEST-LICENSE",
        license_reference="test://synthetic-license-record",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
    )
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
        "research_output.json",
    } <= {path.name for path in output_dir.iterdir()}
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    manifest = json.loads((output_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    governance = json.loads((output_dir / "governance_report.json").read_text(encoding="utf-8"))
    validation = json.loads((output_dir / "dataset_validation.json").read_text(encoding="utf-8"))
    artifact_manifest = json.loads(
        (output_dir / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    output = json.loads((output_dir / "research_output.json").read_text(encoding="utf-8"))
    assert registry["datasets"][0]["dataset_id"] == "cli-synthetic"
    assert manifest["manifest_sha256"] == validation["manifest_sha256"]
    assert validation["license_gate"] == "PASS"
    assert governance["deidentification_verified"] is False
    assert len(output["images"]) == 1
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
        registry, manifest, governance, validation, artifact_manifest, output, stdout
    ])
    assert "SENSITIVE_PATIENT_ID" not in combined
    assert "Sensitive^Name" not in combined
    assert str(data / "one.dcm") not in combined
    assert str(output_dir) not in combined
    assert "output_directory" not in stdout
    assert set(json.loads(stdout)["artifacts"]) == {
        "dataset_manifest.json",
        "governance_report.json",
        "dataset_validation.json",
        "pixel_representation_manifest.json",
        "research_output.json",
    }


def test_pixel_artifact_writer_rejects_array_hash_mismatch_without_partial_output(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    make_dicom(data / "one.dcm")
    record = DatasetRecord(
        dataset_id="artifact-integrity", name="Artifact integrity test",
        license_id="SYNTHETIC-LICENSE",
        license_reference="test://license",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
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
    assert artifact_manifest["image_count"] == 0
    assert artifact_manifest["representation_count"] == 0
    assert artifact_manifest["unique_artifact_count"] == 0
    assert validation["license_gate"] == "REVIEW_REQUIRED"
    assert output["qc"]["status"] == "ABSTAIN"
