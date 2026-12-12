"""Integrated research-only acquisition and image characterization pipeline."""
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
import numpy as np
from oncoprecision.contracts import ImageMetadata, ImageProfile, QCCheck, QCReport, QCStatus
from oncoprecision.dicom.reader import DicomImage, read_dicom
from oncoprecision.dicom.representations import (
    PixelRepresentation, derive_modality_representation, stored_representation,
)
from oncoprecision.domain.profile import profile_image
from oncoprecision.anatomy.roi_candidate import ROICandidate, generate_roi_candidate
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.governance.registry import DatasetRegistryStore
from oncoprecision.intake.engine import DatasetIntakeResult, IntakeStatus, ProvenanceRecord, ingest_directory
from oncoprecision.qc.engine import build_qc_report, evaluate_image_array
from oncoprecision.qc.orchestrator import aggregate_stage_reports
from oncoprecision.scanner.characterization import (
    ScannerImageCharacterization, characterize_scanner,
)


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
    stored_pixels: PixelRepresentation
    modality_pixels: PixelRepresentation
    profile: ImageProfile
    provenance: tuple[ProvenanceRecord, ...]
    scanner_characterization: ScannerImageCharacterization
    qc_report: QCReport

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


def analyze_dataset_directory(input_dir: str | Path, dataset: DatasetRecord,
                              identity_key: bytes, registry_path: str | Path) -> DatasetResearchOutput:
    """Dataset → intake/governance → AIME decode → profile → provenance → QC."""
    registry_store = DatasetRegistryStore(registry_path)
    registry = registry_store.register(dataset)
    registry_store.save(registry)
    intake: DatasetIntakeResult = ingest_directory(input_dir, dataset, identity_key)
    images: list[StructuredImageOutput] = []
    stage_reports: list[QCReport] = []

    # P1 may inventory, hash and pseudonymize the incoming files so governance
    # can produce an auditable manifest. AIME pixel decoding and all downstream
    # research analysis are strictly blocked until academic use rights pass.
    if intake.validation.license_gate != "PASS":
        gate_report = build_qc_report("dataset_research_use_gate", [
            QCCheck(
                "academic_research_rights",
                QCStatus.ABSTAIN,
                "AIME pixel processing was not run because dataset academic-use rights are not fully verified.",
                {
                    "license_gate": intake.validation.license_gate,
                    "academic_use": intake.validation.academic_use,
                    "license_reference_present": bool(
                        isinstance(dataset.license_reference, str)
                        and dataset.license_reference.strip()
                    ),
                    "dataset_validation_status": dataset.validation_status.value,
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
        return DatasetResearchOutput(
            manifest=intake.manifest.to_dict(),
            governance=intake.governance.to_dict(),
            validation=intake.validation.to_dict(),
            images=(),
            qc_report=gate_report,
        )

    for entry in intake.manifest.entries:
        if entry.status is not IntakeStatus.VALID or entry.file_sha256 not in intake.paths_by_sha256:
            stage_reports.append(build_qc_report("intake_file", [
                QCCheck("intake_status", QCStatus.REVIEW_REQUIRED,
                        "File was retained in the manifest but not sent to 2D AIME.",
                        {"file_sha256": entry.file_sha256, "status": entry.status.value,
                         "reason_codes": entry.reason_codes}),
            ]))
            continue
        try:
            dicom = read_dicom(intake.paths_by_sha256[entry.file_sha256])
        except (OSError, ValueError) as exc:
            stage_reports.append(build_qc_report("aime_decode", [
                QCCheck("dicom_decode", QCStatus.ABSTAIN,
                        "AIME rejected the image during DICOM validation/decoding.",
                        {"error_type": type(exc).__name__}),
            ]))
            continue

        array_qc = evaluate_image_array(dicom.pixels, dicom.metadata.pixel_spacing_mm)
        metadata_qc = _dicom_qc(dicom)
        if array_qc.status is QCStatus.ABSTAIN:
            stage_reports.append(aggregate_stage_reports([metadata_qc, array_qc], "aime_image"))
            continue
        stored = stored_representation(dicom)
        modality = derive_modality_representation(dicom)
        profile = profile_image(dicom.pixels, dicom.metadata)
        scanner_characterization = characterize_scanner(dicom.metadata)
        provenance = (
            ProvenanceRecord(
                source_file_sha256=dicom.source_file_sha256,
                source_instance_internal_id=entry.instance_internal_id or "UNKNOWN",
                source_pixel_sha256=stored.pixel_sha256,
                representation_id=stored.representation_id,
                transform_name=stored.transform_name,
                algorithm_version=stored.algorithm_version,
                parameters={"transfer_syntax_uid": dicom.metadata.transfer_syntax_uid},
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
        qc = aggregate_stage_reports([metadata_qc, array_qc], "aime_image")
        images.append(StructuredImageOutput(
            image_internal_id=entry.instance_internal_id or "UNKNOWN",
            source_file_sha256=dicom.source_file_sha256,
            stored_pixels=stored, modality_pixels=modality,
            profile=profile, provenance=provenance,
            scanner_characterization=scanner_characterization, qc_report=qc,
        ))
        stage_reports.append(qc)

    if not stage_reports:
        stage_reports.append(build_qc_report("dataset_pipeline", [
            QCCheck("processable_images", QCStatus.ABSTAIN, "No supported 2D mammography instances were found.")
        ]))
    final_qc = aggregate_stage_reports(stage_reports, "dataset_pipeline")
    if intake.governance.status is QCStatus.REVIEW_REQUIRED:
        final_qc = aggregate_stage_reports([
            final_qc,
            intake_status_report(intake),
        ], "dataset_pipeline")
    return DatasetResearchOutput(
        manifest=intake.manifest.to_dict(),
        governance=intake.governance.to_dict(),
        validation=intake.validation.to_dict(),
        images=tuple(images),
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
