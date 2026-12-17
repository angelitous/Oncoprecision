from __future__ import annotations

import hashlib
import io
import json
import re
import warnings
import zipfile

import pytest

from oncoprecision.datasets.streaming_assets import BoundedAssetCache
from oncoprecision.datasets.zenodo_zip_ranges import (
    EXPECTED_ARCHIVE_MD5,
    HTTPRangeFile,
    RemoteArchive,
    ZenodoRangeError,
    _safe_member_name,
    resolve_remote_archive,
    stream_zip_member_to_cache,
)


class _FakeResponse:
    def __init__(self, body: bytes, start: int, total: int, etag: str = '"etag-v1"') -> None:
        self.body = body
        self.status = 206
        self.headers = {
            "Content-Range": f"bytes {start}-{start + len(body) - 1}/{total}",
            "ETag": etag,
        }

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def geturl(self) -> str:
        return "https://zenodo.org/archive.zip"

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self.body)
        result, self.body = self.body[:size], self.body[size:]
        return result


def _zip_bytes(member: str = "sample.dcm", payload: bytes = b"DICOM-pixel-payload") -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member, payload)
    return stream.getvalue()


def _archive(data: bytes) -> RemoteArchive:
    return RemoteArchive(
        filename="B0.zip",
        url="https://zenodo.org/api/records/17740027/files/B0.zip/content",
        size_bytes=len(data),
        md5=EXPECTED_ARCHIVE_MD5["B0.zip"],
        etag='"etag-v1"',
    )


def test_http_range_file_reads_and_seeks_with_bounded_blocks(monkeypatch):
    data = bytes(range(256)) * 1000
    requests = []

    def fake_urlopen(request, timeout):
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["Range"])
        start, end = map(int, match.groups())
        requests.append((start, end))
        return _FakeResponse(data[start:end + 1], start, len(data))

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen", fake_urlopen
    )
    with HTTPRangeFile(
        "https://zenodo.org/archive.zip",
        size_bytes=len(data),
        etag='"etag-v1"',
        block_bytes=64 * 1024,
        max_cached_bytes=64 * 1024,
    ) as remote:
        assert remote.read(11) == data[:11]
        assert remote.seek(130_000) == 130_000
        assert remote.read(17) == data[130_000:130_017]
        assert remote.seek(-9, 2) == len(data) - 9
        assert remote.read() == data[-9:]
        assert remote.transferred_bytes <= 3 * 64 * 1024
        assert len(requests) == 3


def test_http_range_rejects_server_that_ignores_range(monkeypatch):
    class FullResponse(_FakeResponse):
        def __init__(self):
            super().__init__(b"all", 0, 3)
            self.status = 200
            self.headers = {}

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen",
        lambda *_args, **_kwargs: FullResponse(),
    )
    remote = HTTPRangeFile("https://zenodo.org/archive.zip", size_bytes=3, block_bytes=65536,
                           max_cached_bytes=65536)
    with pytest.raises(ZenodoRangeError, match="HTTP_RANGE_NOT_HONORED"):
        remote.read(1)


def test_http_range_rejects_untrusted_origin():
    with pytest.raises(ZenodoRangeError, match="REMOTE_ARCHIVE_ORIGIN_NOT_ALLOWED"):
        HTTPRangeFile("https://example.com/archive.zip", size_bytes=100,
                      block_bytes=65536, max_cached_bytes=65536)


@pytest.mark.parametrize("name", [
    "../escape.dcm", "/absolute.dcm", "folder\\image.dcm", "C:/absolute.dcm",
    "",
])
def test_member_paths_are_rejected(name):
    with pytest.raises(ZenodoRangeError):
        _safe_member_name(name)


def test_safe_nested_dicom_member_path_is_preserved():
    assert _safe_member_name("cohort/subfolder/sample.dcm") == "cohort/subfolder/sample.dcm"


def test_selected_zip_member_is_streamed_verified_and_leased(monkeypatch, tmp_path):
    data = _zip_bytes(payload=b"clinical-image-bytes" * 100)
    calls = []

    def fake_urlopen(request, timeout):
        start, end = map(int, re.fullmatch(
            r"bytes=(\d+)-(\d+)", request.headers["Range"]
        ).groups())
        calls.append((start, end))
        return _FakeResponse(data[start:end + 1], start, len(data))

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen", fake_urlopen
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1_000_000)
    stage = tmp_path / "stage"
    receipt = stream_zip_member_to_cache(
        _archive(data), "sample.dcm", asset_id="mammo-mx:sample-1",
        cache=cache, staging_root=stage,
    )
    assert receipt.sha256 == hashlib.sha256(b"clinical-image-bytes" * 100).hexdigest()
    assert receipt.member_size_bytes == len(b"clinical-image-bytes" * 100)
    assert receipt.transferred_range_bytes == sum(end - start + 1 for start, end in calls)
    assert receipt.cache_lease.lease_id
    assert receipt.cache_lease.path.is_file()
    assert list(stage.iterdir()) == []
    with cache.acquire("mammo-mx:sample-1") as lease:
        assert lease.sha256 == receipt.sha256
        assert lease.path.read_bytes() == b"clinical-image-bytes" * 100
    cache.release_lease(receipt.cache_lease.lease_id)


