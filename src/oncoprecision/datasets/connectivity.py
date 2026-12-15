"""Read-only, fail-closed probes for approved mammography data sources.

These probes discover source metadata or validate provider access only. They
never download, extract, decode, or store patient images or annotation files.
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

REGISTRY_PATH = Path(__file__).resolve().parent / "data" / "dataset_connectivity.v1.json"
STATUS_VALUES = {
    "NOT_ASSESSED",
    "ACCESS_PENDING",
    "CONNECTOR_IMPLEMENTED",
    "CONNECTIVITY_VERIFIED",
    "SAMPLE_INGESTION_VERIFIED",
    "FULL_INGESTION_VERIFIED",
    "BLOCKED",
}
DATASET_IDS = (
    "mammo-mx-17740027",
    "vindr-mammo",
    "cbis-ddsm",
    "inbreast",
    "embed-open-data",
)
MAX_METADATA_BYTES = 2_000_000
USER_AGENT = "OncoPrecision-ReadOnly-Connectivity-Probe/0.1"


class ConnectivityProbeError(ValueError):
    """Raised when the connector registry or probe configuration is invalid."""


class _ProbeFailure(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ProbeResult:
    schema_version: str
    dataset_id: str
    connector_id: str
    status: str
    checked_at: str
    endpoint: str | None
    evidence: Mapping[str, Any]
    blockers: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["evidence"] = dict(self.evidence)
        result["blockers"] = list(self.blockers)
        return result


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _result(
    dataset_id: str,
    connector_id: str,
    status: str,
    endpoint: str | None,
    *,
    evidence: Mapping[str, Any] | None = None,
    blockers: tuple[str, ...] = (),
) -> ProbeResult:
    if status not in STATUS_VALUES:
        raise ConnectivityProbeError("INVALID_CONNECTIVITY_STATUS")
    return ProbeResult(
        schema_version="1.0",
        dataset_id=dataset_id,
        connector_id=connector_id,
        status=status,
        checked_at=_utc_now(),
        endpoint=endpoint,
        evidence=evidence or {},
        blockers=blockers,
    )


def load_connectivity_registry(path: str | Path = REGISTRY_PATH) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConnectivityProbeError("CONNECTIVITY_REGISTRY_UNREADABLE") from exc
    if not isinstance(payload, dict):
        raise ConnectivityProbeError("CONNECTIVITY_REGISTRY_ROOT_INVALID")
    if payload.get("registry_id") != "ONCOPRECISION-DATASET-CONNECTIVITY":
        raise ConnectivityProbeError("CONNECTIVITY_REGISTRY_ID_INVALID")
    states = payload.get("state_values")
    if not isinstance(states, list) or set(states) != STATUS_VALUES or len(states) != len(STATUS_VALUES):
        raise ConnectivityProbeError("CONNECTIVITY_STATUS_VOCABULARY_INVALID")
    entries = payload.get("datasets")
    if not isinstance(entries, list):
        raise ConnectivityProbeError("CONNECTIVITY_DATASET_LIST_INVALID")
    ids = [item.get("dataset_id") for item in entries if isinstance(item, dict)]
    if len(ids) != len(entries) or len(ids) != len(set(ids)) or set(ids) != set(DATASET_IDS):
        raise ConnectivityProbeError("CONNECTIVITY_DATASET_COVERAGE_INVALID")
    for item in entries:
        if item.get("status") not in STATUS_VALUES:
            raise ConnectivityProbeError("CONNECTIVITY_DATASET_STATUS_INVALID")
        for field in ("connector_id", "access_method", "probe_scope", "ingestion_scope"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise ConnectivityProbeError("CONNECTIVITY_DATASET_PROFILE_INVALID")
    return payload


def _read_https(
    url: str,
    *,
    allowed_hosts: set[str],
    opener: Callable[..., Any] = urlopen,
    timeout: float = 15.0,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts or parsed.username or parsed.password:
        raise _ProbeFailure("ENDPOINT_NOT_ALLOWLISTED")
    request_headers = {
        "Accept": "application/json,text/csv;q=0.9,*/*;q=0.1",
        "User-Agent": USER_AGENT,
    }
    request_headers.update(headers or {})
    request = Request(url, headers=request_headers, method="GET")
    try:
        with opener(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            if status != 200:
                raise _ProbeFailure("HTTP_STATUS_NOT_OK")
            body = response.read(MAX_METADATA_BYTES + 1)
    except HTTPError as exc:
        raise _ProbeFailure(f"HTTP_{exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise _ProbeFailure("NETWORK_REQUEST_FAILED") from exc
    if len(body) > MAX_METADATA_BYTES:
        raise _ProbeFailure("METADATA_RESPONSE_TOO_LARGE")
    return body


def _normalise_license(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("id") or value.get("name") or ""
    return str(value).strip().lower().replace("_", "-").replace(" ", "-")


def probe_mammo_mx(
    *,
    opener: Callable[..., Any] = urlopen,
    timeout: float = 15.0,
) -> ProbeResult:
    endpoint = "https://zenodo.org/api/records/17740027"
    connector = "zenodo-record-metadata-v1"
    try:
        raw = _read_https(endpoint, allowed_hosts={"zenodo.org"}, opener=opener, timeout=timeout)
        payload = json.loads(raw.decode("utf-8"))
    except _ProbeFailure as exc:
        return _result(
            "mammo-mx-17740027", connector, "CONNECTOR_IMPLEMENTED", endpoint,
            blockers=(exc.code,),
        )
    except (UnicodeError, json.JSONDecodeError):
        return _result(
            "mammo-mx-17740027", connector, "BLOCKED", endpoint,
            blockers=("ZENODO_METADATA_JSON_INVALID",),
        )
    if not isinstance(payload, dict):
        return _result(
            "mammo-mx-17740027", connector, "BLOCKED", endpoint,
            blockers=("ZENODO_METADATA_OBJECT_INVALID",),
        )
    metadata = payload.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    doi = str(payload.get("doi") or metadata.get("doi") or "").lower()
    license_id = _normalise_license(metadata.get("license") or payload.get("license"))
    files = payload.get("files", [])
    file_keys = {
        str(item.get("key", "")).lower()
        for item in files
        if isinstance(item, dict)
    } if isinstance(files, list) else set()
    if payload.get("id") != 17740027:
        return _result("mammo-mx-17740027", connector, "BLOCKED", endpoint,
                       blockers=("ZENODO_RECORD_ID_MISMATCH",))
    if doi != "10.5281/zenodo.17740027":
        return _result(
            "mammo-mx-17740027", connector, "BLOCKED", endpoint,
            evidence={"record_id_verified": True}, blockers=("ZENODO_DOI_MISMATCH",),
        )
    if license_id not in {"cc-by-4.0", "cc-by"}:
        return _result(
            "mammo-mx-17740027", connector, "BLOCKED", endpoint,
            evidence={"record_id_verified": True, "doi_verified": True},
            blockers=("ZENODO_LICENSE_METADATA_NOT_EXPECTED",),
        )
    if "metadata.csv" not in file_keys:
        return _result(
            "mammo-mx-17740027", connector, "BLOCKED", endpoint,
            evidence={"record_id_verified": True, "doi_verified": True, "license_id": license_id},
            blockers=("ZENODO_METADATA_CSV_NOT_LISTED",),
        )
    return _result(
        "mammo-mx-17740027", connector, "CONNECTIVITY_VERIFIED", endpoint,
        evidence={
            "record_id_verified": True,
            "doi_verified": True,
            "license_id": license_id,
            "metadata_csv_listed": True,
            "file_count": len(file_keys),
            "binary_downloaded": False,
        },
        blockers=("LOCAL_AIME_ADMISSION_NOT_VERIFIED", "PATIENT_LINKAGE_AND_PRIVACY_REVIEW_NOT_VERIFIED"),
    )


def _collection_values(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in {"collection", "collectionname", "name"} and isinstance(item, str):
                found.add(item.strip())
            else:
                found.update(_collection_values(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_collection_values(item))
    elif isinstance(value, str):
        found.add(value.strip())
    return found


def probe_cbis_ddsm(
    *,
    access_token: str | None = None,
    opener: Callable[..., Any] = urlopen,
    timeout: float = 15.0,
) -> ProbeResult:
    endpoint = "https://services.cancerimagingarchive.net/nbia-api/services/getCollectionValues"
    connector = "tcia-nbia-v4-collection-metadata"
    token = access_token if access_token is not None else os.environ.get("TCIA_NBIA_ACCESS_TOKEN")
    if not token:
        return _result(
            "cbis-ddsm", connector, "ACCESS_PENDING", endpoint,
            blockers=("TCIA_NBIA_ACCESS_TOKEN_REQUIRED", "TCIA_CLIENT_CREDENTIALS_NOT_CONFIGURED"),
        )
    try:
        raw = _read_https(
            endpoint,
            allowed_hosts={"services.cancerimagingarchive.net"},
            opener=opener,
            timeout=timeout,
            headers={"Authorization": f"Bearer {token}"},
        )
        payload = json.loads(raw.decode("utf-8-sig"))
        values = _collection_values(payload)
    except _ProbeFailure as exc:
        state = "ACCESS_PENDING" if exc.code in {"HTTP_401", "HTTP_403"} else "CONNECTOR_IMPLEMENTED"
        return _result("cbis-ddsm", connector, state, endpoint, blockers=(exc.code,))
    except (UnicodeError, json.JSONDecodeError):
        return _result(
            "cbis-ddsm", connector, "BLOCKED", endpoint,
            blockers=("TCIA_NBIA_COLLECTION_RESPONSE_INVALID",),
        )
    if not any(value.casefold() == "cbis-ddsm" for value in values):
        return _result(
            "cbis-ddsm", connector, "BLOCKED", endpoint,
            blockers=("TCIA_COLLECTION_NOT_FOUND",),
        )
    return _result(
        "cbis-ddsm", connector, "CONNECTIVITY_VERIFIED", endpoint,
        evidence={
            "tcia_nbia_api": "v4",
            "collection_discovered": True,
            "patient_or_image_metadata_requested": False,
            "token_value_stored": False,
        },
        blockers=(
            "PARTICIPANT_TO_DICOM_PATIENT_CROSSWALK_REQUIRED",
            "LOCAL_COLLECTION_RIGHTS_AND_AIME_ADMISSION_NOT_VERIFIED",
        ),
    )


def _run_provider_command(
    command: list[str],
    *,
    runner: Callable[..., Any],
    timeout: float,
) -> tuple[bool, str, str]:
    try:
        completed = runner(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except FileNotFoundError:
        return False, "PROVIDER_CLI_NOT_INSTALLED", ""
    except subprocess.TimeoutExpired:
        return False, "PROVIDER_CLI_TIMEOUT", ""
    except OSError:
        return False, "PROVIDER_CLI_EXECUTION_FAILED", ""
    passed = int(completed.returncode) == 0
    return passed, "PROVIDER_ACCESS_CHECK_PASSED" if passed else "PROVIDER_ACCESS_NOT_CONFIRMED", str(getattr(completed, "stdout", "") or "")


def probe_vindr_mammo(
    *,
    executable: str = "physionet",
    executable_lookup: Callable[[str], str | None] = shutil.which,
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 30.0,
) -> ProbeResult:
    connector = "physionet-cli-access-v1"
    if executable_lookup(executable) is None:
        return _result(
            "vindr-mammo", connector, "ACCESS_PENDING", "physionet://vindr-mammo/1.0.0",
            blockers=("PHYSIONET_CLI_NOT_INSTALLED_OR_NOT_ON_PATH", "REGISTERED_USER_AND_SIGNED_DUA_REQUIRED"),
        )
    command_succeeded, command_code, output = _run_provider_command(
        [executable, "access", "vindr-mammo", "--version", "1.0.0", "--json"],
        runner=runner,
        timeout=timeout,
    )
    try:
        access_status = json.loads(output)
    except (TypeError, json.JSONDecodeError):
        access_status = None
    if not isinstance(access_status, dict):
        return _result(
            "vindr-mammo",
            connector,
            "ACCESS_PENDING",
            "physionet://vindr-mammo/1.0.0",
            evidence={
                "provider_status_command_succeeded": command_succeeded,
                "access_status_json_valid": False,
                "download_invoked": False,
            },
            blockers=("PHYSIONET_ACCESS_STATUS_JSON_INVALID", command_code),
        )
    authenticated = access_status.get("authenticated") is True
    can_download = access_status.get("can_download") is True
    access_verified = command_succeeded and authenticated and can_download
    blockers = []
    if not command_succeeded:
        blockers.append(command_code)
    if not authenticated:
        blockers.append("PHYSIONET_ACCOUNT_AUTHENTICATION_NOT_VERIFIED")
    if not can_download:
        blockers.append("PHYSIONET_DATA_USE_AGREEMENT_OR_ACCESS_REQUIREMENTS_PENDING")
    blockers.append("VERIFIED_LONGITUDINAL_PATIENT_KEY_MISSING")
    return _result(
        "vindr-mammo",
        connector,
        "CONNECTIVITY_VERIFIED" if access_verified else "ACCESS_PENDING",
        "physionet://vindr-mammo/1.0.0",
        evidence={
            "provider_status_command_succeeded": command_succeeded,
            "access_status_json_valid": True,
            "authenticated": authenticated,
            "can_download": can_download,
            "download_invoked": False,
        },
        blockers=tuple(blockers),
    )


def probe_embed_open_data(
    *,
    executable: str = "aws",
    executable_lookup: Callable[[str], str | None] = shutil.which,
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 30.0,
) -> ProbeResult:
    connector = "aws-s3-head-bucket-v1"
    endpoint = "s3://embed-dataset-open"
    if executable_lookup(executable) is None:
        return _result(
            "embed-open-data", connector, "ACCESS_PENDING", endpoint,
            blockers=("AWS_CLI_NOT_INSTALLED_OR_NOT_ON_PATH", "HITI_LAB_APPROVAL_AND_CURRENT_CREDENTIALS_REQUIRED"),
        )
    passed, code, _ = _run_provider_command(
        [executable, "s3api", "head-bucket", "--bucket", "embed-dataset-open", "--region", "us-west-2"],
        runner=runner,
        timeout=timeout,
    )
    return _result(
        "embed-open-data", connector,
        "CONNECTIVITY_VERIFIED" if passed else "ACCESS_PENDING",
        endpoint,
        evidence={"bucket_head_check_passed": passed, "object_listing_invoked": False, "download_invoked": False},
        blockers=() if passed else (code, "HITI_LAB_APPROVAL_AND_CURRENT_CREDENTIALS_REQUIRED"),
    )


def probe_inbreast() -> ProbeResult:
    return _result(
        "inbreast",
        "local-inbreast-source-audit-v1",
        "BLOCKED",
        None,
        evidence={"remote_endpoint_assumed": False, "local_audit_adapter_implemented": True},
        blockers=(
            "WRITTEN_REUSE_RIGHTS_NOT_VERIFIED",
            "SOURCE_RELEASE_NOT_PINNED",
            "DICOM_XML_COORDINATE_SEMANTICS_REQUIRE_REVIEW",
        ),
    )


def probe_dataset(
    dataset_id: str,
    *,
    opener: Callable[..., Any] = urlopen,
    command_runner: Callable[..., Any] = subprocess.run,
    executable_lookup: Callable[[str], str | None] = shutil.which,
    timeout: float = 15.0,
) -> ProbeResult:
    if dataset_id == "mammo-mx-17740027":
        return probe_mammo_mx(opener=opener, timeout=timeout)
    if dataset_id == "vindr-mammo":
        return probe_vindr_mammo(executable_lookup=executable_lookup, runner=command_runner, timeout=max(timeout, 30.0))
    if dataset_id == "cbis-ddsm":
        return probe_cbis_ddsm(opener=opener, timeout=timeout)
    if dataset_id == "inbreast":
        return probe_inbreast()
    if dataset_id == "embed-open-data":
        return probe_embed_open_data(executable_lookup=executable_lookup, runner=command_runner, timeout=max(timeout, 30.0))
    raise ConnectivityProbeError("UNKNOWN_DATASET_ID")


def evaluate_go_decisions(
    probes: list[ProbeResult],
    *,
    gate_evidence: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    evidence = gate_evidence or {}
    expected = set(DATASET_IDS)
    actual = {item.dataset_id for item in probes}
    all_sources_connected = (
        actual == expected
        and len(probes) == len(DATASET_IDS)
        and all(item.status == "CONNECTIVITY_VERIFIED" for item in probes)
    )
    database_gates = (
        "approved_source_set",
        "source_rights_and_access_verified",
        "privacy_and_security_approved",
        "patient_identity_and_grouping_verified",
        "storage_and_identity_ports_operational",
        "dataset_contracts_validated",
        "experiment_provenance_operational",
        "ci_verified_on_exact_head",
    )
    database_go = all_sources_connected and all(evidence.get(key) is True for key in database_gates)
    ingestion_go = database_go and all(
        evidence.get(key) is True
        for key in ("authorized_sample_ingestion_verified", "sample_integrity_and_dicom_verified")
    )
    training_go = ingestion_go and all(
        evidence.get(key) is True
        for key in (
            "task_specific_annotation_reference_verified",
            "patient_level_splits_verified",
            "protocol_frozen",
            "training_authorized",
        )
    )
    return {
        "GO_FOR_DATABASE_CONNECTIVITY": "YES" if database_go else "NO",
        "GO_FOR_REAL_DATA_INGESTION": "YES" if ingestion_go else "NO",
        "GO_FOR_MODEL_TRAINING": "YES" if training_go else "NO",
    }


def build_probe_report(probes: list[ProbeResult]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "report_type": "ONCOPRECISION_READ_ONLY_DATASET_CONNECTIVITY_PROBE",
        "generated_at": _utc_now(),
        "probe_count": len(probes),
        "probes": [item.to_dict() for item in probes],
        "go_decisions": evaluate_go_decisions(probes),
        "limitations": [
            "A metadata or access probe is not a sample ingestion test.",
            "No patient image, annotation, crosswalk, DUA, credential, or secret is stored in this report.",
            "A provider access check does not prove patient-level identity, annotation validity, privacy approval, dataset admission, or training readiness.",
            "GO decisions remain NO until all independent gates are evidenced on the exact code and data versions.",
        ],
    }
