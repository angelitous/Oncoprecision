from __future__ import annotations

import json
from pathlib import Path

from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from scripts.audit_mammo_mx_coded_contexts import audit_coded_contexts


def _write_dicom(path: Path, designator: str | None) -> None:
    sop_class = "1.2.840.10008.5.1.4.1.1.1.2"
    sop_instance = generate_uid()
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = sop_class
    file_meta.MediaStorageSOPInstanceUID = sop_instance
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian

    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = sop_class
    ds.SOPInstanceUID = sop_instance
    ds.PatientName = "PRIVATE-PATIENT-NAME"
    ds.PatientID = "PRIVATE-PATIENT-ID"

    code = Dataset()
    code.CodeValue = "PRIVATE-CODE-VALUE"
    code.CodeMeaning = "PRIVATE-CODE-MEANING"
    if designator is not None:
        code.CodingSchemeDesignator = designator

    context = Dataset()
    context.ConceptNameCodeSequence = Sequence([code])
    ds.AcquisitionContextSequence = Sequence([context])
    ds.PixelData = b"\x01\x02"
    ds.save_as(str(path), enforce_file_format=True)


def test_audit_reports_unknown_designator_and_sequence_without_values(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _write_dicom(source / "one", "99VENDOR")
    _write_dicom(source / "two", None)

    report = audit_coded_contexts(source)
    serialized = json.dumps(report)

    assert report["files_discovered"] == 2
    assert report["files_parsed"] == 2
    assert report["parse_failures"] == 0
    assert report["coded_context_items"] == 2
    assert report["source_pixel_data_read"] is False
    assert report["raw_code_values_exported"] is False
    assert report["raw_code_meanings_exported"] is False
    assert report["raw_uid_values_exported"] is False
    assert report["patient_identifiers_exported"] is False
    assert "99VENDOR" in serialized
    assert "MISSING" in serialized
    assert "0040,0555/0040,A043" in serialized
    for forbidden in (
        "PRIVATE-CODE-VALUE",
        "PRIVATE-CODE-MEANING",
        "PRIVATE-PATIENT-NAME",
        "PRIVATE-PATIENT-ID",
    ):
        assert forbidden not in serialized


def test_audit_classifies_standard_retired_scheme_separately(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _write_dicom(source / "one", "99SDM")

    report = audit_coded_contexts(source)

    assert report["coded_contexts"] == [
        {
            "coding_scheme_designator": "99SDM",
            "classification": "ALLOWLISTED_STANDARD",
            "sequence_path": "0040,0555/0040,A043",
            "items": 1,
            "files": 1,
        }
    ]


def test_audit_does_not_export_unsafe_designator_tokens(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _write_dicom(source / "one", "VENDOR SECRET")

    report = audit_coded_contexts(source)

    assert report["coded_contexts"][0]["coding_scheme_designator"] == "UNSAFE_FORMAT"
    assert "VENDOR SECRET" not in json.dumps(report)
