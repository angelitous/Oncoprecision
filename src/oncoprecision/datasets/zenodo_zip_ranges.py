"""Selective, bounded retrieval of one Mammo-MX DICOM member from Zenodo ZIP archives.

ZIP/ZIP64 directory parsing is delegated to Python's zipfile implementation over a
seekable HTTP Range reader. The archive is never downloaded or extracted in full.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from urllib.parse import urlsplit
import urllib.error
import urllib.request
import zipfile
import zlib

from oncoprecision.datasets.streaming_assets import BoundedAssetCache, CacheLease

RECORD_ID = 17740027
RECORD_DOI = "10.5281/zenodo.17740027"
RECORD_VERSION = "1.0.0"
EXPECTED_LICENSE = "cc-by-4.0"
EXPECTED_ARCHIVE_MD5 = {
    "B0.zip": "ab939d1fd5151d5962f933d61046a9ab",
    "B1.zip": "5c2ae315be42821d7eb0dd3bd35afa6b",
    "B2_Part_I_of_VII.zip": "eaca14492caea6ec6018918bce3f839a",
    "B2_Part_II_of_VII.zip": "df93d75854d37b2ff3842bca54023a70",
    "B2_Part_III_of_VII.zip": "1b67340453578960fb7ba4a8b4b98384",
    "B2_Part_IV_of_VII.zip": "dfeb8cd302b7fb5d7ecf032a914b73e8",
    "B2_Part_V_of_VII.zip": "78d86860acf7b49f228736d43e7c8b13",
    "B2_Part_VI_of_VII.zip": "d8fe085de134e54e4a71044cc59c8851",
    "B2_Part_VII_of_VII.zip": "54b47dd2dcfdda358609f4ae61d9a5f7",
    "B3.zip": "38bf96c5e77ef58dced7fa8a5656d234",
    "B4.zip": "aa6815f7af9b3bd7363fe3afc890a5e8",
    "B5.zip": "42f60e1dbced3f6228b0bc853c2aaf32",
    "B6.zip": "2a86030c08556fecb0bbae721803a3a8",
}
USER_AGENT = "OncoPrecision-MammoMX-RangeProvider/0.1 (+research)"
_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$", re.IGNORECASE)
_ALLOWED_HOST_SUFFIX = ".zenodo.org"


class ZenodoRangeError(RuntimeError):
    """Raised when source identity, HTTP ranges, ZIP structure or integrity fail."""


@dataclass(frozen=True)
class RemoteArchive:
    filename: str
    url: str
    size_bytes: int
    md5: str
    etag: str | None = None


@dataclass(frozen=True)
class MemberReceipt:
    archive_filename: str
    member_name: str
    archive_size_bytes: int
    member_compressed_size: int
    member_size_bytes: int
    crc32: str
    sha256: str
    transferred_range_bytes: int
    cache_lease: CacheLease


def _is_zenodo_https_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return parsed.scheme == "https" and (
        host == "zenodo.org" or host.endswith(_ALLOWED_HOST_SUFFIX)
    )


def resolve_remote_archive(filename: str, *, timeout: float = 60.0) -> RemoteArchive:
    """Resolve one archive from the pinned Zenodo record and verify its published identity."""
    expected_md5 = EXPECTED_ARCHIVE_MD5.get(filename)
    if expected_md5 is None:
        raise ZenodoRangeError("ARCHIVE_FILENAME_NOT_IN_PINNED_CATALOGUE")
    request = urllib.request.Request(
        f"https://zenodo.org/api/records/{RECORD_ID}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        method="GET",
    )
    try:
        # Fixed canonical HTTPS Zenodo API; final response origin is revalidated.
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            if not _is_zenodo_https_url(response.geturl()):
                raise ZenodoRangeError("ZENODO_API_REDIRECT_ORIGIN_NOT_ALLOWED")
            payload = json.loads(response.read().decode("utf-8"))
    except ZenodoRangeError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ZenodoRangeError("ZENODO_RECORD_METADATA_REQUEST_FAILED") from exc

    if not isinstance(payload, dict):
        raise ZenodoRangeError("ZENODO_RECORD_METADATA_SCHEMA_INVALID")
    metadata = payload.get("metadata") or {}
    if not isinstance(metadata, dict) or not isinstance(payload.get("files"), list):
        raise ZenodoRangeError("ZENODO_RECORD_METADATA_SCHEMA_INVALID")
    license_value = metadata.get("license") or {}
    if isinstance(license_value, dict):
        license_id = license_value.get("id") or license_value.get("identifier") or ""
    else:
        license_id = str(license_value)
    version = str(metadata.get("version") or "").strip().lstrip("vV")
    doi = str(payload.get("doi") or metadata.get("doi") or "").strip().lower()
    if (
        payload.get("id") != RECORD_ID
        or doi != RECORD_DOI
        or version != RECORD_VERSION
        or str(license_id).strip().lower().replace("_", "-") != EXPECTED_LICENSE
    ):
        raise ZenodoRangeError("ZENODO_RECORD_IDENTITY_VERSION_OR_LICENSE_MISMATCH")

    matches = [
        entry for entry in payload.get("files", [])
        if isinstance(entry, dict) and entry.get("key") == filename
    ]
    if len(matches) != 1:
        raise ZenodoRangeError("ZENODO_ARCHIVE_MISSING_OR_DUPLICATE")
    entry = matches[0]
    if str(entry.get("checksum") or "").lower() != f"md5:{expected_md5}":
        raise ZenodoRangeError("ZENODO_ARCHIVE_MD5_METADATA_MISMATCH")
    size = entry.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise ZenodoRangeError("ZENODO_ARCHIVE_SIZE_INVALID")
    links = entry.get("links") or {}
    url = links.get("content") or links.get("download")
    if not isinstance(url, str) or not _is_zenodo_https_url(url):
        raise ZenodoRangeError("ZENODO_ARCHIVE_ORIGIN_NOT_ALLOWED")
    etag = entry.get("etag")
    if etag is not None and (not isinstance(etag, str) or etag.startswith("W/")):
        etag = None
    return RemoteArchive(filename, url, size, expected_md5, etag)


class HTTPRangeFile:
    """Seekable read-only file with strict byte-range validation and bounded block LRU."""

    def __init__(
        self,
        url: str,
        *,
        size_bytes: int,
        etag: str | None = None,
        block_bytes: int = 1024 * 1024,
        max_cached_bytes: int = 8 * 1024 * 1024,
        timeout: float = 60.0,
    ) -> None:
        if not _is_zenodo_https_url(url):
            raise ZenodoRangeError("REMOTE_ARCHIVE_ORIGIN_NOT_ALLOWED")
        if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes <= 0:
            raise ZenodoRangeError("REMOTE_ARCHIVE_SIZE_INVALID")
        if (
            not isinstance(block_bytes, int) or isinstance(block_bytes, bool)
            or not isinstance(max_cached_bytes, int) or isinstance(max_cached_bytes, bool)
            or block_bytes < 64 * 1024 or max_cached_bytes < block_bytes
        ):
            raise ZenodoRangeError("RANGE_CACHE_BOUNDS_INVALID")
        if etag and etag.startswith("W/"):
            raise ZenodoRangeError("WEAK_ETAG_CANNOT_PIN_REMOTE_CONTENT")
        self.url = url
        self.size_bytes = size_bytes
        self.etag = etag
        self.block_bytes = block_bytes
        self.max_cached_blocks = max(1, max_cached_bytes // block_bytes)
        self.timeout = timeout
        self._position = 0
        self._blocks: OrderedDict[int, bytes] = OrderedDict()
        self.transferred_bytes = 0
        self.closed = False

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise TypeError("seek offset must be an integer")
        if self.closed:
            raise ValueError("I/O operation on closed range file")
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = self._position + offset
        elif whence == os.SEEK_END:
            position = self.size_bytes + offset
        else:
            raise ValueError("invalid whence")
        if position < 0:
            raise ValueError("negative seek position")
        self._position = min(position, self.size_bytes)
        return self._position

    def _fetch_block(self, block_index: int) -> bytes:
        cached = self._blocks.get(block_index)
        if cached is not None:
            self._blocks.move_to_end(block_index)
            return cached
        start = block_index * self.block_bytes
        if start >= self.size_bytes:
            return b""
        end = min(self.size_bytes - 1, start + self.block_bytes - 1)
        headers = {
            "User-Agent": USER_AGENT,
            "Range": f"bytes={start}-{end}",
            "Accept-Encoding": "identity",
        }
        if self.etag:
            headers["If-Match"] = self.etag
        request = urllib.request.Request(self.url, headers=headers, method="GET")
        try:
            # Constructor allowlists HTTPS Zenodo; redirect origin is revalidated.
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # nosec B310
                status = getattr(response, "status", None)
                if status is None:
                    status = response.getcode()
                match = _CONTENT_RANGE.fullmatch(
                    response.headers.get("Content-Range", "").strip()
                )
                if status != 206 or not match:
                    raise ZenodoRangeError("HTTP_RANGE_NOT_HONORED")
                actual_start, actual_end, actual_total = map(int, match.groups())
                if (actual_start, actual_end, actual_total) != (start, end, self.size_bytes):
                    raise ZenodoRangeError("HTTP_CONTENT_RANGE_MISMATCH")
                if not _is_zenodo_https_url(response.geturl()):
                    raise ZenodoRangeError("REMOTE_REDIRECT_ORIGIN_NOT_ALLOWED")
                response_etag = response.headers.get("ETag")
                if self.etag and response_etag != self.etag:
                    raise ZenodoRangeError("REMOTE_ETAG_CHANGED_OR_MISSING")
                payload = response.read(self.block_bytes + 1)
                if len(payload) != end - start + 1:
                    raise ZenodoRangeError("HTTP_RANGE_BODY_LENGTH_MISMATCH")
        except ZenodoRangeError:
            raise
        except urllib.error.HTTPError as exc:
            raise ZenodoRangeError(f"HTTP_RANGE_STATUS_{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ZenodoRangeError("HTTP_RANGE_REQUEST_FAILED") from exc
        self.transferred_bytes += len(payload)
        self._blocks[block_index] = payload
        self._blocks.move_to_end(block_index)
        while len(self._blocks) > self.max_cached_blocks:
            self._blocks.popitem(last=False)
        return payload

    def read(self, size: int = -1) -> bytes:
        if size is not None and (not isinstance(size, int) or isinstance(size, bool)):
            raise TypeError("read size must be an integer or None")
        if self.closed:
            raise ValueError("I/O operation on closed range file")
        if size is None or size < 0:
            size = self.size_bytes - self._position
        size = min(size, self.size_bytes - self._position)
        if size <= 0:
            return b""
        chunks: list[bytes] = []
        remaining = size
        while remaining:
            block_index = self._position // self.block_bytes
            within_block = self._position % self.block_bytes
            block = self._fetch_block(block_index)
            if within_block >= len(block):
                break
            take = min(remaining, len(block) - within_block)
            chunks.append(block[within_block:within_block + take])
            self._position += take
            remaining -= take
        return b"".join(chunks)

    def readinto(self, buffer: bytearray | memoryview) -> int:
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

    def close(self) -> None:
        self._blocks.clear()
        self.closed = True

    def __enter__(self) -> "HTTPRangeFile":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _safe_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name or "\\" in name:
        raise ZenodoRangeError("ZIP_MEMBER_PATH_INVALID")
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ZenodoRangeError("ZIP_MEMBER_PATH_TRAVERSAL")
    if re.match(r"^[A-Za-z]:", name):
        raise ZenodoRangeError("ZIP_MEMBER_WINDOWS_ABSOLUTE_PATH")
    return path.as_posix()


def stream_zip_member_to_cache(
    archive: RemoteArchive,
    member_name: str,
    *,
    asset_id: str,
    cache: BoundedAssetCache,
    staging_root: str | Path,
    max_member_bytes: int | None = None,
) -> MemberReceipt:
    """Stream one DICOM member to the existing cache and return an active cache lease.

    The caller must release the lease only after durable result and registry registration.
    Temporary source bytes are deleted on both success and failure.
    """
    safe_name = _safe_member_name(member_name)
    expected_md5 = EXPECTED_ARCHIVE_MD5.get(archive.filename)
    if expected_md5 is None or archive.md5 != expected_md5:
        raise ZenodoRangeError("ARCHIVE_IDENTITY_OR_MD5_NOT_PINNED")
    if not re.fullmatch(r"[0-9a-f]{32}", archive.md5):
        raise ZenodoRangeError("ARCHIVE_MD5_INVALID")
    if max_member_bytes is not None and (
        not isinstance(max_member_bytes, int) or isinstance(max_member_bytes, bool)
        or max_member_bytes <= 0
    ):
        raise ZenodoRangeError("MEMBER_SIZE_LIMIT_INVALID")
    stage_root = Path(staging_root).expanduser()
    if stage_root.is_symlink():
        raise ZenodoRangeError("STAGING_ROOT_SYMLINK_REJECTED")
    stage_root = stage_root.resolve(strict=False)
    try:
        stage_root.relative_to(Path(__file__).resolve().parents[3])
    except ValueError:
        pass
    else:
        raise ZenodoRangeError("STAGING_ROOT_MUST_BE_OUTSIDE_REPOSITORY")
    stage_root.mkdir(parents=True, exist_ok=True)
    stage_root = stage_root.resolve(strict=True)
    if not stage_root.is_dir():
        raise ZenodoRangeError("STAGING_ROOT_INVALID")
    limit = cache.max_bytes if max_member_bytes is None else min(max_member_bytes, cache.max_bytes)

    with HTTPRangeFile(archive.url, size_bytes=archive.size_bytes, etag=archive.etag) as remote:
        try:
            with zipfile.ZipFile(remote, mode="r", allowZip64=True) as zf:
                matches = [info for info in zf.infolist() if info.filename == safe_name]
                if len(matches) != 1:
                    raise ZenodoRangeError("ZIP_MEMBER_MISSING_OR_DUPLICATE")
                info = matches[0]
                _safe_member_name(info.filename)
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if (
                    info.is_dir() or info.flag_bits & 0x1
                    or stat.S_IFMT(unix_mode) == stat.S_IFLNK
                ):
                    raise ZenodoRangeError("ZIP_MEMBER_DIRECTORY_ENCRYPTED_OR_SYMLINK")
                if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise ZenodoRangeError("ZIP_COMPRESSION_METHOD_UNSUPPORTED")
                if info.file_size <= 0 or info.file_size > limit:
                    raise ZenodoRangeError("ZIP_MEMBER_EXCEEDS_CACHE_LIMIT")
                if info.compress_size <= 0 or info.compress_size > archive.size_bytes:
                    raise ZenodoRangeError("ZIP_MEMBER_COMPRESSED_SIZE_INVALID")

                descriptor, temporary_name = tempfile.mkstemp(
                    prefix="mammo-mx-member-", suffix=".part", dir=stage_root
                )
                temporary = Path(temporary_name)
                digest = hashlib.sha256()
                observed_size = 0
                try:
                    with os.fdopen(descriptor, "wb") as output, zf.open(info, "r") as source:
                        header = source.read(132)
                        suffix = PurePosixPath(safe_name).suffix.lower()
                        if not (len(header) >= 132 and header[128:132] == b"DICM") and suffix not in {".dcm", ".dicom", ".ima"}:
                            raise ZenodoRangeError("ZIP_MEMBER_NOT_IDENTIFIABLE_AS_DICOM")
                        observed_size += len(header)
                        if observed_size > info.file_size or observed_size > limit:
                            raise ZenodoRangeError("ZIP_MEMBER_EXPANDED_SIZE_OVERFLOW")
                        digest.update(header)
                        output.write(header)
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            observed_size += len(chunk)
                            if observed_size > info.file_size or observed_size > limit:
                                raise ZenodoRangeError("ZIP_MEMBER_EXPANDED_SIZE_OVERFLOW")
                            digest.update(chunk)
                            output.write(chunk)
                        output.flush()
                        os.fsync(output.fileno())
                    if observed_size != info.file_size:
                        raise ZenodoRangeError("ZIP_MEMBER_UNCOMPRESSED_SIZE_MISMATCH")
                    # zipfile validates the CRC when the member stream reaches EOF.
                    lease = cache.put(asset_id, temporary, expected_sha256=digest.hexdigest(), pin=True)
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
                temporary.unlink(missing_ok=True)
                return MemberReceipt(
                    archive_filename=archive.filename,
                    member_name=safe_name,
                    archive_size_bytes=archive.size_bytes,
                    member_compressed_size=info.compress_size,
                    member_size_bytes=observed_size,
                    crc32=f"{info.CRC:08x}",
                    sha256=digest.hexdigest(),
                    transferred_range_bytes=remote.transferred_bytes,
                    cache_lease=lease,
                )
        except zipfile.BadZipFile as exc:
            raise ZenodoRangeError("ZIP_ARCHIVE_OR_CRC_INVALID") from exc
        except (OSError, EOFError, zlib.error) as exc:
            raise ZenodoRangeError("ZIP_MEMBER_STREAM_FAILED") from exc
