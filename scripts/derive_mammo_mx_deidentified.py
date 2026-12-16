from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import pydicom
from pydicom.dataset import Dataset
from pydicom.multival import MultiValue
from pydicom.uid import UID

DATASET_SCOPE = b"mammo-mx-17740027|"
SUPPORTED_MAMMOGRAPHY_SOPS = {
    "1.2.840.10008.5.1.4.1.1.1.2",
    "1.2.840.10008.5.1.4.1.1.1.2.1",
}

# SOP class and transfer syntax UIDs describe encoding/IOD semantics, not instances.
PRESERVE_UID_TAGS = {
    0x00020002,  # MediaStorageSOPClassUID
    0x00020010,  # TransferSyntaxUID
    0x00080016,  # SOPClassUID
    0x0008001A,  # RelatedGeneralSOPClassUID
    0x0008010C,  # CodingSchemeUID
    0x00080117,  # ContextUID
    0x00080118,  # MappingResourceUID
    0x00081150,  # ReferencedSOPClassUID
}
INSTANCE_CREATOR_UID = 0x00080014
SOP_INSTANCE_UID = 0x00080018
STUDY_INSTANCE_UID = 0x0020000D

# Type 2 attributes are retained with zero-length values; other identified
# fields are removed. This is a dataset-scoped research minimization policy,
# not a claim of full PS3.15 conformance.
TYPE2_EMPTY_TAGS = {
    0x00080020,  # StudyDate
    0x00080030,  # StudyTime
    0x00080050,  # AccessionNumber
    0x00080023,  # ContentDate (Type 2C; leave empty)
    0x00080033,  # ContentTime (Type 2C; leave empty)
    0x00080090,  # ReferringPhysicianName
    0x00100010,  # PatientName
    0x00100020,  # PatientID
    0x00100030,  # PatientBirthDate
    0x00100040,  # PatientSex
    0x00200010,  # StudyID
}

REMOVE_TAGS = {
    0x00080014,  # InstanceCreatorUID
    0x00080080,  # InstitutionName
    0x00080081,  # InstitutionAddress
    0x00081010,  # StationName
    0x00081030,  # StudyDescription
    0x00081032,  # ProcedureCodeSequence (optional procedure/workflow code)
    0x0008103E,  # SeriesDescription
    0x00081040,  # InstitutionalDepartmentName
    0x00081048,  # PhysiciansOfRecord
    0x00081050,  # PerformingPhysicianName
    0x00081060,  # NameOfPhysiciansReadingStudy
    0x00081070,  # OperatorsName
    0x00100021,  # IssuerOfPatientID
    0x00100032,  # PatientBirthTime
    0x00101000,  # OtherPatientIDs
    0x00101001,  # OtherPatientNames
    0x00101005,  # PatientBirthName
    0x00101010,  # PatientAge
    0x00101020,  # PatientSize
    0x00101030,  # PatientWeight
    0x00101040,  # PatientAddress
    0x00101060,  # PatientMotherBirthName
    0x00102154,  # PatientTelephoneNumbers
    0x001021B0,  # AdditionalPatientHistory
    0x00104000,  # PatientComments
    0x00181000,  # DeviceSerialNumber
    0x00181002,  # DeviceUID
    0x0008010D,  # ContextGroupExtensionCreatorUID (person/organization identifier)
    0x00081090,  # ManufacturerModelName (keep only allowlisted vendor class)
    0x00181020,  # SoftwareVersions
    0x00181030,  # ProtocolName
    0x00080051,  # IssuerOfAccessionNumberSequence
    0x00080054,  # RetrieveAETitle
    0x00080055,  # StationAETitle
    0x0008009C,  # ConsultingPhysicianName
    0x0008009D,  # ConsultingPhysicianIdentificationSequence
    0x00080096,  # ReferringPhysicianIdentificationSequence (person identifier)
    0x00081041,  # InstitutionalDepartmentTypeCodeSequence
    0x00081052,  # PerformingPhysicianIdentificationSequence
    0x00081062,  # PhysiciansReadingStudyIdentificationSequence
    0x00081072,  # OperatorIdentificationSequence
    0x00081111,  # ReferencedPerformedProcedureStepSequence
    0x00081080,  # AdmittingDiagnosesDescription
    0x00081084,  # AdmittingDiagnosesCodeSequence
    0x00082111,  # DerivationDescription
    0x00181004,  # PlateID
    0x00181005,  # GeneratorID
    0x00181007,  # CassetteID
    0x00181008,  # GantryID
    0x00181400,  # AcquisitionDeviceProcessingDescription
    0x00189424,  # AcquisitionProtocolDescription
    0x00184000,  # AcquisitionComments
    0x00204000,  # ImageComments
    0x00321030,  # RequestedProcedureDescription
    0x00321032,  # RequestingPhysician
    0x00321033,  # RequestingService
    0x00401001,  # RequestedProcedureID
    0x00401002,  # ReasonForTheRequestedProcedure
    0x00400100,  # ScheduledProcedureStepSequence
    0x00400275,  # RequestAttributesSequence
    0x00400310,  # CommentsOnRadiationDose
    0x00400280,  # CommentsOnThePerformedProcedureStep
    0x0040A073,  # VerifyingObserverSequence
    0x0040A075,  # VerifyingObserverName
    0x0040A078,  # AuthorObserverSequence
    0x00401101,  # PersonIdentificationCodeSequence
    0x00401102,  # PersonAddress
    0x00401103,  # PersonTelephoneNumbers
    0x00401104,  # PersonTelecomInformation
    0x00401105,  # ContactInformation
    0x00280301,  # BurnedInAnnotation: source declaration not independently verified
    0x00280302,  # RecognizableVisualFeatures: source declaration not independently verified
    0x04000561,  # OriginalAttributesSequence
    0x04000500,  # EncryptedAttributesSequence (not part of our derivative)
    0xFFFAFFFA,  # DigitalSignaturesSequence
    0x00880200,  # IconImageSequence: not independently pixel-reviewed
    0x00700001,  # GraphicAnnotationSequence
}

METADATA_COLUMNS = (
    "ImageID",
    "StudyGroupID",
    "Laterality",
    "View",
    "BIRADS",
    "Breast Density",
    "Rows",
    "Columns",
)

DENSITY_UNKNOWN = {"D", "D0", "UNKNOWN", "NA", "N/A", ""}

SAFE_TEXT_TAGS = {
    0x00080060,  # Modality (CS)
    0x00080070,  # Manufacturer (normalized to an allowlisted class)
    0x00180015,  # BodyPartExamined (CS)
    0x00185101,  # ViewPosition (CS)
    0x00200020,  # PatientOrientation (CS)
    0x00200060,  # Laterality (CS)
    0x00200062,  # ImageLaterality (CS)
    0x00280004,  # PhotometricInterpretation (CS)
    0x00080008,  # ImageType (CS)
    0x00080005,  # SpecificCharacterSet (CS)
    0x00080100,  # CodeValue
    0x00080102,  # CodingSchemeDesignator
    0x00080103,  # CodingSchemeVersion
    0x00080104,  # CodeMeaning (only after approved CodingSchemeDesignator preflight)
    0x00080105,  # MappingResource
    0x00080119,  # LongCodeValue
    0x00080120,  # URNCodeValue
    0x00120063,  # DeidentificationMethod: exact controlled value is verified.
}
TEXTUAL_RISK_VRS = {"LO", "SH", "ST", "LT", "UT", "UC"}

