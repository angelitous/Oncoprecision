import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.tag import Tag
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from scripts.derive_mammo_mx_deidentified import (
    DerivationError,
    derive_dataset,
    build_patient_linkage_candidate_summary,
    hmac_uid,
    map_uid_value,
    main,
)


def _make_source_file(path: Path, index: int, study_uid: str, sop_uid: str) -> bytes:
    sop_class = "1.2.840.10008.5.1.4.1.1.1.2"
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = sop_class
    file_meta.MediaStorageSOPInstanceUID = sop_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()

    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.SOPClassUID = sop_class
    ds.SOPInstanceUID = sop_uid
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = generate_uid()
    ds.Modality = "MG"
    ds.Manufacturer = "HOLOGIC"
    ds.ManufacturerModelName = "MODEL-SECRET"
    ds.PatientName = "PATIENT-NAME-SECRET"
    ds.PatientID = "PATIENT-ID-SECRET"
    ds.PatientBirthDate = "19800101"
    ds.PatientSex = "F"
    ds.PatientAge = "046Y"
    ds.AccessionNumber = "ACCESSION-SECRET"
    ds.ReferringPhysicianName = "PHYSICIAN-SECRET"
    ds.InstitutionName = "INSTITUTION-SECRET"
    ds.StationName = "STATION-SECRET"
    ds.DeviceSerialNumber = "SERIAL-SECRET"
    ds.StudyID = "STUDY-ID-SECRET"
    ds.StudyDate = "20210101"
    ds.AcquisitionDate = "20210101"
    ds.AcquisitionTime = "101112"
    ds.BurnedInAnnotation = "NO"
    ds.RecognizableVisualFeatures = "NO"
    ds.Rows = 1
    ds.Columns = 2
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.ImageLaterality = "L" if index % 2 == 0 else "R"
    ds.ViewPosition = "CC" if index % 2 == 0 else "MLO"
    ds.PixelData = bytes([index % 255, (index + 1) % 255])

    acquisition_context = Dataset()
    concept_name = Dataset()
    concept_name.CodeValue = "R-10242"
    concept_name.CodingSchemeDesignator = "SRT"
    concept_name.CodeMeaning = "Breast"
    acquisition_context.ConceptNameCodeSequence = Sequence([concept_name])
    acquisition_context.NumericValue = "12.5"
    ds.AcquisitionContextSequence = Sequence([acquisition_context])

    ds.add_new(Tag(0x0008, 0x0014), "UI", "ToBeFilled")
    coding_scheme_uid = generate_uid()
    ds.add_new(Tag(0x0008, 0x010C), "UI", coding_scheme_uid)
    ds.add_new(Tag(0x0008, 0x010D), "UI", generate_uid())
    ds.add_new(Tag(0x0019, 0x0010), "LO", "HOLOGIC")
    ds.add_new(Tag(0x0019, 0x1006), "LO", "PRIVATE-VALUE-SECRET")

    nested = Dataset()
    nested.PatientID = "NESTED-PATIENT-SECRET"
    nested.PatientName = "NESTED-NAME-SECRET"
    nested.IssuerOfPatientID = "NESTED-ISSUER-SECRET"
    ds.add_new(Tag(0x0008, 0x1120), "SQ", Sequence([nested]))

    ds.save_as(str(path), enforce_file_format=True)
    return hashlib.sha256(path.read_bytes()).digest()


