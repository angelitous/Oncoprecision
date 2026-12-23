from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from oncoprecision.datasets import remote_audit_cli as _CLI

from oncoprecision.datasets.mammo_mx import COHORT_ARCHIVES, EXPECTED_SOURCE_MD5
from oncoprecision.datasets.mammo_mx_remote import MammoMXArchiveSpec, MammoMXRemoteError


def _archives():
    result = []
    for index, name in enumerate(sorted(COHORT_ARCHIVES)):
        result.append(
            MammoMXArchiveSpec(
                name=name,
                size_bytes=100_000 + index,
                published_md5=EXPECTED_SOURCE_MD5[name],
                download_url=f"https://zenodo.org/records/17740027/files/{name}?download=1",
            )
        )
    return tuple(result)


class FakeProvider:
    def __init__(self, *, fail_archive=None, validator_mode="HTTP_STRONG_ETAG"):
        self.fail_archive = fail_archive
        self.validator_mode = validator_mode
        self.probed = []
        self.index_calls = 0

    def probe_archive(self, archive):
        self.probed.append(archive.name)
        if archive.name == self.fail_archive:
            raise MammoMXRemoteError("HTTP_RANGE_CAPABILITY_NOT_SUPPORTED")
        return SimpleNamespace(
            size_bytes=archive.size_bytes,
            host="zenodo.org",
            etag=(
                f'"etag-{archive.name}"'
                if self.validator_mode == "HTTP_STRONG_ETAG"
                else None
            ),
            validator_mode=self.validator_mode,
        )

    def build_release_index(self, archives):
        self.index_calls += 1
        assert {item.name for item in archives} == set(COHORT_ARCHIVES)
        return {"one-synthetic-member": object()}


def _patch_preflight(monkeypatch, provider):
    archives = _archives()
    metadata_bytes = b"ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n"
    metadata_sha256 = hashlib.sha256(metadata_bytes).hexdigest()
    monkeypatch.setattr(_CLI, "MammoMXRemoteZipProvider", lambda **_kwargs: provider)
    monkeypatch.setattr(_CLI, "load_mammo_mx_archive_specs", lambda **_kwargs: archives)
    monkeypatch.setattr(
        _CLI,
        "load_mammo_mx_metadata_spec",
        lambda **_kwargs: SimpleNamespace(name="Metadata.csv", size_bytes=len(metadata_bytes)),
    )
    monkeypatch.setattr(
        _CLI,
        "download_mammo_mx_metadata_csv",
        lambda *_args, **_kwargs: (metadata_bytes, metadata_sha256),
    )
    return archives, metadata_bytes, metadata_sha256


def test_default_command_is_preflight_only_and_never_indexes_or_retrieves_dicom(
    monkeypatch,
    capsys,
):
    provider = FakeProvider()
    _patch_preflight(monkeypatch, provider)
    catalog_ctor = Mock(side_effect=AssertionError("catalog must not be created during preflight"))
    monkeypatch.setattr(_CLI, "MammoMXRemoteCatalog", catalog_ctor)
    audit = Mock(side_effect=AssertionError("audit must not run during preflight"))
    monkeypatch.setattr(_CLI, "audit_mammo_mx_remote", audit)

    status = _CLI.main([])
    report = json.loads(capsys.readouterr().out)

    assert status == 0
    assert report["status"] == "PASS"
    assert report["operation"] == "METADATA_CSV_PLUS_ONE_BYTE_HTTP_RANGE_PREFLIGHT"
    assert report["archives_probed"] == 13
    assert report["metadata_csv_bytes_downloaded"] > 0
    assert report["full_archive_downloaded"] is False
    assert report["member_index_built"] is False
    assert report["dicom_members_retrieved"] == 0
    assert len(provider.probed) == 13
    assert provider.index_calls == 0
    catalog_ctor.assert_not_called()
    audit.assert_not_called()


