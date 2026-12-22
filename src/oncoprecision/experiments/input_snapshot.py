"""Content-addressed, path-minimized snapshots for verified experiment inputs.

Snapshots are local run artifacts. The canonical manifest contains only opaque input
IDs, content hashes, sizes and input classes; original relative paths remain in the
private workspace needed by the runner and are never serialized in the manifest.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Any, Iterable

from oncoprecision.experiments.registry import canonical_sha256


SNAPSHOT_SCHEMA_VERSION = "1.0"
DEFAULT_MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024 * 1024
MAX_SNAPSHOT_FILES = 100_000
_SCOPES = ("repository", "intake", "source")
_MANIFEST_FIELDS = {
    "schema_version", "experiment_id", "run_id", "captured_started_utc",
    "captured_finished_utc", "capture_policy", "file_count", "total_bytes",
    "entries", "snapshot_sha256",
}


class InputSnapshotError(ValueError):
    """Raised when inputs cannot be captured or a snapshot fails verification."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class InputSnapshot:
    """Verified local snapshot and its isolated workspace roots."""

    root: Path
    workspace_root: Path
    repository_root: Path
    intake_run_dir: Path
    source_dir: Path
    manifest_path: Path
    sha256: str
    file_count: int
    total_bytes: int


def _strict_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise InputSnapshotError("SNAPSHOT_MANIFEST_DUPLICATE_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _: (_ for _ in ()).throw(
                InputSnapshotError("SNAPSHOT_MANIFEST_NONFINITE_VALUE")
            ),
        )
    except InputSnapshotError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise InputSnapshotError("SNAPSHOT_MANIFEST_UNREADABLE") from exc
    if not isinstance(value, dict):
        raise InputSnapshotError("SNAPSHOT_MANIFEST_SCHEMA_INVALID")
    return value


def _stat_signature(value: os.stat_result) -> tuple[int, int, int, int, int]:
    # CPython on Windows preserves the historical creation-time meaning of
    # stat().st_ctime, while fstat() can expose the metadata-change time.
    # st_birthtime_ns is stable and agrees for both path and descriptor stats.
    stable_ctime_ns = (
        getattr(value, "st_birthtime_ns", value.st_ctime_ns)
        if os.name == "nt"
        else value.st_ctime_ns
    )
    return (
        int(value.st_dev),
        int(value.st_ino),
        int(value.st_size),
        int(value.st_mtime_ns),
        int(stable_ctime_ns),
    )


def _stable_hash(path: Path) -> tuple[str, int]:
    """Hash two consecutive reads and reject metadata/content drift during capture."""
    try:
        before = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or path.is_symlink():
            raise InputSnapshotError("SNAPSHOT_INPUT_NOT_REGULAR_FILE")
        first = hashlib.sha256()
        first_size = 0
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if _stat_signature(opened) != _stat_signature(before):
                raise InputSnapshotError("SNAPSHOT_INPUT_CHANGED_DURING_CAPTURE")
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                first.update(chunk)
                first_size += len(chunk)
            after_read = os.fstat(stream.fileno())
            stream.seek(0)
            second = hashlib.sha256()
            second_size = 0
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                second.update(chunk)
                second_size += len(chunk)
        after = path.stat(follow_symlinks=False)
    except InputSnapshotError:
        raise
    except OSError as exc:
        raise InputSnapshotError("SNAPSHOT_INPUT_UNREADABLE") from exc
    if (
        _stat_signature(before) != _stat_signature(after)
        or _stat_signature(opened) != _stat_signature(after_read)
        or first_size != second_size
        or first.hexdigest() != second.hexdigest()
        or first_size != int(after.st_size)
    ):
        raise InputSnapshotError("SNAPSHOT_INPUT_CHANGED_DURING_CAPTURE")
    return first.hexdigest(), first_size


def _walk_regular_files(root: Path) -> Iterable[tuple[Path, str]]:
    """Walk without following links; reject links and special files instead of skipping."""
    root = Path(root).expanduser()
    if root.is_symlink():
        raise InputSnapshotError("SNAPSHOT_INPUT_DIRECTORY_SYMLINK")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise InputSnapshotError("SNAPSHOT_INPUT_DIRECTORY_INVALID")
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        base = Path(current)
        for name in list(directories):
            candidate = base / name
            if candidate.is_symlink() or not candidate.is_dir():
                raise InputSnapshotError("SNAPSHOT_INPUT_SYMLINK_OR_SPECIAL_FILE")
        directories.sort()
        for name in sorted(filenames):
            candidate = base / name
            if candidate.is_symlink() or not candidate.is_file():
                raise InputSnapshotError("SNAPSHOT_INPUT_SYMLINK_OR_SPECIAL_FILE")
            try:
                relative = candidate.relative_to(root).as_posix()
            except ValueError as exc:
                raise InputSnapshotError("SNAPSHOT_INPUT_PATH_INVALID") from exc
            yield candidate, relative


