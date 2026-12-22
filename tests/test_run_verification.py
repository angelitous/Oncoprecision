"""Independent run-integrity verification tests using synthetic DICOM fixtures."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys

import numpy as np
import pytest

from oncoprecision.cli import main as cli_main
from oncoprecision.dicom.representations import _array_digest
from oncoprecision.intake.artifacts import _array_sha256
from oncoprecision.governance.contracts import (
    DatasetValidationState,
    UsagePermission,
)
from oncoprecision.intake.verification import (
    canonical_json_sha256,
    sha256_file,
    safe_resolve_run_artifact,
    verify_run,
)
from tests.test_intake import authorized_synthetic_record, make_dicom


def _create_run(
    tmp_path: Path,
    source_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str = "run",
    record=None,
) -> Path:
    output_dir = tmp_path / name
    record_path = tmp_path / f"{name}-dataset-record.json"
    registry_path = tmp_path / f"{name}-registry.json"
    source_record = record or authorized_synthetic_record(
        "run-integrity-synthetic",
        "Synthetic run-integrity dataset",
    )
    record_path.write_text(
        json.dumps(source_record.to_dict()),
        encoding="utf-8",
    )
    monkeypatch.setenv("ONCOPRECISION_IDENTITY_KEY", "synthetic-key-" + "x" * 40)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "intake",
            "--input-dir",
            str(source_dir),
            "--dataset-record",
            str(record_path),
            "--registry",
            str(registry_path),
            "--output-dir",
            str(output_dir),
        ],
    )
    assert cli_main() == 0
    return output_dir


def _source_folder(tmp_path: Path, *, duplicate: bool = False) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    first = make_dicom(source / "one.dcm", patient_id="SYNTHETIC_PATIENT")
    if duplicate:
        shutil.copyfile(first, source / "binary-copy.dcm")
    return source


def test_canonical_json_and_file_sha256_are_deterministic(tmp_path):
    value = {"b": 1, "a": 2}
    expected = sha256_file_from_bytes(b'{"a":2,"b":1}')
    assert canonical_json_sha256(value) == expected

    artifact = tmp_path / "artifact.bin"
    artifact.write_bytes(b"synthetic-content")
    assert sha256_file(artifact) == sha256_file(artifact)
    assert len(sha256_file(artifact)) == 64


def sha256_file_from_bytes(content: bytes) -> str:
    import hashlib

    return hashlib.sha256(content).hexdigest()

def test_array_hash_uses_dtype_shape_and_contiguous_bytes_convention():
    array = np.asarray([[1, 2], [3, 4]], dtype=np.uint16)
    assert _array_sha256(array) == _array_digest(array)
    assert _array_sha256(array) != _array_sha256(array.astype(np.uint8))



@pytest.mark.parametrize(
    "relative_path",
    ("../outside.npy", "/outside.npy", "C:/outside.npy", "pixel\\..\\outside.npy"),
)
def test_safe_path_rejects_traversal_and_absolute_paths(tmp_path, relative_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with pytest.raises(ValueError, match="RUN_ARTIFACT_PATH_INVALID"):
        safe_resolve_run_artifact(run_dir, relative_path)


def test_safe_path_rejects_symlink_to_external_artifact(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    external = tmp_path / "external.npy"
    external.write_bytes(b"not-an-artifact")
    link = run_dir / "linked.npy"
    try:
        link.symlink_to(external)
    except (NotImplementedError, OSError):
        pytest.skip("Symlink creation is unavailable in this environment.")

    with pytest.raises(ValueError, match="RUN_ARTIFACT_PATH_INVALID"):
        safe_resolve_run_artifact(run_dir, "linked.npy")


def test_independent_verifier_accepts_run_and_matches_original_source(
    tmp_path,
    monkeypatch,
):
    source = _source_folder(tmp_path, duplicate=True)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    report = verify_run(run_dir, source_dir=source)

    assert report["verification_status"] == "VERIFIED"
    assert report["source_verification"] == "MATCH"
    assert report["failed_check_count"] == 0
    assert report["verified_artifact_count"] >= 4
    assert "SYNTHETIC_PATIENT" not in json.dumps(report)
    assert "Sensitive^Name" not in json.dumps(report)
    assert str(source) not in json.dumps(report)


def test_internal_verification_without_source_is_explicitly_limited(
    tmp_path,
    monkeypatch,
):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    report = verify_run(run_dir)

    assert report["verification_status"] == "VERIFIED_WITH_WARNINGS"
    assert report["source_verification"] == "NOT_REQUESTED"
    assert "SOURCE_VERIFICATION_NOT_REQUESTED" in report["reason_codes"]


def test_pixel_artifact_modification_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    manifest = json.loads(
        (run_dir / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    artifact = run_dir / manifest["artifacts"][0]["artifact_relative_path"]
    raw = bytearray(artifact.read_bytes())
    raw[-1] ^= 1
    artifact.write_bytes(raw)

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert any(
        code in report["reason_codes"]
        for code in ("PIXEL_HASH_MISMATCH", "ARTIFACT_HASH_MISMATCH")
    )


def test_dossier_modification_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    manifest = json.loads(
        (run_dir / "study_dossiers_manifest.json").read_text(encoding="utf-8")
    )
    dossier_path = run_dir / manifest["dossiers"][0]["artifact"]
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    dossier["processing_summary"] = {"TAMPERED": 1}
    dossier_path.write_text(json.dumps(dossier), encoding="utf-8")

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "DOSSIER_HASH_MISMATCH" in report["reason_codes"]


def test_missing_dossier_is_detected_as_failed_integrity(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    manifest = json.loads(
        (run_dir / "study_dossiers_manifest.json").read_text(encoding="utf-8")
    )
    (run_dir / manifest["dossiers"][0]["artifact"]).unlink()

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "ARTIFACT_MISSING" in report["reason_codes"]


def test_missing_completion_report_is_incomplete(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    (run_dir / "intake_report.json").unlink()

    report = verify_run(run_dir)
    assert report["verification_status"] == "INCOMPLETE"
    assert "RUN_REPORT_MISSING" in report["reason_codes"]


def test_dataset_manifest_tampering_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    path = run_dir / "dataset_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["file_count"] += 1
    path.write_text(json.dumps(manifest), encoding="utf-8")

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "DATASET_MANIFEST_INVALID" in report["reason_codes"]


def test_unsupported_manifest_schema_is_not_verifiable(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)

    # Model a legacy-compatible, internally consistent report without the newer
    # sidecar so that the unsupported schema is the only blocking evidence.
    integrity_path = run_dir / "run_integrity_manifest.json"
    integrity_path.unlink()
    report_path = run_dir / "intake_report.json"
    report_payload = json.loads(report_path.read_text(encoding="utf-8"))
    report_payload["artifacts"].remove("run_integrity_manifest.json")
    report_payload.pop("integrity_manifest_sha256")
    report_payload["report_sha256"] = canonical_json_sha256({
        key: value
        for key, value in report_payload.items()
        if key not in ("generated_utc", "report_sha256")
    })
    report_path.write_text(json.dumps(report_payload), encoding="utf-8")

    path = run_dir / "dataset_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "99.0"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    research_path = run_dir / "research_output.json"
    research_payload = json.loads(research_path.read_text(encoding="utf-8"))
    research_payload["manifest"] = manifest
    research_payload["intake_report"] = report_payload
    research_path.write_text(json.dumps(research_payload), encoding="utf-8")

    report = verify_run(run_dir)
    assert report["verification_status"] == "NOT_VERIFIABLE"
    assert "UNSUPPORTED_SCHEMA" in report["reason_codes"]


def test_source_directory_content_mismatch_is_failed(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    source_file = source / "one.dcm"
    source_file.write_bytes(source_file.read_bytes() + b"tampered")

    report = verify_run(run_dir, source_dir=source)
    assert report["verification_status"] == "FAILED"
    assert "SOURCE_SET_MISMATCH" in report["reason_codes"]


def test_cli_verify_run_writes_a_structured_report_and_exit_code(
    tmp_path,
    monkeypatch,
    capsys,
):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    output = tmp_path / "verification-report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "intake",
            "verify-run",
            "--run-dir",
            str(run_dir),
            "--source-dir",
            str(source),
            "--output-json",
            str(output),
        ],
    )

    assert cli_main() == 0
    capsys.readouterr()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["verification_status"] == "VERIFIED"
    assert report["source_verification"] == "MATCH"


@pytest.mark.parametrize(
    "record,expected_admission",
    [
        (
            replace(
                authorized_synthetic_record("review-dataset", "Review dataset"),
                academic_use=UsagePermission.UNKNOWN,
            ),
            "REQUIRES_REVIEW",
        ),
        (
            replace(
                authorized_synthetic_record("rejected-dataset", "Rejected dataset"),
                validation_status=DatasetValidationState.BLOCKED,
            ),
            "REJECTED",
        ),
    ],
)
def test_verifier_handles_governance_review_and_rejection_without_aime(
    tmp_path,
    monkeypatch,
    record,
    expected_admission,
):
    source = _source_folder(tmp_path)
    run_dir = _create_run(
        tmp_path,
        source,
        monkeypatch,
        name=expected_admission.lower(),
        record=record,
    )
    report = verify_run(run_dir, source_dir=source)

    assert report["verification_status"] == "VERIFIED"
    validation = json.loads(
        (run_dir / "dataset_validation.json").read_text(encoding="utf-8")
    )
    assert validation["admission_status"] == expected_admission
    research_output = json.loads(
        (run_dir / "research_output.json").read_text(encoding="utf-8")
    )
    assert research_output["images"] == []


def test_equivalent_intake_runs_preserve_scientific_content_hashes(
    tmp_path,
    monkeypatch,
):
    source = _source_folder(tmp_path)
    first = _create_run(tmp_path, source, monkeypatch, name="first")
    second = _create_run(tmp_path, source, monkeypatch, name="second")

    first_dataset = json.loads(
        (first / "dataset_manifest.json").read_text(encoding="utf-8")
    )
    second_dataset = json.loads(
        (second / "dataset_manifest.json").read_text(encoding="utf-8")
    )
    first_pixels = json.loads(
        (first / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    second_pixels = json.loads(
        (second / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    first_dossiers = json.loads(
        (first / "study_dossiers_manifest.json").read_text(encoding="utf-8")
    )
    second_dossiers = json.loads(
        (second / "study_dossiers_manifest.json").read_text(encoding="utf-8")
    )
    first_report = json.loads(
        (first / "intake_report.json").read_text(encoding="utf-8")
    )
    second_report = json.loads(
        (second / "intake_report.json").read_text(encoding="utf-8")
    )

    assert first_dataset["manifest_sha256"] == second_dataset["manifest_sha256"]
    assert [
        item["pixel_sha256"] for item in first_pixels["artifacts"]
    ] == [
        item["pixel_sha256"] for item in second_pixels["artifacts"]
    ]
    assert [
        item["dossier_sha256"] for item in first_dossiers["dossiers"]
    ] == [
        item["dossier_sha256"] for item in second_dossiers["dossiers"]
    ]
    assert first_report["report_sha256"] == second_report["report_sha256"]

def test_intake_report_modification_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    path = run_dir / "intake_report.json"
    report_payload = json.loads(path.read_text(encoding="utf-8"))
    report_payload["file_count"] += 1
    path.write_text(json.dumps(report_payload), encoding="utf-8")

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "REPORT_HASH_MISMATCH" in report["reason_codes"]


def test_missing_pixel_artifact_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    manifest = json.loads(
        (run_dir / "pixel_representation_manifest.json").read_text(encoding="utf-8")
    )
    (run_dir / manifest["artifacts"][0]["artifact_relative_path"]).unlink()

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "ARTIFACT_MISSING" in report["reason_codes"]


def test_rehashing_only_sidecar_does_not_restore_a_tampered_dataset_manifest(
    tmp_path,
    monkeypatch,
):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    dataset_path = run_dir / "dataset_manifest.json"
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    dataset["file_count"] += 1
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    sidecar_path = run_dir / "run_integrity_manifest.json"
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    dataset_record = next(
        item for item in sidecar["artifacts"] if item["path"] == "dataset_manifest.json"
    )
    dataset_record["sha256"] = canonical_json_sha256({
        key: value
        for key, value in dataset.items()
        if key not in {"created_utc"}
    })
    sidecar["manifest_sha256"] = canonical_json_sha256({
        key: value for key, value in sidecar.items() if key != "manifest_sha256"
    })
    sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")

    report = verify_run(run_dir)
    assert report["verification_status"] == "FAILED"
    assert "ARTIFACT_HASH_MISMATCH" in report["reason_codes"]

def test_missing_source_directory_is_not_verifiable_not_corrupt(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)

    report = verify_run(run_dir, source_dir=tmp_path / "missing-source")

    assert report["verification_status"] == "NOT_VERIFIABLE"
    assert report["source_verification"] == "NOT_VERIFIABLE"
    assert "SOURCE_DIR_NOT_VERIFIABLE" in report["reason_codes"]


def test_verified_artifact_count_counts_unique_persisted_paths(tmp_path, monkeypatch):
    source = _source_folder(tmp_path, duplicate=True)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    report = verify_run(run_dir, source_dir=source)
    intake_report = json.loads(
        (run_dir / "intake_report.json").read_text(encoding="utf-8")
    )

    assert report["verification_status"] == "VERIFIED"
    assert report["verified_artifact_count"] == len(intake_report["artifacts"])

def test_embedded_report_copy_tampering_is_detected(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    research_path = run_dir / "research_output.json"
    research_payload = json.loads(research_path.read_text(encoding="utf-8"))
    research_payload["intake_report"]["report_sha256"] = "0" * 64
    research_path.write_text(json.dumps(research_payload), encoding="utf-8")

    report = verify_run(run_dir, source_dir=source)
    assert report["verification_status"] == "FAILED"
    assert "DANGLING_REFERENCE" in report["reason_codes"]


def test_unsupported_dossier_manifest_schema_is_not_verifiable(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)

    (run_dir / "run_integrity_manifest.json").unlink()
    report_path = run_dir / "intake_report.json"
    report_payload = json.loads(report_path.read_text(encoding="utf-8"))
    report_payload["artifacts"].remove("run_integrity_manifest.json")
    report_payload.pop("integrity_manifest_sha256")
    report_payload["report_sha256"] = canonical_json_sha256({
        key: value
        for key, value in report_payload.items()
        if key not in ("generated_utc", "report_sha256")
    })
    report_path.write_text(json.dumps(report_payload), encoding="utf-8")

    research_path = run_dir / "research_output.json"
    research_payload = json.loads(research_path.read_text(encoding="utf-8"))
    research_payload["intake_report"] = report_payload
    research_path.write_text(json.dumps(research_payload), encoding="utf-8")

    dossier_manifest_path = run_dir / "study_dossiers_manifest.json"
    dossier_manifest = json.loads(dossier_manifest_path.read_text(encoding="utf-8"))
    dossier_manifest["schema_version"] = "99.0"
    dossier_manifest_path.write_text(json.dumps(dossier_manifest), encoding="utf-8")

    report = verify_run(run_dir, source_dir=source)
    assert report["verification_status"] == "NOT_VERIFIABLE"
    assert "UNSUPPORTED_SCHEMA" in report["reason_codes"]

def test_pixel_representation_source_hash_must_match_image_source(tmp_path, monkeypatch):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    manifest_path = run_dir / "pixel_representation_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["artifacts"][0]["source_file_sha256"] = "f" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = verify_run(run_dir, source_dir=source)

    assert report["verification_status"] == "FAILED"
    assert "DANGLING_REFERENCE" in report["reason_codes"]


def test_report_processing_status_counts_are_reconciled_to_file_results(
    tmp_path,
    monkeypatch,
):
    source = _source_folder(tmp_path)
    run_dir = _create_run(tmp_path, source, monkeypatch)
    report = verify_run(run_dir, source_dir=source)
    assert report["verification_status"] == "VERIFIED"

    intake_path = run_dir / "intake_report.json"
    intake_payload = json.loads(intake_path.read_text(encoding="utf-8"))
    intake_payload["file_processing_status_counts"] = {"NOT_A_REAL_STATUS": 1}
    intake_payload["report_sha256"] = canonical_json_sha256({
        key: value
        for key, value in intake_payload.items()
        if key not in ("generated_utc", "report_sha256")
    })
    intake_path.write_text(json.dumps(intake_payload), encoding="utf-8")

    research_path = run_dir / "research_output.json"
    research_payload = json.loads(research_path.read_text(encoding="utf-8"))
    research_payload["intake_report"] = intake_payload
    research_path.write_text(json.dumps(research_payload), encoding="utf-8")

    report = verify_run(run_dir, source_dir=source)

    assert report["verification_status"] == "FAILED"
    assert "DANGLING_REFERENCE" in report["reason_codes"]

