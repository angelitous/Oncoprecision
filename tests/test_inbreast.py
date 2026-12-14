from __future__ import annotations

import json
from pathlib import Path
import plistlib
import subprocess
import sys

import pytest

from oncoprecision.datasets.inbreast import (
    INbreastAuditError,
    audit_inbreast_xml_metadata,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


def _record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="inbreast",
        name="INbreast synthetic metadata fixture",
        source="Synthetic OsiriX plist fixtures; no patient images",
        version="UNPINNED_SOURCE_RELEASE",
        license_id="UNKNOWN",
        license_reference=None,
        modality="Native 2D FFDM",
        validation_status=DatasetValidationState.PENDING,
        academic_use=UsagePermission.UNKNOWN,
        rights_holder="UNKNOWN",
        permitted_use_scope="UNKNOWN",
        redistribution_conditions="UNKNOWN",
        research_restrictions="UNKNOWN",
        consent_status=GovernanceEvidenceStatus.UNKNOWN,
        ethics_status=GovernanceEvidenceStatus.UNKNOWN,
        deidentification_status=DeidentificationStatus.UNKNOWN,
        responsible_for_intake="automated tests",
    )


def _roi(
    *,
    name: str = "Mass",
    points: list[str] | None = None,
    roi_id: int = 1,
) -> dict[str, object]:
    points = points or [
        "(10.0, 20.0)",
        "(20.0, 20.0)",
        "(20.0, 30.0)",
        "(10.0, 30.0)",
    ]
    return {
        "Area": 100.0,
        "Center": [0.0, 0.0, 0.0],
        "Name": name,
        "ROIID": roi_id,
        "NumberOfPoints": len(points),
        "Point_px": points,
    }


def _write_xml(
    path: Path,
    *,
    rois: list[dict[str, object]] | None = None,
    declared_roi_count: int | None = None,
    sop_uid: str = "1.2.840.10008.1.2.3.4.5",
) -> None:
    rois = rois if rois is not None else [
        _roi(name="Mass", roi_id=1),
        _roi(name="Pectoral Muscle", roi_id=2),
    ]
    document = {
        "Images": [{
            "NumberOfROIs": len(rois) if declared_roi_count is None else declared_roi_count,
            "ROIs": rois,
            "SOPInstanceUID": sop_uid,
            "Center": [0.0, 0.0, 0.0],
        }]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(document, fmt=plistlib.FMT_XML))


def _fixture(tmp_path: Path, *, xml_count: int = 2):
    data_root = tmp_path / "source"
    xml_dir = data_root / "Annotations"
    xml_dir.mkdir(parents=True)
    for index in range(xml_count):
        _write_xml(
            xml_dir / f"image-{index}.xml",
            sop_uid=f"1.2.840.10008.1.2.3.{index + 10}",
        )
    record_path = tmp_path / "inbreast.dataset-record.json"
    record_path.write_text(
        json.dumps(_record().to_dict()),
        encoding="utf-8",
    )
    output_dir = tmp_path / "audit-output"
    # Error-path tests start with an empty XML directory so they can add
    # exactly one malformed source file. Do not invoke the successful audit
    # path while constructing that fixture.
    report = None
    if xml_count > 0:
        report = audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record_path,
            output_dir=output_dir,
        )
    return data_root, xml_dir, record_path, output_dir, report


def test_inbreast_xml_metadata_audit_counts_roi_types_and_remains_nontrainable(tmp_path):
    _, _, _, output, report = _fixture(tmp_path)
    assert report["status"] == "OSIRIX_XML_METADATA_AUDIT_COMPLETE"
    assert report["adapter_status"] == "IMPLEMENTED_METADATA_AUDIT_ONLY"
    assert report["training_eligible"] is False
    assert report["aime_admission_status"] == "REQUIRES_REVIEW"
    assert report["academic_research_use_gate"] == "REVIEW_REQUIRED"
    assert report["xml_file_count"] == 2
    assert report["image_record_count"] == 2
    assert report["roi_count"] == 4
    assert report["roi_counts_by_type"] == {
        "MASS": 2,
        "PECTORAL_MUSCLE": 2,
    }
    assert report["coordinate_semantics_status"] == "NOT_VERIFIED"
    assert report["mask_rasterization_status"] == "NOT_PERFORMED"
    assert report["dicom_bytes_opened"] is False
    assert report["mask_bytes_written"] is False
    assert report["raw_patient_or_dicom_identifiers_persisted"] is False
    saved = json.loads((output / "inbreast_xml_metadata_audit.json").read_text())
    assert saved["audit_sha256"] == report["audit_sha256"]
    assert "1.2.840.10008.1.2.3.4.5" not in json.dumps(saved)
    assert all("xml_filename" not in item for item in saved["files"])


