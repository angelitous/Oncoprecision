"""Evidence-bounded scanner-class and acquisition characterization.

This module records DICOM-declared facts. It does not estimate X-ray spectra,
detector performance, image quality, radiation dose, or a unique device identity.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any

from oncoprecision.contracts import ImageMetadata, QCCheck, QCReport, QCStatus
from oncoprecision.qc.engine import build_qc_report


@dataclass(frozen=True)
class AcquisitionFact:
    keyword: str
    tag: str
    value: Any
    unit: str | None
    evidence_type: str = "DICOM_DECLARED"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["value"] = _json_safe(result["value"])
        return result


@dataclass(frozen=True)
class ScannerImageCharacterization:
    schema_version: str
    scanner_profile_id: str | None
    identity_scope: str
    manufacturer: str | None
    manufacturer_model_name: str | None
    software_versions: tuple[str, ...]
    detector_manufacturer_name: str | None
    detector_manufacturer_model_name: str | None
    detector_type: str | None
    detector_configuration: str | None
    observed_fact_count: int
    facts: tuple[AcquisitionFact, ...]
    device_identity_verified: bool
    physical_qa_record_linked: bool
    qc_report: QCReport
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scanner_profile_id": self.scanner_profile_id,
            "identity_scope": self.identity_scope,
            "manufacturer": self.manufacturer,
            "manufacturer_model_name": self.manufacturer_model_name,
            "software_versions": list(self.software_versions),
            "detector_manufacturer_name": self.detector_manufacturer_name,
            "detector_manufacturer_model_name": self.detector_manufacturer_model_name,
            "detector_type": self.detector_type,
            "detector_configuration": self.detector_configuration,
            "observed_fact_count": self.observed_fact_count,
            "facts": [fact.to_dict() for fact in self.facts],
            "device_identity_verified": self.device_identity_verified,
            "physical_qa_record_linked": self.physical_qa_record_linked,
            "qc": self.qc_report.to_dict(),
            "limitations": list(self.limitations),
        }


def _json_safe(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


def _normalize_signature_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = " ".join(value.strip().casefold().split())
    return normalized or None


def _build_facts(metadata: ImageMetadata) -> tuple[AcquisitionFact, ...]:
    candidates: tuple[tuple[str, Any, str, str | None], ...] = (
        ("manufacturer", metadata.manufacturer, "(0008,0070)", None),
        ("manufacturer_model_name", metadata.manufacturer_model_name, "(0008,1090)", None),
        ("software_versions", metadata.software_versions, "(0018,1020)", None),
        ("detector_manufacturer_name", metadata.detector_manufacturer_name, "(0018,702A)", None),
        ("detector_manufacturer_model_name", metadata.detector_manufacturer_model_name, "(0018,702B)", None),
        ("detector_type", metadata.detector_type, "(0018,7004)", None),
        ("detector_configuration", metadata.detector_configuration, "(0018,7005)", None),
        ("detector_mode", metadata.detector_mode, "(0018,7008)", None),
        ("detector_conditions_nominal_flag", metadata.detector_conditions_nominal_flag, "(0018,7000)", None),
        ("detector_temperature", metadata.detector_temperature_c, "(0018,7001)", "°C"),
        ("detector_binning", metadata.detector_binning, "(0018,701A)", "detectors per pixel (row, column)"),
        ("positioner_type", metadata.positioner_type, "(0018,1508)", None),
        ("distance_source_to_detector", metadata.distance_source_to_detector_mm, "(0018,1110)", "mm"),
        ("distance_source_to_patient", metadata.distance_source_to_patient_mm, "(0018,1111)", "mm"),
        ("positioner_primary_angle", metadata.positioner_primary_angle_deg, "(0018,1510)", "degrees"),
        ("positioner_primary_angle_direction", metadata.positioner_primary_angle_direction, "(0018,9559)", None),
        ("positioner_secondary_angle", metadata.positioner_secondary_angle_deg, "(0018,1511)", "degrees"),
        ("detector_primary_angle", metadata.detector_primary_angle_deg, "(0018,1530)", "degrees"),
        ("detector_secondary_angle", metadata.detector_secondary_angle_deg, "(0018,1531)", "degrees"),
        ("view_code", None if metadata.view_code_value is None else {
            "value": metadata.view_code_value,
            "scheme": metadata.view_code_scheme,
            "meaning": metadata.view_code_meaning,
        }, "(0054,0220)", None),
        ("view_modifier_codes", metadata.view_modifier_codes, "(0054,0222)", None),
        ("image_laterality", metadata.laterality, "(0020,0062)", None),
        ("partial_view", metadata.partial_view, "(0028,1350)", None),
        ("breast_implant_present", metadata.breast_implant_present, "(0028,1300)", None),
        ("pixel_spacing", metadata.pixel_spacing_mm, "(0028,0030)", "mm per pixel (row, column)"),
        ("imager_pixel_spacing", metadata.imager_pixel_spacing_mm, "(0018,1164)", "mm per pixel (row, column)"),
        ("body_part_thickness", metadata.body_part_thickness_mm, "(0018,11A0)", "mm"),
        ("compression_force", metadata.compression_force_n, "(0018,11A2)", "N"),
        ("compression_pressure", metadata.compression_pressure_kpa, "(0018,11A3)", "kPa"),
        ("compression_contact_area", metadata.compression_contact_area_mm2, "(0018,11A5)", "mm²"),
        ("kvp", metadata.kvp, "(0018,0060)", "kV"),
        ("xray_tube_current", metadata.xray_tube_current_ma, "(0018,1151)", "mA"),
        ("xray_tube_current_microampere", metadata.xray_tube_current_ua, "(0018,8151)", "µA"),
        ("exposure_time", metadata.exposure_time_ms, "(0018,1150)", "ms"),
        ("exposure_time_microsecond", metadata.exposure_time_us, "(0018,8150)", "µs"),
        ("exposure", metadata.exposure_mas, "(0018,1152)", "mAs"),
        ("exposure_microampere_second", metadata.exposure_uas, "(0018,1153)", "µAs"),
        ("exposure_control_mode", metadata.exposure_control_mode, "(0018,7060)", None),
        ("exposure_status", metadata.exposure_status, "(0018,7064)", None),
        ("focal_spots", metadata.focal_spots_mm, "(0018,1190)", "mm"),
        ("anode_target_material", metadata.anode_target_material, "(0018,1191)", None),
        ("filter_type", metadata.filter_type, "(0018,1160)", None),
        ("filter_materials", metadata.filter_materials, "(0018,7050)", None),
        ("exposure_index", metadata.exposure_index, "(0018,1411)", "IEC 62494-1 scaled index"),
        ("target_exposure_index", metadata.target_exposure_index, "(0018,1412)", "IEC 62494-1 scaled index"),
        ("deviation_index", metadata.deviation_index, "(0018,1413)", "dimensionless"),
    )
    facts = []
    for keyword, value, tag, unit in candidates:
        if value is None or value == () or value == "":
            continue
        facts.append(AcquisitionFact(keyword=keyword, tag=tag, value=value, unit=unit))
    return tuple(facts)


def characterize_scanner(metadata: ImageMetadata) -> ScannerImageCharacterization:
    """Create a deterministic scanner-class fingerprint and a per-image fact record.

    Manufacturer + model are required for a scanner-class signature. Software and
    detector descriptors refine the signature but do not make it a unique device ID.
    Per-exposure metadata are deliberately excluded from the signature.
    """
    signature_fields = {
        "manufacturer": _normalize_signature_text(metadata.manufacturer),
        "manufacturer_model_name": _normalize_signature_text(metadata.manufacturer_model_name),
        "software_versions": tuple(
            normalized for item in metadata.software_versions
            if (normalized := _normalize_signature_text(item)) is not None
        ),
        "detector_manufacturer_name": _normalize_signature_text(metadata.detector_manufacturer_name),
        "detector_manufacturer_model_name": _normalize_signature_text(metadata.detector_manufacturer_model_name),
        "detector_type": _normalize_signature_text(metadata.detector_type),
        "detector_configuration": _normalize_signature_text(metadata.detector_configuration),
    }
    scanner_profile_id: str | None = None
    identity_scope = "UNRESOLVED"
    if signature_fields["manufacturer"] and signature_fields["manufacturer_model_name"]:
        canonical = json.dumps(signature_fields, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        scanner_profile_id = f"scanner-class-v1:{digest[:20]}"
        identity_scope = "MANUFACTURER_MODEL_SOFTWARE_DETECTOR_CLASS"

    facts = _build_facts(metadata)
    checks = [
        QCCheck(
            "scanner_class_signature",
            QCStatus.PASS if scanner_profile_id else QCStatus.REVIEW_REQUIRED,
            "Manufacturer/model class signature created; this is not a unique device identity."
            if scanner_profile_id else
            "Manufacturer and model are both required for a scanner-class signature.",
            {"scanner_profile_id_available": scanner_profile_id is not None,
             "identity_scope": identity_scope},
        ),
        QCCheck(
            "acquisition_metadata_observed",
            QCStatus.PASS if len(facts) > 0 else QCStatus.WARNING,
            "DICOM-declared acquisition facts were recorded."
            if facts else "No scanner/acquisition metadata fields were available.",
            {"observed_fact_count": len(facts)},
        ),
        QCCheck(
            "detector_conditions_nominal",
            QCStatus.REVIEW_REQUIRED if metadata.detector_conditions_nominal_flag == "NO"
            else QCStatus.PASS if metadata.detector_conditions_nominal_flag == "YES"
            else QCStatus.WARNING,
            "DICOM declares detector conditions non-nominal."
            if metadata.detector_conditions_nominal_flag == "NO"
            else "DICOM declares nominal detector conditions."
            if metadata.detector_conditions_nominal_flag == "YES"
            else "Detector nominal-condition flag is absent or unknown.",
            {"declared_value": metadata.detector_conditions_nominal_flag},
        ),
        QCCheck(
            "phantom_equipment_qa_evidence",
            QCStatus.REVIEW_REQUIRED,
            "No independent phantom/equipment QA record is linked; DICOM metadata do not establish physical performance.",
            {"qa_record_linked": False},
        ),
    ]
    limitations = (
        "The profile identifies a manufacturer/model/software/detector class, not a unique physical scanner.",
        "Device serial numbers, detector IDs and free-text equipment descriptions are intentionally excluded.",
        "Optional DICOM acquisition attributes that are absent remain unknown; they are not replaced with defaults.",
        "Declared DICOM values are not independent measurements of kVp, compression accuracy, filtration, dose or detector response.",
        "Beam spectrum, half-value layer, MTF, DQE, AEC accuracy and detector calibration require dedicated measurements or qualified records.",
        "No phantom or equipment QA measurement is inferred from a clinical image.",
    )
    return ScannerImageCharacterization(
        schema_version="1.0",
        scanner_profile_id=scanner_profile_id,
        identity_scope=identity_scope,
        manufacturer=metadata.manufacturer,
        manufacturer_model_name=metadata.manufacturer_model_name,
        software_versions=metadata.software_versions,
        detector_manufacturer_name=metadata.detector_manufacturer_name,
        detector_manufacturer_model_name=metadata.detector_manufacturer_model_name,
        detector_type=metadata.detector_type,
        detector_configuration=metadata.detector_configuration,
        observed_fact_count=len(facts),
        facts=facts,
        device_identity_verified=False,
        physical_qa_record_linked=False,
        qc_report=build_qc_report("scanner_characterization", checks),
        limitations=limitations,
    )
