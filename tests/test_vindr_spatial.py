from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.vindr_mammo import audit_vindr_mammo
from oncoprecision.datasets.spatial import validate_spatial_manifest_dict
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.datasets.vindr_spatial import (
    REVIEW_COLUMNS,
    VinDrSpatialAdmissionError,
    build_canonical_manifest,
    _coordinate_evidence,
    _hmac,
    _negative_policy,
    _token_mapping,
    _transform_box,
)


KEY = b"synthetic-only-provider-linkage-test-key-0001"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_patient_group_mapping_accepts_only_complete_custodian_opaque_tokens(tmp_path):
    study_a = "a" * 32
    study_b = "b" * 32
    map_path = tmp_path / "tokens.local.csv"
    _write_csv(
        map_path,
        ["study_id", "provider_patient_group_token"],
        [
            {"study_id": study_a, "provider_patient_group_token": "opaque_group_000001"},
            {"study_id": study_b, "provider_patient_group_token": "opaque_group_000001"},
        ],
    )
    attestation_path = tmp_path / "linkage.local.json"
    attestation = {
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "token_source": "SOURCE_DATA_CUSTODIAN",
        "token_type": "NONREVERSIBLE_PSEUDONYMOUS_PATIENT_GROUP_TOKEN",
        "generated_by_source_custodian": True,
        "no_direct_patient_identifiers_shared": True,
        "no_reidentification_attempted": True,
        "researcher_can_reverse_token": False,
        "scope": "ALL_STUDIES_IN_SOURCE_TRAINING_SPLIT",
        "mapping_file_sha256": _sha(map_path),
        "training_study_count": 2,
        "verified_by_role": "source data custodian",
        "verified_on": "2026-12-14",
        "evidence_reference": "local://synthetic-custodian-approval",
    }
    attestation_path.write_text(json.dumps(attestation), encoding="utf-8")
    expected = {_hmac(KEY, "study", study_a), _hmac(KEY, "study", study_b)}
    mapping, _ = _token_mapping(
        map_path,
        attestation_path,
        key=KEY,
        studies=expected,
    )
    assert mapping[_hmac(KEY, "study", study_a)] == mapping[_hmac(KEY, "study", study_b)]
    assert len(mapping) == 2
    assert all(len(value) == 64 for value in mapping.values())


def test_patient_group_mapping_rejects_direct_identifier_columns(tmp_path):
    map_path = tmp_path / "tokens.local.csv"
    _write_csv(
        map_path,
        ["study_id", "patient_id"],
        [{"study_id": "a" * 32, "patient_id": "MRN-12345"}],
    )
    attestation_path = tmp_path / "linkage.local.json"
    attestation_path.write_text("{}", encoding="utf-8")
    with pytest.raises(VinDrSpatialAdmissionError, match="PATIENT_GROUP_TOKEN_MAP_COLUMNS_INVALID"):
        _token_mapping(map_path, attestation_path, key=KEY, studies={_hmac(KEY, "study", "a" * 32)})


def test_patient_group_mapping_rejects_attestation_that_claims_reversible_tokens(tmp_path):
    map_path = tmp_path / "tokens.local.csv"
    _write_csv(
        map_path,
        ["study_id", "provider_patient_group_token"],
        [{"study_id": "a" * 32, "provider_patient_group_token": "opaque_group_000001"}],
    )
    attestation_path = tmp_path / "linkage.local.json"
    attestation_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "token_source": "SOURCE_DATA_CUSTODIAN",
        "token_type": "NONREVERSIBLE_PSEUDONYMOUS_PATIENT_GROUP_TOKEN",
        "generated_by_source_custodian": True,
        "no_direct_patient_identifiers_shared": True,
        "no_reidentification_attempted": True,
        "researcher_can_reverse_token": True,
        "scope": "ALL_STUDIES_IN_SOURCE_TRAINING_SPLIT",
        "mapping_file_sha256": _sha(map_path),
        "training_study_count": 1,
        "verified_by_role": "custodian",
        "verified_on": "2026-12-14",
        "evidence_reference": "local://review",
    }), encoding="utf-8")
    with pytest.raises(VinDrSpatialAdmissionError, match="PATIENT_LINKAGE_ATTESTATION_INVALID"):
        _token_mapping(map_path, attestation_path, key=KEY, studies={_hmac(KEY, "study", "a" * 32)})


@pytest.mark.parametrize(
    ("origin", "edge", "expected"),
    [
        ("ZERO_BASED", "EXCLUSIVE_EDGE", [10.0, 12.0, 30.0, 35.0]),
        ("ONE_BASED", "EXCLUSIVE_EDGE", [9.0, 11.0, 29.0, 34.0]),
        ("ONE_BASED", "INCLUSIVE_PIXEL_INDEX", [9.0, 11.0, 30.0, 35.0]),
    ],
)
def test_coordinate_transform_is_explicit_and_invertible(origin, edge, expected):
    result = _transform_box(
        [10.0, 12.0, 30.0, 35.0],
        origin_index=origin,
        edge=edge,
        width=64,
        height=64,
    )
    assert result == expected


