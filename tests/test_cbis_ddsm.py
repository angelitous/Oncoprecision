from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from oncoprecision.datasets.cbis_ddsm import (
    CBISDDSMAuditError,
    audit_cbis_ddsm_metadata,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)


IDENTITY_KEY = b"synthetic-cbis-ddsm-identity-key-material-32-bytes"
FIELDNAMES = [
    "patient_id",
    "breast_density",
    "left or right breast",
    "image view",
    "abnormality id",
    "abnormality type",
    "assessment",
    "pathology",
    "subtlety",
    "image file path",
    "cropped image file path",
    "ROI mask file path",
]


def _record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="cbis-ddsm",
        name="CBIS-DDSM synthetic metadata fixture",
        source="Synthetic TCIA CSV fixtures; no patient images",
        version="TCIA_COLLECTION_V1_2017-09-14",
        license_id="cc-by-3.0",
        license_reference="https://www.cancerimagingarchive.net/collection/cbis-ddsm/",
        modality="Digitized screen-film mammography converted to DICOM",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        rights_holder="The Cancer Imaging Archive",
        permitted_use_scope="Synthetic software tests only",
        redistribution_conditions="No source data included",
        research_restrictions="Synthetic test metadata only",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.SYNTHETIC_NO_PATIENT_DATA,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-cbis-test-authorization",
        responsible_for_intake="automated tests",
    )


def _row(
    *,
    kind: str,
    split: str,
    participant: str,
    side: str = "LEFT",
    view: str = "CC",
    abnormality_id: str = "1",
    image_path: str | None = None,
) -> dict[str, str]:
    kind_label = "Mass" if kind == "mass" else "Calc"
    image_path = image_path or (
        f"CBIS-DDSM/{kind_label}-{split.title()}_P_{participant}_{side}_{view}/1.2.3.dcm"
    )
    return {
        "patient_id": f"P_{participant}",
        "breast_density": "scattered fibroglandular density",
        "left or right breast": side,
        "image view": view,
        "abnormality id": abnormality_id,
        "abnormality type": "mass" if kind == "mass" else "calcification",
        "assessment": "4",
        "pathology": "BENIGN",
        "subtlety": "3",
        "image file path": image_path,
        "cropped image file path": f"CBIS-DDSM/crops/{participant}-{abnormality_id}.dcm",
        "ROI mask file path": f"CBIS-DDSM/masks/{participant}-{abnormality_id}.png",
    }


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def _fixture(tmp_path: Path, *, overlap: bool = False, invalid_test_annotations: bool = False):
    root = tmp_path / "source"
    root.mkdir()
    record_path = tmp_path / "dataset_record.local.json"
    record_path.write_text(
        json.dumps(_record().to_dict()),
        encoding="utf-8",
    )

    mass_train = [
        _row(kind="mass", split="training", participant="00038", side="LEFT", view="CC"),
        _row(kind="mass", split="training", participant="00039", side="RIGHT", view="MLO"),
    ]
    calc_train = [
        _row(kind="calc", split="training", participant="00038", side="LEFT", view="MLO"),
    ]
    test_participant = "00038" if overlap else "00040"
    mass_test = [
        _row(kind="mass", split="test", participant=test_participant),
    ]
    calc_test = [
        _row(kind="calc", split="test", participant="00041"),
    ]
    if invalid_test_annotations:
        for row in mass_test + calc_test:
            row.update({
                "breast_density": "SHOULD_NOT_BE_PARSED",
                "left or right breast": "INVALID",
                "image view": "INVALID",
                "abnormality id": "NOT_AN_INTEGER",
                "abnormality type": "NOT_A_VALID_KIND",
                "assessment": "BAD",
                "pathology": "THIS IS NOT PATHOLOGY",
                "subtlety": "BAD",
                "image file path": "../must-not-resolve.dcm",
                "cropped image file path": "../must-not-resolve-crop.dcm",
                "ROI mask file path": "../must-not-resolve-mask.png",
            })

    paths = {
        "mass_train": root / "mass_train.csv",
        "mass_test": root / "mass_test.csv",
        "calc_train": root / "calc_train.csv",
        "calc_test": root / "calc_test.csv",
    }
    _write_csv(paths["mass_train"], mass_train)
    _write_csv(paths["mass_test"], mass_test)
    _write_csv(paths["calc_train"], calc_train)
    _write_csv(paths["calc_test"], calc_test)
    return root, record_path, paths


