import hashlib
import json

import pytest

from oncoprecision.phantom.iec_dqe_pilot_kit import (
    TYPE_B_FIELDS,
    assemble_iec_dqe_pilot_capture,
)
from oncoprecision.phantom.iec_dqe_type_b_inventory import (
    build_iec_dqe_gum_budget_manifest_from_inventory,
    verify_iec_dqe_gum_inventory_provenance,
)
from oncoprecision.phantom.iec_empirical_uncertainty import (
    analyze_iec_dqe_empirical_uncertainty,
)
from oncoprecision.phantom.iec_empirical_uncertainty_io import (
    load_iec_dqe_repeat_manifest,
)
from oncoprecision.phantom.iec_gum_uncertainty_io import (
    load_iec_dqe_gum_budget_manifest,
)
from tests.test_iec_dqe_pilot_kit import (
    complete_capture_kit,
    read_csv,
    sha_for,
    write_csv,
)


def review_inventory_as_one_type_b_source(kit_dir, *, certificate_u="0.01", dependence_group="dosimeter-scale-01"):
    rows = read_csv(kit_dir / "type_b_inventory.csv")
    for row in rows:
        row["applicability_status"] = "NOT_APPLICABLE"
        row["already_captured_in_type_a"] = "NOT_APPLICABLE"
        row["overlap_assessment"] = (
            "Reviewed against the approved scanner/protocol scope; not applicable to this study."
        )
        row["evaluation_note"] = (
            "Not applicable for the selected detector configuration and acquisition protocol."
        )
        row["reviewer_reference"] = "reviewer-pseudonym-01"
        row["review_status"] = "REVIEWED_NOT_APPLICABLE"

    source = rows[0]
    source.update({
        "applicability_status": "APPLICABLE",
        "source_reference": "certificate://dosimeter-calibration-2026",
        "source_document_sha256": sha_for("dosimeter-certificate-2026"),
        "quantity_and_units": "dosimeter calibration scale factor (relative, dimensionless)",
        "standard_uncertainty": certificate_u,
        "standard_uncertainty_units": "dimensionless_relative",
        "distribution": "RECTANGULAR",
        "expanded_uncertainty_if_certificate": "0.02",
        "certificate_coverage_factor": "2",
        "degrees_of_freedom": "INFINITE",
        "relative_sensitivity_mtf": "0",
        "relative_sensitivity_snr_in_squared": "0",
        "relative_sensitivity_kad": "1",
        "relative_sensitivity_nps_out": "0",
        "dependence_group_id": dependence_group,
        "already_captured_in_type_a": "NO",
        "overlap_assessment": (
            "Fixed calibration scale source; not varied across repeat blocks and not included in Type A."
        ),
        "evaluation_note": (
            "Certificate states expanded relative uncertainty U=0.02 at k=2; rectangular "
            "PDF reflects stated bounds; the relative source affects K_AD only."
        ),
        "reviewer_reference": "reviewer-pseudonym-01",
        "review_status": "APPROVED",
    })
    write_csv(kit_dir / "type_b_inventory.csv", TYPE_B_FIELDS, rows)
    return rows


def prepare_builder_inputs(tmp_path, *, approve_inventory=True):
    kit_dir = complete_capture_kit(tmp_path)
    if approve_inventory:
        review_inventory_as_one_type_b_source(kit_dir)
    repeat_manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    assemble_iec_dqe_pilot_capture(kit_dir, repeat_manifest_path)
    repeat_manifest = load_iec_dqe_repeat_manifest(repeat_manifest_path)

    empirical = analyze_iec_dqe_empirical_uncertainty(
        repeat_manifest.blocks,
        repeat_manifest.config,
    )
    type_a_path = tmp_path / "iec_dqe_empirical_uncertainty.json"
    type_a_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "input_manifest_sha256": repeat_manifest.input_manifest_sha256,
                "analysis": empirical.to_dict(),
            },
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )

    design_plan_path = tmp_path / "study-design.json"
    design_plan_path.write_text(
        json.dumps({
            "study_id": repeat_manifest.config.study_id,
            "estimable": True,
            "planned_independent_blocks": 173,
            "algebraic_full_rank_floor": 5,
        }, indent=2),
        encoding="utf-8",
    )
    return kit_dir, repeat_manifest_path, type_a_path, design_plan_path


