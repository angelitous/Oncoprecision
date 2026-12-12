import numpy as np
from oncoprecision.dicom.reader import read_dicom
from oncoprecision.dicom.representations import (
    derive_modality_representation, derive_voi_representation, stored_representation,
)
from tests.test_dicom_reader import make_dicom


def test_modality_transform_is_derived_and_does_not_mutate_source(tmp_path):
    dicom = read_dicom(make_dicom(tmp_path / "rescale.dcm", rescale=(2.0, -3.0)))
    original = dicom.pixels.copy()
    stored = stored_representation(dicom)
    modality = derive_modality_representation(dicom)
    assert np.array_equal(dicom.pixels, original)
    assert modality.pixels[0, 1] == 2.0 * original[0, 1] - 3.0
    assert modality.input_representation_id == stored.representation_id
    assert modality.pixel_sha256 != stored.pixel_sha256


def test_voi_transform_is_explicit_and_non_destructive(tmp_path):
    dicom = read_dicom(make_dicom(tmp_path / "voi.dcm", rescale=(1.0, 0.0), voi=True))
    modality = derive_modality_representation(dicom)
    output = derive_voi_representation(dicom, modality)
    assert np.array_equal(dicom.pixels, np.arange(16, dtype=np.uint8).reshape(4, 4))
    assert output.name == "voi_display_values"
    assert output.potentially_lossy is True



def test_voi_transform_requires_declared_window_or_lut(tmp_path):
    import pytest

    dicom = read_dicom(make_dicom(tmp_path / "no-voi.dcm"))
    modality = derive_modality_representation(dicom)
    with pytest.raises(ValueError, match="No VOI LUT"):
        derive_voi_representation(dicom, modality)
