import pytest

from tests import helpers as h


@pytest.fixture
def mx_root(tmp_path):
    root = tmp_path / "mx"
    h.make_mammo_mx(root)
    return root


@pytest.fixture
def vindr_root(tmp_path):
    root = tmp_path / "vindr"
    h.make_vindr(root)
    return root


@pytest.fixture
def mx(mx_root):
    return h.build("mammo_mx", mx_root, "zenodo-17740027", metadata_csv="metadata.csv")


@pytest.fixture
def vindr(vindr_root):
    return h.build("vindr_mammo", vindr_root, "1.0.0")


COMMIT = "a" * 40


@pytest.fixture
def vindr_detection_run(vindr_root):
    from oncoprecision_lab.compatibility.routing import Router
    from oncoprecision_lab.experiments.manifest import EvaluationProtocol
    from oncoprecision_lab.foundation.enums import CodeState
    from oncoprecision_lab.integration.pipelines import DetectionPipeline
    from oncoprecision_lab.integration.ports import ContextChannel
    from tests.doubles import EchoEngine
    profile, manifest, snap, rep = h.build("vindr_mammo", vindr_root, "1.0.0")
    engines = {ContextChannel.RAW: EchoEngine("raw_detector"), ContextChannel.A1_ANATOMY: EchoEngine("ctx_detector")}
    protocol = EvaluationProtocol(name="froc-sealed", protocol_hash="b" * 64, metrics=("FROC",), test_dataset_ids=("vindr_mammo",))
    pipe = DetectionPipeline(router=Router(), profile=profile, snapshot=snap, file_manifest=manifest, report=rep,
                             config={"dicom_conformance_audited": True})
    run = pipe.run(engines, protocol=protocol, experiment_id="exp-det-1", code_commit=COMMIT, code_state=CodeState.CLEAN,
                   preprocessing_versions={"preproc": "1.0.0"}, seeds={"global": 42})
    return run, snap, engines, manifest
