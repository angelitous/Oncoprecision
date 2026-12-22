"""Build a GUM Type B inventory from the reviewed pilot capture inventory.

This module only converts explicit reviewed values. It never chooses a
probability PDF, infers degrees of freedom, estimates sensitivities or invents
source-document evidence.
"""
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from oncoprecision.phantom.iec_dqe_pilot_kit import (
    CAPTURE_SOURCE_FILES,
    TYPE_B_FIELDS,
    verify_iec_dqe_pilot_capture_provenance,
)
from oncoprecision.phantom.iec_empirical_uncertainty_io import (
    load_iec_dqe_repeat_manifest,
)
from oncoprecision.phantom.iec_gum_uncertainty import (
    IECDQETypeBDistribution,
)
from oncoprecision.phantom.iec_gum_uncertainty_io import (
    load_iec_dqe_gum_budget_manifest,
)


GUM_BUDGET_INVENTORY_BUILDER_VERSION = "1.0"
_ALLOWED_APPLICABILITY = {"APPLICABLE", "NOT_APPLICABLE"}
_ALLOWED_TYPE_A_OVERLAP = {"YES", "NO", "NOT_APPLICABLE"}
_ALLOWED_REVIEW_STATUS = {
    "APPROVED",
    "REVIEWED_NOT_APPLICABLE",
    "REVIEWED_TYPE_A_ONLY",
}
_ALLOWED_RELATIVE_UNCERTAINTY_UNITS = {
    "1",
    "RELATIVE",
    "DIMENSIONLESS",
    "DIMENSIONLESS_RELATIVE",
}
_ALLOWED_DISTRIBUTIONS = {item.value for item in IECDQETypeBDistribution}
_ALLOWED_EXPOSURE_MULTIPLIERS = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)


def _strict_json(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Unable to read {label}.") from exc

    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        output: dict[str, Any] = {}
        for key, value in pairs:
            if key in output:
                raise ValueError(f"{label} contains a duplicate JSON key.")
            output[key] = value
        return output

    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError(f"{label} contains a non-standard numeric constant.")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} must be valid UTF-8 JSON.") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} root must be a JSON object.")
    return payload, raw


def _csv_rows(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != TYPE_B_FIELDS:
                raise ValueError("type_b_inventory.csv has an unexpected header or column order.")
            rows = []
            for line_number, row in enumerate(reader, start=2):
                if None in row:
                    raise ValueError(
                        f"type_b_inventory.csv row {line_number} contains extra columns."
                    )
                rows.append({key: (value or "").strip() for key, value in row.items()})
    except OSError as exc:
        raise ValueError("Unable to read type_b_inventory.csv.") from exc
    if not rows:
        raise ValueError("Type B inventory must contain at least one candidate source row.")
    return rows


def _required(row: dict[str, str], field: str, row_label: str) -> str:
    value = row.get(field, "").strip()
    if not value:
        raise ValueError(f"{row_label}.{field} is required.")
    return value


def _number(
    row: dict[str, str],
    field: str,
    row_label: str,
    *,
    positive: bool = False,
) -> float:
    text = _required(row, field, row_label)
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{row_label}.{field} must be numeric.") from exc
    if not math.isfinite(value) or (positive and value <= 0.0):
        condition = "positive and finite" if positive else "finite"
        raise ValueError(f"{row_label}.{field} must be {condition}.")
    return value


def _sha256(value: str, label: str) -> str:
    if (
        len(value) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in value)
    ):
        raise ValueError(f"{label} must be a 64-character SHA-256 hexadecimal digest.")
    return value.lower()


def _degrees_of_freedom(row: dict[str, str], row_label: str) -> float | None:
    value = _required(row, "degrees_of_freedom", row_label).strip().upper()
    if value in ("INFINITE", "INF", "INFINITY"):
        return None
    try:
        degrees = float(value)
    except ValueError as exc:
        raise ValueError(
            f"{row_label}.degrees_of_freedom must be positive or explicitly INFINITE."
        ) from exc
    if not math.isfinite(degrees) or degrees <= 0.0:
        raise ValueError(
            f"{row_label}.degrees_of_freedom must be positive or explicitly INFINITE."
        )
    return degrees