SAFE_CODE_SCHEMES = {
    "DCM", "SRT", "SCT", "LN", "UCUM", "NCI", "SNM3",
    "FMA", "CPT", "ICD10CM", "RXNORM", "RFC5646",
}
CODED_VALUE_TAGS = {
    0x00080100,  # CodeValue
    0x00080101,  # ExtendedCodeValue
    0x00080104,  # CodeMeaning
    0x00080119,  # LongCodeValue
    0x00080120,  # URNCodeValue
}



class DerivationError(RuntimeError):
    """Raised when safe derivation cannot be completed without guessing."""


def normalize_image_id(value: str) -> str:
    name = PurePosixPath(str(value).replace("\\", "/")).name
    return re.sub(r"\.(dcm|dicom|ima)$", "", name, flags=re.IGNORECASE)


def hmac_hex(key: bytes, namespace: bytes, value: str) -> str:
    return hmac.new(key, namespace + value.encode("utf-8"), hashlib.sha256).hexdigest()


def hmac_uid(key: bytes, value: str) -> str:
    digest = hmac.new(
        key,
        DATASET_SCOPE + b"uid|" + value.encode("utf-8"),
        hashlib.sha256,
    ).digest()[:16]
    return "2.25." + str(int.from_bytes(digest, "big"))


def implementation_uid(key: bytes) -> str:
    digest = hmac.new(
        key,
        DATASET_SCOPE + b"oncoprecision-implementation",
        hashlib.sha256,
    ).digest()[:16]
    return "2.25." + str(int.from_bytes(digest, "big"))


def pixel_payload(dataset: Dataset) -> bytes:
    for keyword in ("PixelData", "FloatPixelData", "DoubleFloatPixelData"):
        value = getattr(dataset, keyword, None)
        if value is not None:
            return bytes(value)
    raise DerivationError("MISSING_PIXEL_PAYLOAD")


def iter_datasets(dataset: Dataset) -> Iterable[Dataset]:
    yield dataset
    for element in list(dataset):
        if element.VR == "SQ":
            for item in element.value or ():
                yield from iter_datasets(item)


def iter_dataset_contexts(
    dataset: Dataset,
    sequence_path: tuple[str, ...] = (),
) -> Iterable[tuple[Dataset, tuple[str, ...]]]:
    """Walk sequence items while retaining only their public tag path."""
    yield dataset, sequence_path
    for element in list(dataset):
        if element.VR != "SQ":
            continue
        next_path = sequence_path + (
            f"{element.tag.group:04X},{element.tag.element:04X}",
        )
        for item in element.value or ():
            yield from iter_dataset_contexts(item, next_path)


def _patient_id_issuer_scope(
    patient_dataset: Dataset,
) -> tuple[str | None, str, bool, bool]:
    """Return a local-only, exact issuer scope for one DICOM Patient ID.

    Raw identifier and issuer values are only used to form an HMAC candidate.
    They are never returned in the aggregate report.
    """
    issuer = str(getattr(patient_dataset, "IssuerOfPatientID", "") or "").strip()
    patient_id_type = str(getattr(patient_dataset, "TypeOfPatientID", "") or "").strip().upper()
    qualifier_items = list(
        getattr(patient_dataset, "IssuerOfPatientIDQualifiersSequence", None) or ()
    )
    has_qualifiers = bool(qualifier_items)
    has_assigning_facility = False

    if patient_id_type and patient_id_type not in {"TEXT", "RFID", "BARCODE"}:
        return None, "INVALID_TYPE_OF_PATIENT_ID", has_qualifiers, has_assigning_facility
    if len(qualifier_items) > 1:
        return None, "INVALID_ISSUER_QUALIFIERS_SEQUENCE", has_qualifiers, has_assigning_facility

    qualifier_scope: dict[str, Any] = {}
    universal_entity_id_present = False

    if qualifier_items:
        qualifier = qualifier_items[0]
        universal_entity_id = str(
            getattr(qualifier, "UniversalEntityID", "") or ""
        ).strip()
        universal_entity_id_type = str(
            getattr(qualifier, "UniversalEntityIDType", "") or ""
        ).strip()
        if bool(universal_entity_id) != bool(universal_entity_id_type):
            return None, "INCOMPLETE_UNIVERSAL_ENTITY_ID", has_qualifiers, has_assigning_facility
        if universal_entity_id_type and universal_entity_id_type not in {
            "DNS", "EUI64", "ISO", "URI", "UUID", "X400", "X500"
        }:
            return None, "INVALID_UNIVERSAL_ENTITY_ID_TYPE", has_qualifiers, has_assigning_facility
        if universal_entity_id:
            universal_entity_id_present = True
            qualifier_scope["universal_entity"] = {
                "id": universal_entity_id,
                "type": universal_entity_id_type,
            }

        identifier_type_code = str(
            getattr(qualifier, "IdentifierTypeCode", "") or ""
        ).strip()
        if identifier_type_code:
            qualifier_scope["identifier_type_code"] = identifier_type_code

        for keyword, scope_name in (
            ("AssigningJurisdictionCodeSequence", "assigning_jurisdiction"),
            ("AssigningAgencyOrDepartmentCodeSequence", "assigning_agency_or_department"),
        ):
            code_items = list(getattr(qualifier, keyword, None) or ())
            if not code_items:
                continue
            if len(code_items) > 1:
                return None, "INVALID_ISSUER_QUALIFIER_CODE_SEQUENCE", has_qualifiers, has_assigning_facility
            code_item = code_items[0]
            code_value = ""
            code_value_kind = ""
            for value_keyword in ("CodeValue", "LongCodeValue", "URNCodeValue"):
                candidate = str(getattr(code_item, value_keyword, "") or "").strip()
                if candidate:
                    if code_value:
                        return None, "AMBIGUOUS_ISSUER_QUALIFIER_CODE", has_qualifiers, has_assigning_facility
                    code_value = candidate
                    code_value_kind = value_keyword
            coding_scheme = str(
                getattr(code_item, "CodingSchemeDesignator", "") or ""
            ).strip()
            coding_scheme_version = str(
                getattr(code_item, "CodingSchemeVersion", "") or ""
            ).strip()
            if not code_value:
                return None, "INCOMPLETE_ISSUER_QUALIFIER_CODE", has_qualifiers, has_assigning_facility
            if code_value_kind in {"CodeValue", "LongCodeValue"} and not coding_scheme:
                return (
                    None,
                    "CODING_SCHEME_REQUIRED_FOR_CODE_VALUE",
                    has_qualifiers,
                    has_assigning_facility,
                )
            if coding_scheme_version and not coding_scheme:
                return (
                    None,
                    "CODING_SCHEME_VERSION_WITHOUT_DESIGNATOR",
                    has_qualifiers,
                    has_assigning_facility,
                )
            qualifier_scope[scope_name] = {
                "value_kind": code_value_kind,
                "value": code_value,
                "scheme": coding_scheme,
                "scheme_version": coding_scheme_version,
            }

        # DICOM defines Assigning Facility as historical information about
        # where an identifier was first assigned, not as an inherent part of
        # the identifier. Count it for forensics, but do not make it part of
        # the cross-study identity key.
        assigning_facility_items = list(
            getattr(qualifier, "AssigningFacilitySequence", None) or ()
        )
        has_assigning_facility = bool(assigning_facility_items)
        if len(assigning_facility_items) > 1:
            return None, "INVALID_ASSIGNING_FACILITY_SEQUENCE", has_qualifiers, has_assigning_facility

    if not issuer and not universal_entity_id_present:
        return None, "ISSUER_SCOPE_MISSING", has_qualifiers, has_assigning_facility

    scope = {
        "issuer_of_patient_id": issuer,
        "type_of_patient_id": patient_id_type,
        "issuer_qualifiers": qualifier_scope,
    }
    return (
        json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        "ISSUER_SCOPE_VALID",
        has_qualifiers,
        has_assigning_facility,
    )