def test_preflight_accepts_checksum_pinned_validator_without_strong_etag(
    monkeypatch,
    capsys,
):
    provider = FakeProvider(validator_mode="ZENODO_PINNED_MD5_AND_SIZE")
    _patch_preflight(monkeypatch, provider)

    status = _CLI.main([])
    report = json.loads(capsys.readouterr().out)

    assert status == 0
    assert report["status"] == "PASS"
    assert report["archives_probed"] == 13
    assert all(
        item["range_validator_mode"] == "ZENODO_PINNED_MD5_AND_SIZE"
        for item in report["archive_results"]
    )
    assert all(item["strong_etag_sha256"] is None for item in report["archive_results"])
    assert all(item["published_md5_sha256"] for item in report["archive_results"])


def test_range_probe_failure_blocks_before_zip_member_indexing_or_audit(
    monkeypatch,
    capsys,
    tmp_path,
):
    provider = FakeProvider(fail_archive=sorted(COHORT_ARCHIVES)[0])
    _patch_preflight(monkeypatch, provider)
    monkeypatch.setattr(
        _CLI,
        "_load_dataset_record",
        lambda _path: SimpleNamespace(),
    )
    monkeypatch.setattr(_CLI, "_load_identity_key", lambda _path: b"k" * 32)
    monkeypatch.setattr(
        _CLI,
        "_external_path",
        lambda value, *_args, directory=False, **_kwargs: Path(value),
    )
    audit = Mock(side_effect=AssertionError("audit must not run after failed preflight"))
    monkeypatch.setattr(_CLI, "audit_mammo_mx_remote", audit)

    status = _CLI.main(
        [
            "--execute-audit",
            "--dataset-record", str(tmp_path / "dataset.json"),
            "--identity-key-file", str(tmp_path / "identity.key"),
            "--identity-key-version", "test-v1",
            "--catalog-db", str(tmp_path / "catalog.sqlite3"),
            "--cache-root", str(tmp_path / "cache"),
            "--journal-db", str(tmp_path / "journal.sqlite3"),
            "--output-dir", str(tmp_path / "output"),
        ]
    )
    report = json.loads(capsys.readouterr().out)

    assert status == 2
    assert report["status"] == "BLOCKED"
    assert provider.index_calls == 0
    audit.assert_not_called()


def test_execute_audit_requires_explicit_flag_for_execution_paths(capsys):
    with pytest.raises(SystemExit) as error:
        _CLI.main(["--dataset-record", "dataset.json"])
    assert error.value.code == 2
    assert "accepted only together with --execute-audit" in capsys.readouterr().err


def test_bounded_execution_uses_external_protected_inputs_and_passes_image_limit(
    monkeypatch,
    tmp_path,
):
    provider = FakeProvider()
    archives, metadata_bytes, metadata_sha256 = _patch_preflight(monkeypatch, provider)
    record = SimpleNamespace()
    key = b"i" * 32
    monkeypatch.setattr(_CLI, "_load_dataset_record", lambda _path: record)
    monkeypatch.setattr(_CLI, "_load_identity_key", lambda _path: key)

    catalog_summary = {"catalog_sha256": hashlib.sha256(b"catalog").hexdigest()}

    class FakeCatalog:
        def __init__(self, path):
            self.path = path

        def build_release(self, **kwargs):
            assert kwargs["metadata_csv_bytes"] == metadata_bytes
            assert kwargs["dataset_record"] is record
            assert kwargs["identity_key"] == key
            assert kwargs["identity_key_version"] == "test-v1"
            assert kwargs["expected_metadata_sha256"] == metadata_sha256
            return catalog_summary

    class FakeCache:
        def __init__(self, root, *, max_bytes):
            self.root = root
            self.max_bytes = max_bytes

    audit_result = {
        "status": "PARTIAL",
        "run_id": "remote-audit-run",
        "completed_image_count": 7,
        "expected_image_count": 13659,
        "remaining_image_count": 13652,
        "newly_completed_image_count": 7,
        "training_eligible": False,
    }
    audit = Mock(return_value=audit_result)
    monkeypatch.setattr(_CLI, "MammoMXRemoteCatalog", FakeCatalog)
    monkeypatch.setattr(_CLI, "BoundedAssetCache", FakeCache)
    monkeypatch.setattr(_CLI, "audit_mammo_mx_remote", audit)

    args = SimpleNamespace(
        dataset_record=tmp_path / "dataset.json",
        identity_key_file=tmp_path / "identity.key",
        identity_key_version="test-v1",
        catalog_db=tmp_path / "catalog.sqlite3",
        cache_root=tmp_path / "cache",
        cache_max_bytes=1024 * 1024,
        journal_db=tmp_path / "journal.sqlite3",
        output_dir=tmp_path / "output",
        max_images_per_invocation=7,
    )
    report = _CLI.execute_bounded_audit(
        args=args,
        archive_specs=archives,
        metadata_bytes=metadata_bytes,
        metadata_sha256=metadata_sha256,
        provider=provider,
    )

    audit.assert_called_once()
    call = audit.call_args.kwargs
    assert call["dataset_record"] is record
    assert call["identity_key"] == key
    assert call["max_images_per_invocation"] == 7
    assert call["members_by_image_id"] == {"one-synthetic-member": call["members_by_image_id"]["one-synthetic-member"]}
    assert call["catalog"].__class__ is FakeCatalog
    assert report["status"] == "PARTIAL"
    assert report["newly_completed_image_count"] == 7
    assert report["full_archive_downloaded"] is False
    assert report["whole_archive_md5_verified"] is False


