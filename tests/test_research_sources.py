import hashlib

import pytest

from oncoprecision.research_sources import (
    SourceRetrievalError,
    retrieve_source_metadata,
    validate_source_url,
    validate_source_audit_registry,
)


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "text/html", url: str = "https://www.nature.com/test"):
        self.body = body
        self.headers = {"Content-Type": content_type}
        self.status = 200
        self.url = url

    def read(self, size: int) -> bytes:
        return self.body[:size]

    def geturl(self) -> str:
        return self.url

    def close(self) -> None:
        return None


class FakeOpener:
    def __init__(self, response):
        self.response = response

    def open(self, request, timeout):
        return self.response


def test_source_url_requires_https_and_allowlisted_publisher():
    assert validate_source_url("https://www.nature.com/articles/example#methods") == "https://www.nature.com/articles/example"
    with pytest.raises(SourceRetrievalError):
        validate_source_url("http://www.nature.com/article")
    with pytest.raises(SourceRetrievalError):
        validate_source_url("https://example.com/article")
    with pytest.raises(SourceRetrievalError):
        validate_source_url("https://user:pass@nature.com/article")


def test_metadata_retrieval_hashes_exact_bytes_without_returning_body():
    body = b"<html><head><title>Source title</title><meta name='citation_doi' content='10.1234/example'></head></html>"
    result = retrieve_source_metadata(
        "https://www.nature.com/test",
        opener=FakeOpener(FakeResponse(body)),
    )
    assert result["source_content_sha256"] == hashlib.sha256(body).hexdigest()
    assert result["metadata"]["title"] == "Source title"
    assert result["metadata"]["doi"] == "10.1234/example"
    assert "body" not in result


def test_retrieval_rejects_binary_pdf_and_large_pages():
    with pytest.raises(SourceRetrievalError, match="content type"):
        retrieve_source_metadata(
            "https://www.nature.com/test",
            opener=FakeOpener(FakeResponse(b"%PDF", "application/pdf")),
        )
    with pytest.raises(SourceRetrievalError, match="size limit"):
        retrieve_source_metadata(
            "https://www.nature.com/test",
            max_bytes=1024,
            opener=FakeOpener(FakeResponse(b"x" * 1025)),
        )


def test_retrieval_rejects_allowlisted_url_redirect_to_unknown_domain():
    with pytest.raises(SourceRetrievalError):
        retrieve_source_metadata(
            "https://www.nature.com/test",
            opener=FakeOpener(FakeResponse(b"<html/>", url="https://evil.example/test")),
        )


def test_source_audit_registry_has_strict_primary_source_linkage():
    import json
    from pathlib import Path
    from oncoprecision.research_os import _read_json, _validate_evidence_registry
    root = Path(__file__).resolve().parents[1]
    evidence = _read_json(root / "docs/research/registry/evidence_registry.json", "evidence")
    errors = _validate_evidence_registry(evidence, root, [])
    audit = json.loads((root / "docs/research/registry/source_audit_registry.json").read_text())
    assert validate_source_audit_registry(audit, errors) == []


def test_source_audit_registry_rejects_mismatched_canonical_evidence():
    import json
    from pathlib import Path
    from oncoprecision.research_os import _read_json, _validate_evidence_registry

    root = Path(__file__).resolve().parents[1]
    evidence = _read_json(root / "docs/research/registry/evidence_registry.json", "evidence")
    errors = []
    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    evidence_by_id = {item["evidence_id"]: item for item in evidence["evidence"]}
    audit = json.loads((root / "docs/research/registry/source_audit_registry.json").read_text())
    audit["source_records"][0]["canonical_reference"] = "https://example.org/not-the-source"
    linkage_errors = validate_source_audit_registry(
        audit, evidence_ids, evidence_records=evidence_by_id
    )
    assert any("canonical_reference differs" in item for item in linkage_errors)


def test_source_audit_registry_rejects_unhashable_enum_values_safely():
    import json
    from pathlib import Path
    from oncoprecision.research_os import _read_json, _validate_evidence_registry

    root = Path(__file__).resolve().parents[1]
    evidence = _read_json(root / "docs/research/registry/evidence_registry.json", "evidence")
    errors = []
    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    audit = json.loads((root / "docs/research/registry/source_audit_registry.json").read_text())
    audit["source_records"][0]["rights_status"] = ["UNSAFE"]
    audit["source_records"][0]["retrieval_status"] = {"state": "BAD"}
    audit_errors = validate_source_audit_registry(audit, evidence_ids)
    assert any("rights_status is unsupported" in item for item in audit_errors)
    assert any("retrieval_status is unsupported" in item for item in audit_errors)


def test_retrieval_allowlist_includes_primary_standards_domains():
    assert validate_source_url(
        "https://dicom.nema.org/medical/dicom/current/output/chtml/part04/sect_B.5.html"
    )
    assert validate_source_url(
        "https://www-pub.iaea.org/MTCD/Publications/PDF/PUB2021_web.pdf"
    )



def test_dataset_rights_registry_distinguishes_restricted_from_credentialed_access():
    import json
    from pathlib import Path
    from oncoprecision.research_os import _read_json, _validate_evidence_registry

    root = Path(__file__).resolve().parents[1]
    evidence = _read_json(root / "docs/research/registry/evidence_registry.json", "evidence")
    errors = []
    evidence_ids = _validate_evidence_registry(evidence, root, errors)
    records = json.loads(
        (root / "docs/research/registry/source_audit_registry.json").read_text(encoding="utf-8")
    )
    by_id = {item["source_id"]: item for item in records["source_records"]}
    assert by_id["vindr-mammo-physionet"]["rights_status"] == (
        "RESTRICTED_REGISTERED_USER_AND_DUA"
    )
    assert by_id["vindr-mammo-physionet"]["canonical_reference"] == (
        "https://physionet.org/content/vindr-mammo/1.0.0/"
    )
    assert validate_source_audit_registry(records, evidence_ids) == []


def test_dataset_compatibility_keeps_patient_and_reference_gates_explicit():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    registry = json.loads(
        (
            root
            / "docs"
            / "research"
            / "registry"
            / "task_dataset_compatibility.json"
        ).read_text(encoding="utf-8")
    )
    datasets = {item["dataset_id"]: item for item in registry["datasets"]}
    vindr = datasets["vindr-mammo"]
    inbreast = datasets["inbreast"]
    cbis = datasets["cbis-ddsm"]

    assert vindr["access_state"] == "RESTRICTED_REGISTERED_USER_AND_SIGNED_DUA_REQUIRED"
    assert any("longitudinal patient identifier" in item for item in vindr["known_constraints"])
    assert inbreast["access_state"] == "INSTITUTIONAL_APPROVAL_AND_WRITTEN_RIGHTS_TERMS_REQUIRED"
    assert any("no specific licensing terms" in item for item in inbreast["known_constraints"])
    assert any("6,671 DICOM PatientIDs" in item for item in cbis["known_constraints"])
