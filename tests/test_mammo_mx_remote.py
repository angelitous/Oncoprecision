from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import io
import threading
import zipfile

import pytest

from oncoprecision.datasets.mammo_mx import (
    COHORT_ARCHIVES,
    EXPECTED_LICENSE,
    EXPECTED_SOURCE_MD5,
    EXPECTED_VERSION,
    RECORD_DOI,
    RECORD_ID,
)
from oncoprecision.datasets.mammo_mx_remote import (
    HttpRangeFile,
    MammoMXArchiveSpec,
    MammoMXRemoteError,
    MammoMXRemoteZipProvider,
    parse_mammo_mx_archive_specs,
    parse_mammo_mx_metadata_spec,
)
from oncoprecision.datasets.streaming_assets import BoundedAssetCache


IMAGE_ID = "123456_L_CC_B1_D1"


@dataclass
class ServerState:
    payload: bytes
    ignore_range: bool = False
    invalid_content_range: bool = False
    change_etag_after_first: bool = False
    omit_etag: bool = False
    weak_etag: bool = False
    omit_content_length: bool = False
    requests: list[tuple[str | None, str | None]] = field(default_factory=list)


def _zip_payload(*members: tuple[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members:
            archive.writestr(name, payload)
    return buffer.getvalue()


@pytest.fixture
def range_server():
    state = ServerState(
        payload=_zip_payload((f"{IMAGE_ID}.dcm", b"DICM-synthetic-pixel-payload"))
    )

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            range_header = self.headers.get("Range")
            if_range = self.headers.get("If-Range")
            state.requests.append((range_header, if_range))
            if state.ignore_range:
                self.send_response(200)
                self.send_header("Content-Length", str(len(state.payload)))
                self.send_header("ETag", '"synthetic-v1"')
                self.end_headers()
                return
            if not range_header or not range_header.startswith("bytes="):
                self.send_response(400)
                self.end_headers()
                return
            first, last = range_header.removeprefix("bytes=").split("-", 1)
            start, end = int(first), int(last)
            if start < 0 or end < start or end >= len(state.payload):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(state.payload)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = state.payload[start : end + 1]
            self.send_response(206)
            if state.invalid_content_range:
                content_range = f"bytes {start}-{end}/{len(state.payload) + 1}"
            else:
                content_range = f"bytes {start}-{end}/{len(state.payload)}"
            self.send_header("Content-Range", content_range)
            if not state.omit_content_length:
                self.send_header("Content-Length", str(len(payload)))
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            etag = '"synthetic-v2"' if state.change_etag_after_first and len(state.requests) > 1 else '"synthetic-v1"'
            if not state.omit_etag:
                self.send_header("ETag", f'W/{etag}' if state.weak_etag else etag)
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/B0.zip"
    try:
        yield state, url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _archive_spec(url: str, payload: bytes) -> MammoMXArchiveSpec:
    return MammoMXArchiveSpec(
        name="B0.zip",
        size_bytes=len(payload),
        published_md5=EXPECTED_SOURCE_MD5["B0.zip"],
        download_url=url,
    )


def _provider(**kwargs) -> MammoMXRemoteZipProvider:
    return MammoMXRemoteZipProvider(
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
        block_size=1024,
        range_cache_bytes=4096,
        **kwargs,
    )


def _record_payload_with_version(version: object) -> dict:
    entries = {
        "Metadata.csv": {
            "key": "Metadata.csv",
            "size": 1234,
            "checksum": f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}",
        }
    }
    for name in COHORT_ARCHIVES:
        entries[name] = {
            "key": name,
            "size": 1024 + len(name),
            "checksum": f"md5:{EXPECTED_SOURCE_MD5[name]}",
        }
    return {
        "id": RECORD_ID,
        "doi": RECORD_DOI,
        "metadata": {
            "version": version,
            "license": {"id": EXPECTED_LICENSE},
        },
        "files": {"enabled": True, "count": len(entries), "entries": entries},
    }


@pytest.mark.parametrize("version", [EXPECTED_VERSION, "v1.0.0", "v 1.0.0"])
def test_record_parsers_accept_only_equivalent_pinned_version_spellings(version):
    record = _record_payload_with_version(version)

    archive_specs = parse_mammo_mx_archive_specs(record)
    metadata_spec = parse_mammo_mx_metadata_spec(record)

    assert {spec.name for spec in archive_specs} == set(COHORT_ARCHIVES)
    assert metadata_spec.name == "Metadata.csv"
    assert metadata_spec.published_md5 == EXPECTED_SOURCE_MD5["Metadata.csv"]


@pytest.mark.parametrize("version", ["v1.0.1", "v 1.0.1", "2.0.0", " 1.0.0", 1.0, None])
def test_record_parsers_reject_unpinned_or_malformed_version_spellings(version):
    record = _record_payload_with_version(version)

    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_VERSION_MISMATCH"):
        parse_mammo_mx_archive_specs(record)
    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_VERSION_MISMATCH"):
        parse_mammo_mx_metadata_spec(record)


def test_record_parsers_accept_current_inveniordm_pids_and_rights_shape():
    record = _record_payload_with_version("v 1.0.0")
    record.pop("doi")
    record["pids"] = {
        "doi": {
            "identifier": RECORD_DOI,
            "provider": "datacite",
        }
    }
    record["metadata"].pop("license")
    record["metadata"]["rights"] = [{"id": EXPECTED_LICENSE}]

    archive_specs = parse_mammo_mx_archive_specs(record)
    metadata_spec = parse_mammo_mx_metadata_spec(record)

    assert {spec.name for spec in archive_specs} == set(COHORT_ARCHIVES)
    assert metadata_spec.name == "Metadata.csv"


@pytest.mark.parametrize(
    "pids",
    [
        {},
        {"doi": {"identifier": "10.5281/zenodo.99999999"}},
        {"doi": {"identifier": None}},
        {"doi": "10.5281/zenodo.17740027"},
    ],
)
def test_record_parsers_reject_missing_or_drifted_current_inveniordm_doi(pids):
    record = _record_payload_with_version("v 1.0.0")
    record.pop("doi")
    record["pids"] = pids
    record["metadata"].pop("license")
    record["metadata"]["rights"] = [{"id": EXPECTED_LICENSE}]

    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_DOI_MISMATCH"):
        parse_mammo_mx_archive_specs(record)
    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_DOI_MISMATCH"):
        parse_mammo_mx_metadata_spec(record)


@pytest.mark.parametrize(
    "rights",
    [
        [],
        [{"id": "cc-by-3.0"}],
        [{"title": {"en": "Creative Commons"}}],
        "cc-by-4.0",
    ],
)
def test_record_parsers_reject_missing_or_drifted_current_inveniordm_rights(rights):
    record = _record_payload_with_version("v 1.0.0")
    record.pop("doi")
    record["pids"] = {"doi": {"identifier": RECORD_DOI}}
    record["metadata"].pop("license")
    record["metadata"]["rights"] = rights

    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_LICENSE_MISMATCH"):
        parse_mammo_mx_archive_specs(record)
    with pytest.raises(MammoMXRemoteError, match="ZENODO_RECORD_LICENSE_MISMATCH"):
        parse_mammo_mx_metadata_spec(record)


def test_record_parser_accepts_current_inveniordm_files_entries_shape():
    entries = {
        "Metadata.csv": {
            "key": "Metadata.csv",
            "size": 1234,
            "checksum": f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}",
        }
    }
    for name in COHORT_ARCHIVES:
        entries[name] = {
            "key": name,
            "size": 1024 + len(name),
            "checksum": f"md5:{EXPECTED_SOURCE_MD5[name]}",
        }
    record = {
        "id": RECORD_ID,
        "doi": RECORD_DOI,
        "metadata": {
            "version": EXPECTED_VERSION,
            "license": {"id": EXPECTED_LICENSE},
        },
        "files": {"enabled": True, "count": len(entries), "entries": entries},
    }
    specs = parse_mammo_mx_archive_specs(record)
    assert {spec.name for spec in specs} == set(COHORT_ARCHIVES)
    assert all(spec.size_bytes > 0 for spec in specs)