def build_patient_linkage_candidate_summary(
    input_datasets: list[tuple[Path, str, Dataset, str]],
    key: bytes,
) -> dict[str, Any]:
    """Find exact issuer-scoped patient-ID matches without exporting identifiers.

    Root Patient ID and direct items of Other Patient IDs Sequence (0010,1002)
    can identify the subject. Other nested PatientID values, including
    Referenced Patient Sequence (0008,1120), are reported but never used as
    current-subject linkage keys.
    """
    path_entries: dict[str, dict[str, Any]] = {}
    global_candidates: dict[str, dict[str, Any]] = {}
    root_patient_id_files: set[int] = set()
    nested_patient_id_files: set[int] = set()
    nested_issuer_present_files: set[int] = set()
    nested_issuer_missing_files: set[int] = set()
    other_sequence_files: set[int] = set()

    root_items_with_direct_issuer = 0
    root_items_with_valid_scope = 0
    root_items_missing_scope = 0
    other_item_count = 0
    other_items_with_patient_id = 0
    other_items_missing_patient_id = 0
    other_items_with_direct_issuer = 0
    other_items_with_issuer_qualifiers = 0
    other_items_with_universal_entity_id = 0
    other_items_with_type = 0
    other_items_with_assigning_facility = 0
    other_items_with_valid_scope = 0
    other_items_with_invalid_scope = 0
    other_items_missing_scope = 0
    missing_study_uid_files = 0

    def get_entry(path_label: str) -> dict[str, Any]:
        return path_entries.setdefault(
            path_label,
            {
                "files": set(),
                "issuer_states": Counter(),
                "scope_states": Counter(),
                "type_states": Counter(),
                "qualifier_states": Counter(),
                "candidates": {},
                "used_for_subject_linkage": path_label in {
                    "ROOT_PATIENT_ID", "0010,1002"
                },
            },
        )

    def record_candidate(
        *,
        patient_id: str,
        patient_dataset: Dataset,
        path_label: str,
        file_index: int,
        item_index: int,
        study_key: str | None,
    ) -> tuple[str, bool, bool]:
        scope_material, scope_state, has_qualifiers, has_assigning_facility = (
            _patient_id_issuer_scope(patient_dataset)
        )
        issuer = str(
            getattr(patient_dataset, "IssuerOfPatientID", "") or ""
        ).strip()
        patient_id_type = str(
            getattr(patient_dataset, "TypeOfPatientID", "") or ""
        ).strip().upper()

        entry = get_entry(path_label)
        entry["files"].add(file_index)
        entry["issuer_states"][
            "DIRECT_ISSUER_PRESENT" if issuer else "DIRECT_ISSUER_MISSING"
        ] += 1
        entry["scope_states"][scope_state] += 1
        entry["type_states"][
            patient_id_type
            if patient_id_type in {"TEXT", "RFID", "BARCODE"}
            else ("INVALID" if patient_id_type else "MISSING")
        ] += 1
        entry["qualifier_states"][
            "PRESENT" if has_qualifiers else "ABSENT"
        ] += 1

        if scope_state == "ISSUER_SCOPE_VALID":
            candidate_material = json.dumps(
                {
                    "patient_id": patient_id,
                    "issuer_scope": json.loads(scope_material or "{}"),
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        else:
            # Missing or malformed issuer scope is deliberately isolated to
            # this exact file/item and can never form a cross-study link.
            candidate_material = (
                f"UNSCOPED|FILE|{file_index}|PATH|{path_label}|"
                f"ITEM|{item_index}|{patient_id}"
            )

        candidate_token = hmac_hex(
            key,
            b"patient-id-linkage-v2|",
            candidate_material,
        )
        per_path_candidate = entry["candidates"].setdefault(
            candidate_token,
            {"files": set(), "studies": set()},
        )
        per_path_candidate["files"].add(file_index)
        global_candidate = global_candidates.setdefault(
            candidate_token,
            {"files": set(), "studies": set(), "sources": set()},
        )
        global_candidate["files"].add(file_index)
        if study_key:
            global_candidate["studies"].add(study_key)
            per_path_candidate["studies"].add(study_key)
        global_candidate["sources"].add(path_label)

        return scope_state, has_qualifiers, has_assigning_facility

    for file_index, (_path, _image_id, dataset, _source_hash) in enumerate(input_datasets):
        study_uid = str(getattr(dataset, "StudyInstanceUID", "") or "").strip()
        if not study_uid:
            missing_study_uid_files += 1
            study_key = None
        else:
            study_key = study_uid

        root_patient_id = str(getattr(dataset, "PatientID", "") or "").strip()
        if root_patient_id:
            root_patient_id_files.add(file_index)
            root_scope_state, _, _ = record_candidate(
                patient_id=root_patient_id,
                patient_dataset=dataset,
                path_label="ROOT_PATIENT_ID",
                file_index=file_index,
                item_index=0,
                study_key=study_key,
            )
            if str(getattr(dataset, "IssuerOfPatientID", "") or "").strip():
                root_items_with_direct_issuer += 1
            if root_scope_state == "ISSUER_SCOPE_VALID":
                root_items_with_valid_scope += 1
            elif root_scope_state == "ISSUER_SCOPE_MISSING":
                root_items_missing_scope += 1

        other_items = list(getattr(dataset, "OtherPatientIDsSequence", None) or ())
        if other_items:
            other_sequence_files.add(file_index)

        for item_index, item in enumerate(other_items):
            other_item_count += 1
            patient_id = str(getattr(item, "PatientID", "") or "").strip()
            if not patient_id:
                other_items_missing_patient_id += 1
                continue

            other_items_with_patient_id += 1
            nested_patient_id_files.add(file_index)
            issuer = str(getattr(item, "IssuerOfPatientID", "") or "").strip()
            if issuer:
                other_items_with_direct_issuer += 1
                nested_issuer_present_files.add(file_index)
            else:
                nested_issuer_missing_files.add(file_index)

            if str(getattr(item, "TypeOfPatientID", "") or "").strip():
                other_items_with_type += 1

            qualifier_items = list(
                getattr(item, "IssuerOfPatientIDQualifiersSequence", None) or ()
            )
            if qualifier_items:
                other_items_with_issuer_qualifiers += 1
                qualifier = qualifier_items[0]
                if str(getattr(qualifier, "UniversalEntityID", "") or "").strip():
                    other_items_with_universal_entity_id += 1
                if list(getattr(qualifier, "AssigningFacilitySequence", None) or ()):
                    other_items_with_assigning_facility += 1

            scope_state, _, _ = record_candidate(
                patient_id=patient_id,
                patient_dataset=item,
                path_label="0010,1002",
                file_index=file_index,
                item_index=item_index,
                study_key=study_key,
            )
            if scope_state == "ISSUER_SCOPE_VALID":
                other_items_with_valid_scope += 1
            elif scope_state == "ISSUER_SCOPE_MISSING":
                other_items_missing_scope += 1
            else:
                other_items_with_invalid_scope += 1

        # Keep visibility into other nested PatientID values, but do not treat
        # them as identifiers of the image subject unless DICOM says so.
        for current, sequence_path in iter_dataset_contexts(dataset):
            if not sequence_path or sequence_path == ("0010,1002",):
                continue
            patient_id = str(getattr(current, "PatientID", "") or "").strip()
            if not patient_id:
                continue
            nested_patient_id_files.add(file_index)
            issuer = str(getattr(current, "IssuerOfPatientID", "") or "").strip()
            if issuer:
                nested_issuer_present_files.add(file_index)
            else:
                nested_issuer_missing_files.add(file_index)

            path_label = "/".join(sequence_path)
            entry = get_entry(path_label)
            entry["files"].add(file_index)
            entry["issuer_states"][
                "DIRECT_ISSUER_PRESENT" if issuer else "DIRECT_ISSUER_MISSING"
            ] += 1

    sequence_paths = []
    nested_total = 0
    nested_across_studies = 0
    maximum_studies_per_nested_candidate = 0

    for path_label, entry in sorted(path_entries.items()):
        candidates = entry["candidates"]
        across_studies = sum(
            1 for candidate in candidates.values()
            if len(candidate["studies"]) > 1
        )
        max_studies = max(
            (len(candidate["studies"]) for candidate in candidates.values()),
            default=0,
        )
        if path_label == "0010,1002":
            nested_total = len(candidates)
            nested_across_studies = across_studies
            maximum_studies_per_nested_candidate = max_studies

        if path_label == "ROOT_PATIENT_ID":
            context = "PRIMARY_PATIENT_ID"
        elif path_label == "0010,1002":
            context = "OTHER_PATIENT_IDS_SEQUENCE"
        elif path_label == "0008,1120":
            context = "REFERENCED_PATIENT_SEQUENCE"
        else:
            context = "SEQUENCE_CONTEXT_UNVERIFIED"

        sequence_paths.append({
            "sequence_path": path_label,
            "sequence_context": context,
            "subject_linkage_semantics": (
                "PRIMARY_IDENTIFIER_FOR_CURRENT_PATIENT"
                if context == "PRIMARY_PATIENT_ID"
                else (
                    "ALTERNATE_IDENTIFIER_FOR_CURRENT_PATIENT"
                    if context == "OTHER_PATIENT_IDS_SEQUENCE"
                    else "NOT_USED_FOR_CURRENT_SUBJECT_LINKAGE"
                )
            ),
            "used_for_subject_linkage": entry["used_for_subject_linkage"],
            "files_with_nested_patient_id": len(entry["files"]),
            "distinct_hmac_candidates": len(candidates),
            "candidates_repeated_across_multiple_studies": across_studies,
            "maximum_studies_per_candidate": max_studies,
            "issuer_presence": dict(entry["issuer_states"]),
            "issuer_scope_validation": dict(entry["scope_states"]),
            "type_of_patient_id": dict(entry["type_states"]),
            "issuer_qualifiers_sequence": dict(entry["qualifier_states"]),
        })

    total_candidates = len(global_candidates)
    candidates_across_multiple_studies = sum(
        1 for candidate in global_candidates.values()
        if len(candidate["studies"]) > 1
    )
    maximum_studies_per_candidate = max(
        (len(candidate["studies"]) for candidate in global_candidates.values()),
        default=0,
    )

    if candidates_across_multiple_studies:
        linkage_status = "EXACT_ISSUER_SCOPED_CROSS_STUDY_CANDIDATES_REQUIRE_SOURCE_VALIDATION"
    elif root_items_with_valid_scope or other_items_with_valid_scope:
        linkage_status = "NO_EXACT_ISSUER_SCOPED_CROSS_STUDY_MATCH_OBSERVED"
    else:
        linkage_status = "NO_VALID_ISSUER_SCOPED_PATIENT_ID_CANDIDATES"

    return {
        "root_patient_id_files": len(root_patient_id_files),
        "root_patient_id_items_with_direct_issuer": root_items_with_direct_issuer,
        "root_patient_id_items_with_valid_issuer_scope": root_items_with_valid_scope,
        "root_patient_id_items_missing_issuer_scope": root_items_missing_scope,
        "nested_patient_id_files": len(nested_patient_id_files),
        "nested_issuer_present_files": len(nested_issuer_present_files),
        "nested_issuer_missing_files": len(nested_issuer_missing_files),
        "other_patient_ids_sequence_files": len(other_sequence_files),
        "other_patient_id_sequence_items": other_item_count,
        "other_patient_id_items_with_patient_id": other_items_with_patient_id,
        "other_patient_id_items_missing_patient_id": other_items_missing_patient_id,
        "other_patient_id_items_with_direct_issuer": other_items_with_direct_issuer,
        "other_patient_id_items_with_issuer_qualifiers": other_items_with_issuer_qualifiers,
        "other_patient_id_items_with_universal_entity_id": other_items_with_universal_entity_id,
        "other_patient_id_items_with_type_of_patient_id": other_items_with_type,
        "other_patient_id_items_with_assigning_facility": other_items_with_assigning_facility,
        "other_patient_id_items_with_valid_issuer_scope": other_items_with_valid_scope,
        "other_patient_id_items_with_invalid_issuer_scope": other_items_with_invalid_scope,
        "other_patient_id_items_missing_issuer_scope": other_items_missing_scope,
        "files_missing_study_instance_uid": missing_study_uid_files,
        "sequence_paths": sequence_paths,
        "linkage_candidate_method": "EXACT_PATIENT_ID_PLUS_ISSUER_SCOPE_HMAC_V2",
        "linkage_candidate_sources": ["ROOT_PATIENT_ID", "OTHER_PATIENT_IDS_SEQUENCE"],
        "distinct_patient_id_hmac_candidates_total": total_candidates,
        "distinct_nested_hmac_candidates_total": nested_total,
        "candidates_repeated_across_multiple_studies_total": candidates_across_multiple_studies,
        "other_patient_id_candidates_repeated_across_multiple_studies_total": nested_across_studies,
        "maximum_studies_per_patient_id_candidate": maximum_studies_per_candidate,
        "maximum_studies_per_nested_candidate": maximum_studies_per_nested_candidate,
        "cross_study_candidate_status": linkage_status,
        "patient_values_exported": False,
        "candidate_values_exported": False,
        "raw_patient_ids_exported": False,
        "raw_issuer_values_exported": False,
        "patient_linkage_status": "UNRESOLVED_NOT_INFERRED",
        "patient_level_splits": "BLOCKED",
    }



def safe_manufacturer_class(value: Any) -> str:
    text = re.sub(r"[^A-Z0-9 ]", " ", str(value or "").upper())
    text = re.sub(r"\s+", " ", text).strip()
    mappings = (
        ("HOLOGIC", ("HOLOGIC",)),
        ("GE", ("GEMS", "GE MEDICAL", "GE HEALTHCARE", "GENERAL ELECTRIC")),
        ("SIEMENS", ("SIEMENS",)),
        ("PHILIPS", ("PHILIPS",)),
        ("FUJIFILM", ("FUJIFILM", "FUJI")),
        ("CANON", ("CANON", "TOSHIBA")),
        ("AGFA", ("AGFA",)),
    )
    for label, markers in mappings:
        if any(marker in text for marker in markers):
            return label
    return "OTHER"


def map_uid_value(value: Any, key: bytes, uid_map: dict[str, str]) -> Any:
    def map_one(item: Any) -> str:
        old = str(item).strip().rstrip("\x00 ")
        if not old:
            return ""
        try:
            if not UID(old).is_valid:
                raise DerivationError("INVALID_NON_OPTIONAL_UID")
        except Exception as exc:
            if isinstance(exc, DerivationError):
                raise
            raise DerivationError("INVALID_NON_OPTIONAL_UID") from exc
        if old not in uid_map:
            uid_map[old] = hmac_uid(key, old)
        return uid_map[old]

    if isinstance(value, (list, tuple, MultiValue)):
        return [map_one(item) for item in value]
    return map_one(value)


def scrub_dataset(
    dataset: Dataset,
    key: bytes,
    uid_map: dict[str, str],
    counters: Counter[str],
) -> None:
    """Recursively sanitize a data set without decoding or changing PixelData."""
    for tag in list(dataset.keys()):
        element = dataset[tag]
        tag_int = int(tag)

        if tag.is_private:
            del dataset[tag]
            counters["private_elements_removed"] += 1
            continue

        if 0x6000 <= tag.group <= 0x60FF:
            del dataset[tag]
            counters["overlay_elements_removed"] += 1
            continue

        if 0x5000 <= tag.group <= 0x50FF:
            del dataset[tag]
            counters["curve_elements_removed"] += 1
            continue

        if tag.group in {0x0012, 0x0032, 0x0038, 0x4000, 0x0070}:
            del dataset[tag]
            counters["administrative_graphic_and_trial_elements_removed"] += 1
            continue

        if tag_int == INSTANCE_CREATOR_UID:
            raw_creator_uid = str(element.value or "").strip()
            try:
                creator_uid_invalid = not UID(raw_creator_uid).is_valid
            except Exception:
                creator_uid_invalid = True
            del dataset[tag]
            counters["instance_creator_uid_removed"] += 1
            if creator_uid_invalid:
                counters["invalid_instance_creator_uid_values_removed"] += 1
            continue

        if tag.group == 0x0010 and tag_int not in TYPE2_EMPTY_TAGS:
            del dataset[tag]
            counters["patient_group_elements_removed"] += 1
            continue

        if tag_int in REMOVE_TAGS:
            del dataset[tag]
            counters["identified_elements_removed"] += 1
            continue

        if element.VR == "SQ":
            for item in element.value or ():
                scrub_dataset(item, key, uid_map, counters)
            continue

        if tag_int == 0x00080070:  # Manufacturer: retain only allowlisted vendor class.
            element.value = safe_manufacturer_class(element.value)
            counters["manufacturer_values_generalized"] += 1
            continue

        if tag_int in TYPE2_EMPTY_TAGS:
            if str(element.value or ""):
                counters["type2_attributes_emptied"] += 1
            element.value = ""
            continue

        # Remove date/time values generically, including tags added by newer IODs.
        if element.VR in {"DA", "DT", "TM"}:
            del dataset[tag]
            counters["date_time_elements_removed"] += 1
            continue

        # All person-name values are emptied, including nested sequences.
        if element.VR == "PN":
            if str(element.value or ""):
                counters["person_name_attributes_emptied"] += 1
            element.value = ""
            continue

        if element.VR in {"AE", "AS", "UR"}:
            del dataset[tag]
            counters["ae_age_and_uri_elements_removed"] += 1
            continue

        if element.VR in TEXTUAL_RISK_VRS and tag_int not in SAFE_TEXT_TAGS:
            del dataset[tag]
            counters["unreviewed_text_elements_removed"] += 1
            continue

        if element.VR == "UI":
            if tag_int == INSTANCE_CREATOR_UID:
                del dataset[tag]
                counters["instance_creator_uid_removed"] += 1
                continue
            if tag_int in PRESERVE_UID_TAGS:
                continue
            element.value = map_uid_value(element.value, key, uid_map)


REQUIRED_TYPE2_ROOT = {
    0x00080070: ("LO", "Manufacturer"),
    0x00080020: ("DA", "StudyDate"),
    0x00080030: ("TM", "StudyTime"),
    0x00080050: ("SH", "AccessionNumber"),
    0x00080090: ("PN", "ReferringPhysicianName"),
    0x00100010: ("PN", "PatientName"),
    0x00100020: ("LO", "PatientID"),
    0x00100030: ("DA", "PatientBirthDate"),
    0x00100040: ("CS", "PatientSex"),
    0x00200010: ("SH", "StudyID"),
    0x00200011: ("IS", "SeriesNumber"),
    0x00200013: ("IS", "InstanceNumber"),
}


def ensure_required_type2_root(dataset: Dataset) -> None:
    """Ensure required Type 2 root attributes exist as zero-length values."""
    for tag_value, (vr, _keyword) in REQUIRED_TYPE2_ROOT.items():
        tag = pydicom.tag.Tag(tag_value)
        if tag not in dataset:
            dataset.add_new(tag, vr, "")


def scrub_file_meta(ds: Dataset, key: bytes) -> None:
    if getattr(ds, "file_meta", None) is None:
        raise DerivationError("MISSING_FILE_META")

    meta = ds.file_meta
    transfer = str(getattr(meta, "TransferSyntaxUID", "") or "")
    sop_class = str(getattr(ds, "SOPClassUID", "") or "")
    sop_instance = str(getattr(ds, "SOPInstanceUID", "") or "")

    if not transfer or not UID(transfer).is_valid:
        raise DerivationError("INVALID_TRANSFER_SYNTAX_UID")
    if not sop_class or not UID(sop_class).is_valid:
        raise DerivationError("INVALID_SOP_CLASS_UID")
    if not sop_instance or not UID(sop_instance).is_valid:
        raise DerivationError("INVALID_SOP_INSTANCE_UID")

    meta.MediaStorageSOPClassUID = sop_class
    meta.MediaStorageSOPInstanceUID = sop_instance
    meta.ImplementationClassUID = implementation_uid(key)
    meta.ImplementationVersionName = "OP_DEID_V1"

    # File Meta is rebuilt conservatively; no source AE titles or source
    # implementation identifiers are carried into the derived instance.
    for tag in list(meta.keys()):
        if int(tag) not in {
            0x00020000,  # FileMetaInformationGroupLength (writer-managed)
            0x00020001,  # FileMetaInformationVersion
            0x00020002,  # MediaStorageSOPClassUID
            0x00020003,  # MediaStorageSOPInstanceUID
            0x00020010,  # TransferSyntaxUID
            0x00020012,  # ImplementationClassUID
            0x00020013,  # ImplementationVersionName
        }:
            del meta[tag]


def derived_image_id(key: bytes, source_image_id: str) -> str:
    return "img_" + hmac_hex(key, b"image|", source_image_id)[:32]


def load_metadata(path: Path) -> dict[str, dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {
            "ImageID", "Laterality", "View", "BIRADS",
            "Breast Density", "Rows", "Columns",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise DerivationError("METADATA_SCHEMA_INVALID")
        for row in reader:
            image_id = normalize_image_id(row.get("ImageID", ""))
            if not image_id or image_id in rows:
                raise DerivationError("DUPLICATE_OR_EMPTY_METADATA_IMAGE_ID")
            rows[image_id] = row
    return rows


def verify_clean_derivative(
    path: Path,
    expected_pixel_sha: str,
    expected_sop: str,
    expected_study: str,
) -> None:
    ds = pydicom.dcmread(str(path), force=False)
    if str(getattr(ds, "SOPInstanceUID", "")) != expected_sop:
        raise DerivationError("DERIVED_SOP_UID_MISMATCH")
    if str(getattr(ds, "StudyInstanceUID", "")) != expected_study:
        raise DerivationError("DERIVED_STUDY_UID_MISMATCH")
    if str(getattr(ds, "PatientIdentityRemoved", "")) != "NO":
        raise DerivationError("PATIENT_IDENTITY_FLAG_MUST_NOT_CLAIM_COMPLETE_DEID")
    if str(getattr(ds, "SOPClassUID", "")) != str(
        getattr(ds.file_meta, "MediaStorageSOPClassUID", "")
    ):
        raise DerivationError("FILE_META_SOP_CLASS_MISMATCH")
    if str(getattr(ds, "SOPInstanceUID", "")) != str(
        getattr(ds.file_meta, "MediaStorageSOPInstanceUID", "")
    ):
        raise DerivationError("FILE_META_SOP_INSTANCE_MISMATCH")
    if not str(getattr(ds, "SeriesInstanceUID", "") or ""):
        raise DerivationError("DERIVED_SERIES_UID_MISSING")
    if not UID(str(ds.SeriesInstanceUID)).is_valid:
        raise DerivationError("DERIVED_SERIES_UID_INVALID")
    if hashlib.sha256(pixel_payload(ds)).hexdigest() != expected_pixel_sha:
        raise DerivationError("PIXEL_PAYLOAD_CHANGED")

    for tag_value, (_vr, _keyword) in REQUIRED_TYPE2_ROOT.items():
        tag = pydicom.tag.Tag(tag_value)
        if tag not in ds:
            raise DerivationError("REQUIRED_TYPE2_ROOT_ATTRIBUTE_MISSING")
        if tag_value in TYPE2_EMPTY_TAGS and str(ds[tag].value or "").strip():
            raise DerivationError("REQUIRED_TYPE2_ROOT_ATTRIBUTE_NOT_EMPTY")

    for current in iter_datasets(ds):
        for element in current:
            if element.tag.is_private:
                raise DerivationError("PRIVATE_TAG_REMAINS")
            if element.VR == "PN" and str(element.value or "").strip():
                raise DerivationError("PERSON_NAME_REMAINS")
            if element.VR in {"AE", "AS", "UR"} and str(element.value or "").strip():
                raise DerivationError("AE_AGE_OR_URI_ATTRIBUTE_REMAINS")
            if element.VR in TEXTUAL_RISK_VRS and int(element.tag) not in SAFE_TEXT_TAGS and str(element.value or "").strip():
                raise DerivationError("UNREVIEWED_TEXT_ATTRIBUTE_REMAINS")
            if element.tag.group == 0x0010 and int(element.tag) not in TYPE2_EMPTY_TAGS:
                raise DerivationError("PATIENT_MODULE_ATTRIBUTE_REMAINS")
            if element.VR in {"DA", "DT", "TM"} and str(element.value or "").strip():
                raise DerivationError("DATE_TIME_REMAINS")
            if 0x5000 <= element.tag.group <= 0x50FF:
                raise DerivationError("CURVE_ELEMENT_REMAINS")
            if element.tag.group in {0x0012, 0x0032, 0x0038, 0x4000, 0x0070}:
                controlled_deid_flags = {
                    0x00120062: "NO",
                    0x00120063: "OncoPrecision metadata scrub v1; pixel review pending",
                }
                if (
                    int(element.tag) in controlled_deid_flags
                    and str(element.value or "") == controlled_deid_flags[int(element.tag)]
                ):
                    continue
                raise DerivationError("RESTRICTED_METADATA_GROUP_REMAINS")
            if int(element.tag) in REMOVE_TAGS:
                raise DerivationError("IDENTIFYING_ATTRIBUTE_REMAINS")
            if int(element.tag) == INSTANCE_CREATOR_UID:
                raise DerivationError("INSTANCE_CREATOR_UID_REMAINS")
            if int(element.tag) in TYPE2_EMPTY_TAGS and str(element.value or "").strip():
                raise DerivationError("TYPE2_IDENTIFYING_ATTRIBUTE_NOT_EMPTY")
            if element.VR == "UI":
                value = element.value
                values = (
                    value
                    if isinstance(value, (list, tuple, MultiValue))
                    else [value]
                )
                for item in values:
                    candidate = str(item).strip()
                    if candidate and not UID(candidate).is_valid:
                        raise DerivationError("INVALID_UID_IN_DERIVATIVE")


def iter_retained_datasets(dataset: Dataset) -> Iterable[Dataset]:
    """Walk only subtrees that scrub_dataset will retain."""
    yield dataset
    removed_groups = {0x0012, 0x0032, 0x0038, 0x4000, 0x0070}
    for element in list(dataset):
        tag = element.tag
        tag_int = int(tag)
        if tag.is_private or tag.group in removed_groups:
            continue
        if 0x5000 <= tag.group <= 0x50FF or 0x6000 <= tag.group <= 0x60FF:
            continue
        if tag_int == INSTANCE_CREATOR_UID or tag_int in REMOVE_TAGS:
            continue
        if tag.group == 0x0010 and tag_int not in TYPE2_EMPTY_TAGS:
            continue
        if element.VR == "SQ":
            for item in element.value or ():
                yield from iter_retained_datasets(item)


def validate_coded_contexts(dataset: Dataset) -> None:
    """Validate coded concepts that survive the metadata scrub."""
    for current in iter_retained_datasets(dataset):
        has_coded_value = any(
            pydicom.tag.Tag(tag_value) in current
            for tag_value in CODED_VALUE_TAGS
        )
        if not has_coded_value:
            continue

        designator = str(
            getattr(current, "CodingSchemeDesignator", "") or ""
        ).strip().upper()
        if designator not in SAFE_CODE_SCHEMES:
            raise DerivationError("UNRECOGNIZED_CODING_SCHEME_REQUIRES_REVIEW")


def derive_dataset(
    source_root: Path,
    metadata_csv: Path,
    output_root: Path,
    key_file: Path,
) -> dict[str, Any]:
    if not source_root.is_dir():
        raise FileNotFoundError("SOURCE_DICOM_DIRECTORY_MISSING")
    if not metadata_csv.is_file():
        raise FileNotFoundError("SOURCE_METADATA_CSV_MISSING")
    staging_root = output_root.with_name(output_root.name + ".staging")
    if output_root.exists() or staging_root.exists():
        raise DerivationError("OUTPUT_DIRECTORY_ALREADY_EXISTS_REFUSING_OVERWRITE")
    if not key_file.is_file():
        raise FileNotFoundError("LOCAL_HMAC_KEY_MISSING")

    key = key_file.read_bytes()
    if len(key) != 32:
        raise DerivationError("LOCAL_HMAC_KEY_MUST_BE_32_BYTES")

    source_files = sorted(
        p for p in source_root.rglob("*")
        if p.is_file() and not p.is_symlink()
    )
    if not source_files:
        raise DerivationError("NO_SOURCE_DICOM_FILES")

    metadata = load_metadata(metadata_csv)
    source_ids = [normalize_image_id(path.name) for path in source_files]
    if len(source_ids) != len(set(source_ids)):
        raise DerivationError("DUPLICATE_SOURCE_IMAGE_FILENAMES")

    missing_metadata = set(source_ids) - set(metadata)
    if missing_metadata:
        raise DerivationError("SOURCE_IMAGES_MISSING_METADATA_MATCH")

    metadata_b0_ids = {
        image_id
        for image_id, row in metadata.items()
        if str(row.get("BIRADS", "")).strip().upper() == "B0"
    }
    if metadata_b0_ids != set(source_ids):
        raise DerivationError("B0_SOURCE_METADATA_FILESET_MISMATCH")

    if len(source_files) != 20:
        # This implementation is deliberately pilot-scoped; broader cohorts
        # require a separate validation gate before changing this constant.
        raise DerivationError("PILOT_SCOPE_EXPECTED_EXACTLY_20_B0_FILES")

    # Preflight every input before creating any derived output.
    input_datasets = []
    source_pixel_hashes = []
    source_sop_uids = set()
    for path, image_id in zip(source_files, source_ids, strict=True):
        ds = pydicom.dcmread(str(path), force=False)
        sop_class = str(getattr(ds, "SOPClassUID", "") or "")
        if sop_class not in SUPPORTED_MAMMOGRAPHY_SOPS:
            raise DerivationError("UNSUPPORTED_MAMMOGRAPHY_SOP_CLASS")
        if str(getattr(ds, "Modality", "")).upper() != "MG":
            raise DerivationError("SOURCE_MODALITY_NOT_MG")
        validate_coded_contexts(ds)
        if int(getattr(ds, "NumberOfFrames", 1)) != 1:
            raise DerivationError("MULTIFRAME_NOT_SUPPORTED")
        if not str(getattr(ds, "StudyInstanceUID", "") or "").strip():
            raise DerivationError("SOURCE_STUDY_UID_MISSING")
        sop_uid = str(getattr(ds, "SOPInstanceUID", "") or "").strip()
        if not sop_uid or not UID(sop_uid).is_valid:
            raise DerivationError("SOURCE_SOP_INSTANCE_UID_INVALID")
        if sop_uid in source_sop_uids:
            raise DerivationError("DUPLICATE_SOURCE_SOP_INSTANCE_UID")
        source_sop_uids.add(sop_uid)
        if not getattr(ds, "PixelData", None):
            raise DerivationError("PIXEL_DATA_MISSING")
        if int(ds.Rows) != int(metadata[image_id]["Rows"]):
            raise DerivationError("SOURCE_METADATA_ROWS_MISMATCH")
        if int(ds.Columns) != int(metadata[image_id]["Columns"]):
            raise DerivationError("SOURCE_METADATA_COLUMNS_MISMATCH")

        row = metadata[image_id]
        laterality = str(row.get("Laterality", "")).strip().upper()
        view = str(row.get("View", "")).strip().upper()
        birads = str(row.get("BIRADS", "")).strip().upper()
        density = str(row.get("Breast Density", "")).strip().upper()

        if laterality not in {"L", "R"}:
            raise DerivationError("METADATA_LATERALITY_INVALID")
        if view not in {"CC", "MLO"}:
            raise DerivationError("METADATA_VIEW_INVALID")
        if birads != "B0":
            raise DerivationError("PILOT_METADATA_NOT_B0")
        if density not in {"D", "D0", "D1", "D2", "D3", "D4", "UNKNOWN", ""}:
            raise DerivationError("METADATA_DENSITY_INVALID")

        image_laterality = str(getattr(ds, "ImageLaterality", "") or "").strip().upper()
        if image_laterality and image_laterality != laterality:
            raise DerivationError("DICOM_METADATA_LATERALITY_MISMATCH")

        view_position = str(getattr(ds, "ViewPosition", "") or "").strip().upper()
        if view_position and view_position != view:
            raise DerivationError("DICOM_METADATA_VIEW_MISMATCH")

        source_pixel_hashes.append(hashlib.sha256(pixel_payload(ds)).hexdigest())
        source_file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        input_datasets.append((path, image_id, ds, source_file_sha))

    patient_linkage_summary = build_patient_linkage_candidate_summary(
        input_datasets,
        key,
    )

    staging_root.mkdir(parents=True, exist_ok=False)
    derived_dicom_root = staging_root / "dicom"
    derived_dicom_root.mkdir()

    uid_map: dict[str, str] = {}
    counters: Counter[str] = Counter()
    metadata_output_rows = []
    local_manifest = []
    study_group_ids = set()
    density_distribution = Counter()
    birads_distribution = Counter()

    for index, (source_path, source_id, ds, source_file_sha) in enumerate(input_datasets):
        source_study_uid = str(ds.StudyInstanceUID)
        study_group_id = "study_" + hmac_hex(
            key, b"study|", source_study_uid
        )[:24]
        study_group_ids.add(study_group_id)

        image_id = derived_image_id(key, source_id)
        destination = derived_dicom_root / f"{image_id}.dcm"

        source_instance_uid = str(ds.SOPInstanceUID)
        source_pixel_sha = source_pixel_hashes[index]

        # Remove private blocks and clean all data sets recursively. UID
        # remapping is keyed so references remain consistent across instances.
        scrub_dataset(ds, key, uid_map, counters)
        ds.SOPInstanceUID = uid_map[source_instance_uid]
        ds.StudyInstanceUID = uid_map[source_study_uid]

        # The study/series/instance hierarchy is remapped, but patient identity
        # is intentionally not inferred from nested PatientID fields.
        # No patient-level pseudonym is created until PatientID semantics and
        # cross-study stability are independently verified.
        ensure_required_type2_root(ds)
        ds.PatientIdentityRemoved = "NO"
        ds.DeidentificationMethod = (
            "OncoPrecision metadata scrub v1; pixel review pending"
        )
        ds.LongitudinalTemporalInformationModified = "REMOVED"

        scrub_file_meta(ds, key)
        ds.file_meta.MediaStorageSOPInstanceUID = str(ds.SOPInstanceUID)

        ds.save_as(str(destination), enforce_file_format=True)
        verify_clean_derivative(
            destination,
            source_pixel_sha,
            str(ds.SOPInstanceUID),
            str(ds.StudyInstanceUID),
        )

        derived_ds = pydicom.dcmread(str(destination), stop_before_pixels=True)
        if str(derived_ds.SOPClassUID) not in SUPPORTED_MAMMOGRAPHY_SOPS:
            raise DerivationError("DERIVED_SOP_CLASS_CHANGED")

        row = metadata[source_id]
        density_source = str(row.get("Breast Density", "")).strip().upper()
        density = "UNKNOWN" if density_source in DENSITY_UNKNOWN else density_source
        birads = str(row.get("BIRADS", "")).strip().upper()

        metadata_output_rows.append({
            "ImageID": image_id,
            "StudyGroupID": study_group_id,
            "Laterality": str(row["Laterality"]).strip().upper(),
            "View": str(row["View"]).strip().upper(),
            "BIRADS": birads,
            "Breast Density": density,
            "Rows": int(row["Rows"]),
            "Columns": int(row["Columns"]),
        })
        density_distribution[density] += 1
        birads_distribution[birads] += 1

        if hashlib.sha256(source_path.read_bytes()).hexdigest() != source_file_sha:
            raise DerivationError("SOURCE_FILE_MODIFIED")

        local_manifest.append({
            "derived_image_id": image_id,
            "source_file_sha256": source_file_sha,
            "derived_file_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            "pixel_payload_sha256": source_pixel_sha,
        })

    metadata_output = staging_root / "Metadata.deidentified.csv"
    with metadata_output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(METADATA_COLUMNS))
        writer.writeheader()
        writer.writerows(metadata_output_rows)

    # Full per-instance provenance remains local and outside Git.
    source_metadata_sha = hashlib.sha256(metadata_csv.read_bytes()).hexdigest()
    derived_metadata_sha = hashlib.sha256(metadata_output.read_bytes()).hexdigest()
    (staging_root / "derivation_manifest.local.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "dataset_id": "mammo-mx-17740027",
                "source_metadata_sha256": source_metadata_sha,
                "derived_metadata_sha256": derived_metadata_sha,
                "derived_instances": local_manifest,
                "raw_identifiers_emitted": False,
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    report = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "scope": "B0_ONLY",
        "derivation_mode": "STRICT_NON_PIXEL_METADATA_SCRUB",
        "source_files": len(source_files),
        "derived_files": len(local_manifest),
        "metadata_rows": len(metadata_output_rows),
        "unique_study_groups": len(study_group_ids),
        "uid_mappings_created": len(uid_map),
        "instance_creator_uid_elements_removed": counters[
            "instance_creator_uid_removed"
        ],
        "invalid_instance_creator_uid_values_removed": counters[
            "invalid_instance_creator_uid_values_removed"
        ],
        "private_elements_removed": counters["private_elements_removed"],
        "overlay_elements_removed": counters["overlay_elements_removed"],
        "curve_elements_removed": counters["curve_elements_removed"],
        "administrative_graphic_and_trial_elements_removed": counters[
            "administrative_graphic_and_trial_elements_removed"
        ],
        "identified_elements_removed": counters["identified_elements_removed"],
        "type2_attributes_emptied": counters["type2_attributes_emptied"],
        "required_type2_root_attributes_present": all(
            all(pydicom.tag.Tag(tag_value) in item[2] for tag_value in REQUIRED_TYPE2_ROOT)
            for item in input_datasets
        ),
        "date_time_elements_removed": counters["date_time_elements_removed"],
        "person_name_attributes_emptied": counters["person_name_attributes_emptied"],
        "unreviewed_text_elements_removed": counters["unreviewed_text_elements_removed"],
        "ae_age_and_uri_elements_removed": counters["ae_age_and_uri_elements_removed"],
        "patient_group_elements_removed": counters["patient_group_elements_removed"],
        "manufacturer_values_generalized": counters["manufacturer_values_generalized"],
        "pixel_payloads_byte_identical": len(local_manifest),
        "pixel_payload_bytes_read": True,
        "pixel_decoding": False,
        "pixel_payload_modified": False,
        "pixel_visual_review": "REQUIRED_NOT_PERFORMED",
        "burned_in_annotation_independently_verified": False,
        "patient_identity_removed_flag": "NO",
        "patient_linkage": "UNRESOLVED_NOT_INFERRED",
        "patient_linkage_forensics": patient_linkage_summary,
        "patient_level_splits": "BLOCKED",
        "study_level_groups_available": len(study_group_ids),
        "density_distribution": dict(density_distribution),
        "birads_distribution": dict(birads_distribution),
        "source_files_modified": False,
        "raw_identifiers_emitted": False,
        "raw_uid_values_emitted": False,
        "private_creator_values_emitted": False,
        "private_tag_values_emitted": False,
        "local_hmac_key_exported": False,
        "data_in_git": False,
        "training_eligible": False,
        "clinical_use": False,
        "technical_derivation": "PASS",
        "privacy_release": "BLOCKED_PENDING_PIXEL_AND_GOVERNANCE_REVIEW",
        "dicom_iod_conformance_claim": False,
        "ps3_15_conformance_claim": False,
    }

    report["source_file_hashes_verified_unchanged"] = True
    report_path = staging_root / "derivation_report.aggregate.json"
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Atomic promotion: a final output path appears only after the complete
    # derivative, CSV, manifest and aggregate report have all been written.
    staging_root.rename(output_root)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a local, non-pixel-scrubbed Mammo-MX B0 derivative."
    )
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--metadata-csv", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    args = parser.parse_args()

    report = derive_dataset(
        args.source_root,
        args.metadata_csv,
        args.output_root,
        args.key_file,
    )
    print("MAMMO_MX_DERIVATION=PASS")
    print(f"SOURCE_FILES={report['source_files']}")
    print(f"DERIVED_FILES={report['derived_files']}")
    print(f"PIXEL_PAYLOADS_BYTE_IDENTICAL={report['pixel_payloads_byte_identical']}")
    print(f"PRIVATE_ELEMENTS_REMOVED={report['private_elements_removed']}")
    print(f"INVALID_INSTANCE_CREATOR_UID_VALUES_REMOVED={report['invalid_instance_creator_uid_values_removed']}")
    print("PATIENT_LINKAGE=UNRESOLVED")
    print("PIXEL_VISUAL_REVIEW=REQUIRED")
    print("TRAINING_ELIGIBLE=FALSE")
    print("PS3_15_CONFORMANCE_CLAIM=FALSE")
    print(f"REPORT={args.output_root / 'derivation_report.aggregate.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
