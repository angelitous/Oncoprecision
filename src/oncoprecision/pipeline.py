"""Integrated research-only acquisition and image characterization pipeline."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
import numpy as np
from oncoprecision import __version__
from oncoprecision.contracts import (
    ImageMetadata,
    ImageProfile,
    QCCheck,
    QCReport,
    QCStatus,
    QC_RULESET_VERSION,
)
from oncoprecision.dicom.reader import DicomImage, read_dicom
from oncoprecision.dicom.representations import (
    PixelRepresentation, derive_modality_representation, stored_representation,
)
from oncoprecision.domain.profile import profile_image
from oncoprecision.anatomy.roi_candidate import ROICandidate, generate_roi_candidate
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.governance.registry import DatasetRegistryStore
from oncoprecision.intake.engine import (
    DatasetIntakeResult,
    IntakeStatus,
    ProvenanceRecord,
    ingest_directory,
)
from oncoprecision.qc.engine import (
    build_qc_report,
    evaluate_image_array,
    evaluate_image_technical_qc,
)
from oncoprecision.qc.orchestrator import aggregate_stage_reports
from oncoprecision.scanner.characterization import (
    ScannerImageCharacterization, characterize_scanner,
)



class ProcessingDisposition(StrEnum):
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    QUARANTINED = "QUARANTINED"
    ABSTAINED = "ABSTAINED"
    PROCESSED = "PROCESSED"
    PROCESSED_WITH_REVIEW = "PROCESSED_WITH_REVIEW"


@dataclass(frozen=True)
class FileProcessingResult:
    file_sha256: str
    intake_status: str
    processing_status: ProcessingDisposition
    reason_codes: tuple[str, ...]
    patient_internal_id: str | None
    study_internal_id: str | None
    series_internal_id: str | None
    instance_internal_id: str | None
    image_internal_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_sha256": self.file_sha256,
            "intake_status": self.intake_status,
            "processing_status": self.processing_status.value,
            "reason_codes": list(self.reason_codes),
            "patient_internal_id": self.patient_internal_id,
            "study_internal_id": self.study_internal_id,
            "series_internal_id": self.series_internal_id,
            "instance_internal_id": self.instance_internal_id,
            "image_internal_id": self.image_internal_id,
        }


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _qc_reason_codes(report: QCReport) -> tuple[str, ...]:
    return tuple(sorted({
        check.rule_id or check.name
        for check in report.checks
        if check.status in (
            QCStatus.WARNING,
            QCStatus.REVIEW_REQUIRED,
            QCStatus.ABSTAIN,
        )
    }))


def _build_scanner_registry(
    images: list["StructuredImageOutput"],
) -> tuple[dict[str, Any], ...]:
    profiles: dict[str, dict[str, Any]] = {}
    for image in images:
        characterization = image.scanner_characterization.to_dict()
        profile_id = characterization["scanner_profile_id"]
        registry_key = (
            str(profile_id)
            if profile_id is not None
            else f"unresolved:{image.image_internal_id}"
        )
        profile = profiles.get(registry_key)
        if profile is None:
            profile = {
                "scanner_profile_id": profile_id,
                "identity_scope": characterization["identity_scope"],
                "manufacturer": characterization["manufacturer"],
                "manufacturer_model_name": characterization["manufacturer_model_name"],
                "software_versions": characterization["software_versions"],
                "detector_manufacturer_name": characterization["detector_manufacturer_name"],
                "detector_manufacturer_model_name": characterization["detector_manufacturer_model_name"],
                "detector_type": characterization["detector_type"],
                "detector_configuration": characterization["detector_configuration"],
                "facts": characterization["facts"],
                "image_internal_ids": [],
                "source_file_sha256s": [],
                "device_identity_verified": False,
                "physical_qa_record_linked": False,
                "limitations": characterization["limitations"],
            }
            profiles[registry_key] = profile
        profile["image_internal_ids"].append(image.image_internal_id)
        profile["source_file_sha256s"].append(image.source_file_sha256)

    return tuple(
        {
            **profile,
            "image_internal_ids": sorted(set(profile["image_internal_ids"])),
            "source_file_sha256s": sorted(set(profile["source_file_sha256s"])),
        }
        for _, profile in sorted(profiles.items())
    )


def _study_group_key(
    patient_internal_id: str | None,
    study_internal_id: str | None,
    file_sha256: str,
) -> tuple[str, str, str]:
    if study_internal_id is None:
        return (patient_internal_id or "", "", file_sha256)
    return (patient_internal_id or "", study_internal_id, "")


def _build_study_dossiers(
    intake: DatasetIntakeResult,
    dataset: DatasetRecord,
    file_results: list[FileProcessingResult],
    file_qc_reports: Mapping[str, QCReport],
    images: list["StructuredImageOutput"],
    scanner_registry: tuple[dict[str, Any], ...],
) -> tuple[dict[str, Any], ...]:
    results_by_hash = {item.file_sha256: item for item in file_results}
    images_by_hash = {item.source_file_sha256: item for item in images}
    groups: dict[tuple[str, str, str], list[Any]] = {}
    for entry in intake.manifest.entries:
        key = _study_group_key(
            entry.patient_internal_id,
            entry.study_internal_id,
            entry.file_sha256,
        )
        groups.setdefault(key, []).append(entry)

    dossiers: list[dict[str, Any]] = []
    for key, entries in sorted(groups.items()):
        patient_internal_id, study_internal_id, unlinked_digest = key
        dossier_seed = (
            f"{dataset.dataset_id}\x00{patient_internal_id}\x00"
            f"{study_internal_id}\x00{unlinked_digest}"
        )
        dossier_id = f"dossier-{hashlib.sha256(dossier_seed.encode('utf-8')).hexdigest()[:24]}"
        file_records = []
        reports = []
        for entry in sorted(entries, key=lambda item: item.file_sha256):
            result = results_by_hash.get(entry.file_sha256)
            file_records.append({
                "file_sha256": entry.file_sha256,
                "file_size_bytes": entry.file_size_bytes,
                "intake_status": entry.status.value,
                "intake_reason_codes": list(entry.reason_codes),
                "duplicate_count": entry.duplicate_count,
                "patient_internal_id": entry.patient_internal_id,
                "study_internal_id": entry.study_internal_id,
                "series_internal_id": entry.series_internal_id,
                "instance_internal_id": entry.instance_internal_id,
                "processing": None if result is None else result.to_dict(),
            })
            report = file_qc_reports.get(entry.file_sha256)
            if report is not None:
                reports.append(report)

        image_records = []
        for entry in sorted(entries, key=lambda item: item.file_sha256):
            image = images_by_hash.get(entry.file_sha256)
            if image is None:
                continue
            image_records.append({
                "image_internal_id": image.image_internal_id,
                "source_file_sha256": image.source_file_sha256,
                "representations": [
                    {
                        "representation_id": representation.representation_id,
                        "name": representation.name,
                        "input_representation_id": representation.input_representation_id,
                        "transform_name": representation.transform_name,
                        "algorithm_version": representation.algorithm_version,
                        "dtype": representation.dtype,
                        "shape": list(representation.shape),
                        "pixel_sha256": representation.pixel_sha256,
                        "parameters": representation.parameters,
                    }
                    for representation in (image.stored_pixels, image.modality_pixels)
                ],
                "image_profile": {
                    "shape": list(image.profile.shape),
                    "dtype": image.profile.dtype,
                    "minimum": image.profile.minimum,
                    "maximum": image.profile.maximum,
                    "mean": image.profile.mean,
                    "standard_deviation": image.profile.standard_deviation,
                    "percentiles": dict(image.profile.percentiles),
                    "pixel_spacing_mm": image.profile.pixel_spacing_mm,
                    "is_constant": image.profile.is_constant,
                    "clipping_potential": image.profile.clipping_potential,
                },
                "scanner_profile_id": image.scanner_characterization.scanner_profile_id,
                "scanner_characterization": image.scanner_characterization.to_dict(),
                "provenance": [
                    {
                        "source_file_sha256": item.source_file_sha256,
                        "source_instance_internal_id": item.source_instance_internal_id,
                        "source_pixel_sha256": item.source_pixel_sha256,
                        "representation_id": item.representation_id,
                        "transform_name": item.transform_name,
                        "algorithm_version": item.algorithm_version,
                        "parameters": item.parameters,
                    }
                    for item in image.provenance
                ],
                "qc": image.qc_report.to_dict(),
            })

        study_qc = aggregate_stage_reports(reports, "study_dossier")
        registry_ids = sorted({
            profile["scanner_profile_id"]
            for profile in scanner_registry
            if profile["scanner_profile_id"] is not None
            and any(
                image["scanner_profile_id"] == profile["scanner_profile_id"]
                for image in image_records
            )
        })
        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "dossier_id": dossier_id,
            "analysis_unit": "STUDY" if study_internal_id else "UNLINKED_INSTANCE",
            "dataset_id": dataset.dataset_id,
            "admission_status": dataset.admission_status.value,
            "governance": {
                "license_id": dataset.license_id,
                "academic_use": dataset.academic_use.value,
                "commercial_use": dataset.commercial_use.value,
                "consent_status": dataset.consent_status.value,
                "ethics_status": dataset.ethics_status.value,
                "deidentification_status": dataset.deidentification_status.value,
                "authorization_date": dataset.authorization_date,
                "authorization_evidence_available": bool(
                    dataset.authorization_evidence_reference
                ),
                "rights_holder_recorded": bool(dataset.rights_holder and dataset.rights_holder.strip()),
                "responsible_for_intake_recorded": bool(dataset.responsible_for_intake),
            },
            "patient_internal_id": patient_internal_id or None,
            "study_internal_id": study_internal_id or None,
            "source_manifest_sha256": intake.manifest.manifest_sha256,
            "source_content_sha256": intake.manifest.source_content_sha256,
            "source_files": file_records,
            "images": image_records,
            "scanner_profile_refs": registry_ids,
            "qc": study_qc.to_dict(),
            "processing_summary": dict(Counter(
                item["processing"]["processing_status"]
                for item in file_records
                if item["processing"] is not None
            )),
            "lineage": {
                "source_file_sha256s": sorted(
                    entry.file_sha256 for entry in entries
                ),
                "derived_pixel_sha256s": sorted({
                    representation["pixel_sha256"]
                    for image in image_records
                    for representation in image["representations"]
                }),
            },
            "software": {
                "oncoprecision_version": __version__,
                "qc_ruleset_version": QC_RULESET_VERSION,
                "dossier_schema_version": "1.0",
            },
            "limitations": [
                "Keyed pseudonyms preserve controlled linkage and are not anonymization.",
                "Scanner class metadata do not establish unique device identity or physical calibration.",
                "Image-level QC is technical and does not establish diagnostic image quality.",
                "Only explicitly supported 2D DICOM objects and successfully decoded representations are included.",
            ],
            "generated_utc": datetime.now(timezone.utc).isoformat(),
        }
        payload["dossier_sha256"] = _canonical_sha256({
            key: value for key, value in payload.items() if key != "generated_utc"
        })
        dossiers.append(payload)

    return tuple(dossiers)


def _build_intake_report(
    intake: DatasetIntakeResult,
    dataset: DatasetRecord,
    file_results: list[FileProcessingResult],
    images: list["StructuredImageOutput"],
    scanner_registry: tuple[dict[str, Any], ...],
    dossiers: tuple[dict[str, Any], ...],
    qc_report: QCReport,
) -> dict[str, Any]:
    reason_counts: Counter[str] = Counter()
    for item in file_results:
        reason_counts.update(item.reason_codes)
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "run_status": (
            "COMPLETED_WITH_ABSTENTIONS"
            if qc_report.status is QCStatus.ABSTAIN
            else "COMPLETED_WITH_REVIEW"
            if qc_report.status in (QCStatus.WARNING, QCStatus.REVIEW_REQUIRED)
            else "COMPLETED"
        ),
        "use": "research_only",
        "clinical_interpretation": False,
        "dataset_id": dataset.dataset_id,
        "admission_status": dataset.admission_status.value,
        "research_use_gate": intake.validation.license_gate,
        "source_manifest_sha256": intake.manifest.manifest_sha256,
        "source_content_sha256": intake.manifest.source_content_sha256,
        "file_count": intake.manifest.file_count,
        "unique_content_count": intake.manifest.unique_content_count,
        "duplicate_file_count": intake.validation.duplicate_file_count,
        "file_processing_status_counts": dict(Counter(
            item.processing_status.value for item in file_results
        )),
        "reason_code_counts": dict(sorted(reason_counts.items())),
        "aime_decoded_image_count": len(images),
        "scanner_class_count": sum(
            1 for profile in scanner_registry
            if profile["scanner_profile_id"] is not None
        ),
        "scanner_unresolved_image_count": sum(
            1 for profile in scanner_registry
            if profile["scanner_profile_id"] is None
        ),
        "study_dossier_count": len(dossiers),
        "qc": qc_report.to_dict(),
        "software": {
            "oncoprecision_version": __version__,
            "qc_ruleset_version": QC_RULESET_VERSION,
            "intake_manifest_schema_version": intake.manifest.schema_version,
        },
        "limitations": [
            "Rights and ethics values are declared registry evidence; the software does not authenticate external authorization documents.",
            "Pseudonymization does not establish anonymization or remove pixel-burned identifiers.",
            "The DICOM reader supports only its explicitly tested 2D mammography baseline.",
            "Technical QC is not diagnostic-quality assessment.",
            "Synthetic fixtures establish software behavior only, not cohort suitability or physical validation.",
        ],
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload["report_sha256"] = _canonical_sha256({
        key: value for key, value in payload.items() if key != "generated_utc"
    })
    return payload


@dataclass(frozen=True)
class ResearchImageResult:
    profile: ImageProfile | None
    roi_candidate: ROICandidate | None
    qc_report: QCReport

    def to_summary(self) -> dict:
        return {
            "use": "research_only",
            "clinical_interpretation": False,
            "profile": None if self.profile is None else {
                "shape": self.profile.shape, "dtype": self.profile.dtype,
                "minimum": self.profile.minimum, "maximum": self.profile.maximum,
                "mean": self.profile.mean,
                "standard_deviation": self.profile.standard_deviation,
                "percentiles": dict(self.profile.percentiles),
                "pixel_spacing_mm": self.profile.pixel_spacing_mm,
                "manufacturer": self.profile.manufacturer,
                "manufacturer_model_name": self.profile.manufacturer_model_name,
                "view_position": self.profile.view_position,
                "observed_dynamic_range": self.profile.observed_dynamic_range,
                "is_constant": self.profile.is_constant,
                "histogram_counts": self.profile.histogram_counts,
                "histogram_edges": self.profile.histogram_edges,
                "clipping_potential": self.profile.clipping_potential,
            },
            "roi": None if self.roi_candidate is None else {
                "threshold": self.roi_candidate.threshold,
                "component_count": self.roi_candidate.component_count,
                "area_fraction": self.roi_candidate.area_fraction,
                "touches_image_border": self.roi_candidate.touches_image_border,
                "review_required": True,
            },
            "qc": self.qc_report.to_dict(),
        }


@dataclass(frozen=True)
class StructuredImageOutput:
    image_internal_id: str
    source_file_sha256: str
    patient_internal_id: str | None
    study_internal_id: str | None
    series_internal_id: str | None
    stored_pixels: PixelRepresentation
    modality_pixels: PixelRepresentation
    profile: ImageProfile
    provenance: tuple[ProvenanceRecord, ...]
    scanner_characterization: ScannerImageCharacterization
    qc_report: QCReport
    dicom_metadata: ImageMetadata | None = None

    def to_dict(
        self,
        pixel_artifact_paths: Mapping[str, str] | None = None,
    ) -> dict:
        def representation_to_dict(representation: PixelRepresentation) -> dict:
            value = {
                "representation_id": representation.representation_id,
                "name": representation.name,
                "transform_name": representation.transform_name,
                "input_representation_id": representation.input_representation_id,
                "algorithm_version": representation.algorithm_version,
                "dtype": representation.dtype,
                "shape": representation.shape,
                "pixel_sha256": representation.pixel_sha256,
                "potentially_lossy": representation.potentially_lossy,
                "parameters": representation.parameters,
            }
            if pixel_artifact_paths is not None:
                relative_path = pixel_artifact_paths.get(representation.pixel_sha256)
                if relative_path is None:
                    raise ValueError(
                        "A pixel representation is missing from the persisted artifact index."
                    )
                value["artifact_relative_path"] = relative_path
            return value

        return {
            "image_internal_id": self.image_internal_id,
            "source_file_sha256": self.source_file_sha256,
            "patient_internal_id": self.patient_internal_id,
            "study_internal_id": self.study_internal_id,
            "series_internal_id": self.series_internal_id,
            "dicom_metadata": None if self.dicom_metadata is None else {
                "modality": self.dicom_metadata.modality,
                "sop_class_uid": self.dicom_metadata.sop_class_uid,
                "transfer_syntax_uid": self.dicom_metadata.transfer_syntax_uid,
                "view_position": self.dicom_metadata.view_position,
                "laterality": self.dicom_metadata.laterality,
                "rows": self.dicom_metadata.rows,
                "columns": self.dicom_metadata.columns,
                "bits_allocated": self.dicom_metadata.bits_allocated,
                "bits_stored": self.dicom_metadata.bits_stored,
                "high_bit": self.dicom_metadata.high_bit,
                "pixel_representation": self.dicom_metadata.pixel_representation,
                "samples_per_pixel": self.dicom_metadata.samples_per_pixel,
                "pixel_spacing_mm": self.dicom_metadata.pixel_spacing_mm,
                "imager_pixel_spacing_mm": self.dicom_metadata.imager_pixel_spacing_mm,
                "photometric_interpretation": self.dicom_metadata.photometric_interpretation,
                "pixel_padding_value": self.dicom_metadata.pixel_padding_value,
                "pixel_padding_range_limit": self.dicom_metadata.pixel_padding_range_limit,
                "rescale_slope": self.dicom_metadata.rescale_slope,
                "rescale_intercept": self.dicom_metadata.rescale_intercept,
                "modality_lut_present": self.dicom_metadata.modality_lut_present,
            },
            "representations": [
                representation_to_dict(self.stored_pixels),
                representation_to_dict(self.modality_pixels),
            ],
            "image_profile": {
                "shape": self.profile.shape, "dtype": self.profile.dtype,
                "minimum": self.profile.minimum, "maximum": self.profile.maximum,
                "mean": self.profile.mean, "standard_deviation": self.profile.standard_deviation,
                "observed_dynamic_range": self.profile.observed_dynamic_range,
                "is_constant": self.profile.is_constant,
                "percentiles": dict(self.profile.percentiles),
                "histogram_counts": self.profile.histogram_counts,
                "histogram_edges": self.profile.histogram_edges,
                "pixel_spacing_mm": self.profile.pixel_spacing_mm,
                "clipping_potential": self.profile.clipping_potential,
                "lower_code_value_fraction": self.profile.lower_code_value_fraction,
                "upper_code_value_fraction": self.profile.upper_code_value_fraction,
                "manufacturer": self.profile.manufacturer,
                "manufacturer_model_name": self.profile.manufacturer_model_name,
                "view_position": self.profile.view_position,
                "image_type": self.profile.image_type,
            },
            "scanner_characterization": self.scanner_characterization.to_dict(),
            "provenance": [
                {"source_file_sha256": item.source_file_sha256,
                 "source_instance_internal_id": item.source_instance_internal_id,
                 "source_pixel_sha256": item.source_pixel_sha256,
                 "representation_id": item.representation_id,
                 "transform_name": item.transform_name,
                 "algorithm_version": item.algorithm_version,
                 "parameters": item.parameters}
                for item in self.provenance
            ],
            "qc": self.qc_report.to_dict(),
        }


@dataclass(frozen=True)
class DatasetResearchOutput:
    manifest: dict
    governance: dict
    validation: dict
    images: tuple[StructuredImageOutput, ...]
    file_processing_results: tuple[FileProcessingResult, ...]
    scanner_registry: tuple[dict[str, Any], ...]
    study_dossiers: tuple[dict[str, Any], ...]
    intake_report: dict[str, Any]
    qc_report: QCReport

    def to_dict(
        self,
        pixel_artifact_paths: Mapping[str, str] | None = None,
    ) -> dict:
        return {
            "use": "research_only",
            "clinical_interpretation": False,
            "manifest": self.manifest,
            "governance": self.governance,
            "dataset_validation": self.validation,
            "file_processing_results": [
                item.to_dict() for item in self.file_processing_results
            ],
            "scanner_registry": list(self.scanner_registry),
            "study_dossiers": [
                {
                    "dossier_id": dossier["dossier_id"],
                    "dossier_sha256": dossier["dossier_sha256"],
                    "analysis_unit": dossier["analysis_unit"],
                    "source_file_count": len(dossier["source_files"]),
                    "image_count": len(dossier["images"]),
                    "qc_status": dossier["qc"]["status"],
                }
                for dossier in self.study_dossiers
            ],
            "intake_report": self.intake_report,
            "images": [
                image.to_dict(pixel_artifact_paths)
                for image in self.images
            ],
            "qc": self.qc_report.to_dict(),
        }


def _dicom_qc(dicom: DicomImage) -> QCReport:
    metadata = dicom.metadata
    checks = [
        QCCheck("supported_2d_sop_class", QCStatus.PASS,
                "Recognized 2D digital mammography SOP Class.",
                {"sop_class_uid": metadata.sop_class_uid}),
        QCCheck("single_frame", QCStatus.PASS,
                "Single-frame object accepted.", {"number_of_frames": metadata.number_of_frames}),
        QCCheck("pixel_encoding", QCStatus.PASS, "Pixel encoding passed reader validation.",
                {"bits_allocated": metadata.bits_allocated, "bits_stored": metadata.bits_stored,
                 "pixel_representation": metadata.pixel_representation}),
    ]
    if metadata.pixel_spacing_mm is None:
        checks.append(QCCheck("pixel_spacing", QCStatus.WARNING,
                              "PixelSpacing is absent or invalid; physical measurements are prohibited."))
    if metadata.photometric_interpretation == "MONOCHROME1":
        checks.append(QCCheck("photometric_interpretation", QCStatus.WARNING,
                              "MONOCHROME1 retained; no automatic inversion was applied."))
    if metadata.burned_in_annotation not in ("NO",):
        checks.append(QCCheck("burned_in_annotation", QCStatus.REVIEW_REQUIRED,
                              "Pixel-level annotation status is not established.",
                              {"tag_value": metadata.burned_in_annotation}))
    return build_qc_report("aime_dicom_metadata", checks)


def analyze_pixels(pixels: np.ndarray, metadata: ImageMetadata,
                   foreground_polarity: str) -> ResearchImageResult:
    image = np.asarray(pixels)
    input_qc = evaluate_image_array(image, metadata.pixel_spacing_mm)
    if input_qc.status == QCStatus.ABSTAIN:
        return ResearchImageResult(None, None, input_qc)
    profile = profile_image(image, metadata)
    roi = generate_roi_candidate(image, foreground_polarity)
    final_qc = aggregate_stage_reports([input_qc, roi.qc_report])
    return ResearchImageResult(profile, roi, final_qc)


def analyze_dicom_file(path: str | Path,
                       foreground_polarity: str) -> ResearchImageResult:
    dicom = read_dicom(path, require_mammography=True)
    result = analyze_pixels(dicom.pixels, dicom.metadata, foreground_polarity)
    return ResearchImageResult(
        result.profile, result.roi_candidate,
        aggregate_stage_reports([_dicom_qc(dicom), result.qc_report]),
    )


def analyze_dataset_directory(
    input_dir: str | Path,
    dataset: DatasetRecord,
    identity_key: bytes,
    registry_path: str | Path,
    *,
    patient_identity_overrides_by_sha256: Mapping[str, str] | None = None,
) -> DatasetResearchOutput:
    """Local dataset → rights gate → AIME → scanner/QC → per-study dossier."""
    registry_store = DatasetRegistryStore(registry_path)
    registry = registry_store.register(dataset)
    registry_store.save(registry)
    intake: DatasetIntakeResult = ingest_directory(
        input_dir,
        dataset,
        identity_key,
        patient_identity_overrides_by_sha256=patient_identity_overrides_by_sha256,
    )
    images: list[StructuredImageOutput] = []
    file_results: list[FileProcessingResult] = []
    stage_reports: list[QCReport] = []
    file_qc_reports: dict[str, QCReport] = {}
    rights_gate_report: QCReport | None = None

    # P1 inventories and hashes source files before any pixel decoding. Only an
    # explicitly ACCEPTED governance record can enter AIME.
    if intake.validation.license_gate != "PASS":
        gate_reason = (
            "RIGHTS_REJECTED"
            if dataset.admission_status.value == "REJECTED"
            else "RIGHTS_REVIEW_REQUIRED"
        )
        gate_report = build_qc_report("dataset_research_use_gate", [
            QCCheck(
                "academic_research_rights",
                QCStatus.ABSTAIN,
                "AIME pixel processing was not run because complete rights, ethics, consent and privacy evidence is absent or denied.",
                {
                    "admission_status": dataset.admission_status.value,
                    "license_gate": intake.validation.license_gate,
                    "aime_images_processed": 0,
                },
            ),
            QCCheck(
                "governance_manifest_retained",
                QCStatus.PASS,
                "P1 retained the content-hash manifest and privacy-minimized governance report; this is not authorization for research image processing.",
                {
                    "file_count": intake.manifest.file_count,
                    "unique_content_count": intake.manifest.unique_content_count,
                    "manifest_sha256": intake.manifest.manifest_sha256,
                },
            ),
        ])
        rights_gate_report = gate_report
        stage_reports.append(gate_report)
        for entry in intake.manifest.entries:
            result = FileProcessingResult(
                file_sha256=entry.file_sha256,
                intake_status=entry.status.value,
                processing_status=ProcessingDisposition.NOT_ATTEMPTED,
                reason_codes=(gate_reason,),
                patient_internal_id=entry.patient_internal_id,
                study_internal_id=entry.study_internal_id,
                series_internal_id=entry.series_internal_id,
                instance_internal_id=entry.instance_internal_id,
            )
            file_results.append(result)
            file_qc_reports[entry.file_sha256] = gate_report
    else:
        for entry in intake.manifest.entries:
            if entry.status is not IntakeStatus.VALID or entry.file_sha256 not in intake.paths_by_sha256:
                report = build_qc_report("intake_file", [
                    QCCheck(
                        "intake_status",
                        QCStatus.REVIEW_REQUIRED,
                        "File was retained in the manifest but not sent to 2D AIME.",
                        {
                            "file_sha256": entry.file_sha256,
                            "intake_status": entry.status.value,
                            "reason_codes": entry.reason_codes,
                        },
                    ),
                ])
                stage_reports.append(report)
                file_qc_reports[entry.file_sha256] = report
                file_results.append(FileProcessingResult(
                    file_sha256=entry.file_sha256,
                    intake_status=entry.status.value,
                    processing_status=ProcessingDisposition.QUARANTINED,
                    reason_codes=entry.reason_codes or ("INTAKE_NOT_VALID",),
                    patient_internal_id=entry.patient_internal_id,
                    study_internal_id=entry.study_internal_id,
                    series_internal_id=entry.series_internal_id,
                    instance_internal_id=entry.instance_internal_id,
                ))
                continue

            try:
                dicom = read_dicom(intake.paths_by_sha256[entry.file_sha256])
            except (OSError, ValueError) as exc:
                error_code = getattr(exc, "code", "AIME_READ_FAILED")
                if (
                    not isinstance(error_code, str)
                    or not error_code
                    or any(character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for character in error_code)
                ):
                    error_code = "AIME_READ_FAILED"
                report = build_qc_report("aime_decode", [
                    QCCheck(
                        "dicom_decode",
                        QCStatus.ABSTAIN,
                        "AIME rejected this object during DICOM validation or pixel decoding.",
                        {"reason_code": error_code, "file_sha256": entry.file_sha256},
                        rule_id="aime_dicom_decode",
                    ),
                ])
                stage_reports.append(report)
                file_qc_reports[entry.file_sha256] = report
                file_results.append(FileProcessingResult(
                    file_sha256=entry.file_sha256,
                    intake_status=entry.status.value,
                    processing_status=ProcessingDisposition.ABSTAINED,
                    reason_codes=(error_code,),
                    patient_internal_id=entry.patient_internal_id,
                    study_internal_id=entry.study_internal_id,
                    series_internal_id=entry.series_internal_id,
                    instance_internal_id=entry.instance_internal_id,
                ))
                continue

            array_qc = evaluate_image_array(
                dicom.pixels,
                dicom.metadata.pixel_spacing_mm,
            )
            metadata_qc = _dicom_qc(dicom)
            if array_qc.status is QCStatus.ABSTAIN:
                report = aggregate_stage_reports(
                    [metadata_qc, array_qc],
                    "aime_image",
                )
                stage_reports.append(report)
                file_qc_reports[entry.file_sha256] = report
                file_results.append(FileProcessingResult(
                    file_sha256=entry.file_sha256,
                    intake_status=entry.status.value,
                    processing_status=ProcessingDisposition.ABSTAINED,
                    reason_codes=_qc_reason_codes(report),
                    patient_internal_id=entry.patient_internal_id,
                    study_internal_id=entry.study_internal_id,
                    series_internal_id=entry.series_internal_id,
                    instance_internal_id=entry.instance_internal_id,
                ))
                continue

            profile = profile_image(dicom.pixels, dicom.metadata)
            technical_qc = evaluate_image_technical_qc(
                dicom.pixels,
                dicom.metadata,
                profile,
            )
            scanner_characterization = characterize_scanner(dicom.metadata)
            report = aggregate_stage_reports(
                [metadata_qc, technical_qc, scanner_characterization.qc_report],
                "aime_image",
            )
            if report.status is QCStatus.ABSTAIN:
                stage_reports.append(report)
                file_qc_reports[entry.file_sha256] = report
                file_results.append(FileProcessingResult(
                    file_sha256=entry.file_sha256,
                    intake_status=entry.status.value,
                    processing_status=ProcessingDisposition.ABSTAINED,
                    reason_codes=_qc_reason_codes(report),
                    patient_internal_id=entry.patient_internal_id,
                    study_internal_id=entry.study_internal_id,
                    series_internal_id=entry.series_internal_id,
                    instance_internal_id=entry.instance_internal_id,
                ))
                continue

            stored = stored_representation(dicom)
            modality = derive_modality_representation(dicom)
            provenance = (
                ProvenanceRecord(
                    source_file_sha256=dicom.source_file_sha256,
                    source_instance_internal_id=entry.instance_internal_id or "UNKNOWN",
                    source_pixel_sha256=stored.pixel_sha256,
                    representation_id=stored.representation_id,
                    transform_name=stored.transform_name,
                    algorithm_version=stored.algorithm_version,
                    parameters={
                        "transfer_syntax_uid": dicom.metadata.transfer_syntax_uid
                    },
                ),
                ProvenanceRecord(
                    source_file_sha256=dicom.source_file_sha256,
                    source_instance_internal_id=entry.instance_internal_id or "UNKNOWN",
                    source_pixel_sha256=stored.pixel_sha256,
                    representation_id=modality.representation_id,
                    transform_name=modality.transform_name,
                    algorithm_version=modality.algorithm_version,
                    parameters=modality.parameters,
                ),
            )
            images.append(StructuredImageOutput(
                image_internal_id=entry.instance_internal_id or "UNKNOWN",
                source_file_sha256=dicom.source_file_sha256,
                patient_internal_id=entry.patient_internal_id,
                study_internal_id=entry.study_internal_id,
                series_internal_id=entry.series_internal_id,
                stored_pixels=stored,
                modality_pixels=modality,
                profile=profile,
                provenance=provenance,
                scanner_characterization=scanner_characterization,
                qc_report=report,
                dicom_metadata=dicom.metadata,
            ))
            stage_reports.append(report)
            file_qc_reports[entry.file_sha256] = report
            disposition = (
                ProcessingDisposition.PROCESSED
                if report.status is QCStatus.PASS
                else ProcessingDisposition.PROCESSED_WITH_REVIEW
            )
            file_results.append(FileProcessingResult(
                file_sha256=entry.file_sha256,
                intake_status=entry.status.value,
                processing_status=disposition,
                reason_codes=_qc_reason_codes(report),
                patient_internal_id=entry.patient_internal_id,
                study_internal_id=entry.study_internal_id,
                series_internal_id=entry.series_internal_id,
                instance_internal_id=entry.instance_internal_id,
                image_internal_id=entry.instance_internal_id or "UNKNOWN",
            ))

    if rights_gate_report is not None:
        # Preserve the named governance gate checks at the top level so callers
        # can distinguish a rights denial/review from a generic pipeline summary.
        final_qc = rights_gate_report
    else:
        if not stage_reports:
            stage_reports.append(build_qc_report("dataset_pipeline", [
                QCCheck(
                    "processable_images",
                    QCStatus.ABSTAIN,
                    "No supported 2D mammography instances were found.",
                )
            ]))
        final_qc = aggregate_stage_reports(stage_reports, "dataset_pipeline")
        if intake.governance.status is QCStatus.REVIEW_REQUIRED:
            final_qc = aggregate_stage_reports(
                [final_qc, intake_status_report(intake)],
                "dataset_pipeline",
            )

    scanner_registry = _build_scanner_registry(images)
    dossiers = _build_study_dossiers(
        intake,
        dataset,
        file_results,
        file_qc_reports,
        images,
        scanner_registry,
    )
    intake_report = _build_intake_report(
        intake,
        dataset,
        file_results,
        images,
        scanner_registry,
        dossiers,
        final_qc,
    )
    return DatasetResearchOutput(
        manifest=intake.manifest.to_dict(),
        governance=intake.governance.to_dict(),
        validation=intake.validation.to_dict(),
        images=tuple(images),
        file_processing_results=tuple(file_results),
        scanner_registry=scanner_registry,
        study_dossiers=dossiers,
        intake_report=intake_report,
        qc_report=final_qc,
    )


def intake_status_report(intake: DatasetIntakeResult) -> QCReport:
    return build_qc_report("governance", [
        QCCheck("deidentification_review", QCStatus.REVIEW_REQUIRED,
                "Pseudonymization does not establish DICOM or pixel-level de-identification.",
                {"deidentification_verified": False,
                 "private_tag_files": intake.governance.private_tag_files,
                 "burned_in_annotation_unknown": intake.governance.burned_in_annotation_unknown}),
    ])
