import csv
from dataclasses import replace
import hashlib
from pathlib import Path
import json

import pytest

from oncoprecision.phantom.iec_dqe_pilot_kit import (
    ACQUISITION_FIELDS,
    BLOCK_FIELDS,
    MTF_PROFILE_FIELDS,
    NPS_LEVEL_FIELDS,
    NPS_PROFILE_FIELDS,
    STP_FIELDS,
    assemble_iec_dqe_pilot_capture,
    create_iec_dqe_pilot_kit,
    verify_iec_dqe_pilot_capture_provenance,
)
from oncoprecision.phantom.iec_empirical_uncertainty import (
    IECDQEPilotPreflightResult,
    assess_iec_dqe_pilot_blocks,
)
from oncoprecision.phantom.iec_empirical_uncertainty_io import (
    load_iec_dqe_repeat_manifest,
)


def read_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, fieldnames, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def sha_for(label):
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def complete_capture_kit(tmp_path):
    kit = tmp_path / "pilot-kit"
    create_iec_dqe_pilot_kit(
        "IEC-PILOT-TEST",
        kit,
        randomization_seed=99173,
    )
    settings_path = kit / "study_settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    settings["reference_first_hvl_mm_al"] = 0.50
    settings["first_hvl_relative_tolerance_percent"] = 5.0
    settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    block_rows = read_csv(kit / "block_register.csv")
    stp_rows = read_csv(kit / "stp_calibration_sources.csv")
    acquisition_rows = read_csv(kit / "acquisition_log.csv")
    mtf_rows = []
    nps_level_rows = []
    nps_profile_rows = []

    for block_index, block in enumerate(block_rows, start=1):
        block_id = block["block_reference"]
        timestamp = f"2026-12-12T08:{block_index:02d}:00-06:00"
        shared = {
            "facility_reference": "facility-qro-01",
            "scanner_profile_id": "scanner-profile-research-01",
            "operator_reference": "operator-pseudonym-01",
            "phantom_reference": "phantom-reference-01",
            "protocol_reference": "protocol-rev-1",
            "fixed_setup_reference": "fixed-setup-01",
            "beam_quality_reference": "beam-quality-01",
            "spectrum_reference": "spectrum-01",
            "detector_calibration_state_reference": "detector-state-01",
            "flat_field_correction_reference": "flat-field-01",
            "flat_field_correction_applied": "true",
            "image_pipeline_id": "pipeline-commit-abc123",
            "dosimeter_calibration_reference": "dosimeter-cert-01",
            "detector_plane_correction_reference": "detector-plane-correction-01",
            "detector_plane_measurement_position_reference": "detector-position-01",
            "stp_calibration_reference": f"stp-cal-{block_index:02d}",
            "first_hvl_mm_al": "0.50",
            "first_hvl_measurement_reference": f"hvl-measurement-{block_index:02d}",
            "stp_slope_pixel_value_per_ugy": "125.0",
            "stp_intercept_pixel_value": "2.0",
            "stp_response_r_squared": "0.999",
            "snr_in_squared_per_mm2_per_ugy": "100.0",
            "snr_in_squared_calculation_reference": "snr-method-01",
            "snr_in_squared_uncertainty_reference": "snr-uncertainty-01",
            "environment_reference": "environment-log-01",
        }
        block.update(shared)
        block["session_reference"] = f"session-{block_index:02d}"
        block["acquired_at"] = timestamp
        block["first_hvl_measurement_reference"] = f"hvl-measurement-{block_index:02d}"

        block_stp_rows = [
            row for row in stp_rows if row["block_reference"] == block_id
        ]
        for source_index, row in enumerate(block_stp_rows, start=1):
            row["artifact_reference"] = f"stp-source-{block_index:02d}-{source_index}"
            row["artifact_sha256"] = sha_for(row["artifact_reference"])

        block_acquisitions = [
            row for row in acquisition_rows if row["block_reference"] == block_id
        ]
        for row in block_acquisitions:
            row["actual_sequence_index"] = row["planned_sequence_index"]
            row["actual_acquisition_type"] = row["planned_acquisition_type"]
            row["actual_exposure_multiplier"] = row["planned_exposure_multiplier"]
            row["acquired_at"] = timestamp
            if row["actual_acquisition_type"].startswith("MTF_"):
                axis = row["actual_acquisition_type"].split("_")[1]
                row["acquisition_setting_reference"] = f"mtf-setting-{block_index:02d}"
                row["artifact_group_reference"] = f"mtf-artifact-{block_index:02d}-{axis}"
            else:
                multiplier = float(row["actual_exposure_multiplier"])
                row["acquisition_setting_reference"] = (
                    f"nps-setting-{block_index:02d}-{multiplier:g}"
                )
                row["artifact_group_reference"] = (
                    f"nps-artifact-{block_index:02d}-{multiplier:g}-1"
                    f"|nps-artifact-{block_index:02d}-{multiplier:g}-2"
                )

        for axis in ("HORIZONTAL", "VERTICAL"):
            log_row = next(
                row for row in block_acquisitions
                if row["actual_acquisition_type"] == f"MTF_{axis}"
            )
            for frequency, mtf_value in ((0.0, 1.0), (1.0, 0.65)):
                mtf_rows.append({
                    "block_reference": block_id,
                    "axis": axis,
                    "frequency_cycles_per_mm": str(frequency),
                    "mtf": str(mtf_value),
                    "artifact_reference": log_row["artifact_group_reference"],
                    "artifact_sha256": sha_for(log_row["artifact_group_reference"]),
                    "exposure_setting_reference": log_row["acquisition_setting_reference"],
                    "stp_calibration_reference": shared["stp_calibration_reference"],
                    "detector_calibration_state_reference": shared["detector_calibration_state_reference"],
                    "flat_field_correction_reference": shared["flat_field_correction_reference"],
                    "image_pipeline_id": shared["image_pipeline_id"],
                })

        for multiplier in (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0):
            log_row = next(
                row for row in block_acquisitions
                if row["actual_acquisition_type"] == "NPS_KAD"
                and float(row["actual_exposure_multiplier"]) == multiplier
            )
            level_reference = f"exposure-level-{multiplier:g}"
            artifacts = (
                f"nps-artifact-{block_index:02d}-{multiplier:g}-1",
                f"nps-artifact-{block_index:02d}-{multiplier:g}-2",
            )
            nps_level_rows.append({
                "block_reference": block_id,
                "exposure_multiplier": str(multiplier),
                "kad_ugy": str(10.0 * multiplier),
                "kad_measurement_reference": f"kad-measurement-{block_index:02d}-{multiplier:g}",
                "kad_exposure_level_reference": level_reference,
                "kad_acquisition_setting_reference": log_row["acquisition_setting_reference"],
                "nps_exposure_level_reference": level_reference,
                "nps_acquisition_setting_reference": log_row["acquisition_setting_reference"],
                "nps_artifact_references": "|".join(artifacts),
                "nps_artifact_sha256": "|".join(sha_for(item) for item in artifacts),
                "stp_calibration_reference": shared["stp_calibration_reference"],
                "detector_calibration_state_reference": shared["detector_calibration_state_reference"],
                "flat_field_correction_reference": shared["flat_field_correction_reference"],
                "image_pipeline_id": shared["image_pipeline_id"],
            })
            for axis in ("HORIZONTAL", "VERTICAL"):
                for frequency, nps_value in ((0.0, 100.0 / multiplier), (1.0, 50.0 / multiplier)):
                    nps_profile_rows.append({
                        "block_reference": block_id,
                        "exposure_multiplier": str(multiplier),
                        "axis": axis,
                        "frequency_cycles_per_mm": str(frequency),
                        "nps_out": str(nps_value),
                    })

    write_csv(kit / "block_register.csv", BLOCK_FIELDS, block_rows)
    write_csv(kit / "stp_calibration_sources.csv", STP_FIELDS, stp_rows)
    write_csv(kit / "acquisition_log.csv", ACQUISITION_FIELDS, acquisition_rows)
    write_csv(kit / "mtf_profiles.csv", MTF_PROFILE_FIELDS, mtf_rows)
    write_csv(kit / "nps_levels.csv", NPS_LEVEL_FIELDS, nps_level_rows)
    write_csv(kit / "nps_profiles.csv", NPS_PROFILE_FIELDS, nps_profile_rows)
    return kit


