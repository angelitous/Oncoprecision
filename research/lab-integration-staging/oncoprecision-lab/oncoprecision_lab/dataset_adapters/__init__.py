from __future__ import annotations

from oncoprecision_lab.dataset_adapters.base import AdapterConfig, AdapterResult, DatasetAdapter
from oncoprecision_lab.dataset_adapters.cbis_ddsm.adapter import CBISDDSMAdapter
from oncoprecision_lab.dataset_adapters.cmmd.adapter import CMMDAdapter
from oncoprecision_lab.dataset_adapters.inbreast.adapter import INbreastAdapter
from oncoprecision_lab.dataset_adapters.mammo_mx.adapter import MammoMXAdapter
from oncoprecision_lab.dataset_adapters.vindr_mammo.adapter import VinDrMammoAdapter

ADAPTERS = {a.dataset_id: a for a in (MammoMXAdapter, VinDrMammoAdapter, INbreastAdapter,
                                      CBISDDSMAdapter, CMMDAdapter)}


def create_adapter(dataset_id: str, config: AdapterConfig) -> DatasetAdapter:
    try:
        return ADAPTERS[dataset_id](config)
    except KeyError:
        raise KeyError(f"no adapter for dataset {dataset_id!r}; available: {sorted(ADAPTERS)}") from None