def test_record_parser_rejects_published_checksum_drift():
    entries = {
        "Metadata.csv": {
            "key": "Metadata.csv",
            "size": 1234,
            "checksum": f"md5:{EXPECTED_SOURCE_MD5['Metadata.csv']}",
        }
    }
    for name in COHORT_ARCHIVES:
        entries[name] = {
            "key": name,
            "size": 1024,
            "checksum": f"md5:{'0' * 32}",
        }
    record = {
        "id": RECORD_ID,
        "doi": RECORD_DOI,
        "metadata": {
            "version": EXPECTED_VERSION,
            "license": {"id": EXPECTED_LICENSE},
        },
        "files": {"entries": entries},
    }
    with pytest.raises(MammoMXRemoteError, match="ZENODO_ARCHIVE_CHECKSUM_DRIFT"):
        parse_mammo_mx_archive_specs(record)


def test_range_reader_requires_206_and_pins_strong_etag(range_server):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    with HttpRangeFile(
        spec,
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
        block_size=1024,
        max_cached_bytes=2048,
    ) as remote:
        assert remote.identity.size_bytes == len(state.payload)
        assert remote.identity.etag == '"synthetic-v1"'
        assert remote.seek(0) == 0
        assert remote.read(4) == state.payload[:4]
        assert remote.range_requests >= 2
        assert all(item[0] is not None for item in state.requests)


