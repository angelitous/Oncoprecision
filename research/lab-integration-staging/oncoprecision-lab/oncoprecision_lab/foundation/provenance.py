from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Optional

from oncoprecision_lab.foundation.errors import ContractError


def is_unsafe_path(path: str) -> bool:
    """True for absolute paths and parent traversal. Canonical records only carry relative paths."""
    p = path.replace("\\", "/")
    return (PurePosixPath(p).is_absolute() or PureWindowsPath(path).is_absolute()
            or ".." in PurePosixPath(p).parts)


@dataclass(frozen=True, kw_only=True)
class Provenance:
    parser: str
    origin_file: Optional[str] = None      # relative to the source release root
    origin_locator: Optional[str] = None   # e.g. "line 12" or an XML path
    transformations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.parser:
            raise ContractError("provenance.parser is required")
        if self.origin_file is not None and is_unsafe_path(self.origin_file):
            raise ContractError("provenance.origin_file must be a safe relative path (privacy)")
