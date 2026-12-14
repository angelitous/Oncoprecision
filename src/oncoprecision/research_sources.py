"""Controlled metadata retrieval and audit contracts for research sources.

This module retrieves small, allowlisted publisher/standards metadata pages only.
It never downloads datasets, PDFs, DICOM, images or arbitrary internet content.
The byte digest identifies the exact fetched representation, not the truth of
the content or a publisher's legal authority.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from html.parser import HTMLParser
import hashlib
import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
)

SCHEMA_VERSION = "1.0"
SOURCE_AUDIT_REGISTRY_ID = "ONCOPRECISION-SOURCE-AUDIT-REGISTRY"
MAX_SOURCE_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 15
_ALLOWED_CONTENT_TYPES = {
    "text/html", "application/json", "application/ld+json",
    "application/xml", "text/xml", "text/plain",
}
_ALLOWED_HOSTS = {
    "bipm.org", "cancerimagingarchive.net", "dicom.nema.org", "dicomstandard.org",
    "doi.org", "iaea.org", "iopscience.iop.org", "mdpi.com",
    "nature.com", "physionet.org", "pubmed.ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov", "pubs.rsna.org", "rsna.org",
    "zenodo.org", "accessdata.fda.gov", "www-pub.iaea.org",
}
_SOURCE_TYPES = {"ARTICLE", "STANDARD", "DATASET", "DOCUMENTATION"}
_REVIEW_SCOPES = {"METADATA_ONLY", "ABSTRACT_AND_KEY_SECTIONS", "SELECTED_SECTIONS_AND_FIGURES"}
_RIGHTS_STATES = {
    "LICENSE_RECORDED_NOT_LEGAL_REVIEW",
    "RESTRICTED_REGISTERED_USER_AND_DUA",
    "RESTRICTED_CREDENTIAL_AND_DUA",
    "STANDARD_COPYRIGHT_OR_ACCESS",
    "INSTITUTIONAL_APPROVAL_REQUIRED",
    "NOT_APPLICABLE",
}
_RETRIEVAL_STATES = {
    "BROWSER_REVIEWED_NO_RAW_HASH",
    "FETCHED_METADATA_HASHED",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SourceRetrievalError(ValueError):
    """Raised when source retrieval violates the controlled retrieval policy."""


def _is_allowed_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.rstrip(".").lower()
    return any(
        normalized == allowed or normalized.endswith("." + allowed)
        for allowed in _ALLOWED_HOSTS
    )


def validate_source_url(url: str) -> str:
    """Return a normalized safe URL or reject it before any network operation."""
    if not isinstance(url, str) or not url.strip() or any(ch.isspace() for ch in url):
        raise SourceRetrievalError("Source URL must be a non-empty URL without whitespace.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise SourceRetrievalError("Source URL is malformed.") from exc
    if (
        parsed.scheme.lower() != "https"
        or not _is_allowed_host(parsed.hostname)
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or not parsed.path
    ):
        raise SourceRetrievalError("Source URL is outside the HTTPS publisher allowlist.")
    return parsed._replace(fragment="").geturl()


class _AllowlistedRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        target = validate_source_url(urljoin(request.full_url, new_url))
        return super().redirect_request(
            request, file_pointer, code, message, headers, target
        )


class _MetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title_parts: list[str] = []
        self.metadata: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs}
        if tag.lower() == "title":
            self.in_title = True
        elif tag.lower() == "meta":
            key = (values.get("name") or values.get("property") or values.get("itemprop") or "").lower()
            content = values.get("content")
            if key and content:
                self.metadata.setdefault(key, content.strip())
        elif tag.lower() == "link" and "canonical" in (values.get("rel") or "").lower():
            href = values.get("href")
            if href:
                self.metadata.setdefault("canonical_url", href.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title and data.strip():
            self.title_parts.append(data.strip())


def _extract_page_metadata(content_type: str, body: bytes) -> dict[str, Any]:
    if content_type in {"application/json", "application/ld+json"}:
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"parse_status": "UNPARSED_JSON"}
        if isinstance(decoded, dict):
            return {
                "parse_status": "JSON_METADATA",
                "title": decoded.get("title") or decoded.get("name"),
                "doi": decoded.get("doi") or decoded.get("DOI"),
                "version": decoded.get("version"),
                "license": decoded.get("license"),
                "published_date": decoded.get("publication_date") or decoded.get("datePublished"),
            }
        return {"parse_status": "JSON_NON_OBJECT"}
    if content_type == "text/html":
        parser = _MetadataParser()
        try:
            parser.feed(body.decode("utf-8", errors="replace"))
        except Exception:
            return {"parse_status": "HTML_PARSE_PARTIAL"}
        metadata = parser.metadata
        return {
            "parse_status": "HTML_METADATA",
            "title": " ".join(parser.title_parts).strip() or metadata.get("citation_title") or metadata.get("og:title"),
            "doi": metadata.get("citation_doi") or metadata.get("dc.identifier"),
            "license": metadata.get("license") or metadata.get("dc.rights"),
            "published_date": metadata.get("citation_publication_date") or metadata.get("article:published_time"),
            "canonical_url": metadata.get("canonical_url"),
        }
    return {"parse_status": "TEXT_OR_XML_METADATA_ONLY"}


def retrieve_source_metadata(
    url: str,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_SOURCE_BYTES,
    opener: Any | None = None,
) -> dict[str, Any]:
    """Fetch a bounded publisher metadata page and return provenance, never its body."""
    safe_url = validate_source_url(url)
    if not isinstance(timeout_seconds, int) or timeout_seconds < 1 or timeout_seconds > 60:
        raise SourceRetrievalError("Timeout must be an integer between 1 and 60 seconds.")
    if not isinstance(max_bytes, int) or max_bytes < 1024 or max_bytes > MAX_SOURCE_BYTES:
        raise SourceRetrievalError("Maximum source size must be between 1 KiB and 2 MiB.")
    if opener is None:
        opener = build_opener(_AllowlistedRedirectHandler())
    request = Request(
        safe_url,
        headers={
            "User-Agent": "OncoPrecision-ResearchSourceRegistry/1.0",
            "Accept": "text/html,application/json,application/xml,text/plain;q=0.8",
        },
        method="GET",
    )
    response = None
    try:
        response = opener.open(request, timeout=timeout_seconds)
        status = int(getattr(response, "status", 200))
        if status != 200:
            raise SourceRetrievalError(f"Source returned HTTP status {status}.")
        headers = response.headers
        raw_content_type = headers.get("Content-Type", "") if headers is not None else ""
        content_type = raw_content_type.split(";", 1)[0].strip().lower()
        if content_type not in _ALLOWED_CONTENT_TYPES:
            raise SourceRetrievalError("Source content type is not permitted for metadata retrieval.")
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise SourceRetrievalError("Source metadata page exceeds the configured size limit.")
        final_url = validate_source_url(response.geturl())
    except SourceRetrievalError:
        raise
    except Exception as exc:
        raise SourceRetrievalError(f"Source retrieval failed ({type(exc).__name__}).") from exc
    finally:
        if response is not None:
            close = getattr(response, "close", None)
            if callable(close):
                close()

    metadata = _extract_page_metadata(content_type, body)
    return {
        "schema_version": SCHEMA_VERSION,
        "retrieval_status": "FETCHED_METADATA_HASHED",
        "requested_url": safe_url,
        "final_url": final_url,
        "publisher_domain": (urlsplit(final_url).hostname or "").lower(),
        "http_status": status,
        "content_type": content_type,
        "content_length": len(body),
        "source_content_sha256": hashlib.sha256(body).hexdigest(),
        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "metadata": metadata,
        "limitations": [
            "The SHA-256 identifies the exact fetched response bytes; it is not a cryptographic publisher signature.",
            "Only a bounded metadata page was fetched. No PDF, image, DICOM object or dataset payload was downloaded.",
            "Metadata retrieval does not establish scientific validity, license sufficiency, ethics approval or dataset access rights.",
            "The retrieved page content is not stored by this command.",
        ],
    }


def validate_source_audit_registry(
    value: dict[str, Any],
    evidence_ids: set[str],
    *,
    evidence_records: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Validate source provenance and exact linkage to canonical evidence records."""
    errors: list[str] = []
    root_fields = {"schema_version", "registry_id", "source_records"}
    if not isinstance(value, dict) or set(value) != root_fields:
        return ["source_audit_registry must contain exactly schema_version, registry_id and source_records."]
    if value.get("schema_version") != SCHEMA_VERSION:
        errors.append("source_audit_registry.schema_version is unsupported.")
    if value.get("registry_id") != SOURCE_AUDIT_REGISTRY_ID:
        errors.append("source_audit_registry.registry_id is invalid.")
    records = value.get("source_records")
    if not isinstance(records, list) or not records:
        return errors + ["source_audit_registry.source_records must be a non-empty array."]

    fields = {
        "source_id", "evidence_id", "source_type", "title", "canonical_reference",
        "canonical_identifier", "version", "published_on", "retrieved_on",
        "publisher_domain", "retrieval_status", "metadata_review_status",
        "content_review_status", "source_content_sha256", "rights_status",
        "claim_scope", "limitations",
    }
    seen: set[str] = set()
    linked: set[str] = set()
    for index, record in enumerate(records):
        label = f"source_audit_registry.source_records[{index}]"
        if not isinstance(record, dict) or set(record) != fields:
            errors.append(f"{label} has missing or unknown fields.")
            continue

        source_id = record["source_id"]
        evidence_id = record["evidence_id"]
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", source_id):
            errors.append(f"{label}.source_id must be kebab-case.")
        elif source_id in seen:
            errors.append(f"{label}.source_id is duplicated.")
        else:
            seen.add(source_id)

        if not isinstance(evidence_id, str) or evidence_id not in evidence_ids:
            errors.append(f"{label}.evidence_id does not resolve to the evidence registry.")
        elif evidence_id in linked:
            errors.append(f"{label}.evidence_id is linked by more than one source record.")
        else:
            linked.add(evidence_id)

        source_type = record["source_type"]
        if not isinstance(source_type, str) or source_type not in _SOURCE_TYPES:
            errors.append(f"{label}.source_type is unsupported.")

        for key in (
            "title", "canonical_reference", "canonical_identifier", "version",
            "retrieved_on", "publisher_domain", "claim_scope",
        ):
            if not isinstance(record[key], str) or not record[key].strip():
                errors.append(f"{label}.{key} must be non-empty.")

        reference = record["canonical_reference"]
        parsed = None
        if isinstance(reference, str):
            try:
                parsed = urlsplit(reference)
                if (
                    parsed.scheme.lower() != "https"
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.password is not None
                    or parsed.port not in (None, 443)
                ):
                    raise ValueError
            except ValueError:
                errors.append(f"{label}.canonical_reference must be a safe HTTPS primary-source URL.")
        if parsed is not None and parsed.hostname:
            expected_domain = parsed.hostname.lower()
            domain = record["publisher_domain"]
            if not isinstance(domain, str) or domain.lower() != expected_domain:
                errors.append(f"{label}.publisher_domain does not match the canonical URL host.")

        for key in ("published_on", "retrieved_on"):
            value_date = record[key]
            if value_date is None and key == "published_on":
                continue
            try:
                date.fromisoformat(value_date)
            except (TypeError, ValueError):
                errors.append(f"{label}.{key} must be an ISO date or null for published_on.")

        retrieval_status = record["retrieval_status"]
        if not isinstance(retrieval_status, str) or retrieval_status not in _RETRIEVAL_STATES:
            errors.append(f"{label}.retrieval_status is unsupported.")
        if record["metadata_review_status"] != "REVIEWED":
            errors.append(f"{label}.metadata_review_status must be REVIEWED for a seed audit record.")
        content_review_status = record["content_review_status"]
        if not isinstance(content_review_status, str) or content_review_status not in _REVIEW_SCOPES:
            errors.append(f"{label}.content_review_status is unsupported.")

        digest = record["source_content_sha256"]
        if digest is None:
            if retrieval_status != "BROWSER_REVIEWED_NO_RAW_HASH":
                errors.append(f"{label} requires a response hash for fetched metadata.")
        elif not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
            errors.append(f"{label}.source_content_sha256 must be a SHA-256 digest or null.")

        rights_status = record["rights_status"]
        if not isinstance(rights_status, str) or rights_status not in _RIGHTS_STATES:
            errors.append(f"{label}.rights_status is unsupported.")

        limitations = record["limitations"]
        if not isinstance(limitations, list) or not limitations or any(
            not isinstance(item, str) or not item.strip() for item in limitations
        ):
            errors.append(f"{label}.limitations must be a non-empty string array.")

        if evidence_records is not None and isinstance(evidence_id, str):
            linked_evidence = evidence_records.get(evidence_id)
            if linked_evidence is None:
                errors.append(f"{label} does not resolve to an evidence record.")
            else:
                comparisons = {
                    "source_type": linked_evidence.get("source_type"),
                    "title": linked_evidence.get("title"),
                    "canonical_reference": linked_evidence.get("reference"),
                    "canonical_identifier": linked_evidence.get("source_version"),
                    "version": linked_evidence.get("source_version"),
                    "claim_scope": linked_evidence.get("claim"),
                }
                for key, expected in comparisons.items():
                    if record.get(key) != expected:
                        errors.append(f"{label}.{key} differs from the canonical evidence record.")

    if evidence_records is not None:
        expected_external_ids = {
            identifier
            for identifier, record in evidence_records.items()
            if record.get("source_type") != "INTERNAL_IMPLEMENTATION"
        }
        missing = sorted(expected_external_ids - linked)
        unexpected = sorted(linked - expected_external_ids)
        if missing:
            errors.append("Source audit registry is missing external evidence IDs: " + ", ".join(missing) + ".")
        if unexpected:
            errors.append("Source audit registry contains non-external or unknown evidence IDs.")

    return errors