@pytest.mark.parametrize(
    ("omit_etag", "weak_etag", "omit_content_length"),
    [
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (True, False, True),
    ],
)
def test_range_reader_accepts_valid_206_without_optional_range_headers(
    range_server,
    omit_etag,
    weak_etag,
    omit_content_length,
):
    state, url = range_server
    state.omit_etag = omit_etag
    state.weak_etag = weak_etag
    state.omit_content_length = omit_content_length
    spec = _archive_spec(url, state.payload)

    with HttpRangeFile(
        spec,
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
        block_size=1024,
        max_cached_bytes=2048,
    ) as remote:
        assert remote.identity.size_bytes == len(state.payload)
        if omit_etag or weak_etag:
            assert remote.identity.etag is None
            assert remote.identity.validator_mode == "ZENODO_PINNED_MD5_AND_SIZE"
            assert all(item[1] is None for item in state.requests)
        else:
            assert remote.identity.etag == '"synthetic-v1"'
            assert remote.identity.validator_mode == "HTTP_STRONG_ETAG"
        assert remote.read(4) == state.payload[:4]
        assert remote.range_requests >= 2


def test_provider_indexes_and_extracts_member_without_strong_etag(
    tmp_path,
    range_server,
):
    state, url = range_server
    state.omit_etag = True
    state.omit_content_length = True
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]

    assert member.archive_etag is None
    assert member.archive_validator_mode == "ZENODO_PINNED_MD5_AND_SIZE"
    assert member.archive_published_md5 == EXPECTED_SOURCE_MD5["B0.zip"]

    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-md5-pinned-member",
        cache=cache,
    ) as lease:
        assert lease.path.read_bytes() == b"DICM-synthetic-pixel-payload"
        assert lease.sha256 == hashlib.sha256(
            b"DICM-synthetic-pixel-payload"
        ).hexdigest()


def test_range_reader_blocks_full_body_fallback_without_consuming_it(range_server):
    state, url = range_server
    state.ignore_range = True
    remote = HttpRangeFile(
        _archive_spec(url, state.payload),
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
    )
    with pytest.raises(MammoMXRemoteError, match="RANGE_IGNORED_FULL_BODY_BLOCKED"):
        remote.probe()
    assert remote.bytes_transferred == 0
    remote.close()


def test_range_reader_rejects_content_range_total_mismatch(range_server):
    state, url = range_server
    state.invalid_content_range = True
    remote = HttpRangeFile(
        _archive_spec(url, state.payload),
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
    )
    with pytest.raises(MammoMXRemoteError, match="RANGE_OBJECT_SIZE_DRIFT"):
        remote.probe()
    remote.close()


