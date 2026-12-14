from __future__ import annotations

import os
from pathlib import Path


class DataSecurityError(RuntimeError):
    """Raised when local dataset storage violates the repository boundary."""


def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def default_data_root() -> Path:
    override = os.environ.get("ONCOPRECISION_DATA_ROOT")
    if override:
        return Path(override).expanduser().resolve()

    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "OncoPrecision" / "datasets"

    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "oncoprecision" / "datasets"


def ensure_private_data_root(path: str | Path) -> Path:
    root = Path(path).expanduser().resolve()
    checkout = repository_root()
    try:
        root.relative_to(checkout)
    except ValueError:
        pass
    else:
        raise DataSecurityError(
            "Restricted research data must stay outside the Git repository. "
            "Set ONCOPRECISION_DATA_ROOT to a protected external directory."
        )

    root.mkdir(parents=True, exist_ok=True)
    return root
