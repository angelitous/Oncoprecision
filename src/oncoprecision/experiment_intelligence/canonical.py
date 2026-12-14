"""RFC 8785 JSON canonicalization and SHA-256 utilities."""

from __future__ import annotations

import hashlib
from typing import Any

import rfc8785


def canonicalize_json(value: Any) -> bytes:
    """Return RFC 8785 canonical UTF-8 bytes for a JSON-compatible value.

    The RFC implementation deliberately rejects values that cannot be represented
    as interoperable JSON/IEEE-754 numbers. Callers must not replace this with
    ordinary json.dumps(sort_keys=True), which is not RFC 8785.
    """
    try:
        return rfc8785.dumps(value)
    except (TypeError, ValueError, rfc8785.CanonicalizationError) as exc:
        raise ValueError(f"Value cannot be canonicalized as RFC 8785 JSON: {exc}") from exc


def sha256_bytes(payload: bytes) -> str:
    """Return the lowercase SHA-256 digest of an exact byte sequence."""
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    return hashlib.sha256(payload).hexdigest()


def digest_json(value: Any) -> dict[str, str]:
    """Return the algorithm-tagged digest of the canonical JSON representation."""
    return {"algorithm": "sha256", "value": sha256_bytes(canonicalize_json(value))}