def build_gum(tmp_path, inputs, output_path, **overrides):
    kit_dir, repeat_manifest_path, type_a_path, design_plan_path = inputs
    values = {
        "evaluation_reference": "analysis://horizontal-1x-1cycle-per-mm",
        "axis": "HORIZONTAL",
        "exposure_multiplier": 1.0,
        "frequency_cycles_per_mm": 1.0,
        "type_a_estimator": "MEAN_OF_INDEPENDENT_BLOCKS",
        "dependence_assessment_reference": (
            "assessment://IEC-PILOT-TEST/type-a-type-b-independence-v1"
        ),
        "monte_carlo_draws": 12000,
        "random_seed": 321,
    }
    values.update(overrides)
    return build_iec_dqe_gum_budget_manifest_from_inventory(
        kit_dir,
        repeat_manifest_path,
        type_a_path,
        design_plan_path,
        output_path,
        **values,
    )


def test_builder_converts_only_approved_type_b_sources_and_hash_links_all_inputs(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    output_path = tmp_path / "iec-dqe-gum-budget.json"

    summary = build_gum(tmp_path, inputs, output_path)
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    loaded = load_iec_dqe_gum_budget_manifest(
        output_path,
        type_a_result_path=inputs[2],
        design_plan_path=inputs[3],
    )
    provenance_path = output_path.with_name(
        output_path.name + ".inventory-provenance.json"
    )
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))

    assert summary["included_type_b_source_count"] == 1
    assert len(payload["config"]["type_b_sources"]) == 1
    assert payload["config"]["type_b_sources"][0]["distribution"] == "RECTANGULAR"
    assert payload["config"]["type_b_sources"][0]["relative_sensitivity_coefficients"] == [
        0.0, 0.0, 1.0, 0.0
    ]
    assert payload["config"]["type_a_result_sha256"] == hashlib.sha256(
        inputs[2].read_bytes()
    ).hexdigest()
    assert loaded.config.mtf > 0
    assert loaded.config.nps_out > 0
    assert provenance["gum_manifest_sha256"] == summary["gum_manifest_sha256"]
    assert provenance["source_artifact_hashes"]["type_b_inventory.csv"]
    assert len(provenance["excluded_inventory_source_ids"]["not_applicable_source_ids"]) == 15
    verification = verify_iec_dqe_gum_inventory_provenance(
        output_path,
        provenance_path,
        kit_dir=inputs[0],
        repeat_manifest_path=inputs[1],
        type_a_analysis_path=inputs[2],
        design_plan_path=inputs[3],
    )
    assert verification["verification_state"] == "VERIFIED"
    assert verification["included_type_b_source_ids"] == ["IEC-PILOT-TEST-TYPEB-01"]


