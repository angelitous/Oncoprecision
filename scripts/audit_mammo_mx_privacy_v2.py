from __future__ import annotations

import argparse
import json
import re
import warnings
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import pydicom
from pydicom.datadict import keyword_for_tag
from pydicom.tag import BaseTag
from pydicom.uid import UID

SENSITIVE_TAGS = {
    0x00080014: "InstanceCreatorUID",
    0x00080018: "SOPInstanceUID",
    0x00080020: "StudyDate",
    0x00080021: "SeriesDate",
    0x00080022: "AcquisitionDate",
    0x00080023: "ContentDate",
    0x00080030: "StudyTime",
    0x00080031: "SeriesTime",
    0x00080032: "AcquisitionTime",
    0x00080033: "ContentTime",
    0x00080050: "AccessionNumber",
    0x00080080: "InstitutionName",
    0x00080081: "InstitutionAddress",
    0x00080090: "ReferringPhysicianName",
    0x00081010: "StationName",
    0x00081040: "InstitutionalDepartmentName",
    0x00081048: "PhysiciansOfRecord",
    0x00081050: "PerformingPhysicianName",
    0x00081060: "NameOfPhysiciansReadingStudy",
    0x00081070: "OperatorsName",
    0x00081030: "StudyDescription",
    0x0008103E: "SeriesDescription",
    0x00100010: "PatientName",
    0x00100020: "PatientID",
    0x00100021: "IssuerOfPatientID",
    0x00100030: "PatientBirthDate",
    0x00100032: "PatientBirthTime",
    0x00100040: "PatientSex",
    0x00101000: "OtherPatientIDs",
    0x00101001: "OtherPatientNames",
    0x00101005: "PatientBirthName",
    0x00101010: "PatientAge",
    0x00101040: "PatientAddress",
    0x00101060: "PatientMotherBirthName",
    0x00102154: "PatientTelephoneNumbers",
    0x001021B0: "AdditionalPatientHistory",
    0x00104000: "PatientComments",
    0x00181000: "DeviceSerialNumber",
    0x00181002: "DeviceUID",
    0x0020000D: "StudyInstanceUID",
    0x0020000E: "SeriesInstanceUID",
    0x00200010: "StudyID",
    0x00200052: "FrameOfReferenceUID",
}

PLACEHOLDERS = {
    "UNKNOWN", "ANONYMOUS", "ANONYMIZED", "ANONYMISED",
    "REDACTED", "REMOVED", "NONE", "NULL", "NOTAPPLICABLE",
    "NA", "TOBEFILLED", "TOBEDETERMINED", "DEIDENTIFIED",
    "XXXX", "XXXXX", "00000000",
}

VENDORS = (
    ("GE", ("GEMS", "GEMEDICAL", "GE MEDICAL", "GE HEALTHCARE", "GEIIS", "GENERAL ELECTRIC")),
    ("SIEMENS", ("SIEMENS",)),
    ("HOLOGIC", ("HOLOGIC",)),
    ("PHILIPS", ("PHILIPS",)),
    ("FUJIFILM", ("FUJIFILM", "FUJI")),
    ("CANON", ("CANON", "TOSHIBA")),
    ("AGFA", ("AGFA",)),
    ("CARESTREAM", ("CARESTREAM",)),
    ("KODAK", ("KODAK",)),
    ("HITACHI", ("HITACHI",)),
    ("KONICA_MINOLTA", ("KONICA",)),
    ("SECTRA", ("SECTRA",)),
    ("SAMSUNG", ("SAMSUNG",)),
    ("MINDRAY", ("MINDRAY",)),
    ("PLANMED", ("PLANMED",)),
    ("SHIMADZU", ("SHIMADZU",)),
)


def classify_value(value: Any) -> str:
    """Return a category only; never return the original attribute value."""
    if value is None:
        return "EMPTY"
    items = list(value) if isinstance(value, (list, tuple)) else [value]
    strings = [str(item).strip() for item in items if item is not None and str(item).strip()]
    if not strings:
        return "EMPTY"
    for text in strings:
        normalized = re.sub(r"[^A-Z0-9]", "", text.upper())
        if (
            normalized in PLACEHOLDERS
            or normalized.startswith("TOBEFILLED")
            or normalized.startswith("ANONYM")
            or normalized.startswith("REDACT")
        ):
            continue
        return "PRESENT_NONPLACEHOLDER"
    return "PLACEHOLDER_CANDIDATE"


