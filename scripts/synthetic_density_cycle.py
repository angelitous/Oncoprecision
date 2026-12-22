"""Generate synthetic DICOMs and execute initial + repeat local density-training cycles."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian
from oncoprecision.datasets.splits import _canonical_sha256, create_patient_group_splits
from oncoprecision.training.density import train_density_model


def _uid(value: str) -> str:
    number=int.from_bytes(hashlib.sha256(value.encode("utf-8")).digest()[:16],"big")
    return f"2.25.{number}"


def _pixels(class_index: int, patient_index: int, view_index: int) -> np.ndarray:
    rng=np.random.default_rng(20261222+class_index*100_000+patient_index*10+view_index)
    size=64
    yy,xx=np.mgrid[:size,:size]
    scale=35.0+class_index*70.0
    values=(
        (class_index+1)*700.0
        +(class_index+1)*30.0*np.sin((xx+patient_index*0.3)/(5.2-class_index*0.3))
        +scale*np.cos((yy+view_index*2.0)/(4.0-class_index*0.2))
        +rng.normal(0.0,scale,size=(size,size))
    )
    values[:3,:]=0
    values[-3:,:]=0
    return np.clip(values,1,65535).astype(np.uint16)


def _write_dicom(path:Path,pixels:np.ndarray,*,patient_id:str,study_uid:str,laterality:str,view:str)->None:
    meta=FileMetaDataset()
    meta.MediaStorageSOPClassUID="1.2.840.10008.5.1.4.1.1.1.2"
    meta.MediaStorageSOPInstanceUID=_uid(path.name+":sop")
    meta.TransferSyntaxUID=ExplicitVRLittleEndian
    meta.ImplementationClassUID=_uid("oncoprecision-synthetic-implementation")
    ds=FileDataset(str(path),{},file_meta=meta,preamble=b"\0"*128)
    ds.SOPClassUID=meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID=meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID=study_uid
    ds.SeriesInstanceUID=_uid(path.name+":series")
    ds.PatientID=patient_id
    ds.PatientName="SYNTHETIC^ONLY"
    ds.Modality="MG"
    ds.ImageLaterality=laterality
    ds.Laterality=laterality
    ds.ViewPosition=view
    ds.ImageType=["ORIGINAL","PRIMARY"]
    ds.PresentationIntentType="FOR PRESENTATION"
    ds.BurnedInAnnotation="NO"
    ds.Rows,ds.Columns=pixels.shape
    ds.SamplesPerPixel=1
    ds.PhotometricInterpretation="MONOCHROME2"
    ds.BitsAllocated=16
    ds.BitsStored=16
    ds.HighBit=15
    ds.PixelRepresentation=0
    ds.PixelData=np.ascontiguousarray(pixels).tobytes(order="C")
    ds.save_as(path,enforce_file_format=True)


def _build_dataset(data_root:Path,patients_per_class:int=50)->tuple[Path,dict]:
    dicom_root=data_root/"dicom"
    dicom_root.mkdir(parents=True,exist_ok=False)
    entries=[]
    for class_index in range(4):
        for patient_index in range(patients_per_class):
            token=hashlib.sha256(
                f"synthetic-density:{class_index}:{patient_index}".encode("utf-8")
            ).hexdigest()[:32]
            patient_id=f"synthetic-{token}"
            patient_internal_id=f"p_{token}"
            study_uid=_uid(patient_id+":study")
            for view_index,view in enumerate(("CC","MLO")):
                image=_pixels(class_index,patient_index,view_index)
                path=dicom_root/f"{class_index}-{patient_index:03d}-{view}.dcm"
                _write_dicom(
                    path,image,patient_id=patient_id,study_uid=study_uid,
                    laterality="L" if view_index==0 else "R",view=view,
                )
                entries.append({
                    "image_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                    "pixel_sha256":hashlib.sha256(np.ascontiguousarray(image).tobytes(order="C")).hexdigest(),
                    "patient_internal_id":patient_internal_id,
                    "density_index":class_index,
                    "density_code":f"D{class_index+1}",
                    "density_label":f"SYNTHETIC_D{class_index+1}",
                })
    entries.sort(key=lambda item:item["image_sha256"])
    manifest={
        "schema_version":"1.0",
        "dataset_id":"synthetic-mammo-density-cycle-v1",
        "admission_status":"ACCEPTED",
        "full_cohort_archive_coverage":True,
        "synthetic_only":True,
        "data_scope":"SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "source_description":"Synthetic mammography-shaped Part 10 DICOMs; no patient or clinical source.",
        "patient_count":patients_per_class*4,
        "image_count":len(entries),
        "entries":entries,
    }
    manifest["manifest_sha256"]=_canonical_sha256(manifest)
    path=data_root/"synthetic-density-manifest.json"
    path.write_text(json.dumps(manifest,sort_keys=True,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    return path,manifest


def _write_protocol(path:Path)->None:
    payload={
        "schema_version":"1.0",
        "protocol_id":"synthetic-density-calibration-cycle-v1",
        "task_id":"bcqe-reader-density-agreement",
        "pathway_id":"bcqe-composition",
        "version":"1.0.0",
        "status":"SYNTHETIC_VALIDATION_ONLY",
        "synthetic_only":True,
        "intended_use":"SYNTHETIC_SOFTWARE_VALIDATION_NOT_RESEARCH_OR_CLINICAL_EVIDENCE",
        "split_unit":"PATIENT",
        "split_strategy":"PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "calibration":{
            "method":"SCALAR_TEMPERATURE_SCALING",
            "model_selection_partition":"PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET",
            "fit_partition":"VALIDATION_CALIBRATION_HOLDOUT",
            "minimum_calibration_holdout_patients":10,
            "minimum_calibration_holdout_images":20,
            "deterministic_patient_group_assignment":"HASH_ORDERED_STRATIFIED_CARVEOUT_V1",
            "class_order":["D1","D2","D3","D4"],
            "sealed_test_access":"PROHIBITED_DURING_FIT",
            "refit_on_test":False,
        },
        "sealed_test_policy":"ONE_FINAL_EVALUATION_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE",
    }
    path.write_text(json.dumps(payload,sort_keys=True,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")


def run_cycle(workdir:Path,repository_root:Path)->dict:
    workdir=workdir.expanduser().absolute()
    if workdir.is_symlink() or any(parent.is_symlink() for parent in workdir.parents):
        raise ValueError("SYNTHETIC_WORKDIR_SYMLINK_REJECTED")
    repo=repository_root.expanduser().resolve(strict=True)
    try:
        workdir.resolve(strict=False).relative_to(repo)
    except ValueError:
        pass
    else:
        raise ValueError("SYNTHETIC_WORKDIR_MUST_REMAIN_OUTSIDE_REPOSITORY")
    if workdir.exists() and any(workdir.iterdir()):
        raise ValueError("SYNTHETIC_WORKDIR_MUST_BE_EMPTY")
    workdir.mkdir(parents=True,exist_ok=True)
    data_root=workdir/"synthetic-data"
    data_root.mkdir()
    manifest_path,dataset=_build_dataset(data_root)
    split_path=workdir/"patient-splits.json"
    split=create_patient_group_splits(
        dataset_manifest_path=manifest_path,output_path=split_path,seed=20261222
    )
    protocol_path=workdir/"synthetic-density-protocol.json"
    _write_protocol(protocol_path)
    common={
        "data_root":data_root,
        "dataset_manifest_path":manifest_path,
        "split_manifest_path":split_path,
        "repository_root":repo,
        "protocol_path":protocol_path,
        "image_size":128,
        "batch_size":24,
        "patience":2,
        "learning_rate":0.001,
        "weight_decay":0.0001,
        "label_smoothing":0.03,
        "seed":20261222,
        "bootstrap_draws":100,
    }
    initial=train_density_model(
        **common,output_dir=workdir/"density-training-initial",max_epochs=4
    )
    initial_output=workdir/"density-training-initial"
    evaluation=json.loads((initial_output/"evaluation.json").read_text(encoding="utf-8"))
    calibration=json.loads((initial_output/"calibration.json").read_text(encoding="utf-8"))
    run_manifest=json.loads((initial_output/"run_manifest.json").read_text(encoding="utf-8"))
    declared=run_manifest.pop("run_manifest_sha256")
    if declared!=_canonical_sha256(run_manifest):
        raise RuntimeError("SYNTHETIC_RUN_MANIFEST_HASH_MISMATCH")
    if not (initial_output/"best_model.pt").is_file():
        raise RuntimeError("SYNTHETIC_MODEL_CHECKPOINT_MISSING")
    if calibration.get("fit_partition")!="VALIDATION_CALIBRATION_HOLDOUT":
        raise RuntimeError("SYNTHETIC_CALIBRATION_PARTITION_INVALID")
    if run_manifest.get("synthetic_only") is not True or evaluation.get("clinical_validation") is not False:
        raise RuntimeError("SYNTHETIC_SCOPE_OR_CLINICAL_ASSERTION_INVALID")
    if initial.get("test_evaluation_status")!="TEST_EVALUATED_ONCE_AFTER_CHECKPOINT_AND_CALIBRATOR_FREEZE":
        raise RuntimeError("SYNTHETIC_INITIAL_TEST_EVALUATION_MISSING")

    # Second cycle proves local retraining does not consume test a second time.
    retrain=train_density_model(
        **common,output_dir=workdir/"density-training-retrain",max_epochs=2
    )
    if retrain.get("test_evaluation_status")!="TEST_PREVIOUSLY_CONSUMED_NOT_REOPENED":
        raise RuntimeError("RETRAINING_REOPENED_OR_REPORTED_SEALED_TEST")
    if retrain.get("test_qwk") is not None or retrain.get("test_qwk_uncalibrated") is not None:
        raise RuntimeError("RETRAINING_REUSED_PRIOR_TEST_METRICS")

    report={
        "status":"SYNTHETIC_SOFTWARE_VALIDATION_ONLY",
        "dataset_id":dataset["dataset_id"],
        "patient_count":dataset["patient_count"],
        "image_count":dataset["image_count"],
        "split_patient_counts":split["patient_counts_by_split"],
        "initial_training_status":evaluation["status"],
        "calibration_status":calibration["status"],
        "calibration_temperature":calibration["temperature"],
        "calibration_fit_partition":calibration["fit_partition"],
        "initial_test_evaluation_status":initial["test_evaluation_status"],
        "retraining_test_evaluation_status":retrain["test_evaluation_status"],
        "retraining_test_qwk":retrain["test_qwk"],
        "initial_test_qwk_uncalibrated":initial["test_qwk_uncalibrated"],
        "initial_test_qwk_calibrated":initial["test_qwk"],
        "model_sha256":initial["model_sha256"],
        "run_manifest_sha256":declared,
        "clinical_validation":False,
    }
    (workdir/"SYNTHETIC_CYCLE_REPORT.json").write_text(
        json.dumps(report,sort_keys=True,indent=2,ensure_ascii=False)+"\n",encoding="utf-8"
    )
    return report


def main(argv:list[str]|None=None)->int:
    parser=argparse.ArgumentParser(description="Run synthetic DICOM density training, calibration and safe retraining.")
    parser.add_argument("--workdir",type=Path,required=True)
    parser.add_argument("--repo-root",type=Path,default=Path(__file__).resolve().parents[1])
    args=parser.parse_args(argv)
    try:
        report=run_cycle(args.workdir,args.repo_root)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
        print(json.dumps({"status":"FAILED","reason_code":str(exc)[:120],"clinical_validation":False},indent=2))
        return 2
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