def test_gum_inventory_verifier_rejects_type_b_values_not_matching_reviewed_csv(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    output_path = tmp_path / "iec-dqe-gum-budget.json"
    build_gum(tmp_path, inputs, output_path)
    provenance_path = output_path.with_name(
        output_path.name + ".inventory-provenance.json"
    )

    manifest_payload = json.loads(output_path.read_text(encoding="utf-8"))
    manifest_payload["config"]["type_b_sources"][0]["standard_uncertainty"] = 0.02
    manifest_raw = (
        json.dumps(manifest_payload, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    output_path.write_bytes(manifest_raw)

    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    provenance["gum_manifest_sha256"] = hashlib.sha256(manifest_raw).hexdigest()
    provenance_path.write_text(
        json.dumps(provenance, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="do not match the currently reviewed Type B inventory"):
        verify_iec_dqe_gum_inventory_provenance(
            output_path,
            provenance_path,
            kit_dir=inputs[0],
            repeat_manifest_path=inputs[1],
            type_a_analysis_path=inputs[2],
            design_plan_path=inputs[3],
        )


def test_gum_inventory_verifier_detects_modified_inventory_after_build(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    output_path = tmp_path / "iec-dqe-gum-budget.json"
    build_gum(tmp_path, inputs, output_path)
    provenance_path = output_path.with_name(
        output_path.name + ".inventory-provenance.json"
    )

    inventory_path = inputs[0] / "type_b_inventory.csv"
    with inventory_path.open("a", encoding="utf-8") as stream:
        stream.write("\n")

    with pytest.raises(ValueError, match="changed after manifest assembly|Type B inventory SHA"):
        verify_iec_dqe_gum_inventory_provenance(
            output_path,
            provenance_path,
            kit_dir=inputs[0],
            repeat_manifest_path=inputs[1],
            type_a_analysis_path=inputs[2],
            design_plan_path=inputs[3],
        )


def test_gum_inventory_verifier_rejects_changed_dependence_assessment_reference(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    output_path = tmp_path / "iec-dqe-gum-budget.json"
    build_gum(tmp_path, inputs, output_path)
    provenance_path = output_path.with_name(
        output_path.name + ".inventory-provenance.json"
    )
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    provenance["dependence_assessment_reference"] = "assessment://replaced-after-build"
    provenance_path.write_text(
        json.dumps(provenance, indent=2),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="dependence-assessment reference"):
        verify_iec_dqe_gum_inventory_provenance(
            output_path,
            provenance_path,
            kit_dir=inputs[0],
            repeat_manifest_path=inputs[1],
            type_a_analysis_path=inputs[2],
            design_plan_path=inputs[3],
        )


def test_builder_rejects_type_a_result_from_another_repeat_manifest(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    kit_dir, repeat_manifest_path, type_a_path, design_plan_path = inputs
    type_a_payload = json.loads(type_a_path.read_text(encoding="utf-8"))
    type_a_payload["input_manifest_sha256"] = "0" * 64
    type_a_path.write_text(
        json.dumps(type_a_payload, allow_nan=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="input_manifest_sha256 does not match"):
        build_iec_dqe_gum_budget_manifest_from_inventory(
            kit_dir,
            repeat_manifest_path,
            type_a_path,
            design_plan_path,
            tmp_path / "gum.json",
            evaluation_reference="analysis://horizontal-1x-1",
            axis="HORIZONTAL",
            exposure_multiplier=1.0,
            frequency_cycles_per_mm=1.0,
            type_a_estimator="MEAN_OF_INDEPENDENT_BLOCKS",
            dependence_assessment_reference="assessment://independence",
            monte_carlo_draws=12000,
        )


def test_builder_blocks_any_unreviewed_type_b_inventory_row(tmp_path):
    inputs = prepare_builder_inputs(tmp_path, approve_inventory=False)
    output_path = tmp_path / "iec-dqe-gum-budget.json"

    with pytest.raises(ValueError, match="UNASSESSED rows block"):
        build_gum(tmp_path, inputs, output_path)

    assert not output_path.exists()


def test_builder_checks_certificate_expanded_uncertainty_conversion(tmp_path):
    kit_dir = complete_capture_kit(tmp_path)
    review_inventory_as_one_type_b_source(kit_dir, certificate_u="0.015")
    repeat_manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    assemble_iec_dqe_pilot_capture(kit_dir, repeat_manifest_path)
    repeat_manifest = load_iec_dqe_repeat_manifest(repeat_manifest_path)
    empirical = analyze_iec_dqe_empirical_uncertainty(
        repeat_manifest.blocks, repeat_manifest.config
    )
    type_a_path = tmp_path / "type-a.json"
    type_a_path.write_text(
        json.dumps({
            "schema_version": 1,
            "input_manifest_sha256": repeat_manifest.input_manifest_sha256,
            "analysis": empirical.to_dict(),
        }, allow_nan=False),
        encoding="utf-8",
    )
    design_path = tmp_path / "design.json"
    design_path.write_text(
        json.dumps({
            "study_id": repeat_manifest.config.study_id,
            "estimable": True,
            "planned_independent_blocks": 173,
        }),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="must equal certificate expanded uncertainty"):
        build_iec_dqe_gum_budget_manifest_from_inventory(
            kit_dir,
            repeat_manifest_path,
            type_a_path,
            design_path,
            tmp_path / "gum.json",
            evaluation_reference="analysis://h-1x-1",
            axis="HORIZONTAL",
            exposure_multiplier=1.0,
            frequency_cycles_per_mm=1.0,
            type_a_estimator="MEAN_OF_INDEPENDENT_BLOCKS",
            dependence_assessment_reference="assessment://independence",
            monte_carlo_draws=12000,
        )


def test_builder_rejects_overlap_between_type_a_only_and_independent_type_b_rows(tmp_path):
    kit_dir = complete_capture_kit(tmp_path)
    rows = review_inventory_as_one_type_b_source(kit_dir)
    first = rows[0]
    second = rows[1]
    second.update({
        "applicability_status": "APPLICABLE",
        "source_reference": "certificate://type-a-only-calibration",
        "source_document_sha256": sha_for("type-a-only-calibration"),
        "quantity_and_units": "relative scale effect (dimensionless)",
        "dependence_group_id": first["dependence_group_id"],
        "already_captured_in_type_a": "YES",
        "review_status": "REVIEWED_TYPE_A_ONLY",
    })
    write_csv(kit_dir / "type_b_inventory.csv", TYPE_B_FIELDS, rows)

    with pytest.raises(ValueError, match="shared by multiple applicable inventory rows"):
        _review_inventory_directly(kit_dir)


def _review_inventory_directly(kit_dir):
    from oncoprecision.phantom.iec_dqe_type_b_inventory import (
        _review_type_b_inventory,
        _csv_rows,
    )

    return _review_type_b_inventory(
        _csv_rows(kit_dir / "type_b_inventory.csv")
    )


def test_builder_refuses_to_write_over_a_capture_sheet(tmp_path):
    inputs = prepare_builder_inputs(tmp_path)
    kit_dir = inputs[0]
    protected_output = kit_dir / "nps_profiles.csv"
    original = protected_output.read_bytes()

    with pytest.raises(ValueError, match="must not overwrite any source evidence"):
        build_gum(tmp_path, inputs, protected_output)

    assert protected_output.read_bytes() == original


def test_builder_rejects_duplicate_dependence_groups_instead_of_assuming_independence(tmp_path):
    kit_dir = complete_capture_kit(tmp_path)
    rows = review_inventory_as_one_type_b_source(kit_dir)
    second = rows[1]
    second.update({
        "applicability_status": "APPLICABLE",
        "source_reference": "certificate://second-common-effect",
        "source_document_sha256": sha_for("second-common-effect"),
        "quantity_and_units": "relative detector scale factor (dimensionless)",
        "standard_uncertainty": "0.005",
        "standard_uncertainty_units": "dimensionless_relative",
        "distribution": "NORMAL",
        "degrees_of_freedom": "10",
        "relative_sensitivity_mtf": "0",
        "relative_sensitivity_snr_in_squared": "0",
        "relative_sensitivity_kad": "0",
        "relative_sensitivity_nps_out": "1",
        "dependence_group_id": rows[0]["dependence_group_id"],
        "already_captured_in_type_a": "NO",
        "overlap_assessment": "Shared latent source incorrectly entered twice for this test.",
        "evaluation_note": "Test-only source entry.",
        "reviewer_reference": "reviewer-pseudonym-01",
        "review_status": "APPROVED",
    })
    write_csv(kit_dir / "type_b_inventory.csv", TYPE_B_FIELDS, rows)
    inputs = prepare_builder_inputs_with_existing_kit(tmp_path, kit_dir)
    with pytest.raises(ValueError, match="dependence_group_id is shared"):
        build_gum(tmp_path, inputs, tmp_path / "gum.json")


def prepare_builder_inputs_with_existing_kit(tmp_path, kit_dir):
    repeat_manifest_path = tmp_path / "iec-dqe-repeat-study.json"
    assemble_iec_dqe_pilot_capture(kit_dir, repeat_manifest_path)
    repeat_manifest = load_iec_dqe_repeat_manifest(repeat_manifest_path)
    empirical = analyze_iec_dqe_empirical_uncertainty(
        repeat_manifest.blocks, repeat_manifest.config
    )
    type_a_path = tmp_path / "type-a.json"
    type_a_path.write_text(
        json.dumps({
            "schema_version": 1,
            "input_manifest_sha256": repeat_manifest.input_manifest_sha256,
            "analysis": empirical.to_dict(),
        }, allow_nan=False),
        encoding="utf-8",
    )
    design_path = tmp_path / "design.json"
    design_path.write_text(
        json.dumps({
            "study_id": repeat_manifest.config.study_id,
            "estimable": True,
            "planned_independent_blocks": 173,
        }),
        encoding="utf-8",
    )
    return kit_dir, repeat_manifest_path, type_a_path, design_path
