"""Fail-closed random-access ZIP member provider for the Mammo-MX Zenodo release.

This module retrieves one selected DICOM ZIP member through HTTP byte ranges. It
never downloads an entire archive and never writes a source member outside a
caller-provided bounded cache. The cache implementation remains owned by
streaming_assets.BoundedAssetCache (PR #29 lineage).
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from typing import Any, Iterator, Mapping, Sequence

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
    RECORD_DOI,
    RECORD_ID,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    CacheLease,
    StreamingAssetError,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MD5_RE = re.compile(r"^[0-9a-f]{32}$")
_CONTENT_RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$", re.IGNORECASE)
_IMAGE_MEMBER_RE = re.compile(
    r"^(?P<image_id>\d{6}_[RL]_(?:CC|MLO)_B[0-6]_D[1-4])"
    r"(?:\.(?:dcm|dicom|ima))?$",
    re.IGNORECASE,
)
_SUPPORTED_COMPRESSION = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
_DEFAULT_RANGE_BLOCK_BYTES = 256 * 1024
_DEFAULT_RANGE_CACHE_BYTES = 8 * 1024 * 1024
_DEFAULT_MAX_CENTRAL_DIRECTORY_BYTES = 128 * 1024 * 1024
_DEFAULT_MAX_MEMBER_BYTES = 512 * 1024 * 1024
_DEFAULT_MAX_COMPRESSION_RATIO = 1000.0
_MAX_RECORD_JSON_BYTES = 8 * 1024 * 1024


class MammoMXRemoteError(ValueError):
    """Stable reason-coded error for remote archive, ZIP or cache operations."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class MammoMXArchiveSpec:
    """Pinned source archive metadata. MD5 is source metadata, not a member hash."""

    name: str
    size_bytes: int
    published_md5: str
    download_url: str

    def __post_init__(self) -> None:
        if self.name not in COHORT_ARCHIVES:
            raise MammoMXRemoteError("ARCHIVE_NAME_NOT_IN_MAMMO_MX_RELEASE")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int) or self.size_bytes <= 0:
            raise MammoMXRemoteError("ARCHIVE_SIZE_INVALID")
        if not isinstance(self.published_md5, str) or not _MD5_RE.fullmatch(self.published_md5):
            raise MammoMXRemoteError("ARCHIVE_PUBLISHED_MD5_INVALID")
        if self.published_md5 != EXPECTED_SOURCE_MD5[self.name]:
            raise MammoMXRemoteError("ARCHIVE_PUBLISHED_MD5_DOES_NOT_MATCH_PINNED_RELEASE")
        parsed = urllib.parse.urlparse(self.download_url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise MammoMXRemoteError("ARCHIVE_DOWNLOAD_URL_INVALID")
        if parsed.username or parsed.password:
            raise MammoMXRemoteError("ARCHIVE_DOWNLOAD_URL_CREDENTIALS_REJECTED")


@dataclass(frozen=True)
class MammoMXMetadataSpec:
    """Small, version-pinned Metadata.csv descriptor; never a raw-image archive."""

    name: str
    size_bytes: int
    published_md5: str
    download_url: str

    def __post_init__(self) -> None:
        if self.name != "Metadata.csv":
            raise MammoMXRemoteError("METADATA_FILE_NAME_INVALID")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise MammoMXRemoteError("METADATA_FILE_SIZE_INVALID")
        if not 1 <= self.size_bytes <= 16 * 1024 * 1024:
            raise MammoMXRemoteError("METADATA_FILE_SIZE_OUT_OF_POLICY")
        if self.published_md5 != EXPECTED_SOURCE_MD5["Metadata.csv"]:
            raise MammoMXRemoteError("METADATA_FILE_CHECKSUM_NOT_PINNED")
        parsed = urllib.parse.urlparse(self.download_url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise MammoMXRemoteError("METADATA_DOWNLOAD_URL_INVALID")
        if parsed.username or parsed.password:
            raise MammoMXRemoteError("METADATA_DOWNLOAD_URL_CREDENTIALS_REJECTED")


@dataclass(frozen=True)
class RangeObjectIdentity:
    """Range identity anchored by a strong ETag or the pinned Zenodo file manifest."""

    size_bytes: int
    etag: str | None
    final_url: str
    observed_etag: str | None = None

    @property
    def validator_mode(self) -> str:
        return (
            "HTTP_STRONG_ETAG"
            if self.etag is not None
            else "ZENODO_PINNED_MD5_AND_SIZE"
        )

    @property
    def host(self) -> str:
        return urllib.parse.urlparse(self.final_url).hostname or ""


@dataclass(frozen=True)
class RangeTransferStats:
    range_requests: int
    bytes_transferred: int
    cache_blocks: int
    object_size_bytes: int
    etag: str | None


@dataclass(frozen=True)
class MammoMXRemoteMember:
    """In-memory ZIP member locator. Do not persist raw member names in public logs."""

    archive_name: str
    member_name: str
    image_id: str
    header_offset: int
    compressed_size: int
    uncompressed_size: int
    crc32: int
    compression_method: int
    archive_size_bytes: int
    archive_etag: str | None
    archive_validator_mode: str
    archive_published_md5: str


@dataclass(frozen=True)
class ExtractedMember:
    path: Path
    sha256: str
    byte_size: int
    crc32: int
    transfer: RangeTransferStats


class _RedirectPolicy(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: Sequence[str], allow_insecure_http: bool = False) -> None:
        super().__init__()
        self.allowed_hosts = tuple(host.lower().lstrip(".") for host in allowed_hosts)
        self.allow_insecure_http = allow_insecure_http

    def _host_allowed(self, host: str | None) -> bool:
        if not host:
            return False
        value = host.lower().rstrip(".")
        return any(value == allowed or value.endswith("." + allowed) for allowed in self.allowed_hosts)

    def _validate(self, url: str) -> None:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" and not (self.allow_insecure_http and parsed.scheme == "http"):
            raise MammoMXRemoteError("HTTPS_REQUIRED_FOR_ARCHIVE_TRANSPORT")
        if not self._host_allowed(parsed.hostname):
            raise MammoMXRemoteError("ARCHIVE_REDIRECT_HOST_NOT_ALLOWLISTED")
        if parsed.username or parsed.password:
            raise MammoMXRemoteError("ARCHIVE_REDIRECT_CREDENTIALS_REJECTED")

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        self._validate(req.full_url)
        self._validate(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener(allowed_hosts: Sequence[str], allow_insecure_http: bool) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_RedirectPolicy(allowed_hosts, allow_insecure_http))


def _validate_source_url(
    url: str,
    allowed_hosts: Sequence[str],
    allow_insecure_http: bool,
) -> None:
    _RedirectPolicy(allowed_hosts, allow_insecure_http)._validate(url)


def _read_limited(response: Any, limit: int) -> bytes:
    declared = response.headers.get("Content-Length")
    if declared is not None:
        try:
            declared_bytes = int(declared)
        except ValueError as exc:
            raise MammoMXRemoteError("ZENODO_CONTENT_LENGTH_INVALID") from exc
        if declared_bytes > limit:
            raise MammoMXRemoteError("ZENODO_RECORD_METADATA_TOO_LARGE")
    payload = response.read(limit + 1)
    if len(payload) > limit:
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_TOO_LARGE")
    return payload


def _require_pinned_record_version(metadata: Mapping[str, Any]) -> None:
    """Accept only the exact pinned version spellings used by Zenodo's record API."""
    version = metadata.get("version")
    accepted_spellings = (
        EXPECTED_VERSION,
        f"v{EXPECTED_VERSION}",
        f"v {EXPECTED_VERSION}",
    )
    if version not in accepted_spellings:
        raise MammoMXRemoteError("ZENODO_RECORD_VERSION_MISMATCH")


def _require_pinned_record_doi(record: Mapping[str, Any]) -> None:
    """Validate the version-specific DOI from legacy or current InvenioRDM records."""
    observed: list[Any] = []
    legacy_doi = record.get("doi")
    if legacy_doi is not None:
        observed.append(legacy_doi)

    pids = record.get("pids")
    if pids is not None:
        if not isinstance(pids, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_DOI_MISMATCH")
        doi_pid = pids.get("doi")
        if doi_pid is not None:
            if not isinstance(doi_pid, Mapping):
                raise MammoMXRemoteError("ZENODO_RECORD_DOI_MISMATCH")
            observed.append(doi_pid.get("identifier"))

    if not observed or any(
        not isinstance(value, str) or value != RECORD_DOI
        for value in observed
    ):
        raise MammoMXRemoteError("ZENODO_RECORD_DOI_MISMATCH")


def _require_pinned_record_license(metadata: Mapping[str, Any]) -> None:
    """Validate the pinned license in legacy or current InvenioRDM metadata."""
    observed: list[Any] = []

    legacy_license = metadata.get("license")
    if legacy_license is not None:
        if isinstance(legacy_license, Mapping):
            observed.append(legacy_license.get("id"))
        else:
            observed.append(legacy_license)

    rights = metadata.get("rights")
    if rights is not None:
        if not isinstance(rights, list) or not rights:
            raise MammoMXRemoteError("ZENODO_RECORD_LICENSE_MISMATCH")
        for item in rights:
            if not isinstance(item, Mapping):
                raise MammoMXRemoteError("ZENODO_RECORD_LICENSE_MISMATCH")
            observed.append(item.get("id"))

    if not observed or any(
        not isinstance(value, str) or value != EXPECTED_LICENSE
        for value in observed
    ):
        raise MammoMXRemoteError("ZENODO_RECORD_LICENSE_MISMATCH")


def parse_mammo_mx_archive_specs(record: Mapping[str, Any]) -> tuple[MammoMXArchiveSpec, ...]:
    """Validate a Zenodo/InvenioRDM record payload against the pinned Mammo-MX release."""
    if not isinstance(record, Mapping) or str(record.get("id")) != str(RECORD_ID):
        raise MammoMXRemoteError("ZENODO_RECORD_ID_MISMATCH")

    metadata = record.get("metadata")
    if not isinstance(metadata, Mapping):
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_SCHEMA_INVALID")
    _require_pinned_record_version(metadata)
    _require_pinned_record_doi(record)

    _require_pinned_record_license(metadata)

    files = record.get("files")
    if isinstance(files, Mapping):
        entries = files.get("entries")
        if not isinstance(entries, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_FILES_INVALID")
        file_items: list[dict[str, Any]] = []
        for entry_key, entry_value in entries.items():
            if not isinstance(entry_value, Mapping):
                raise MammoMXRemoteError("ZENODO_RECORD_FILE_ENTRY_INVALID")
            item = dict(entry_value)
            item.setdefault("key", entry_key)
            file_items.append(item)
    elif isinstance(files, list):
        file_items = files
    else:
        raise MammoMXRemoteError("ZENODO_RECORD_FILES_INVALID")

    observed: dict[str, MammoMXArchiveSpec] = {}
    metadata_csv_seen = False
    for item in file_items:
        if not isinstance(item, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_FILE_ENTRY_INVALID")
        name = item.get("key")
        if not isinstance(name, str) or not name:
            raise MammoMXRemoteError("ZENODO_RECORD_FILE_NAME_INVALID")
        if name == "Metadata.csv":
            if metadata_csv_seen:
                raise MammoMXRemoteError("ZENODO_METADATA_CSV_DUPLICATE_ENTRY")
            metadata_csv_seen = True
            checksum = item.get("checksum")
            if (
                not isinstance(checksum, str)
                or checksum.lower() != f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}"
            ):
                raise MammoMXRemoteError("ZENODO_METADATA_CSV_CHECKSUM_DRIFT")
            size = item.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise MammoMXRemoteError("ZENODO_METADATA_CSV_SIZE_INVALID")
            continue
        if name not in COHORT_ARCHIVES:
            continue
        size = item.get("size")
        checksum = item.get("checksum")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise MammoMXRemoteError("ZENODO_ARCHIVE_SIZE_INVALID")
        if not isinstance(checksum, str) or not checksum.lower().startswith("md5:"):
            raise MammoMXRemoteError("ZENODO_ARCHIVE_CHECKSUM_METADATA_INVALID")
        published_md5 = checksum.split(":", 1)[1].lower()
        if published_md5 != EXPECTED_SOURCE_MD5[name]:
            raise MammoMXRemoteError("ZENODO_ARCHIVE_CHECKSUM_DRIFT")
        if name in observed:
            raise MammoMXRemoteError("ZENODO_ARCHIVE_DUPLICATE_FILE_ENTRY")
        encoded_name = urllib.parse.quote(name, safe="")
        download_url = f"https://zenodo.org/records/{RECORD_ID}/files/{encoded_name}?download=1"
        observed[name] = MammoMXArchiveSpec(
            name=name,
            size_bytes=size,
            published_md5=published_md5,
            download_url=download_url,
        )

    if not metadata_csv_seen:
        raise MammoMXRemoteError("ZENODO_METADATA_CSV_NOT_FOUND")
    if set(observed) != set(COHORT_ARCHIVES):
        raise MammoMXRemoteError("ZENODO_ARCHIVE_COHORT_INCOMPLETE")
    return tuple(observed[name] for name in sorted(observed))


def parse_mammo_mx_metadata_spec(record: Mapping[str, Any]) -> MammoMXMetadataSpec:
    """Resolve Metadata.csv from the pinned Zenodo/InvenioRDM record payload."""
    if not isinstance(record, Mapping) or str(record.get("id")) != str(RECORD_ID):
        raise MammoMXRemoteError("ZENODO_RECORD_ID_MISMATCH")
    metadata = record.get("metadata")
    if not isinstance(metadata, Mapping):
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_SCHEMA_INVALID")
    _require_pinned_record_version(metadata)
    _require_pinned_record_doi(record)
    _require_pinned_record_license(metadata)

    files = record.get("files")
    if isinstance(files, Mapping):
        entries = files.get("entries")
        if not isinstance(entries, Mapping):
            raise MammoMXRemoteError("ZENODO_RECORD_FILES_INVALID")
        values = []
        for entry_key, entry_value in entries.items():
            if not isinstance(entry_value, Mapping):
                raise MammoMXRemoteError("ZENODO_RECORD_FILE_ENTRY_INVALID")
            item = dict(entry_value)
            item.setdefault("key", entry_key)
            values.append(item)
    elif isinstance(files, list):
        values = files
    else:
        raise MammoMXRemoteError("ZENODO_RECORD_FILES_INVALID")

    matches = [
        item for item in values
        if isinstance(item, Mapping) and item.get("key") == "Metadata.csv"
    ]
    if len(matches) != 1:
        raise MammoMXRemoteError("ZENODO_METADATA_CSV_MISSING_OR_DUPLICATE")
    item = matches[0]
    size = item.get("size")
    checksum = item.get("checksum")
    if isinstance(size, bool) or not isinstance(size, int):
        raise MammoMXRemoteError("ZENODO_METADATA_CSV_SIZE_INVALID")
    if not isinstance(checksum, str) or checksum.lower() != f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}":
        raise MammoMXRemoteError("ZENODO_METADATA_CSV_CHECKSUM_DRIFT")
    return MammoMXMetadataSpec(
        name="Metadata.csv",
        size_bytes=size,
        published_md5=EXPECTED_SOURCE_MD5["Metadata.csv"],
        download_url=f"https://zenodo.org/records/{RECORD_ID}/files/Metadata.csv?download=1",
    )


def load_mammo_mx_metadata_spec(
    *,
    timeout_seconds: float = 30.0,
) -> MammoMXMetadataSpec:
    """Read the small Zenodo record JSON; does not fetch Metadata.csv or image archives."""
    if timeout_seconds <= 0:
        raise MammoMXRemoteError("HTTP_TIMEOUT_INVALID")
    opener = _build_opener(("zenodo.org",), False)
    request = urllib.request.Request(
        f"https://zenodo.org/api/records/{RECORD_ID}",
        headers={
            "Accept": "application/vnd.inveniordm.v1+json",
            "Accept-Encoding": "identity",
            "User-Agent": "OncoPrecision-MammoMX-RemoteProvider/0.1",
        },
    )
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            if getattr(response, "status", response.getcode()) != 200:
                raise MammoMXRemoteError("ZENODO_RECORD_METADATA_HTTP_STATUS_INVALID")
            payload = _read_limited(response, _MAX_RECORD_JSON_BYTES)
    except MammoMXRemoteError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_UNAVAILABLE") from exc
    try:
        record = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_JSON_INVALID") from exc
    return parse_mammo_mx_metadata_spec(record)


def download_mammo_mx_metadata_csv(
    spec: MammoMXMetadataSpec,
    *,
    timeout_seconds: float = 45.0,
    allowed_hosts: Sequence[str] = ("zenodo.org",),
    allow_insecure_http: bool = False,
) -> tuple[bytes, str]:
    """Download only the small metadata CSV; verify exact size, pinned MD5 and SHA-256."""
    if timeout_seconds <= 0:
        raise MammoMXRemoteError("HTTP_TIMEOUT_INVALID")
    _validate_source_url(spec.download_url, allowed_hosts, allow_insecure_http)
    request = urllib.request.Request(
        spec.download_url,
        headers={
            "Accept": "text/csv, application/octet-stream",
            "Accept-Encoding": "identity",
            "User-Agent": "OncoPrecision-MammoMX-RemoteProvider/0.1",
        },
    )
    opener = _build_opener(allowed_hosts, allow_insecure_http)
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            status = getattr(response, "status", response.getcode())
            if status != 200:
                raise MammoMXRemoteError("METADATA_CSV_HTTP_STATUS_INVALID")
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if encoding not in {"", "identity"}:
                raise MammoMXRemoteError("METADATA_CSV_CONTENT_ENCODING_NOT_IDENTITY")
            declared_length = response.headers.get("Content-Length")
            if declared_length is None:
                raise MammoMXRemoteError("METADATA_CSV_CONTENT_LENGTH_MISSING")
            try:
                if int(declared_length) != spec.size_bytes:
                    raise MammoMXRemoteError("METADATA_CSV_CONTENT_LENGTH_MISMATCH")
            except ValueError as exc:
                raise MammoMXRemoteError("METADATA_CSV_CONTENT_LENGTH_INVALID") from exc
            payload = response.read(spec.size_bytes + 1)
    except MammoMXRemoteError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MammoMXRemoteError("METADATA_CSV_DOWNLOAD_UNAVAILABLE") from exc

    if len(payload) != spec.size_bytes:
        raise MammoMXRemoteError("METADATA_CSV_BODY_LENGTH_MISMATCH")
    if hashlib.md5(payload, usedforsecurity=False).hexdigest() != spec.published_md5:  # nosec B324
        raise MammoMXRemoteError("METADATA_CSV_MD5_MISMATCH")
    return payload, hashlib.sha256(payload).hexdigest()


def load_mammo_mx_archive_specs(
    *,
    timeout_seconds: float = 30.0,
) -> tuple[MammoMXArchiveSpec, ...]:
    """Read only Zenodo record metadata; no archive bytes are downloaded here."""
    if timeout_seconds <= 0:
        raise MammoMXRemoteError("HTTP_TIMEOUT_INVALID")
    opener = _build_opener(("zenodo.org",), False)
    url = f"https://zenodo.org/api/records/{RECORD_ID}"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.inveniordm.v1+json",
            "Accept-Encoding": "identity",
            "User-Agent": "OncoPrecision-MammoMX-RemoteProvider/0.1",
        },
    )
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            if getattr(response, "status", response.getcode()) != 200:
                raise MammoMXRemoteError("ZENODO_RECORD_METADATA_HTTP_STATUS_INVALID")
            payload = _read_limited(response, _MAX_RECORD_JSON_BYTES)
    except MammoMXRemoteError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_UNAVAILABLE") from exc

    try:
        record = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise MammoMXRemoteError("ZENODO_RECORD_METADATA_JSON_INVALID") from exc
    return parse_mammo_mx_archive_specs(record)

class HttpRangeFile:
    """Seekable, bounded-memory file object backed exclusively by verified HTTP 206 reads.

    No unbounded full-file read is permitted. Range blocks are cached in RAM only,
    with a hard byte ceiling. The default redirect policy is limited to HTTPS
    Zenodo hosts; local HTTP is permitted only when explicitly enabled by tests.
    """

    def __init__(
        self,
        archive: MammoMXArchiveSpec,
        *,
        allowed_hosts: Sequence[str] = ("zenodo.org",),
        allow_insecure_http: bool = False,
        timeout_seconds: float = 45.0,
        block_size: int = _DEFAULT_RANGE_BLOCK_BYTES,
        max_cached_bytes: int = _DEFAULT_RANGE_CACHE_BYTES,
        max_single_read_bytes: int = _DEFAULT_MAX_CENTRAL_DIRECTORY_BYTES,
        expected_etag: str | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise MammoMXRemoteError("HTTP_TIMEOUT_INVALID")
        if block_size < 1024 or max_cached_bytes < block_size:
            raise MammoMXRemoteError("RANGE_BLOCK_CACHE_CONFIGURATION_INVALID")
        if max_single_read_bytes < 1:
            raise MammoMXRemoteError("RANGE_MAX_READ_INVALID")
        _validate_source_url(archive.download_url, allowed_hosts, allow_insecure_http)
        self.archive = archive
        self.timeout_seconds = timeout_seconds
        self.block_size = block_size
        self.max_cached_bytes = max_cached_bytes
        self.max_single_read_bytes = max_single_read_bytes
        self._opener = _build_opener(allowed_hosts, allow_insecure_http)
        self._url = archive.download_url
        self._expected_etag = expected_etag
        self._identity: RangeObjectIdentity | None = None
        self._blocks: OrderedDict[int, bytes] = OrderedDict()
        self._cached_bytes = 0
        self._position = 0
        self._closed = False
        self._range_requests = 0
        self._bytes_transferred = 0

    @property
    def size(self) -> int:
        return self.archive.size_bytes

    @property
    def identity(self) -> RangeObjectIdentity:
        if self._identity is None:
            raise MammoMXRemoteError("RANGE_OBJECT_NOT_PROBED")
        return self._identity

    @property
    def bytes_transferred(self) -> int:
        return self._bytes_transferred

    @property
    def range_requests(self) -> int:
        return self._range_requests

    def probe(self) -> RangeObjectIdentity:
        """Require a one-byte 206 and pin an ETag when strong; otherwise use the
        immutable version-specific Zenodo record's published MD5 and exact size.
        """
        if self._identity is not None:
            return self._identity
        self._fetch_exact_range(0, 0, establish_identity=True)
        if self._identity is None:
            raise MammoMXRemoteError("RANGE_PROBE_DID_NOT_ESTABLISH_IDENTITY")
        return self._identity

    def _fetch_exact_range(
        self,
        start: int,
        end: int,
        *,
        establish_identity: bool = False,
    ) -> bytes:
        if start < 0 or end < start or end >= self.size:
            raise MammoMXRemoteError("RANGE_REQUEST_BOUNDS_INVALID")
        headers = {
            "Accept": "application/octet-stream",
            "Accept-Encoding": "identity",
            "Range": f"bytes={start}-{end}",
            "User-Agent": "OncoPrecision-MammoMX-RemoteProvider/0.1",
        }
        if self._identity is not None and self._identity.etag is not None:
            headers["If-Range"] = self._identity.etag
        elif self._expected_etag is not None:
            headers["If-Range"] = self._expected_etag

        request = urllib.request.Request(self._url, headers=headers, method="GET")
        self._range_requests += 1
        try:
            response = self._opener.open(request, timeout=self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            if exc.code == 416:
                raise MammoMXRemoteError("RANGE_NOT_SATISFIABLE") from exc
            raise MammoMXRemoteError(f"RANGE_HTTP_ERROR_{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise MammoMXRemoteError("RANGE_TRANSPORT_UNAVAILABLE") from exc

        with response:
            status = getattr(response, "status", response.getcode())
            if status == 200:
                # Close without reading. A server that ignores Range must never cause a
                # full archive body to be consumed or written to local storage.
                raise MammoMXRemoteError("RANGE_IGNORED_FULL_BODY_BLOCKED")
            if status != 206:
                raise MammoMXRemoteError(f"RANGE_HTTP_STATUS_INVALID_{status}")

            final_url = response.geturl()
            parsed = urllib.parse.urlparse(final_url)
            original = urllib.parse.urlparse(self.archive.download_url)
            if parsed.scheme != "https" and not (original.scheme == "http" and parsed.scheme == "http"):
                raise MammoMXRemoteError("RANGE_REDIRECT_DOWNGRADE_BLOCKED")
            if not parsed.hostname:
                raise MammoMXRemoteError("RANGE_FINAL_URL_INVALID")

            content_encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if content_encoding not in {"", "identity"}:
                raise MammoMXRemoteError("RANGE_CONTENT_ENCODING_NOT_IDENTITY")

            content_range = response.headers.get("Content-Range", "")
            match = _CONTENT_RANGE_RE.fullmatch(content_range.strip())
            if match is None:
                raise MammoMXRemoteError("RANGE_CONTENT_RANGE_MALFORMED")
            observed_start, observed_end, observed_total = (int(value) for value in match.groups())
            if (observed_start, observed_end) != (start, end):
                raise MammoMXRemoteError("RANGE_CONTENT_RANGE_INTERVAL_MISMATCH")
            if observed_total != self.size:
                raise MammoMXRemoteError("RANGE_OBJECT_SIZE_DRIFT")

            expected_length = end - start + 1
            content_length = response.headers.get("Content-Length")
            # Content-Length is optional for a valid 206 response. Content-Range
            # pins the requested interval and total object size; the bounded read
            # below independently verifies the actual response-body length.
            if content_length is not None:
                try:
                    if int(content_length) != expected_length:
                        raise MammoMXRemoteError("RANGE_CONTENT_LENGTH_MISMATCH")
                except ValueError as exc:
                    raise MammoMXRemoteError("RANGE_CONTENT_LENGTH_INVALID") from exc

            observed_etag = response.headers.get("ETag")
            strong_etag: str | None = None
            if observed_etag is not None:
                if observed_etag.startswith('W/"') and observed_etag.endswith('"'):
                    # Weak ETags are recorded for consistency but cannot be used
                    # with If-Range. Identity falls back to the versioned Zenodo
                    # record's published MD5 and exact size.
                    strong_etag = None
                elif observed_etag.startswith('"') and observed_etag.endswith('"'):
                    strong_etag = observed_etag
                else:
                    raise MammoMXRemoteError("RANGE_ETAG_INVALID")

            if self._expected_etag is not None and strong_etag != self._expected_etag:
                raise MammoMXRemoteError("RANGE_ETAG_DOES_NOT_MATCH_PINNED_VALUE")
            if self._identity is not None and observed_etag != self._identity.observed_etag:
                raise MammoMXRemoteError("RANGE_ETAG_DRIFT")
            if self._identity is not None and final_url != self._identity.final_url:
                # A refreshed signed URL can be safe only after a fresh probe and explicit
                # operator approval. Do not silently switch object locations mid-read.
                raise MammoMXRemoteError("RANGE_FINAL_URL_DRIFT")

            payload = response.read(expected_length + 1)
            if len(payload) != expected_length:
                raise MammoMXRemoteError("RANGE_RESPONSE_BODY_LENGTH_MISMATCH")
            self._bytes_transferred += len(payload)

            if establish_identity:
                self._identity = RangeObjectIdentity(
                    size_bytes=observed_total,
                    etag=strong_etag,
                    final_url=final_url,
                    observed_etag=observed_etag,
                )
                self._url = final_url
            return payload

    def _block(self, block_number: int) -> bytes:
        cached = self._blocks.get(block_number)
        if cached is not None:
            self._blocks.move_to_end(block_number)
            return cached
        start = block_number * self.block_size
        if start >= self.size:
            return b""
        end = min(start + self.block_size, self.size) - 1
        payload = self._fetch_exact_range(start, end)
        while self._cached_bytes + len(payload) > self.max_cached_bytes and self._blocks:
            _, evicted = self._blocks.popitem(last=False)
            self._cached_bytes -= len(evicted)
        if len(payload) <= self.max_cached_bytes:
            self._blocks[block_number] = payload
            self._cached_bytes += len(payload)
        return payload

    def read(self, size: int = -1) -> bytes:
        if self._closed:
            raise ValueError("I/O operation on closed range file")
        if size is None or size < 0:
            remaining = self.size - self._position
            if remaining > self.max_single_read_bytes:
                raise MammoMXRemoteError("RANGE_UNBOUNDED_READ_BLOCKED")
            size = remaining
        if size == 0 or self._position >= self.size:
            return b""
        if size > self.max_single_read_bytes:
            raise MammoMXRemoteError("RANGE_SINGLE_READ_EXCEEDS_LIMIT")
        remaining = min(size, self.size - self._position)
        chunks: list[bytes] = []
        while remaining:
            block_number = self._position // self.block_size
            block = self._block(block_number)
            offset = self._position % self.block_size
            take = min(remaining, len(block) - offset)
            if take <= 0:
                raise MammoMXRemoteError("RANGE_SHORT_BLOCK_READ")
            chunks.append(block[offset : offset + take])
            self._position += take
            remaining -= take
        return b"".join(chunks)

    def readinto(self, buffer: bytearray | memoryview) -> int:
        view = memoryview(buffer).cast("B")
        payload = self.read(len(view))
        view[: len(payload)] = payload
        return len(payload)

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if self._closed:
            raise ValueError("I/O operation on closed range file")
        if isinstance(offset, bool) or not isinstance(offset, int):
            raise MammoMXRemoteError("RANGE_SEEK_OFFSET_INVALID")
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._position + offset
        elif whence == io.SEEK_END:
            position = self.size + offset
        else:
            raise MammoMXRemoteError("RANGE_SEEK_WHENCE_INVALID")
        if position < 0 or position > self.size:
            raise MammoMXRemoteError("RANGE_SEEK_OUT_OF_BOUNDS")
        self._position = position
        return position

    def tell(self) -> int:
        if self._closed:
            raise ValueError("I/O operation on closed range file")
        return self._position

    def readable(self) -> bool:
        return not self._closed

    def seekable(self) -> bool:
        return not self._closed

    def close(self) -> None:
        self._blocks.clear()
        self._cached_bytes = 0
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> "HttpRangeFile":
        self.probe()
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def transfer_stats(self) -> RangeTransferStats:
        identity = self.identity
        return RangeTransferStats(
            range_requests=self._range_requests,
            bytes_transferred=self._bytes_transferred,
            cache_blocks=len(self._blocks),
            object_size_bytes=self.size,
            etag=identity.etag,
        )



@contextmanager
def _exclusive_staging_lock(lock_path: Path, timeout_seconds: float = 3600.0) -> Iterator[None]:
    """Serialize member staging across local processes on the same cache volume."""
    if timeout_seconds <= 0:
        raise MammoMXRemoteError("STAGING_LOCK_TIMEOUT_INVALID")
    if lock_path.is_symlink():
        raise MammoMXRemoteError("REMOTE_CACHE_STAGING_LOCK_SYMLINK_REJECTED")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_path.resolve(strict=False).relative_to(lock_path.parent.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise MammoMXRemoteError("REMOTE_CACHE_STAGING_LOCK_PATH_INVALID") from exc

    with lock_path.open("a+b") as stream:
        if lock_path.is_symlink():
            raise MammoMXRemoteError("REMOTE_CACHE_STAGING_LOCK_SYMLINK_REJECTED")
        if os.name == "nt":
            import msvcrt

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\x00")
                stream.flush()
            deadline = time.monotonic() + timeout_seconds
            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise MammoMXRemoteError("REMOTE_CACHE_STAGING_LOCK_TIMEOUT") from exc
                    time.sleep(0.1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            deadline = time.monotonic() + timeout_seconds
            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise MammoMXRemoteError("REMOTE_CACHE_STAGING_LOCK_TIMEOUT") from exc
                    time.sleep(0.1)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _remove_stale_member_staging_files(stage_root: Path) -> None:
    """Remove abandoned provider .part files while the per-cache staging lock is held."""
    for entry in stage_root.iterdir():
        if not entry.name.startswith("mammo-mx-member-") or entry.suffix != ".part":
            continue
        if entry.is_symlink() or not entry.is_file():
            raise MammoMXRemoteError("REMOTE_CACHE_STALE_STAGING_ENTRY_INVALID")
        entry.unlink()


def _open_cached_member_lease(
    cache: BoundedAssetCache,
    asset_id: str,
    expected_sha256: str | None,
) -> tuple[Any, CacheLease] | None:
    """Open a verified cache lease, returning None only for a recoverable miss/corruption."""
    manager = cache.acquire(asset_id)
    try:
        cached = manager.__enter__()
    except StreamingAssetError as exc:
        reason = str(exc)
        if reason == "CACHE_MISS":
            return None
        if reason in {
            "CACHE_OBJECT_INTEGRITY_FAILURE",
            "CACHE_OBJECT_MISSING_OR_SYMLINK",
        }:
            cache.invalidate_object_for_asset(asset_id)
            return None
        raise

    if expected_sha256 is not None and cached.sha256 != expected_sha256:
        manager.__exit__(None, None, None)
        raise MammoMXRemoteError("CACHED_MEMBER_SHA256_MISMATCH")
    return manager, cached


class MammoMXRemoteZipProvider:
    """Index and retrieve individual Mammo-MX DICOM members through verified ranges."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 45.0,
        block_size: int = _DEFAULT_RANGE_BLOCK_BYTES,
        range_cache_bytes: int = _DEFAULT_RANGE_CACHE_BYTES,
        max_central_directory_bytes: int = _DEFAULT_MAX_CENTRAL_DIRECTORY_BYTES,
        max_member_bytes: int = _DEFAULT_MAX_MEMBER_BYTES,
        max_compression_ratio: float = _DEFAULT_MAX_COMPRESSION_RATIO,
        max_archive_entries: int = 250_000,
        allowed_hosts: Sequence[str] = ("zenodo.org",),
        allow_insecure_http: bool = False,
    ) -> None:
        if max_central_directory_bytes < 1 or max_member_bytes < 1:
            raise MammoMXRemoteError("REMOTE_PROVIDER_SIZE_LIMIT_INVALID")
        if max_compression_ratio < 1:
            raise MammoMXRemoteError("REMOTE_PROVIDER_COMPRESSION_RATIO_INVALID")
        if isinstance(max_archive_entries, bool) or not isinstance(max_archive_entries, int) or max_archive_entries < 1:
            raise MammoMXRemoteError("REMOTE_PROVIDER_ENTRY_LIMIT_INVALID")
        self.timeout_seconds = timeout_seconds
        self.block_size = block_size
        self.range_cache_bytes = range_cache_bytes
        self.max_central_directory_bytes = max_central_directory_bytes
        self.max_member_bytes = max_member_bytes
        self.max_compression_ratio = max_compression_ratio
        self.max_archive_entries = max_archive_entries
        self.allowed_hosts = tuple(allowed_hosts)
        self.allow_insecure_http = allow_insecure_http

    def open_archive(
        self,
        archive: MammoMXArchiveSpec,
        *,
        expected_etag: str | None = None,
    ) -> HttpRangeFile:
        return HttpRangeFile(
            archive,
            allowed_hosts=self.allowed_hosts,
            allow_insecure_http=self.allow_insecure_http,
            timeout_seconds=self.timeout_seconds,
            block_size=self.block_size,
            max_cached_bytes=self.range_cache_bytes,
            max_single_read_bytes=self.max_central_directory_bytes,
            expected_etag=expected_etag,
        )

    @staticmethod
    def _parse_member_name(name: str) -> str | None:
        if not isinstance(name, str) or not name or "\x00" in name or "\\" in name:
            raise MammoMXRemoteError("ZIP_MEMBER_PATH_INVALID")
        posix = PurePosixPath(name)
        windows = PureWindowsPath(name)
        if (
            posix.is_absolute()
            or windows.is_absolute()
            or windows.drive
            or not posix.parts
            or any(part in {"", ".", ".."} for part in posix.parts)
        ):
            raise MammoMXRemoteError("ZIP_MEMBER_PATH_INVALID")
        match = _IMAGE_MEMBER_RE.fullmatch(posix.name)
        if match is None:
            return None
        return match.group("image_id").upper()

    def build_archive_index(
        self,
        archive: MammoMXArchiveSpec,
    ) -> dict[str, MammoMXRemoteMember]:
        """Read ZIP central-directory metadata only; DICOM member bodies remain remote."""
        index: dict[str, MammoMXRemoteMember] = {}
        try:
            with self.open_archive(archive) as remote_file:
                with zipfile.ZipFile(remote_file, mode="r", allowZip64=True) as zf:
                    infos = zf.infolist()
                    if len(infos) > self.max_archive_entries:
                        raise MammoMXRemoteError("ZIP_ARCHIVE_ENTRY_COUNT_EXCEEDS_LIMIT")
                    archive_etag = remote_file.identity.etag
                    archive_validator_mode = remote_file.identity.validator_mode
                    for info in infos:
                        if info.is_dir():
                            continue
                        image_id = self._parse_member_name(info.filename)
                        if image_id is None:
                            continue
                        if info.flag_bits & 0x1:
                            raise MammoMXRemoteError("ZIP_ENCRYPTED_DICOM_MEMBER_UNSUPPORTED")
                        if info.compress_type not in _SUPPORTED_COMPRESSION:
                            raise MammoMXRemoteError("ZIP_COMPRESSION_METHOD_UNSUPPORTED")
                        if info.file_size < 1 or info.file_size > self.max_member_bytes:
                            raise MammoMXRemoteError("ZIP_MEMBER_SIZE_OUT_OF_POLICY")
                        if info.compress_size < 0 or info.compress_size > archive.size_bytes:
                            raise MammoMXRemoteError("ZIP_MEMBER_COMPRESSED_SIZE_INVALID")
                        if info.compress_size == 0 or (
                            info.file_size / max(info.compress_size, 1) > self.max_compression_ratio
                        ):
                            raise MammoMXRemoteError("ZIP_MEMBER_COMPRESSION_RATIO_OUT_OF_POLICY")
                        if info.header_offset < 0 or info.header_offset >= archive.size_bytes:
                            raise MammoMXRemoteError("ZIP_MEMBER_HEADER_OFFSET_INVALID")
                        if image_id in index:
                            raise MammoMXRemoteError("ZIP_DUPLICATE_IMAGE_ID_MEMBER")
                        index[image_id] = MammoMXRemoteMember(
                            archive_name=archive.name,
                            member_name=info.filename,
                            image_id=image_id,
                            header_offset=info.header_offset,
                            compressed_size=info.compress_size,
                            uncompressed_size=info.file_size,
                            crc32=info.CRC,
                            compression_method=info.compress_type,
                            archive_size_bytes=archive.size_bytes,
                            archive_etag=archive_etag,
                            archive_validator_mode=archive_validator_mode,
                            archive_published_md5=archive.published_md5,
                        )
        except MammoMXRemoteError:
            raise
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, RuntimeError) as exc:
            raise MammoMXRemoteError("REMOTE_ZIP_CENTRAL_DIRECTORY_INVALID") from exc
        if not index:
            raise MammoMXRemoteError("REMOTE_ZIP_CONTAINS_NO_MAMMO_MX_DICOM_MEMBERS")
        return index

    def build_release_index(
        self,
        archives: Sequence[MammoMXArchiveSpec],
    ) -> dict[str, MammoMXRemoteMember]:
        """Build a unique ImageID index across all supplied cohort archives."""
        if set(archive.name for archive in archives) != set(COHORT_ARCHIVES):
            raise MammoMXRemoteError("REMOTE_RELEASE_ARCHIVE_SET_INCOMPLETE")
        combined: dict[str, MammoMXRemoteMember] = {}
        for archive in archives:
            current = self.build_archive_index(archive)
            duplicates = set(combined).intersection(current)
            if duplicates:
                raise MammoMXRemoteError("REMOTE_RELEASE_DUPLICATE_IMAGE_ID")
            combined.update(current)
        return combined

    def _extract_member(
        self,
        archive: MammoMXArchiveSpec,
        member: MammoMXRemoteMember,
        destination: Path,
        *,
        expected_sha256: str | None = None,
    ) -> ExtractedMember:
        """Fetch one member by its verified local-header offset; never reread the ZIP central directory."""
        if member.archive_name != archive.name:
            raise MammoMXRemoteError("ZIP_MEMBER_ARCHIVE_REFERENCE_MISMATCH")
        if member.archive_size_bytes != archive.size_bytes:
            raise MammoMXRemoteError("ZIP_MEMBER_ARCHIVE_SIZE_REFERENCE_MISMATCH")
        if expected_sha256 is not None and not _SHA256_RE.fullmatch(expected_sha256):
            raise MammoMXRemoteError("EXPECTED_MEMBER_SHA256_INVALID")
        integer_fields = (
            member.header_offset,
            member.compressed_size,
            member.uncompressed_size,
            member.crc32,
            member.compression_method,
            member.archive_size_bytes,
        )
        if (
            any(isinstance(value, bool) or not isinstance(value, int) for value in integer_fields)
            or member.header_offset < 0
            or member.compressed_size <= 0
            or member.uncompressed_size <= 0
            or member.uncompressed_size > self.max_member_bytes
            or member.crc32 < 0
            or member.crc32 > 0xFFFFFFFF
            or member.compression_method not in _SUPPORTED_COMPRESSION
            or member.archive_size_bytes != archive.size_bytes
            or member.header_offset + 30 > archive.size_bytes
            or member.header_offset + member.compressed_size > archive.size_bytes
            or member.uncompressed_size / member.compressed_size > self.max_compression_ratio
            or (
                member.compression_method == zipfile.ZIP_STORED
                and member.compressed_size != member.uncompressed_size
            )
        ):
            raise MammoMXRemoteError("ZIP_MEMBER_LOCATOR_OUT_OF_POLICY")
        indexed_image_id = self._parse_member_name(member.member_name)
        if indexed_image_id is None or indexed_image_id != member.image_id:
            raise MammoMXRemoteError("ZIP_MEMBER_IMAGE_ID_REFERENCE_MISMATCH")

        destination = Path(destination)
        if destination.exists() or destination.is_symlink():
            raise MammoMXRemoteError("ZIP_MEMBER_DESTINATION_ALREADY_EXISTS")
        if any(parent.is_symlink() for parent in destination.parents):
            raise MammoMXRemoteError("ZIP_MEMBER_DESTINATION_SYMLINK_REJECTED")
        destination.parent.mkdir(parents=True, exist_ok=True)

        digest = hashlib.sha256()
        crc = 0
        written = 0
        try:
            if (
                member.archive_published_md5 != archive.published_md5
                or member.archive_size_bytes != archive.size_bytes
            ):
                raise MammoMXRemoteError("ZIP_MEMBER_SOURCE_RELEASE_IDENTITY_DRIFT")
            with self.open_archive(archive, expected_etag=member.archive_etag) as remote_file:
                if remote_file.identity.validator_mode != member.archive_validator_mode:
                    raise MammoMXRemoteError("ZIP_MEMBER_SOURCE_VALIDATOR_MODE_DRIFT")
                if remote_file.identity.etag != member.archive_etag:
                    raise MammoMXRemoteError("ZIP_MEMBER_SOURCE_ETAG_DRIFT")
                remote_file.seek(member.header_offset)
                local_header = remote_file.read(30)
                if len(local_header) != 30:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_TRUNCATED")
                (
                    signature,
                    _version_needed,
                    flag_bits,
                    compression_method,
                    _modified_time,
                    _modified_date,
                    local_crc32,
                    local_compressed_size,
                    local_uncompressed_size,
                    filename_length,
                    extra_length,
                ) = struct.unpack("<IHHHHHIIIHH", local_header)
                if signature != 0x04034B50:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_SIGNATURE_INVALID")
                if flag_bits & (0x0001 | 0x0040 | 0x2000):
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_ENCRYPTION_UNSUPPORTED")
                if flag_bits & ~0x080E:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_FLAGS_UNSUPPORTED")
                if compression_method != member.compression_method:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_COMPRESSION_METHOD_MISMATCH")
                if filename_length < 1 or filename_length > 4096:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_FILENAME_LENGTH_INVALID")
                variable = remote_file.read(filename_length + extra_length)
                if len(variable) != filename_length + extra_length:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_TRUNCATED")
                raw_name = variable[:filename_length]
                try:
                    local_name = raw_name.decode("utf-8" if flag_bits & 0x0800 else "cp437")
                except UnicodeDecodeError as exc:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_FILENAME_ENCODING_INVALID") from exc
                if local_name != member.member_name:
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_FILENAME_MISMATCH")

                has_data_descriptor = bool(flag_bits & 0x0008)
                zip64_sentinel = 0xFFFFFFFF
                if not has_data_descriptor:
                    if local_crc32 != member.crc32:
                        raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_CRC32_MISMATCH")
                    if local_compressed_size not in (member.compressed_size, zip64_sentinel):
                        raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_COMPRESSED_SIZE_MISMATCH")
                    if local_uncompressed_size not in (member.uncompressed_size, zip64_sentinel):
                        raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_UNCOMPRESSED_SIZE_MISMATCH")
                elif (
                    local_crc32 not in (0, member.crc32)
                    or local_compressed_size not in (0, member.compressed_size, zip64_sentinel)
                    or local_uncompressed_size not in (0, member.uncompressed_size, zip64_sentinel)
                ):
                    raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_DATA_DESCRIPTOR_FIELDS_INVALID")

                data_offset = member.header_offset + 30 + filename_length + extra_length
                if (
                    data_offset < member.header_offset
                    or data_offset + member.compressed_size > archive.size_bytes
                ):
                    raise MammoMXRemoteError("ZIP_MEMBER_COMPRESSED_DATA_OUT_OF_BOUNDS")
                remote_file.seek(data_offset)

                decompressor = (
                    zlib.decompressobj(-15)
                    if member.compression_method == zipfile.ZIP_DEFLATED
                    else None
                )
                compressed_remaining = member.compressed_size
                with destination.open("xb") as output:
                    def write_chunk(chunk: bytes) -> None:
                        nonlocal written, crc
                        if not chunk:
                            return
                        written += len(chunk)
                        if written > self.max_member_bytes or written > member.uncompressed_size:
                            raise MammoMXRemoteError("ZIP_MEMBER_EXPANDED_SIZE_LIMIT_EXCEEDED")
                        digest.update(chunk)
                        crc = zlib.crc32(chunk, crc)
                        output.write(chunk)

                    while compressed_remaining:
                        requested = min(1024 * 1024, compressed_remaining)
                        compressed = remote_file.read(requested)
                        if len(compressed) != requested:
                            raise MammoMXRemoteError("ZIP_MEMBER_COMPRESSED_DATA_TRUNCATED")
                        compressed_remaining -= len(compressed)
                        if decompressor is None:
                            write_chunk(compressed)
                            continue

                        pending = compressed
                        while pending:
                            output_limit = min(
                                1024 * 1024,
                                max(1, min(
                                    self.max_member_bytes,
                                    member.uncompressed_size,
                                ) - written + 1),
                            )
                            decoded = decompressor.decompress(pending, output_limit)
                            write_chunk(decoded)
                            pending = decompressor.unconsumed_tail
                            if pending and not decoded and written >= min(
                                self.max_member_bytes,
                                member.uncompressed_size,
                            ):
                                raise MammoMXRemoteError("ZIP_MEMBER_EXPANDED_SIZE_LIMIT_EXCEEDED")
                            if decompressor.unused_data:
                                raise MammoMXRemoteError("ZIP_MEMBER_DEFLATE_TRAILING_DATA")

                    if decompressor is not None:
                        write_chunk(decompressor.flush())
                        if (
                            not decompressor.eof
                            or decompressor.unconsumed_tail
                            or decompressor.unused_data
                        ):
                            raise MammoMXRemoteError("ZIP_MEMBER_DEFLATE_STREAM_INCOMPLETE")
                    output.flush()
                    os.fsync(output.fileno())
                transfer = remote_file.transfer_stats()
        except MammoMXRemoteError:
            destination.unlink(missing_ok=True)
            raise
        except (OSError, RuntimeError, struct.error, UnicodeError, zlib.error) as exc:
            destination.unlink(missing_ok=True)
            raise MammoMXRemoteError("ZIP_MEMBER_LOCAL_HEADER_OR_DECOMPRESSION_INVALID") from exc

        sha256 = digest.hexdigest()
        if written != member.uncompressed_size:
            destination.unlink(missing_ok=True)
            raise MammoMXRemoteError("ZIP_MEMBER_UNCOMPRESSED_SIZE_MISMATCH")
        if (crc & 0xFFFFFFFF) != member.crc32:
            destination.unlink(missing_ok=True)
            raise MammoMXRemoteError("ZIP_MEMBER_CRC32_MISMATCH")
        if expected_sha256 is not None and sha256 != expected_sha256:
            destination.unlink(missing_ok=True)
            raise MammoMXRemoteError("ZIP_MEMBER_SHA256_MISMATCH")
        return ExtractedMember(
            path=destination,
            sha256=sha256,
            byte_size=written,
            crc32=crc & 0xFFFFFFFF,
            transfer=transfer,
        )

    @contextmanager
    def acquire_member(
        self,
        *,
        archive: MammoMXArchiveSpec,
        member: MammoMXRemoteMember,
        asset_id: str,
        cache: BoundedAssetCache,
        expected_sha256: str | None = None,
    ) -> Iterator[CacheLease]:
        """Yield one lease; serialized scratch staging is bounded to one member per cache."""
        if not isinstance(asset_id, str) or not asset_id.strip() or len(asset_id) > 512:
            raise MammoMXRemoteError("OPAQUE_ASSET_ID_INVALID")

        opened = _open_cached_member_lease(cache, asset_id, expected_sha256)
        if opened is not None:
            manager, cached = opened
            try:
                yield cached
            finally:
                manager.__exit__(None, None, None)
            return

        stage_root = cache.root / "staging"
        if stage_root.is_symlink():
            raise MammoMXRemoteError("REMOTE_CACHE_STAGING_SYMLINK_REJECTED")
        stage_root.mkdir(parents=True, exist_ok=True)
        try:
            stage_root.resolve(strict=True).relative_to(cache.root)
        except (OSError, ValueError) as exc:
            raise MammoMXRemoteError("REMOTE_CACHE_STAGING_PATH_INVALID") from exc

        lease: CacheLease | None = None
        try:
            with _exclusive_staging_lock(stage_root / ".mammo-mx-provider.lock"):
                # Another process may have populated this asset while this process
                # waited for the single staging slot.
                _remove_stale_member_staging_files(stage_root)
                opened = _open_cached_member_lease(cache, asset_id, expected_sha256)
                if opened is not None:
                    cached_manager, cached = opened
                    lease = cached
                else:
                    descriptor, temporary_name = tempfile.mkstemp(
                        prefix="mammo-mx-member-",
                        suffix=".part",
                        dir=stage_root,
                    )
                    os.close(descriptor)
                    staged = Path(temporary_name)
                    staged.unlink(missing_ok=True)
                    try:
                        extracted = self._extract_member(
                            archive,
                            member,
                            staged,
                            expected_sha256=expected_sha256,
                        )
                        cache.record_downloaded_bytes(extracted.transfer.bytes_transferred)
                        lease = cache.put(
                            asset_id,
                            extracted.path,
                            expected_sha256=extracted.sha256,
                            pin=True,
                        )
                    finally:
                        staged.unlink(missing_ok=True)
            # The staging lock is released before the consumer runs. The cache lease
            # now prevents eviction of the verified content-addressed object.
            if lease is None:
                raise MammoMXRemoteError("CACHE_LEASE_NOT_CREATED")
            if opened is not None:
                try:
                    yield lease
                finally:
                    cached_manager.__exit__(None, None, None)
            else:
                yield lease
        finally:
            if opened is None and lease is not None and lease.lease_id is not None:
                cache.release_lease(lease.lease_id)

    def probe_archive(self, archive: MammoMXArchiveSpec) -> RangeObjectIdentity:
        """Operator preflight: confirm exact endpoint Range support without archive download."""
        with self.open_archive(archive) as remote_file:
            return remote_file.identity
