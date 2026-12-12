import json
from pathlib import Path
import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.engine import IntakeStatus, ingest_directory
from oncoprecision.pipeline import analyze_dataset_directory


DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"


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
    record = DatasetRecord(dataset_id="synthetic", name="Synthetic test")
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