def _input_id(scope: str, relative_path: str) -> str:
    return hashlib.sha256(f"{scope}\0{relative_path}".encode("utf-8")).hexdigest()


def _resolve_repository_file(path: str | Path, repository_root: Path) -> tuple[Path, str]:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            relative = candidate.relative_to(repository_root)
        except ValueError as exc:
            raise InputSnapshotError("SNAPSHOT_REPOSITORY_INPUT_OUTSIDE_ROOT") from exc
    else:
        relative = candidate
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise InputSnapshotError("SNAPSHOT_REPOSITORY_INPUT_PATH_INVALID")
    current = repository_root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise InputSnapshotError("SNAPSHOT_INPUT_SYMLINK_OR_SPECIAL_FILE")
    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(repository_root)
    except (OSError, ValueError) as exc:
        raise InputSnapshotError("SNAPSHOT_REPOSITORY_INPUT_PATH_INVALID") from exc
    if not resolved.is_file():
        raise InputSnapshotError("SNAPSHOT_INPUT_NOT_REGULAR_FILE")
    return resolved, relative.as_posix()


def _repository_inputs(
    manifest_path: str | Path,
    bundle_path: str | Path,
    repository_root: str | Path,
) -> list[tuple[Path, str]]:
    from oncoprecision.experiments.bundle import BUNDLE_FIELDS, resolve_bundle_component_path

    root = Path(repository_root).resolve(strict=True)
    manifest_file, manifest_relative = _resolve_repository_file(manifest_path, root)
    bundle_file, bundle_relative = _resolve_repository_file(bundle_path, root)
    paths: dict[str, Path] = {
        manifest_relative: manifest_file,
        bundle_relative: bundle_file,
    }
    for key in sorted(item for item in BUNDLE_FIELDS if item.endswith("_path")):
        resolved = resolve_bundle_component_path(bundle_file, root, key)
        checked, relative = _resolve_repository_file(resolved, root)
        paths[relative] = checked
    return [(paths[key], key) for key in sorted(paths)]


def _remove_snapshot_tree(root: Path) -> None:
    """Best-effort removal of an incomplete snapshot, including Windows read-only files."""
    root = Path(root)
    if root.is_symlink():
        try:
            root.unlink(missing_ok=True)
        except OSError:
            pass
        return
    if not root.exists():
        return

    def make_writable(candidate: Path) -> None:
        # On POSIX, unlinking a child requires write/execute permission on its
        # parent directory; changing only the child's mode is insufficient.
        # On Windows, clearing the read-only file attribute also requires
        # write permission on the file itself. Never chmod through a symlink.
        try:
            if not candidate.is_symlink():
                os.chmod(candidate, stat.S_IREAD | stat.S_IWRITE | stat.S_IXUSR)
        except OSError:
            pass

    def make_writable_and_retry(function: Any, path: str, _exc_info: Any) -> None:
        target = Path(path)
        # A failed unlink/rmdir can be caused by a read-only parent directory,
        # while a failed scandir can be caused by the target directory itself.
        # Make both safe path components writable, then retry the exact action.
        make_writable(target.parent)
        make_writable(target)
        try:
            function(path)
        except OSError:
            # Cleanup must not replace the original capture/verification error.
            pass

    try:
        shutil.rmtree(root, onerror=make_writable_and_retry)
    except OSError:
        # Preserve the originating snapshot error. The caller reports failure;
        # the read-only retry above handles the normal Windows cleanup case.
        pass