def _audit(tmp_path: Path, **kwargs):
    root, record_path, paths = _fixture(tmp_path, **kwargs)
    output = tmp_path / "audit-output"
    result = audit_cbis_ddsm_metadata(
        data_root=root,
        dataset_record_path=record_path,
        description_csvs=paths,
        output_dir=output,
        identity_key=IDENTITY_KEY,
    )
    report_path = output / "cbis_ddsm_metadata_audit.json"
    return result, json.loads(report_path.read_text(encoding="utf-8")), paths


def test_cbis_ddsm_metadata_audit_reconstructs_participants_without_claiming_training_ready(tmp_path):
    result, report, _ = _audit(tmp_path)
    assert result["status"] == "METADATA_AUDIT_COMPLETE"
    assert result["adapter_status"] == "IMPLEMENTED_METADATA_AUDIT_ONLY"
    assert result["training_eligible"] is False
    assert result["source_train_test_patient_disjoint"] is True
    assert result["source_train_test_participant_overlap_count"] == 0
    assert result["source_train_test_participant_counts"] == {
        "training": 2,
        "test": 2,
    }
    assert result["training_description_row_count"] == 3
    assert result["training_unique_source_image_path_count"] == 3
    assert result["mass_roi_mask_candidate_count"] == 2
    assert result["calcification_roi_mask_candidate_count"] == 1
    assert result["image_or_mask_bytes_opened"] is False
    assert result["test_annotation_fields_parsed"] is False
    assert result["patient_identifiers_persisted"] is False
    assert "00038" not in json.dumps(report)
    assert "participant" in " ".join(report["blockers"]).lower()


def test_cbis_ddsm_audit_detects_participant_overlap_across_source_splits(tmp_path):
    result, report, _ = _audit(tmp_path, overlap=True)
    assert result["source_train_test_patient_disjoint"] is False
    assert result["source_train_test_participant_overlap_count"] == 1
    assert any("overlap" in blocker.lower() for blocker in report["blockers"])
    assert result["training_eligible"] is False


def test_cbis_ddsm_test_annotation_columns_are_not_interpreted_or_path_resolved(tmp_path):
    result, report, _ = _audit(tmp_path, invalid_test_annotations=True)
    assert result["status"] == "METADATA_AUDIT_COMPLETE"
    assert result["test_annotation_fields_parsed"] is False
    assert result["image_or_mask_bytes_opened"] is False
    assert result["description_files"]["mass_test"]["annotation_fields_parsed"] is False
    assert result["description_files"]["calc_test"]["annotation_fields_parsed"] is False


@pytest.mark.parametrize(
    "patient_id",
    [
        "Mass-Training_P_00038_LEFT_CC",
        "P_38",
        "P_000381",
        "../P_00038",
    ],
)
def test_cbis_ddsm_audit_rejects_mismatched_or_malformed_patient_identifiers(tmp_path, patient_id):
    root, record_path, paths = _fixture(tmp_path)
    with paths["mass_train"].open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["patient_id"] = patient_id
    _write_csv(paths["mass_train"], rows)
    with pytest.raises(CBISDDSMAuditError):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs=paths,
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )


def test_cbis_ddsm_audit_rejects_path_traversal_in_training_image_reference(tmp_path):
    root, record_path, paths = _fixture(tmp_path)
    with paths["mass_train"].open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["image file path"] = "../../outside.dcm"
    _write_csv(paths["mass_train"], rows)
    with pytest.raises(CBISDDSMAuditError, match="IMAGE_FILE_PATH_TRAVERSAL_OR_ABSOLUTE"):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs=paths,
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )


def test_cbis_ddsm_audit_requires_four_description_tables_and_long_hmac_key(tmp_path):
    root, record_path, paths = _fixture(tmp_path)
    with pytest.raises(CBISDDSMAuditError, match="ALL_FOUR_TRAIN_TEST_DESCRIPTION_CSVS_REQUIRED"):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs={key: value for key, value in paths.items() if key != "calc_test"},
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )
    with pytest.raises(CBISDDSMAuditError, match="IDENTITY_KEY_MISSING_OR_TOO_SHORT"):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs=paths,
            output_dir=tmp_path / "audit-output-short-key",
            identity_key=b"short",
        )


