from __future__ import annotations

import hashlib
import io
import json
import struct
import zipfile

import pytest

from oncoprecision.datasets.mammo_mx_remote import (
    HTTPResponse,
    MammoMXRelease,
    MammoMXRemoteError,
    MammoMXRemoteZipProvider,
)
from oncoprecision.datasets.streaming_assets import (
    BoundedAssetCache,
    StreamingAssetError,
)

IMAGE_ID = "000123_L_CC_B0_D1"
DICOM_BYTES = b"synthetic-dicom-payload-for-range-provider"


def _metadata_bytes(image_id: str = IMAGE_ID) -> bytes:
    value = (
        "ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n"
        f"{image_id},L,CC,B0,D1,45,2,2\n"
    )
    return value.encode("utf-8")


def _zip_bytes(image_id: str = IMAGE_ID, payload: bytes = DICOM_BYTES) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"Mammo-MX_dataset/{image_id}.dcm", payload)
    return output.getvalue()


def _corrupt_member_payload(archive_bytes: bytes, image_id: str = IMAGE_ID) -> bytes:
    data = bytearray(archive_bytes)
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
        info = archive.getinfo(f"Mammo-MX_dataset/{image_id}.dcm")
    name_length, extra_length = struct.unpack_from(
        "<HH", data, info.header_offset + 26
    )
    data_offset = info.header_offset + 30 + name_length + extra_length
    data[data_offset] ^= 0x01
    return bytes(data)


class FakeZenodoTransport:
    def __init__(
        self,
        archive_bytes: bytes,
        metadata_bytes: bytes,
        *,
        range_mode: str = "valid",
    ) -> None:
        self.archive_bytes = archive_bytes
        self.metadata_bytes = metadata_bytes
        self.range_mode = range_mode
        self.archive_url = (
            "https://zenodo.org/records/17740027/files/B0.zip?download=1"
        )
        self.metadata_url = (
            "https://zenodo.org/records/17740027/files/Metadata.csv?download=1"
        )
        self.api_url = "https://zenodo.org/api/records/17740027"
        self.archive_md5 = hashlib.md5(archive_bytes).hexdigest()
        self.metadata_md5 = hashlib.md5(metadata_bytes).hexdigest()
        self.range_calls = 0

    def __call__(
        self,
        url: str,
        headers: dict[str, str],
        _timeout: float,
    ) -> HTTPResponse:
        if url == self.api_url:
            payload = {
                "id": 17740027,
                "doi": "10.5281/zenodo.17740027",
                "metadata": {
                    "doi": "10.5281/zenodo.17740027",
                    "version": "1.0.0",
                    "license": {"id": "cc-by-4.0"},
                },
                "files": [
                    {
                        "key": "B0.zip",
                        "checksum": f"md5:{self.archive_md5}",
                        "size": len(self.archive_bytes),
                    },
                    {
                        "key": "Metadata.csv",
                        "checksum": f"md5:{self.metadata_md5}",
                        "size": len(self.metadata_bytes),
                    },
                ],
            }
            return HTTPResponse(
                200, {}, url, json.dumps(payload).encode("utf-8")
            )
        if url == self.metadata_url:
            return HTTPResponse(200, {}, url, self.metadata_bytes)
        if url != self.archive_url:
            return HTTPResponse(404, {}, url, b"")

        range_header = headers.get("Range")
        if not range_header:
            return HTTPResponse(200, {}, url, self.archive_bytes)
        self.range_calls += 1
        if self.range_mode == "ignore":
            return HTTPResponse(
                200,
                {"Content-Length": str(len(self.archive_bytes))},
                url,
                b"",
            )
        start_text, end_text = range_header.removeprefix("bytes=").split("-", 1)
        start, end = int(start_text), int(end_text)
        body = self.archive_bytes[start : end + 1]
        content_range = f"bytes {start}-{end}/{len(self.archive_bytes)}"
        etag = '"stable-archive-v1"'
        if self.range_mode == "bad-content-range":
            content_range = (
                f"bytes {start + 1}-{end}/{len(self.archive_bytes)}"
            )
        if self.range_mode == "etag-drift" and self.range_calls > 1:
            etag = '"changed-archive-v2"'
        return HTTPResponse(
            206,
            {
                "Content-Range": content_range,
                "Content-Length": str(len(body)),
                "ETag": etag,
                "Accept-Ranges": "bytes",
            },
            url,
            body,
        )


def _provider(
    tmp_path,
    *,
    range_mode: str = "valid",
    archive_bytes: bytes | None = None,
    metadata_bytes: bytes | None = None,
    max_bytes: int = 1024 * 1024,
):
    archive_payload = archive_bytes if archive_bytes is not None else _zip_bytes()
    metadata_payload = (
        metadata_bytes if metadata_bytes is not None else _metadata_bytes()
    )
    fake = FakeZenodoTransport(
        archive_payload,
        metadata_payload,
        range_mode=range_mode,
    )
    release = MammoMXRelease(
        expected_files={
            "B0.zip": fake.archive_md5,
            "Metadata.csv": fake.metadata_md5,
        }
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=max_bytes)
    provider = MammoMXRemoteZipProvider(
        cache=cache,
        data_root=tmp_path / "data",
        staging_root=tmp_path / "staging",
        release=release,
        transport=fake,
        range_block_size=4096,
        range_cache_bytes=8192,
    )
    return provider, cache, fake