def _copy_stable_to_blob(source: Path, blob_directory: Path) -> tuple[str, int]:
    """Copy a stable source byte stream to a content-addressed blob without loading it in memory."""
    try:
        before = source.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or source.is_symlink():
            raise InputSnapshotError("SNAPSHOT_INPUT_NOT_REGULAR_FILE")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".snapshot-", suffix=".tmp", dir=blob_directory)
        temporary = Path(temporary_name)
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(descriptor, "wb") as output, source.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if _stat_signature(opened) != _stat_signature(before):
                raise InputSnapshotError("SNAPSHOT_INPUT_CHANGED_DURING_CAPTURE")
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            output.flush()
            os.fsync(output.fileno())
            after_read = os.fstat(stream.fileno())
            stream.seek(0)
            second = hashlib.sha256()
            second_size = 0
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                second.update(chunk)
                second_size += len(chunk)
        after = source.stat(follow_symlinks=False)
        content_hash = digest.hexdigest()
        if (
            _stat_signature(before) != _stat_signature(after)
            or _stat_signature(opened) != _stat_signature(after_read)
            or size != second_size
            or content_hash != second.hexdigest()
            or size != int(after.st_size)
        ):
            raise InputSnapshotError("SNAPSHOT_INPUT_CHANGED_DURING_CAPTURE")
        blob = blob_directory / content_hash
        if blob.exists():
            existing_hash, existing_size = _stable_hash(blob)
            if existing_hash != content_hash or existing_size != size:
                raise InputSnapshotError("SNAPSHOT_CONTENT_ADDRESS_COLLISION")
            temporary.unlink(missing_ok=True)
        else:
            os.replace(temporary, blob)
            try:
                blob.chmod(0o400)
            except OSError:
                pass
        return content_hash, size
    except InputSnapshotError:
        try:
            if "temporary" in locals():
                temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            if "temporary" in locals():
                temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise InputSnapshotError("SNAPSHOT_INPUT_COPY_FAILED") from exc


def _copy_workspace_file(blob: Path, destination: Path) -> None:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise InputSnapshotError("SNAPSHOT_WORKSPACE_PATH_COLLISION")
        shutil.copyfile(blob, destination)
        try:
            destination.chmod(0o400)
        except OSError:
            pass
    except InputSnapshotError:
        raise
    except OSError as exc:
        raise InputSnapshotError("SNAPSHOT_WORKSPACE_COPY_FAILED") from exc


def _write_manifest(path: Path, payload: dict[str, Any]) -> None:
    try:
        encoded = (
            json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        ).encode("utf-8")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=path.parent)
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            path.chmod(0o400)
        except OSError:
            pass
    except (OSError, TypeError, ValueError) as exc:
        raise InputSnapshotError("SNAPSHOT_MANIFEST_WRITE_FAILED") from exc


def capture_input_snapshot(
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
    repository_root: str | Path,
    snapshot_root: str | Path,
    experiment_id: str,
    run_id: str,
    max_total_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
) -> InputSnapshot:
    """Capture every referenced repository file plus all regular intake/source files."""
    if (
        not isinstance(max_total_bytes, int)
        or isinstance(max_total_bytes, bool)
        or max_total_bytes < 1
    ):
        raise InputSnapshotError("SNAPSHOT_MAX_BYTES_INVALID")
    for identifier in (experiment_id, run_id):
        if not isinstance(identifier, str) or not identifier or any(
            character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in identifier
        ):
            raise InputSnapshotError("SNAPSHOT_ID_INVALID")

    root = Path(snapshot_root).expanduser().absolute()
    if root.exists() or root.is_symlink():
        raise InputSnapshotError("SNAPSHOT_ROOT_ALREADY_EXISTS")
    try:
        root.parent.mkdir(parents=True, exist_ok=True)
        root.mkdir(mode=0o700)
        blobs = root / "blobs"
        workspace = root / "workspace"
        blobs.mkdir(mode=0o700)
        workspace.mkdir(mode=0o700)
        for scope in _SCOPES:
            (workspace / scope).mkdir(mode=0o700)

        started = datetime.now(timezone.utc).isoformat()
        source_root = Path(source_dir).resolve(strict=True)
        intake_root = Path(intake_run_dir).resolve(strict=True)
        repository = Path(repository_root).resolve(strict=True)
        file_sources: list[tuple[str, Path, str]] = []
        file_sources.extend(
            ("repository", path, relative)
            for path, relative in _repository_inputs(manifest_path, bundle_path, repository)
        )
        file_sources.extend(
            ("intake", path, relative)
            for path, relative in _walk_regular_files(intake_root)
        )
        file_sources.extend(
            ("source", path, relative)
            for path, relative in _walk_regular_files(source_root)
        )
        if not file_sources or len(file_sources) > MAX_SNAPSHOT_FILES:
            raise InputSnapshotError("SNAPSHOT_FILE_COUNT_OUT_OF_RANGE")

        entries: list[dict[str, Any]] = []
        total_bytes = 0
        seen_ids: set[str] = set()
        for scope, source, relative in file_sources:
            identifier = _input_id(scope, relative)
            if identifier in seen_ids:
                raise InputSnapshotError("SNAPSHOT_INPUT_ID_COLLISION")
            seen_ids.add(identifier)
            digest, size = _copy_stable_to_blob(source, blobs)
            total_bytes += size
            if total_bytes > max_total_bytes:
                raise InputSnapshotError("SNAPSHOT_MAX_BYTES_EXCEEDED")
            destination = workspace / scope / Path(relative)
            _copy_workspace_file(blobs / digest, destination)
            entries.append({
                "input_id": identifier,
                "scope": scope,
                "sha256": digest,
                "byte_size": size,
            })

        entries.sort(key=lambda item: (item["scope"], item["input_id"]))
        finished = datetime.now(timezone.utc).isoformat()
        body = {
            "schema_version": SNAPSHOT_SCHEMA_VERSION,
            "experiment_id": experiment_id,
            "run_id": run_id,
            "captured_started_utc": started,
            "captured_finished_utc": finished,
            "capture_policy": "regular-files-only-no-symlinks-content-addressed-v1",
            "file_count": len(entries),
            "total_bytes": total_bytes,
            "entries": entries,
        }
        snapshot_sha256 = canonical_sha256(body)
        payload = {**body, "snapshot_sha256": snapshot_sha256}
        _write_manifest(root / "manifest.json", payload)
        return verify_input_snapshot(root, expected_sha256=snapshot_sha256)
    except InputSnapshotError:
        _remove_snapshot_tree(root)
        raise
    except (OSError, ValueError, TypeError) as exc:
        _remove_snapshot_tree(root)
        raise InputSnapshotError("SNAPSHOT_CAPTURE_FAILED") from exc