def _make_pilot(tmp_path: Path):
    source_root = tmp_path / "source-dicom"
    source_root.mkdir()
    metadata_path = tmp_path / "Metadata.csv"
    key_path = tmp_path / "hmac.key"
    key_path.write_bytes(b"K" * 32)
    # Test fixture uses a known public coding-scheme UID value in all instances.
    coding_scheme_uid = generate_uid()

    # Six two-image studies plus two four-image studies = 20 images.
    group_sizes = [2, 2, 2, 2, 2, 2, 4, 4]
    image_ids = []
    index = 0

    for group_size in group_sizes:
        study_uid = generate_uid()
        for _ in range(group_size):
            image_id = f"raw-image-token-{index:04d}"
            image_ids.append(image_id)
            path = source_root / image_id  # source files intentionally extensionless
            _make_source_file(path, index, study_uid, generate_uid())
            source_ds = pydicom.dcmread(str(path))
            source_ds[Tag(0x0008, 0x010C)].value = coding_scheme_uid
            source_ds.save_as(str(path), enforce_file_format=True)
            index += 1

    with metadata_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "ImageID", "Laterality", "View", "BIRADS",
                "Breast Density", "Patient Age", "Rows", "Columns",
            ],
        )
        writer.writeheader()
        for i, image_id in enumerate(image_ids):
            writer.writerow({
                "ImageID": image_id,
                "Laterality": "L" if i % 2 == 0 else "R",
                "View": "CC" if i % 2 == 0 else "MLO",
                "BIRADS": "B0",
                "Breast Density": "D" if i == 0 else "D0" if i == 1 else "D2",
                "Patient Age": "46",
                "Rows": "1",
                "Columns": "2",
            })

    return source_root, metadata_path, key_path


def test_uid_mapping_is_deterministic_and_preserves_references():
    key = b"A" * 32
    value = "1.2.840.10008.1.2.3.4"
    assert hmac_uid(key, value) == hmac_uid(key, value)
    assert hmac_uid(key, value) != value
    assert pydicom.uid.UID(hmac_uid(key, value)).is_valid


def test_uid_mapper_rejects_invalid_required_uid():
    with __import__("pytest").raises(DerivationError, match="INVALID_NON_OPTIONAL_UID"):
        map_uid_value("ToBeFilled", b"B" * 32, {})


