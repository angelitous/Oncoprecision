from __future__ import annotations

from oncoprecision_lab.dataset_adapters.base import AdapterResult
from oncoprecision_lab.dataset_adapters.tabular import TabularImageAdapter
from oncoprecision_lab.foundation.enums import AcquisitionType


class MammoMXAdapter(TabularImageAdapter):
    """Mammo-MX: FFDM, characterization cohort. One metadata CSV (one row per image).

    Column names of the real release are NOT assumed: run `inspect_columns()` first and map any
    unresolved field through `column_overrides`. BI-RADS / density scope is UNKNOWN until you set
    options `birads_scope` / `density_scope` after verifying it on the release documentation."""
    dataset_id = "mammo_mx"
    implementation_level = "SCHEMA_ASSUMPTION"
    REQUIRED = ("image_id", "patient_id")
    ACQUISITION_TYPE = AcquisitionType.FFDM_NATIVE
    COUNTRY = "MX"

    def read_annotations(self):
        return AdapterResult.unknown("regional annotations are not verified for this release; "
                                     "global categories must never be turned into boxes")

    def read_pathology(self):
        return AdapterResult.unavailable("no histopathology contract for this source; BI-RADS is not histopathology")
