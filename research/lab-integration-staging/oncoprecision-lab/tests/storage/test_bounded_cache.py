"""Bounded storage: size bound, hash verification, LRU eviction and recovery after a crash."""
import hashlib
import json

import pytest

from oncoprecision_lab.foundation.errors import StorageError
from oncoprecision_lab.ingestion.image_streaming import BoundedImageCache


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Source:
    def __init__(self):
        self.data = {f"k{i}": bytes([i]) * 100 for i in range(10)}
        self.fetches = []

    def __call__(self, key):
        self.fetches.append(key)
        return self.data[key]


def test_cache_is_bounded_and_evicts_least_recently_used(tmp_path):
    src = Source()
    c = BoundedImageCache(tmp_path / "c", max_bytes=250, fetcher=src)
    c.get("k0"); c.get("k1")
    c.get("k0")                      # refresh k0
    c.get("k2")                      # evicts k1 (least recently used)
    assert c.total_bytes() <= 250
    c.get("k0")
    assert src.fetches.count("k0") == 1          # still cached
    c.get("k1")
    assert src.fetches.count("k1") == 2          # had been evicted, re-fetched


def test_fetch_is_verified_against_the_manifest_hash(tmp_path):
    src = Source()
    c = BoundedImageCache(tmp_path / "c", max_bytes=1000, fetcher=src)
    assert c.get("k3", expected_sha256=sha(src.data["k3"])).read_bytes() == src.data["k3"]
    with pytest.raises(StorageError, match="integrity"):
        c.get("k4", expected_sha256=sha(b"other"))
    assert "k4" not in c._index                  # a bad object is never cached


def test_object_larger_than_the_bound_is_refused(tmp_path):
    c = BoundedImageCache(tmp_path / "c", max_bytes=50, fetcher=Source())
    with pytest.raises(StorageError, match="exceeds"):
        c.get("k0")
    with pytest.raises(StorageError):
        BoundedImageCache(tmp_path / "d", max_bytes=0, fetcher=Source())


def test_recovery_after_crash(tmp_path):
    src = Source()
    root = tmp_path / "c"
    c = BoundedImageCache(root, max_bytes=1000, fetcher=src)
    for k in ("k0", "k1", "k2", "k3"):
        c.get(k)
    c._file("k0").unlink()                                   # file lost
    c._file("k1").write_bytes(b"\x00" * 100)                 # same size, corrupted content
    (root / "orphan.bin").write_bytes(b"x")                   # leftover from a crashed write
    (root / "partial.tmp").write_bytes(b"half")
    fresh = BoundedImageCache(root, max_bytes=1000, fetcher=src)      # restart
    rep = fresh.recover()
    assert (rep.dropped_missing, rep.dropped_corrupt, rep.removed_orphans, rep.kept) == (1, 1, 2, 2)
    fresh.get("k0"); fresh.get("k1")                           # recovered by re-fetching, never served corrupted
    assert fresh._file("k1").read_bytes() == src.data["k1"]


def test_corrupt_index_is_survivable(tmp_path):
    src = Source()
    root = tmp_path / "c"
    BoundedImageCache(root, max_bytes=1000, fetcher=src).get("k0")
    (root / BoundedImageCache.INDEX).write_text("{not json")
    c = BoundedImageCache(root, max_bytes=1000, fetcher=src)
    rep = c.recover()
    assert rep.kept == 0 and rep.removed_orphans == 1          # unindexed data is discarded, not trusted
    assert c.get("k0").read_bytes() == src.data["k0"]
