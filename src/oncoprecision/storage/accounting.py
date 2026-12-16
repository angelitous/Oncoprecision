"""Disk-usage accounting for separated OncoPrecision storage classes."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterable, Mapping


_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class StorageAccountingError(ValueError):
    """A storage report could not be produced without ambiguity or unsafe traversal."""


@dataclass(frozen=True)
class StoragePathUsage:
    category: str
    exists: bool
    file_count: int
    byte_size: int


def _measure_one(path: Path) -> tuple[int, int]:
    if path.is_symlink():
        raise StorageAccountingError("STORAGE_PATH_SYMLINK_REJECTED")
    if not path.exists():
        return (0, 0)
    if path.is_file():
        return (1, path.stat().st_size)
    if not path.is_dir():
        raise StorageAccountingError("STORAGE_PATH_NOT_REGULAR_FILE_OR_DIRECTORY")
    count = 0
    size = 0
    for child in path.rglob("*"):
        if child.is_symlink():
            raise StorageAccountingError("STORAGE_TREE_SYMLINK_REJECTED")
        if child.is_file():
            count += 1
            size += child.stat().st_size
        elif not child.is_dir():
            raise StorageAccountingError("STORAGE_TREE_SPECIAL_FILE_REJECTED")
    return count, size


def measure_storage_paths(
    paths: Mapping[str, str | Path | Iterable[str | Path]],
) -> tuple[StoragePathUsage, ...]:
    """Measure named roots; reject overlapping roots to avoid double-counting."""
    normalized: list[tuple[str, Path]] = []
    for category, raw_paths in paths.items():
        if not isinstance(category, str) or not _CATEGORY.fullmatch(category):
            raise StorageAccountingError("STORAGE_CATEGORY_NAME_INVALID")
        if isinstance(raw_paths, (str, Path)):
            candidates = [raw_paths]
        else:
            candidates = list(raw_paths)
        for raw in candidates:
            candidate = Path(raw).expanduser()
            if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
                raise StorageAccountingError("STORAGE_PATH_SYMLINK_REJECTED")
            resolved = candidate.resolve(strict=False)
            normalized.append((category, resolved))

    for index, (category, path) in enumerate(normalized):
        for other_category, other in normalized[index + 1:]:
            if path == other or path in other.parents or other in path.parents:
                raise StorageAccountingError(
                    f"STORAGE_PATHS_OVERLAP:{category}:{other_category}"
                )

    totals: dict[str, list[int]] = {
        category: [0, 0, 0] for category in paths
    }
    for category, path in normalized:
        files, size = _measure_one(path)
        totals[category][0] = 1 if path.exists() else totals[category][0]
        totals[category][1] += files
        totals[category][2] += size

        # SQLite WAL/SHM sidecars are separate filesystem files but part of
        # the same logical database storage category.
        if path.is_file():
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(path) + suffix)
                if sidecar.is_symlink():
                    raise StorageAccountingError("STORAGE_SQLITE_SIDECAR_SYMLINK_REJECTED")
                if sidecar.is_file():
                    totals[category][1] += 1
                    totals[category][2] += sidecar.stat().st_size

    return tuple(
        StoragePathUsage(
            category=category,
            exists=bool(values[0]),
            file_count=values[1],
            byte_size=values[2],
        )
        for category, values in sorted(totals.items())
    )
