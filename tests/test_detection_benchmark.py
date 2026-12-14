from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from oncoprecision.datasets.spatial import canonical_sha256
from oncoprecision.training.detection_benchmark import (
    DetectionBenchmarkError,
    _validate_candidate_manifest,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_candidate_manifest_requires_hash_bound_checkpoint_and_no_test_access(tmp_path):
    checkpoint = tmp_path / "best_detector.pt"
    checkpoint.write_bytes(b"synthetic checkpoint")
    payload = {
        "schema_version": "1.0",
        "status": "DETECTION_CANDIDATE_VALIDATION_ONLY",
        "checkpoint": {
            "path": checkpoint.name,
            "sha256": _sha(checkpoint),
            "byte_size": checkpoint.stat().st_size,
        },
        "sealed_test_accessed": False,
        "test_access_receipt_created": False,
    }
    payload["candidate_manifest_sha256"] = canonical_sha256(payload)
    manifest_path = tmp_path / "candidate_manifest.json"
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    result = _validate_candidate_manifest(manifest_path)
    assert result["checkpoint"]["sha256"] == _sha(checkpoint)


def test_candidate_manifest_rejects_checkpoint_tampering(tmp_path):
    checkpoint = tmp_path / "best_detector.pt"
    checkpoint.write_bytes(b"original")
    payload = {
        "schema_version": "1.0",
        "status": "DETECTION_CANDIDATE_VALIDATION_ONLY",
        "checkpoint": {
            "path": checkpoint.name,
            "sha256": _sha(checkpoint),
            "byte_size": checkpoint.stat().st_size,
        },
        "sealed_test_accessed": False,
        "test_access_receipt_created": False,
    }
    payload["candidate_manifest_sha256"] = canonical_sha256(payload)
    manifest_path = tmp_path / "candidate_manifest.json"
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    checkpoint.write_bytes(b"tampered")
    with pytest.raises(DetectionBenchmarkError, match="DETECTION_CANDIDATE_CHECKPOINT_HASH_MISMATCH"):
        _validate_candidate_manifest(manifest_path)


def test_candidate_manifest_rejects_test_access_flag_even_with_valid_canonical_hash(tmp_path):
    checkpoint = tmp_path / "best_detector.pt"
    checkpoint.write_bytes(b"synthetic")
    payload = {
        "schema_version": "1.0",
        "status": "DETECTION_CANDIDATE_VALIDATION_ONLY",
        "checkpoint": {
            "path": checkpoint.name,
            "sha256": _sha(checkpoint),
            "byte_size": checkpoint.stat().st_size,
        },
        "sealed_test_accessed": True,
        "test_access_receipt_created": False,
    }
    payload["candidate_manifest_sha256"] = canonical_sha256(payload)
    manifest_path = tmp_path / "candidate_manifest.json"
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DetectionBenchmarkError, match="DETECTION_CANDIDATE_MANIFEST_INVALID_OR_TEST_ACCESSED"):
        _validate_candidate_manifest(manifest_path)
