from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DatasetSpec:
    slug: str
    title: str
    version: str | None
    source: str
    access_class: str
    license_name: str
    doi: str | None
    adapter: str
    status: str
    notes: tuple[str, ...] = ()


_DATASETS = {
    "vindr-mammo": DatasetSpec(
        slug="vindr-mammo",
        title="VinDr-Mammo",
        version="1.0.0",
        source="PhysioNet",
        access_class="RESTRICTED_DUA",
        license_name="PhysioNet Restricted Health Data License 1.5.0",
        doi="10.13026/br2v-7517",
        adapter="physionet_cli",
        status="CONNECTOR_IMPLEMENTED_ACCESS_REQUIRED",
        notes=(
            "5,000 four-view exams; DICOM images under images/<study_id>/<image_id>.dicom.",
            "Original breast-level_annotations.csv, finding_annotations.csv and metadata.csv are preserved.",
            "Do not share account access; authenticate locally as the individual licensee.",
        ),
    ),
    "mammo-mx": DatasetSpec(
        slug="mammo-mx",
        title="Mammo-MX",
        version="1.0.0",
        source="Zenodo",
        access_class="OPEN_LICENSE_REVIEW_REQUIRED",
        license_name="CC BY 4.0 (record declaration)",
        doi="10.5281/zenodo.17740027",
        adapter="existing_zenodo_connector",
        status="EXISTING_CONNECTOR_REUSE",
        notes=(
            "Reuse scripts/acquire_mammo_mx.py; do not create a duplicate downloader.",
            "Existing connector currently limits acquisition to B0.zip and Metadata.csv.",
        ),
    ),
    "cbis-ddsm": DatasetSpec(
        slug="cbis-ddsm",
        title="CBIS-DDSM",
        version=None,
        source="TCIA / DDSM distribution",
        access_class="SOURCE_SPECIFIC_REVIEW",
        license_name="REQUIRES_SOURCE_AND_VERSION_VERIFICATION",
        doi=None,
        adapter="local_import_pending_source_adapter",
        status="LOCAL_IMPORT_CONTRACT_READY_REMOTE_ADAPTER_PENDING",
        notes=(
            "Do not assume one canonical archive or license across mirrors.",
            "Requires verified source endpoint, release/version, manifest and usage terms.",
        ),
    ),
    "inbreast": DatasetSpec(
        slug="inbreast",
        title="INbreast",
        version=None,
        source="Original institutional distribution",
        access_class="REQUEST_AND_LICENSE_REVIEW",
        license_name="REQUIRES_WRITTEN_ACCESS_TERMS",
        doi=None,
        adapter="local_import_pending_source_adapter",
        status="LOCAL_IMPORT_CONTRACT_READY_REMOTE_ADAPTER_PENDING",
        notes=(
            "Do not scrape mirrors or infer redistribution permission.",
            "Requires authorized transfer, terms, checksum inventory and version declaration.",
        ),
    ),
}


def list_datasets() -> tuple[DatasetSpec, ...]:
    return tuple(_DATASETS[key] for key in sorted(_DATASETS))


def get_dataset(slug: str) -> DatasetSpec:
    try:
        return _DATASETS[slug.lower()]
    except KeyError as exc:
        raise ValueError(f"Unknown dataset slug: {slug}") from exc
