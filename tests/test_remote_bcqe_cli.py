from __future__ import annotations

import json
from pathlib import Path

import pytest

from oncoprecision.training import remote_bcqe_cli as cli


def _operator_args(tmp_path: Path, *, report: bool = True) -> list[str]:
    repository = tmp_path / "checkout"
    (repository / ".git").mkdir(parents=True)
    (repository / "protocol.json").write_text("{}", encoding="utf-8")
    (repository / "bundle.tar").write_bytes(b"synthetic-bundle")

    external = tmp_path / "operator-data"
    external.mkdir()
    files = {
        "dataset_record": external / "dataset-record.json",
        "identity_key": external / "identity.key",
        "metadata_csv": external / "Metadata.csv",
        "catalog_db": external / "catalog.sqlite3",
        "journal_db": external / "audit-journal.sqlite3",
        "split_manifest": external / "frozen-split.json",
        "registry_db": external / "experiments.sqlite3",
    }
    for key, path in files.items():
        path.write_bytes(b"placeholder")
    files["identity_key"].write_bytes(b"x" * 32)
    files["identity_key"].chmod(0o600)

    directories = {
        "cache_root": external / "cache",
        "audit_output": external / "audit-output",
        "run_root": external / "run-001",
    }
    for path in directories.values():
        path.mkdir()

    argv = [
        "--repo-root", str(repository),
        "--dataset-record", str(files["dataset_record"]),
        "--identity-key-file", str(files["identity_key"]),
        "--identity-key-version", "identity-key-v1",
        "--metadata-csv", str(files["metadata_csv"]),
        "--catalog-db", str(files["catalog_db"]),
        "--cache-root", str(directories["cache_root"]),
        "--cache-max-bytes", "2097152",
        "--journal-db", str(files["journal_db"]),
        "--audit-output-dir", str(directories["audit_output"]),
        "--frozen-split-manifest", str(files["split_manifest"]),
        "--frozen-split-manifest-sha256", "a" * 64,
        "--protocol-snapshot", str(repository / "protocol.json"),
        "--bundle", "bundle.tar",
        "--registry-db", str(files["registry_db"]),
        "--experiment-id", "mammo-mx-bcqe-20261222",
        "--run-root", str(directories["run_root"]),
        "--timeout-seconds", "30",
    ]
    if report:
        argv.extend(["--report-json", str(external / "operator-report.json")])
    return argv


def _install_successful_runtime(monkeypatch, calls: list[str], *, test_access: str = "NOT_ACCESSED"):
    class FakeRegistry:
        def __init__(self, path):
            calls.append("registry")
            self.path = path

    class FakeWriter:
        def __init__(self, *, registry, experiment_id, run_root):
            calls.append("writer")
            self.registry = registry
            self.experiment_id = experiment_id
            self.run_root = Path(run_root)
            self.run_id = "run-001"

    class FakeCatalog:
        def __init__(self, path):
            calls.append("catalog")
            self.path = path

    class FakeCache:
        def __init__(self, root, *, max_bytes):
            calls.append("cache")
            self.root = root
            self.max_bytes = max_bytes

    class FakeProvider:
        def __init__(self, *, timeout_seconds):
            calls.append("provider")
            self.timeout_seconds = timeout_seconds

    monkeypatch.setattr(cli, "ExperimentRegistry", FakeRegistry)
    monkeypatch.setattr(cli, "ExperimentArtifactWriter", FakeWriter)
    monkeypatch.setattr(cli, "MammoMXRemoteCatalog", FakeCatalog)
    monkeypatch.setattr(cli, "BoundedAssetCache", FakeCache)
    monkeypatch.setattr(cli, "MammoMXRemoteZipProvider", FakeProvider)
    monkeypatch.setattr(
        cli.remote_audit_cli,
        "_load_dataset_record",
        lambda path: calls.append("dataset-record") or object(),
    )
    monkeypatch.setattr(
        cli.remote_audit_cli,
        "_load_identity_key",
        lambda path: calls.append("identity-key") or b"k" * 32,
    )
    monkeypatch.setattr(
        cli,
        "_preflight_remote_bcqe_preregistration",
        lambda **kwargs: calls.append("preregistration-preflight") or (
            Path("/tmp/repository"),
            Path("/tmp/repository/bundle.tar"),
            {},
            {},
            b"{}",
        ),
    )

    def load_archives(*, timeout_seconds):
        calls.append("load-archive-specs")
        assert timeout_seconds == 30
        return ("pinned-archive-spec",)

    monkeypatch.setattr(cli, "load_mammo_mx_archive_specs", load_archives)

    def run_from_audit(**kwargs):
        calls.append("remote-bcqe-runner")
        assert kwargs["archives"] == ("pinned-archive-spec",)
        assert kwargs["artifact_writer"].run_id == "run-001"
        assert kwargs["frozen_split_manifest_sha256"] == "a" * 64
        payload = {
            "schema_version": "1.0",
            "run_id": "run-001",
            "status": "EXPLORATORY_CLUSTERING_COMPLETE",
            "test_access_status": test_access,
            "run_manifest_sha256": "b" * 64,
        }
        (kwargs["artifact_writer"].run_root / "run_manifest.json").write_text(
            json.dumps(payload),
            encoding="utf-8",
        )
        return {
            "status": "RESULTS_RECORDED",
            "experiment_id": "mammo-mx-bcqe-20261222",
            "run_id": "run-001",
            "result_sha256": "c" * 64,
        }

    monkeypatch.setattr(cli, "run_remote_bcqe_fcm_from_audit", run_from_audit)


