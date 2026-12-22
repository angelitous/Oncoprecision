from __future__ import annotations
import numpy as np
import pytest
from oncoprecision.training.calibration import (
    ProbabilityCalibrationError, apply_temperature_scaling,
    fit_temperature_scaling, validate_calibration_report,
)


def _fixture():
    labels=np.tile(np.arange(4,dtype=np.int64),20)
    probs=np.full((labels.size,4),0.08,dtype=np.float64)
    probs[np.arange(labels.size),labels]=0.76
    probs/=probs.sum(axis=1,keepdims=True)
    patients=np.asarray([f"p_{i//2:032x}" for i in range(labels.size)])
    return labels,probs,patients


def _hashes():
    return {
        "dataset_manifest_sha256":"a"*64,
        "split_manifest_sha256":"b"*64,
        "model_sha256":"c"*64,
        "protocol_sha256":"d"*64,
    }


def test_calibration_fit_is_bound_to_patient_disjoint_validation_holdout():
    y,p,patients=_fixture()
    result=fit_temperature_scaling(
        p,y,patients,partition="VALIDATION_CALIBRATION_HOLDOUT",**_hashes()
    )
    assert result.status in {"CALIBRATED","CALIBRATION_NOT_IMPROVED"}
    assert result.report["fit_partition"]=="VALIDATION_CALIBRATION_HOLDOUT"
    assert result.report["validation_patient_count"]==40
    assert validate_calibration_report(result.report)==[]
    assert all(patient not in str(result.report) for patient in patients)


def test_temperature_scaling_preserves_probability_simplex():
    p=np.asarray([[0.7,0.2,0.05,0.05],[0.1,0.2,0.3,0.4]])
    q=apply_temperature_scaling(p,1.7)
    assert np.all(np.isfinite(q)) and np.all(q>=0)
    assert np.allclose(q.sum(axis=1),1.0,atol=1e-10)


@pytest.mark.parametrize("partition",["TRAIN","VALIDATION","TEST","SEALED_TEST","test"])
def test_calibration_rejects_wrong_partition(partition):
    y,p,patients=_fixture()
    with pytest.raises(ProbabilityCalibrationError,match="CALIBRATION_REQUIRES_DISJOINT_VALIDATION_HOLDOUT"):
        fit_temperature_scaling(
            p,y,patients,partition=partition,**_hashes()
        )


def test_small_holdout_returns_identity_and_noncalibrated_status():
    y,p,patients=_fixture()
    result=fit_temperature_scaling(
        p[:8],y[:8],patients[:8],
        partition="VALIDATION_CALIBRATION_HOLDOUT",**_hashes()
    )
    assert result.status=="NOT_CALIBRATED_INSUFFICIENT_VALIDATION_COHORT"
    assert result.temperature==1.0


def test_invalid_probabilities_and_provenance_are_rejected():
    y,p,patients=_fixture()
    invalid=p.copy()
    invalid[0,0]=1.5
    with pytest.raises(ProbabilityCalibrationError,match="CALIBRATION_PROBABILITIES_INVALID"):
        fit_temperature_scaling(
            invalid,y,patients,partition="VALIDATION_CALIBRATION_HOLDOUT",**_hashes()
        )


def test_report_detects_partition_and_hash_tampering():
    y,p,patients=_fixture()
    result=fit_temperature_scaling(
        p,y,patients,partition="VALIDATION_CALIBRATION_HOLDOUT",**_hashes()
    )
    tampered=dict(result.report)
    tampered["fit_partition"]="TEST"
    tampered["model_sha256"]="invalid"
    errors=validate_calibration_report(tampered)
    assert "CALIBRATION_REPORT_PARTITION_INVALID" in errors
    assert "CALIBRATION_REPORT_MODEL_SHA256_INVALID" in errors