def test_range_reader_rejects_etag_drift_between_ranges(range_server):
    state, url = range_server
    padding = b"".join(
        hashlib.sha256(f"padding-{index}".encode()).digest()
        for index in range(128)
    )
    state.payload = _zip_payload(
        (f"{IMAGE_ID}.dcm", b"DICM-synthetic-pixel-payload"),
        ("padding.bin", padding),
    )
    state.change_etag_after_first = True
    remote = HttpRangeFile(
        _archive_spec(url, state.payload),
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
        block_size=1024,
        max_cached_bytes=1024,
    )
    remote.probe()
    # The object is small enough to fit in one block. Seeking to the last byte
    # still requires another request only if the first block was not populated.
    remote.seek(1024)
    with pytest.raises(MammoMXRemoteError, match="RANGE_ETAG_DRIFT"):
        remote.read(1)
    remote.close()


def test_range_reader_rejects_unbounded_large_read(range_server):
    state, url = range_server
    payload = state.payload + (b"x" * 2048)
    state.payload = payload
    remote = HttpRangeFile(
        _archive_spec(url, payload),
        allowed_hosts=("127.0.0.1",),
        allow_insecure_http=True,
        max_single_read_bytes=1024,
    )
    remote.probe()
    with pytest.raises(MammoMXRemoteError, match="RANGE_UNBOUNDED_READ_BLOCKED"):
        remote.read()
    remote.close()


def test_provider_indexes_one_member_without_downloading_archive(range_server):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    index = provider.build_archive_index(spec)
    assert set(index) == {IMAGE_ID}
    member = index[IMAGE_ID]
    assert member.uncompressed_size == len(b"DICM-synthetic-pixel-payload")
    # The index requires the EOCD and central-directory ranges, not a full-object GET.
    assert all(item[0] is not None for item in state.requests)


def test_provider_rejects_duplicate_image_id_members(range_server):
    state, url = range_server
    state.payload = _zip_payload(
        (f"{IMAGE_ID}.dcm", b"first"),
        (f"nested/{IMAGE_ID}.dcm", b"second"),
    )
    provider = _provider()
    with pytest.raises(MammoMXRemoteError, match="ZIP_DUPLICATE_IMAGE_ID_MEMBER"):
        provider.build_archive_index(_archive_spec(url, state.payload))


def test_provider_rejects_path_traversal_member(range_server):
    state, url = range_server
    state.payload = _zip_payload((f"../{IMAGE_ID}.dcm", b"bad"))
    provider = _provider()
    with pytest.raises(MammoMXRemoteError, match="ZIP_MEMBER_PATH_INVALID"):
        provider.build_archive_index(_archive_spec(url, state.payload))


def test_provider_member_cache_hit_reuses_verified_content_and_lease(tmp_path, range_server):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)

    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-opaque-image-reference",
        cache=cache,
    ) as lease:
        assert lease.path.read_bytes() == b"DICM-synthetic-pixel-payload"
        first_sha256 = lease.sha256
        assert lease.lease_id is not None
    requests_after_first_fetch = len(state.requests)

    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-opaque-image-reference",
        cache=cache,
    ) as cached:
        assert cached.sha256 == first_sha256
        assert cached.path.read_bytes() == b"DICM-synthetic-pixel-payload"
    assert len(state.requests) == requests_after_first_fetch


def test_provider_recovers_stale_staging_file_before_member_acquisition(range_server, tmp_path):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
    stage_root = cache.root / "staging"
    stage_root.mkdir()
    stale = stage_root / "mammo-mx-member-crashed-worker.part"
    stale.write_bytes(b"partial-member")

    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-opaque-image-reference",
        cache=cache,
    ) as lease:
        assert lease.path.read_bytes() == b"DICM-synthetic-pixel-payload"
        assert not stale.exists()
        assert lease.lease_id is not None

    assert not list(stage_root.glob("mammo-mx-member-*.part"))
    assert (stage_root / ".mammo-mx-provider.lock").is_file()


def test_provider_checks_optional_expected_member_sha256(range_server, tmp_path):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)

    with pytest.raises(MammoMXRemoteError, match="ZIP_MEMBER_SHA256_MISMATCH"):
        with provider.acquire_member(
            archive=spec,
            member=member,
            asset_id="synthetic-opaque-image-reference",
            cache=cache,
            expected_sha256="0" * 64,
        ):
            pytest.fail("The invalid expected hash must block before the lease is yielded")
    assert not cache.contains("synthetic-opaque-image-reference")