def test_derivation_scrubs_metadata_and_preserves_pixel_payload(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    original_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_root.iterdir()
    }
    source_pixel_hashes = {
        hashlib.sha256(bytes(pydicom.dcmread(str(path)).PixelData)).hexdigest()
        for path in source_root.iterdir()
    }
    expected_coding_uid = str(
        pydicom.dcmread(str(next(iter(source_root.iterdir()))))[Tag(0x0008, 0x010C)].value
    )
    output_root = tmp_path / "derived"
    
    report = derive_dataset(source_root, metadata_path, output_root, key_path)

    assert report["technical_derivation"] == "PASS"
    assert report["source_files"] == 20
    assert report["derived_files"] == 20
    assert report["pixel_payloads_byte_identical"] == 20
    assert report["pixel_decoding"] is False
    assert report["pixel_payload_bytes_read"] is True
    assert report["patient_identity_removed_flag"] == "NO"
    assert report["patient_linkage"] == "UNRESOLVED_NOT_INFERRED"
    assert report["patient_level_splits"] == "BLOCKED"
    linkage = report["patient_linkage_forensics"]
    assert linkage["root_patient_id_files"] == 20
    assert linkage["nested_patient_id_files"] == 20
    # Referenced Patient Sequence can describe a different patient and is
    # not an eligible subject-linkage key for the mammography being studied.
    assert linkage["distinct_nested_hmac_candidates_total"] == 0
    assert linkage["candidates_repeated_across_multiple_studies_total"] == 0
    assert linkage["maximum_studies_per_nested_candidate"] == 0
    assert linkage["candidate_values_exported"] is False
    assert linkage["raw_patient_ids_exported"] is False
    assert linkage["sequence_paths"][0]["sequence_context"] == "REFERENCED_PATIENT_SEQUENCE"
    assert linkage["sequence_paths"][0]["used_for_subject_linkage"] is False
    assert linkage["sequence_paths"][0]["files_with_nested_patient_id"] == 20
    assert report["required_type2_root_attributes_present"] is True
    assert report["source_file_hashes_verified_unchanged"] is True
    assert report["training_eligible"] is False
    assert report["dicom_iod_conformance_claim"] is False
    assert report["ps3_15_conformance_claim"] is False
    assert report["instance_creator_uid_elements_removed"] == 20
    assert report["invalid_instance_creator_uid_values_removed"] == 20
    assert report["private_elements_removed"] >= 40
    assert report["unique_study_groups"] == 8
    assert report["manufacturer_values_generalized"] == 20

    # Originals remain byte-identical.
    assert original_hashes == {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_root.iterdir()
    }

    derived_files = sorted((output_root / "dicom").glob("*.dcm"))
    assert len(derived_files) == 20

    study_counts = Counter()
    for path in derived_files:
        ds = pydicom.dcmread(str(path), force=False)
        study_counts[str(ds.StudyInstanceUID)] += 1

        assert ds.PatientName == ""
        assert ds.PatientID == ""
        assert ds.PatientBirthDate == ""
        assert ds.PatientSex == ""
        assert ds.AccessionNumber == ""
        assert ds.StudyID == ""
        assert not hasattr(ds, "PatientAge")
        assert not hasattr(ds, "PatientBirthName")
        assert not hasattr(ds, "InstitutionName")
        assert not hasattr(ds, "DeviceSerialNumber")
        assert ds.StudyDate == ""
        assert ds.StudyTime == ""
        assert ds.PatientName == ""
        assert ds.Manufacturer == "HOLOGIC"
        assert all(hasattr(ds, name) for name in (
            "StudyDate", "StudyTime", "AccessionNumber", "ReferringPhysicianName",
            "PatientName", "PatientID", "PatientBirthDate", "PatientSex",
            "StudyID", "SeriesNumber", "InstanceNumber", "Manufacturer",
        ))
        assert not hasattr(ds, "BurnedInAnnotation")
        assert not hasattr(ds, "RecognizableVisualFeatures")
        assert not hasattr(ds, "AcquisitionDate")
        assert not hasattr(ds, "AcquisitionTime")
        assert not hasattr(ds, "ManufacturerModelName")
        assert ds.Manufacturer == "HOLOGIC"
        assert ds.PatientIdentityRemoved == "NO"
        assert ds.DeidentificationMethod == "OncoPrecision metadata scrub v1; pixel review pending"
        assert {
            int(element.tag)
            for element in ds
            if element.tag.group == 0x0012
        } == {0x00120062, 0x00120063}
        assert ds.LongitudinalTemporalInformationModified == "REMOVED"
        assert ds[Tag(0x0008, 0x010C)].value == expected_coding_uid
        assert Tag(0x0008, 0x010D) not in ds

        all_datasets = [ds]
        for element in ds.iterall():
            if element.VR == "SQ":
                all_datasets.extend(list(element.value or ()))
        for current in all_datasets:
            assert not any(element.tag.is_private for element in current)
            assert all(
                int(element.tag) in {
                    0x00100010, 0x00100020, 0x00100030, 0x00100040
                } and not str(element.value or "").strip()
                for element in current
                if element.tag.group == 0x0010
            )
            assert all(
                not str(element.value or "").strip()
                for element in current
                if element.keyword in {"PatientID", "PatientName"}
            )

        assert pydicom.uid.UID(str(ds.SOPInstanceUID)).is_valid
        assert pydicom.uid.UID(str(ds.StudyInstanceUID)).is_valid
        assert ds.file_meta.MediaStorageSOPInstanceUID == ds.SOPInstanceUID
        assert ds.file_meta.MediaStorageSOPClassUID == ds.SOPClassUID
        assert ds.file_meta.ImplementationVersionName == "OP_DEID_V1"
        assert len(ds.AcquisitionContextSequence) == 1
        context_item = ds.AcquisitionContextSequence[0]
        assert context_item.NumericValue == "12.5"
        concept = context_item.ConceptNameCodeSequence[0]
        assert concept.CodeValue == "R-10242"
        assert concept.CodingSchemeDesignator == "SRT"
        assert concept.CodeMeaning == "Breast"
        assert hashlib.sha256(bytes(ds.PixelData)).hexdigest() in source_pixel_hashes

    derived_pixel_hashes = {
        hashlib.sha256(bytes(pydicom.dcmread(str(path)).PixelData)).hexdigest()
        for path in derived_files
    }
    assert derived_pixel_hashes == source_pixel_hashes

    assert sorted(study_counts.values()) == [2, 2, 2, 2, 2, 2, 4, 4]

    # Derived metadata contains only pseudonymous IDs and permitted research labels.
    with (output_root / "Metadata.deidentified.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        assert len(rows) == 20
        assert "Patient Age" not in reader.fieldnames
        assert set(reader.fieldnames) == {
            "ImageID", "StudyGroupID", "Laterality", "View",
            "BIRADS", "Breast Density", "Rows", "Columns",
        }
        assert rows[0]["Breast Density"] == "UNKNOWN"
        assert rows[1]["Breast Density"] == "UNKNOWN"
        assert all(row["ImageID"].startswith("img_") for row in rows)
        assert all(row["StudyGroupID"].startswith("study_") for row in rows)

    local_manifest = json.loads(
        (output_root / "derivation_manifest.local.json").read_text(encoding="utf-8")
    )
    assert len(local_manifest["derived_instances"]) == 20
    assert len(local_manifest["source_metadata_sha256"]) == 64
    assert len(local_manifest["derived_metadata_sha256"]) == 64
    for item in local_manifest["derived_instances"]:
        assert len(item["source_file_sha256"]) == 64
        assert len(item["derived_file_sha256"]) == 64
        assert len(item["pixel_payload_sha256"]) == 64

    report_text = json.dumps(report)
    for secret in (
        "raw-image-token",
        "PATIENT-NAME-SECRET",
        "PATIENT-ID-SECRET",
        "NESTED-PATIENT-SECRET",
        "ACCESSION-SECRET",
        "INSTITUTION-SECRET",
        "PRIVATE-VALUE-SECRET",
        "STUDY-ID-SECRET",
    ):
        assert secret not in report_text

    metadata_text = (output_root / "Metadata.deidentified.csv").read_text(
        encoding="utf-8"
    )
    assert "raw-image-token" not in metadata_text
    assert "Patient Age" not in metadata_text


def test_output_directory_overwrite_is_refused(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    output_root = tmp_path / "derived"
    output_root.mkdir()
    with __import__("pytest").raises(DerivationError, match="OUTPUT_DIRECTORY_ALREADY_EXISTS"):
        derive_dataset(source_root, metadata_path, output_root, key_path)

def _make_other_patient_id_input(
    image_id: str,
    study_uid: str,
    patient_id: str,
    issuer: str | None,
    universal_entity_id: str | None = None,
    patient_id_type: str | None = "TEXT",
):
    root = Dataset()
    root.StudyInstanceUID = study_uid

    item = Dataset()
    item.PatientID = patient_id
    if issuer:
        item.IssuerOfPatientID = issuer
    if patient_id_type:
        item.TypeOfPatientID = patient_id_type

    if universal_entity_id:
        qualifier = Dataset()
        qualifier.UniversalEntityID = universal_entity_id
        qualifier.UniversalEntityIDType = "URI"
        item.IssuerOfPatientIDQualifiersSequence = Sequence([qualifier])

    root.add_new(Tag(0x0010, 0x1002), "SQ", Sequence([item]))
    return (Path(f"{image_id}.dcm"), image_id, root, "a" * 64)


def test_other_patient_ids_sequence_same_issuer_scoped_id_is_cross_study_candidate():
    inputs = [
        _make_other_patient_id_input(
            "img-one", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-A"
        ),
        _make_other_patient_id_input(
            "img-two", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-A"
        ),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)
    path = report["sequence_paths"][0]

    assert path["sequence_context"] == "OTHER_PATIENT_IDS_SEQUENCE"
    assert path["used_for_subject_linkage"] is True
    assert path["subject_linkage_semantics"] == "ALTERNATE_IDENTIFIER_FOR_CURRENT_PATIENT"
    assert report["other_patient_id_items_with_valid_issuer_scope"] == 2
    assert report["distinct_nested_hmac_candidates_total"] == 1
    assert report["candidates_repeated_across_multiple_studies_total"] == 1
    assert report["maximum_studies_per_nested_candidate"] == 2
    assert report["cross_study_candidate_status"] == (
        "EXACT_ISSUER_SCOPED_CROSS_STUDY_CANDIDATES_REQUIRE_SOURCE_VALIDATION"
    )
    assert report["patient_linkage_status"] == "UNRESOLVED_NOT_INFERRED"
    assert report["patient_level_splits"] == "BLOCKED"


def test_other_patient_ids_same_value_different_issuers_do_not_link():
    inputs = [
        _make_other_patient_id_input(
            "img-one", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-A"
        ),
        _make_other_patient_id_input(
            "img-two", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-B"
        ),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)

    assert report["distinct_nested_hmac_candidates_total"] == 2
    assert report["candidates_repeated_across_multiple_studies_total"] == 0
    assert report["maximum_studies_per_nested_candidate"] == 1


def test_other_patient_ids_universal_issuer_qualifier_prevents_false_linkage():
    inputs = [
        _make_other_patient_id_input(
            "img-one",
            generate_uid(),
            "ALT-PATIENT-01",
            "HOSPITAL-A",
            universal_entity_id="urn:issuer:one",
        ),
        _make_other_patient_id_input(
            "img-two",
            generate_uid(),
            "ALT-PATIENT-01",
            "HOSPITAL-A",
            universal_entity_id="urn:issuer:two",
        ),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)

    assert report["other_patient_id_items_with_issuer_qualifiers"] == 2
    assert report["other_patient_id_items_with_universal_entity_id"] == 2
    assert report["distinct_nested_hmac_candidates_total"] == 2
    assert report["candidates_repeated_across_multiple_studies_total"] == 0


def test_other_patient_ids_universal_issuer_can_scope_id_without_direct_issuer():
    inputs = [
        _make_other_patient_id_input(
            "img-one",
            generate_uid(),
            "ALT-PATIENT-01",
            None,
            universal_entity_id="urn:issuer:one",
        ),
        _make_other_patient_id_input(
            "img-two",
            generate_uid(),
            "ALT-PATIENT-01",
            None,
            universal_entity_id="urn:issuer:one",
        ),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)

    assert report["other_patient_id_items_with_direct_issuer"] == 0
    assert report["other_patient_id_items_with_valid_issuer_scope"] == 2
    assert report["distinct_nested_hmac_candidates_total"] == 1
    assert report["candidates_repeated_across_multiple_studies_total"] == 1


def test_other_patient_ids_missing_issuer_never_creates_cross_study_linkage():
    inputs = [
        _make_other_patient_id_input(
            "img-one", generate_uid(), "SAME-UNISSUED-ID", None
        ),
        _make_other_patient_id_input(
            "img-two", generate_uid(), "SAME-UNISSUED-ID", None
        ),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)

    assert report["other_patient_id_items_missing_issuer_scope"] == 2
    assert report["distinct_nested_hmac_candidates_total"] == 2
    assert report["candidates_repeated_across_multiple_studies_total"] == 0
    assert report["maximum_studies_per_nested_candidate"] == 1
    assert report["candidate_values_exported"] is False



def test_primary_patient_id_can_match_other_patient_id_with_same_issuer_scope():
    primary = Dataset()
    primary.StudyInstanceUID = generate_uid()
    primary.PatientID = "SHARED-IDENTIFIER"
    primary.IssuerOfPatientID = "HOSPITAL-A"
    primary.TypeOfPatientID = "TEXT"

    alternate = _make_other_patient_id_input(
        "img-two",
        generate_uid(),
        "SHARED-IDENTIFIER",
        "HOSPITAL-A",
    )

    inputs = [
        (Path("primary.dcm"), "img-one", primary, "a" * 64),
        alternate,
    ]
    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)

    assert report["distinct_patient_id_hmac_candidates_total"] == 1
    assert report["candidates_repeated_across_multiple_studies_total"] == 1
    assert report["distinct_nested_hmac_candidates_total"] == 1


def test_missing_study_uid_never_counts_as_cross_study_evidence():
    first = _make_other_patient_id_input(
        "img-one", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-A"
    )
    second = _make_other_patient_id_input(
        "img-two", generate_uid(), "ALT-PATIENT-01", "HOSPITAL-A"
    )
    del first[2].StudyInstanceUID
    del second[2].StudyInstanceUID

    report = build_patient_linkage_candidate_summary(
        [first, second],
        b"K" * 32,
    )

    assert report["files_missing_study_instance_uid"] == 2
    assert report["distinct_nested_hmac_candidates_total"] == 1
    assert report["candidates_repeated_across_multiple_studies_total"] == 0
    assert report["maximum_studies_per_nested_candidate"] == 0

def test_referenced_patient_sequence_is_not_used_for_current_subject_linkage():
    def make_dataset():
        root = Dataset()
        root.StudyInstanceUID = generate_uid()
        referenced = Dataset()
        referenced.PatientID = "REFERENCE-PATIENT-ID"
        referenced.IssuerOfPatientID = "REFERENCE-HOSPITAL"
        root.add_new(Tag(0x0008, 0x1120), "SQ", Sequence([referenced]))
        return root

    inputs = [
        (Path("synthetic-1.dcm"), "img-one", make_dataset(), "a" * 64),
        (Path("synthetic-2.dcm"), "img-two", make_dataset(), "b" * 64),
    ]

    report = build_patient_linkage_candidate_summary(inputs, b"K" * 32)
    path = report["sequence_paths"][0]

    assert path["sequence_context"] == "REFERENCED_PATIENT_SEQUENCE"
    assert path["used_for_subject_linkage"] is False
    assert path["distinct_hmac_candidates"] == 0
    assert report["distinct_nested_hmac_candidates_total"] == 0
    assert report["candidates_repeated_across_multiple_studies_total"] == 0



def test_derivation_rejects_extra_unacquired_b0_metadata_row(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    with metadata_path.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "ImageID", "Laterality", "View", "BIRADS",
                "Breast Density", "Patient Age", "Rows", "Columns",
            ],
        )
        writer.writerow({
            "ImageID": "extra-unacquired-b0",
            "Laterality": "L",
            "View": "CC",
            "BIRADS": "B0",
            "Breast Density": "D2",
            "Patient Age": "46",
            "Rows": "1",
            "Columns": "2",
        })

    output_root = tmp_path / "must-not-exist"
    with __import__("pytest").raises(
        DerivationError,
        match="B0_SOURCE_METADATA_FILESET_MISMATCH",
    ):
        derive_dataset(source_root, metadata_path, output_root, key_path)
    assert not output_root.exists()

