from __future__ import annotations

import csv
import hashlib
import plistlib
from pathlib import Path

import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

from oncoprecision.datasets.source_adapters.common import SourceAdapterError
from oncoprecision.datasets.source_adapters.inbreast import (
    import_inbreast,
    parse_inbreast_osirix_xml,
)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write_dicom(path: Path, *, patient_id: str, rows: int = 12, columns: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sop_uid = generate_uid()
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    file_meta.MediaStorageSOPInstanceUID = sop_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.SOPClassUID = SecondaryCaptureImageStorage
    dataset.SOPInstanceUID = sop_uid
    dataset.StudyInstanceUID = generate_uid()
    dataset.SeriesInstanceUID = generate_uid()
    dataset.Modality = "MG"
    dataset.PatientID = patient_id
    dataset.Rows = rows
    dataset.Columns = columns
    dataset.ImageLaterality = "R"
    dataset.ViewPosition = "CC"
    dataset.PixelSpacing = [0.07, 0.07]
    dataset.save_as(path, enforce_file_format=True)


def _write_xml(
    path: Path,
    *,
    points=None,
    name="Mass",
    declared_count=1,
    declared_point_count=None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rois = []
    if points is not None:
        rois.append({
            "Name": name,
            "Area": 100.0,
            # Known INbreast trap: this field is not used as geometry.
            "Center": "0.0000 0.0000 0.000",
            "NumberOfPoints": (
                len(points) if declared_point_count is None else declared_point_count
            ),
            "Point_px": points,
        })
    payload = {"Images": [{"NumberOfROIs": declared_count, "ROIs": rois}]}
    path.write_bytes(plistlib.dumps(payload, fmt=plistlib.FMT_XML))


def _write_crosswalk(path: Path, patient_ids: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["dicom_patient_id", "patient_group_hmac_sha256"],
        )
        writer.writeheader()
        for patient_id in patient_ids:
            writer.writerow({
                "dicom_patient_id": patient_id,
                "patient_group_hmac_sha256": _sha("participant-" + patient_id),
            })


def test_inbreast_preserves_osirix_polygon_and_does_not_use_center(tmp_path):
    dicom_dir = tmp_path / "AllDICOMs"
    xml_dir = tmp_path / "AllXML"
    stem = "case-001"
    # Actual distributions may append a DICOM acquisition token to the XML case stem.
    _write_dicom(dicom_dir / f"{stem}_acquisition-token.dcm", patient_id="anonymous-patient-1")
    _write_xml(
        xml_dir / f"{stem}.xml",
        points=["(2.0, 3.0, 0.0)", "(9.0, 3.0, 0.0)", "(8.0, 8.0, 0.0)"],
    )
    crosswalk = tmp_path / "private-crosswalk.csv"
    _write_crosswalk(crosswalk, ["anonymous-patient-1"])

    result = import_inbreast(
        dicom_dir=dicom_dir,
        xml_dir=xml_dir,
        patient_crosswalk_csv=crosswalk,
    )
    image = result["image_records"][0]
    contour = image["contours"][0]
    assert contour["finding_class"] == "MASS"
    assert contour["points_xy_unmodified"] == [[2.0, 3.0], [9.0, 3.0], [8.0, 8.0]]
    assert contour["source_coordinate_frame"] == "OSIRIX_XML_PIXEL_COORDINATES_UNVERIFIED"
    assert contour["canonical_spatial_box_eligible"] is False
    assert contour["canonical_adjudicated_mask_eligible"] is False
    assert result["coordinate_semantics_verified"] is False
    assert result["training_admission_status"].startswith("BLOCKED_")
    assert image["negative_label_created"] is False
    assert "0.0000 0.0000 0.000" not in str(contour)
    assert "case-001" not in str(result)
    assert "dicom_relative_path" not in str(result)
    assert "source_relative_path_sha256" in str(result)


def test_inbreast_keeps_dicom_without_xml_as_unknown_not_negative(tmp_path):
    dicom_dir = tmp_path / "AllDICOMs"
    xml_dir = tmp_path / "AllXML"
    xml_dir.mkdir(parents=True)
    _write_dicom(dicom_dir / "no-annotation.dcm", patient_id="anonymous-patient-2")
    crosswalk = tmp_path / "private-crosswalk.csv"
    _write_crosswalk(crosswalk, ["anonymous-patient-2"])

    result = import_inbreast(
        dicom_dir=dicom_dir,
        xml_dir=xml_dir,
        patient_crosswalk_csv=crosswalk,
    )
    image = result["image_records"][0]
    assert image["annotation_state"] == "UNKNOWN"
    assert image["contours"] == []
    assert image["negative_label_created"] is False
    assert result["images_without_source_contours_retained_as_unknown"] == 1


def test_inbreast_rejects_xml_without_unique_dicom_mapping(tmp_path):
    dicom_dir = tmp_path / "AllDICOMs"
    xml_dir = tmp_path / "AllXML"
    _write_dicom(dicom_dir / "dicom-case.dcm", patient_id="patient-3")
    _write_xml(xml_dir / "different-case.xml", points=[
        "(2, 2, 0)", "(6, 2, 0)", "(6, 6, 0)"
    ])
    crosswalk = tmp_path / "private-crosswalk.csv"
    _write_crosswalk(crosswalk, ["patient-3"])
    with pytest.raises(SourceAdapterError, match="INBREAST_XML_TO_DICOM_MAPPING_MISSING_OR_AMBIGUOUS"):
        import_inbreast(
            dicom_dir=dicom_dir,
            xml_dir=xml_dir,
            patient_crosswalk_csv=crosswalk,
        )


def test_inbreast_requires_crosswalk_patient_identity(tmp_path):
    dicom_dir = tmp_path / "AllDICOMs"
    xml_dir = tmp_path / "AllXML"
    xml_dir.mkdir(parents=True)
    _write_dicom(dicom_dir / "case.dcm", patient_id="missing-from-crosswalk")
    crosswalk = tmp_path / "private-crosswalk.csv"
    _write_crosswalk(crosswalk, ["another-patient"])
    with pytest.raises(SourceAdapterError, match="INBREAST_PATIENT_CROSSWALK_DOES_NOT_COVER_DICOM"):
        import_inbreast(
            dicom_dir=dicom_dir,
            xml_dir=xml_dir,
            patient_crosswalk_csv=crosswalk,
        )


def test_inbreast_rejects_xml_polygon_outside_declared_dicom_grid(tmp_path):
    xml_path = tmp_path / "bad.xml"
    _write_xml(
        xml_path,
        points=["(2, 3, 0)", "(99, 3, 0)", "(8, 8, 0)"],
    )
    with pytest.raises(SourceAdapterError, match="INBREAST_POLYGON_OUTSIDE_DICOM_PIXEL_BOUNDS"):
        parse_inbreast_osirix_xml(xml_path, image_width=16, image_height=12)


def test_inbreast_rejects_declared_roi_count_mismatch(tmp_path):
    xml_path = tmp_path / "bad-count.xml"
    _write_xml(
        xml_path,
        points=["(2, 3, 0)", "(9, 3, 0)", "(8, 8, 0)"],
        declared_count=2,
    )
    with pytest.raises(SourceAdapterError, match="INBREAST_DECLARED_AND_PARSED_ROI_COUNTS_DIFFER"):
        parse_inbreast_osirix_xml(xml_path, image_width=16, image_height=12)


def test_inbreast_retains_anatomy_contours_as_anatomy_not_lesions(tmp_path):
    xml_path = tmp_path / "pectoral.xml"
    _write_xml(
        xml_path,
        name="Pectoral Muscle",
        points=["(2, 1, 0)", "(10, 1, 0)", "(11, 9, 0)"],
    )
    result = parse_inbreast_osirix_xml(xml_path, image_width=16, image_height=12)
    assert result["rois"][0]["target_family"] == "ANATOMY"
    assert result["rois"][0]["finding_class"] == "PECTORAL_MUSCLE"



def test_inbreast_rejects_ambiguous_xml_base_stem_mapping(tmp_path):
    dicom_dir = tmp_path / "AllDICOMs"
    xml_dir = tmp_path / "AllXML"
    _write_dicom(dicom_dir / "case_1.dcm", patient_id="patient-4")
    _write_dicom(dicom_dir / "case_2.dcm", patient_id="patient-4")
    _write_xml(
        xml_dir / "case.xml",
        points=["(2, 2, 0)", "(6, 2, 0)", "(6, 6, 0)"],
    )
    crosswalk = tmp_path / "private-crosswalk.csv"
    _write_crosswalk(crosswalk, ["patient-4"])
    with pytest.raises(
        SourceAdapterError,
        match="INBREAST_XML_TO_DICOM_MAPPING_MISSING_OR_AMBIGUOUS",
    ):
        import_inbreast(
            dicom_dir=dicom_dir,
            xml_dir=xml_dir,
            patient_crosswalk_csv=crosswalk,
        )


def test_inbreast_rejects_declared_point_count_mismatch(tmp_path):
    xml_path = tmp_path / "bad-point-count.xml"
    _write_xml(
        xml_path,
        points=["(2, 3, 0)", "(9, 3, 0)", "(8, 8, 0)"],
        declared_point_count=4,
    )
    with pytest.raises(
        SourceAdapterError,
        match="INBREAST_DECLARED_AND_PARSED_POINT_COUNTS_DIFFER",
    ):
        parse_inbreast_osirix_xml(xml_path, image_width=16, image_height=12)



def test_inbreast_rejects_point_on_exclusive_image_boundary(tmp_path):
    xml_path = tmp_path / "boundary.xml"
    _write_xml(
        xml_path,
        points=["(2, 3, 0)", "(16, 3, 0)", "(8, 8, 0)"],
    )
    with pytest.raises(
        SourceAdapterError,
        match="INBREAST_POLYGON_OUTSIDE_DICOM_PIXEL_BOUNDS",
    ):
        parse_inbreast_osirix_xml(xml_path, image_width=16, image_height=12)
