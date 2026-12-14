"""Strict versioned JSON loader for a one-point IEC DQE GUM budget."""
from dataclasses import dataclass, fields, replace
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from oncoprecision.phantom.iec_gum_uncertainty import (
    IECDQEGUMBudgetConfig,
    IECDQETypeBDistribution,
    IECDQETypeBSource,
)


IEC_DQE_GUM_MANIFEST_SCHEMA_VERSION = 1
_TYPE_A_COMPONENT_ORDER = ["MTF", "SNR_IN_SQUARED", "K_AD", "NPS_OUT"]


@dataclass(frozen=True)
class LoadedIECDQEGUMBudgetManifest:
    schema_version: int
    input_manifest_sha256: str
    config: IECDQEGUMBudgetConfig


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("GUM budget manifest contains a duplicate object key.")
        output[key] = value
    return output


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _strict_values(model: type, value: Any, label: str) -> dict[str, Any]:
    data = dict(_mapping(value, label))
    allowed = {item.name for item in fields(model)}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ValueError(
            f"{label} contains unknown field(s): {', '.join(unknown)}."
        )
    return data


def _load_type_a_inputs(
    path: str | Path,
    config: IECDQEGUMBudgetConfig,
) -> tuple[
    tuple[tuple[float, ...], ...],
    tuple[float, float, float, float],
]:
    """Bind covariance and nominal inputs to the exact empirical result/bin."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError("Unable to read the referenced Type A empirical result.") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if (
        not isinstance(config.type_a_result_sha256, str)
        or digest != config.type_a_result_sha256.lower()
    ):
        raise ValueError("Type A empirical result SHA-256 does not match the GUM manifest.")

    try:
        root = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("Non-standard numeric constants are not permitted.")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Type A empirical result must be valid UTF-8 JSON.") from exc

    root = _mapping(root, "Type A empirical result")
    analysis = _mapping(root.get("analysis", root), "Type A analysis")
    if analysis.get("state") != "ESTIMATED":
        raise ValueError("Type A empirical result must have state ESTIMATED.")
    if analysis.get("study_id") != config.study_id:
        raise ValueError("Type A empirical result study_id does not match the GUM manifest.")
    if analysis.get("component_order") != _TYPE_A_COMPONENT_ORDER:
        raise ValueError("Type A component order does not match the GUM input contract.")
    if analysis.get("independent_block_count") != config.type_a_independent_block_count:
        raise ValueError("Type A independent block count does not match the GUM manifest.")

    curves = analysis.get("curves")
    if not isinstance(curves, list):
        raise ValueError("Type A analysis must contain a curves array.")
    matching_curves = [
        curve for curve in curves
        if isinstance(curve, dict)
        and curve.get("axis") == config.axis
        and isinstance(curve.get("exposure_multiplier"), (int, float))
        and not isinstance(curve.get("exposure_multiplier"), bool)
        and math.isclose(
            float(curve["exposure_multiplier"]),
            float(config.exposure_multiplier),
            rel_tol=0.0,
            abs_tol=1e-12,
        )
    ]
    if len(matching_curves) != 1:
        raise ValueError("Type A analysis must contain exactly one matching axis/exposure curve.")

    bins = matching_curves[0].get("bins")
    if not isinstance(bins, list):
        raise ValueError("Selected Type A curve must contain a bins array.")
    matching_bins = [
        item for item in bins
        if isinstance(item, dict)
        and isinstance(item.get("frequency_cycles_per_mm"), (int, float))
        and not isinstance(item.get("frequency_cycles_per_mm"), bool)
        and math.isclose(
            float(item["frequency_cycles_per_mm"]),
            float(config.frequency_cycles_per_mm),
            rel_tol=0.0,
            abs_tol=1e-12,
        )
    ]
    if len(matching_bins) != 1:
        raise ValueError("Type A analysis must contain exactly one matching frequency bin.")
    selected_bin = matching_bins[0]

    raw_covariance = selected_bin.get("relative_covariance_matrix")
    try:
        raw_matrix = np.asarray(raw_covariance)
        if not np.isrealobj(raw_matrix) or not np.issubdtype(raw_matrix.dtype, np.number):
            raise ValueError("Selected Type A covariance entries must be JSON numbers.")
        matrix = np.asarray(raw_matrix, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Selected Type A covariance must be a finite 4x4 matrix.") from exc
    if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
        raise ValueError("Selected Type A covariance must be a finite 4x4 matrix.")
    if not np.allclose(matrix, matrix.T, rtol=0.0, atol=1e-10):
        raise ValueError("Selected Type A covariance must be symmetric.")
    matrix = 0.5 * (matrix + matrix.T)
    if float(np.linalg.eigvalsh(matrix).min()) < -1e-10:
        raise ValueError("Selected Type A covariance must be positive semidefinite.")

    # Cross-check the optional manifest copy so manual transcription cannot change the input.
    declared_covariance = np.asarray(config.type_a_relative_covariance, dtype=np.float64)
    if declared_covariance.size and (
        declared_covariance.shape != (4, 4)
        or not np.allclose(declared_covariance, matrix, rtol=1e-10, atol=1e-12)
    ):
        raise ValueError(
            "Type A covariance in the GUM manifest does not match the SHA-256-linked empirical bin."
        )

    raw_means = selected_bin.get("component_mean_values")
    try:
        mean_array = np.asarray(raw_means)
        if (
            mean_array.shape != (4,)
            or not np.isrealobj(mean_array)
            or not np.issubdtype(mean_array.dtype, np.number)
        ):
            raise ValueError("Selected Type A component means must be four JSON numbers.")
        mean_array = np.asarray(mean_array, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Selected Type A component means must be four positive finite values.") from exc
    if not np.isfinite(mean_array).all() or np.any(mean_array <= 0.0):
        raise ValueError("Selected Type A component means must be four positive finite values.")

    config_mean_values = (
        config.mtf,
        config.snr_in_squared,
        config.kad_ugy,
        config.nps_out,
    )
    for index, declared in enumerate(config_mean_values):
        if declared is None:
            continue
        if (
            isinstance(declared, bool)
            or not isinstance(declared, (int, float, np.number))
            or not math.isfinite(float(declared))
            or not math.isclose(
                float(declared),
                float(mean_array[index]),
                rel_tol=1e-10,
                abs_tol=1e-12,
            )
        ):
            raise ValueError(
                "Nominal DQE component values in the GUM manifest do not match "
                "the SHA-256-linked empirical bin."
            )

    return (
        tuple(tuple(float(value) for value in row) for row in matrix),
        tuple(float(value) for value in mean_array),
    )


def _verify_design_plan(
    path: str | Path,
    config: IECDQEGUMBudgetConfig,
) -> None:
    """Verify the exact Fisher-z plan and the declared confirmatory block count."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError("Unable to read the prespecified IEC DQE repeat-study design plan.") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if (
        not isinstance(config.design_plan_sha256, str)
        or digest != config.design_plan_sha256.lower()
    ):
        raise ValueError("Repeat-study design-plan SHA-256 does not match the GUM manifest.")
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("Non-standard numeric constants are not permitted.")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Repeat-study design plan must be valid UTF-8 JSON.") from exc
    plan = _mapping(payload, "repeat-study design plan")
    if plan.get("study_id") != config.study_id:
        raise ValueError("Repeat-study design plan study_id does not match the GUM manifest.")
    if plan.get("estimable") is not True:
        raise ValueError("Repeat-study design plan must be estimable.")
    planned = plan.get("planned_independent_blocks")
    if (
        isinstance(planned, bool)
        or not isinstance(planned, int)
        or planned != config.planned_independent_block_count
    ):
        raise ValueError(
            "planned_independent_block_count does not match the SHA-256-linked design plan."
        )


