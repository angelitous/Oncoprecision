from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from oncoprecision.storage.artifacts import (
    ArtifactArchiveError,
    LocalArtifactArchive,
)


def _archive(tmp_path: Path) -> LocalArtifactArchive:
    return LocalArtifactArchive(
        object_root=tmp_path / "artifact-objects",
        catalog_path=tmp_path / "catalog" / "artifacts.sqlite3",
    )


def _selection_metadata() -> dict[str, object]:
    return {
        "model_version": "detector-0.1.0",
        "checkpoint_role": "best-validation-auroc",
        "epoch": 12,
        "selection_metric": 0.91,
        "selection_direction": "MAXIMIZE",
        "selection_reason": "Highest AUROC on the frozen validation split.",
        "config_sha256": hashlib.sha256(b"config").hexdigest(),
        "protocol_sha256": hashlib.sha256(b"protocol").hexdigest(),
        "split_manifest_sha256": hashlib.sha256(b"split").hexdigest(),
    }


def test_selected_checkpoint_is_content_addressed_and_restorable(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "best.pt"
    payload = b"synthetic model checkpoint"
    source.write_bytes(payload)

    record = archive.put_checkpoint(
        source,
        experiment_id="exp-bcqe",
        run_id="run-001",
        model_version="detector-0.1.0",
        selected=True,
        metadata=_selection_metadata(),
    )

    assert record.retention_class == "SELECTED_CHECKPOINT"
    assert record.object_reference.sha256 == hashlib.sha256(payload).hexdigest()
    assert archive.stats().selected_checkpoint_count == 1

    restored = tmp_path / "restored" / "best.pt"
    restored_record = archive.restore_artifact(
        record.artifact_id,
        restored,
        expected_experiment_id="exp-bcqe",
        expected_run_id="run-001",
    )
    assert restored_record.artifact_id == record.artifact_id
    assert restored.read_bytes() == payload


def test_checkpoint_restore_checks_experiment_and_run_binding(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "best.pt"
    source.write_bytes(b"checkpoint")
    record = archive.put_checkpoint(
        source,
        experiment_id="exp-one",
        run_id="run-one",
        model_version="m1",
        selected=True,
        metadata=_selection_metadata(),
    )

    with pytest.raises(ArtifactArchiveError, match="EXPERIMENT_BINDING_MISMATCH"):
        archive.restore_artifact(
            record.artifact_id,
            tmp_path / "wrong-exp.pt",
            expected_experiment_id="exp-two",
        )
    with pytest.raises(ArtifactArchiveError, match="RUN_BINDING_MISMATCH"):
        archive.restore_artifact(
            record.artifact_id,
            tmp_path / "wrong-run.pt",
            expected_run_id="run-two",
        )


def test_archive_restore_rejects_object_hash_drift(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "feature.npy"
    source.write_bytes(b"feature bytes")
    record = archive.put_file(
        source,
        experiment_id="exp-one",
        run_id="run-one",
        artifact_kind="FEATURE_MATRIX",
        media_type="application/octet-stream",
        retention_class="REUSABLE_FEATURE",
        metadata={
            "pathway_id": "bcqe",
            "pathway_version": "0.1.0",
            "source_sha256": hashlib.sha256(b"source").hexdigest(),
            "transform_sha256": hashlib.sha256(b"transform").hexdigest(),
            "config_sha256": hashlib.sha256(b"config").hexdigest(),
        },
    )
    object_path = (
        tmp_path / "artifact-objects" / record.object_reference.sha256[:2]
        / record.object_reference.sha256
    )
    object_path.write_bytes(b"tampered feature")
    with pytest.raises(ArtifactArchiveError, match="HASH_OR_SIZE_MISMATCH"):
        archive.restore_artifact(record.artifact_id, tmp_path / "restore.npy")


def test_checkpoint_selection_requires_auditable_selection_reason(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "checkpoint.pt"
    source.write_bytes(b"checkpoint")
    with pytest.raises(ArtifactArchiveError, match="CHECKPOINT_SELECTION_EVIDENCE_REQUIRED"):
        archive.put_checkpoint(
            source,
            experiment_id="exp-one",
            run_id="run-one",
            model_version="m1",
            selected=True,
            metadata={"checkpoint_role": "best"},
        )


def test_archive_rejects_patient_path_or_unapproved_metadata_fields(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "feature.bin"
    source.write_bytes(b"feature")
    with pytest.raises(ArtifactArchiveError, match="METADATA_FIELD_NOT_ALLOWED"):
        archive.put_file(
            source,
            experiment_id="exp-one",
            run_id="run-one",
            artifact_kind="FEATURE_MATRIX",
            media_type="application/octet-stream",
            retention_class="REUSABLE_FEATURE",
            metadata={"patient_id": "must-not-be-stored"},
        )


def test_archive_deduplicates_objects_but_keeps_run_references(tmp_path):
    archive = _archive(tmp_path)
    first = archive.put_bytes(
        b"same immutable object",
        experiment_id="exp-one",
        run_id="run-one",
        artifact_kind="FEATURE_MATRIX",
        media_type="application/octet-stream",
        retention_class="REUSABLE_FEATURE",
        metadata={
            "pathway_id": "bcqe",
            "pathway_version": "0.1.0",
            "source_sha256": hashlib.sha256(b"source").hexdigest(),
            "transform_sha256": hashlib.sha256(b"transform").hexdigest(),
            "config_sha256": hashlib.sha256(b"config").hexdigest(),
        },
    )
    second = archive.put_bytes(
        b"same immutable object",
        experiment_id="exp-two",
        run_id="run-two",
        artifact_kind="FEATURE_MATRIX",
        media_type="application/octet-stream",
        retention_class="REUSABLE_FEATURE",
        metadata={
            "pathway_id": "bcqe",
            "pathway_version": "0.1.0",
            "source_sha256": hashlib.sha256(b"source").hexdigest(),
            "transform_sha256": hashlib.sha256(b"transform").hexdigest(),
            "config_sha256": hashlib.sha256(b"config").hexdigest(),
        },
    )
    stats = archive.stats()
    assert first.artifact_id != second.artifact_id
    assert stats.artifact_count == 2
    assert stats.unique_object_count == 1
    assert stats.unique_object_bytes == len(b"same immutable object")


def test_reusable_feature_requires_source_and_transform_provenance(tmp_path):
    archive = _archive(tmp_path)
    source = tmp_path / "feature.npy"
    source.write_bytes(b"derived feature")

    with pytest.raises(ArtifactArchiveError, match="REUSABLE_FEATURE_PROVENANCE_REQUIRED"):
        archive.put_file(
            source,
            experiment_id="exp-one",
            run_id="run-one",
            artifact_kind="FEATURE_MATRIX",
            media_type="application/octet-stream",
            retention_class="REUSABLE_FEATURE",
            metadata={"pathway_id": "bcqe", "pathway_version": "0.1.0"},
        )


def test_unprovenanced_reusable_feature_bytes_are_rejected_before_object_write(tmp_path):
    archive = _archive(tmp_path)
    with pytest.raises(ArtifactArchiveError, match="REUSABLE_FEATURE_PROVENANCE_REQUIRED"):
        archive.put_bytes(
            b"unprovenanced features",
            experiment_id="exp-one",
            run_id="run-one",
            artifact_kind="FEATURE_MATRIX",
            media_type="application/octet-stream",
            retention_class="REUSABLE_FEATURE",
        )
    assert not list((tmp_path / "artifact-objects").glob("*/*"))


def test_unselected_checkpoint_bytes_are_rejected_before_object_write(tmp_path):
    archive = _archive(tmp_path)
    with pytest.raises(ArtifactArchiveError, match="CHECKPOINT_SELECTION_EVIDENCE_REQUIRED"):
        archive.put_bytes(
            b"checkpoint without selection evidence",
            experiment_id="exp-one",
            run_id="run-one",
            artifact_kind="MODEL_CHECKPOINT",
            media_type="application/octet-stream",
            retention_class="SELECTED_CHECKPOINT",
            metadata={"checkpoint_role": "best-validation"},
        )
    assert not list((tmp_path / "artifact-objects").glob("*/*"))