def test_inbreast_audit_reconciles_declared_roi_count_with_array_length(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    _write_xml(
        xml_dir / "mismatch.xml",
        rois=[_roi()],
        declared_roi_count=2,
    )
    with pytest.raises(INbreastAuditError, match="OSIRIX_ROI_COUNT_MISMATCH"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record,
            output_dir=tmp_path / "bad-count-output",
        )


def test_inbreast_audit_reconciles_number_of_points_with_point_array(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    roi = _roi()
    roi["NumberOfPoints"] = 3
    _write_xml(
        xml_dir / "point-count.xml",
        rois=[roi],
    )
    with pytest.raises(INbreastAuditError, match="OSIRIX_ROI_POINT_COUNT_MISMATCH"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record,
            output_dir=tmp_path / "bad-points-output",
        )


def test_inbreast_audit_rejects_malformed_or_nonfinite_contour_coordinates(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    _write_xml(
        xml_dir / "malformed-point.xml",
        rois=[_roi(points=["(1,2)", "(3,4)", "(NaN,6)"])],
    )
    with pytest.raises(INbreastAuditError, match="XML_ROI_POINT_FORMAT_INVALID|XML_ROI_POINT_NONFINITE"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record,
            output_dir=tmp_path / "bad-coordinate-output",
        )


def test_inbreast_audit_rejects_unknown_roi_finding_type(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    _write_xml(
        xml_dir / "unknown-type.xml",
        rois=[_roi(name="Unknown Annotation")],
    )
    with pytest.raises(INbreastAuditError, match="XML_ROI_FINDING_TYPE_UNKNOWN"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record,
            output_dir=tmp_path / "bad-type-output",
        )


def test_inbreast_audit_rejects_entity_declarations_and_invalid_plists(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    (xml_dir / "entity.xml").write_text(
        '<!DOCTYPE plist [<!ENTITY x "secret">]><plist version="1.0"><dict/></plist>',
        encoding="utf-8",
    )
    with pytest.raises(INbreastAuditError, match="XML_ENTITY_DECLARATION_REJECTED"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=xml_dir,
            dataset_record_path=record,
            output_dir=tmp_path / "bad-entity-output",
        )


def test_inbreast_audit_flags_duplicate_sop_uids_without_persisting_raw_uid(tmp_path):
    data_root, xml_dir, record, _, _ = _fixture(tmp_path, xml_count=0)
    uid = "1.2.840.10008.1.2.3.duplicate"
    _write_xml(xml_dir / "one.xml", rois=[_roi()], sop_uid=uid)
    _write_xml(xml_dir / "two.xml", rois=[_roi()], sop_uid=uid)
    report = audit_inbreast_xml_metadata(
        data_root=data_root,
        xml_directory=xml_dir,
        dataset_record_path=record,
        output_dir=tmp_path / "duplicate-sop-output",
    )
    assert report["duplicate_sop_instance_uid_hash_count"] == 1
    assert uid not in json.dumps(report)


def test_inbreast_audit_cli_executes_end_to_end_on_synthetic_plist_files(tmp_path):
    data_root, xml_dir, record_path, _, _ = _fixture(tmp_path)
    output = tmp_path / "cli-audit-output"
    script = Path(__file__).resolve().parents[1] / "scripts" / "inbreast.py"
    help_result = subprocess.run(
        [sys.executable, str(script), "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert help_result.returncode == 0
    assert "--xml-directory" in help_result.stdout
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--data-root", str(data_root),
            "--xml-directory", str(xml_dir),
            "--dataset-record", str(record_path),
            "--output-dir", str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "OSIRIX_XML_METADATA_AUDIT_COMPLETE"
    assert payload["training_eligible"] is False
    assert payload["coordinate_semantics_status"] == "NOT_VERIFIED"
    assert (output / "inbreast_xml_metadata_audit.json").is_file()


def test_inbreast_audit_rejects_xml_directory_outside_data_root(tmp_path):
    data_root = tmp_path / "source"
    data_root.mkdir()
    outside = tmp_path / "outside-xml"
    outside.mkdir()
    _write_xml(outside / "image.xml")
    record_path = tmp_path / "record.json"
    record_path.write_text(json.dumps(_record().to_dict()), encoding="utf-8")
    with pytest.raises(INbreastAuditError, match="XML_DIRECTORY_MUST_BE_INSIDE_DATA_ROOT"):
        audit_inbreast_xml_metadata(
            data_root=data_root,
            xml_directory=outside,
            dataset_record_path=record_path,
            output_dir=tmp_path / "audit-output",
        )
