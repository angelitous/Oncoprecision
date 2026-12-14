from __future__ import annotations

import json
import subprocess
import unittest

from oncoprecision.datasets.connectivity import (
    DATASET_IDS,
    ProbeResult,
    build_probe_report,
    evaluate_go_decisions,
    load_connectivity_registry,
    probe_cbis_ddsm,
    probe_dataset,
    probe_embed_open_data,
    probe_inbreast,
    probe_mammo_mx,
    probe_vindr_mammo,
)


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size: int = -1) -> bytes:
        return self.body[:size]


def http_opener_for(body: bytes, status: int = 200):
    def opener(_request, timeout=0):
        return FakeResponse(body, status)
    return opener


class FakeCommandResult:
    def __init__(self, returncode: int, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def command_runner_for(returncode: int, stdout: str = ""):
    def runner(command, **kwargs):
        assert kwargs.get("shell") is False
        assert kwargs.get("stdin") == subprocess.DEVNULL
        assert "download" not in command
        assert "s3api" not in command or "head-bucket" in command
        return FakeCommandResult(returncode, stdout)
    return runner


class ConnectivityRegistryTests(unittest.TestCase):
    def test_registry_lists_all_five_external_sources_and_valid_states(self):
        catalog = load_connectivity_registry()
        self.assertEqual({item["dataset_id"] for item in catalog["datasets"]}, set(DATASET_IDS))
        self.assertEqual(len(catalog["state_values"]), 7)
        embed = next(item for item in catalog["datasets"] if item["dataset_id"] == "embed-open-data")
        self.assertEqual(embed["use_restrictions"]["permitted_purpose"], "NON_COMMERCIAL_RESEARCH_ONLY")
        self.assertIn("COMMERCIAL_MODEL_RELEASE_PROHIBITED", embed["blockers"])

    def test_mammo_mx_requires_record_doi_license_and_metadata_inventory(self):
        body = json.dumps({
            "id": 17740027,
            "doi": "10.5281/zenodo.17740027",
            "metadata": {"license": {"id": "cc-by-4.0"}},
            "files": [{"key": "Metadata.csv"}, {"key": "B0.zip"}],
        }).encode()
        result = probe_mammo_mx(opener=http_opener_for(body))
        self.assertEqual(result.status, "CONNECTIVITY_VERIFIED")
        self.assertFalse(result.evidence["binary_downloaded"])

    def test_mammo_mx_rejects_mismatched_record_and_unknown_license(self):
        wrong = json.dumps({"id": 1, "doi": "10.5281/zenodo.17740027"}).encode()
        result = probe_mammo_mx(opener=http_opener_for(wrong))
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn("ZENODO_RECORD_ID_MISMATCH", result.blockers)

        unknown_license = json.dumps({
            "id": 17740027,
            "doi": "10.5281/zenodo.17740027",
            "metadata": {"license": {"id": "unknown"}},
            "files": [{"key": "Metadata.csv"}],
        }).encode()
        result = probe_mammo_mx(opener=http_opener_for(unknown_license))
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn("ZENODO_LICENSE_METADATA_NOT_EXPECTED", result.blockers)

    def test_cbis_probe_requires_token_and_uses_collection_endpoint_only(self):
        pending = probe_cbis_ddsm(opener=http_opener_for(b"[]"))
        self.assertEqual(pending.status, "ACCESS_PENDING")

        body = json.dumps([{"collection": "CBIS-DDSM"}, {"collection": "Other"}]).encode()
        calls = []
        def opener(request, timeout=0):
            calls.append(request)
            return FakeResponse(body)
        result = probe_cbis_ddsm(access_token="synthetic-token", opener=opener)
        self.assertEqual(result.status, "CONNECTIVITY_VERIFIED")
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer synthetic-token")
        self.assertFalse(result.evidence["patient_or_image_metadata_requested"])

    def test_cbis_probe_blocks_when_collection_missing(self):
        body = json.dumps([{"collection": "Other"}]).encode()
        result = probe_cbis_ddsm(access_token="synthetic-token", opener=http_opener_for(body))
        self.assertEqual(result.status, "BLOCKED")

    def test_vindr_cli_requires_authenticated_can_download_json_and_never_downloads(self):
        allowed_status = json.dumps({"authenticated": True, "can_download": True})
        result = probe_vindr_mammo(
            executable_lookup=lambda _name: "/usr/bin/physionet",
            runner=command_runner_for(0, allowed_status),
        )
        self.assertEqual(result.status, "CONNECTIVITY_VERIFIED")
        self.assertTrue(result.evidence["authenticated"])
        self.assertTrue(result.evidence["can_download"])
        self.assertFalse(result.evidence["download_invoked"])
        self.assertIn("VERIFIED_LONGITUDINAL_PATIENT_KEY_MISSING", result.blockers)

        # The PhysioNet CLI exits zero for a successful status lookup even when
        # access remains pending. Never equate process success with data access.
        pending_status = json.dumps({"authenticated": True, "can_download": False})
        pending = probe_vindr_mammo(
            executable_lookup=lambda _name: "/usr/bin/physionet",
            runner=command_runner_for(0, pending_status),
        )
        self.assertEqual(pending.status, "ACCESS_PENDING")
        self.assertIn("PHYSIONET_DATA_USE_AGREEMENT_OR_ACCESS_REQUIREMENTS_PENDING", pending.blockers)

        denied = probe_vindr_mammo(
            executable_lookup=lambda _name: "/usr/bin/physionet",
            runner=command_runner_for(1, allowed_status),
        )
        self.assertEqual(denied.status, "ACCESS_PENDING")

        malformed = probe_vindr_mammo(
            executable_lookup=lambda _name: "/usr/bin/physionet",
            runner=command_runner_for(0, "not-json"),
        )
        self.assertEqual(malformed.status, "ACCESS_PENDING")
        self.assertNotIn("not-json", json.dumps(malformed.to_dict()))

    def test_embed_bucket_probe_is_head_only_and_fails_closed_without_access(self):
        result = probe_embed_open_data(
            executable_lookup=lambda _name: "/usr/bin/aws",
            runner=command_runner_for(0),
        )
        self.assertEqual(result.status, "CONNECTIVITY_VERIFIED")
        self.assertFalse(result.evidence["object_listing_invoked"])
        self.assertFalse(result.evidence["download_invoked"])

        denied = probe_embed_open_data(
            executable_lookup=lambda _name: "/usr/bin/aws",
            runner=command_runner_for(1),
        )
        self.assertEqual(denied.status, "ACCESS_PENDING")

    def test_missing_provider_cli_leaves_access_pending(self):
        self.assertEqual(
            probe_vindr_mammo(executable_lookup=lambda _name: None).status,
            "ACCESS_PENDING",
        )
        self.assertEqual(
            probe_embed_open_data(executable_lookup=lambda _name: None).status,
            "ACCESS_PENDING",
        )

    def test_inbreast_is_blocked_until_written_rights_and_release_are_verified(self):
        result = probe_inbreast()
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn("WRITTEN_REUSE_RIGHTS_NOT_VERIFIED", result.blockers)

    def test_probe_dispatch_rejects_unknown_source(self):
        with self.assertRaises(ValueError):
            probe_dataset("unknown-dataset")

    def test_go_decisions_do_not_promote_connectivity_to_ingestion_or_training(self):
        probes = [
            ProbeResult("1.0", dataset_id, "connector", "CONNECTIVITY_VERIFIED",
                        "2026-12-14T00:00:00+00:00", None, {}, ())
            for dataset_id in DATASET_IDS
        ]
        decisions = evaluate_go_decisions(probes)
        self.assertEqual(decisions["GO_FOR_DATABASE_CONNECTIVITY"], "NO")
        self.assertEqual(decisions["GO_FOR_REAL_DATA_INGESTION"], "NO")
        self.assertEqual(decisions["GO_FOR_MODEL_TRAINING"], "NO")

    def test_probe_report_contains_no_raw_provider_output_or_credentials(self):
        result = probe_inbreast()
        report = build_probe_report([result])
        serialized = json.dumps(report)
        for prohibited in ("access_key", "secret_access_key", "patient_id", "StudyInstanceUID"):
            self.assertNotIn(prohibited.lower(), serialized.lower())
        self.assertEqual(report["go_decisions"]["GO_FOR_MODEL_TRAINING"], "NO")


if __name__ == "__main__":
    unittest.main()
