from __future__ import annotations

from oncoprecision_lab.canonical.base import make_canonical_id
from oncoprecision_lab.canonical.pathology import PathologyLinkage, PathologyRecord
from oncoprecision_lab.dataset_adapters.base import AdapterResult
from oncoprecision_lab.dataset_adapters.tabular import (
    TabularImageAdapter, cell, parse_laterality, read_csv, resolve_columns)
from oncoprecision_lab.foundation.enums import (
    AcquisitionType, Availability, Check, DiagnosisCategory, Laterality, LabelScope, LinkageStatus, Severity,
    VerificationLevel)
from oncoprecision_lab.foundation.errors import SourceIntegrityError
from oncoprecision_lab.foundation.hashing import sha256_json
from oncoprecision_lab.foundation.provenance import Provenance
from oncoprecision_lab.ingestion.pathology_ingestion import (
    apply_linkage_audit, parse_diagnosis, parse_subtype)

CLINICAL_ALIASES = {
    "patient_id": ("patient_id", "id1", "subject_id"),
    "laterality": ("laterality", "leftright", "left_right", "side"),
    "diagnosis": ("diagnosis", "classification", "pathology", "benign_malignant"),
    "subtype": ("subtype", "molecular_subtype"),
}


class CMMDAdapter(TabularImageAdapter):
    """CMMD: image table (metadata_csv) + clinical table (options.clinical_csv, exported to CSV).
    A clinical row gives patient, side and diagnosis. That is NOT lesion identity: every record is
    UNVERIFIED until an audit table (options.linkage_audit_csv) states the temporal relation."""
    dataset_id = "cmmd"
    implementation_level = "SCHEMA_ASSUMPTION"
    REQUIRED = ("image_id", "patient_id")
    ACQUISITION_TYPE = AcquisitionType.FFDM_NATIVE
    COUNTRY = "CN"

    def read_pathology(self):
        rel = self.config.options.get("clinical_csv")
        if not rel:
            return AdapterResult.unavailable("options.clinical_csv not configured")
        path = self.config.root / rel
        if not path.is_file():
            raise SourceIntegrityError(f"clinical file not found: {rel}")
        header, rows = read_csv(path)
        cols = resolve_columns(header, CLINICAL_ALIASES, dict(self.config.options.get("clinical_overrides", {})),
                               ("patient_id", "diagnosis"))
        built = self._build()
        records = []
        for lineno, row in enumerate(rows, start=2):
            vals = {k: cell(row, c) for k, c in cols.items() if c}
            pat_src = vals.get("patient_id")
            if not pat_src:
                continue
            lat = parse_laterality(vals.get("laterality"))
            diag = parse_diagnosis(vals.get("diagnosis"))
            breast_ids = built["breast_index"].get((pat_src, lat.value), [])
            complete = lat is not Laterality.UNKNOWN and diag is not DiagnosisCategory.UNKNOWN
            if pat_src not in built["patients"]:
                self.issue(Severity.WARNING, "PATHOLOGY_WITHOUT_IMAGES", f"patient {pat_src!r} has pathology but no images",
                           f"{rel}:line {lineno}", Check.PATHOLOGY_LINKAGE)
            records.append(PathologyRecord(
                dataset_id=self.dataset_id, source_record_id=f"{pat_src}|{lat.value}|{lineno}",
                source_version=self.config.release, source_hash=sha256_json(row),
                provenance=Provenance(parser=self.parser_id, origin_file=rel, origin_locator=f"line {lineno}"),
                patient_id=make_canonical_id(self.dataset_id, "patient", pat_src),
                scope=LabelScope.BREAST if lat is not Laterality.UNKNOWN else LabelScope.PATIENT,
                diagnosis=diag, laterality=lat,
                linkage=PathologyLinkage(status=LinkageStatus.UNVERIFIED,
                                         breast_id=breast_ids[0] if len(breast_ids) == 1 else None),
                molecular_subtype=parse_subtype(vals.get("subtype")),
                verification=VerificationLevel.SOURCE_DECLARED,
                completeness=Availability.AVAILABLE if complete else Availability.PARTIAL,
                source_diagnosis_term=vals.get("diagnosis")))
        audit_rel = self.config.options.get("linkage_audit_csv")
        if audit_rel:
            _, audit_rows = read_csv(self.config.root / audit_rel)
            records, unmatched = apply_linkage_audit(records, audit_rows, audit_ref=audit_rel)
            for row in unmatched:
                self.issue(Severity.WARNING, "AUDIT_ROW_UNMATCHED", f"audit row matched no pathology record: {row}",
                           audit_rel, Check.PATHOLOGY_LINKAGE)
        return AdapterResult.ok(records)
