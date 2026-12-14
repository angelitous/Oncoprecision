from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from oncoprecision.datasets.vindr_spatial import (
    VinDrSpatialAdmissionError,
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
