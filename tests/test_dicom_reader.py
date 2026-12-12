from pathlib import Path
import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from oncoprecision.dicom.reader import (
    AcquisitionSupport, DicomReadError, read_dicom,
)


DM_PRESENTATION = "1.2.840.10008.5.1.4.1.1.1.2"
DBT_STORAGE = "1.2.840.10008.5.1.4.1.1.13.1.3"
BREAST_PROJECTION_PRESENTATION = "1.2.840.10008.5.1.4.1.1.13.1.4"
SECONDARY_CAPTURE = "1.2.840.10008.5.1.4.1.1.7"


def make_dicom(path: Path, frames: int = 1, *, sop_class: str = DM_PRESENTATION,
               bits: int = 8, signed: bool = False, photometric: str = "MONOCHROME2",
               rescale: tuple[float, float] | None = None,
               voi: bool = False) -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = sop_class
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = sop_class
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Modality = "MG"
    ds.PatientID = "DO_NOT_RETURN_THIS"
    ds.Manufacturer = "SYNTHETIC"
    ds.ManufacturerModelName = "TEST"
    ds.ViewPosition = "CC"
    ds.Rows = 4
    ds.Columns = 4
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = photometric
    ds.BitsAllocated = bits
    ds.BitsStored = bits
    ds.HighBit = bits - 1
    ds.PixelRepresentation = int(signed)
    ds.PixelSpacing = [0.1, 0.1]
    ds.NumberOfFrames = frames
    if rescale is not None:
        ds.RescaleSlope = rescale[0]
        ds.RescaleIntercept = rescale[1]
    if voi:
        ds.WindowCenter = 8
        ds.WindowWidth = 16
    if signed:
        values = np.arange(-8, 8, dtype=np.int16).reshape(4, 4)
        ds.PixelData = values.tobytes()
    elif bits == 16:
        ds.PixelData = np.arange(16, dtype=np.uint16).tobytes()
    else:
        ds.PixelData = np.arange(16, dtype=np.uint8).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path


def test_reader_returns_decoded_pixels_and_non_identifying_metadata(tmp_path):
    path = make_dicom(tmp_path / "sample.dcm")
    result = read_dicom(path)
    assert result.pixels.shape == (4, 4)
    assert result.metadata.modality == "MG"
    assert result.metadata.pixel_spacing_mm == (0.1, 0.1)
    assert result.acquisition_support is AcquisitionSupport.MAMMOGRAPHY_2D
    assert result.metadata.sop_class_uid == DM_PRESENTATION
    assert not hasattr(result.metadata, "PatientID")
    assert "DO_NOT_RETURN_THIS" not in repr(result.metadata)
    assert result.pixels.flags.writeable is False


def test_reader_explicitly_rejects_multiframe(tmp_path):
    path = make_dicom(tmp_path / "multiframe.dcm", frames=2, sop_class=DBT_STORAGE)
    with pytest.raises(DicomReadError, match="DBT"):
        read_dicom(path)


def test_reader_rejects_non_mammography_sop_class_even_with_modality_mg(tmp_path):
    path = make_dicom(tmp_path / "secondary.dcm", sop_class=SECONDARY_CAPTURE)
    with pytest.raises(DicomReadError) as error:
        read_dicom(path)
    assert error.value.code == AcquisitionSupport.UNSUPPORTED_SOP_CLASS.value


def test_reader_decodes_16_bit_unsigned_and_signed_pixels(tmp_path):
    unsigned = read_dicom(make_dicom(tmp_path / "u16.dcm", bits=16))
    signed = read_dicom(make_dicom(tmp_path / "s16.dcm", bits=16, signed=True))
    assert unsigned.pixels.dtype == np.uint16
    assert signed.pixels.dtype == np.int16
    assert signed.pixels.min() == -8


def test_reader_preserves_monochrome1_values_without_inversion(tmp_path):
    image = read_dicom(make_dicom(tmp_path / "mono1.dcm", photometric="MONOCHROME1"))
    assert image.metadata.photometric_interpretation == "MONOCHROME1"
    assert np.array_equal(image.pixels, np.arange(16, dtype=np.uint8).reshape(4, 4))



def test_reader_classifies_breast_projection_iod_as_separate_image_set(tmp_path):
    path = make_dicom(
        tmp_path / "breast-projection.dcm",
        sop_class=BREAST_PROJECTION_PRESENTATION,
    )
    with pytest.raises(DicomReadError, match="separate image-set IOD") as error:
        read_dicom(path)
    assert error.value.code == AcquisitionSupport.BREAST_PROJECTION_SET_NOT_SUPPORTED.value