def _review_type_b_inventory(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    source_ids: set[str] = set()
    dependence_groups: set[str] = set()
    included: list[dict[str, Any]] = []
    excluded = {
        "not_applicable_source_ids": [],
        "type_a_only_source_ids": [],
    }

    for index, row in enumerate(rows, start=1):
        label = f"type_b_inventory.csv row {index}"
        source_id = _required(row, "source_id", label)
        category = _required(row, "category", label)
        if source_id in source_ids:
            raise ValueError(f"{label}.source_id is duplicated.")
        source_ids.add(source_id)

        applicability = _required(row, "applicability_status", label).upper()
        if applicability not in _ALLOWED_APPLICABILITY:
            raise ValueError(
                f"{label}.applicability_status must be APPLICABLE or NOT_APPLICABLE; "
                "UNASSESSED rows block GUM manifest generation."
            )
        overlap = _required(row, "already_captured_in_type_a", label).upper()
        review_status = _required(row, "review_status", label).upper()
        reviewer_reference = _required(row, "reviewer_reference", label)
        overlap_assessment = _required(row, "overlap_assessment", label)
        evaluation_note = _required(row, "evaluation_note", label)

        if overlap not in _ALLOWED_TYPE_A_OVERLAP:
            raise ValueError(
                f"{label}.already_captured_in_type_a must be YES, NO or NOT_APPLICABLE."
            )
        source_description = _required(row, "source_description", label)
        source_reference = row.get("source_reference", "").strip()
        dependence_group = (
            _required(row, "dependence_group_id", label)
            if applicability == "APPLICABLE"
            else ""
        )
        if dependence_group:
            if dependence_group in dependence_groups:
                raise ValueError(
                    f"{label}.dependence_group_id is shared by multiple applicable inventory rows. "
                    "Represent a shared latent source as one inventory row with multiple non-zero "
                    "sensitivity coefficients; do not model it as independent sources."
                )
            dependence_groups.add(dependence_group)
        source_document_sha = row.get("source_document_sha256", "").strip()
        quantity_and_units = row.get("quantity_and_units", "").strip()

        if applicability == "NOT_APPLICABLE":
            if (
                overlap != "NOT_APPLICABLE"
                or review_status != "REVIEWED_NOT_APPLICABLE"
            ):
                raise ValueError(
                    f"{label} marked NOT_APPLICABLE must also use "
                    "already_captured_in_type_a=NOT_APPLICABLE and "
                    "review_status=REVIEWED_NOT_APPLICABLE."
                )
            excluded["not_applicable_source_ids"].append(source_id)
            continue

        if overlap == "YES":
            if review_status != "REVIEWED_TYPE_A_ONLY":
                raise ValueError(
                    f"{label} is captured in Type A and must use review_status=REVIEWED_TYPE_A_ONLY."
                )
            if not source_reference or not source_document_sha or not quantity_and_units:
                raise ValueError(
                    f"{label} Type A-only source requires source reference, document SHA-256 and quantity/units."
                )
            _sha256(source_document_sha, f"{label}.source_document_sha256")
            excluded["type_a_only_source_ids"].append(source_id)
            continue
        if overlap != "NO":
            raise ValueError(
                f"{label} applicable Type B source must explicitly state "
                "whether it is already represented in Type A."
            )
        if review_status != "APPROVED":
            raise ValueError(
                f"{label} applicable independent Type B source must have review_status=APPROVED."
            )

        reference = _required(row, "source_reference", label)
        evidence_sha256 = _sha256(
            _required(row, "source_document_sha256", label),
            f"{label}.source_document_sha256",
        )
        quantity_and_units = _required(row, "quantity_and_units", label)
        uncertainty_units = _required(row, "standard_uncertainty_units", label).upper()
        if uncertainty_units not in _ALLOWED_RELATIVE_UNCERTAINTY_UNITS:
            raise ValueError(
                f"{label}.standard_uncertainty_units must identify a dimensionless relative "
                "source quantity (1, relative, dimensionless or dimensionless_relative)."
            )
        standard_uncertainty = _number(
            row, "standard_uncertainty", label, positive=True
        )
        distribution = _required(row, "distribution", label).upper()
        if distribution not in _ALLOWED_DISTRIBUTIONS:
            raise ValueError(
                f"{label}.distribution must be one of {sorted(_ALLOWED_DISTRIBUTIONS)}."
            )

        expanded_text = row.get("expanded_uncertainty_if_certificate", "").strip()
        coverage_text = row.get("certificate_coverage_factor", "").strip()
        if bool(expanded_text) != bool(coverage_text):
            raise ValueError(
                f"{label} certificate expanded uncertainty and coverage factor must be supplied together."
            )
        if expanded_text:
            expanded = _number(
                row, "expanded_uncertainty_if_certificate", label, positive=True
            )
            coverage = _number(
                row, "certificate_coverage_factor", label, positive=True
            )
            if not math.isclose(
                standard_uncertainty,
                expanded / coverage,
                rel_tol=1e-4,
                abs_tol=1e-12,
            ):
                raise ValueError(
                    f"{label} standard_uncertainty must equal certificate expanded uncertainty "
                    "divided by its stated coverage factor."
                )

        degrees = _degrees_of_freedom(row, label)
        coefficients = (
            _number(row, "relative_sensitivity_mtf", label),
            _number(row, "relative_sensitivity_snr_in_squared", label),
            _number(row, "relative_sensitivity_kad", label),
            _number(row, "relative_sensitivity_nps_out", label),
        )
        if all(math.isclose(value, 0.0, rel_tol=0.0, abs_tol=1e-15) for value in coefficients):
            raise ValueError(
                f"{label} must have at least one non-zero relative sensitivity coefficient."
            )

        included.append({
            "source_id": source_id,
            "category": category,
            "reference": reference,
            "distribution": distribution,
            "standard_uncertainty": standard_uncertainty,
            "relative_sensitivity_coefficients": list(coefficients),
            "degrees_of_freedom": degrees,
            "evaluation_note": (
                f"{source_description}; quantity: {quantity_and_units}. "
                f"{evaluation_note} "
                f"Source-document SHA-256: {evidence_sha256}. "
                f"Reviewer: {reviewer_reference}. "
                f"Overlap assessment: {overlap_assessment}"
            ),
        })

    return included, excluded


def verify_iec_dqe_gum_inventory_provenance(
    gum_manifest_path: str | Path,
    provenance_path: str | Path,
    *,
    kit_dir: str | Path,
    repeat_manifest_path: str | Path,
    type_a_analysis_path: str | Path,
    design_plan_path: str | Path,
) -> dict[str, Any]:
    """Verify the GUM manifest is still bound to every reviewed inventory input."""
    gum_path = Path(gum_manifest_path)
    sidecar_path = Path(provenance_path)
    kit_root = Path(kit_dir)
    repeat_path = Path(repeat_manifest_path)
    type_a_path = Path(type_a_analysis_path)
    design_path = Path(design_plan_path)

    gum_payload, gum_raw = _strict_json(gum_path, "GUM uncertainty budget manifest")
    sidecar, sidecar_raw = _strict_json(sidecar_path, "GUM inventory provenance sidecar")
    expected_sidecar_fields = {
        "method_id",
        "method_version",
        "study_id",
        "gum_manifest_sha256",
        "type_b_inventory_sha256",
        "source_artifact_hashes",
        "dependence_assessment_reference",
        "included_type_b_source_ids",
        "excluded_inventory_source_ids",
        "limitations",
    }
    if set(sidecar) != expected_sidecar_fields:
        raise ValueError("GUM inventory provenance sidecar has missing or unknown fields.")
    gum_sha256 = hashlib.sha256(gum_raw).hexdigest()
    sidecar_sha256 = hashlib.sha256(sidecar_raw).hexdigest()
    if (
        sidecar["method_id"] != "ONCOPRECISION-IEC-DQE-GUM-INVENTORY-PROVENANCE"
        or sidecar["method_version"] != GUM_BUDGET_INVENTORY_BUILDER_VERSION
        or sidecar["gum_manifest_sha256"] != gum_sha256
    ):
        raise ValueError("GUM inventory provenance sidecar does not match the exact GUM manifest bytes.")

    config = gum_payload.get("config")
    if (
        gum_payload.get("schema_version") != 1
        or not isinstance(config, dict)
        or config.get("study_id") != sidecar["study_id"]
        or config.get("dependence_assessment_reference")
        != sidecar["dependence_assessment_reference"]
        or not isinstance(sidecar["dependence_assessment_reference"], str)
        or not sidecar["dependence_assessment_reference"].strip()
    ):
        raise ValueError(
            "GUM manifest schema, study ID or dependence-assessment reference does not match its inventory provenance."
        )

    expected_source_hash_keys = {
        "type_b_inventory.csv",
        "empirical_type_a_result",
        "prospective_design_plan",
        "repeat_study_manifest",
        "capture_provenance_sidecar",
    }
    source_hashes = sidecar["source_artifact_hashes"]
    if not isinstance(source_hashes, dict) or set(source_hashes) != expected_source_hash_keys:
        raise ValueError("GUM inventory provenance sidecar has an invalid source-artifact hash inventory.")
    expected_paths = {
        "type_b_inventory.csv": kit_root / "type_b_inventory.csv",
        "empirical_type_a_result": type_a_path,
        "prospective_design_plan": design_path,
        "repeat_study_manifest": repeat_path,
        "capture_provenance_sidecar": Path(
            str(repeat_path) + ".capture-provenance.json"
        ),
    }
    verified_hashes: dict[str, str] = {}
    for key, source_path in expected_paths.items():
        try:
            actual = hashlib.sha256(source_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError(f"GUM provenance source artifact is missing: {key}.") from exc
        declared = source_hashes[key]
        if not isinstance(declared, str) or declared != actual:
            if key == "type_b_inventory.csv":
                raise ValueError(
                    "Type B inventory SHA-256 changed after manifest assembly."
                )
            raise ValueError(f"GUM provenance source SHA-256 mismatch: {key}.")
        verified_hashes[key] = actual

    if sidecar["type_b_inventory_sha256"] != verified_hashes["type_b_inventory.csv"]:
        raise ValueError("GUM Type B inventory SHA-256 does not match its source-artifact record.")

    capture_check = verify_iec_dqe_pilot_capture_provenance(
        repeat_path,
        kit_root,
    )
    repeat_manifest = load_iec_dqe_repeat_manifest(repeat_path)
    type_a_payload, _ = _strict_json(type_a_path, "empirical Type A result")
    design_payload, _ = _strict_json(design_path, "prospective Fisher-z design")
    if (
        repeat_manifest.config.study_id != sidecar["study_id"]
        or type_a_payload.get("input_manifest_sha256")
        != repeat_manifest.input_manifest_sha256
        or type_a_payload.get("input_manifest_sha256")
        != capture_check["manifest_sha256"]
    ):
        raise ValueError("Empirical Type A result and repeat-study manifest are not from the same captured study version.")
    if design_payload.get("study_id") != sidecar["study_id"]:
        raise ValueError("Prospective design plan study_id does not match the GUM inventory provenance.")
    if (
        config.get("type_a_result_sha256") != verified_hashes["empirical_type_a_result"]
        or config.get("design_plan_sha256") != verified_hashes["prospective_design_plan"]
        or config.get("planned_independent_block_count")
        != design_payload.get("planned_independent_blocks")
        or config.get("type_a_independent_block_count") != len(repeat_manifest.blocks)
    ):
        raise ValueError("GUM manifest Type A/design/block metadata does not match its source artifacts.")

    configured_sources = config.get("type_b_sources")
    included_ids = sidecar["included_type_b_source_ids"]
    if (
        not isinstance(configured_sources, list)
        or not isinstance(included_ids, list)
        or not all(isinstance(value, str) and value.strip() for value in included_ids)
    ):
        raise ValueError("GUM manifest Type B source inventory is invalid.")
    config_source_ids = [
        item.get("source_id")
        for item in configured_sources
        if isinstance(item, dict)
    ]
    if (
        len(config_source_ids) != len(configured_sources)
        or not all(isinstance(value, str) and value.strip() for value in config_source_ids)
        or len(set(config_source_ids)) != len(config_source_ids)
        or len(set(included_ids)) != len(included_ids)
        or set(config_source_ids) != set(included_ids)
    ):
        raise ValueError("GUM manifest Type B source IDs do not match the reviewed inventory sidecar.")

    reviewed_sources, reviewed_exclusions = _review_type_b_inventory(
        _csv_rows(kit_root / "type_b_inventory.csv")
    )
    if configured_sources != reviewed_sources:
        raise ValueError(
            "GUM manifest Type B sources do not match the currently reviewed Type B inventory."
        )
    if sidecar["excluded_inventory_source_ids"] != reviewed_exclusions:
        raise ValueError(
            "GUM inventory exclusions do not match the currently reviewed Type B inventory."
        )

    return {
        "verification_state": "VERIFIED",
        "study_id": sidecar["study_id"],
        "gum_manifest_sha256": gum_sha256,
        "inventory_provenance_sha256": sidecar_sha256,
        "verified_source_artifact_hashes": verified_hashes,
        "included_type_b_source_ids": sorted(included_ids),
        "capture_provenance_sha256": capture_check["capture_provenance_sha256"],
        "authentication_note": (
            "SHA-256 verifies byte integrity and linkage; it is not a digital signature, "
            "certificate authenticity check or proof of physical source independence."
        ),
    }


def build_iec_dqe_gum_budget_manifest_from_inventory(
    kit_dir: str | Path,
    repeat_manifest_path: str | Path,
    type_a_analysis_path: str | Path,
    design_plan_path: str | Path,
    output_manifest: str | Path,
    *,
    evaluation_reference: str,
    axis: str,
    exposure_multiplier: float,
    frequency_cycles_per_mm: float,
    type_a_estimator: str,
    dependence_assessment_reference: str,
    monte_carlo_draws: int = 100000,
    random_seed: int = 20261212,
    coverage_probability: float = 0.95,
    first_order_comparison_tolerance_percent: float | None = None,
    monte_carlo_stability_tolerance_percent: float = 2.0,
) -> dict[str, Any]:
    """Convert an approved Type B CSV inventory into a strict pilot GUM manifest."""
    if not isinstance(evaluation_reference, str) or not evaluation_reference.strip():
        raise ValueError("evaluation_reference must be a non-empty predeclared reference.")
    axis_value = str(axis).upper()
    if axis_value not in ("HORIZONTAL", "VERTICAL"):
        raise ValueError("axis must be HORIZONTAL or VERTICAL.")
    if (
        isinstance(exposure_multiplier, bool)
        or not isinstance(exposure_multiplier, (int, float))
        or not math.isfinite(float(exposure_multiplier))
        or float(exposure_multiplier) not in _ALLOWED_EXPOSURE_MULTIPLIERS
    ):
        raise ValueError("exposure_multiplier must be one of the seven prespecified NPS levels.")
    if (
        isinstance(frequency_cycles_per_mm, bool)
        or not isinstance(frequency_cycles_per_mm, (int, float))
        or not math.isfinite(float(frequency_cycles_per_mm))
        or float(frequency_cycles_per_mm) < 0.0
    ):
        raise ValueError("frequency_cycles_per_mm must be finite and non-negative.")
    if type_a_estimator not in ("SINGLE_BLOCK", "MEAN_OF_INDEPENDENT_BLOCKS"):
        raise ValueError("type_a_estimator must be SINGLE_BLOCK or MEAN_OF_INDEPENDENT_BLOCKS.")
    if not isinstance(dependence_assessment_reference, str) or not dependence_assessment_reference.strip():
        raise ValueError("A dependence_assessment_reference is required.")
    if (
        isinstance(monte_carlo_draws, bool)
        or not isinstance(monte_carlo_draws, int)
        or not 10000 <= monte_carlo_draws <= 2000000
        or monte_carlo_draws % 2
    ):
        raise ValueError("monte_carlo_draws must be even and in [10000, 2000000].")
    if isinstance(random_seed, bool) or not isinstance(random_seed, int) or random_seed < 0:
        raise ValueError("random_seed must be a non-negative integer.")
    if (
        isinstance(coverage_probability, bool)
        or not isinstance(coverage_probability, (int, float))
        or not math.isfinite(float(coverage_probability))
        or not 0.5 < float(coverage_probability) < 0.9999
    ):
        raise ValueError("coverage_probability must be in (0.5, 0.9999).")
    if first_order_comparison_tolerance_percent is not None and (
        isinstance(first_order_comparison_tolerance_percent, bool)
        or not isinstance(first_order_comparison_tolerance_percent, (int, float))
        or not math.isfinite(float(first_order_comparison_tolerance_percent))
        or float(first_order_comparison_tolerance_percent) < 0.0
    ):
        raise ValueError("first_order_comparison_tolerance_percent must be null or non-negative.")
    if (
        isinstance(monte_carlo_stability_tolerance_percent, bool)
        or not isinstance(monte_carlo_stability_tolerance_percent, (int, float))
        or not math.isfinite(float(monte_carlo_stability_tolerance_percent))
        or float(monte_carlo_stability_tolerance_percent) < 0.0
    ):
        raise ValueError("monte_carlo_stability_tolerance_percent must be finite and non-negative.")

    kit_root = Path(kit_dir)
    repeat_manifest = Path(repeat_manifest_path)
    type_a_analysis = Path(type_a_analysis_path)
    design_plan = Path(design_plan_path)
    verify_iec_dqe_pilot_capture_provenance(repeat_manifest, kit_root)
    loaded_repeat = load_iec_dqe_repeat_manifest(repeat_manifest)
    study_id = loaded_repeat.config.study_id
    capture_settings, _ = _strict_json(kit_root / "study_settings.json", "pilot study settings")
    if capture_settings.get("study_id") != study_id or capture_settings.get("stage") != "PILOT":
        raise ValueError("Pilot capture settings do not match the repeat-study manifest.")

    type_a_payload, type_a_raw = _strict_json(type_a_analysis, "empirical Type A result")
    type_a_result = type_a_payload.get("analysis", type_a_payload)
    if not isinstance(type_a_result, dict):
        raise ValueError("Empirical Type A result analysis must be a JSON object.")
    declared_repeat_sha = type_a_payload.get("input_manifest_sha256")
    expected_repeat_sha = loaded_repeat.input_manifest_sha256
    if declared_repeat_sha != expected_repeat_sha:
        declared_label = (
            declared_repeat_sha[:12]
            if isinstance(declared_repeat_sha, str)
            else "MISSING_OR_INVALID"
        )
        expected_label = (
            expected_repeat_sha[:12]
            if isinstance(expected_repeat_sha, str)
            else "MISSING_OR_INVALID"
        )
        raise ValueError(
            "Empirical Type A result input_manifest_sha256 does not match the current "
            f"repeat-study manifest (declared={declared_label}, expected={expected_label})."
        )
    if (
        type_a_result.get("state") != "ESTIMATED"
        or type_a_result.get("study_id") != study_id
        or type_a_result.get("independent_block_count") != len(loaded_repeat.blocks)
    ):
        raise ValueError(
            "Empirical Type A result must be ESTIMATED and match the pilot study ID/block count."
        )
    type_a_sha256 = hashlib.sha256(type_a_raw).hexdigest()

    plan_payload, plan_raw = _strict_json(design_plan, "prospective Fisher-z study design")
    planned_blocks = plan_payload.get("planned_independent_blocks")
    if (
        plan_payload.get("study_id") != study_id
        or plan_payload.get("estimable") is not True
        or isinstance(planned_blocks, bool)
        or not isinstance(planned_blocks, int)
        or planned_blocks < 5
    ):
        raise ValueError("Prospective study design must be estimable and match the pilot study ID.")
    design_sha256 = hashlib.sha256(plan_raw).hexdigest()

    inventory_rows = _csv_rows(kit_root / "type_b_inventory.csv")
    type_b_sources, excluded = _review_type_b_inventory(inventory_rows)

    target = Path(output_manifest)
    capture_sidecar = Path(str(repeat_manifest) + ".capture-provenance.json")
    provenance_path = Path(str(target) + ".inventory-provenance.json")
    protected_inputs = {
        repeat_manifest.resolve(),
        type_a_analysis.resolve(),
        design_plan.resolve(),
        capture_sidecar.resolve(),
        *[(kit_root / filename).resolve() for filename in CAPTURE_SOURCE_FILES],
    }
    if target.resolve() in protected_inputs or provenance_path.resolve() in protected_inputs:
        raise ValueError("GUM output paths must not overwrite any source evidence or capture-kit file.")
    if target.exists() or provenance_path.exists():
        raise ValueError(
            "GUM output manifest or provenance sidecar already exists; choose a new versioned output path."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "study_id": study_id,
        "evaluation_reference": evaluation_reference.strip(),
        "axis": axis_value,
        "exposure_multiplier": float(exposure_multiplier),
        "frequency_cycles_per_mm": float(frequency_cycles_per_mm),
        "type_a_independent_block_count": len(loaded_repeat.blocks),
        "type_a_estimator": type_a_estimator,
        "type_a_covariance_reference": (
            f"sha256:{type_a_sha256}/axis:{axis_value}/"
            f"exposure:{float(exposure_multiplier):g}x/"
            f"frequency:{float(frequency_cycles_per_mm):g}_cycles_per_mm"
        ),
        "type_a_result_sha256": type_a_sha256,
        "type_b_sources": type_b_sources,
        "type_b_inventory_complete": True,
        "type_a_type_b_independent": True,
        "type_b_sources_independent": True,
        "dependence_assessment_reference": dependence_assessment_reference.strip(),
        "analysis_stage": "PILOT",
        "planned_independent_block_count": planned_blocks,
        "design_plan_reference": f"sha256:{design_sha256}",
        "design_plan_sha256": design_sha256,
        "monte_carlo_draws": monte_carlo_draws,
        "random_seed": random_seed,
        "coverage_probability": float(coverage_probability),
        "first_order_comparison_tolerance_percent": (
            None
            if first_order_comparison_tolerance_percent is None
            else float(first_order_comparison_tolerance_percent)
        ),
        "monte_carlo_stability_tolerance_percent": float(
            monte_carlo_stability_tolerance_percent
        ),
    }
    manifest = {"schema_version": 1, "config": config}
    raw_manifest = json.dumps(
        manifest, indent=2, ensure_ascii=False, allow_nan=False
    ) + "\n"
    target.write_text(raw_manifest, encoding="utf-8")
    try:
        loaded_gum = load_iec_dqe_gum_budget_manifest(
            target,
            type_a_result_path=type_a_analysis,
            design_plan_path=design_plan,
        )
    except (OSError, ValueError, TypeError):
        target.unlink(missing_ok=True)
        raise

    _, capture_provenance_raw = _strict_json(
        capture_sidecar,
        "pilot capture-provenance sidecar",
    )
    source_hashes = {
        "type_b_inventory.csv": hashlib.sha256(
            (kit_root / "type_b_inventory.csv").read_bytes()
        ).hexdigest(),
        "empirical_type_a_result": type_a_sha256,
        "prospective_design_plan": design_sha256,
        "repeat_study_manifest": loaded_repeat.input_manifest_sha256,
        "capture_provenance_sidecar": hashlib.sha256(
            capture_provenance_raw
        ).hexdigest(),
    }
    provenance = {
        "method_id": "ONCOPRECISION-IEC-DQE-GUM-INVENTORY-PROVENANCE",
        "method_version": GUM_BUDGET_INVENTORY_BUILDER_VERSION,
        "study_id": study_id,
        "gum_manifest_sha256": loaded_gum.input_manifest_sha256,
        "type_b_inventory_sha256": source_hashes["type_b_inventory.csv"],
        "source_artifact_hashes": source_hashes,
        "dependence_assessment_reference": dependence_assessment_reference.strip(),
        "included_type_b_source_ids": [
            item["source_id"] for item in type_b_sources
        ],
        "excluded_inventory_source_ids": excluded,
        "limitations": [
            "SHA-256 values establish byte-level integrity only; they are not digital signatures.",
            "Source-document hashes are declared by the reviewer and are not independently resolved against external certificate stores.",
            "The tool verifies that dependence evidence is referenced; it does not prove physical independence or correctness of sensitivity coefficients/PDFs.",
        ],
    }
    provenance_raw = json.dumps(
        provenance, indent=2, ensure_ascii=False, allow_nan=False
    ) + "\n"
    try:
        provenance_path.write_text(provenance_raw, encoding="utf-8")
    except OSError as exc:
        target.unlink(missing_ok=True)
        raise ValueError("Unable to write GUM inventory provenance sidecar.") from exc

    return {
        "study_id": study_id,
        "gum_manifest_path": str(target),
        "gum_manifest_sha256": loaded_gum.input_manifest_sha256,
        "provenance_sidecar": provenance_path.name,
        "provenance_sha256": hashlib.sha256(
            provenance_raw.encode("utf-8")
        ).hexdigest(),
        "included_type_b_source_count": len(type_b_sources),
        "included_type_b_source_ids": [item["source_id"] for item in type_b_sources],
        "excluded_inventory_source_ids": excluded,
        "type_a_block_count": len(loaded_repeat.blocks),
        "planned_independent_block_count": planned_blocks,
        "evaluation_point": {
            "axis": axis_value,
            "exposure_multiplier": float(exposure_multiplier),
            "frequency_cycles_per_mm": float(frequency_cycles_per_mm),
        },
        "use": "research_only",
    }
