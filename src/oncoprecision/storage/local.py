"""Local content-addressed object storage reference implementation.

The adapter is for controlled development/test storage. It is not a production
object store, DICOM archive, identity vault or metadata database.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import tempfile

from oncoprecision.storage.ports import ObjectReference

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MEDIA_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*$")


class ObjectStoreError(ValueError):
    """A local object-store operation failed a path or integrity invariant."""


class LocalContentAddressedObjectStore:
    """Write-once object store addressed by SHA-256, with verify-on-read."""

    def __init__(self, root: str | Path) -> None:
        candidate = Path(root).expanduser()
        if candidate.is_symlink():
            raise ObjectStoreError("OBJECT_STORE_ROOT_SYMLINK_REJECTED")
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as exc:
            raise ObjectStoreError("OBJECT_STORE_ROOT_UNRESOLVED") from exc
        repository_root = Path(__file__).resolve().parents[3]
        try:
            resolved.relative_to(repository_root)
        except ValueError:
            pass
        else:
            raise ObjectStoreError("OBJECT_STORE_MUST_BE_OUTSIDE_REPOSITORY")
        self.root = resolved
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise ObjectStoreError("OBJECT_STORE_ROOT_SYMLINK_REJECTED")

    @staticmethod
    def _sha256(payload: bytes) -> str:
        return hashlib.sha256(payload).hexdigest()

    def _path(self, digest: str) -> Path:
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ObjectStoreError("OBJECT_REFERENCE_SHA256_INVALID")
        shard = self.root / digest[:2]
        if shard.is_symlink():
            raise ObjectStoreError("OBJECT_STORE_SHARD_SYMLINK_REJECTED")
        shard.mkdir(exist_ok=True)
        path = shard / digest
        if path.is_symlink():
            raise ObjectStoreError("OBJECT_STORE_OBJECT_SYMLINK_REJECTED")
        try:
            path.resolve(strict=False).relative_to(self.root)
        except ValueError as exc:
            raise ObjectStoreError("OBJECT_STORE_PATH_ESCAPES_ROOT") from exc
        return path

    def put_bytes(self, payload: bytes, media_type: str) -> ObjectReference:
        if not isinstance(payload, bytes):
            raise ObjectStoreError("OBJECT_PAYLOAD_MUST_BE_BYTES")
        if not isinstance(media_type, str) or not _MEDIA_TYPE.fullmatch(media_type):
            raise ObjectStoreError("OBJECT_MEDIA_TYPE_INVALID")
        digest = self._sha256(payload)
        path = self._path(digest)
        if path.exists():
            existing = path.read_bytes()
            if self._sha256(existing) != digest or existing != payload:
                raise ObjectStoreError("OBJECT_STORE_EXISTING_CONTENT_MISMATCH")
        else:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".object-", suffix=".tmp", dir=path.parent
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                if path.exists():
                    if path.is_symlink() or path.read_bytes() != payload:
                        raise ObjectStoreError("OBJECT_STORE_WRITE_RACE_CONTENT_MISMATCH")
                    temporary.unlink(missing_ok=True)
                else:
                    os.replace(temporary, path)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
        return ObjectReference(
            object_id=f"sha256:{digest}",
            sha256=digest,
            byte_size=len(payload),
            media_type=media_type,
        )

    def get_bytes(self, reference: ObjectReference) -> bytes:
        if not isinstance(reference, ObjectReference):
            raise ObjectStoreError("OBJECT_REFERENCE_TYPE_INVALID")
        path = self._path(reference.sha256)
        if reference.object_id != f"sha256:{reference.sha256}":
            raise ObjectStoreError("OBJECT_REFERENCE_ID_HASH_MISMATCH")
        if not path.is_file():
            raise ObjectStoreError("OBJECT_NOT_FOUND")
        payload = path.read_bytes()
        if len(payload) != reference.byte_size:
            raise ObjectStoreError("OBJECT_SIZE_MISMATCH")
        if self._sha256(payload) != reference.sha256:
            raise ObjectStoreError("OBJECT_HASH_MISMATCH")
        return payload

    def verify(self, reference: ObjectReference) -> bool:
        self.get_bytes(reference)
        return True