def verify_input_snapshot(
    snapshot_root: str | Path,
    *,
    expected_sha256: str | None = None,
) -> InputSnapshot:
    """Re-hash the manifest, content-addressed blobs and complete workspace inventory."""
    root = Path(snapshot_root).expanduser().absolute()
    if root.is_symlink():
        raise InputSnapshotError("SNAPSHOT_ROOT_INVALID")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise InputSnapshotError("SNAPSHOT_ROOT_INVALID")
    manifest_path = root / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise InputSnapshotError("SNAPSHOT_MANIFEST_MISSING")
    payload = _strict_json(manifest_path)
    if set(payload) != _MANIFEST_FIELDS or payload.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise InputSnapshotError("SNAPSHOT_MANIFEST_SCHEMA_INVALID")
    body = {key: value for key, value in payload.items() if key != "snapshot_sha256"}
    snapshot_sha256 = canonical_sha256(body)
    if (
        payload.get("snapshot_sha256") != snapshot_sha256
        or expected_sha256 is not None and expected_sha256 != snapshot_sha256
    ):
        raise InputSnapshotError("SNAPSHOT_MANIFEST_HASH_MISMATCH")
    for key in ("experiment_id", "run_id"):
        value = payload.get(key)
        if not isinstance(value, str) or not value or any(
            character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in value
        ):
            raise InputSnapshotError("SNAPSHOT_MANIFEST_SCHEMA_INVALID")
    for key in ("captured_started_utc", "captured_finished_utc"):
        value = payload.get(key)
        if not isinstance(value, str):
            raise InputSnapshotError("SNAPSHOT_TIMESTAMP_INVALID")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise InputSnapshotError("SNAPSHOT_TIMESTAMP_INVALID") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise InputSnapshotError("SNAPSHOT_TIMESTAMP_INVALID")
    entries = payload.get("entries")
    if (
        not isinstance(entries, list)
        or not entries
        or len(entries) > MAX_SNAPSHOT_FILES
        or payload.get("file_count") != len(entries)
        or payload.get("capture_policy") != "regular-files-only-no-symlinks-content-addressed-v1"
    ):
        raise InputSnapshotError("SNAPSHOT_MANIFEST_INVENTORY_INVALID")
    expected: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    previous_order: tuple[str, str] | None = None
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"input_id", "scope", "sha256", "byte_size"}:
            raise InputSnapshotError("SNAPSHOT_MANIFEST_ENTRY_INVALID")
        input_id = item["input_id"]
        scope = item["scope"]
        digest = item["sha256"]
        size = item["byte_size"]
        if (
            not isinstance(input_id, str) or len(input_id) != 64
            or any(char not in "0123456789abcdef" for char in input_id)
            or scope not in _SCOPES
            or not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
            or not isinstance(size, int) or isinstance(size, bool) or size < 0
            or input_id in expected
        ):
            raise InputSnapshotError("SNAPSHOT_MANIFEST_ENTRY_INVALID")
        order = (scope, input_id)
        if previous_order is not None and order <= previous_order:
            raise InputSnapshotError("SNAPSHOT_MANIFEST_ORDER_INVALID")
        previous_order = order
        expected[input_id] = item
        total_bytes += size
    if payload.get("total_bytes") != total_bytes:
        raise InputSnapshotError("SNAPSHOT_MANIFEST_SIZE_MISMATCH")

    workspace = root / "workspace"
    blobs = root / "blobs"
    if (
        workspace.is_symlink() or blobs.is_symlink()
        or not workspace.is_dir() or not blobs.is_dir()
        or {item.name for item in root.iterdir()} != {"manifest.json", "workspace", "blobs"}
    ):
        raise InputSnapshotError("SNAPSHOT_LAYOUT_INVALID")
    observed: set[str] = set()
    for scope in _SCOPES:
        scope_root = workspace / scope
        if scope_root.is_symlink() or not scope_root.is_dir():
            raise InputSnapshotError("SNAPSHOT_LAYOUT_INVALID")
        for path, relative in _walk_regular_files(scope_root):
            identifier = _input_id(scope, relative)
            item = expected.get(identifier)
            if item is None or identifier in observed:
                raise InputSnapshotError("SNAPSHOT_WORKSPACE_INVENTORY_MISMATCH")
            digest, size = _stable_hash(path)
            if digest != item["sha256"] or size != item["byte_size"]:
                raise InputSnapshotError("SNAPSHOT_WORKSPACE_BYTE_MISMATCH")
            observed.add(identifier)
    if observed != set(expected):
        raise InputSnapshotError("SNAPSHOT_WORKSPACE_INVENTORY_MISMATCH")

    expected_blobs = {item["sha256"]: item["byte_size"] for item in entries}
    observed_blobs: set[str] = set()
    for path, name in _walk_regular_files(blobs):
        if name in observed_blobs or name not in expected_blobs:
            raise InputSnapshotError("SNAPSHOT_BLOB_INVENTORY_MISMATCH")
        digest, size = _stable_hash(path)
        if digest != name or size != expected_blobs[name]:
            raise InputSnapshotError("SNAPSHOT_BLOB_BYTE_MISMATCH")
        observed_blobs.add(name)
    if observed_blobs != set(expected_blobs):
        raise InputSnapshotError("SNAPSHOT_BLOB_INVENTORY_MISMATCH")

    return InputSnapshot(
        root=root,
        workspace_root=workspace,
        repository_root=workspace / "repository",
        intake_run_dir=workspace / "intake",
        source_dir=workspace / "source",
        manifest_path=manifest_path,
        sha256=snapshot_sha256,
        file_count=len(entries),
        total_bytes=total_bytes,
    )