@pytest.mark.skipif(os.name == "nt", reason="Portable Python cannot verify Windows DACLs.")
def test_identity_key_loader_rejects_group_and_other_file_permissions(tmp_path):
    key_path = tmp_path / "identity.key"
    key_path.write_bytes(b"protected-identity-key-material-32-bytes")
    key_path.chmod(0o644)
    with pytest.raises(
        _CLI.RemoteAuditCommandError,
        match="IDENTITY_KEY_FILE_PERMISSIONS_TOO_BROAD",
    ):
        _CLI._load_identity_key(key_path)

    key_path.chmod(0o600)
    assert _CLI._load_identity_key(key_path) == b"protected-identity-key-material-32-bytes"


def test_execute_audit_missing_paths_blocks_before_network_preflight(monkeypatch, capsys):
    preflight = Mock(side_effect=AssertionError("network preflight must not run with invalid options"))
    monkeypatch.setattr(_CLI, "load_mammo_mx_archive_specs", preflight)

    with pytest.raises(SystemExit) as error:
        _CLI.main(["--execute-audit"])

    assert error.value.code == 2
    assert "--dataset-record" in capsys.readouterr().err
    preflight.assert_not_called()


def test_operator_command_discovers_source_checkout_root():
    root = _CLI._discover_project_root()
    expected = Path(__file__).resolve().parents[1]
    assert root == expected
    assert (root / "pyproject.toml").is_file()
    assert (root / "src" / "oncoprecision").is_dir()


def test_operator_command_fails_closed_if_checkout_root_cannot_be_discovered(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(_CLI, "_PROJECT_ROOT", None)
    with pytest.raises(
        _CLI.RemoteAuditCommandError,
        match="PROJECT_CHECKOUT_ROOT_NOT_DISCOVERED",
    ):
        _CLI._external_path(tmp_path / "output", "AUDIT_OUTPUT")


def test_execution_failure_reports_possible_durable_progress_without_false_zero_count(
    monkeypatch,
    capsys,
    tmp_path,
):
    provider = FakeProvider()
    _patch_preflight(monkeypatch, provider)
    monkeypatch.setattr(
        _CLI,
        "execute_bounded_audit",
        Mock(side_effect=_CLI.RemoteAuditCommandError("SYNTHETIC_AUDIT_FAILURE")),
    )
    args = [
        "--execute-audit",
        "--dataset-record", str(tmp_path / "dataset.json"),
        "--identity-key-file", str(tmp_path / "identity.key"),
        "--identity-key-version", "test-v1",
        "--catalog-db", str(tmp_path / "catalog.sqlite3"),
        "--cache-root", str(tmp_path / "cache"),
        "--journal-db", str(tmp_path / "journal.sqlite3"),
        "--output-dir", str(tmp_path / "output"),
    ]

    status = _CLI.main(args)
    report = json.loads(capsys.readouterr().out)

    assert status == 2
    assert report["status"] == "BLOCKED"
    assert report["reason_code"] == "SYNTHETIC_AUDIT_FAILURE"
    assert report["image_processing_may_have_started"] is True
    assert report["durable_progress_may_exist"] is True
    assert report["resume_with_same_journal_and_catalog"] is True
    assert "dicom_members_retrieved" not in report