def test_coordinate_transform_rejects_out_of_bounds_geometry():
    with pytest.raises(VinDrSpatialAdmissionError, match="COORDINATE_TRANSFORM_OUT_OF_BOUNDS"):
        _transform_box(
            [0.0, 0.0, 65.0, 20.0],
            origin_index="ZERO_BASED",
            edge="EXCLUSIVE_EDGE",
            width=64,
            height=64,
        )


def test_negative_policy_requires_explicit_unknown_rules_for_unmarked_findings(tmp_path):
    path = tmp_path / "negative-policy.local.json"
    payload = {
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "policy_id": "vindr-birads1-no-box-only-v1",
        "known_negative_rule": "BREAST_BIRADS_1_AND_NO_FINDING_ROWS_ONLY",
        "birads_1_without_finding_box_is_negative": True,
        "birads_2_without_finding_box_is_unknown": True,
        "birads_3_4_5_without_finding_box_is_unknown": True,
        "missing_box_is_not_globally_negative": True,
        "approved_by_role": "breast radiologist",
        "approved_on": "2026-12-14",
        "evidence_reference": "local://synthetic-review",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    policy, digest = _negative_policy(path)
    assert policy["birads_2_without_finding_box_is_unknown"] is True
    assert digest == _sha(path)
    payload["birads_2_without_finding_box_is_unknown"] = False
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(VinDrSpatialAdmissionError, match="NEGATIVE_POLICY_ATTESTATION_INVALID"):
        _negative_policy(path)


def test_coordinate_evidence_rejects_pending_review_rows(tmp_path):
    review = tmp_path / "review.local.csv"
    columns = [
        "image_sha256", "finding_index", "categories", "laterality", "view_position",
        "width", "height", "x_min", "y_min", "x_max", "y_max", "overlay_path",
        "review_status", "reviewer_role", "reviewed_on", "review_note",
    ]
    row = {
        "image_sha256": "c" * 64,
        "finding_index": "0",
        "categories": "Mass",
        "laterality": "L",
        "view_position": "CC",
        "width": "64",
        "height": "64",
        "x_min": "1",
        "y_min": "2",
        "x_max": "20",
        "y_max": "30",
        "overlay_path": "overlays/c.png",
        "review_status": "PENDING",
        "reviewer_role": "",
        "reviewed_on": "",
        "review_note": "",
    }
    _write_csv(review, columns, [row])
    attestation_path = tmp_path / "coordinate.local.json"
    attestation_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "coordinate_system": "SOURCE_PIXEL_XYXY",
        "axis_order": "XY",
        "origin_location": "TOP_LEFT",
        "origin_index": "ZERO_BASED",
        "max_edge_semantics": "EXCLUSIVE_EDGE",
        "review_method": "ORIGINAL_RESOLUTION_OVERLAY_REVIEW",
        "review_csv_sha256": _sha(review),
        "reviewed_annotation_count": 1,
        "verified_by_role": "reviewer",
        "verified_on": "2026-12-14",
        "evidence_reference": "local://review",
    }), encoding="utf-8")
    audit = {
        "images": [{
            "image_sha256": "c" * 64,
            "laterality": "L",
            "view_position": "CC",
            "width": 64,
            "height": 64,
            "findings": [{
                "categories": ["Mass"],
                "box_xyxy": [1.0, 2.0, 20.0, 30.0],
            }],
        }],
    }
    with pytest.raises(VinDrSpatialAdmissionError, match="COORDINATE_REVIEW_PENDING_OR_FAILED"):
        _coordinate_evidence(review, attestation_path, audit)


