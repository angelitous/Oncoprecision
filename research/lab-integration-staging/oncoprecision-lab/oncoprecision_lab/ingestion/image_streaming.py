"""Bounded image storage. Durable artifacts (manifests, hashes, annotations, features, checkpoints)
live elsewhere; this cache only holds original images, is size-bounded, hash-verified and recoverable."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from oncoprecision_lab.foundation.errors import StorageError
from oncoprecision_lab.foundation.hashing import sha256_bytes, sha256_file, sha256_text


@dataclass(frozen=True)
class RecoveryReport:
    dropped_missing: int
    dropped_corrupt: int
    removed_orphans: int
    kept: int


class BoundedImageCache:
    INDEX = "cache_index.json"

    def __init__(self, root: Path, max_bytes: int, fetcher: Callable[[str], bytes]) -> None:
        if max_bytes <= 0:
            raise StorageError("max_bytes must be positive")
        self.root, self.max_bytes, self.fetcher = Path(root), max_bytes, fetcher
        self.root.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, dict] = {}
        self._tick = 0
        self._load()

    # -- persistence -------------------------------------------------------------------------------
    def _load(self) -> None:
        p = self.root / self.INDEX
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                self._index, self._tick = data["entries"], int(data["tick"])
            except (ValueError, KeyError):
                self._index, self._tick = {}, 0   # corrupt index: recover() will rebuild trust from disk

    def _save(self) -> None:
        tmp = self.root / (self.INDEX + ".tmp")
        tmp.write_text(json.dumps({"tick": self._tick, "entries": self._index}, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.root / self.INDEX)

    def _file(self, key: str) -> Path:
        return self.root / (sha256_text(key) + ".bin")

    # -- API ---------------------------------------------------------------------------------------
    def total_bytes(self) -> int:
        return sum(e["size"] for e in self._index.values())

    def get(self, key: str, expected_sha256: Optional[str] = None) -> Path:
        entry = self._index.get(key)
        path = self._file(key)
        if entry is not None and path.is_file() and path.stat().st_size == entry["size"] and (
                expected_sha256 is None or entry["sha256"] == expected_sha256):
            self._tick += 1
            entry["tick"] = self._tick
            self._save()
            return path
        data = self.fetcher(key)
        digest = sha256_bytes(data)
        if expected_sha256 is not None and digest != expected_sha256:
            raise StorageError(f"integrity failure fetching {key!r}: hash differs from the manifest")
        if len(data) > self.max_bytes:
            raise StorageError(f"object {key!r} ({len(data)} B) exceeds the cache bound ({self.max_bytes} B)")
        self._index.pop(key, None)
        while self.total_bytes() + len(data) > self.max_bytes and self._index:
            victim = min(self._index, key=lambda k: self._index[k]["tick"])
            self._evict(victim)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        self._tick += 1
        self._index[key] = {"size": len(data), "sha256": digest, "tick": self._tick}
        self._save()
        return path

    def _evict(self, key: str) -> None:
        self._file(key).unlink(missing_ok=True)
        self._index.pop(key, None)

    def recover(self) -> RecoveryReport:
        """Make the index and the disk agree after a crash. Never trusts a file it cannot re-hash."""
        missing = corrupt = orphans = 0
        for key in list(self._index):
            path, entry = self._file(key), self._index[key]
            if not path.is_file():
                self._index.pop(key)
                missing += 1
            elif path.stat().st_size != entry["size"] or sha256_file(path) != entry["sha256"]:
                self._evict(key)
                corrupt += 1
        known = {self._file(k).name for k in self._index}
        for f in self.root.iterdir():
            if f.name != self.INDEX and f.name not in known:
                f.unlink()
                orphans += 1
        self._save()
        return RecoveryReport(missing, corrupt, orphans, len(self._index))