def test_cli_checks_registry_and_preregistration_before_any_network(tmp_path, monkeypatch, capsys):
    calls: list[str] = []
    _install_successful_runtime(monkeypatch, calls)

    exit_code = cli.main(_operator_args(tmp_path))

    assert exit_code == 0
    assert calls.index("registry") < calls.index("preregistration-preflight")
    assert calls.index("writer") < calls.index("preregistration-preflight")
    assert calls.index("preregistration-preflight") < calls.index("load-archive-specs")
    assert calls.index("load-archive-specs") < calls.index("remote-bcqe-runner")
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "RECORDED"
    assert output["completion_status"] == "EXPLORATORY_CLUSTERING_COMPLETE"
    assert output["test_access_status"] == "NOT_ACCESSED"
    assert output["whole_archive_download"] is False

    saved_report = tmp_path / "operator-data" / "operator-report.json"
    assert json.loads(saved_report.read_text(encoding="utf-8")) == output


def test_cli_stops_before_network_when_preregistration_is_not_active(
    tmp_path, monkeypatch, capsys
):
    calls: list[str] = []
    _install_successful_runtime(monkeypatch, calls)

    def fail_preflight(**_kwargs):
        calls.append("preregistration-preflight")
        raise cli.RemoteBCQEError("REMOTE_BCQE_ACTIVE_REGISTRY_OR_PROTOCOL_BINDING_MISMATCH")

    monkeypatch.setattr(cli, "_preflight_remote_bcqe_preregistration", fail_preflight)
    exit_code = cli.main(_operator_args(tmp_path))

    assert exit_code == 2
    assert "load-archive-specs" not in calls
    assert "remote-bcqe-runner" not in calls
    error = json.loads(capsys.readouterr().err)
    assert error["status"] == "BLOCKED"
    assert error["reason_code"] == "REMOTE_BCQE_ACTIVE_REGISTRY_OR_PROTOCOL_BINDING_MISMATCH"


def test_cli_rejects_unopened_or_invalid_test_boundary(tmp_path, monkeypatch, capsys):
    calls: list[str] = []
    _install_successful_runtime(monkeypatch, calls, test_access="ACCESSED")

    exit_code = cli.main(_operator_args(tmp_path))

    assert exit_code == 2
    error = json.loads(capsys.readouterr().err)
    assert error["status"] == "BLOCKED"
    assert error["reason_code"] == "REMOTE_BCQE_COMPLETION_OR_TEST_BOUNDARY_INVALID"


def test_cli_rejects_bad_frozen_split_hash_before_registry_or_network(
    tmp_path, monkeypatch, capsys
):
    calls: list[str] = []
    _install_successful_runtime(monkeypatch, calls)
    argv = _operator_args(tmp_path)
    index = argv.index("--frozen-split-manifest-sha256")
    argv[index + 1] = "not-a-sha256"

    exit_code = cli.main(argv)

    assert exit_code == 2
    assert "registry" not in calls
    assert "load-archive-specs" not in calls
    error = json.loads(capsys.readouterr().err)
    assert error["reason_code"] == "FROZEN_SPLIT_SHA256_INVALID"


def test_cli_parser_rejects_unbounded_cache_and_nonpositive_timeout():
    parser = cli._build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--cache-max-bytes", "0"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--timeout-seconds", "0"])
