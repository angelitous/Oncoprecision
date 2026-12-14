from __future__ import annotations

import csv
import hashlib
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

from oncoprecision.datasets.source_adapters.cbis_ddsm import import_cbis_ddsm
from oncoprecision.datasets.source_adapters.common import SourceAdapterError


ROLES = ("mass_train", "mass_test", "calc_train", "calc_test")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write_dicom(
    path: Path,
    *,
    patient_id: str,
    rows: int,
    columns: int,
    view: str = "CC",
    pixels: np.ndarray | None = None,
    image_position: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> None:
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
    dataset.Laterality = "R"
    dataset.ViewPosition = view
    dataset.PixelSpacing = [0.1, 0.1]
    dataset.ImagePositionPatient = list(image_position)
    dataset.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    array = (
        np.asarray(pixels, dtype=np.uint8)
        if pixels is not None
        else np.arange(rows * columns, dtype=np.uint8).reshape(rows, columns)
    )
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 8
    dataset.BitsStored = 8
    dataset.HighBit = 7
    dataset.PixelRepresentation = 0
    dataset.PixelData = array.tobytes()
    dataset.save_as(path, enforce_file_format=True)


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _fixture(tmp_path: Path):
    data_root = tmp_path / "cbis-data"
    csv_root = tmp_path / "source-metadata"
    crosswalk_path = tmp_path / "private-crosswalk.csv"
    description_csvs = {}
    crosswalk_rows = []
    hmac_by_role = {}
    for index, role in enumerate(ROLES):
        source_patient = f"P_{index + 1:05d}"
        hmac = _sha(f"approved-patient-{source_patient}")
        hmac_by_role[role] = hmac
        paths = {
            "image_file_path": f"{role}_{source_patient}/full.dcm",
            "cropped_image_file_path": f"{role}_{source_patient}/crop.dcm",
            "roi_mask_file_path": f"{role}_{source_patient}/roi-mask.dcm",
        }
        patient_ids = {
            "full": f"FULL-{source_patient}",
            "crop": f"CROP-{source_patient}",
            "mask": f"MASK-{source_patient}",
        }
        _write_dicom(data_root / paths["image_file_path"], patient_id=patient_ids["full"], rows=20, columns=16)
        _write_dicom(data_root / paths["cropped_image_file_path"], patient_id=patient_ids["crop"], rows=8, columns=10)
        roi_pixels = np.zeros((8, 10), dtype=np.uint8)
        roi_pixels[2:6, 3:8] = 1
        _write_dicom(
            data_root / paths["roi_mask_file_path"],
            patient_id=patient_ids["mask"],
            rows=8,
            columns=10,
            pixels=roi_pixels,
        )
        crosswalk_rows.extend([
            {
                "source_patient_id": source_patient,
                "dicom_patient_id": patient_ids[item],
                "patient_group_hmac_sha256": hmac,
            }
            for item in ("full", "crop", "mask")
        ])
        row = {
            "patient_id": source_patient,
            "left or right breast": "RIGHT",
            "image view": "CC",
            "abnormality id": "1",
            "abnormality type": "mass" if role.startswith("mass") else "calcification",
            "assessment": "4",
            "pathology": "MALIGNANT",
            **paths,
        }
        csv_path = csv_root / f"{role}.csv"
        _write_csv(csv_path, [row])
        description_csvs[role] = csv_path
    _write_csv(crosswalk_path, crosswalk_rows)
    return data_root, description_csvs, crosswalk_path, hmac_by_role


def test_cbis_import_reconciles_four_csvs_and_preserves_crop_coordinate_frame(tmp_path):
    data_root, csvs, crosswalk, expected_hmacs = _fixture(tmp_path)
    result = import_cbis_ddsm(
        data_root=data_root,
        description_csvs=csvs,
        patient_crosswalk_csv=crosswalk,
    )
    assert result["manifest_type"] == "CBIS_DDSM_SOURCE_IMPORT_INDEX"
    assert result["description_row_count"] == 4
    assert result["unique_full_mammogram_count"] == 4
    assert result["finding_record_count"] == 4
    assert result["canonical_spatial_manifest_generated"] is False
    assert result["canonical_mask_manifest_generated"] is False
    assert result["training_admission_status"].startswith("BLOCKED_")
    for finding in result["finding_records"]:
        assert finding["roi_mask"]["bbox_xyxy"] == [3.0, 2.0, 8.0, 6.0]
        assert finding["roi_mask"]["coordinate_frame"] == "ROI_MASK_DICOM_PIXEL_GRID"
        assert finding["roi_mask"]["bbox_is_full_mammogram_coordinate"] is False
        assert finding["canonical_detection_box_eligible"] is False
        assert finding["canonical_adjudicated_mask_eligible"] is False
    used = {item["patient_group_hmac_sha256"] for item in result["image_records"]}
    assert used == set(expected_hmacs.values())
    serialized = str(result)
    assert "FULL-P_" not in serialized
    assert "CROP-P_" not in serialized
    assert "MASK-P_" not in serialized
    assert "P_00001" not in serialized
    assert "source_relative_path_sha256" in serialized
    assert '"relative_path"' not in serialized


def test_cbis_rejects_incomplete_participant_crosswalk(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    with crosswalk.open("r", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rows = [row for row in rows if row["dicom_patient_id"] != "MASK-P_00001"]
    _write_csv(crosswalk, rows)
    with pytest.raises(SourceAdapterError, match="CBIS_PATIENT_CROSSWALK_DOES_NOT_COVER_REFERENCED_DICOM"):
        import_cbis_ddsm(
            data_root=data_root,
            description_csvs=csvs,
            patient_crosswalk_csv=crosswalk,
        )


def test_cbis_rejects_patient_group_conflict_between_full_crop_and_mask(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    with crosswalk.open("r", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rows[1]["patient_group_hmac_sha256"] = _sha("wrong-participant")
    _write_csv(crosswalk, rows)
    with pytest.raises(SourceAdapterError, match="CBIS_FULL_CROP_MASK_PATIENT_LINKAGE_CONFLICT"):
        import_cbis_ddsm(
            data_root=data_root,
            description_csvs=csvs,
            patient_crosswalk_csv=crosswalk,
        )


def test_cbis_rejects_source_path_traversal(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    row_path = csvs["mass_train"]
    with row_path.open("r", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["image file path"] = "../outside.dcm"
    _write_csv(row_path, rows)
    with pytest.raises(SourceAdapterError, match="SOURCE_PATH_TRAVERSAL_REJECTED"):
        import_cbis_ddsm(
            data_root=data_root,
            description_csvs=csvs,
            patient_crosswalk_csv=crosswalk,
        )


def test_cbis_requires_exact_four_csv_roles(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    with pytest.raises(SourceAdapterError, match="CBIS_REQUIRES_EXACT_FOUR_DESCRIPTION_CSV_ROLES"):
        import_cbis_ddsm(
            data_root=data_root,
            description_csvs={"mass_train": csvs["mass_train"]},
            patient_crosswalk_csv=crosswalk,
        )


def test_cbis_does_not_project_crop_bbox_even_when_crop_and_mask_grids_match(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    result = import_cbis_ddsm(
        data_root=data_root,
        description_csvs=csvs,
        patient_crosswalk_csv=crosswalk,
    )
    for finding in result["finding_records"]:
        assert finding["roi_mask"]["coordinate_frame"] == "ROI_MASK_DICOM_PIXEL_GRID"
        assert finding["annotation_semantics"] == "SOURCE_ROI_MASK_ON_CROP_GRID_ONLY"



def test_cbis_detects_reversed_crop_and_roi_mask_columns_using_binary_pixel_evidence(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    for _role, path in csvs.items():
        with path.open("r", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            row["cropped image file path"], row["ROI mask file path"] = (
                row["ROI mask file path"],
                row["cropped image file path"],
            )
        _write_csv(path, rows)

    result = import_cbis_ddsm(
        data_root=data_root,
        description_csvs=csvs,
        patient_crosswalk_csv=crosswalk,
    )
    assert all(
        item["source_role_reconciliation"]
        == "CROP_AND_MASK_COLUMNS_SWAPPED_BY_BINARY_PIXEL_EVIDENCE"
        for item in result["finding_records"]
    )
    assert all(
        item["roi_mask"]["coordinate_frame"] == "ROI_MASK_DICOM_PIXEL_GRID"
        for item in result["finding_records"]
    )


def test_cbis_rejects_ambiguous_nonbinary_roi_mask_and_crop_roles(tmp_path):
    data_root, csvs, crosswalk, _ = _fixture(tmp_path)
    for _role, csv_path in csvs.items():
        with csv_path.open("r", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        row = rows[0]
        crop_path = data_root / row["cropped image file path"]
        _write_dicom(
            crop_path,
            patient_id="CROP-" + row["patient_id"],
            rows=8,
            columns=10,
            pixels=np.tile(np.array([0, 1], dtype=np.uint8), (8, 5)),
        )
    with pytest.raises(SourceAdapterError, match="CBIS_CROP_MASK_ROLE_AMBIGUOUS"):
        import_cbis_ddsm(
            data_root=data_root,
            description_csvs=csvs,
            patient_crosswalk_csv=crosswalk,
        )
