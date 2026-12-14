from __future__ import annotations

import json
from pathlib import Path

from oncoprecision.datasets.catalog import (
    DEFAULT_COMPATIBILITY_REGISTRY,
    DEFAULT_SOURCE_PROFILES,
    DEFAULT_SOURCE_AUDIT_REGISTRY,
    evaluate_data_eligibility,
    load_data_catalog,
    validate_source_profile_registry,
)
from oncoprecision.governance.contracts import (
    DatasetRecord,
    DatasetValidationState,
    DeidentificationStatus,
    GovernanceEvidenceStatus,
    UsagePermission,
)
from oncoprecision.training.compatibility import load_compatibility_registry


def _accepted_mammo_record() -> DatasetRecord:
    return DatasetRecord(
        dataset_id="mammo-mx-17740027",
        name="Mammo-MX",
        source="Zenodo record 17740027",
        version="1.0.0",
        license_id="CC-BY-4.0",
        license_reference="https://creativecommons.org/licenses/by/4.0/",
        modality="2D digital mammography (DICOM MG)",
        validation_status=DatasetValidationState.VALIDATED,
        academic_use=UsagePermission.ALLOWED,
        commercial_use=UsagePermission.ALLOWED,
        rights_holder="Dataset rights holder verified for test fixture",
        permitted_use_scope="Retrospective academic research",
        redistribution_conditions="Attribution required",
        research_restrictions="No re-identification; local approval required",
        consent_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        ethics_status=GovernanceEvidenceStatus.NOT_APPLICABLE,
        deidentification_status=DeidentificationStatus.VERIFIED_FOR_RESEARCH,
        authorization_date="2026-12-14",
        authorization_evidence_reference="local://synthetic-test-authorization",
        responsible_for_intake="synthetic test operator",
    )


def _density_evidence() -> dict[str, bool]:
    registry = load_compatibility_registry(DEFAULT_COMPATIBILITY_REGISTRY)
    pair = next(
        item for item in registry["compatibility"]
        if item["task_id"] == "bcqe-reader-density-agreement"
        and item["dataset_id"] == "mammo-mx-17740027"
    )
    return {
        gate: True
        for gate in (
            *pair["required_gates"],
            "source_access_verified",
            "patient_linkage_verified",
            "privacy_and_deidentification_reviewed",
            "source_integrity_verified",
        )
    }


def test_unified_catalog_covers_every_compatibility_dataset():
    catalog = load_data_catalog()
    assert catalog["dataset_count"] == 6
    assert catalog["task_count"] >= 8
    datasets = {item["dataset_id"]: item for item in catalog["datasets"]}
    assert {
        "mammo-mx-17740027",
        "vindr-mammo",
        "cbis-ddsm",
        "inbreast",
    }.issubset(datasets)
    assert datasets["vindr-mammo"]["adapter_status"] == "IMPLEMENTED_AUDIT_ONLY"
    assert datasets["cbis-ddsm"]["adapter_status"] == "IMPLEMENTED_AUDIT_ONLY"
    assert datasets["cbis-ddsm"]["adapter_entrypoint"]
    assert datasets["inbreast"]["adapter_status"] == "IMPLEMENTED_AUDIT_ONLY"
    assert datasets["inbreast"]["adapter_entrypoint"]
    assert datasets["inbreast"]["license_id"] == "UNKNOWN"
    assert "detection-lesion-localization" in datasets["cbis-ddsm"]["candidate_tasks"]


def test_source_profiles_have_exact_compatibility_dataset_coverage():
    compatibility = load_compatibility_registry(DEFAULT_COMPATIBILITY_REGISTRY)
    profiles = json.loads(DEFAULT_SOURCE_PROFILES.read_text(encoding="utf-8"))
    source_audit = json.loads(DEFAULT_SOURCE_AUDIT_REGISTRY.read_text(encoding="utf-8"))
    assert validate_source_profile_registry(profiles, compatibility, source_audit) == []

    profiles["profiles"].pop()
    errors = validate_source_profile_registry(profiles, compatibility, source_audit)
    assert "SOURCE_PROFILE_DATASET_COVERAGE_MISMATCH" in errors


def test_density_eligibility_requires_accepted_aime_record(tmp_path: Path):
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(
        json.dumps(_accepted_mammo_record().to_dict()),
        encoding="utf-8",
    )
    result = evaluate_data_eligibility(
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        evidence=_density_evidence(),
        dataset_record_path=record_path,
    )
    assert result["decision"] == "READY_FOR_TASK_ADAPTER"
    assert result["aime_admission_status"] == "ACCEPTED"
    assert result["missing_evidence"] == []


def test_density_eligibility_fails_closed_without_aime_record():
    result = evaluate_data_eligibility(
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        evidence=_density_evidence(),
    )
    assert result["decision"] == "NEEDS_GOVERNANCE_REVIEW"
    assert result["aime_admission_status"] == "MISSING_RECORD"


def test_task_evidence_requires_literal_true_values(tmp_path: Path):
    record_path = tmp_path / "dataset-record.json"
    record_path.write_text(
        json.dumps(_accepted_mammo_record().to_dict()),
        encoding="utf-8",
    )
    evidence = _density_evidence()
    evidence["patient_grouped_partition_verified"] = "yes"
    result = evaluate_data_eligibility(
        task_id="bcqe-reader-density-agreement",
        dataset_id="mammo-mx-17740027",
        evidence=evidence,
        dataset_record_path=record_path,
    )
    assert result["decision"] == "NEEDS_SOURCE_OR_TASK_EVIDENCE"
    assert "patient_grouped_partition_verified" in result["missing_evidence"]


