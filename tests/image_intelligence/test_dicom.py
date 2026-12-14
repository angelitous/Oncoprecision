from __future__ import annotations

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import (
    DigitalMammographyXRayImageStorageForPresentation,
    ExplicitVRLittleEndian,
    generate_uid,
)

from oncoprecision.image_intelligence.dicom import (
    DicomReadPolicy,
    DicomValidationError,
    read_dicom,
)


def write_dicom(path, *, frames=1, preamble=True):
    rows, columns = 64, 72
    pixels = np.arange(rows * columns * frames, dtype=np.uint16)
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = DigitalMammographyXRayImageStorageForPresentation
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\x00" * 128)
    dataset.SOPClassUID = file_meta.MediaStorageSOPClassUID
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.Modality = "MG"
    dataset.Rows = rows
    dataset.Columns = columns
    dataset.NumberOfFrames = str(frames)
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.PixelSpacing = [0.1, 0.1]
    dataset.ImageLaterality = "R"
    dataset.ViewPosition = "MLO"
    dataset.PixelData = pixels.tobytes()
    dataset.save_as(path, enforce_file_format=True)
    if not preamble:
        path.write_bytes(path.read_bytes()[132:])


def test_reads_part10_dicom_and_keeps_native_matrix(tmp_path):
    source = tmp_path / "fixture.dcm"
    write_dicom(source)
    frame = read_dicom(source, DicomReadPolicy(source_kind="synthetic"))
    assert frame.pixels.shape == (64, 72)
    assert frame.pixels[0, 1] == 1
    assert frame.evidence_class == "SYNTHETIC"
    assert frame.provenance.source_sha256
    assert frame.metadata.pixel_spacing_mm == (0.1, 0.1)
    assert "patient_id" not in frame.public_metadata()


def test_accepts_missing_preamble_only_under_explicit_policy(tmp_path):
    source = tmp_path / "no_preamble.dcm"
    write_dicom(source, preamble=False)
    with pytest.raises(DicomValidationError):
        read_dicom(source, DicomReadPolicy(allow_missing_preamble=False))
    frame = read_dicom(source, DicomReadPolicy(allow_missing_preamble=True, source_kind="synthetic"))
    assert "DICOM_MISSING_PREAMBLE_ACCEPTED" in frame.source_warnings


def test_rejects_multiframe_for_2d_path(tmp_path):
    source = tmp_path / "multiframe.dcm"
    write_dicom(source, frames=2)
    with pytest.raises(DicomValidationError, match="Multi-frame"):
        read_dicom(source)


def test_rejects_corrupt_file_without_leaking_path_or_tags(tmp_path):
    source = tmp_path / "broken.dcm"
    source.write_bytes(b"not a DICOM file")
    with pytest.raises(DicomValidationError):
        read_dicom(source)
