from pathlib import Path
import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid
from oncoprecision.dicom.reader import DicomReadError, read_dicom


def make_dicom(path: Path, frames: int = 1) -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Modality = "MG"
    ds.PatientID = "DO_NOT_RETURN_THIS"
    ds.Manufacturer = "SYNTHETIC"
    ds.ManufacturerModelName = "TEST"
    ds.ViewPosition = "CC"
    ds.Rows = 4
    ds.Columns = 4
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelSpacing = [0.1, 0.1]
    ds.NumberOfFrames = frames
    ds.PixelData = np.arange(16, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path


def test_reader_returns_pixels_and_non_identifying_metadata(tmp_path):
    path = make_dicom(tmp_path / "sample.dcm")
    result = read_dicom(path)
    assert result.pixels.shape == (4, 4)
    assert result.metadata.modality == "MG"
    assert result.metadata.pixel_spacing_mm == (0.1, 0.1)
    assert not hasattr(result.metadata, "PatientID")
    assert "DO_NOT_RETURN_THIS" not in repr(result.metadata)


def test_reader_explicitly_rejects_multiframe(tmp_path):
    path = make_dicom(tmp_path / "multiframe.dcm", frames=2)
    with pytest.raises(DicomReadError, match="Multiframe"):
        read_dicom(path)