def test_provider_rejects_archive_validator_drift_after_index(range_server, tmp_path):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    state.change_etag_after_first = True
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)

    with pytest.raises(MammoMXRemoteError, match="RANGE_ETAG_DOES_NOT_MATCH_PINNED_VALUE"):
        with provider.acquire_member(
            archive=spec,
            member=member,
            asset_id="synthetic-opaque-image-reference",
            cache=cache,
        ):
            pytest.fail("Changed archive validator must block before processing")
    assert not cache.contains("synthetic-opaque-image-reference")


def test_remote_provider_rejects_untrusted_archive_host(range_server):
    state, url = range_server
    spec = _archive_spec(url, state.payload)
    with pytest.raises(MammoMXRemoteError, match="HTTPS_REQUIRED_FOR_ARCHIVE_TRANSPORT"):
        HttpRangeFile(spec)

def test_provider_retrieves_member_without_rereading_the_central_directory(
    tmp_path,
    range_server,
):
    state, url = range_server
    padding = tuple(
        (f"padding/{index:04d}.bin", b"x" * 32)
        for index in range(400)
    )
    state.payload = _zip_payload(
        (f"{IMAGE_ID}.dcm", b"DICM-member-only-payload"),
        *padding,
    )
    with zipfile.ZipFile(io.BytesIO(state.payload), "r") as archive:
        central_directory_offset = archive.start_dir
    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    state.requests.clear()
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)

    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-member-only-range-asset",
        cache=cache,
    ) as lease:
        assert lease.path.read_bytes() == b"DICM-member-only-payload"
        assert lease.lease_id is not None

    requested_bytes = 0
    for range_header, _if_range in state.requests:
        assert range_header is not None
        first, last = range_header.removeprefix("bytes=").split("-", 1)
        start_byte, end_byte = int(first), int(last)
        requested_bytes += end_byte - start_byte + 1
        assert end_byte < central_directory_offset
    assert requested_bytes < len(state.payload) // 4

def test_provider_rejects_local_header_name_mismatch_after_central_directory_index(
    tmp_path,
    range_server,
):
    state, url = range_server
    state.payload = _zip_payload(
        (f"{IMAGE_ID}.dcm", b"DICM-member-name-mismatch")
    )
    local_header = bytearray(state.payload)
    (
        signature,
        _version_needed,
        _flags,
        _method,
        _modified_time,
        _modified_date,
        _crc,
        _compressed_size,
        _uncompressed_size,
        filename_length,
        _extra_length,
    ) = __import__("struct").unpack("<IHHHHHIIIHH", local_header[:30])
    assert signature == 0x04034B50
    filename_start = 30
    filename = bytes(local_header[filename_start : filename_start + filename_length])
    assert filename == f"{IMAGE_ID}.dcm".encode("ascii")
    local_header[filename_start] ^= 0x01
    state.payload = bytes(local_header)

    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)

    with pytest.raises(
        MammoMXRemoteError,
        match="ZIP_MEMBER_LOCAL_FILENAME_MISMATCH",
    ):
        with provider.acquire_member(
            archive=spec,
            member=member,
            asset_id="synthetic-local-header-mismatch",
            cache=cache,
        ):
            pytest.fail("A central-directory/local-header name mismatch must be blocked")
    assert not cache.contains("synthetic-local-header-mismatch")

def test_provider_accepts_force_zip64_local_header_sizes(tmp_path, range_server):
    state, url = range_server
    buffer = io.BytesIO()
    payload = b"DICM-force-zip64-member-payload"
    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        allowZip64=True,
    ) as archive:
        with archive.open(f"{IMAGE_ID}.dcm", "w", force_zip64=True) as output:
            output.write(payload)
    state.payload = buffer.getvalue()

    spec = _archive_spec(url, state.payload)
    provider = _provider()
    member = provider.build_archive_index(spec)[IMAGE_ID]
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
    with provider.acquire_member(
        archive=spec,
        member=member,
        asset_id="synthetic-force-zip64-asset",
        cache=cache,
    ) as lease:
        assert lease.path.read_bytes() == payload
        assert lease.sha256 == hashlib.sha256(payload).hexdigest()