def load_iec_dqe_gum_budget_manifest(
    path: str | Path,
    type_a_result_path: str | Path | None = None,
    design_plan_path: str | Path | None = None,
) -> LoadedIECDQEGUMBudgetManifest:
    """Load strict UTF-8 JSON and optionally verify Type A and design-plan evidence."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError("Unable to read the IEC DQE GUM budget manifest.") from exc
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("Non-standard numeric constants are not permitted.")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("IEC DQE GUM budget manifest must be valid UTF-8 JSON.") from exc

    root = _mapping(payload, "manifest")
    expected = {"schema_version", "config"}
    if set(root) != expected:
        raise ValueError("Manifest root must contain only schema_version and config.")
    version = root["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ValueError("Unsupported IEC DQE GUM budget schema_version.")

    data = _strict_values(IECDQEGUMBudgetConfig, root["config"], "config")
    for input_name in ("mtf", "snr_in_squared", "kad_ugy", "nps_out"):
        data.setdefault(input_name, None)
    covariance = data.get("type_a_relative_covariance")
    if covariance is None and type_a_result_path is not None:
        data["type_a_relative_covariance"] = ()
    elif isinstance(covariance, list):
        data["type_a_relative_covariance"] = tuple(
            tuple(row) if isinstance(row, list) else row for row in covariance
        )
    else:
        raise ValueError(
            "config.type_a_relative_covariance must be a 4x4 array unless a Type A result artifact is supplied."
        )
    raw_sources = data.get("type_b_sources")
    if not isinstance(raw_sources, list):
        raise ValueError("config.type_b_sources must be an array.")
    sources = []
    for index, item in enumerate(raw_sources):
        source_data = _strict_values(
            IECDQETypeBSource,
            item,
            f"config.type_b_sources[{index}]",
        )
        try:
            source_data["distribution"] = IECDQETypeBDistribution(
                source_data["distribution"]
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(
                f"config.type_b_sources[{index}].distribution is unsupported."
            ) from exc
        coefficients = source_data.get("relative_sensitivity_coefficients")
        if not isinstance(coefficients, list):
            raise ValueError(
                f"config.type_b_sources[{index}].relative_sensitivity_coefficients "
                "must be an array."
            )
        source_data["relative_sensitivity_coefficients"] = tuple(coefficients)
        sources.append(IECDQETypeBSource(**source_data))
    data["type_b_sources"] = tuple(sources)
    config = IECDQEGUMBudgetConfig(**data)
    if type_a_result_path is not None:
        covariance, component_means = _load_type_a_inputs(type_a_result_path, config)
        config = replace(
            config,
            type_a_relative_covariance=covariance,
            mtf=component_means[0],
            snr_in_squared=component_means[1],
            kad_ugy=component_means[2],
            nps_out=component_means[3],
        )
    if design_plan_path is not None:
        _verify_design_plan(design_plan_path, config)
    return LoadedIECDQEGUMBudgetManifest(
        schema_version=version,
        input_manifest_sha256=hashlib.sha256(raw).hexdigest(),
        config=config,
    )