def assert_snapshot_matches_sources(
    snapshot: InputSnapshot,
    *,
    manifest_path: str | Path,
    bundle_path: str | Path,
    intake_run_dir: str | Path,
    source_dir: str | Path,
    repository_root: str | Path,
) -> None:
    """Reject a snapshot if any original input differs from the captured byte inventory."""
    verified = verify_input_snapshot(snapshot.root, expected_sha256=snapshot.sha256)
    repository = Path(repository_root).resolve(strict=True)
    source_root = Path(source_dir).resolve(strict=True)
    intake_root = Path(intake_run_dir).resolve(strict=True)
    repo_inputs = _repository_inputs(manifest_path, bundle_path, repository)
    current: dict[str, tuple[str, int]] = {}
    for path, relative in repo_inputs:
        current[_input_id("repository", relative)] = _stable_hash(path)
    for scope, root in (("intake", intake_root), ("source", source_root)):
        for path, relative in _walk_regular_files(root):
            current[_input_id(scope, relative)] = _stable_hash(path)

    payload = _strict_json(verified.manifest_path)
    expected = {
        item["input_id"]: (item["sha256"], item["byte_size"])
        for item in payload["entries"]
    }
    if current != expected:
        raise InputSnapshotError("SNAPSHOT_SOURCE_DRIFT_DETECTED")