def test_pilot_kit_generates_five_blocks_45_randomized_acquisitions_and_unassigned_type_b(tmp_path):
    result = create_iec_dqe_pilot_kit(
        "IEC-PILOT-001",
        tmp_path / "kit",
        randomization_seed=1234,
    )
    kit = tmp_path / "kit"

    assert result["pilot_block_count"] == 5
    assert result["planned_acquisition_count"] == 45
    assert result["type_b_candidate_count"] >= 10
    assert len(read_csv(kit / "block_register.csv")) == 5
    assert len(read_csv(kit / "stp_calibration_sources.csv")) == 15
    assert len(read_csv(kit / "acquisition_log.csv")) == 45
    assert len(read_csv(kit / "nps_levels.csv")) == 35
    assert all(
        row["review_status"] == "PENDING_EVIDENCE"
        and row["distribution"] == ""
        and row["standard_uncertainty"] == ""
        for row in read_csv(kit / "type_b_inventory.csv")
    )

    plan = json.loads((kit / "randomization_plan.json").read_text(encoding="utf-8"))
    assert len(plan["blocks"]) == 5
    for block in plan["blocks"]:
        order = block["acquisition_order"]
        assert len(order) == 9
        assert sum(row["acquisition_type"] == "MTF_HORIZONTAL" for row in order) == 1
        assert sum(row["acquisition_type"] == "MTF_VERTICAL" for row in order) == 1
        assert sum(row["acquisition_type"] == "NPS_KAD" for row in order) == 7
        assert {
            row["exposure_multiplier"]
            for row in order if row["acquisition_type"] == "NPS_KAD"
        } == {0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0}


