"""Strict versioned JSON loader for a one-point IEC DQE GUM budget."""
from dataclasses import dataclass, fields
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from oncoprecision.phantom.iec_gum_uncertainty import (
    IECDQEGUMBudgetConfig,
    IECDQETypeBDistribution,
    IECDQETypeBSource,
)


IEC_DQE_GUM_MANIFEST_SCHEMA_VERSION = 1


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


def load_iec_dqe_gum_budget_manifest(
    path: str | Path,
) -> LoadedIECDQEGUMBudgetManifest:
    """Load strict UTF-8 JSON and hash its exact original bytes."""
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
    covariance = data.get("type_a_relative_covariance")
    if not isinstance(covariance, list):
        raise ValueError("config.type_a_relative_covariance must be a 4x4 array.")
    data["type_a_relative_covariance"] = tuple(
        tuple(row) if isinstance(row, list) else row for row in covariance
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
    return LoadedIECDQEGUMBudgetManifest(
        schema_version=version,
        input_manifest_sha256=hashlib.sha256(raw).hexdigest(),
        config=IECDQEGUMBudgetConfig(**data),
    )
