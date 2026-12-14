"""Dataset catalog and secure local-access adapters for OncoPrecision."""

from .catalog import DatasetSpec, get_dataset, list_datasets
from .vindr_mammo import (
    VindrAuditReport,
    VindrLoadedSample,
    audit_vindr_mammo,
    iter_vindr_records,
    load_vindr_sample,
)

__all__ = [
    "DatasetSpec",
    "VindrAuditReport",
    "VindrLoadedSample",
    "audit_vindr_mammo",
    "get_dataset",
    "iter_vindr_records",
    "list_datasets",
    "load_vindr_sample",
]