def test_kit_randomization_is_reproducible_for_same_seed_and_study(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    create_iec_dqe_pilot_kit("IEC-SEED-01", first, randomization_seed=771)
    create_iec_dqe_pilot_kit("IEC-SEED-01", second, randomization_seed=771)

    assert (first / "randomization_plan.json").read_bytes() == (
        second / "randomization_plan.json"
    ).read_bytes()


def test_assembler_refuses_unset_prospective_hvl_gate(tmp_path):
    kit = tmp_path / "kit"
    create_iec_dqe_pilot_kit("IEC-PILOT-HVL", kit, randomization_seed=4)

    with pytest.raises(ValueError, match="prospective positive reference_first_hvl"):
        assemble_iec_dqe_pilot_capture(kit, tmp_path / "manifest.json")

    assert not (tmp_path / "manifest.json").exists()


def test_assembler_and_block_preflight_produce_schema_aligned_five_block_manifest(tmp_path):
    kit = complete_capture_kit(tmp_path)
    target = tmp_path / "iec-dqe-repeat-study.json"

    assembled = assemble_iec_dqe_pilot_capture(kit, target)
    manifest = load_iec_dqe_repeat_manifest(target)
    preflight = assess_iec_dqe_pilot_blocks(manifest.blocks, manifest.config)

    assert assembled["assembled_block_count"] == 5
    assert len(manifest.blocks) == 5
    provenance_path = Path(str(target) + ".capture-provenance.json")
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    assert provenance["manifest_sha256"] == assembled["manifest_sha256"]
    assert "type_b_inventory.csv" in provenance["capture_input_sha256"]
    verification = verify_iec_dqe_pilot_capture_provenance(target, kit)
    assert verification["verification_state"] == "VERIFIED"
    assert verification["verified_capture_file_count"] == 11
    assert preflight.study_status == "READY_FOR_PILOT_ANALYSIS"
    assert preflight.accepted_block_count == 5
    assert preflight.quarantined_block_count == 0
    assert preflight.rejected_block_count == 0
    assert isinstance(preflight, IECDQEPilotPreflightResult)
    assert manifest.blocks[0].horizontal_mtf.frequency_cycles_per_mm == (0.0, 1.0)
    assert len(manifest.blocks[0].nps_levels) == 7


def test_preflight_quarantines_incomplete_block_without_silently_dropping_it(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    incomplete_mtf = replace(
        manifest.blocks[0].horizontal_mtf,
        artifact_reference="",
    )
    incomplete_block = replace(
        manifest.blocks[0],
        horizontal_mtf=incomplete_mtf,
    )
    changed_blocks = (incomplete_block, *manifest.blocks[1:])
    result = assess_iec_dqe_pilot_blocks(changed_blocks, manifest.config)

    assert result.study_status == "HOLD"
    assert result.submitted_block_count == 5
    assert result.quarantined_block_count == 1
    assert result.accepted_block_count == 4
    assert result.blocks[0].status == "QUARANTINE"


def test_preflight_rejects_non_positive_detector_plane_kerma(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    first_level = replace(manifest.blocks[0].nps_levels[0], kad_ugy=0.0)
    levels = (first_level, *manifest.blocks[0].nps_levels[1:])
    changed_block = replace(manifest.blocks[0], nps_levels=levels)
    blocks = (changed_block, *manifest.blocks[1:])
    result = assess_iec_dqe_pilot_blocks(blocks, manifest.config)

    assert result.study_status == "HOLD"
    assert result.rejected_block_count == 1
    assert result.blocks[0].status == "REJECT"
    assert any("positive K_AD" in reason for reason in result.blocks[0].reasons)


def test_preflight_rejects_block_outside_prespecified_first_hvl_tolerance(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    out_of_tolerance = replace(manifest.blocks[0], first_hvl_mm_al=0.60)
    changed_blocks = (out_of_tolerance, *manifest.blocks[1:])
    result = assess_iec_dqe_pilot_blocks(changed_blocks, manifest.config)

    assert result.study_status == "HOLD"
    assert result.rejected_block_count == 1
    assert result.blocks[0].status == "REJECT"
    assert any("outside the study-declared" in reason for reason in result.blocks[0].reasons)


def test_preflight_provenance_verification_detects_post_assembly_capture_edits(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)

    inventory_path = kit / "type_b_inventory.csv"
    inventory_path.write_text(
        inventory_path.read_text(encoding="utf-8-sig") + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="changed after manifest assembly"):
        verify_iec_dqe_pilot_capture_provenance(manifest_path, kit)


def test_assembler_requires_deviation_note_when_actual_order_differs_from_randomization(tmp_path):
    kit = complete_capture_kit(tmp_path)
    rows = read_csv(kit / "acquisition_log.csv")
    block_id = rows[0]["block_reference"]
    block_rows = [row for row in rows if row["block_reference"] == block_id]
    block_rows[0]["actual_sequence_index"], block_rows[1]["actual_sequence_index"] = (
        block_rows[1]["actual_sequence_index"],
        block_rows[0]["actual_sequence_index"],
    )
    write_csv(kit / "acquisition_log.csv", ACQUISITION_FIELDS, rows)

    with pytest.raises(ValueError, match="deviation_note"):
        assemble_iec_dqe_pilot_capture(kit, tmp_path / "manifest.json")


def test_assembler_rejects_randomization_plan_tampering(tmp_path):
    kit = complete_capture_kit(tmp_path)
    plan_path = kit / "randomization_plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    first_task = plan["blocks"][0]["acquisition_order"][0]
    first_task["acquisition_type"] = "MTF_VERTICAL"
    plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="Randomization plan"):
        assemble_iec_dqe_pilot_capture(kit, tmp_path / "manifest.json")


def test_assembler_rejects_randomization_plan_not_reproducible_from_seed_even_when_log_matches(tmp_path):
    kit = complete_capture_kit(tmp_path)
    plan_path = kit / "randomization_plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    block_id = plan["blocks"][0]["block_reference"]
    schedule = plan["blocks"][0]["acquisition_order"]
    nps_tasks = [
        item for item in schedule
        if item["acquisition_type"] == "NPS_KAD"
    ]
    first_task, second_task = nps_tasks[:2]
    first_task["exposure_multiplier"], second_task["exposure_multiplier"] = (
        second_task["exposure_multiplier"],
        first_task["exposure_multiplier"],
    )
    plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")

    acquisition_rows = read_csv(kit / "acquisition_log.csv")
    sequence_to_multiplier = {
        item["sequence_index"]: item["exposure_multiplier"]
        for item in schedule
    }
    for row in acquisition_rows:
        if row["block_reference"] == block_id and row["actual_acquisition_type"] == "NPS_KAD":
            multiplier = sequence_to_multiplier[int(row["planned_sequence_index"])]
            row["planned_exposure_multiplier"] = str(multiplier)
            row["actual_exposure_multiplier"] = str(multiplier)
    write_csv(kit / "acquisition_log.csv", ACQUISITION_FIELDS, acquisition_rows)

    with pytest.raises(ValueError, match="does not match its declared seed and algorithm"):
        assemble_iec_dqe_pilot_capture(kit, tmp_path / "manifest.json")


def test_preflight_quarantines_malformed_scope_reference_without_crashing(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    malformed_block = replace(
        manifest.blocks[0],
        operator_reference=["invalid-reference-type"],
    )
    blocks = (malformed_block, *manifest.blocks[1:])
    result = assess_iec_dqe_pilot_blocks(blocks, manifest.config)

    assert result.study_status == "HOLD"
    assert result.quarantined_block_count >= 1
    assert result.blocks[0].status == "QUARANTINE"


def test_preflight_quarantines_mismatched_mtf_frequency_grid_across_blocks(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    changed_mtf = replace(
        manifest.blocks[1].horizontal_mtf,
        frequency_cycles_per_mm=(0.0, 0.9),
    )
    changed_block = replace(manifest.blocks[1], horizontal_mtf=changed_mtf)
    blocks = (*manifest.blocks[:1], changed_block, *manifest.blocks[2:])
    result = assess_iec_dqe_pilot_blocks(blocks, manifest.config)

    assert result.study_status == "HOLD"
    assert result.quarantined_block_count == 5
    assert any("frequency grids differ" in item for item in result.study_level_blockers)


def test_preflight_requires_complete_independent_block_count(tmp_path):
    kit = complete_capture_kit(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    assemble_iec_dqe_pilot_capture(kit, manifest_path)
    manifest = load_iec_dqe_repeat_manifest(manifest_path)

    result = assess_iec_dqe_pilot_blocks(manifest.blocks[:4], manifest.config)

    assert result.study_status == "HOLD"
    assert result.submitted_block_count == 4
    assert result.accepted_block_count == 4
    assert any("at least 5 independent complete blocks" in item for item in result.study_level_blockers)
