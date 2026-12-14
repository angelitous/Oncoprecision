"""Strict JSON manifest loading for empirical IEC DQE repeat-block studies."""
from dataclasses import dataclass, fields
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from oncoprecision.phantom.dqe import DQEFrequencyAxis
from oncoprecision.phantom.iec_empirical_uncertainty import (
    IECDQEExperimentalBlock,
    IECEmpiricalMTFInput,
    IECEmpiricalNPSLevelInput,
    IECEmpiricalUncertaintyConfig,
)


IEC_DQE_EMPIRICAL_MANIFEST_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class LoadedIECDQERepeatManifest:
    schema_version: int
    input_manifest_sha256: str
    config: IECEmpiricalUncertaintyConfig
    blocks: tuple[IECDQEExperimentalBlock, ...]


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("JSON manifest contains a duplicate object key.")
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


def _tuple_fields(data: dict[str, Any], names: tuple[str, ...], label: str) -> None:
    for name in names:
        if name not in data:
            continue
        value = data[name]
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{label}.{name} must be an array.")
        data[name] = tuple(value)


def _mtf_input(value: Any, label: str) -> IECEmpiricalMTFInput:
    data = _strict_values(IECEmpiricalMTFInput, value, label)
    if "axis" not in data or not isinstance(data["axis"], str):
        raise ValueError(f"{label}.axis must be HORIZONTAL or VERTICAL.")
    try:
        data["axis"] = DQEFrequencyAxis(data["axis"])
    except ValueError as exc:
        raise ValueError(f"{label}.axis must be HORIZONTAL or VERTICAL.") from exc
    _tuple_fields(
        data,
        ("frequency_cycles_per_mm", "mtf"),
        label,
    )
    return IECEmpiricalMTFInput(**data)


def _nps_level(value: Any, index: int) -> IECEmpiricalNPSLevelInput:
    label = f"blocks[].nps_levels[{index}]"
    data = _strict_values(IECEmpiricalNPSLevelInput, value, label)
    _tuple_fields(
        data,
        (
            "frequency_horizontal_cycles_per_mm",
            "nps_out_horizontal",
            "frequency_vertical_cycles_per_mm",
            "nps_out_vertical",
            "nps_artifact_references",
            "nps_artifact_sha256",
        ),
        label,
    )
    return IECEmpiricalNPSLevelInput(**data)


def _block(value: Any, index: int) -> IECDQEExperimentalBlock:
    label = f"blocks[{index}]"
    data = _strict_values(IECDQEExperimentalBlock, value, label)
    if "horizontal_mtf" not in data or "vertical_mtf" not in data:
        raise ValueError(f"{label} requires horizontal_mtf and vertical_mtf objects.")
    data["horizontal_mtf"] = _mtf_input(
        data["horizontal_mtf"],
        f"{label}.horizontal_mtf",
    )
    data["vertical_mtf"] = _mtf_input(
        data["vertical_mtf"],
        f"{label}.vertical_mtf",
    )
    levels = data.get("nps_levels")
    if not isinstance(levels, (list, tuple)):
        raise ValueError(f"{label}.nps_levels must be an array.")
    data["nps_levels"] = tuple(
        _nps_level(item, level_index)
        for level_index, item in enumerate(levels)
    )
    _tuple_fields(
        data,
        ("stp_calibration_artifact_references", "stp_calibration_artifact_sha256"),
        label,
    )
    return IECDQEExperimentalBlock(**data)


def load_iec_dqe_repeat_manifest(path: str | Path) -> LoadedIECDQERepeatManifest:
    """Load a schema-versioned JSON manifest without accepting unknown fields.

    The manifest must contain only pseudonymous study, session, acquisition,
    calibration and artifact references. This loader does not inspect DICOM
    files or prove that external references are de-identified.
    """
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError("Unable to read the IEC DQE repeat-study manifest.") from exc
    try:
        decoded = raw.decode("utf-8")
        payload = json.loads(
            decoded,
            object_pairs_hook=_unique_object_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("Non-standard numeric constants are not permitted.")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("IEC DQE repeat-study manifest must be valid UTF-8 JSON.") from exc

    root = _mapping(payload, "manifest")
    expected_root_fields = {"schema_version", "config", "blocks"}
    if set(root) != expected_root_fields:
        missing = sorted(expected_root_fields - set(root))
        unknown = sorted(set(root) - expected_root_fields)
        raise ValueError(
            f"Manifest root fields are invalid; missing={missing}, unknown={unknown}."
        )
    version = root["schema_version"]
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != IEC_DQE_EMPIRICAL_MANIFEST_SCHEMA_VERSION
    ):
        raise ValueError("Unsupported IEC DQE repeat-study manifest schema_version.")

    config_data = _strict_values(
        IECEmpiricalUncertaintyConfig,
        root["config"],
        "config",
    )
    config = IECEmpiricalUncertaintyConfig(**config_data)

    raw_blocks = root["blocks"]
    if not isinstance(raw_blocks, list):
        raise ValueError("manifest.blocks must be an array.")
    blocks = tuple(_block(item, index) for index, item in enumerate(raw_blocks))
    return LoadedIECDQERepeatManifest(
        schema_version=version,
        input_manifest_sha256=hashlib.sha256(raw).hexdigest(),
        config=config,
        blocks=blocks,
    )
