from __future__ import annotations

import json
import os
import sys

import pytest

from oncoprecision.experiments.provenance import (
    ATTESTATION_FILENAME,
    ExecutionProvenanceError,
    generate_executor_keypair,
    load_execution_signer,
    revoke_executor_key,
    trust_executor_key,
)
from oncoprecision.experiments.registry import ExperimentRegistry, ExperimentRegistryError
from tests.test_experiment_bundle import _make_bundle_fixture


RUNNER_ID = "synthetic-contract-assertions-v1"


def _enroll_executor(tmp_path):
    key_dir = tmp_path / "external-keys"
    private_key = key_dir / "executor-ed25519-private.pem"
    public_key = key_dir / "executor-ed25519-public.pem"
    trust_store = tmp_path / "external-trust" / "provenance-trust-store.json"
    generated = generate_executor_keypair(
        private_key_path=private_key,
        public_key_path=public_key,
    )
    enrollment = trust_executor_key(
        public_key_path=public_key,
        trust_store_path=trust_store,
        executor_id="research-host-01",
        allowed_runner_ids=[RUNNER_ID],
    )
    assert enrollment["key_id"] == generated["key_id"]
    return private_key, public_key, trust_store, generated["key_id"]


def test_executor_keys_require_admin_enrollment_and_runner_allowlist(tmp_path):
    private_key, public_key, trust_store, key_id = _enroll_executor(tmp_path)

    signer = load_execution_signer(
        private_key_path=private_key,
        trust_store_path=trust_store,
        executor_id="research-host-01",
        runner_id=RUNNER_ID,
    )
    assert signer.key_id == key_id
    assert signer.executor_id == "research-host-01"

    with pytest.raises(ExecutionProvenanceError, match="PROVENANCE_SIGNING_IDENTITY_MISMATCH"):
        load_execution_signer(
            private_key_path=private_key,
            trust_store_path=trust_store,
            executor_id="research-host-02",
            runner_id=RUNNER_ID,
        )

    with pytest.raises(ExecutionProvenanceError, match="PROVENANCE_SIGNING_IDENTITY_MISMATCH"):
        load_execution_signer(
            private_key_path=private_key,
            trust_store_path=trust_store,
            executor_id="research-host-01",
            runner_id="unapproved-runner",
        )


def test_executor_private_key_permissions_are_enforced_on_posix(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX private-key permission semantics are unavailable.")
    private_key, _, trust_store, _ = _enroll_executor(tmp_path)
    private_key.chmod(0o644)

    with pytest.raises(ExecutionProvenanceError, match="PROVENANCE_PRIVATE_KEY_PERMISSIONS_INVALID"):
        load_execution_signer(
            private_key_path=private_key,
            trust_store_path=trust_store,
            executor_id="research-host-01",
            runner_id=RUNNER_ID,
        )


def test_revoked_executor_key_is_no_longer_accepted_for_signing(tmp_path):
    private_key, _, trust_store, key_id = _enroll_executor(tmp_path)
    revoked = revoke_executor_key(trust_store_path=trust_store, key_id=key_id)

    assert revoked["key_id"] == key_id
    with pytest.raises(ExecutionProvenanceError, match="PROVENANCE_SIGNING_KEY_REVOKED"):
        load_execution_signer(
            private_key_path=private_key,
            trust_store_path=trust_store,
            executor_id="research-host-01",
            runner_id=RUNNER_ID,
        )


def test_key_generation_does_not_overwrite_existing_material(tmp_path):
    private_key = tmp_path / "private.pem"
    public_key = tmp_path / "public.pem"
    generate_executor_keypair(
        private_key_path=private_key,
        public_key_path=public_key,
    )
    original = private_key.read_bytes()

    with pytest.raises(ExecutionProvenanceError, match="PROVENANCE_KEY_OUTPUT_ALREADY_EXISTS"):
        generate_executor_keypair(
            private_key_path=private_key,
            public_key_path=public_key,
        )
    assert private_key.read_bytes() == original


def test_run_pathway_creates_and_verifies_signed_execution_provenance(
    tmp_path, monkeypatch, capsys
):
    repository, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = repository / "experiments" / "synthetic-intake-bundle.manifest.json"
    private_key, _, trust_store, key_id = _enroll_executor(tmp_path)
    run_id = "attested-synthetic-run"
    run_root = tmp_path / "runs" / run_id
    registry_path = tmp_path / "registry" / "attested.sqlite3"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(repository),
            "--run-id", run_id,
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(registry_path),
            "--executor-id", "research-host-01",
            "--signing-key", str(private_key),
            "--trust-store", str(trust_store),
        ],
    )

    from oncoprecision.cli import main

    # The fixture builder runs an intake workflow that also writes JSON to stdout.
    capsys.readouterr()
    exit_code = main()
    cli_report = json.loads(capsys.readouterr().out)
    registry = ExperimentRegistry(registry_path)
    verified = registry.verify_result_evidence(
        manifest.experiment_id,
        report_path=run_root / "result-report.json",
        run_root=run_root,
        trust_store_path=trust_store,
    )
    report_payload = json.loads((run_root / "result-report.json").read_text(encoding="utf-8"))
    attestation = json.loads((run_root / ATTESTATION_FILENAME).read_text(encoding="utf-8"))
    snapshot = json.loads((run_root / "input-snapshot" / "manifest.json").read_text(encoding="utf-8"))

    assert exit_code == 0
    assert cli_report["status"] == "RECORDED"
    assert cli_report["executor_id"] == "research-host-01"
    assert cli_report["executor_key_id"] == key_id
    assert len(cli_report["execution_attestation_sha256"]) == 64
    assert verified["status"] == "PASS"
    assert verified["executor_key_id"] == key_id
    assert verified["evidence_files_reverified"] is True
    attestation_path = run_root / ATTESTATION_FILENAME
    attestation_bytes = attestation_path.read_bytes()
    tampered = bytearray(attestation_bytes)
    tampered[-2] = ord("A") if tampered[-2] != ord("A") else ord("B")
    attestation_path.write_bytes(tampered)
    with pytest.raises(ExperimentRegistryError, match="RESULT_ARTIFACT_HASH_MISMATCH"):
        registry.verify_result_evidence(
            manifest.experiment_id,
            report_path=run_root / "result-report.json",
            run_root=run_root,
            trust_store_path=trust_store,
        )
    attestation_path.write_bytes(attestation_bytes)
    assert attestation["algorithm"] == "Ed25519"
    assert attestation["statement"]["runner_id"] == RUNNER_ID
    assert attestation["statement"]["input_snapshot_sha256"] == snapshot["snapshot_sha256"]
    assert attestation["statement"]["executor_id"] == "research-host-01"
    assert len(report_payload["execution_context_sha256"]) == 64
    assert str(private_key) not in (run_root / "result-report.json").read_text(encoding="utf-8")
    assert str(private_key) not in (run_root / ATTESTATION_FILENAME).read_text(encoding="utf-8")
    assert (run_root / "provenance-trust-store.json").is_file()


