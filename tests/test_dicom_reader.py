from pathlib import Path
import pydicom
import numpy as np
import pytest
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import (
    DeflatedExplicitVRLittleEndian,
    ExplicitVRLittleEndian,
    ImplicitVRLittleEndian,
    generate_uid,
)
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
               voi: bool = False,
               transfer_syntax=ExplicitVRLittleEndian) -> Path:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = sop_class
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = transfer_syntax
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


def test_reader_decodes_deflated_explicit_vr_little_endian(tmp_path):
    image = read_dicom(make_dicom(
        tmp_path / "deflated-explicit-vr-little-endian.dcm",
        bits=16,
        transfer_syntax=DeflatedExplicitVRLittleEndian,
    ))

    assert image.metadata.transfer_syntax_uid == str(DeflatedExplicitVRLittleEndian)
    assert image.pixels.dtype == np.uint16
    assert np.array_equal(image.pixels, np.arange(16, dtype=np.uint16).reshape(4, 4))


def test_reader_decodes_default_implicit_vr_little_endian(tmp_path):
    image = read_dicom(make_dicom(
        tmp_path / "implicit-vr-little-endian.dcm",
        bits=16,
        transfer_syntax=ImplicitVRLittleEndian,
    ))

    assert image.metadata.transfer_syntax_uid == str(ImplicitVRLittleEndian)
    assert image.pixels.dtype == np.uint16
    assert np.array_equal(image.pixels, np.arange(16, dtype=np.uint16).reshape(4, 4))


def test_reader_rejects_media_storage_sop_instance_uid_mismatch(tmp_path):
    path = make_dicom(tmp_path / "sop-instance-mismatch.dcm")
    corrupt_media_storage_sop_instance_uid(path)
    ds = pydicom.dcmread(path)
    assert ds.file_meta.MediaStorageSOPInstanceUID != ds.SOPInstanceUID

    with pytest.raises(DicomReadError) as error:
        read_dicom(path)

    assert error.value.code == "DICOM_UID_MISMATCH"


def test_reader_rejects_non_positive_number_of_frames(tmp_path):
    path = make_dicom(tmp_path / "zero-frames.dcm", frames=0)

    with pytest.raises(DicomReadError) as error:
        read_dicom(path)

    assert error.value.code == "FRAME_COUNT_INVALID"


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


def test_reader_extracts_scanner_and_acquisition_metadata(tmp_path):
    path = make_dicom(tmp_path / "acquisition.dcm")
    ds = pydicom.dcmread(path)
    ds.PositionerType = "MAMMOGRAPHIC"
    ds.DistanceSourceToDetector = 650
    ds.DistanceSourceToPatient = 550
    ds.PositionerPrimaryAngle = -45
    ds.PositionerPrimaryAngleDirection = "CC"
    ds.PositionerSecondaryAngle = 0
    ds.BodyPartThickness = 48
    ds.CompressionForce = 110
    ds.CompressionPressure = 12
    ds.CompressionContactArea = 9200
    ds.KVP = 28
    ds.XRayTubeCurrent = 80
    ds.ExposureTime = 100
    ds.Exposure = 8
    ds.ExposureControlMode = "AUTOMATIC"
    ds.ExposureStatus = "NORMAL"
    ds.FocalSpots = [0.3]
    ds.AnodeTargetMaterial = "TUNGSTEN"
    ds.FilterType = "FLAT"
    ds.FilterMaterial = ["RHODIUM", "SILVER"]
    ds.DetectorType = "SCINTILLATOR"
    ds.DetectorConfiguration = "AREA"
    ds.DetectorManufacturerName = "SYNTHETIC DETECTOR"
    ds.DetectorManufacturerModelName = "D-01"
    ds.DetectorConditionsNominalFlag = "YES"
    ds.DetectorTemperature = 32
    ds.DetectorBinning = [1, 1]
    ds.ExposureIndex = 210
    ds.TargetExposureIndex = 200
    ds.DeviationIndex = 0.2
    view = Dataset()
    view.CodeValue = "R-10242"
    view.CodingSchemeDesignator = "SRT"
    view.CodeMeaning = "cranio-caudal"
    ds.ViewCodeSequence = Sequence([view])
    modifier = Dataset()
    modifier.CodeValue = "R-102C2"
    modifier.CodingSchemeDesignator = "SRT"
    modifier.CodeMeaning = "implant displaced"
    ds.ViewModifierCodeSequence = Sequence([modifier])
    ds.PartialView = "NO"
    ds.BreastImplantPresent = "NO"
    ds.save_as(path, enforce_file_format=True)

    result = read_dicom(path)
    metadata = result.metadata
    assert metadata.positioner_type == "MAMMOGRAPHIC"
    assert metadata.distance_source_to_detector_mm == 650
    assert metadata.body_part_thickness_mm == 48
    assert metadata.compression_force_n == 110
    assert metadata.compression_pressure_kpa == 12
    assert metadata.kvp == 28
    assert metadata.exposure_mas == 8
    assert metadata.filter_materials == ("RHODIUM", "SILVER")
    assert metadata.detector_manufacturer_model_name == "D-01"
    assert metadata.view_code_value == "R-10242"
    assert metadata.view_code_meaning == "cranio-caudal"
    assert metadata.view_modifier_codes[0][2] == "implant displaced"
    assert metadata.detector_binning == (1, 1)
    assert not hasattr(metadata, "DetectorID")
