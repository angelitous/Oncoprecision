from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from oncoprecision.storage.local import (
    LocalContentAddressedObjectStore,
    ObjectStoreError,
)
from oncoprecision.storage.ports import ObjectReference, ObjectStore


def test_local_object_store_put_get_and_verify(tmp_path):
    store = LocalContentAddressedObjectStore(tmp_path / "objects")
    payload = b"synthetic DICOM-like bytes; no patient information"
    reference = store.put_bytes(payload, "application/dicom")
    assert isinstance(store, ObjectStore)
    assert reference.sha256 == hashlib.sha256(payload).hexdigest()
    assert store.get_bytes(reference) == payload
    assert store.verify(reference)


def test_local_object_store_is_content_addressed_and_idempotent(tmp_path):
    store = LocalContentAddressedObjectStore(tmp_path / "objects")
    first = store.put_bytes(b"same bytes", "application/octet-stream")
    second = store.put_bytes(b"same bytes", "application/octet-stream")
    assert first == second
    assert list((tmp_path / "objects").glob("*/*"))[0].read_bytes() == b"same bytes"


def test_local_object_store_rejects_bad_media_type_and_reference(tmp_path):
    store = LocalContentAddressedObjectStore(tmp_path / "objects")
    with pytest.raises(ObjectStoreError, match="MEDIA_TYPE_INVALID"):
        store.put_bytes(b"x", "not-a-media-type")
    bad = ObjectReference("other-id", "0" * 64, 1, "application/octet-stream")
    with pytest.raises(ObjectStoreError, match="ID_HASH_MISMATCH"):
        store.get_bytes(bad)


def test_local_object_store_rejects_size_or_content_drift(tmp_path):
    store = LocalContentAddressedObjectStore(tmp_path / "objects")
    ref = store.put_bytes(b"intact", "application/octet-stream")
    path = tmp_path / "objects" / ref.sha256[:2] / ref.sha256
    path.write_bytes(b"changed")
    with pytest.raises(ObjectStoreError, match="SIZE_MISMATCH|HASH_MISMATCH"):
        store.get_bytes(ref)


def test_local_object_store_refuses_repository_paths():
    repository_root = Path(__file__).resolve().parents[1]
    with pytest.raises(ObjectStoreError, match="OUTSIDE_REPOSITORY"):
        LocalContentAddressedObjectStore(repository_root / "unsafe-test-objects")
