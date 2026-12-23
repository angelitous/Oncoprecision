from __future__ import annotations

import hashlib
import json
from pathlib import Path

from oncoprecision.experiments.remote_bundle import prepare_remote_fcm_experiment


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_file(path: Path, value) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def test_prepare_remote_fcm_bundle_is_self_validating_and_never_copies_source_images(
    tmp_path, monkeypatch
):
    import oncoprecision.experiments.remote_bundle as module

    root = tmp_path / "repo"
    (root / "src" / "oncoprecision").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='oncoprecision'\n", encoding="utf-8")
    protocol_path = _json_file(root / "protocol.json", {"protocol": "frozen-fixture"})
    freeze_path = _json_file(root / "freeze-record.json", {"freeze": "fixture"})
    pathway_path = _json_file(root / "pathway.json", {"pathway": "fixture"})
    evidence_path = _json_file(root / "evidence.json", {"evidence": "fixture"})
    source_audit_path = _json_file(root / "source-audit.json", {"source_audit": "fixture"})
    matrix_path = _json_file(root / "validation-matrix.json", {"matrix": "fixture"})

    protocol = {
        "protocol_id": "bcqe-fcm-exploratory-protocol-v1",
        "pathway_id": "bcqe-composition",
        "version": "1.0.0",
        "status": "FROZEN",
        "data_scope": "RESEARCH_COHORT",
        "patient_grouping_key": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "primary_endpoint": "Descriptive TRAIN clustering stability.",
        "reference_standard": "NONE_FOR_UNSUPERVISED_EXPLORATION",
        "statistical_analysis_plan": "No density or BI-RADS fitting labels; no TEST image access.",
    }
    frozen = {
        "protocol": protocol,
        "protocol_path": protocol_path,
        "protocol_file_sha256": _sha("protocol-file"),
        "freeze_path": freeze_path,
        "freeze": {"signature_status": "UNSIGNED"},
        "pathway": pathway_path,
        "evidence": evidence_path,
        "source_audit": source_audit_path,
        "matrix": matrix_path,
    }
    monkeypatch.setattr(module, "_frozen_protocol", lambda *_args, **_kwargs: frozen)
    monkeypatch.setattr(module, "compute_protocol_sha256", lambda _protocol: _sha("protocol-canonical"))
    monkeypatch.setattr(
        module,
        "_git_snapshot",
        lambda _root: {"code_commit_sha": "a" * 40, "code_tree_sha": "b" * 40},
    )

    external = tmp_path / "external"
    audit_dir = external / "audit"
    audit_dir.mkdir(parents=True)
    record_path = _json_file(external / "dataset-record.json", {"record": "accepted-fixture"})
    split_groups = []
    for index in range(20):
        split_groups.append({
            "group_sha256": _sha(f"patient-{index}"),
            "partition": "TRAIN" if index < 14 else "VALIDATION" if index < 17 else "TEST",
        })
    split = {
        "schema_version": "1.0",
        "split_id": "fcm-test-seed-7",
        "dataset_manifest_sha256": _sha("remote-dataset-manifest"),
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": protocol["split_strategy"],
        "sealed_test_policy": protocol["sealed_test_policy"],
        "groups": split_groups,
    }
    split_path = _json_file(external / "patient-split.json", split)
    audit_files = {}
    for key, filename in module._AUDIT_NAMES.items():
        audit_files[key] = _json_file(audit_dir / filename, {"fixture": key})

    source = {
        "record_path": record_path,
        "audit_dir": audit_dir,
        "audit_files": audit_files,
        "manifest": {"manifest_sha256": split["dataset_manifest_sha256"]},
        "report": {},
        "receipt": {},
        "split": split,
        "split_path": split_path,
        "split_sha256": hashlib.sha256(split_path.read_bytes()).hexdigest(),
        "split_counts": {"TRAIN": 14, "VALIDATION": 3, "TEST": 3},
        "patient_count": 20,
        "image_count": 20,
    }
    monkeypatch.setattr(module, "_source_inputs", lambda *_args, **_kwargs: source)

    report = prepare_remote_fcm_experiment(
        dataset_record_path=record_path,
        audit_output_dir=audit_dir,
        split_manifest_path=split_path,
        protocol_snapshot_path=protocol_path,
        repository_root=root,
        experiment_id="remote-fcm-fixture-001",
        seed=7,
        minimum_patients=20,
        output_root=".oncoprecision/remote-bcqe-experiments",
    )

    assert report["status"] == "PREPARED"
    assert report["validation"]["status"] == "PASS"
    assert report["validation"]["whole_archive_downloaded"] is False
    assert report["validation"]["test_pixels_accessed"] is False
    assert report["patient_counts_by_split"] == {"TRAIN": 14, "VALIDATION": 3, "TEST": 3}
    bundle_root = Path(report["bundle_directory"])
    assert (bundle_root / "configuration.json").is_file()
    assert (bundle_root / "endpoint-contract.json").is_file()
    assert (bundle_root / "split-audit.json").is_file()
    assert not list(bundle_root.rglob("*.dcm"))
    assert not list(bundle_root.rglob("Metadata.csv"))
