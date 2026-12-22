from __future__ import annotations

import json

import pytest

from scripts.freeze_density_protocol import freeze_protocol


def _draft_protocol() -> dict:
    return {
        "schema_version": "1.0",
        "protocol_id": "density-test-v1",
        "task_id": "bcqe-reader-density-agreement",
        "status": "DRAFT",
        "synthetic_only": False,
        "split_unit": "PATIENT",
        "split_strategy": "PATIENT_GROUPED_TRAIN_VALIDATION_SEALED_TEST",
        "calibration": {
            "method": "SCALAR_TEMPERATURE_SCALING",
            "model_selection_partition": "PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET",
            "fit_partition": "VALIDATION_CALIBRATION_HOLDOUT",
            "sealed_test_access": "PROHIBITED_DURING_FIT",
            "refit_on_test": False,
        },
    }


def test_freeze_protocol_writes_external_immutable_copy(tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    draft = repository / "density-draft.json"
    draft.write_text(json.dumps(_draft_protocol()), encoding="utf-8")
    output = tmp_path / "governance" / "density-frozen.json"

    result = freeze_protocol(
        draft_path=draft,
        output_path=output,
        approved_by="Protocol approver",
        freeze_record_reference="institution://protocol/2026-001",
        repository_root=repository,
    )

    frozen = json.loads(output.read_text(encoding="utf-8"))
    assert frozen["status"] == "FROZEN"
    assert frozen["approved_by"] == "Protocol approver"
    assert frozen["freeze_record_reference"] == "institution://protocol/2026-001"
    assert result["external_approval_authenticated"] is False
    assert result["protocol_sha256"]
    with pytest.raises(ValueError, match="FROZEN_PROTOCOL_OUTPUT_ALREADY_EXISTS"):
        freeze_protocol(
            draft_path=draft,
            output_path=output,
            approved_by="Protocol approver",
            freeze_record_reference="institution://protocol/2026-001",
            repository_root=repository,
        )


def test_freeze_protocol_rejects_an_output_inside_repository(tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    draft = repository / "density-draft.json"
    draft.write_text(json.dumps(_draft_protocol()), encoding="utf-8")
    output = repository / "density-frozen.json"

    with pytest.raises(ValueError, match="FROZEN_PROTOCOL_COPY_MUST_REMAIN_OUTSIDE_REPOSITORY"):
        freeze_protocol(
            draft_path=draft,
            output_path=output,
            approved_by="Protocol approver",
            freeze_record_reference="institution://protocol/2026-001",
            repository_root=repository,
        )


def test_freeze_protocol_rejects_a_draft_without_the_calibration_contract(tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    draft = repository / "density-draft.json"
    payload = _draft_protocol()
    payload.pop("calibration")
    draft.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="DENSITY_PROTOCOL_CALIBRATION_CONTRACT_INVALID"):
        freeze_protocol(
            draft_path=draft,
            output_path=tmp_path / "governance" / "density-frozen.json",
            approved_by="Protocol approver",
            freeze_record_reference="institution://protocol/2026-001",
            repository_root=repository,
        )