def test_selected_zip_member_rejects_oversized_member_before_staging(monkeypatch, tmp_path):
    data = _zip_bytes(payload=b"x" * 1000)

    def fake_urlopen(request, timeout):
        start, end = map(int, re.fullmatch(
            r"bytes=(\d+)-(\d+)", request.headers["Range"]
        ).groups())
        return _FakeResponse(data[start:end + 1], start, len(data))

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen", fake_urlopen
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=128)
    stage = tmp_path / "stage"
    with pytest.raises(ZenodoRangeError, match="ZIP_MEMBER_EXCEEDS_CACHE_LIMIT"):
        stream_zip_member_to_cache(
            _archive(data), "sample.dcm", asset_id="oversized",
            cache=cache, staging_root=stage,
        )
    assert not stage.exists() or list(stage.iterdir()) == []
    assert cache.stats().used_bytes == 0


def test_selected_zip_member_rejects_unpinned_archive_identity(tmp_path):
    data = _zip_bytes()
    archive = RemoteArchive(
        filename="unknown.zip", url="https://zenodo.org/archive.zip",
        size_bytes=len(data), md5="0" * 32,
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)
    with pytest.raises(ZenodoRangeError, match="ARCHIVE_IDENTITY_OR_MD5_NOT_PINNED"):
        stream_zip_member_to_cache(
            archive, "sample.dcm", asset_id="unknown",
            cache=cache, staging_root=tmp_path / "stage",
        )


def test_duplicate_zip_members_are_rejected(monkeypatch, tmp_path):
    stream = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("sample.dcm", b"one")
            archive.writestr("sample.dcm", b"two")
    data = stream.getvalue()

    def fake_urlopen(request, timeout):
        start, end = map(int, re.fullmatch(
            r"bytes=(\d+)-(\d+)", request.headers["Range"]
        ).groups())
        return _FakeResponse(data[start:end + 1], start, len(data))

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen", fake_urlopen
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024)
    with pytest.raises(ZenodoRangeError, match="ZIP_MEMBER_MISSING_OR_DUPLICATE"):
        stream_zip_member_to_cache(
            _archive(data), "sample.dcm", asset_id="duplicate",
            cache=cache, staging_root=tmp_path / "stage",
        )


def test_corrupt_member_crc_is_rejected_and_stage_is_removed(monkeypatch, tmp_path):
    stored = io.BytesIO()
    with zipfile.ZipFile(stored, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("sample.dcm", b"crc-protected-payload" * 20)
    data = bytearray(stored.getvalue())
    with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
        info = archive.getinfo("sample.dcm")
        offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    data[offset + 5] ^= 0x20
    corrupted = bytes(data)

    def fake_urlopen(request, timeout):
        start, end = map(int, re.fullmatch(
            r"bytes=(\d+)-(\d+)", request.headers["Range"]
        ).groups())
        return _FakeResponse(corrupted[start:end + 1], start, len(corrupted))

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen", fake_urlopen
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
    stage = tmp_path / "stage"
    with pytest.raises(ZenodoRangeError, match="ZIP_ARCHIVE_OR_CRC_INVALID"):
        stream_zip_member_to_cache(
            _archive(corrupted), "sample.dcm", asset_id="crc-corrupt",
            cache=cache, staging_root=stage,
        )
    assert list(stage.iterdir()) == []
    assert cache.stats().used_bytes == 0


def test_resolve_remote_archive_pins_zenodo_record_and_checksum(monkeypatch):
    payload = {
        "id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "metadata": {"version": "1.0.0", "license": {"id": "cc-by-4.0"}},
        "files": [{
            "key": "B0.zip",
            "checksum": f"md5:{EXPECTED_ARCHIVE_MD5['B0.zip']}",
            "size": 123456,
            "links": {"content": "https://zenodo.org/api/records/17740027/files/B0.zip/content"},
        }],
    }

    class MetadataResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def geturl(self):
            return "https://zenodo.org/api/records/17740027"

        def read(self):
            return json.dumps(payload).encode()

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen",
        lambda *_args, **_kwargs: MetadataResponse(),
    )
    archive = resolve_remote_archive("B0.zip")
    assert archive.filename == "B0.zip"
    assert archive.size_bytes == 123456
    assert archive.md5 == EXPECTED_ARCHIVE_MD5["B0.zip"]
    assert archive.url.startswith("https://zenodo.org/")


def test_resolve_remote_archive_rejects_unpinned_record_version(monkeypatch):
    payload = {
        "id": 17740027,
        "doi": "10.5281/zenodo.17740027",
        "metadata": {"version": "9.9.9", "license": {"id": "cc-by-4.0"}},
        "files": [],
    }

    class MetadataResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def geturl(self):
            return "https://zenodo.org/api/records/17740027"

        def read(self):
            return json.dumps(payload).encode()

    monkeypatch.setattr(
        "oncoprecision.datasets.zenodo_zip_ranges.urllib.request.urlopen",
        lambda *_args, **_kwargs: MetadataResponse(),
    )
    with pytest.raises(ZenodoRangeError, match="ZENODO_RECORD_IDENTITY_VERSION_OR_LICENSE_MISMATCH"):
        resolve_remote_archive("B0.zip")