def test_cbis_ddsm_audit_rejects_dataset_record_with_wrong_license_or_version(tmp_path):
    root, record_path, paths = _fixture(tmp_path)
    wrong_record = _record().to_dict()
    wrong_record["license_id"] = "unknown"
    record_path.write_text(json.dumps(wrong_record), encoding="utf-8")
    with pytest.raises(CBISDDSMAuditError, match="AIME_OR_TCIA_LICENSE_SCOPE_NOT_ACCEPTED"):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs=paths,
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )


def test_cbis_ddsm_description_files_are_hashed_and_test_keys_are_hmac_only(tmp_path):
    _, report, paths = _audit(tmp_path)
    assert report["description_files"]["mass_train"]["sha256"] == hashlib.sha256(
        paths["mass_train"].read_bytes()
    ).hexdigest()
    assert report["description_files"]["mass_test"]["participant_key_set_sha256"]
    assert len(report["description_files"]["mass_test"]["participant_key_set_sha256"]) == 64



def test_cbis_ddsm_cli_help_and_end_to_end_synthetic_metadata_audit(tmp_path):
    root, record_path, paths = _fixture(tmp_path)
    identity_path = tmp_path / "identity.key"
    identity_path.write_bytes(IDENTITY_KEY)
    identity_path.chmod(0o600)
    output_path = tmp_path / "cli-audit-output"
    script = Path(__file__).resolve().parents[1] / "scripts" / "cbis_ddsm.py"

    help_result = subprocess.run(
        [sys.executable, str(script), "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert help_result.returncode == 0
    assert "--mass-train-csv" in help_result.stdout
    assert "--identity-key-file" in help_result.stdout

    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--data-root", str(root),
            "--dataset-record", str(record_path),
            "--mass-train-csv", str(paths["mass_train"]),
            "--mass-test-csv", str(paths["mass_test"]),
            "--calc-train-csv", str(paths["calc_train"]),
            "--calc-test-csv", str(paths["calc_test"]),
            "--identity-key-file", str(identity_path),
            "--output-dir", str(output_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "METADATA_AUDIT_COMPLETE"
    assert payload["adapter_status"] == "IMPLEMENTED_METADATA_AUDIT_ONLY"
    assert payload["training_eligible"] is False
    assert "00038" not in result.stdout
    assert (output_path / "cbis_ddsm_metadata_audit.json").is_file()



@pytest.mark.parametrize(
    "image_path,error_code",
    [
        (
            "Mass-Training_P_00038_RIGHT_CC/1.2.3.dcm",
            "DESCRIPTION_CSV_LATERALITY_DOES_NOT_MATCH_SOURCE_PATH",
        ),
        (
            "Mass-Training_P_00038_LEFT_MLO/1.2.3.dcm",
            "DESCRIPTION_CSV_VIEW_DOES_NOT_MATCH_SOURCE_PATH",
        ),
        (
            "Mass-Test_P_00038_LEFT_CC/1.2.3.dcm",
            "SOURCE_IMAGE_SPLIT_DOES_NOT_MATCH_DESCRIPTION_FILE",
        ),
        (
            "Calc-Training_P_00038_LEFT_CC/1.2.3.dcm",
            "SOURCE_IMAGE_KIND_DOES_NOT_MATCH_DESCRIPTION_FILE",
        ),
        (
            "Mass-Training_P_00040_LEFT_CC/1.2.3.dcm",
            "SOURCE_IMAGE_PARTICIPANT_DOES_NOT_MATCH_PATIENT_ID",
        ),
    ],
)
def test_cbis_ddsm_audit_reconciles_training_patient_token_to_source_path_semantics(
    tmp_path,
    image_path,
    error_code,
):
    root, record_path, paths = _fixture(tmp_path)
    with paths["mass_train"].open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["image file path"] = image_path
    _write_csv(paths["mass_train"], rows)
    with pytest.raises(CBISDDSMAuditError, match=error_code):
        audit_cbis_ddsm_metadata(
            data_root=root,
            dataset_record_path=record_path,
            description_csvs=paths,
            output_dir=tmp_path / "audit-output",
            identity_key=IDENTITY_KEY,
        )