def test_remote_member_is_cached_with_sha256_and_active_lease(tmp_path):
    provider, cache, _ = _provider(tmp_path)
    try:
        report = provider.initialize()
        assert report["raw_archives_downloaded"] == 0
        assert report["member_count"] == 1
        assert report["member_index_persisted"] is False

        with provider.open_image(IMAGE_ID) as image:
            assert image.path.read_bytes() == DICOM_BYTES
            assert image.source_sha256 == hashlib.sha256(DICOM_BYTES).hexdigest()
            assert image.cache_hit is False
            with pytest.raises(StreamingAssetError, match="ACTIVE_LEASE"):
                cache.evict_asset(image.metadata.asset_id)

        with provider.open_image(IMAGE_ID) as cached:
            assert cached.cache_hit is True
            assert cached.path.read_bytes() == DICOM_BYTES

        stats = cache.stats()
        assert stats.cache_misses == 1
        assert stats.cache_hits == 1
        assert stats.used_bytes == len(DICOM_BYTES)
        assert stats.active_leases == 0
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("mode", "error"),
    [
        ("ignore", "RANGE_NOT_HONORED"),
        ("bad-content-range", "CONTENT_RANGE_INVALID"),
        ("etag-drift", "REMOTE_ENTITY_VALIDATOR_CHANGED"),
    ],
)
def test_range_transport_fails_closed(tmp_path, mode, error):
    provider, _, _ = _provider(tmp_path, range_mode=mode)
    try:
        with pytest.raises(MammoMXRemoteError, match=error):
            provider.initialize()
    finally:
        provider.close()


def test_zip_member_crc_failure_never_enters_cache(tmp_path):
    archive = _corrupt_member_payload(_zip_bytes())
    provider, cache, _ = _provider(tmp_path, archive_bytes=archive)
    try:
        provider.initialize()
        with pytest.raises(MammoMXRemoteError, match="CRC_OR_DECOMPRESSION"):
            with provider.open_image(IMAGE_ID):
                pass
        assert cache.stats().used_bytes == 0
        assert not list((tmp_path / "staging").glob("*.dcm"))
    finally:
        provider.close()


def test_unknown_dicom_member_blocks_release_index(tmp_path):
    archive = _zip_bytes(image_id="000999_R_MLO_B4_D2")
    provider, _, _ = _provider(tmp_path, archive_bytes=archive)
    try:
        with pytest.raises(MammoMXRemoteError, match="WITHOUT_METADATA_ROW"):
            provider.initialize()
    finally:
        provider.close()


def test_missing_dicom_member_blocks_release_index(tmp_path):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Mammo-MX_dataset/not-a-dicom.txt", b"not a DICOM")
    provider, _, _ = _provider(tmp_path, archive_bytes=output.getvalue())
    try:
        with pytest.raises(MammoMXRemoteError, match="COVERAGE_INCOMPLETE"):
            provider.initialize()
    finally:
        provider.close()


def test_member_larger_than_cache_is_rejected_before_extraction(tmp_path):
    provider, cache, _ = _provider(
        tmp_path,
        archive_bytes=_zip_bytes(payload=b"x" * 4096),
        max_bytes=1024,
    )
    try:
        provider.initialize()
        with pytest.raises(MammoMXRemoteError, match="EXCEEDS_BOUNDED_CACHE"):
            with provider.open_image(IMAGE_ID):
                pass
        assert cache.stats().used_bytes == 0
    finally:
        provider.close()


def test_metadata_labels_must_match_image_id(tmp_path):
    bad_metadata = _metadata_bytes().replace(
        b",L,CC,B0,D1,",
        b",R,CC,B0,D1,",
    )
    provider, _, _ = _provider(tmp_path, metadata_bytes=bad_metadata)
    try:
        with pytest.raises(
            MammoMXRemoteError,
            match="FILENAME_LABEL_MISMATCH",
        ):
            provider.initialize()
    finally:
        provider.close()


def test_metadata_image_ids_are_kept_out_of_cache_asset_key(tmp_path):
    provider, _, _ = _provider(tmp_path)
    try:
        provider.initialize()
        metadata = provider.images[IMAGE_ID]
        assert metadata.image_id == IMAGE_ID
        assert IMAGE_ID not in metadata.asset_id
        assert metadata.asset_id.startswith("mammo-mx:sha256:")
        assert not (tmp_path / "data" / "member-index.json").exists()
    finally:
        provider.close()


def test_remote_redirect_outside_allowlist_is_rejected(tmp_path):
    archive = _zip_bytes()
    metadata = _metadata_bytes()
    fake = FakeZenodoTransport(archive, metadata)

    def transport(url, headers, timeout):
        response = fake(url, headers, timeout)
        if url == fake.archive_url:
            return HTTPResponse(
                response.status,
                response.headers,
                "https://untrusted.example/archive.zip",
                response.body,
            )
        return response

    release = MammoMXRelease(
        expected_files={
            "B0.zip": fake.archive_md5,
            "Metadata.csv": fake.metadata_md5,
        }
    )
    cache = BoundedAssetCache(tmp_path / "cache", max_bytes=1024 * 1024)
    provider = MammoMXRemoteZipProvider(
        cache=cache,
        data_root=tmp_path / "data",
        release=release,
        transport=transport,
    )
    try:
        with pytest.raises(MammoMXRemoteError, match="NOT_ALLOWLISTED"):
            provider.initialize()
    finally:
        provider.close()