def safe_vendor_class(value: Any, creator: bool = False) -> str:
    """Return an allowlisted vendor class, never a raw creator/manufacturer string."""
    if value is None or not str(value).strip():
        return "MISSING"
    normalized = re.sub(r"[^A-Z0-9 ]", " ", str(value).upper())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    for label, markers in VENDORS:
        if any(marker in normalized for marker in markers):
            return label
    return "OTHER_CREATOR" if creator else "OTHER_MANUFACTURER"


def private_creator_slot(tag: BaseTag) -> tuple[int, int] | None:
    if tag.group % 2 == 0 or tag.element < 0x1000:
        return None
    return tag.group, (tag.element >> 8) & 0xFF


def is_private_creator_reservation(tag: BaseTag) -> bool:
    return tag.group % 2 == 1 and 0x0010 <= tag.element <= 0x00FF


def walk_datasets(dataset: pydicom.dataset.Dataset, depth: int = 0):
    """Yield each dataset once, preserving root versus nested sequence context."""
    yield dataset, depth
    for element in dataset:
        if element.VR == "SQ":
            for item in element.value or ():
                yield from walk_datasets(item, depth + 1)


def uid_values(value: Any) -> Iterable[str]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes, UID)):
        return (str(value),)
    try:
        return tuple(str(item) for item in value)
    except TypeError:
        return (str(value),)


def uid_valid(value: str) -> bool:
    try:
        return bool(UID(value).is_valid)
    except Exception:
        return False


