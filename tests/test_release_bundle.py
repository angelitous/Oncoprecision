from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from oncoprecision.deployment.release_bundle import BUNDLE_FILES, build_release_bundle


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_release_bundle_is_hash_verifiable_and_excludes_patient_data(
    tmp_path: Path,
) -> None:
    wheel_dir = tmp_path / "dist"
    output_dir = tmp_path / "release"
    wheel_dir.mkdir()
    wheel_path = wheel_dir / "oncoprecision-0.1.0-py3-none-any.whl"
    wheel_path.write_bytes(b"synthetic-wheel-fixture")

    result = build_release_bundle(
        project_root=PROJECT_ROOT,
        wheel_dir=wheel_dir,
        output_dir=output_dir,
        channel="edge",
        commit="a" * 40,
    )

    assert result.archive_path.is_file()
    assert result.checksum_path.is_file()
    assert result.manifest_path.is_file()
    checksum_line = result.checksum_path.read_text(encoding="ascii").strip()
    expected_archive_hash = checksum_line.split()[0]
    actual_archive_hash = hashlib.sha256(result.archive_path.read_bytes()).hexdigest()
    assert actual_archive_hash == expected_archive_hash

    with zipfile.ZipFile(result.archive_path) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert "bundle-manifest.json" in names
        assert "DEPLOYMENT-QUICKSTART.txt" in names
        manifest = json.loads(archive.read("bundle-manifest.json"))
        assert manifest["product"] == "OncoPrecision"
        assert manifest["channel"] == "edge"
        assert manifest["git_commit"] == "a" * 40
        assert manifest["target"]["deployment_model"] == "local-first-hybrid"
        assert manifest["data_policy"]["patient_images_included"] is False
        assert manifest["data_policy"]["dicom_pixel_data_included"] is False
        assert {item["path"] for item in manifest["files"]} == {
            *BUNDLE_FILES,
            f"wheels/{wheel_path.name}",
        }

        for item in manifest["files"]:
            content = archive.read(item["path"])
            assert len(content) == item["size_bytes"]
            assert hashlib.sha256(content).hexdigest() == item["sha256"]

        assert not any(
            name.lower().endswith((".dcm", ".dicom", ".nii", ".nii.gz", ".zip.gpg"))
            for name in names
        )


def test_release_bundle_rejects_invalid_channel_and_ambiguous_wheels(
    tmp_path: Path,
) -> None:
    wheel_dir = tmp_path / "dist"
    wheel_dir.mkdir()
    (wheel_dir / "oncoprecision-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
    (wheel_dir / "oncoprecision-0.1.0-py3-none-win_amd64.whl").write_bytes(b"wheel")

    with pytest.raises(ValueError, match="channel"):
        build_release_bundle(
            project_root=PROJECT_ROOT,
            wheel_dir=wheel_dir,
            output_dir=tmp_path / "release",
            channel="production",
            commit="b" * 40,
        )

    with pytest.raises(ValueError, match="exactly one"):
        build_release_bundle(
            project_root=PROJECT_ROOT,
            wheel_dir=wheel_dir,
            output_dir=tmp_path / "release",
            channel="stable",
            commit="b" * 40,
        )
