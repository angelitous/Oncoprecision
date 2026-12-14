"""Adversarial and end-to-end tests for evidence-bound experiment bundles."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import oncoprecision.experiments.bundle as bundle_module
from oncoprecision.experiments.bundle import (
    ExperimentBundleError,
    _validate_split,
    build_split_audit,
    validate_experiment_bundle,
)
from oncoprecision.experiments.registry import (
    ExperimentManifest,
    ExperimentRegistry,
    ExperimentRegistryError,
    canonical_sha256,
)
from oncoprecision.research_os import freeze_protocol
from oncoprecision.research_sources import SOURCE_AUDIT_REGISTRY_ID
from tests.test_intake import authorized_synthetic_record, make_dicom
from tests.test_run_verification import _create_run


GIT_COMMIT = "3" * 40
GIT_TREE = "4" * 40
SOURCE_COMMIT = "1" * 40


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _make_source(tmp_path: Path, count: int = 1) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    for index in range(count):
        make_dicom(
            source / f"synthetic-{index + 1}.dcm",
            patient_id=f"SYNTHETIC_PATIENT_{index + 1}",
        )
    return source


def _make_protocol(data_scope: str) -> dict:
    if data_scope == "SYNTHETIC_SOFTWARE_FIXTURES":
        grouping = "NOT_APPLICABLE"
        split_strategy = "NO_SPLIT_SOFTWARE_CONTRACT_TEST"
        sealed_policy = "NO_CLINICAL_TEST_SET"
    else:
        grouping = "PATIENT"
        split_strategy = "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST"
        sealed_policy = "NO_TEST_ACCESS_BEFORE_FREEZE"
    return {
        "schema_version": "1.0",
        "protocol_id": "intake-governance-bundle-v1",
        "pathway_id": "dataset-intake-governance",
        "version": "1.0.0",
        "status": "DRAFT",
        "data_scope": data_scope,
        "hypothesis": "Synthetic bundle fixtures verify that source, protocol, split and code bindings are reconciled before experiment registration.",
        "population": "Synthetic Part 10 mammography fixtures only; no patient cohort or clinical claim.",
        "inclusion_criteria": [
            "Source is generated deterministically by the repository test suite.",
            "No real patient or institutional data are present.",
        ],
        "exclusion_criteria": [
            "Any real patient image.",
            "Any unverified or unsupported source object.",
        ],
        "dataset_reference": "Synthetic DICOM regression fixtures.",
        "reference_standard": "Deterministic software assertions for run integrity and per-file lineage; not a clinical reference standard.",
        "primary_endpoint": "The supplied experiment bundle is rejected whenever any frozen input or source hash does not reconcile.",
        "secondary_endpoints": [
            "Patient or test-case groups are covered exactly once.",
            "The immutable event registry records the validated bundle hash.",
        ],
        "patient_grouping_key": grouping,
        "split_strategy": split_strategy,
        "statistical_analysis_plan": "Deterministic contract assertions only. No population estimate, inference or clinical performance measure is calculated.",
        "stop_conditions": [
            "Source-intake verification fails.",
            "Protocol freeze receipt does not match the protocol hash.",
            "Split groups overlap or fail source coverage.",
            "The registered code tree differs from the executing source tree.",
        ],
        "sealed_test_policy": sealed_policy,
        "protocol_sha256": None,
        "freeze_record_reference": None,
        "limitations": [
            "This is a software assurance protocol, not a clinical study protocol.",
            "Unsigned local hashes are tamper-evident consistency evidence, not trusted signatures or WORM storage.",
        ],
    }


def _make_workspace(root: Path, *, pathway_status: str = "READY_FOR_IMPLEMENTATION") -> dict:
    pathway_path = root / "docs/research/pathways/dataset-intake-governance/PATHWAY.json"
    evidence_path = root / "docs/research/registry/evidence_registry.json"
    source_audit_path = root / "docs/research/registry/source_audit_registry.json"
    matrix_path = root / "docs/validation/master_validation_matrix.json"
    source_path = "src/oncoprecision/experiments/bundle.py"
    test_path = "tests/test_experiment_bundle.py"
    (root / source_path).parent.mkdir(parents=True, exist_ok=True)
    (root / source_path).write_text("# synthetic workspace fixture\n", encoding="utf-8")
    (root / test_path).parent.mkdir(parents=True, exist_ok=True)
    (root / test_path).write_text("# synthetic workspace fixture\n", encoding="utf-8")

    evidence = {
        "schema_version": "1.0",
        "registry_id": "ONCOPRECISION-EVIDENCE-REGISTRY",
        "evidence": [
            {
                "evidence_id": "synthetic-bundle-contract",
                "source_type": "DOCUMENTATION",
                "title": "Synthetic experiment bundle contract fixture",
                "reference": "https://example.org/onco-bundle-contract",
                "source_version": "1.0",
                "claim": "A synthetic example of a research software contract.",
                "scope": "Software assurance fixtures only.",
                "evidence_level": "SUPPORTED",
                "reviewed_on": "2026-12-13",
                "reviewer_role": "Software verification role",
                "limitations": ["Not an external scientific or clinical reference."],
            }
        ],
    }
    _write_json(evidence_path, evidence)
    source_audit = {
        "schema_version": "1.0",
        "registry_id": SOURCE_AUDIT_REGISTRY_ID,
        "source_records": [
            {
                "source_id": "synthetic-bundle-contract",
                "evidence_id": "synthetic-bundle-contract",
                "source_type": "DOCUMENTATION",
                "title": "Synthetic experiment bundle contract fixture",
                "canonical_reference": "https://example.org/onco-bundle-contract",
                "canonical_identifier": "1.0",
                "version": "1.0",
                "published_on": None,
                "retrieved_on": "2026-12-13",
                "publisher_domain": "example.org",
                "retrieval_status": "BROWSER_REVIEWED_NO_RAW_HASH",
                "metadata_review_status": "REVIEWED",
                "content_review_status": "ABSTRACT_AND_KEY_SECTIONS",
                "source_content_sha256": None,
                "rights_status": "NOT_APPLICABLE",
                "claim_scope": "A synthetic example of a research software contract.",
                "limitations": ["Not an external scientific or clinical reference."],
            }
        ],
    }
    _write_json(source_audit_path, source_audit)

    pathway = {
        "schema_version": "1.0",
        "pathway_id": "dataset-intake-governance",
        "title": "Controlled dataset intake and governance gate",
        "status": pathway_status,
        "research_question": "Can controlled intake preserve traceability and fail closed before processing?",
        "problem": "Unverified source rights or provenance must not silently become authorization.",
        "population_image_domain": "Synthetic DICOM regression fixtures only.",
        "intended_use": "RETROSPECTIVE_RESEARCH_ONLY",
        "mechanism": "Verify protocol, data and source evidence before registration.",
        "observable_data": ["Source hashes", "Governance status", "Per-file outcomes"],
        "method": "Deterministic synthetic software-contract verification.",
        "expected_outputs": ["Verified run", "Split audit", "Immutable experiment receipt"],
        "downstream_consumers": ["Experiment Registry"],
        "dependencies": ["Synthetic DICOM fixtures"],
        "failure_modes": ["Hash mismatch", "Patient grouping leakage", "Blocked pathway"],
        "acceptance_criteria": ["No experiment registers without a fully verified bundle."],
        "evidence_ids": ["synthetic-bundle-contract"],
        "validation_matrix_module_id": "research-operating-system",
        "source_paths": [source_path],
        "test_paths": [test_path],
        "limitations": ["Synthetic software evidence only."],
    }
    _write_json(pathway_path, pathway)
    matrix = {
        "schema_version": "1.0",
        "matrix_version": "test",
        "as_of": "2026-12-13",
        "modules": [
            {
                "module_id": "research-operating-system",
                "evidence_paths": [source_path, test_path],
            }
        ],
    }
    _write_json(matrix_path, matrix)

    protocol_path = root / "docs/research/pathways/dataset-intake-governance/PROTOCOL.json"
    _write_json(protocol_path, _make_protocol("SYNTHETIC_SOFTWARE_FIXTURES"))
    frozen = freeze_protocol(
        protocol_path,
        repository_root=root,
        source_commit=SOURCE_COMMIT,
        rationale="Freeze the synthetic bundle contract for software assurance only.",
        approver_role="Software verification role; no clinical or institutional approval implied",
    )
    return {
        "pathway_path": pathway_path,
        "evidence_registry_path": evidence_path,
        "source_audit_registry_path": source_audit_path,
        "validation_matrix_path": matrix_path,
        "protocol_snapshot_path": root / frozen["protocol_path"],
        "freeze_record_path": root / frozen["freeze_record_path"],
        "freeze": frozen,
    }


def _write_experiment_inputs(
    root: Path,
    workspace: dict,
    intake_run: Path,
    source: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, ExperimentManifest]:
    dataset = json.loads((intake_run / "dataset_manifest.json").read_text(encoding="utf-8"))
    protocol = json.loads(workspace["protocol_snapshot_path"].read_text(encoding="utf-8"))
    experiment_dir = root / "experiments"
    experiment_dir.mkdir(parents=True, exist_ok=True)

    split_groups = [
        {
            "group_sha256": hashlib.sha256(item["file_sha256"].encode("utf-8")).hexdigest(),
            "partition": "TEST",
        }
        for item in dataset["entries"]
    ]
    split_manifest = {
        "schema_version": "1.0",
        "split_id": "synthetic-contract-split-v1",
        "dataset_manifest_sha256": dataset["manifest_sha256"],
        "data_scope": "SYNTHETIC_SOFTWARE_FIXTURES",
        "split_unit": "TEST_CASE",
        "split_strategy": "NO_SPLIT_SOFTWARE_CONTRACT_TEST",
        "sealed_test_policy": "NO_CLINICAL_TEST_SET",
        "groups": split_groups,
    }
    split_path = experiment_dir / "split-manifest.json"
    _write_json(split_path, split_manifest)
    split_audit = build_split_audit(split_path, intake_run, source)
    split_audit_path = experiment_dir / "split-audit.json"
    _write_json(split_audit_path, split_audit)

    endpoint_contract = {
        "schema_version": "1.0",
        "protocol_sha256": protocol["protocol_sha256"],
        "primary_endpoint_id": "bundle-integrity-pass",
        "endpoint_ids": ["bundle-integrity-pass", "group-coverage-pass"],
        "reference_standard_id": "synthetic-software-contract-assertions",
        "reference_standard_statement": protocol["reference_standard"],
        "endpoints": [
            {
                "endpoint_id": "bundle-integrity-pass",
                "role": "PRIMARY",
                "protocol_statement": protocol["primary_endpoint"],
            },
            {
                "endpoint_id": "group-coverage-pass",
                "role": "SECONDARY",
                "protocol_statement": protocol["secondary_endpoints"][0],
            },
        ],
    }
    endpoint_path = experiment_dir / "endpoint-contract.json"
    _write_json(endpoint_path, endpoint_contract)

    preprocessing = {
        "schema_version": "1.0",
        "steps": [
            {
                "step_id": "immutable-source-inventory",
                "operation": "NO_PIXEL_TRANSFORM",
                "parameters": {"content_hash": "SHA-256"},
            }
        ],
    }
    preprocessing_path = experiment_dir / "preprocessing.json"
    _write_json(preprocessing_path, preprocessing)

    seeds = {"python": 7, "numpy": 7}
    config = {
        "schema_version": "1.0",
        "random_seeds": seeds,
        "parameters": {
            "mode": "synthetic-contract-only",
            "runner": {
                "runner_id": "synthetic-contract-assertions-v1",
                "runner_version": "1.0",
                "assertions": [
                    {
                        "assertion_id": "bundle-manifest-binding",
                        "endpoint_id": "bundle-integrity-pass",
                        "check_id": "BUNDLE_MANIFEST_BINDING",
                    },
                    {
                        "assertion_id": "config-seed-binding",
                        "endpoint_id": "bundle-integrity-pass",
                        "check_id": "CONFIG_SEED_BINDING",
                    },
                    {
                        "assertion_id": "endpoint-contract-binding",
                        "endpoint_id": "bundle-integrity-pass",
                        "check_id": "ENDPOINT_CONTRACT_BINDING",
                    },
                    {
                        "assertion_id": "intake-run-verified",
                        "endpoint_id": "bundle-integrity-pass",
                        "check_id": "INTAKE_RUN_VERIFIED",
                    },
                    {
                        "assertion_id": "split-audit-reconciliation",
                        "endpoint_id": "group-coverage-pass",
                        "check_id": "SPLIT_AUDIT_RECONCILIATION",
                    },
                ],
            },
        },
    }
    config_path = experiment_dir / "config.json"
    _write_json(config_path, config)

    statistical_plan = {
        "schema_version": "1.0",
        "protocol_sha256": protocol["protocol_sha256"],
        "primary_endpoint_id": "bundle-integrity-pass",
        "endpoint_ids": ["bundle-integrity-pass", "group-coverage-pass"],
        "reference_standard_id": "synthetic-software-contract-assertions",
        "statistical_analysis_plan": protocol["statistical_analysis_plan"],
        "analysis_unit": "TEST_CASE",
        "uncertainty_method": "NOT_APPLICABLE",
        "missingness_policy": "FAIL_CLOSED_AND_REPORT_DENOMINATOR",
        "sealed_test_policy": protocol["sealed_test_policy"],
    }
    statistical_path = experiment_dir / "statistical-analysis-plan.json"
    _write_json(statistical_path, statistical_plan)

    monkeypatch.setattr(
        bundle_module,
        "_git_snapshot",
        lambda _: {"code_commit_sha": GIT_COMMIT, "code_tree_sha": GIT_TREE},
    )
    manifest = ExperimentManifest.from_dict({
        "schema_version": "1.0",
        "experiment_id": "synthetic-intake-bundle-v1",
        "pathway_id": "dataset-intake-governance",
        "protocol_id": protocol["protocol_id"],
        "protocol_status": protocol["status"],
        "protocol_sha256": protocol["protocol_sha256"],
        "dataset_id": dataset["dataset_id"],
        "dataset_version": "synthetic-fixture-version-1",
        "dataset_manifest_sha256": dataset["manifest_sha256"],
        "split_manifest_sha256": bundle_module.sha256_file(split_path),
        "split_audit_sha256": bundle_module.sha256_file(split_audit_path),
        "split_unit": "TEST_CASE",
        "split_strategy": "NO_SPLIT_SOFTWARE_CONTRACT_TEST",
        "preprocessing_sha256": bundle_module.sha256_file(preprocessing_path),
        "config_sha256": bundle_module.sha256_file(config_path),
        "code_commit_sha": GIT_COMMIT,
        "code_tree_sha": GIT_TREE,
        "environment": bundle_module._runtime_environment(),
        "random_seeds": seeds,
        "endpoint_ids": ["bundle-integrity-pass", "group-coverage-pass"],
        "primary_endpoint_id": "bundle-integrity-pass",
        "reference_standard_id": "synthetic-software-contract-assertions",
        "statistical_analysis_plan_sha256": bundle_module.sha256_file(statistical_path),
        "data_scope": "SYNTHETIC_SOFTWARE_FIXTURES",
        "created_utc": "2026-12-13T12:00:00+00:00",
    })
    manifest_path = experiment_dir / "synthetic-intake-bundle.manifest.json"
    _write_json(manifest_path, manifest.payload)

    bundle_value = {
        "schema_version": "1.0",
        "experiment_id": manifest.experiment_id,
        "manifest_sha256": manifest.sha256,
        "protocol_snapshot_path": workspace["protocol_snapshot_path"].relative_to(root).as_posix(),
        "freeze_record_path": workspace["freeze_record_path"].relative_to(root).as_posix(),
        "pathway_path": workspace["pathway_path"].relative_to(root).as_posix(),
        "evidence_registry_path": workspace["evidence_registry_path"].relative_to(root).as_posix(),
        "source_audit_registry_path": workspace["source_audit_registry_path"].relative_to(root).as_posix(),
        "validation_matrix_path": workspace["validation_matrix_path"].relative_to(root).as_posix(),
        "endpoint_contract_path": endpoint_path.relative_to(root).as_posix(),
        "split_manifest_path": split_path.relative_to(root).as_posix(),
        "split_audit_path": split_audit_path.relative_to(root).as_posix(),
        "preprocessing_path": preprocessing_path.relative_to(root).as_posix(),
        "config_path": config_path.relative_to(root).as_posix(),
        "statistical_analysis_plan_path": statistical_path.relative_to(root).as_posix(),
    }
    bundle_path = experiment_dir / "synthetic-intake-bundle.json"
    _write_json(bundle_path, bundle_value)
    return manifest_path, bundle_path, manifest


def _make_bundle_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, Path, ExperimentManifest]:
    source = _make_source(tmp_path)
    intake_run = _create_run(
        tmp_path,
        source,
        monkeypatch,
        name="synthetic-intake-run",
        record=authorized_synthetic_record(
            "synthetic-bundle-dataset",
            "Synthetic bundle verification dataset",
        ),
    )
    root = tmp_path / "repository"
    root.mkdir()
    workspace = _make_workspace(root)
    manifest_path, bundle_path, manifest = _write_experiment_inputs(
        root, workspace, intake_run, source, monkeypatch=monkeypatch
    )
    return root, source, intake_run, bundle_path, manifest


def test_build_split_audit_recomputes_source_group_coverage(tmp_path, monkeypatch):
    source = _make_source(tmp_path, count=2)
    intake_run = _create_run(
        tmp_path,
        source,
        monkeypatch,
        name="split-audit-run",
        record=authorized_synthetic_record("split-audit-data", "Split audit data"),
    )
    dataset = json.loads((intake_run / "dataset_manifest.json").read_text(encoding="utf-8"))
    groups = [
        {
            "group_sha256": hashlib.sha256(item["file_sha256"].encode("utf-8")).hexdigest(),
            "partition": "TEST",
        }
        for item in dataset["entries"]
    ]
    split = {
        "schema_version": "1.0",
        "split_id": "split-audit-contract-v1",
        "dataset_manifest_sha256": dataset["manifest_sha256"],
        "data_scope": "SYNTHETIC_SOFTWARE_FIXTURES",
        "split_unit": "TEST_CASE",
        "split_strategy": "NO_SPLIT_SOFTWARE_CONTRACT_TEST",
        "sealed_test_policy": "NO_CLINICAL_TEST_SET",
        "groups": groups,
    }
    split_path = tmp_path / "split.json"
    _write_json(split_path, split)

    audit = build_split_audit(split_path, intake_run, source)

    assert audit["audit_status"] == "PASS"
    assert audit["group_count"] == dataset["unique_content_count"]
    assert audit["duplicate_group_count"] == 0
    assert audit["leakage_count"] == 0
    assert audit["test_access_status"] == "NOT_APPLICABLE"


def test_experiment_bundle_passes_all_source_protocol_split_and_code_gates(
    tmp_path,
    monkeypatch,
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"

    report = validate_experiment_bundle(
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "PASS"
    assert report["experiment_id"] == manifest.experiment_id
    assert report["source_verification"] == "MATCH"
    assert report["intake_verification_status"] == "VERIFIED"
    assert report["artifact_count"] == 17
    assert len(report["artifact_records"]) == report["artifact_count"]
    assert report["validation_report_sha256"] == canonical_sha256({
        key: value for key, value in report.items() if key != "validation_report_sha256"
    })
    assert str(source) not in json.dumps(report)
    assert str(intake_run) not in json.dumps(report)


def test_register_verified_bundle_adds_first_hash_chained_bundle_event(
    tmp_path,
    monkeypatch,
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    report = validate_experiment_bundle(
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    registry = ExperimentRegistry(tmp_path / "registry" / "experiments.sqlite3")

    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    registered = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    verified = registry.verify(manifest.experiment_id)

    assert registered["status"] == "REGISTERED"
    assert registered["bundle_sha256"] == report["bundle_sha256"]
    assert verified["status"] == "PASS"
    assert verified["experiments"][0]["bundle_verified"] is True

    started = registry.record_event(
        manifest.experiment_id,
        "RUN_STARTED",
        {"runner": "pytest", "host_class": "synthetic-ci"},
    )
    assert started["sequence_number"] == 2
    assert registry.verify(manifest.experiment_id)["status"] == "PASS"

    repeated = registry.register_verified(
        manifest,
        manifest_path=manifest_path,
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )
    assert repeated["status"] == "ALREADY_REGISTERED"
    assert registry.verify(manifest.experiment_id)["experiments"][0]["event_count"] == 2


def test_registry_revalidates_bundle_files_before_creating_first_event(
    tmp_path,
    monkeypatch,
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = root / "experiments/synthetic-intake-bundle.manifest.json"
    split_path = root / "experiments/split-manifest.json"
    split = json.loads(split_path.read_text(encoding="utf-8"))
    split["groups"][0]["partition"] = "TRAIN"
    _write_json(split_path, split)
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")

    with pytest.raises(ExperimentRegistryError, match="SPLIT_ARTIFACT_HASH_MISMATCH"):
        registry.register_verified(
            manifest,
            manifest_path=manifest_path,
            bundle_path=bundle_path,
            intake_run_dir=intake_run,
            source_dir=source,
            repository_root=root,
        )

    verification = registry.verify(manifest.experiment_id)
    assert verification["status"] == "NOT_VALID"
    assert verification["experiments"][0]["status"] == "NOT_FOUND"


def test_direct_bundle_verified_event_cannot_bypass_bundle_validation(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    manifest = ExperimentManifest.from_dict({
        "schema_version": "1.0",
        "experiment_id": "synthetic-intake-bundle-v1",
        "pathway_id": "dataset-intake-governance",
        "protocol_id": "intake-governance-bundle-v1",
        "protocol_status": "FROZEN",
        "protocol_sha256": "a" * 64,
        "dataset_id": "synthetic-dataset",
        "dataset_version": "1",
        "dataset_manifest_sha256": "b" * 64,
        "split_manifest_sha256": "c" * 64,
        "split_audit_sha256": "d" * 64,
        "split_unit": "TEST_CASE",
        "split_strategy": "NO_SPLIT_SOFTWARE_CONTRACT_TEST",
        "preprocessing_sha256": "e" * 64,
        "config_sha256": "f" * 64,
        "code_commit_sha": "1" * 40,
        "code_tree_sha": "2" * 40,
        "environment": {
            "python_version": "3.12.0",
            "platform": "linux-x86_64",
            "oncoprecision_version": "0.1.0",
        },
        "random_seeds": {"python": 1},
        "endpoint_ids": ["bundle-integrity-pass"],
        "primary_endpoint_id": "bundle-integrity-pass",
        "reference_standard_id": "synthetic-contract",
        "statistical_analysis_plan_sha256": "3" * 64,
        "data_scope": "SYNTHETIC_SOFTWARE_FIXTURES",
        "created_utc": "2026-12-13T12:00:00+00:00",
    })
    registry.register(manifest)

    with pytest.raises(ExperimentRegistryError, match="register_verified"):
        registry.record_event(manifest.experiment_id, "BUNDLE_VERIFIED", {})


def test_bundle_rejects_blocked_pathway_before_registry_admission(tmp_path, monkeypatch):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    pathway_path = root / "docs/research/pathways/dataset-intake-governance/PATHWAY.json"
    pathway = json.loads(pathway_path.read_text(encoding="utf-8"))
    pathway["status"] = "BLOCKED"
    _write_json(pathway_path, pathway)

    report = validate_experiment_bundle(
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "NOT_VALID"
    assert report["reason_codes"] == ["PATHWAY_BLOCKED"]


def test_bundle_rejects_path_traversal_in_bundle_references(tmp_path, monkeypatch):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    value = json.loads(bundle_path.read_text(encoding="utf-8"))
    value["protocol_snapshot_path"] = "../../outside.json"
    _write_json(bundle_path, value)

    report = validate_experiment_bundle(
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "NOT_VALID"
    assert report["reason_codes"] == ["BUNDLE_PATH_INVALID"]


def test_bundle_rejects_stale_source_inventory(tmp_path, monkeypatch):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    source_file = source / "synthetic-1.dcm"
    source_file.write_bytes(source_file.read_bytes() + b"changed")

    report = validate_experiment_bundle(
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "NOT_VALID"
    assert report["reason_codes"] == ["INTAKE_RUN_NOT_VERIFIED"]


def test_bundle_rejects_changed_split_file_even_when_manifest_hash_is_not_updated(
    tmp_path,
    monkeypatch,
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    split_path = root / "experiments/split-manifest.json"
    split = json.loads(split_path.read_text(encoding="utf-8"))
    split["groups"][0]["partition"] = "TRAIN"
    _write_json(split_path, split)

    report = validate_experiment_bundle(
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "NOT_VALID"
    assert report["reason_codes"] == ["SPLIT_ARTIFACT_HASH_MISMATCH"]


def test_bundle_rejects_source_configuration_with_phi_key_or_absolute_path(
    tmp_path,
    monkeypatch,
):
    root, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    config_path = root / "experiments/config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["parameters"]["patient_id"] = "synthetic-direct-identifier"
    _write_json(config_path, config)

    report = validate_experiment_bundle(
        manifest_path=root / "experiments/synthetic-intake-bundle.manifest.json",
        bundle_path=bundle_path,
        intake_run_dir=intake_run,
        source_dir=source,
        repository_root=root,
    )

    assert report["status"] == "NOT_VALID"
    assert report["reason_codes"] == ["SENSITIVE_OR_LOCAL_METADATA_FORBIDDEN"]


def test_patient_group_split_contract_uses_pseudonymous_patient_keys_only():
    from tests.test_experiment_registry import make_manifest

    payload = make_manifest(
        data_scope="RESEARCH_COHORT",
        split_unit="PATIENT",
        split_strategy="PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
    )
    manifest = ExperimentManifest.from_dict(payload)
    patient_ids = ["P_" + "a" * 32, "P_" + "b" * 32, "P_" + "c" * 32]
    dataset = {
        "manifest_sha256": "a" * 64,
        "entries": [
            {
                "file_sha256": hashlib.sha256(patient_id.encode("utf-8")).hexdigest(),
                "patient_internal_id": patient_id,
            }
            for patient_id in patient_ids
        ],
    }
    groups = [
        {
            "group_sha256": hashlib.sha256(patient_id.encode("utf-8")).hexdigest(),
            "partition": partition,
        }
        for patient_id, partition in zip(patient_ids, ("TRAIN", "VALIDATION", "TEST"), strict=True)
    ]
    split = {
        "schema_version": "1.0",
        "split_id": "patient-grouped-split-v1",
        "dataset_manifest_sha256": "a" * 64,
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": groups,
    }

    audit = _validate_split(
        split,
        dataset,
        manifest,
        {"sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE"},
    )

    assert audit["audit_status"] == "PASS"
    assert audit["partition_counts"] == {"TEST": 1, "TRAIN": 1, "VALIDATION": 1}
    assert "P_" not in json.dumps(audit)


def test_patient_group_split_rejects_missing_patient_linkage():
    from tests.test_experiment_registry import make_manifest

    manifest = ExperimentManifest.from_dict(make_manifest())
    dataset = {
        "manifest_sha256": "a" * 64,
        "entries": [
            {"file_sha256": "b" * 64, "patient_internal_id": None},
        ],
    }
    split = {
        "schema_version": "1.0",
        "split_id": "patient-grouped-split-v1",
        "dataset_manifest_sha256": "a" * 64,
        "data_scope": "RESEARCH_COHORT",
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE",
        "groups": [
            {"group_sha256": "c" * 64, "partition": "TEST"},
        ],
    }

    with pytest.raises(ExperimentBundleError, match="PATIENT_GROUPING_UNAVAILABLE"):
        _validate_split(
            split,
            dataset,
            manifest,
            {"sealed_test_policy": "NO_TEST_ACCESS_BEFORE_FREEZE"},
        )
