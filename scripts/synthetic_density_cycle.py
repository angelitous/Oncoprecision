"""Generate and execute an end-to-end SYNTHETIC-ONLY density training/calibration cycle.

This script creates no patient data and downloads nothing. It exercises the canonical
DICOM reader, patient split generator, density trainer, validation-only calibrator,
sealed-test receipt and output hash manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from oncoprecision.datasets.splits import (
    _canonical_sha256,
    create_patient_group_splits,
)
from oncoprecision.training.density import train_density_model


def _synthetic_pixels(class_index: int, patient_index: int, view_index: int) -> np.ndarray:
    rng = np.random.default_rng(20261222 + class_index * 100_000 + patient_index * 10 + view_index)
    size = 64
    yy, xx = np.mgrid[0:size, 0:size]
    base = (class_index + 1) * 700.0
    texture_scale = 40.0 + class_index * 85.0
    coarse = np.sin((xx + patient_index) / (5.0 - class_index * 0.35))
    fine = np.cos((yy + view_index * 3) / (3.8 - class_index * 0.25))
    noise = rng.normal(0.0, texture_scale, size=(size, size))
    values = base + (class_index + 1) * 35.0 * coarse + texture_scale * fine + noise
    values[:4, :] = 0
    values[-4:, :] = 0
    return np.clip(values, 1, 65535).astype(np.uint16)


def _write_synthetic_dicom(path: Path, pixels: np.ndarray, laterality: str, view: str) -> None:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = generate_uid()
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientID = "SYNTHETIC_ONLY"
    ds.Modality = "MG"
    ds.ImageLaterality = laterality
    ds.Laterality = laterality
    ds.ViewPosition = view
    ds.ImageType = ["ORIGINAL", "PRIMARY"]
    ds.PresentationIntentType = "FOR PRESENTATION"
    ds.BurnedInAnnotation = "NO"
    ds.Rows, ds.Columns = pixels.shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.PixelData = np.ascontiguousarray(pixels).tobytes(order="C")
    ds.save_as(path, enforce_file_format=True)


def _build_dataset(root: Path, patients_per_class: int = 50) -> tuple[Path, dict]:
    dicom_root = root / "dicom"
    dicom_root.mkdir(parents=True, exist_ok=False)
    entries: list[dict] = []
    for class_index in range(4):
        for patient_index in range(patients_per_class):
            patient_token = hashlib.sha256(
                f"synthetic-density:{class_index}:{patient_index}".encode("utf-8")
            ).hexdigest()[:32]
            patient_internal_id = f"p_{patient_token}"
            for view_index, view in enumerate(("CC", "MLO")):
                pixels = _synthetic_pixels(class_index, patient_index, view_index)
                path = dicom_root / f"synthetic-{class_index}-{patient_index}-{view}.dcm"
                _write_synthetic_dicom(
                    path,
                    pixels,
                    laterality="L" if view_index == 0 else "R",
                    view=view,
                )
                file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
                pixel_sha = hashlib.sha256(
                    np.ascontiguousarray(pixels).tobytes(order="C")
                ).hexdigest()
                entries.append({
                    "image_sha256": file_sha,
                    "pixel_sha256": pixel_sha,
                    "patient_internal_id": patient_internal_id,
                    "density_index": class_index,
                    "density_code": f"D{class_index + 1}",
                })
    entries.sort(key=lambda item: item["image_sha256"])
    payload = {
        "schema_version": "1.0",
        "dataset_id": "synthetic-mammo-density-cycle-v1",
        "admission_status": "ACCEPTED",
        "full_cohort_archive_coverage": True,
        "synthetic_only": True,
        "data_scope": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "source_description": "Deterministic synthetic 2D mammography-shaped DICOM fixtures; not patient images.",
        "patient_count": patients_per_class * 4,
        "image_count": len(entries),
        "entries": entries,
    }
    payload["manifest_sha256"] = _canonical_sha256(payload)
    manifest_path = root / "dataset_manifest.json"
    manifest_path.write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest_path, payload


def _write_synthetic_protocol(path: Path) -> None:
    payload = {
        "schema_version": "1.0",
        "protocol_id": "synthetic-density-calibration-cycle-v1",
        "task_id": "bcqe-reader-density-agreement",
        "status": "SYNTHETIC_VALIDATION_ONLY",
        "synthetic_only": True,
        "intended_use": "SOFTWARE_VALIDATION_NOT_RESEARCH_OR_CLINICAL_EVIDENCE",
        "reference_standard": "Synthetic generator class index D1-D4",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "calibration_fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
        "calibration": {
            "method": "SCALAR_TEMPERATURE_SCALING",
            "fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
            "model_selection_partition": "PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET",
            "sealed_test_access": "PROHIBITED_DURING_FIT",
            "refit_on_test": False,
        },
        "sealed_test_policy": "ONE_FINAL_EVALUATION_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE",
    }
    path.write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def run_cycle(workdir: Path, repository_root: Path) -> dict:
    if workdir.is_symlink() or any(parent.is_symlink() for parent in workdir.parents):
        raise ValueError("SYNTHETIC_WORKDIR_SYMLINK_REJECTED")
    workdir = workdir.expanduser().absolute()
    repo = repository_root.expanduser().resolve(strict=True)
    try:
        workdir.resolve(strict=False).relative_to(repo)
    except ValueError:
        pass
    else:
        raise ValueError("SYNTHETIC_WORKDIR_MUST_BE_OUTSIDE_REPOSITORY")
    if workdir.exists() and any(workdir.iterdir()):
        raise ValueError("SYNTHETIC_WORKDIR_MUST_BE_EMPTY")
    workdir.mkdir(parents=True, exist_ok=True)
    data_root = workdir / "synthetic-data"
    data_root.mkdir()
    manifest_path, dataset_manifest = _build_dataset(data_root)
    split_path = workdir / "patient-splits.json"
    split = create_patient_group_splits(
        dataset_manifest_path=manifest_path,
        output_path=split_path,
        seed=20261222,
    )
    protocol_path = workdir / "synthetic-density-protocol.json"
    _write_synthetic_protocol(protocol_path)
    output_dir = workdir / "model-run"
    result = train_density_model(
        data_root=data_root,
        dataset_manifest_path=manifest_path,
        split_manifest_path=split_path,
        output_dir=output_dir,
        repository_root=repo,
        protocol_path=protocol_path,
        image_size=128,
        batch_size=24,
        max_epochs=4,
        patience=2,
        learning_rate=0.001,
        weight_decay=0.0001,
        label_smoothing=0.03,
        seed=20261222,
        bootstrap_draws=100,
    )
    evaluation = json.loads((output_dir / "evaluation.json").read_text(encoding="utf-8"))
    calibration = json.loads((output_dir / "calibration.json").read_text(encoding="utf-8"))
    run_manifest = json.loads((output_dir / "run_manifest.json").read_text(encoding="utf-8"))
    declared = run_manifest.pop("run_manifest_sha256")
    if declared != _canonical_sha256(run_manifest):
        raise RuntimeError("SYNTHETIC_RUN_MANIFEST_HASH_MISMATCH")
    if not (output_dir / "best_model.pt").is_file():
        raise RuntimeError("SYNTHETIC_MODEL_CHECKPOINT_MISSING")
    if calibration.get("fit_partition") != "VALIDATION_CALIBRATION_HOLDOUT":
        raise RuntimeError("SYNTHETIC_CALIBRATION_PARTITION_INVALID")
    if run_manifest.get("synthetic_only") is not True:
        raise RuntimeError("SYNTHETIC_RUN_SCOPE_NOT_PRESERVED")
    if evaluation.get("clinical_validation") is not False:
        raise RuntimeError("SYNTHETIC_CYCLE_CLAIMS_CLINICAL_VALIDATION")
    if (
        result.get("test_evaluated_in_this_run") is not True
        or run_manifest.get("test_evaluated_in_this_run") is not True
        or evaluation.get("test_evaluated_in_this_run") is not True
    ):
        raise RuntimeError("SYNTHETIC_SEALED_TEST_WAS_NOT_EVALUATED_ON_FIRST_RUN")
    for relative_path, expected_sha256 in run_manifest.get("artifacts", {}).items():
        artifact_path = output_dir / relative_path
        if not artifact_path.is_file():
            raise RuntimeError("SYNTHETIC_RUN_ARTIFACT_MISSING:" + relative_path)
        actual_sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
        if actual_sha256 != expected_sha256:
            raise RuntimeError("SYNTHETIC_RUN_ARTIFACT_HASH_MISMATCH:" + relative_path)
    summary = {
        "status": "SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "dataset_id": dataset_manifest["dataset_id"],
        "patient_count": dataset_manifest["patient_count"],
        "image_count": dataset_manifest["image_count"],
        "split_patient_counts": split["patient_counts_by_split"],
        "training_status": evaluation["status"],
        "calibration_status": calibration["status"],
        "temperature": calibration["temperature"],
        "calibration_fit_partition": calibration["fit_partition"],
        "test_qwk_uncalibrated": result["test_qwk_uncalibrated"],
        "test_qwk_calibrated": result["test_qwk"],
        "model_sha256": result["model_sha256"],
        "run_manifest_sha256": declared,
        "output_dir": str(output_dir),
        "clinical_validation": False,
    }
    (workdir / "SYNTHETIC_CYCLE_REPORT.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute a full local synthetic DICOM density-training and validation-calibration cycle."
    )
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args(argv)
    try:
        report = run_cycle(args.workdir, args.repo_root)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(json.dumps({
            "status": "FAILED",
            "reason_code": str(exc)[:120],
            "clinical_validation": False,
        }, indent=2))
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
