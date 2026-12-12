"""Pilot capture kit for IEC DQE repeatability studies.

This module generates blank, schema-aligned capture sheets and assembles them
into the strict repeat-study JSON manifest. It never fabricates measurements,
calibration values, uncertainty distributions or certificates.
"""
import csv
import hashlib
import json
import math
from pathlib import Path
import random
from typing import Any, Iterable

from oncoprecision.phantom.nps_series import NPS_REQUIRED_EXPOSURE_MULTIPLIERS


PILOT_KIT_VERSION = "1.0"
ACQUISITION_TYPES = ("MTF_HORIZONTAL", "MTF_VERTICAL", "NPS_KAD")
NPS_MULTIPLIERS = tuple(float(value) for value in NPS_REQUIRED_EXPOSURE_MULTIPLIERS)

BLOCK_FIELDS = (
    "block_reference", "session_reference", "acquired_at", "facility_reference",
    "scanner_profile_id", "operator_reference", "phantom_reference",
    "protocol_reference", "fixed_setup_reference", "beam_quality_reference",
    "spectrum_reference", "first_hvl_mm_al", "first_hvl_measurement_reference",
    "detector_calibration_state_reference", "flat_field_correction_reference",
    "flat_field_correction_applied", "image_pipeline_id",
    "dosimeter_calibration_reference", "detector_plane_correction_reference",
    "detector_plane_measurement_position_reference", "stp_calibration_reference",
    "stp_slope_pixel_value_per_ugy", "stp_intercept_pixel_value",
    "stp_response_r_squared", "snr_in_squared_per_mm2_per_ugy",
    "snr_in_squared_calculation_reference", "snr_in_squared_uncertainty_reference",
    "environment_reference",
)
STP_FIELDS = ("block_reference", "source_index", "artifact_reference", "artifact_sha256")
ACQUISITION_FIELDS = (
    "block_reference", "planned_sequence_index", "planned_acquisition_type",
    "planned_exposure_multiplier", "actual_sequence_index", "actual_acquisition_type",
    "actual_exposure_multiplier", "acquisition_setting_reference", "acquired_at",
    "artifact_group_reference", "deviation_note",
)
MTF_PROFILE_FIELDS = (
    "block_reference", "axis", "frequency_cycles_per_mm", "mtf",
    "artifact_reference", "artifact_sha256", "exposure_setting_reference",
    "stp_calibration_reference", "detector_calibration_state_reference",
    "flat_field_correction_reference", "image_pipeline_id",
)
NPS_LEVEL_FIELDS = (
    "block_reference", "exposure_multiplier", "kad_ugy", "kad_measurement_reference",
    "kad_exposure_level_reference", "kad_acquisition_setting_reference",
    "nps_exposure_level_reference", "nps_acquisition_setting_reference",
    "nps_artifact_references", "nps_artifact_sha256", "stp_calibration_reference",
    "detector_calibration_state_reference", "flat_field_correction_reference",
    "image_pipeline_id",
)
NPS_PROFILE_FIELDS = (
    "block_reference", "exposure_multiplier", "axis",
    "frequency_cycles_per_mm", "nps_out",
)
TYPE_B_FIELDS = (
    "source_id", "category", "applicability_status", "source_description",
    "source_reference", "source_document_sha256", "quantity_and_units",
    "standard_uncertainty", "standard_uncertainty_units", "distribution",
    "expanded_uncertainty_if_certificate", "certificate_coverage_factor",
    "degrees_of_freedom", "relative_sensitivity_mtf",
    "relative_sensitivity_snr_in_squared", "relative_sensitivity_kad",
    "relative_sensitivity_nps_out", "dependence_group_id",
    "already_captured_in_type_a", "overlap_assessment", "evaluation_note",
    "reviewer_reference", "review_status",
)
DECISION_FIELDS = (
    "block_reference", "preflight_status", "reviewer_reference", "decision",
    "reason_reference", "corrective_action_reference", "reviewed_at",
)
CAPTURE_SOURCE_FILES = (
    "README.md",
    "study_settings.json",
    "randomization_plan.json",
    "block_register.csv",
    "stp_calibration_sources.csv",
    "acquisition_log.csv",
    "mtf_profiles.csv",
    "nps_levels.csv",
    "nps_profiles.csv",
    "type_b_inventory.csv",
    "block_decision_log.csv",
)

TYPE_B_CANDIDATES = (
    ("DOSIMETER_CALIBRATION", "Dosimeter certificate and calibration-chain uncertainty."),
    ("DOSIMETER_ENERGY_RESPONSE", "Energy and beam-quality response over the study spectrum."),
    ("DOSIMETER_LINEARITY", "Kerma-rate/exposure linearity over the seven acquisition levels."),
    ("DOSIMETER_STABILITY", "Short-term repeatability, drift and zero stability."),
    ("BEAM_QUALITY_KVP_HVL", "kVp, first-HVL and beam-quality measurement uncertainty."),
    ("SPECTRUM_FILTRATION", "Spectrum, target/filter and filtration characterization."),
    ("GEOMETRY_DETECTOR_PLANE", "Source-detector distance, positioning and detector-plane correction."),
    ("DETECTOR_SPATIAL_CALIBRATION", "Pixel pitch, spatial scale and axis calibration."),
    ("STP_CALIBRATION_FIT", "STP calibration fit, source readings and model uncertainty."),
    ("MTF_EDGE_ANALYSIS", "Edge alignment, edge spread, differentiation, window and MTF processing."),
    ("NPS_ESTIMATION", "ROI selection, detrending, windowing and finite-sample NPS estimation."),
    ("DETECTOR_GAIN_OFFSET", "Detector gain, offset, linearization and image-response state."),
    ("FLAT_FIELD_CORRECTION", "Flat-field acquisition, correction and residual nonuniformity."),
    ("IMAGE_PROCESSING", "Image pipeline, corrections and processing affecting measured signals."),
    ("ENVIRONMENT_DETECTOR_STATE", "Temperature, warm-up, detector state and temporal drift."),
    ("REFERENCE_PHANTOM", "Phantom geometry, material, positioning and dimensional references."),
)


