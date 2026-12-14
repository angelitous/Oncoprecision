"""Stable dataset-scoped HMAC pseudonymization for Module 01.

The subject-key format intentionally matches the existing Mammo-MX B0 runner:
HMAC-SHA256(secret, f"{dataset_id}:{source_subject_id}"). Study keys use a
separate namespace to avoid cross-entity collisions.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any


_PARTITIONS = {"TRAIN", "VALIDATION", "TEST", "EXTERNAL_TEST", "UNASSIGNED"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class IdentityPseudonymizer:
    def __init__(self, secret: str | bytes) -> None:
        key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        if len(key) < 32:
            raise ValueError("OP_SUBJECT_HMAC_KEY must contain at least 32 bytes.")
        self._key = key

    def _derive(self, dataset_id: str, entity_namespace: str, source_identifier: str) -> str:
        if not isinstance(dataset_id, str) or not dataset_id.strip():
            raise ValueError("dataset_id is required for pseudonymization.")
        if not isinstance(source_identifier, str) or not source_identifier.strip():
            raise ValueError("Source identifier is empty; no pseudonym can be derived.")
        if entity_namespace == "SUBJECT":
            # Keep exact compatibility with bcqe.b0_pipeline._subject_hmac.
            message = f"{dataset_id}:{source_identifier.strip()}".encode("utf-8")
        else:
            message = f"{dataset_id}:STUDY:{source_identifier.strip()}".encode("utf-8")
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def subject_key(self, dataset_id: str, source_subject_id: str) -> str:
        return self._derive(dataset_id, "SUBJECT", source_subject_id)

    def study_key(self, dataset_id: str, source_study_id: str) -> str:
        return self._derive(dataset_id, "STUDY", source_study_id)

    def patient_group_manifest(
        self,
        dataset_id: str,
        dataset_version: str,
        source_subjects: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not isinstance(source_subjects, list) or not source_subjects:
            raise ValueError("source_subjects must be a non-empty list.")
        seen: dict[str, str] = {}
        for item in source_subjects:
            if not isinstance(item, dict) or set(item) != {"source_subject_id", "partition"}:
                raise ValueError("Each source subject must contain source_subject_id and partition only.")
            source_id = item["source_subject_id"]
            partition = item["partition"]
            if not isinstance(source_id, str) or not source_id.strip():
                raise ValueError("source_subject_id must be a non-empty string.")
            if partition not in _PARTITIONS:
                raise ValueError(f"Unsupported patient partition: {partition}")
            key = self.subject_key(dataset_id, source_id)
            if key in seen and seen[key] != partition:
                raise ValueError("PATIENT_ASSIGNED_TO_MULTIPLE_PARTITIONS")
            seen[key] = partition
        return {
            "dataset_id": dataset_id,
            "dataset_version": dataset_version,
            "grouping_method": "HMAC-SHA256_V1",
            "groups": [
                {"subject_key": key, "partition": partition}
                for key, partition in sorted(seen.items())
            ],
        }

    def verify_subject_key(self, dataset_id: str, source_subject_id: str, subject_key: str) -> bool:
        if not isinstance(subject_key, str) or not _HEX64.fullmatch(subject_key):
            return False
        return hmac.compare_digest(self.subject_key(dataset_id, source_subject_id), subject_key)
