import hashlib
from types import SimpleNamespace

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