def test_derivation_rejects_invalid_preserved_terminology_uid(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    first_source = next(iter(source_root.iterdir()))
    source_ds = pydicom.dcmread(str(first_source))
    source_ds[Tag(0x0008, 0x010C)].value = "ToBeFilled"
    source_ds.save_as(str(first_source), enforce_file_format=True)

    output_root = tmp_path / "invalid-terminology-uid-output"
    with __import__("pytest").raises(
        DerivationError,
        match="INVALID_UID_IN_DERIVATIVE",
    ):
        derive_dataset(source_root, metadata_path, output_root, key_path)

    assert not output_root.exists()
    assert output_root.with_name(output_root.name + ".staging").exists()

def test_derivation_rejects_unrecognized_private_coding_scheme(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    first_source = next(iter(source_root.iterdir()))
    source_ds = pydicom.dcmread(str(first_source))
    concept = source_ds.AcquisitionContextSequence[0].ConceptNameCodeSequence[0]
    concept.CodingSchemeDesignator = "99VENDOR"
    source_ds.save_as(str(first_source), enforce_file_format=True)

    output_root = tmp_path / "private-coding-scheme-output"
    with __import__("pytest").raises(
        DerivationError,
        match="UNRECOGNIZED_CODING_SCHEME_REQUIRES_REVIEW",
    ):
        derive_dataset(source_root, metadata_path, output_root, key_path)

    assert not output_root.exists()
    assert not output_root.with_name(output_root.name + ".staging").exists()

def test_derivation_rejects_legacy_99sdm_without_explicit_context_mapping(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    for source_path in source_root.iterdir():
        source_ds = pydicom.dcmread(str(source_path))
        concept = source_ds.AcquisitionContextSequence[0].ConceptNameCodeSequence[0]
        concept.CodingSchemeDesignator = "99SDM"
        source_ds.save_as(str(source_path), enforce_file_format=True)

    output_root = tmp_path / "unmapped-legacy-99sdm-output"
    with __import__("pytest").raises(
        DerivationError,
        match="UNRECOGNIZED_CODING_SCHEME_REQUIRES_REVIEW",
    ):
        derive_dataset(source_root, metadata_path, output_root, key_path)

    assert not output_root.exists()
    assert not output_root.with_name(output_root.name + ".staging").exists()


def test_derivation_removes_unretained_workflow_and_physician_code_sequences(tmp_path):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    for source_path in source_root.iterdir():
        source_ds = pydicom.dcmread(str(source_path))

        procedure_code = Dataset()
        procedure_code.CodeValue = "LOCAL-PROCEDURE"
        procedure_code.CodingSchemeDesignator = "AGFA"
        procedure_code.CodeMeaning = "LOCAL-PROCEDURE-MEANING"
        source_ds.ProcedureCodeSequence = Sequence([procedure_code])

        request_attributes = Dataset()
        requested_code = Dataset()
        requested_code.CodeValue = "LOCAL-REQUEST"
        requested_code.CodingSchemeDesignator = "AGFA"
        requested_code.CodeMeaning = "LOCAL-REQUEST-MEANING"
        request_attributes.RequestedProcedureCodeSequence = Sequence([requested_code])

        scheduled_code = Dataset()
        scheduled_code.CodeValue = "LOCAL-SCHEDULE"
        scheduled_code.CodingSchemeDesignator = "AGFA"
        scheduled_code.CodeMeaning = "LOCAL-SCHEDULE-MEANING"
        request_attributes.ScheduledProtocolCodeSequence = Sequence([scheduled_code])
        source_ds.RequestAttributesSequence = Sequence([request_attributes])

        referring_physician = Dataset()
        physician_code = Dataset()
        physician_code.CodeValue = "PHYSICIAN-ID"
        physician_code.CodingSchemeDesignator = "SYSTEM"
        physician_code.CodeMeaning = "PHYSICIAN-IDENTIFIER-MEANING"
        referring_physician.PersonIdentificationCodeSequence = Sequence([physician_code])
        source_ds.ReferringPhysicianIdentificationSequence = Sequence([referring_physician])

        source_ds.save_as(str(source_path), enforce_file_format=True)

    output_root = tmp_path / "workflow-coded-contexts-removed"
    report = derive_dataset(source_root, metadata_path, output_root, key_path)

    assert report["technical_derivation"] == "PASS"
    assert report["derived_files"] == 20
    for derived_path in sorted((output_root / "dicom").glob("*.dcm")):
        derived_ds = pydicom.dcmread(str(derived_path), force=False)
        assert not hasattr(derived_ds, "ProcedureCodeSequence")
        assert not hasattr(derived_ds, "RequestAttributesSequence")
        assert not hasattr(derived_ds, "ReferringPhysicianIdentificationSequence")
        assert derived_ds.AcquisitionContextSequence[0].ConceptNameCodeSequence[0].CodingSchemeDesignator == "SRT"
        for element in derived_ds.iterall():
            if element.keyword == "CodingSchemeDesignator":
                assert str(element.value).upper() not in {"AGFA", "SYSTEM"}
            if element.keyword in {"CodeValue", "CodeMeaning"}:
                assert str(element.value) not in {
                    "LOCAL-PROCEDURE", "LOCAL-PROCEDURE-MEANING",
                    "LOCAL-REQUEST", "LOCAL-REQUEST-MEANING",
                    "LOCAL-SCHEDULE", "LOCAL-SCHEDULE-MEANING",
                    "PHYSICIAN-ID", "PHYSICIAN-IDENTIFIER-MEANING",
                }



def test_cli_reports_invalid_instance_creator_uid_values_removed(
    tmp_path, monkeypatch, capsys
):
    source_root, metadata_path, key_path = _make_pilot(tmp_path)
    output_root = tmp_path / "cli-derived"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "derive_mammo_mx_deidentified.py",
            "--source-root", str(source_root),
            "--metadata-csv", str(metadata_path),
            "--output-root", str(output_root),
            "--key-file", str(key_path),
        ],
    )

    assert main() == 0

    stdout = capsys.readouterr().out
    assert "MAMMO_MX_DERIVATION=PASS" in stdout
    assert "SOURCE_FILES=20" in stdout
    assert "DERIVED_FILES=20" in stdout
    assert "PIXEL_PAYLOADS_BYTE_IDENTICAL=20" in stdout
    assert "INVALID_INSTANCE_CREATOR_UID_VALUES_REMOVED=20" in stdout
    assert f"REPORT={output_root / 'derivation_report.aggregate.json'}" in stdout