def test_attested_result_verification_fails_after_key_revocation(tmp_path, monkeypatch):
    repository, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = repository / "experiments" / "synthetic-intake-bundle.manifest.json"
    private_key, _, trust_store, key_id = _enroll_executor(tmp_path)
    run_id = "revocation-check-run"
    run_root = tmp_path / "runs" / run_id
    registry_path = tmp_path / "registry" / "revocation.sqlite3"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(repository),
            "--run-id", run_id,
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(registry_path),
            "--executor-id", "research-host-01",
            "--signing-key", str(private_key),
            "--trust-store", str(trust_store),
        ],
    )

    from oncoprecision.cli import main

    assert main() == 0
    registry = ExperimentRegistry(registry_path)
    revoke_executor_key(trust_store_path=trust_store, key_id=key_id)

    with pytest.raises(ExperimentRegistryError, match="PROVENANCE_KEY_REVOKED_OR_UNTRUSTED"):
        registry.verify_result_evidence(
            manifest.experiment_id,
            report_path=run_root / "result-report.json",
            run_root=run_root,
            trust_store_path=trust_store,
        )


def test_run_pathway_rejects_a_private_key_inside_a_captured_repository(
    tmp_path, monkeypatch
):
    repository, source, intake_run, bundle_path, manifest = _make_bundle_fixture(
        tmp_path, monkeypatch
    )
    manifest_path = repository / "experiments" / "synthetic-intake-bundle.manifest.json"
    private_key = repository / "forbidden-private.pem"
    public_key = repository / "forbidden-public.pem"
    generate_executor_keypair(
        private_key_path=private_key,
        public_key_path=public_key,
    )
    trust_store = tmp_path / "external-trust" / "trust-store.json"
    trust_executor_key(
        public_key_path=public_key,
        trust_store_path=trust_store,
        executor_id="research-host-01",
        allowed_runner_ids=[RUNNER_ID],
    )
    run_root = tmp_path / "runs" / "key-leak-check"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oncoprecision",
            "experiment",
            "run-pathway",
            "--manifest", str(manifest_path),
            "--bundle", str(bundle_path),
            "--intake-run-dir", str(intake_run),
            "--source-dir", str(source),
            "--repo-root", str(repository),
            "--run-id", "key-leak-check",
            "--host-class", "pytest-linux",
            "--run-root", str(run_root),
            "--registry", str(tmp_path / "registry" / "key-leak.sqlite3"),
            "--executor-id", "research-host-01",
            "--signing-key", str(private_key),
            "--trust-store", str(trust_store),
        ],
    )

    from oncoprecision.cli import main

    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert not (run_root / "input-snapshot").exists()