def audit(dicom_root: Path) -> dict[str, Any]:
    if not dicom_root.is_dir():
        raise FileNotFoundError("DICOM root does not exist")

    files = sorted(
        path for path in dicom_root.rglob("*")
        if path.is_file() and not path.is_symlink()
    )

    parse_errors = Counter()
    warning_categories = Counter()
    manufacturer_counts = Counter()
    modality_counts = Counter()
    sop_class_counts = Counter()
    transfer_syntax_counts = Counter()
    identity_flags = Counter()
    burned_flags = Counter()
    deid_method_flags = Counter()

    sensitive: dict[tuple[int, str, str], set[int]] = defaultdict(set)
    private_inventory: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    private_group_counts = Counter()
    private_tag_kinds = set()
    private_creator_count = 0
    private_data_count = 0
    files_with_private = set()
    files_with_unmapped = set()
    unmapped_blocks = Counter()

    invalid_uids: dict[tuple[str, int], dict[str, Any]] = {}
    uid_total = 0
    uid_valid_count = 0
    uid_invalid_count = 0
    files_with_invalid_uid = set()

    patient_ids_root = set()
    studies_root = Counter()
    sop_instances_root = Counter()
    sequence_depths = Counter()
    parsed = 0

    for file_index, path in enumerate(files):
        try:
            with warnings.catch_warnings(record=True) as seen:
                warnings.simplefilter("always")
                ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=False)
            parsed += 1
            for warning in seen:
                warning_categories[warning.category.__name__] += 1

            manufacturer_class = safe_vendor_class(getattr(ds, "Manufacturer", None))
            manufacturer_counts[manufacturer_class] += 1
            modality_counts[str(getattr(ds, "Modality", "") or "MISSING").upper()] += 1
            sop_class_counts[str(getattr(ds, "SOPClassUID", "") or "MISSING")] += 1

            identity_flags[
                "MISSING" if getattr(ds, "PatientIdentityRemoved", None) is None
                else str(ds.PatientIdentityRemoved).upper()
            ] += 1
            burned_flags[
                "MISSING" if getattr(ds, "BurnedInAnnotation", None) is None
                else str(ds.BurnedInAnnotation).upper()
            ] += 1
            deid_method_flags[
                "PRESENT" if (
                    getattr(ds, "DeidentificationMethod", None)
                    or getattr(ds, "DeidentificationMethodCodeSequence", None)
                ) else "MISSING"
            ] += 1

            patient_id = str(getattr(ds, "PatientID", "") or "").strip()
            if patient_id:
                patient_ids_root.add(patient_id)
            study_uid = str(getattr(ds, "StudyInstanceUID", "") or "").strip()
            if study_uid:
                studies_root[study_uid] += 1
            sop_uid = str(getattr(ds, "SOPInstanceUID", "") or "").strip()
            if sop_uid:
                sop_instances_root[sop_uid] += 1

            datasets = list(walk_datasets(ds))
            sequence_depths[max((depth for _, depth in datasets), default=0)] += 1
            file_sensitive: dict[tuple[int, str], set[str]] = defaultdict(set)

            for current_ds, depth in datasets:
                scope = "ROOT" if depth == 0 else "NESTED"
                creator_map = {}

                for element in current_ds:
                    tag = element.tag
                    tag_int = int(tag)

                    if tag_int in SENSITIVE_TAGS:
                        file_sensitive[(tag_int, scope)].add(classify_value(element.value))

                    if element.VR == "UI":
                        for value in uid_values(element.value):
                            raw = value.strip().rstrip("\x00 ")
                            if not raw:
                                continue
                            uid_total += 1
                            if uid_valid(raw):
                                uid_valid_count += 1
                            else:
                                uid_invalid_count += 1
                                files_with_invalid_uid.add(file_index)
                                key = (scope, tag_int)
                                entry = invalid_uids.setdefault(
                                    key,
                                    {
                                        "scope": scope,
                                        "tag": f"{tag.group:04X},{tag.element:04X}",
                                        "keyword": keyword_for_tag(tag) or "PRIVATE_OR_UNKNOWN",
                                        "files": set(),
                                        "occurrences": 0,
                                    },
                                )
                                entry["files"].add(file_index)
                                entry["occurrences"] += 1

                    if is_private_creator_reservation(tag):
                        private_creator_count += 1
                        creator_map[(tag.group, tag.element)] = safe_vendor_class(
                            element.value, creator=True
                        )

                for element in current_ds:
                    tag = element.tag
                    slot = private_creator_slot(tag)
                    if slot is None:
                        continue

                    group, block = slot
                    creator_class = creator_map.get((group, block), "UNMAPPED_CREATOR")
                    key = (
                        f"{group:04X}", f"{block:02X}", creator_class,
                        manufacturer_class, scope,
                    )
                    entry = private_inventory.setdefault(
                        key,
                        {
                            "group": f"{group:04X}",
                            "block": f"{block:02X}",
                            "creator_class": creator_class,
                            "manufacturer_class": manufacturer_class,
                            "scope": scope,
                            "files": set(),
                            "instances": 0,
                            "elements": set(),
                        },
                    )
                    entry["files"].add(file_index)
                    entry["instances"] += 1
                    entry["elements"].add(tag.element)
                    private_data_count += 1
                    private_tag_kinds.add((tag.group, tag.element))
                    private_group_counts[f"{tag.group:04X}"] += 1
                    files_with_private.add(file_index)

                    if creator_class == "UNMAPPED_CREATOR":
                        files_with_unmapped.add(file_index)
                        unmapped_blocks[f"{group:04X}:{block:02X}"] += 1

            for (tag_int, scope), classes in file_sensitive.items():
                for category in classes:
                    sensitive[(tag_int, scope, category)].add(file_index)

            file_meta = getattr(ds, "file_meta", None)
            if file_meta is not None:
                transfer_syntax_counts[
                    str(getattr(file_meta, "TransferSyntaxUID", "") or "MISSING")
                ] += 1
                for element in file_meta:
                    if element.VR != "UI":
                        continue
                    for value in uid_values(element.value):
                        raw = value.strip().rstrip("\x00 ")
                        if not raw:
                            continue
                        uid_total += 1
                        if uid_valid(raw):
                            uid_valid_count += 1
                        else:
                            uid_invalid_count += 1
                            files_with_invalid_uid.add(file_index)
                            tag = element.tag
                            key = ("FILE_META", int(tag))
                            entry = invalid_uids.setdefault(
                                key,
                                {
                                    "scope": "FILE_META",
                                    "tag": f"{tag.group:04X},{tag.element:04X}",
                                    "keyword": keyword_for_tag(tag) or "PRIVATE_OR_UNKNOWN",
                                    "files": set(),
                                    "occurrences": 0,
                                },
                            )
                            entry["files"].add(file_index)
                            entry["occurrences"] += 1

        except Exception as exc:
            parse_errors[type(exc).__name__] += 1

    sensitive_report = {}
    for tag_int, keyword in sorted(SENSITIVE_TAGS.items()):
        tag_text = f"{tag_int >> 16:04X},{tag_int & 0xFFFF:04X}"
        details = {"keyword": keyword}
        for scope in ("ROOT", "NESTED"):
            classes = {}
            files_with_any = set()
            for category in ("EMPTY", "PLACEHOLDER_CANDIDATE", "PRESENT_NONPLACEHOLDER"):
                matched = sensitive.get((tag_int, scope, category), set())
                if matched:
                    classes[category] = len(matched)
                files_with_any |= matched
            details[scope.lower()] = {
                "files_with_attribute": len(files_with_any),
                "files_without_attribute": max(0, parsed - len(files_with_any)),
                "classification": classes,
            }
        if details["root"]["files_with_attribute"] or details["nested"]["files_with_attribute"]:
            sensitive_report[tag_text] = details

    private_report = []
    for _, item in sorted(private_inventory.items()):
        private_report.append({
            "group": item["group"],
            "block": item["block"],
            "creator_class": item["creator_class"],
            "manufacturer_class": item["manufacturer_class"],
            "scope": item["scope"],
            "files_with_block": len(item["files"]),
            "private_data_element_instances": item["instances"],
            "distinct_element_numbers": len(item["elements"]),
        })

    invalid_uid_report = [
        {
            "scope": entry["scope"],
            "tag": entry["tag"],
            "keyword": entry["keyword"],
            "affected_files": len(entry["files"]),
            "invalid_occurrences": entry["occurrences"],
        }
        for _, entry in sorted(invalid_uids.items())
    ]

    duplicate_sops = sum(count - 1 for count in sop_instances_root.values() if count > 1)

    return {
        "schema_version": "2.0",
        "audit_id": "AIME-MAMMO-MX-B0-PRIVACY-V2",
        "dataset_id": "mammo-mx-17740027",
        "scope": "B0_ONLY",
        "files_found": len(files),
        "files_parsed": parsed,
        "parse_errors": dict(parse_errors),
        "warning_categories": dict(warning_categories),
        "modality_distribution": dict(modality_counts),
        "sop_class_distribution": dict(sop_class_counts),
        "manufacturer_class_distribution": dict(manufacturer_counts),
        "unique_study_uids": len(studies_root),
        "study_group_size_distribution": dict(sorted(Counter(studies_root.values()).items())),
        "unique_root_patient_ids": len(patient_ids_root),
        "unique_root_sop_instance_uids": len(sop_instances_root),
        "duplicate_root_sop_instance_uids": duplicate_sops,
        "patient_identity_removed": dict(identity_flags),
        "burned_in_annotation": dict(burned_flags),
        "deidentification_method_presence": dict(deid_method_flags),
        "sensitive_attribute_classification": sensitive_report,
        "private_creator_reservation_elements": private_creator_count,
        "private_data_element_instances": private_data_count,
        "distinct_private_data_tag_kinds": len(private_tag_kinds),
        "files_with_private_data": len(files_with_private),
        "private_group_distribution": dict(private_group_counts),
        "private_creator_inventory": private_report,
        "files_with_unmapped_private_blocks": len(files_with_unmapped),
        "unmapped_private_block_distribution": dict(unmapped_blocks),
        "uid_validation": {
            "values_inspected": uid_total,
            "valid_values": uid_valid_count,
            "invalid_values": uid_invalid_count,
            "files_with_invalid_uid": len(files_with_invalid_uid),
            "invalid_uid_tags": invalid_uid_report,
        },
        "transfer_syntax_distribution": dict(transfer_syntax_counts),
        "sequence_max_depth_file_distribution": dict(sorted(sequence_depths.items())),
        "raw_identifiers_emitted": False,
        "raw_attribute_values_emitted": False,
        "private_creator_values_emitted": False,
        "private_tag_values_emitted": False,
        "raw_uid_values_emitted": False,
        "pixel_data_read": False,
        "pixel_decoding": False,
        "source_files_modified": False,
        "privacy_review": "REQUIRES_REVIEW",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AIME Mammo-MX B0 privacy/private creator audit v2."
    )
    parser.add_argument("--dicom-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    report = audit(args.dicom_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("AIME_PRIVACY_V2=COMPLETE")
    print(f"FILES_PARSED={report['files_parsed']}")
    print(f"PRIVATE_CREATORS={report['private_creator_reservation_elements']}")
    print(f"UNMAPPED_PRIVATE_FILES={report['files_with_unmapped_private_blocks']}")
    print(f"INVALID_UID_VALUES={report['uid_validation']['invalid_values']}")
    print(f"JSON_FILE={args.output}")
    print("RAW_VALUES_EXPORTED=FALSE")
    print("PIXEL_DATA_READ=FALSE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