def _write_csv(path: Path, fields: Iterable[str], rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _blank_block_row(block_reference: str) -> dict[str, str]:
    row = {name: "" for name in BLOCK_FIELDS}
    row["block_reference"] = block_reference
    return row


def _randomized_acquisition_plan(block_reference: str, seed: int) -> list[dict[str, str]]:
    tasks = [
        {"acquisition_type": "MTF_HORIZONTAL", "exposure_multiplier": ""},
        {"acquisition_type": "MTF_VERTICAL", "exposure_multiplier": ""},
        *[
            {"acquisition_type": "NPS_KAD", "exposure_multiplier": f"{value:g}"}
            for value in NPS_MULTIPLIERS
        ],
    ]
    rng = random.Random(f"{seed}:{block_reference}")
    rng.shuffle(tasks)
    return [
        {
            "block_reference": block_reference,
            "planned_sequence_index": str(index),
            "planned_acquisition_type": task["acquisition_type"],
            "planned_exposure_multiplier": task["exposure_multiplier"],
            "actual_sequence_index": "",
            "actual_acquisition_type": "",
            "actual_exposure_multiplier": "",
            "acquisition_setting_reference": "",
            "acquired_at": "",
            "artifact_group_reference": "",
            "deviation_note": "",
        }
        for index, task in enumerate(tasks, start=1)
    ]


def create_iec_dqe_pilot_kit(
    study_id: str,
    output_dir: str | Path,
    *,
    randomization_seed: int,
    pilot_block_count: int = 5,
) -> dict[str, Any]:
    """Create blank CSV capture sheets and a prospective randomized order."""
    if not isinstance(study_id, str) or not study_id.strip():
        raise ValueError("study_id must be a non-empty pseudonymous identifier.")
    if isinstance(randomization_seed, bool) or not isinstance(randomization_seed, int):
        raise ValueError("randomization_seed must be an integer.")
    if (
        isinstance(pilot_block_count, bool)
        or not isinstance(pilot_block_count, int)
        or pilot_block_count < 5
    ):
        raise ValueError("pilot_block_count must be an integer of at least five.")

    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    block_ids = [
        f"{study_id}-PILOT-B{index:02d}"
        for index in range(1, pilot_block_count + 1)
    ]
    settings = {
        "kit_version": PILOT_KIT_VERSION,
        "study_id": study_id,
        "stage": "PILOT",
        "reference_first_hvl_mm_al": None,
        "first_hvl_relative_tolerance_percent": None,
        "minimum_independent_blocks": 5,
        "monte_carlo_draws": 20000,
        "random_seed": randomization_seed,
        "zero_variance_tolerance": 1e-14,
        "first_order_comparison_tolerance_percent": None,
        "notes": [
            "Set reference_first_hvl_mm_al and first_hvl_relative_tolerance_percent prospectively before acquisition.",
            "Use pseudonymous references only; this kit is not a DICOM de-identification mechanism.",
            "The randomization seed and schedule are audit aids; record actual sequence and deviations.",
            "This pilot is exploratory and is not confirmatory correlation evidence.",
        ],
    }
    (root / "study_settings.json").write_text(
        json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    _write_csv(
        root / "block_register.csv",
        BLOCK_FIELDS,
        (_blank_block_row(block_id) for block_id in block_ids),
    )
    _write_csv(
        root / "stp_calibration_sources.csv",
        STP_FIELDS,
        (
            {
                "block_reference": block_id,
                "source_index": str(source_index),
                "artifact_reference": "",
                "artifact_sha256": "",
            }
            for block_id in block_ids
            for source_index in range(1, 4)
        ),
    )
    acquisition_rows = [
        row
        for block_id in block_ids
        for row in _randomized_acquisition_plan(block_id, randomization_seed)
    ]
    _write_csv(root / "acquisition_log.csv", ACQUISITION_FIELDS, acquisition_rows)
    _write_csv(root / "mtf_profiles.csv", MTF_PROFILE_FIELDS, [])
    _write_csv(
        root / "nps_levels.csv",
        NPS_LEVEL_FIELDS,
        (
            {
                "block_reference": block_id,
                "exposure_multiplier": f"{multiplier:g}",
                "kad_ugy": "",
                "kad_measurement_reference": "",
                "kad_exposure_level_reference": "",
                "kad_acquisition_setting_reference": "",
                "nps_exposure_level_reference": "",
                "nps_acquisition_setting_reference": "",
                "nps_artifact_references": "",
                "nps_artifact_sha256": "",
                "stp_calibration_reference": "",
                "detector_calibration_state_reference": "",
                "flat_field_correction_reference": "",
                "image_pipeline_id": "",
            }
            for block_id in block_ids
            for multiplier in NPS_MULTIPLIERS
        ),
    )
    _write_csv(root / "nps_profiles.csv", NPS_PROFILE_FIELDS, [])
    _write_csv(
        root / "type_b_inventory.csv",
        TYPE_B_FIELDS,
        (
            {
                "source_id": f"{study_id}-TYPEB-{index:02d}",
                "category": category,
                "applicability_status": "UNASSESSED",
                "source_description": description,
                "source_reference": "",
                "source_document_sha256": "",
                "quantity_and_units": "",
                "standard_uncertainty": "",
                "standard_uncertainty_units": "",
                "distribution": "",
                "expanded_uncertainty_if_certificate": "",
                "certificate_coverage_factor": "",
                "degrees_of_freedom": "",
                "relative_sensitivity_mtf": "",
                "relative_sensitivity_snr_in_squared": "",
                "relative_sensitivity_kad": "",
                "relative_sensitivity_nps_out": "",
                "dependence_group_id": "",
                "already_captured_in_type_a": "UNASSESSED",
                "overlap_assessment": "",
                "evaluation_note": "",
                "reviewer_reference": "",
                "review_status": "PENDING_EVIDENCE",
            }
            for index, (category, description) in enumerate(TYPE_B_CANDIDATES, start=1)
        ),
    )
    _write_csv(
        root / "block_decision_log.csv",
        DECISION_FIELDS,
        (
            {
                "block_reference": block_id,
                "preflight_status": "NOT_RUN",
                "reviewer_reference": "",
                "decision": "",
                "reason_reference": "",
                "corrective_action_reference": "",
                "reviewed_at": "",
            }
            for block_id in block_ids
        ),
    )

    plan = {
        "kit_version": PILOT_KIT_VERSION,
        "study_id": study_id,
        "stage": "PILOT",
        "randomization_seed": randomization_seed,
        "randomization_method": (
            "Python random.Random; each block is shuffled independently using "
            "the seed combined with the pseudonymous block reference."
        ),
        "blocks": [
            {
                "block_reference": block_id,
                "acquisition_order": [
                    {
                        "sequence_index": int(row["planned_sequence_index"]),
                        "acquisition_type": row["planned_acquisition_type"],
                        "exposure_multiplier": (
                            float(row["planned_exposure_multiplier"])
                            if row["planned_exposure_multiplier"]
                            else None
                        ),
                    }
                    for row in acquisition_rows
                    if row["block_reference"] == block_id
                ],
            }
            for block_id in block_ids
        ],
        "limitations": [
            "Use this randomization plan only if it is approved before acquisition.",
            "A planned schedule does not prove actual acquisitions followed it.",
            "Record actual sequence and every deviation in acquisition_log.csv.",
        ],
    }
    (root / "randomization_plan.json").write_text(
        json.dumps(plan, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(_pilot_kit_readme(study_id), encoding="utf-8")
    return {
        "study_id": study_id,
        "output_dir": str(root),
        "pilot_block_count": pilot_block_count,
        "planned_acquisition_count": len(acquisition_rows),
        "type_b_candidate_count": len(TYPE_B_CANDIDATES),
        "files": [
            "README.md", "study_settings.json", "randomization_plan.json",
            "block_register.csv", "stp_calibration_sources.csv",
            "acquisition_log.csv", "mtf_profiles.csv", "nps_levels.csv",
            "nps_profiles.csv", "type_b_inventory.csv", "block_decision_log.csv",
        ],
    }


def _pilot_kit_readme(study_id: str) -> str:
    return f"""# IEC DQE pilot capture kit — {study_id}

**Stage:** PILOT / exploratory feasibility  
**Minimum:** five complete independent acquisition blocks  
**Manifest contract:** schemas/iec-dqe-repeat-study.schema.json (version 1)

## Before acquisition

1. Approve the study protocol, scanner/phantom configuration, reference beam quality, first-HVL tolerance, dosimeter, detector state, flat-field correction and analysis pipeline.
2. Set reference_first_hvl_mm_al and first_hvl_relative_tolerance_percent in study_settings.json before acquisition. Do not derive tolerance from observed pilot results.
3. Review and approve randomization_plan.json before acquisition. Preserve its seed and approved schedule.
4. Assign pseudonymous block/session/operator/facility references. Do not include names, patient identifiers, medical record numbers, dates of birth or direct identifiers. This is metadata minimization, not DICOM de-identification.
5. Determine which Type B candidate sources apply. Record evidence and evaluation for each; mark non-applicable sources with a reason. Never assign a PDF or uncertainty by guess.

## Capture files

- block_register.csv: one row per independent block; fill block-level references and measured STP/SNR_in² values.
- stp_calibration_sources.csv: at least three distinct STP source artifacts per block, each with SHA-256.
- acquisition_log.csv: two MTF and seven NPS/K_AD acquisitions. Fill actual sequence/type/level and setting. Record deviations; never overwrite planned order.
- mtf_profiles.csv: long-form MTF points; at least two frequency points for each block and direction. Repeat image hash and shared calibration references on every row.
- nps_levels.csv: exactly seven rows per block, one for each required exposure multiplier. Enter K_AD, linked references and NPS artifact references/hashes separated by |.
- nps_profiles.csv: long-form horizontal and vertical NPS values; at least two frequency points per block, level and direction.
- type_b_inventory.csv: inventory and review of Type B source families. Supported distribution labels are NORMAL, RECTANGULAR, TRIANGULAR and U_SHAPED. Select a PDF only after documenting why it fits the source.
- block_decision_log.csv: preserve preflight outcome, independent review and corrective-action reference. Never delete rejected or quarantined blocks.

## Per-block acceptance criteria

A block is eligible for pilot analysis only when:

- It is an independent session with unique block, session, timestamp, STP calibration and first-HVL measurement references.
- At least three distinct STP source artifacts have unique SHA-256 hashes and the STP fit has R² ≥ 0.99.
- Both horizontal and vertical MTF curves are present, distinct, share block STP/calibration/processing state and start at (0 cycles/mm, MTF 1).
- All seven required NPS multipliers appear exactly once, in both directions, with positive finite NPS values and matching frequency grids.
- Each level has positive K_AD linked to the same exposure and acquisition setting as its NPS.
- The two MTF and seven NPS/K_AD actual sequence indices are unique and cover 1–9.
- First HVL falls within the prospectively declared relative tolerance.
- Artifact references/hashes are unique and experimental scope is fixed across pooled blocks.

Preflight outcomes: ACCEPT_FOR_PILOT, QUARANTINE or REJECT. A study is READY_FOR_PILOT_ANALYSIS only when every submitted block passes and at least five complete independent blocks are present. This does not make the pilot confirmatory or establish complete Type B uncertainty.

## Assemble and preflight

After completing the sheets:

~~~powershell
oncoprecision assemble-iec-dqe-pilot-capture --kit-dir ".\\iec-dqe-pilot-kit" --output-manifest ".\\iec-dqe-repeat-study.json"
oncoprecision preflight-iec-dqe-pilot --manifest ".\\iec-dqe-repeat-study.json" --kit-dir ".\\iec-dqe-pilot-kit" --output-json ".\\pilot-preflight.json"
~~~

The pilot-specific command below rechecks the capture sidecar and reruns the complete preflight itself before calling the empirical estimator. A HOLD stops the run and writes only the preflight report.

~~~powershell
oncoprecision analyze-iec-dqe-pilot-repeat-study --manifest ".\\iec-dqe-repeat-study.json" --kit-dir ".\\iec-dqe-pilot-kit" --output-dir ".\\analysis-output"
~~~

Retain the original capture kit, JSON manifest, randomization plan, preflight report, source files and hashes as one controlled pilot evidence package. The assembler also creates a sidecar named manifest.capture-provenance.json. Preflight requires the original kit directory, verifies the exact manifest hash and recomputes SHA-256 for every capture sheet, randomization plan, Type B inventory and decision log. This is integrity checking, not a digital signature or proof of who approved the files.

## Scope and limitations

This kit does not acquire images, calibrate equipment, establish clinical performance, certify a detector or establish IEC 62220-1-2 conformity. It does not make a failed acquisition acceptable by editing metadata. Acquisition and source evidence require review under the facility's authorized procedures by a qualified medical physicist/metrologist.
"""


def _read_csv(path: Path, expected_fields: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.exists():
        raise ValueError(f"Required capture sheet is missing: {path.name}.")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != expected_fields:
            raise ValueError(f"{path.name} has an unexpected header or column order.")
        rows = []
        for row_number, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(f"{path.name} row {row_number} has excess columns.")
            rows.append({key: (value or "").strip() for key, value in row.items()})
        return rows


def _required(row: dict[str, str], key: str, label: str) -> str:
    value = row.get(key, "").strip()
    if not value:
        raise ValueError(f"{label}.{key} is required.")
    return value


def _number(row: dict[str, str], key: str, label: str, *, positive: bool = False) -> float:
    value = _required(row, key, label)
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label}.{key} must be numeric.") from exc
    if not math.isfinite(number) or (positive and number <= 0.0):
        requirement = "positive and finite" if positive else "finite"
        raise ValueError(f"{label}.{key} must be {requirement}.")
    return number


def _integer(row: dict[str, str], key: str, label: str) -> int:
    value = _required(row, key, label)
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{label}.{key} must be an integer.") from exc


def _pipe_list(row: dict[str, str], key: str, label: str) -> tuple[str, ...]:
    values = tuple(value.strip() for value in _required(row, key, label).split("|"))
    if any(not value for value in values) or len(set(values)) != len(values):
        raise ValueError(f"{label}.{key} must contain unique non-empty values separated by '|'.")
    return values


def _consistent(rows: list[dict[str, str]], key: str, label: str) -> str:
    values = {_required(row, key, label) for row in rows}
    if len(values) != 1:
        raise ValueError(f"{label}.{key} must be identical on every profile row.")
    return next(iter(values))


def assemble_iec_dqe_pilot_capture(
    kit_dir: str | Path,
    output_manifest: str | Path,
) -> dict[str, Any]:
    """Assemble completed capture sheets into the current strict study manifest."""
    root = Path(kit_dir)
    try:
        settings = json.loads((root / "study_settings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("study_settings.json must be readable valid JSON.") from exc
    allowed_settings = {
        "kit_version", "study_id", "stage", "reference_first_hvl_mm_al",
        "first_hvl_relative_tolerance_percent", "minimum_independent_blocks",
        "monte_carlo_draws", "random_seed", "zero_variance_tolerance",
        "first_order_comparison_tolerance_percent", "notes",
    }
    if not isinstance(settings, dict) or set(settings) != allowed_settings:
        raise ValueError("study_settings.json has missing or unknown fields.")
    if settings["kit_version"] != PILOT_KIT_VERSION or settings["stage"] != "PILOT":
        raise ValueError("Only a version 1 PILOT kit is accepted.")
    study_id = settings["study_id"]
    if not isinstance(study_id, str) or not study_id.strip():
        raise ValueError("study_settings.json.study_id is required.")
    reference_hvl = settings["reference_first_hvl_mm_al"]
    hvl_tolerance = settings["first_hvl_relative_tolerance_percent"]
    if (
        isinstance(reference_hvl, bool) or not isinstance(reference_hvl, (int, float))
        or not math.isfinite(float(reference_hvl)) or float(reference_hvl) <= 0.0
    ):
        raise ValueError("Set a prospective positive reference_first_hvl_mm_al before assembly.")
    if (
        isinstance(hvl_tolerance, bool) or not isinstance(hvl_tolerance, (int, float))
        or not math.isfinite(float(hvl_tolerance)) or float(hvl_tolerance) < 0.0
    ):
        raise ValueError("Set a prospective non-negative first_hvl_relative_tolerance_percent before assembly.")
    if settings["minimum_independent_blocks"] != 5:
        raise ValueError("PILOT minimum_independent_blocks must remain five.")
    randomization_seed = settings["random_seed"]
    if (
        isinstance(randomization_seed, bool)
        or not isinstance(randomization_seed, int)
        or randomization_seed < 0
    ):
        raise ValueError("study_settings.json.random_seed must be a non-negative integer.")
    draws = settings["monte_carlo_draws"]
    if isinstance(draws, bool) or not isinstance(draws, int) or draws < 1000:
        raise ValueError("study_settings.json.monte_carlo_draws must be an integer of at least 1000.")
    zero_tolerance = settings["zero_variance_tolerance"]
    if (
        isinstance(zero_tolerance, bool)
        or not isinstance(zero_tolerance, (int, float))
        or not math.isfinite(float(zero_tolerance))
        or float(zero_tolerance) < 0.0
    ):
        raise ValueError("study_settings.json.zero_variance_tolerance must be finite and non-negative.")
    comparison_tolerance = settings["first_order_comparison_tolerance_percent"]
    if comparison_tolerance is not None and (
        isinstance(comparison_tolerance, bool)
        or not isinstance(comparison_tolerance, (int, float))
        or not math.isfinite(float(comparison_tolerance))
        or float(comparison_tolerance) < 0.0
    ):
        raise ValueError("study_settings.json.first_order_comparison_tolerance_percent must be null or finite and non-negative.")

    block_rows = _read_csv(root / "block_register.csv", BLOCK_FIELDS)
    stp_rows = _read_csv(root / "stp_calibration_sources.csv", STP_FIELDS)
    acquisition_rows = _read_csv(root / "acquisition_log.csv", ACQUISITION_FIELDS)
    mtf_rows = _read_csv(root / "mtf_profiles.csv", MTF_PROFILE_FIELDS)
    nps_level_rows = _read_csv(root / "nps_levels.csv", NPS_LEVEL_FIELDS)
    nps_profile_rows = _read_csv(root / "nps_profiles.csv", NPS_PROFILE_FIELDS)

    block_ids = [_required(row, "block_reference", "block_register") for row in block_rows]
    if len(block_ids) < 5 or len(set(block_ids)) != len(block_ids):
        raise ValueError("block_register.csv requires at least five unique block references.")

    try:
        randomization_plan = json.loads(
            (root / "randomization_plan.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("randomization_plan.json must be readable valid JSON.") from exc
    expected_plan_fields = {
        "kit_version", "study_id", "stage", "randomization_seed",
        "randomization_method", "blocks", "limitations",
    }
    if not isinstance(randomization_plan, dict) or set(randomization_plan) != expected_plan_fields:
        raise ValueError("randomization_plan.json has missing or unknown fields.")
    plan_seed = randomization_plan["randomization_seed"]
    if (
        isinstance(plan_seed, bool)
        or not isinstance(plan_seed, int)
        or plan_seed < 0
        or randomization_plan["kit_version"] != PILOT_KIT_VERSION
        or randomization_plan["study_id"] != study_id
        or randomization_plan["stage"] != "PILOT"
        or plan_seed != randomization_seed
    ):
        raise ValueError("randomization_plan.json does not match the study settings.")
    if (
        not isinstance(randomization_plan["randomization_method"], str)
        or randomization_plan["randomization_method"]
        != "Python random.Random; each block is shuffled independently using the seed combined with the pseudonymous block reference."
    ):
        raise ValueError("randomization_plan.json randomization_method is unsupported.")
    if not isinstance(randomization_plan["limitations"], list) or not all(
        isinstance(item, str) for item in randomization_plan["limitations"]
    ):
        raise ValueError("randomization_plan.json limitations must be an array of strings.")
    planned_blocks = randomization_plan["blocks"]
    if (
        not isinstance(planned_blocks, list)
        or len(planned_blocks) != len(block_ids)
        or any(
            not isinstance(item, dict)
            or set(item) != {"block_reference", "acquisition_order"}
            or not isinstance(item.get("block_reference"), str)
            or not item["block_reference"].strip()
            for item in planned_blocks
        )
    ):
        raise ValueError("randomization_plan.json must contain exactly one valid schedule per block.")
    planned_block_ids = [item["block_reference"] for item in planned_blocks]
    if len(set(planned_block_ids)) != len(planned_block_ids) or set(planned_block_ids) != set(block_ids):
        raise ValueError("randomization_plan.json block references must uniquely match the block register.")
    plan_by_block: dict[str, dict[int, dict[str, Any]]] = {}
    for plan_block in planned_blocks:
        block_id = plan_block["block_reference"]
        schedule = plan_block.get("acquisition_order")
        if not isinstance(schedule, list) or len(schedule) != 9:
            raise ValueError(f"randomization plan for {block_id} must contain nine acquisitions.")
        planned_schedule: dict[int, dict[str, Any]] = {}
        for task in schedule:
            if not isinstance(task, dict) or set(task) != {
                "sequence_index", "acquisition_type", "exposure_multiplier"
            }:
                raise ValueError(f"randomization plan task for {block_id} has invalid fields.")
            sequence_index = task["sequence_index"]
            acquisition_type = task["acquisition_type"]
            multiplier = task["exposure_multiplier"]
            if (
                isinstance(sequence_index, bool)
                or not isinstance(sequence_index, int)
                or not 1 <= sequence_index <= 9
                or sequence_index in planned_schedule
                or acquisition_type not in ACQUISITION_TYPES
            ):
                raise ValueError(f"randomization plan for {block_id} has invalid sequence/type.")
            if acquisition_type == "NPS_KAD":
                if (
                    isinstance(multiplier, bool)
                    or not isinstance(multiplier, (int, float))
                    or float(multiplier) not in NPS_MULTIPLIERS
                ):
                    raise ValueError(f"randomization plan for {block_id} has invalid NPS level.")
            elif multiplier is not None:
                raise ValueError(f"Randomized MTF tasks for {block_id} must not have an NPS exposure multiplier.")
            planned_schedule[sequence_index] = task
        if sorted(planned_schedule) != list(range(1, 10)):
            raise ValueError(f"Randomization plan for {block_id} must cover sequence indices 1–9.")
        kinds = [task["acquisition_type"] for task in planned_schedule.values()]
        if (
            kinds.count("MTF_HORIZONTAL") != 1
            or kinds.count("MTF_VERTICAL") != 1
            or kinds.count("NPS_KAD") != 7
            or {
                float(task["exposure_multiplier"])
                for task in planned_schedule.values()
                if task["acquisition_type"] == "NPS_KAD"
            } != set(NPS_MULTIPLIERS)
        ):
            raise ValueError(f"Randomization plan for {block_id} must contain two MTF tasks and all seven NPS levels.")
        expected_schedule = _randomized_acquisition_plan(
            block_id,
            randomization_seed,
        )
        expected_plan_order = [
            {
                "sequence_index": int(row["planned_sequence_index"]),
                "acquisition_type": row["planned_acquisition_type"],
                "exposure_multiplier": (
                    float(row["planned_exposure_multiplier"])
                    if row["planned_exposure_multiplier"] else None
                ),
            }
            for row in expected_schedule
        ]
        if schedule != expected_plan_order:
            raise ValueError(
                f"Randomization plan for {block_id} does not match its declared seed and algorithm."
            )
        plan_by_block[block_id] = planned_schedule

    by_block: dict[str, dict[str, Any]] = {}
    for row in block_rows:
        block_id = _required(row, "block_reference", "block_register")
        label = f"block {block_id}"
        boolean_value = _required(row, "flat_field_correction_applied", label).lower()
        if boolean_value not in ("true", "false"):
            raise ValueError(f"{label}.flat_field_correction_applied must be true or false.")
        by_block[block_id] = {
            "block_reference": block_id,
            "session_reference": _required(row, "session_reference", label),
            "acquired_at": _required(row, "acquired_at", label),
            "facility_reference": _required(row, "facility_reference", label),
            "scanner_profile_id": _required(row, "scanner_profile_id", label),
            "operator_reference": _required(row, "operator_reference", label),
            "phantom_reference": _required(row, "phantom_reference", label),
            "protocol_reference": _required(row, "protocol_reference", label),
            "fixed_setup_reference": _required(row, "fixed_setup_reference", label),
            "beam_quality_reference": _required(row, "beam_quality_reference", label),
            "spectrum_reference": _required(row, "spectrum_reference", label),
            "first_hvl_mm_al": _number(row, "first_hvl_mm_al", label, positive=True),
            "first_hvl_measurement_reference": _required(row, "first_hvl_measurement_reference", label),
            "detector_calibration_state_reference": _required(row, "detector_calibration_state_reference", label),
            "flat_field_correction_reference": _required(row, "flat_field_correction_reference", label),
            "flat_field_correction_applied": boolean_value == "true",
            "image_pipeline_id": _required(row, "image_pipeline_id", label),
            "dosimeter_calibration_reference": _required(row, "dosimeter_calibration_reference", label),
            "detector_plane_correction_reference": _required(row, "detector_plane_correction_reference", label),
            "detector_plane_measurement_position_reference": _required(row, "detector_plane_measurement_position_reference", label),
            "stp_calibration_reference": _required(row, "stp_calibration_reference", label),
            "stp_slope_pixel_value_per_ugy": _number(row, "stp_slope_pixel_value_per_ugy", label, positive=True),
            "stp_intercept_pixel_value": _number(row, "stp_intercept_pixel_value", label),
            "stp_response_r_squared": _number(row, "stp_response_r_squared", label),
            "snr_in_squared_per_mm2_per_ugy": _number(row, "snr_in_squared_per_mm2_per_ugy", label, positive=True),
            "snr_in_squared_calculation_reference": _required(row, "snr_in_squared_calculation_reference", label),
            "snr_in_squared_uncertainty_reference": _required(row, "snr_in_squared_uncertainty_reference", label),
            "environment_reference": _required(row, "environment_reference", label),
        }

    stp_by_block: dict[str, list[dict[str, str]]] = {block_id: [] for block_id in block_ids}
    for row in stp_rows:
        block_id = _required(row, "block_reference", "stp_calibration_sources")
        if block_id not in stp_by_block:
            raise ValueError(f"STP calibration source references unknown block {block_id}.")
        stp_by_block[block_id].append(row)
    for block_id, block in by_block.items():
        sources = sorted(
            stp_by_block[block_id],
            key=lambda item: _integer(item, "source_index", f"STP {block_id}"),
        )
        indices = [_integer(item, "source_index", block_id) for item in sources]
        if len(sources) < 3 or len(indices) != len(set(indices)):
            raise ValueError(f"{block_id} requires at least three uniquely indexed STP source rows.")
        block["stp_calibration_artifact_references"] = [
            _required(item, "artifact_reference", f"STP {block_id}") for item in sources
        ]
        block["stp_calibration_artifact_sha256"] = [
            _required(item, "artifact_sha256", f"STP {block_id}") for item in sources
        ]

    acquisitions_by_block: dict[str, list[dict[str, str]]] = {block_id: [] for block_id in block_ids}
    for row in acquisition_rows:
        block_id = _required(row, "block_reference", "acquisition_log")
        if block_id not in acquisitions_by_block:
            raise ValueError(f"Acquisition log references unknown block {block_id}.")
        acquisitions_by_block[block_id].append(row)

    acquisition_map: dict[str, dict[str, Any]] = {}
    for block_id, rows in acquisitions_by_block.items():
        label = f"acquisition log {block_id}"
        if len(rows) != 9:
            raise ValueError(f"{label} must contain exactly nine actual acquisitions.")
        map_by_index: dict[int, dict[str, str]] = {}
        for row in rows:
            index = _integer(row, "actual_sequence_index", label)
            if not 1 <= index <= 9 or index in map_by_index:
                raise ValueError(f"{label} actual_sequence_index must uniquely cover 1 through 9.")
            kind = _required(row, "actual_acquisition_type", label)
            if kind not in ACQUISITION_TYPES:
                raise ValueError(f"{label}.actual_acquisition_type is not supported.")
            _required(row, "acquisition_setting_reference", label)
            _required(row, "acquired_at", label)
            _required(row, "artifact_group_reference", label)
            map_by_index[index] = row
        if sorted(map_by_index) != list(range(1, 10)):
            raise ValueError(f"{label} actual acquisition sequence must cover 1 through 9.")
        kinds = [row["actual_acquisition_type"] for row in rows]
        if kinds.count("MTF_HORIZONTAL") != 1 or kinds.count("MTF_VERTICAL") != 1 or kinds.count("NPS_KAD") != 7:
            raise ValueError(f"{label} requires one acquisition per MTF direction and seven NPS/K_AD acquisitions.")
        planned_indices = [_integer(row, "planned_sequence_index", label) for row in rows]
        if sorted(planned_indices) != list(range(1, 10)):
            raise ValueError(f"{label} planned sequence must cover 1 through 9.")
        for row in rows:
            planned_index = _integer(row, "planned_sequence_index", label)
            approved_task = plan_by_block[block_id][planned_index]
            if row["planned_acquisition_type"] != approved_task["acquisition_type"]:
                raise ValueError(f"{label} planned acquisition type does not match the approved randomization plan.")
            expected_multiplier = approved_task["exposure_multiplier"]
            if expected_multiplier is None:
                if row["planned_exposure_multiplier"]:
                    raise ValueError(f"{label} planned MTF task must not declare an NPS exposure multiplier.")
            elif (
                not row["planned_exposure_multiplier"]
                or not math.isclose(
                    float(row["planned_exposure_multiplier"]),
                    float(expected_multiplier),
                    rel_tol=0.0,
                    abs_tol=1e-12,
                )
            ):
                raise ValueError(f"{label} planned NPS exposure does not match the approved randomization plan.")
        for row in rows:
            planned_kind = _required(row, "planned_acquisition_type", label)
            planned_multiplier = row["planned_exposure_multiplier"]
            actual_kind = row["actual_acquisition_type"]
            actual_multiplier = row["actual_exposure_multiplier"]
            planned_sequence = _integer(row, "planned_sequence_index", label)
            actual_sequence = _integer(row, "actual_sequence_index", label)
            differs = planned_kind != actual_kind or planned_sequence != actual_sequence
            if planned_multiplier or actual_multiplier:
                try:
                    differs = differs or not math.isclose(
                        float(planned_multiplier), float(actual_multiplier),
                        rel_tol=0.0, abs_tol=1e-12,
                    )
                except ValueError as exc:
                    raise ValueError(f"{label} planned/actual exposure multiplier is invalid.") from exc
            if differs and not row["deviation_note"]:
                raise ValueError(f"{label} has a planned/actual deviation without deviation_note.")
        acquisition_map[block_id] = {
            "by_index": map_by_index,
            "by_type": {
                kind: [row for row in rows if row["actual_acquisition_type"] == kind]
                for kind in ACQUISITION_TYPES
            },
        }

    mtf_by_block_axis: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in mtf_rows:
        block_id = _required(row, "block_reference", "mtf_profiles")
        axis = _required(row, "axis", "mtf_profiles").upper()
        if block_id not in by_block or axis not in ("HORIZONTAL", "VERTICAL"):
            raise ValueError("MTF profile references an unknown block or axis.")
        mtf_by_block_axis.setdefault((block_id, axis), []).append(row)

    for block_id, block in by_block.items():
        for axis in ("HORIZONTAL", "VERTICAL"):
            rows = mtf_by_block_axis.get((block_id, axis), [])
            if len(rows) < 2:
                raise ValueError(f"{block_id} {axis} MTF requires at least two frequency rows.")
            rows = sorted(
                rows,
                key=lambda item: _number(item, "frequency_cycles_per_mm", f"{block_id} {axis} MTF"),
            )
            acquisition = acquisition_map[block_id]["by_type"][f"MTF_{axis}"]
            if len(acquisition) != 1:
                raise ValueError(f"{block_id} must have one actual {axis} MTF acquisition.")
            log_row = acquisition[0]
            item = {
                "axis": axis,
                "acquisition_sequence_index": _integer(log_row, "actual_sequence_index", block_id),
                "frequency_cycles_per_mm": [
                    _number(row, "frequency_cycles_per_mm", f"{block_id} {axis} MTF")
                    for row in rows
                ],
                "mtf": [_number(row, "mtf", f"{block_id} {axis} MTF") for row in rows],
                "artifact_reference": _consistent(rows, "artifact_reference", f"{block_id} {axis} MTF"),
                "artifact_sha256": _consistent(rows, "artifact_sha256", f"{block_id} {axis} MTF"),
                "exposure_setting_reference": _consistent(rows, "exposure_setting_reference", f"{block_id} {axis} MTF"),
                "stp_calibration_reference": _consistent(rows, "stp_calibration_reference", f"{block_id} {axis} MTF"),
                "detector_calibration_state_reference": _consistent(rows, "detector_calibration_state_reference", f"{block_id} {axis} MTF"),
                "flat_field_correction_reference": _consistent(rows, "flat_field_correction_reference", f"{block_id} {axis} MTF"),
                "image_pipeline_id": _consistent(rows, "image_pipeline_id", f"{block_id} {axis} MTF"),
            }
            if item["artifact_reference"] != log_row["artifact_group_reference"]:
                raise ValueError(f"{block_id} {axis} MTF artifact reference does not match acquisition_log.csv.")
            if item["exposure_setting_reference"] != log_row["acquisition_setting_reference"]:
                raise ValueError(f"{block_id} {axis} MTF setting does not match acquisition_log.csv.")
            block["horizontal_mtf" if axis == "HORIZONTAL" else "vertical_mtf"] = item

    level_by_block: dict[str, list[dict[str, str]]] = {block_id: [] for block_id in block_ids}
    for row in nps_level_rows:
        block_id = _required(row, "block_reference", "nps_levels")
        if block_id not in level_by_block:
            raise ValueError(f"NPS level references unknown block {block_id}.")
        level_by_block[block_id].append(row)

    nps_profile_groups: dict[tuple[str, float, str], list[dict[str, str]]] = {}
    for row in nps_profile_rows:
        block_id = _required(row, "block_reference", "nps_profiles")
        if block_id not in by_block:
            raise ValueError(f"NPS profile references unknown block {block_id}.")
        axis = _required(row, "axis", "nps_profiles").upper()
        if axis not in ("HORIZONTAL", "VERTICAL"):
            raise ValueError("NPS profile axis must be HORIZONTAL or VERTICAL.")
        multiplier = _number(row, "exposure_multiplier", "nps_profiles", positive=True)
        nps_profile_groups.setdefault((block_id, multiplier, axis), []).append(row)

    for block_id, block in by_block.items():
        rows = level_by_block[block_id]
        if len(rows) != 7:
            raise ValueError(f"{block_id} requires exactly seven nps_levels.csv rows.")
        parsed_levels = []
        seen_multipliers: set[float] = set()
        for row in rows:
            label = f"NPS level {block_id}"
            multiplier = _number(row, "exposure_multiplier", label, positive=True)
            if multiplier not in NPS_MULTIPLIERS or multiplier in seen_multipliers:
                raise ValueError(f"{label} must contain each prescribed exposure multiplier exactly once.")
            seen_multipliers.add(multiplier)
            acquisition = acquisition_map[block_id]["by_type"]["NPS_KAD"]
            matching = [
                item for item in acquisition
                if item["actual_exposure_multiplier"]
                and math.isclose(float(item["actual_exposure_multiplier"]), multiplier, rel_tol=0.0, abs_tol=1e-12)
            ]
            if len(matching) != 1:
                raise ValueError(f"{label} must match exactly one actual NPS_KAD acquisition log row.")
            log_row = matching[0]
            sequence_index = _integer(log_row, "actual_sequence_index", block_id)
            acquisition_setting = _required(row, "nps_acquisition_setting_reference", label)
            if acquisition_setting != log_row["acquisition_setting_reference"]:
                raise ValueError(f"{label} NPS acquisition setting does not match acquisition_log.csv.")
            level_artifacts = _pipe_list(row, "nps_artifact_references", label)
            level_hashes = _pipe_list(row, "nps_artifact_sha256", label)
            if len(level_artifacts) < 2 or len(level_hashes) < 2:
                raise ValueError(f"{label} requires at least two NPS source references and hashes.")
            if log_row["artifact_group_reference"] != "|".join(level_artifacts):
                raise ValueError(f"{label} NPS artifact group does not match acquisition_log.csv.")
            level = {
                "exposure_multiplier": multiplier,
                "acquisition_sequence_index": sequence_index,
                "frequency_horizontal_cycles_per_mm": [],
                "nps_out_horizontal": [],
                "frequency_vertical_cycles_per_mm": [],
                "nps_out_vertical": [],
                "kad_ugy": _number(row, "kad_ugy", label, positive=True),
                "kad_measurement_reference": _required(row, "kad_measurement_reference", label),
                "kad_exposure_level_reference": _required(row, "kad_exposure_level_reference", label),
                "kad_acquisition_setting_reference": _required(row, "kad_acquisition_setting_reference", label),
                "nps_exposure_level_reference": _required(row, "nps_exposure_level_reference", label),
                "nps_acquisition_setting_reference": acquisition_setting,
                "nps_artifact_references": list(level_artifacts),
                "nps_artifact_sha256": list(level_hashes),
                "stp_calibration_reference": _required(row, "stp_calibration_reference", label),
                "detector_calibration_state_reference": _required(row, "detector_calibration_state_reference", label),
                "flat_field_correction_reference": _required(row, "flat_field_correction_reference", label),
                "image_pipeline_id": _required(row, "image_pipeline_id", label),
            }
            for axis in ("HORIZONTAL", "VERTICAL"):
                profile_rows = nps_profile_groups.get((block_id, multiplier, axis), [])
                if len(profile_rows) < 2:
                    raise ValueError(f"{label} requires at least two {axis} NPS frequency rows.")
                profile_rows = sorted(
                    profile_rows,
                    key=lambda item: _number(item, "frequency_cycles_per_mm", label),
                )
                level[f"frequency_{axis.lower()}_cycles_per_mm"] = [
                    _number(item, "frequency_cycles_per_mm", label)
                    for item in profile_rows
                ]
                level[f"nps_out_{axis.lower()}"] = [
                    _number(item, "nps_out", label, positive=True)
                    for item in profile_rows
                ]
            parsed_levels.append(level)
        if seen_multipliers != set(NPS_MULTIPLIERS):
            raise ValueError(f"{block_id} nps_levels.csv does not cover the exact seven exposure multipliers.")
        block["nps_levels"] = sorted(parsed_levels, key=lambda item: item["exposure_multiplier"])

    manifest = {
        "schema_version": 1,
        "config": {
            "study_id": study_id,
            "reference_first_hvl_mm_al": float(reference_hvl),
            "first_hvl_relative_tolerance_percent": float(hvl_tolerance),
            "minimum_independent_blocks": int(settings["minimum_independent_blocks"]),
            "monte_carlo_draws": int(settings["monte_carlo_draws"]),
            "random_seed": int(settings["random_seed"]),
            "zero_variance_tolerance": float(settings["zero_variance_tolerance"]),
            "first_order_comparison_tolerance_percent": settings["first_order_comparison_tolerance_percent"],
        },
        "blocks": list(by_block.values()),
    }
    target = Path(output_manifest)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    target.write_text(raw, encoding="utf-8")

    from oncoprecision.phantom.iec_empirical_uncertainty_io import load_iec_dqe_repeat_manifest

    try:
        loaded = load_iec_dqe_repeat_manifest(target)
    except (OSError, ValueError, TypeError):
        target.unlink(missing_ok=True)
        raise
    capture_hashes = {}
    for filename in CAPTURE_SOURCE_FILES:
        try:
            capture_hashes[filename] = hashlib.sha256(
                (root / filename).read_bytes()
            ).hexdigest()
        except OSError as exc:
            target.unlink(missing_ok=True)
            raise ValueError(f"Unable to hash capture source file {filename}.") from exc
    provenance = {
        "method_id": "ONCOPRECISION-IEC-DQE-PILOT-CAPTURE-PROVENANCE",
        "method_version": PILOT_KIT_VERSION,
        "study_id": loaded.config.study_id,
        "stage": "PILOT",
        "randomization_seed": settings["random_seed"],
        "manifest_sha256": loaded.input_manifest_sha256,
        "capture_input_sha256": capture_hashes,
    }
    provenance_raw = json.dumps(
        provenance, indent=2, ensure_ascii=False, allow_nan=False
    ) + "\n"
    provenance_path = Path(str(target) + ".capture-provenance.json")
    try:
        provenance_path.write_text(provenance_raw, encoding="utf-8")
    except OSError as exc:
        target.unlink(missing_ok=True)
        raise ValueError("Unable to write the pilot capture provenance sidecar.") from exc

    return {
        "study_id": loaded.config.study_id,
        "assembled_block_count": len(loaded.blocks),
        "manifest_path": str(target),
        "manifest_sha256": loaded.input_manifest_sha256,
        "capture_provenance_file": provenance_path.name,
        "capture_provenance_sha256": hashlib.sha256(
            provenance_raw.encode("utf-8")
        ).hexdigest(),
        "schema_version": loaded.schema_version,
        "use": "research_only",
    }

def verify_iec_dqe_pilot_capture_provenance(
    manifest_path: str | Path,
    kit_dir: str | Path,
) -> dict[str, Any]:
    """Verify the assembled manifest and every original capture-sheet hash."""
    manifest_file = Path(manifest_path)
    capture_root = Path(kit_dir)
    sidecar_path = Path(str(manifest_file) + ".capture-provenance.json")
    try:
        manifest_raw = manifest_file.read_bytes()
        sidecar_raw = sidecar_path.read_bytes()
    except OSError as exc:
        raise ValueError("Pilot manifest or capture-provenance sidecar is missing.") from exc

    manifest_sha256 = hashlib.sha256(manifest_raw).hexdigest()
    try:
        manifest_payload = json.loads(manifest_raw.decode("utf-8"))
        sidecar = json.loads(sidecar_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Pilot manifest and capture-provenance sidecar must be valid UTF-8 JSON.") from exc

    if not isinstance(manifest_payload, dict) or not isinstance(manifest_payload.get("config"), dict):
        raise ValueError("Pilot manifest root/config is invalid.")
    expected_sidecar_fields = {
        "method_id", "method_version", "study_id", "stage",
        "randomization_seed", "manifest_sha256", "capture_input_sha256",
    }
    if not isinstance(sidecar, dict) or set(sidecar) != expected_sidecar_fields:
        raise ValueError("Capture-provenance sidecar has missing or unknown fields.")
    if (
        sidecar["method_id"] != "ONCOPRECISION-IEC-DQE-PILOT-CAPTURE-PROVENANCE"
        or sidecar["method_version"] != PILOT_KIT_VERSION
        or sidecar["stage"] != "PILOT"
    ):
        raise ValueError("Capture-provenance sidecar method/version/stage is unsupported.")
    study_id = manifest_payload["config"].get("study_id")
    if study_id != sidecar["study_id"]:
        raise ValueError("Capture-provenance study_id does not match the manifest.")
    if sidecar["manifest_sha256"] != manifest_sha256:
        raise ValueError("Capture-provenance manifest SHA-256 does not match the exact manifest bytes.")

    declared_hashes = sidecar["capture_input_sha256"]
    if not isinstance(declared_hashes, dict) or set(declared_hashes) != set(CAPTURE_SOURCE_FILES):
        raise ValueError("Capture-provenance sidecar must hash every required kit source file.")
    for filename in CAPTURE_SOURCE_FILES:
        expected_digest = declared_hashes[filename]
        if (
            not isinstance(expected_digest, str)
            or len(expected_digest) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in expected_digest)
        ):
            raise ValueError(f"Capture-provenance SHA-256 for {filename} is invalid.")
        try:
            actual_digest = hashlib.sha256((capture_root / filename).read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError(f"Capture source file is missing: {filename}.") from exc
        if actual_digest != expected_digest.lower():
            raise ValueError(f"Capture source file changed after manifest assembly: {filename}.")

    try:
        settings = json.loads((capture_root / "study_settings.json").read_text(encoding="utf-8"))
        plan = json.loads((capture_root / "randomization_plan.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Capture study settings or randomization plan is invalid.") from exc
    if (
        settings.get("study_id") != study_id
        or plan.get("study_id") != study_id
        or settings.get("random_seed") != sidecar["randomization_seed"]
        or plan.get("randomization_seed") != sidecar["randomization_seed"]
    ):
        raise ValueError("Capture settings/randomization study ID or seed does not match the provenance sidecar.")

    return {
        "study_id": study_id,
        "manifest_sha256": manifest_sha256,
        "capture_provenance_sha256": hashlib.sha256(sidecar_raw).hexdigest(),
        "verified_capture_file_count": len(CAPTURE_SOURCE_FILES),
        "randomization_seed": sidecar["randomization_seed"],
        "verification_state": "VERIFIED",
        "authentication_note": (
            "Hash consistency is verified against the sidecar; the sidecar is not a digital signature "
            "and does not authenticate who created or approved the files."
        ),
    }

