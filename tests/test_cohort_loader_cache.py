from __future__ import annotations

import hashlib

import numpy as np

from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.training.cohort_loader import (
    CohortDataLoaderError,
    MammoMXCohortFeatureDataLoader,
)


def _loader(cache, source, policy="RETAIN_UNTIL_PRESSURE"):
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    def extract(path, _item):
        assert path.is_file()
        intensity = np.arange(16, dtype=np.float64).reshape(4, 4)
        local_mean = intensity + 1
        local_std = intensity + 2
        valid = np.ones((4, 4), dtype=bool)
        return intensity, local_mean, local_std, valid

    return MammoMXCohortFeatureDataLoader(
        entries_by_patient={
            "patient-token-opaque": [{"image_sha256": digest}]
        },
        train_patient_ids=["patient-token-opaque"],
        source_paths={digest: source},
        dataset_id="synthetic-cohort",
        dataset_version="1.0.0",
        samples_per_patient=8,
        seed=7,
        cache=cache,
        cache_retention_policy=policy,
        feature_extractor=extract,
    )


def test_cohort_loader_reuses_cached_dicom_across_passes_by_default(tmp_path):
    source = tmp_path / "source.dcm"
    source.write_bytes(b"synthetic cohort DICOM-like payload")
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)

    first = list(_loader(cache, source))
    second = list(_loader(cache, source))

    assert len(first) == len(second) == 1
    stats = cache.stats()
    assert stats.cache_misses == 1
    assert stats.cache_hits == 1
    assert stats.used_bytes == source.stat().st_size
    assert stats.eviction_count == 0


def test_cohort_loader_supports_explicit_evict_after_use_policy(tmp_path):
    source = tmp_path / "source.dcm"
    source.write_bytes(b"synthetic cohort DICOM-like payload")
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)

    list(_loader(cache, source, policy="EVICT_AFTER_USE"))

    assert cache.stats().used_bytes == 0
    assert cache.stats().eviction_count == 1


def test_cohort_loader_rejects_unknown_cache_retention_policy(tmp_path):
    source = tmp_path / "source.dcm"
    source.write_bytes(b"synthetic cohort DICOM-like payload")
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)

    import pytest

    with pytest.raises(CohortDataLoaderError, match="CONFIGURATION_INVALID"):
        _loader(cache, source, policy="KEEP_EVERYTHING")