def test_cbis_audit_adapter_and_unpinned_inbreast_release_remain_non_trainable():
    cases = (
        ("cbis-ddsm", "detection-lesion-localization"),
        ("inbreast", "detection-lesion-localization"),
    )
    results = {
        dataset_id: evaluate_data_eligibility(
            task_id=task_id,
            dataset_id=dataset_id,
            evidence={},
        )
        for dataset_id, task_id in cases
    }
    assert results["cbis-ddsm"]["decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert results["inbreast"]["decision"] == "BLOCKED_SOURCE_RELEASE_UNPINNED"
    assert results["inbreast"]["source_version_pinned"] is False


def test_vindr_audit_adapter_does_not_claim_patient_level_train_readiness():
    result = evaluate_data_eligibility(
        task_id="detection-lesion-localization",
        dataset_id="vindr-mammo",
        evidence={},
    )
    assert result["decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"


def test_task_blocklist_cannot_be_overridden_by_evidence():
    result = evaluate_data_eligibility(
        task_id="malignancy-pathology-linked",
        dataset_id="vindr-mammo",
        evidence={
            "source_access_verified": True,
            "signed_dua_verified": True,
            "patient_linkage_verified": True,
            "pathology_label_mapping_adjudicated": True,
        },
    )
    assert result["decision"] == "BLOCKED_TASK_DATASET_INCOMPATIBLE"


def test_source_profile_cannot_reference_an_unreviewed_source_record():
    profiles = json.loads(DEFAULT_SOURCE_PROFILES.read_text(encoding="utf-8"))
    compatibility = load_compatibility_registry(DEFAULT_COMPATIBILITY_REGISTRY)
    source_audit = json.loads(DEFAULT_SOURCE_AUDIT_REGISTRY.read_text(encoding="utf-8"))
    mammomx = next(
        item for item in profiles["profiles"]
        if item["dataset_id"] == "mammo-mx-17740027"
    )
    mammomx["source_audit_record_ids"] = ["unreviewed-source"]
    errors = validate_source_profile_registry(profiles, compatibility, source_audit)
    assert any("AUDIT_RECORDS_UNRESOLVED" in item for item in errors)


def test_source_profile_requires_primary_source_identity_match():
    profiles = json.loads(DEFAULT_SOURCE_PROFILES.read_text(encoding="utf-8"))
    compatibility = load_compatibility_registry(DEFAULT_COMPATIBILITY_REGISTRY)
    source_audit = json.loads(DEFAULT_SOURCE_AUDIT_REGISTRY.read_text(encoding="utf-8"))
    vindr = next(
        item for item in profiles["profiles"]
        if item["dataset_id"] == "vindr-mammo"
    )
    vindr["source_identifier"] = "10.0000/not-the-source"
    errors = validate_source_profile_registry(profiles, compatibility, source_audit)
    assert any("SOURCE_IDENTITY_NOT_LINKED_TO_AUDIT" in item for item in errors)


def test_vindr_access_gate_uses_restricted_registered_user_and_dua_semantics():
    catalog = load_data_catalog()
    vindr = next(item for item in catalog["datasets"] if item["dataset_id"] == "vindr-mammo")
    assert vindr["access_policy"] == "PHYSIONET_RESTRICTED_REGISTERED_USER_SIGNED_DUA"
    assert "registered_user_and_signed_dua_verified" in vindr["required_evidence"]
    assert "credentialed" not in vindr["access_policy"].lower()


def test_packaged_registry_resources_match_canonical_documentation():
    root = Path(__file__).resolve().parents[1]
    canonical_paths = {
        DEFAULT_COMPATIBILITY_REGISTRY.name: (
            root / "docs/research/registry/task_dataset_compatibility.json"
        ),
        DEFAULT_SOURCE_PROFILES.name: (
            root / "docs/research/registry/dataset_source_profiles.json"
        ),
        DEFAULT_SOURCE_AUDIT_REGISTRY.name: (
            root / "docs/research/registry/source_audit_registry.json"
        ),
    }
    for filename, canonical_path in canonical_paths.items():
        packaged_path = DEFAULT_COMPATIBILITY_REGISTRY.parent / filename
        assert packaged_path.read_bytes() == canonical_path.read_bytes()


def test_installed_catalog_cli_uses_packaged_registries(capsys):
    from oncoprecision.datasets.catalog_cli import main

    assert main(["catalog"]) == 0
    catalog = json.loads(capsys.readouterr().out)
    assert catalog["registry_id"] == "ONCOPRECISION-UNIFIED-DATA-CATALOG"
    assert catalog["dataset_count"] == 6
    assert catalog["source_audit_registry"] == "source_audit_registry.json"


def test_installed_eligibility_cli_fails_closed_for_audit_only_vindr(capsys):
    from oncoprecision.datasets.catalog_cli import main

    assert main([
        "eligibility",
        "--task", "detection-lesion-localization",
        "--dataset", "vindr-mammo",
    ]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["decision"] == "BLOCKED_ADAPTER_NOT_TRAINING_READY"
    assert result["aime_admission_status"] == "MISSING_RECORD"


def test_inbreast_release_cannot_be_unblocked_by_matching_unpinned_record_version(tmp_path: Path):
    record = _accepted_mammo_record()
    record = DatasetRecord(
        **{**record.__dict__, "dataset_id": "inbreast", "version": "UNPINNED_SOURCE_RELEASE"}
    )
    record_path = tmp_path / "inbreast-record.json"
    record_path.write_text(json.dumps(record.to_dict()), encoding="utf-8")
    result = evaluate_data_eligibility(
        task_id="detection-lesion-localization",
        dataset_id="inbreast",
        evidence={},
        dataset_record_path=record_path,
    )
    assert result["decision"] == "BLOCKED_SOURCE_RELEASE_UNPINNED"
    assert result["dataset_record_version_match"] is False
