from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from oncoprecision.training import remote_bcqe_cli as cli


class _Provider:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _Catalog:
    def __init__(self, path):
        self.path = Path(path)


class _Registry:
    def __init__(self, path):
        self.path = Path(path)


class _Writer:
    def __init__(self, *, registry, experiment_id, run_root):
        self.registry = registry
        self.experiment_id = experiment_id
        self.run_root = Path(run_root)


def _preflight(status="PASS"):
    payload = b"ImageID,Laterality,View,BIRADS,Breast Density,Patient Age,Rows,Columns\n"
    return (
        {
            "schema_version": "1.0",
            "status": status,
            "archives_probed": 13 if status == "PASS" else 2,
            "full_archive_downloaded": False,
        },
        (SimpleNamespace(name="B0.zip"),) if status == "PASS" else (),
        payload if status == "PASS" else b"",
        hashlib.sha256(payload).hexdigest() if status == "PASS" else "",
    )


def test_default_mode_is_preflight_only_and_never_starts_training(tmp_path, monkeypatch, capsys):
    report_path = tmp_path / "preflight.json"
    monkeypatch.setattr(cli, "MammoMXRemoteZipProvider", _Provider)
    monkeypatch.setattr(cli, "run_preflight", lambda **_: _preflight())
    called = []
    monkeypatch.setattr(
        cli,
        "run_remote_bcqe_fcm_from_audit",
        lambda **kwargs: called.append(kwargs),
    )

    exit_code = cli.main(["--report-json", str(report_path)])

    assert exit_code == 0
    assert called == []
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    assert report["operation"] == "REMOTE_MAMMO_MX_BCQE_PREFLIGHT"
    assert report["training_started"] is False
    assert report["full_archive_downloaded"] is False
    assert json.loads(capsys.readouterr().out)["training_started"] is False


def test_execute_requires_all_governed_run_inputs_before_any_network_call(monkeypatch):
    called = []
    monkeypatch.setattr(
        cli,
        "run_preflight",
        lambda **_: called.append("network"),
    )
    with pytest.raises(SystemExit) as error:
        cli.main(["--execute-bcqe"])
    assert error.value.code == 2
    assert called == []


def test_blocked_range_preflight_prevents_any_remote_bcqe_execution(tmp_path, monkeypatch):
    report_path = tmp_path / "blocked.json"
    monkeypatch.setattr(cli, "MammoMXRemoteZipProvider", _Provider)
    monkeypatch.setattr(cli, "run_preflight", lambda **_: _preflight("BLOCKED"))
    called = []
    monkeypatch.setattr(
        cli,
        "run_remote_bcqe_fcm_from_audit",
        lambda **kwargs: called.append(kwargs),
    )

    exit_code = cli.main([
        "--execute-bcqe",
        "--dataset-record", str(tmp_path / "dataset.json"),
        "--identity-key-file", str(tmp_path / "identity.key"),
        "--identity-key-version", "v1",
        "--catalog-db", str(tmp_path / "catalog.sqlite3"),
        "--cache-root", str(tmp_path / "cache"),
        "--journal-db", str(tmp_path / "journal.sqlite3"),
        "--audit-output-dir", str(tmp_path / "audit"),
        "--frozen-split-manifest", str(tmp_path / "split.json"),
        "--experiment-registry-db", str(tmp_path / "registry.sqlite3"),
        "--experiment-id", "experiment-1",
        "--run-root", str(tmp_path / "run"),
        "--bundle-path", "README.md",
        "--protocol-snapshot", "README.md",
        "--report-json", str(report_path),
    ])

    assert exit_code == 2
    assert called == []
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "BLOCKED"
    assert report["training_started"] is False
    assert report["full_archive_downloaded"] is False


def test_execute_reuses_registry_and_audit_and_removes_ephemeral_metadata(
    tmp_path,
    monkeypatch,
):
    repository_root = Path(cli._PROJECT_ROOT)
    assert repository_root is not None
    paths = {
        "dataset": tmp_path / "dataset-record.json",
        "identity": tmp_path / "identity.key",
        "catalog": tmp_path / "catalog.sqlite3",
        "cache": tmp_path / "cache",
        "journal": tmp_path / "audit-journal.sqlite3",
        "audit": tmp_path / "audit-output",
        "split": tmp_path / "frozen-split.json",
        "registry": tmp_path / "experiment-registry.sqlite3",
        "run": tmp_path / "experiment-run",
        "report": tmp_path / "result.json",
    }
    for key in ("dataset", "identity", "catalog", "journal", "registry"):
        paths[key].write_bytes(b"synthetic")
    paths["audit"].mkdir()
    paths["run"].mkdir()
    split_bytes = b'{"schema_version":"1.0","split_unit":"PATIENT"}\n'
    paths["split"].write_bytes(split_bytes)

    monkeypatch.setattr(cli, "MammoMXRemoteZipProvider", _Provider)
    monkeypatch.setattr(cli, "MammoMXRemoteCatalog", _Catalog)
    monkeypatch.setattr(cli, "ExperimentRegistry", _Registry)
    monkeypatch.setattr(cli, "ExperimentArtifactWriter", _Writer)
    monkeypatch.setattr(cli, "_load_dataset_record", lambda _path: object())
    monkeypatch.setattr(cli, "_load_identity_key", lambda _path: b"k" * 32)
    monkeypatch.setattr(cli, "run_preflight", lambda **_: _preflight())

    captured = {}

    def execute(**kwargs):
        captured.update(kwargs)
        return {
            "status": "RESULTS_RECORDED",
            "experiment_id": "experiment-1",
            "run_id": "run-1",
            "patient_token": "must-not-be-serialized",
        }

    monkeypatch.setattr(cli, "run_remote_bcqe_fcm_from_audit", execute)
    exit_code = cli.main([
        "--execute-bcqe",
        "--dataset-record", str(paths["dataset"]),
        "--identity-key-file", str(paths["identity"]),
        "--identity-key-version", "identity-v1",
        "--catalog-db", str(paths["catalog"]),
        "--cache-root", str(paths["cache"]),
        "--journal-db", str(paths["journal"]),
        "--audit-output-dir", str(paths["audit"]),
        "--frozen-split-manifest", str(paths["split"]),
        "--experiment-registry-db", str(paths["registry"]),
        "--experiment-id", "experiment-1",
        "--run-root", str(paths["run"]),
        "--bundle-path", "README.md",
        "--protocol-snapshot", "README.md",
        "--repository-root", str(repository_root),
        "--report-json", str(paths["report"]),
    ])

    assert exit_code == 0
    assert captured["frozen_split_manifest_sha256"] == hashlib.sha256(split_bytes).hexdigest()
    assert captured["experiment_writer"].experiment_id == "experiment-1"
    assert Path(captured["audit_output_directory"]) == paths["audit"]
    assert Path(captured["journal_path"]) == paths["journal"]
    assert not list(paths["cache"].rglob("Metadata.csv"))

    report = json.loads(paths["report"].read_text(encoding="utf-8"))
    serialized = json.dumps(report)
    assert report["status"] == "RESULTS_RECORDED"
    assert report["metadata_csv_persisted"] is False
    assert report["test_pixel_access"] == "NOT_ACCESSED"
    assert "must-not-be-serialized" not in serialized
    assert "patient_token" not in serialized


def test_report_writer_rejects_paths_inside_repository(tmp_path):
    report = Path(cli._PROJECT_ROOT) / "remote-bcqe-test-report.json"
    with pytest.raises(RemoteAuditCommandError):
        cli._write_report(report, {"status": "BLOCKED"})


from oncoprecision.datasets.remote_audit_cli import RemoteAuditCommandError