def _write_source_dicom(path: Path, *, laterality: str, view: str, offset: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.Modality = "MG"
    ds.ImageLaterality = laterality
    ds.Laterality = laterality
    ds.ViewPosition = view
    ds.Rows = 64
    ds.Columns = 64
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.BurnedInAnnotation = "NO"
    ds.PixelData = (np.arange(4096, dtype=np.uint16) + offset).tobytes()
    ds.save_as(path, enforce_file_format=True)


def _write_rows(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def test_vindr_source_training_cohort_builds_canonical_manifest_end_to_end(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    record_path = source / "dataset_record.local.json"
    record = DatasetRecord(
        dataset_id="vindr-mammo",
        name="VinDr-Mammo",
        source="PhysioNet",
        version="1.0.0",
        license_id="PhysioNet Restricted Health Data License 1.5.0",
        license_reference="https://physionet.org/content/vindr-mammo/1.0.0/",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="PhysioNet source rights holder",
        permitted_use_scope="Credentialed retrospective scientific research and education",
        redistribution_conditions="No restricted source data redistribution",
        research_restrictions="No re-identification; research and education only",
        consent_status=GovernanceEvidenceStatus.APPROVED,
        ethics_status=GovernanceEvidenceStatus.APPROVED,
        deidentification_status=DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-test-authorization",
        responsible_for_intake="automated test fixture",
    )
    record_path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    dua_path = source / "dua_attestation.local.json"
    dua_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "access_verified": True,
        "dua_version": "1.5.0",
        "dua_evidence_reference": "local://synthetic-test-dua",
        "credential_evidence_reference": "local://synthetic-test-credential",
        "verified_on": "2026-12-14",
        "verified_by_role": "synthetic test fixture",
    }), encoding="utf-8")

    studies = ["1" * 32, "2" * 32, "3" * 32]
    images = ["a" * 32, "b" * 32, "c" * 32]
    series = ["d" * 32, "e" * 32, "f" * 32]
    views = [("R", "CC"), ("L", "MLO"), ("R", "MLO")]
    birads = ["4", "1", "2"]
    breast_rows: list[dict[str, object]] = []
    for index, (study, image_id, series_id, view, category) in enumerate(
        zip(studies, images, series, views, birads, strict=True)
    ):
        laterality, position = view
        breast_rows.append({
            "image_id": image_id,
            "study_id": study,
            "series_id": series_id,
            "laterality": laterality,
            "view_position": position,
            "height": "64",
            "width": "64",
            "breast_birads": category,
            "breast_density": "C",
            "split": "training",
        })
        _write_source_dicom(
            source / "images" / study / (image_id + ".dicom"),
            laterality=laterality,
            view=position,
            offset=index,
        )

    # A deliberately malformed test row verifies that the audit/builder do not
    # parse its annotation fields or attempt to open its DICOM file.
    test_study, test_image, test_series = "4" * 32, "f" * 32, "0" * 32
    breast_rows.append({
        "image_id": test_image,
        "study_id": test_study,
        "series_id": test_series,
        "laterality": "L",
        "view_position": "CC",
        "height": "not-parsed-test-row",
        "width": "not-parsed-test-row",
        "breast_birads": "not-parsed-test-row",
        "breast_density": "not-parsed-test-row",
        "split": "test",
    })
    _write_rows(
        source / "breast-level_annotations.csv",
        [
            "image_id", "study_id", "series_id", "laterality", "view_position",
            "height", "width", "breast_birads", "breast_density", "split",
        ],
        breast_rows,
    )
    finding_rows = [{
        "image_id": images[0],
        "study_id": studies[0],
        "series_id": series[0],
        "laterality": "R",
        "view_positition": "CC",
        "height": "64",
        "width": "64",
        "breast_birads": "4",
        "breast_density": "C",
        "finding_categories": '["Mass"]',
        "finding_birads": "BI-RADS 4A",
        "xmin": "10",
        "ymin": "12",
        "xmax": "30",
        "ymax": "35",
        "split": "training",
    }]
    finding_rows.append({
        "image_id": test_image,
        "study_id": test_study,
        "series_id": test_series,
        "laterality": "L",
        "view_positition": "CC",
        "height": "bad",
        "width": "bad",
        "breast_birads": "bad",
        "breast_density": "bad",
        "finding_categories": "not-json",
        "finding_birads": "bad",
        "xmin": "bad",
        "ymin": "bad",
        "xmax": "bad",
        "ymax": "bad",
        "split": "test",
    })
    _write_rows(
        source / "finding_annotations.csv",
        [
            "image_id", "study_id", "series_id", "laterality", "view_positition",
            "height", "width", "breast_birads", "breast_density", "finding_categories",
            "finding_birads", "xmin", "ymin", "xmax", "ymax", "split",
        ],
        finding_rows,
    )

    audit_dir = tmp_path / "audit"
    audit_result = audit_vindr_mammo(
        data_root=source,
        dataset_record_path=record_path,
        dua_attestation_path=dua_path,
        output_dir=audit_dir,
        identity_key=KEY,
    )
    assert audit_result["test_dicom_files_accessed"] == 0
    audit_path = audit_dir / "vindr_mammo_spatial_audit.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    positive = next(item for item in audit["images"] if item["findings"])

    token_path = tmp_path / "patient-group-tokens.local.csv"
    _write_rows(
        token_path,
        ["study_id", "provider_patient_group_token"],
        [
            {"study_id": studies[0], "provider_patient_group_token": "opaque_group_000001"},
            {"study_id": studies[1], "provider_patient_group_token": "opaque_group_000001"},
            {"study_id": studies[2], "provider_patient_group_token": "opaque_group_000003"},
        ],
    )
    linkage_path = tmp_path / "patient-linkage.local.json"
    linkage_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "token_source": "SOURCE_DATA_CUSTODIAN",
        "token_type": "NONREVERSIBLE_PSEUDONYMOUS_PATIENT_GROUP_TOKEN",
        "generated_by_source_custodian": True,
        "no_direct_patient_identifiers_shared": True,
        "no_reidentification_attempted": True,
        "researcher_can_reverse_token": False,
        "scope": "ALL_STUDIES_IN_SOURCE_TRAINING_SPLIT",
        "mapping_file_sha256": _sha(token_path),
        "training_study_count": 3,
        "verified_by_role": "source data custodian",
        "verified_on": "2026-12-14",
        "evidence_reference": "local://synthetic-custodian-attestation",
    }), encoding="utf-8")

    review_path = tmp_path / "coordinate-review.local.csv"
    finding = positive["findings"][0]
    review = {
        "image_sha256": positive["image_sha256"],
        "finding_index": 0,
        "categories": "|".join(finding["categories"]),
        "laterality": positive["laterality"],
        "view_position": positive["view_position"],
        "width": positive["width"],
        "height": positive["height"],
        "x_min": finding["box_xyxy"][0],
        "y_min": finding["box_xyxy"][1],
        "x_max": finding["box_xyxy"][2],
        "y_max": finding["box_xyxy"][3],
        "overlay_path": "overlays/synthetic.png",
        "review_status": "PASS",
        "reviewer_role": "qualified synthetic fixture reviewer",
        "reviewed_on": "2026-12-14",
        "review_note": "synthetic fixture only",
    }
    _write_rows(review_path, REVIEW_COLUMNS, [review])
    coordinate_path = tmp_path / "coordinate-semantics.local.json"
    coordinate_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "coordinate_system": "SOURCE_PIXEL_XYXY",
        "axis_order": "XY",
        "origin_location": "TOP_LEFT",
        "origin_index": "ZERO_BASED",
        "max_edge_semantics": "EXCLUSIVE_EDGE",
        "review_method": "ORIGINAL_RESOLUTION_OVERLAY_REVIEW",
        "review_csv_sha256": _sha(review_path),
        "reviewed_annotation_count": 1,
        "verified_by_role": "qualified synthetic fixture reviewer",
        "verified_on": "2026-12-14",
        "evidence_reference": "local://synthetic-coordinate-review",
    }), encoding="utf-8")
    negative_path = tmp_path / "negative-policy.local.json"
    negative_path.write_text(json.dumps({
        "schema_version": "1.0",
        "dataset_id": "vindr-mammo",
        "dataset_version": "1.0.0",
        "status": "APPROVED",
        "policy_id": "vindr-birads1-no-box-only-v1",
        "known_negative_rule": "BREAST_BIRADS_1_AND_NO_FINDING_ROWS_ONLY",
        "birads_1_without_finding_box_is_negative": True,
        "birads_2_without_finding_box_is_unknown": True,
        "birads_3_4_5_without_finding_box_is_unknown": True,
        "missing_box_is_not_globally_negative": True,
        "approved_by_role": "qualified synthetic fixture reviewer",
        "approved_on": "2026-12-14",
        "evidence_reference": "local://synthetic-negative-policy",
    }), encoding="utf-8")

    output = tmp_path / "canonical"
    result = build_canonical_manifest(
        data_root=source,
        audit_manifest_path=audit_path,
        dataset_record_path=record_path,
        dua_attestation_path=dua_path,
        patient_group_tokens_path=token_path,
        patient_linkage_attestation_path=linkage_path,
        coordinate_review_csv_path=review_path,
        coordinate_semantics_attestation_path=coordinate_path,
        negative_policy_attestation_path=negative_path,
        output_root=output,
        identity_key=KEY,
        materialize_mode="copy",
    )
    manifest_path = Path(result["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert result["status"] == "CANONICAL_SPATIAL_COHORT_ADMITTED"
    assert result["source_test_images_opened"] == 0
    assert result["source_test_annotations_parsed"] is False
    assert validate_spatial_manifest_dict(manifest) == []
    assert len(manifest["images"]) == 3
    assert result["patient_group_count"] == 2
    assert {item["annotation_state"] for item in manifest["images"]} == {
        "POSITIVE", "KNOWN_NEGATIVE", "UNKNOWN"
    }
    positive_record = next(item for item in manifest["images"] if item["annotation_state"] == "POSITIVE")
    assert positive_record["boxes"][0]["reader_count"] is None
    serialized = manifest_path.read_text(encoding="utf-8")
    assert all(study not in serialized for study in studies)
    assert "opaque_group" not in serialized
    assert not (source / "images" / test_study / (test_image + ".dicom")).exists()
