"""Remote, release-pinned Mammo-MX ZIP-member retrieval.

The provider is a source transport and temporary-cache boundary. It does not
replace DatasetRecord/AIME admission, patient identity, split governance,
scientific engines or the Experiment Registry.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import ExitStack, contextmanager
import csv
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from typing import Any, Callable, Iterator, Mapping, Sequence
from urllib.parse import urlsplit

from oncoprecision.datasets.mammo_mx_source import (
    API_URL,
    DICOM_SUFFIXES,
    EXPECTED_FILES,
    EXPECTED_LICENSE,
    EXPECTED_VERSION,
    IMAGE_ID_RE,
    RECORD_DOI,
    RECORD_ID,
    RECORD_URL,
    REQUIRED_METADATA_COLUMNS,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)

USER_AGENT = "OncoPrecision-MammoMX-RangeProvider/0.1"
_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")
_DEFAULT_ALLOWED_HOSTS = frozenset({"zenodo.org", "www.zenodo.org", "api.zenodo.org"})
_MAX_API_BYTES = 16 * 1024 * 1024
_MAX_METADATA_BYTES = 32 * 1024 * 1024
_MAX_SINGLE_READ_BYTES = 64 * 1024 * 1024
_COPY_CHUNK_BYTES = 4 * 1024 * 1024


class MammoMXRemoteError(RuntimeError):
    """Raised when remote source identity, transport or member integrity fails."""


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: Mapping[str, str]
    final_url: str
    body: bytes

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        for key, value in self.headers.items():
            if key.lower() == wanted:
                return str(value)
        return None


@dataclass(frozen=True)
class MammoMXRelease:
    """Pinned release identity; override only for isolated synthetic tests."""

    record_id: int = RECORD_ID
    doi: str = RECORD_DOI
    version: str = EXPECTED_VERSION
    license_id: str = EXPECTED_LICENSE
    expected_files: Mapping[str, str] = field(
        default_factory=lambda: dict(EXPECTED_FILES)
    )


@dataclass(frozen=True)
class ArchiveDescriptor:
    filename: str
    size_bytes: int
    md5: str
    url: str


@dataclass(frozen=True)
class MammoMXImageMetadata:
    """In-memory source metadata; raw ImageID must not be logged or persisted."""

    image_id: str
    asset_id: str
    laterality: str
    view: str
    birads: str
    density: str
    rows: int
    columns: int


@dataclass(frozen=True)
class MammoMXCachedImage:
    path: Path
    metadata: MammoMXImageMetadata
    source_sha256: str
    cache_hit: bool


@dataclass(frozen=True)
class _MemberReference:
    archive_filename: str
    info: zipfile.ZipInfo


@dataclass
class _ArchiveHandle:
    reader: "_RangeReader"
    zip_file: zipfile.ZipFile
    lock: threading.RLock = field(default_factory=threading.RLock)


Transport = Callable[[str, Mapping[str, str], float], HTTPResponse]
Requester = Callable[[str, Mapping[str, str], int], HTTPResponse]


def _md5_bytes(payload: bytes) -> str:
    # MD5 is used only to match Zenodo's published archive checksum.
    return hashlib.md5(payload).hexdigest()  # noqa: S324


def _license_id(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("id") or value.get("identifier") or ""
    return str(value).strip().lower().replace("_", "-")


def _safe_external_path(path: str | Path, code: str) -> Path:
    candidate = Path(path).expanduser()
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents):
        raise MammoMXRemoteError(f"{code}_SYMLINK_REJECTED")
    resolved = candidate.resolve(strict=False)
    repository_root = Path(__file__).resolve().parents[3]
    try:
        resolved.relative_to(repository_root)
    except ValueError:
        return resolved
    raise MammoMXRemoteError(f"{code}_MUST_BE_OUTSIDE_REPOSITORY")


def _validate_https_url(url: str, allowed_hosts: frozenset[str]) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.hostname.lower() not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
    ):
        raise MammoMXRemoteError("REMOTE_URL_OR_REDIRECT_NOT_ALLOWLISTED")


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: frozenset[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request:
        _validate_https_url(new_url, self.allowed_hosts)
        return super().redirect_request(
            request, file_pointer, code, message, headers, new_url
        )


class _RangeReader(io.RawIOBase):
    """Seekable ZIP reader with a bounded block cache and entity pinning."""

    def __init__(
        self,
        *,
        url: str,
        size_bytes: int,
        request: Requester,
        block_size: int,
        cache_bytes: int,
    ) -> None:
        super().__init__()
        if size_bytes <= 0:
            raise MammoMXRemoteError("REMOTE_ARCHIVE_SIZE_INVALID")
        if block_size < 4096 or cache_bytes < block_size:
            raise MammoMXRemoteError("RANGE_CACHE_CONFIGURATION_INVALID")
        self.url = url
        self.size_bytes = size_bytes
        self.request = request
        self.block_size = block_size
        self.cache_bytes = cache_bytes
        self._position = 0
        self._blocks: OrderedDict[int, bytes] = OrderedDict()
        self._cached_bytes = 0
        self.bytes_received = 0
        self._validator_name: str | None = None
        self._validator_value: str | None = None
        self._probe()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._position + offset
        elif whence == io.SEEK_END:
            position = self.size_bytes + offset
        else:
            raise ValueError("invalid seek mode")
        if not isinstance(position, int) or position < 0 or position > self.size_bytes:
            raise ValueError("seek outside remote archive")
        self._position = position
        return position

    def _fetch_range(self, start: int, end: int, *, probe: bool = False) -> bytes:
        headers = {
            "Range": f"bytes={start}-{end}",
            "Accept-Encoding": "identity",
        }
        if self._validator_name and self._validator_value:
            headers["If-Range"] = self._validator_value
        expected_size = end - start + 1
        response = self.request(self.url, headers, expected_size)

        if response.status != 206:
            raise MammoMXRemoteError("RANGE_NOT_HONORED_OR_ENTITY_CHANGED")
        match = _CONTENT_RANGE.fullmatch((response.header("Content-Range") or "").strip())
        if (
            match is None
            or int(match.group(1)) != start
            or int(match.group(2)) != end
            or int(match.group(3)) != self.size_bytes
        ):
            raise MammoMXRemoteError("CONTENT_RANGE_INVALID")

        content_length = response.header("Content-Length")
        if content_length is not None:
            try:
                if int(content_length) != expected_size:
                    raise MammoMXRemoteError("RANGE_CONTENT_LENGTH_INVALID")
            except ValueError as exc:
                raise MammoMXRemoteError("RANGE_CONTENT_LENGTH_INVALID") from exc
        if len(response.body) != expected_size:
            raise MammoMXRemoteError("RANGE_BODY_TRUNCATED_OR_OVERSIZED")
        encoding = (response.header("Content-Encoding") or "identity").strip().lower()
        if encoding not in {"", "identity"}:
            raise MammoMXRemoteError("RANGE_CONTENT_ENCODING_UNSUPPORTED")

        etag = response.header("ETag")
        last_modified = response.header("Last-Modified")
        if etag and not etag.strip().lower().startswith("w/"):
            validator_name, validator_value = "ETag", etag.strip()
        elif last_modified:
            validator_name, validator_value = "Last-Modified", last_modified.strip()
        else:
            raise MammoMXRemoteError("REMOTE_ENTITY_VALIDATOR_MISSING")

        if probe:
            self._validator_name = validator_name
            self._validator_value = validator_value
        elif (
            validator_name != self._validator_name
            or validator_value != self._validator_value
        ):
            raise MammoMXRemoteError("REMOTE_ENTITY_VALIDATOR_CHANGED")

        self.bytes_received += len(response.body)
        return response.body

    def _probe(self) -> None:
        self._fetch_range(0, 0, probe=True)

    def _block(self, block_start: int) -> bytes:
        cached = self._blocks.get(block_start)
        if cached is not None:
            self._blocks.move_to_end(block_start)
            return cached
        block_end = min(self.size_bytes - 1, block_start + self.block_size - 1)
        payload = self._fetch_range(block_start, block_end)
        self._blocks[block_start] = payload
        self._cached_bytes += len(payload)
        while self._cached_bytes > self.cache_bytes and self._blocks:
            _, removed = self._blocks.popitem(last=False)
            self._cached_bytes -= len(removed)
        return payload

    def read(self, size: int = -1) -> bytes:
        if self.closed:
            raise ValueError("I/O operation on closed remote ZIP reader")
        if size is None or size < 0:
            size = self.size_bytes - self._position
        if size > _MAX_SINGLE_READ_BYTES:
            raise MammoMXRemoteError("UNBOUNDED_OR_OVERSIZED_ARCHIVE_READ_BLOCKED")
        if size == 0 or self._position >= self.size_bytes:
            return b""

        remaining = min(size, self.size_bytes - self._position)
        output = bytearray()
        while remaining:
            block_start = (self._position // self.block_size) * self.block_size
            block = self._block(block_start)
            within_block = self._position - block_start
            available = min(remaining, len(block) - within_block)
            if available <= 0:
                raise MammoMXRemoteError("RANGE_BLOCK_LAYOUT_INVALID")
            output.extend(block[within_block : within_block + available])
            self._position += available
            remaining -= available
        return bytes(output)

    def readinto(self, buffer: Any) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def close(self) -> None:
        self._blocks.clear()
        self._cached_bytes = 0
        super().close()


class MammoMXRemoteZipProvider:
    """Index a pinned Zenodo release and retrieve one DICOM member on demand."""

    def __init__(
        self,
        *,
        cache: BoundedAssetCache,
        data_root: str | Path,
        staging_root: str | Path | None = None,
        release: MammoMXRelease | None = None,
        transport: Transport | None = None,
        allowed_redirect_hosts: Sequence[str] = tuple(_DEFAULT_ALLOWED_HOSTS),
        timeout: float = 60.0,
        range_block_size: int = 1024 * 1024,
        range_cache_bytes: int = 8 * 1024 * 1024,
        max_member_bytes: int | None = None,
    ) -> None:
        if timeout <= 0:
            raise MammoMXRemoteError("REMOTE_TIMEOUT_INVALID")
        if range_block_size < 4096 or range_cache_bytes < range_block_size:
            raise MammoMXRemoteError("RANGE_CACHE_CONFIGURATION_INVALID")
        self.cache = cache
        self.data_root = _safe_external_path(data_root, "MAMMO_MX_DATA_ROOT")
        self.staging_root = _safe_external_path(
            staging_root if staging_root is not None else self.data_root / "staging",
            "MAMMO_MX_STAGING_ROOT",
        )
        self.data_root.mkdir(parents=True, exist_ok=True)
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self.release = release or MammoMXRelease()
        self.transport = transport
        self.allowed_redirect_hosts = frozenset(
            str(host).strip().lower()
            for host in allowed_redirect_hosts
            if str(host).strip()
        )
        if not self.allowed_redirect_hosts:
            raise MammoMXRemoteError("REMOTE_REDIRECT_ALLOWLIST_EMPTY")
        self.timeout = timeout
        self.range_block_size = range_block_size
        self.range_cache_bytes = range_cache_bytes
        self.max_member_bytes = (
            cache.max_bytes if max_member_bytes is None else max_member_bytes
        )
        if (
            not isinstance(self.max_member_bytes, int)
            or isinstance(self.max_member_bytes, bool)
            or self.max_member_bytes <= 0
        ):
            raise MammoMXRemoteError("REMOTE_MEMBER_LIMIT_INVALID")

        self.archive_descriptors: dict[str, ArchiveDescriptor] = {}
        self.metadata_path: Path | None = None
        self.images: dict[str, MammoMXImageMetadata] = {}
        self.members: dict[str, _MemberReference] = {}
        self.archives: dict[str, _ArchiveHandle] = {}
        self.initialized = False

    def _validate_final_url(self, url: str) -> None:
        _validate_https_url(url, self.allowed_redirect_hosts)

    def _http_get(
        self,
        url: str,
        headers: Mapping[str, str],
        max_body_bytes: int,
    ) -> HTTPResponse:
        if max_body_bytes < 0:
            raise MammoMXRemoteError("HTTP_BODY_LIMIT_INVALID")
        _validate_https_url(url, self.allowed_redirect_hosts)
        if self.transport is not None:
            response = self.transport(url, headers, self.timeout)
            if not isinstance(response, HTTPResponse):
                raise MammoMXRemoteError("HTTP_TRANSPORT_RESPONSE_INVALID")
            if len(response.body) > max_body_bytes:
                raise MammoMXRemoteError("HTTP_RESPONSE_EXCEEDS_REQUEST_LIMIT")
            self._validate_final_url(response.final_url)
            return response

        request_headers = {"User-Agent": USER_AGENT, **dict(headers)}
        request = urllib.request.Request(url, headers=request_headers, method="GET")
        opener = urllib.request.build_opener(
            _AllowlistedRedirectHandler(self.allowed_redirect_hosts)
        )
        try:
            with opener.open(request, timeout=self.timeout) as response:
                status = int(response.getcode())
                response_headers = dict(response.headers.items())
                final_url = response.geturl()
                # Never consume a full archive body when the server ignores Range.
                if "Range" in headers and status != 206:
                    body = b""
                else:
                    body = response.read(max_body_bytes + 1)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            response_headers = dict(exc.headers.items()) if exc.headers else {}
            final_url = exc.geturl()
            body = b"" if "Range" in headers else exc.read(max_body_bytes + 1)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise MammoMXRemoteError("REMOTE_HTTP_REQUEST_FAILED") from exc

        self._validate_final_url(final_url)
        if len(body) > max_body_bytes:
            raise MammoMXRemoteError("HTTP_RESPONSE_EXCEEDS_REQUEST_LIMIT")
        return HTTPResponse(status, response_headers, final_url, body)

    @staticmethod
    def _record_file_url(filename: str) -> str:
        return (
            f"{RECORD_URL}/files/"
            f"{urllib.parse.quote(filename, safe='')}?download=1"
        )

    def _fetch_release_catalog(self) -> dict[str, ArchiveDescriptor]:
        response = self._http_get(API_URL, {}, _MAX_API_BYTES)
        if response.status != 200:
            raise MammoMXRemoteError("ZENODO_RECORD_LOOKUP_FAILED")
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MammoMXRemoteError("ZENODO_RECORD_RESPONSE_INVALID") from exc
        if not isinstance(payload, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_RESPONSE_INVALID")
        metadata = payload.get("metadata") or {}
        if not isinstance(metadata, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_METADATA_INVALID")
        if (
            int(payload.get("id") or -1) != self.release.record_id
            or str(payload.get("doi") or metadata.get("doi") or "").strip().lower()
            != self.release.doi.lower()
            or str(metadata.get("version") or "").strip() != self.release.version
            or _license_id(metadata.get("license")) != self.release.license_id
        ):
            raise MammoMXRemoteError("ZENODO_RELEASE_IDENTITY_OR_RIGHTS_DRIFT")

        files_by_name: dict[str, ArchiveDescriptor] = {}
        entries = payload.get("files")
        if not isinstance(entries, list):
            raise MammoMXRemoteError("ZENODO_FILE_CATALOG_INVALID")
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise MammoMXRemoteError("ZENODO_FILE_CATALOG_INVALID")
            name = str(entry.get("key") or entry.get("filename") or "")
            if not name or PurePosixPath(name).name != name:
                raise MammoMXRemoteError("ZENODO_FILE_NAME_INVALID")
            if name not in self.release.expected_files:
                continue
            if name in files_by_name:
                raise MammoMXRemoteError("ZENODO_FILE_NAME_DUPLICATE")
            checksum = str(entry.get("checksum") or "").strip().lower()
            if not checksum.startswith("md5:"):
                raise MammoMXRemoteError("ZENODO_PUBLISHED_MD5_MISSING")
            published_md5 = checksum.split(":", 1)[1]
            if published_md5 != self.release.expected_files[name]:
                raise MammoMXRemoteError("ZENODO_PUBLISHED_CHECKSUM_DRIFT")
            try:
                size_bytes = int(entry.get("size") or 0)
            except (TypeError, ValueError, OverflowError) as exc:
                raise MammoMXRemoteError("ZENODO_FILE_SIZE_INVALID") from exc
            if size_bytes <= 0:
                raise MammoMXRemoteError("ZENODO_FILE_SIZE_INVALID")
            files_by_name[name] = ArchiveDescriptor(
                filename=name,
                size_bytes=size_bytes,
                md5=published_md5,
                url=self._record_file_url(name),
            )
        if set(files_by_name) != set(self.release.expected_files):
            raise MammoMXRemoteError("ZENODO_PINNED_FILE_INVENTORY_MISMATCH")
        return files_by_name

    def _ensure_metadata_file(
        self,
        descriptor: ArchiveDescriptor,
        destination: Path,
    ) -> Path:
        if destination.is_symlink():
            raise MammoMXRemoteError("MAMMO_MX_METADATA_SYMLINK_REJECTED")
        if destination.is_file():
            if destination.stat().st_size == descriptor.size_bytes:
                digest = hashlib.md5()  # noqa: S324 - matches published Zenodo checksum
                with destination.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(_COPY_CHUNK_BYTES), b""):
                        digest.update(chunk)
                if digest.hexdigest() == descriptor.md5:
                    return destination

        response = self._http_get(
            descriptor.url,
            {},
            min(_MAX_METADATA_BYTES, descriptor.size_bytes),
        )
        if response.status != 200:
            raise MammoMXRemoteError("MAMMO_MX_METADATA_DOWNLOAD_FAILED")
        if (
            len(response.body) != descriptor.size_bytes
            or _md5_bytes(response.body) != descriptor.md5
        ):
            raise MammoMXRemoteError("MAMMO_MX_METADATA_INTEGRITY_FAILURE")

        descriptor_fd, temporary_name = tempfile.mkstemp(
            prefix=".Metadata-", suffix=".part", dir=destination.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor_fd, "wb") as stream:
                stream.write(response.body)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        try:
            destination.chmod(0o600)
        except OSError:
            # Windows ACLs are controlled by the operator's external data directory.
            pass
        return destination

    @staticmethod
    def _asset_id(image_id: str, release: MammoMXRelease) -> str:
        token = (
            f"{release.record_id}\x00{release.version}\x00{image_id}"
        ).encode("utf-8")
        return f"mammo-mx:sha256:{hashlib.sha256(token).hexdigest()}"

    def _parse_metadata(self, path: Path) -> dict[str, MammoMXImageMetadata]:
        records: dict[str, MammoMXImageMetadata] = {}
        try:
            stream = path.open("r", encoding="utf-8-sig", newline="")
        except OSError as exc:
            raise MammoMXRemoteError("MAMMO_MX_METADATA_READ_FAILED") from exc

        with stream:
            reader = csv.DictReader(stream)
            columns = set(reader.fieldnames or ())
            if REQUIRED_METADATA_COLUMNS - columns:
                raise MammoMXRemoteError(
                    "MAMMO_MX_METADATA_REQUIRED_COLUMNS_MISSING"
                )
            for raw in reader:
                raw_id = str(raw.get("ImageID") or "").strip()
                if (
                    not raw_id
                    or PurePosixPath(raw_id).name != raw_id
                    or "/" in raw_id
                    or "\\" in raw_id
                ):
                    raise MammoMXRemoteError("MAMMO_MX_IMAGE_ID_PATH_INVALID")
                suffix = Path(raw_id).suffix.lower()
                image_id = Path(raw_id).stem if suffix in DICOM_SUFFIXES else raw_id
                match = IMAGE_ID_RE.fullmatch(image_id)
                if match is None or image_id in records:
                    raise MammoMXRemoteError(
                        "MAMMO_MX_IMAGE_ID_INVALID_OR_DUPLICATE"
                    )

                laterality = str(raw.get("Laterality") or "").strip().upper()
                view = str(raw.get("View") or "").strip().upper()
                birads = str(raw.get("BIRADS") or "").strip().upper()
                density = str(raw.get("Breast Density") or "").strip().upper()
                if (
                    laterality not in {"L", "R"}
                    or view not in {"CC", "MLO"}
                    or birads not in {f"B{index}" for index in range(7)}
                    or density not in {"D1", "D2", "D3", "D4"}
                    or (
                        laterality,
                        view,
                        birads,
                        density,
                    )
                    != (
                        match.group("laterality"),
                        match.group("view"),
                        match.group("birads"),
                        match.group("density"),
                    )
                ):
                    raise MammoMXRemoteError(
                        "MAMMO_MX_METADATA_FILENAME_LABEL_MISMATCH"
                    )
                try:
                    age = int(float(raw.get("Patient Age") or ""))
                    rows = int(float(raw.get("Rows") or ""))
                    columns_count = int(float(raw.get("Columns") or ""))
                except (TypeError, ValueError, OverflowError) as exc:
                    raise MammoMXRemoteError(
                        "MAMMO_MX_METADATA_NUMERIC_FIELD_INVALID"
                    ) from exc
                if not 18 <= age <= 110 or rows <= 0 or columns_count <= 0:
                    raise MammoMXRemoteError("MAMMO_MX_METADATA_RANGE_CHECK_FAILED")

                records[image_id] = MammoMXImageMetadata(
                    image_id=image_id,
                    asset_id=self._asset_id(image_id, self.release),
                    laterality=laterality,
                    view=view,
                    birads=birads,
                    density=density,
                    rows=rows,
                    columns=columns_count,
                )
        if not records:
            raise MammoMXRemoteError("MAMMO_MX_METADATA_EMPTY")
        return records

    @staticmethod
    def _safe_member_name(name: str) -> PurePosixPath:
        if "\\" in name:
            raise MammoMXRemoteError("ZIP_MEMBER_PATH_INVALID")
        member = PurePosixPath(name)
        if (
            member.is_absolute()
            or not member.parts
            or any(part in {"", ".", ".."} for part in member.parts)
            or ":" in member.parts[0]
        ):
            raise MammoMXRemoteError("ZIP_MEMBER_PATH_INVALID")
        return member

    def _build_member_index(self) -> None:
        members: dict[str, _MemberReference] = {}
        range_bytes = 0
        try:
            for filename, descriptor in sorted(self.archive_descriptors.items()):
                if filename == "Metadata.csv":
                    continue
                reader = _RangeReader(
                    url=descriptor.url,
                    size_bytes=descriptor.size_bytes,
                    request=lambda url, headers, limit: self._http_get(
                        url, headers, limit
                    ),
                    block_size=self.range_block_size,
                    cache_bytes=self.range_cache_bytes,
                )
                try:
                    archive = zipfile.ZipFile(reader, mode="r")
                except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
                    reader.close()
                    raise MammoMXRemoteError(
                        "REMOTE_ZIP_CENTRAL_DIRECTORY_INVALID"
                    ) from exc
                self.archives[filename] = _ArchiveHandle(reader, archive)

                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    member = self._safe_member_name(info.filename)
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == stat.S_IFLNK:
                        raise MammoMXRemoteError("ZIP_SYMLINK_MEMBER_REJECTED")
                    suffix = member.suffix.lower()
                    stem = member.stem if suffix else member.name
                    if stem in self.images:
                        if suffix and suffix not in DICOM_SUFFIXES:
                            raise MammoMXRemoteError(
                                "MAMMO_MX_MATCHED_MEMBER_EXTENSION_INVALID"
                            )
                        if stem in members:
                            raise MammoMXRemoteError("MAMMO_MX_IMAGE_MEMBER_DUPLICATE")
                        if info.file_size <= 0:
                            raise MammoMXRemoteError("ZIP_MEMBER_SIZE_INVALID")
                        members[stem] = _MemberReference(filename, info)
                    elif suffix in DICOM_SUFFIXES:
                        raise MammoMXRemoteError("ZIP_MEMBER_WITHOUT_METADATA_ROW")
                range_bytes += reader.bytes_received

            missing = set(self.images) - set(members)
            if missing:
                raise MammoMXRemoteError(
                    "MAMMO_MX_METADATA_MEMBER_COVERAGE_INCOMPLETE"
                )
            self.members = members
            if range_bytes:
                self.cache.record_downloaded_bytes(range_bytes)
        except Exception:
            self.close()
            raise

    def initialize(
        self,
        metadata_csv_path: str | Path | None = None,
    ) -> dict[str, Any]:
        if self.initialized:
            return {
                "dataset_id": f"mammo-mx-{self.release.record_id}",
                "version": self.release.version,
                "metadata_rows": len(self.images),
                "archive_count": len(self.archives),
                "member_count": len(self.members),
            }

        self.archive_descriptors = self._fetch_release_catalog()
        metadata_descriptor = self.archive_descriptors["Metadata.csv"]
        metadata_path = _safe_external_path(
            metadata_csv_path or self.data_root / "Metadata.csv",
            "MAMMO_MX_METADATA_PATH",
        )
        metadata_path.parent.mkdir(parents=True, exist_ok=True)
        self.metadata_path = self._ensure_metadata_file(
            metadata_descriptor,
            metadata_path,
        )
        self.images = self._parse_metadata(self.metadata_path)
        self._build_member_index()
        self.initialized = True
        return {
            "dataset_id": f"mammo-mx-{self.release.record_id}",
            "version": self.release.version,
            "metadata_rows": len(self.images),
            "archive_count": len(self.archives),
            "member_count": len(self.members),
            "raw_archives_downloaded": 0,
            "metadata_bytes_persisted": self.metadata_path.stat().st_size,
            "member_index_persisted": False,
        }

    @contextmanager
    def open_image(self, image_id: str) -> Iterator[MammoMXCachedImage]:
        if not self.initialized:
            raise MammoMXRemoteError("MAMMO_MX_PROVIDER_NOT_INITIALIZED")
        if image_id not in self.images:
            raise MammoMXRemoteError("MAMMO_MX_IMAGE_NOT_IN_RELEASE_METADATA")

        metadata = self.images[image_id]
        # Catch cache-acquisition failures only; never reinterpret consumer errors
        # inside the yielded context as cache misses.
        with ExitStack() as stack:
            try:
                cached = stack.enter_context(self.cache.acquire(metadata.asset_id))
            except StreamingAssetError as exc:
                reason = str(exc)
                if reason == "CACHE_MISS":
                    cached = None
                elif reason in {
                    "CACHE_OBJECT_INTEGRITY_FAILURE",
                    "CACHE_OBJECT_MISSING_OR_SYMLINK",
                }:
                    self.cache.invalidate_object_for_asset(metadata.asset_id)
                    cached = None
                else:
                    raise
            if cached is not None:
                yield MammoMXCachedImage(
                    path=cached.path,
                    metadata=metadata,
                    source_sha256=cached.sha256,
                    cache_hit=True,
                )
                return

        member_reference = self.members[image_id]
        info = member_reference.info
        if (
            info.file_size > self.cache.max_bytes
            or info.file_size > self.max_member_bytes
        ):
            raise MammoMXRemoteError(
                "REMOTE_MEMBER_EXCEEDS_BOUNDED_CACHE_CAPACITY"
            )

        handle = self.archives[member_reference.archive_filename]
        before_bytes = handle.reader.bytes_received
        descriptor_fd, temporary_name = tempfile.mkstemp(
            prefix=".mammo-mx-member-",
            suffix=".dcm",
            dir=self.staging_root,
        )
        temporary = Path(temporary_name)
        digest = hashlib.sha256()
        crc32 = 0
        byte_count = 0

        try:
            with os.fdopen(descriptor_fd, "wb") as output:
                try:
                    with handle.lock:
                        with handle.zip_file.open(info, mode="r") as source:
                            while True:
                                chunk = source.read(_COPY_CHUNK_BYTES)
                                if not chunk:
                                    break
                                byte_count += len(chunk)
                                if (
                                    byte_count > info.file_size
                                    or byte_count > self.max_member_bytes
                                ):
                                    raise MammoMXRemoteError(
                                        "ZIP_MEMBER_EXPANDED_SIZE_LIMIT_EXCEEDED"
                                    )
                                digest.update(chunk)
                                crc32 = zlib.crc32(chunk, crc32)
                                output.write(chunk)
                except MammoMXRemoteError:
                    raise
                except (
                    zipfile.BadZipFile,
                    RuntimeError,
                    EOFError,
                    zlib.error,
                    NotImplementedError,
                ) as exc:
                    raise MammoMXRemoteError(
                        "ZIP_MEMBER_CRC_OR_DECOMPRESSION_FAILURE"
                    ) from exc
                output.flush()
                os.fsync(output.fileno())

            if byte_count != info.file_size:
                raise MammoMXRemoteError("ZIP_MEMBER_UNCOMPRESSED_SIZE_MISMATCH")
            if (crc32 & 0xFFFFFFFF) != info.CRC:
                raise MammoMXRemoteError("ZIP_MEMBER_CRC_MISMATCH")

            transferred = handle.reader.bytes_received - before_bytes
            if transferred > 0:
                self.cache.record_downloaded_bytes(transferred)

            source_sha256 = digest.hexdigest()
            cached = self.cache.put(
                metadata.asset_id,
                temporary,
                expected_sha256=source_sha256,
                pin=True,
            )
            temporary.unlink(missing_ok=True)
            try:
                yield MammoMXCachedImage(
                    path=cached.path,
                    metadata=metadata,
                    source_sha256=cached.sha256,
                    cache_hit=False,
                )
            finally:
                if cached.lease_id is not None:
                    self.cache.release_lease(cached.lease_id)
        finally:
            temporary.unlink(missing_ok=True)

    def close(self) -> None:
        for handle in self.archives.values():
            try:
                handle.zip_file.close()
            except (OSError, ValueError):
                pass
            try:
                handle.reader.close()
            except (OSError, ValueError):
                pass
        self.archives.clear()
        self.members.clear()
        self.initialized = False

    def __enter__(self) -> "MammoMXRemoteZipProvider":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
