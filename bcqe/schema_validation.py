"""Strict validation for versioned OncoPrecision JSON contracts.

Schemas are loaded from the repository checkout and compiled once. Validation
never downloads remote schema references.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"
_REGISTERED_SCHEMAS = frozenset({
    "tissue-characterization-result.schema.json",
    "experiment-registry-ingest.v1.schema.json",
    "tc04-tissue-annotation.v1.schema.json",
    "tc04-density-model-manifest.v1.schema.json",
    "tc04-b0-aggregate-summary.v1.schema.json",
    "tc04-upstream-input.v1.schema.json",
    "tc04-module05-registry-receipt.v1.schema.json",
})


class ContractValidationError(ValueError):
    """Raised when a payload does not satisfy its versioned JSON contract."""


def registered_schemas() -> tuple[str, ...]:
    """Return the explicit allow-list of runtime schemas."""
    return tuple(sorted(_REGISTERED_SCHEMAS))


@lru_cache(maxsize=len(_REGISTERED_SCHEMAS))
def get_validator(schema_name: str) -> Draft202012Validator:
    """Load and compile one repository-local Draft 2020-12 schema."""
    if schema_name not in _REGISTERED_SCHEMAS:
        raise ValueError(f"Unregistered TC04 schema: {schema_name}")
    schema_path = _SCHEMA_DIR / schema_name
    if not schema_path.is_file():
        raise FileNotFoundError(f"TC04 schema is missing: {schema_path}")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in TC04 schema: {schema_name}") from exc
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate_contract(instance: Any, schema_name: str) -> Any:
    """Validate an instance and return it unchanged; raise with bounded detail."""
    validator = get_validator(schema_name)
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda error: (
            tuple(str(part) for part in error.absolute_path),
            error.message,
        ),
    )
    if errors:
        details = []
        for error in errors[:5]:
            location = ".".join(str(part) for part in error.absolute_path) or "$"
            details.append(f"{location}: {error.message}")
        remaining = len(errors) - len(details)
        suffix = f"; and {remaining} more error(s)" if remaining else ""
        raise ContractValidationError(
            f"{schema_name} validation failed: " + "; ".join(details) + suffix
        )
    return instance
