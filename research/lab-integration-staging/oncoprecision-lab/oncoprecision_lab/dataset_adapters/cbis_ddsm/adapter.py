from __future__ import annotations

from oncoprecision_lab.canonical.annotation import AnnotationRecord, MaskRef
from oncoprecision_lab.canonical.base import make_canonical_id
from oncoprecision_lab.canonical.pathology import PathologyLinkage, PathologyRecord
from oncoprecision_lab.canonical.vocab import normalize_birads
from oncoprecision_lab.dataset_adapters.base import AdapterResult
from oncoprecision_lab.dataset_adapters.tabular import TabularImageAdapter, parse_laterality, read_csv
from oncoprecision_lab.foundation.enums import (
    AcquisitionType, AnnotationKind, AssertionState, Availability, Check, DiagnosisCategory, FindingCategory,
    Laterality, LabelScope, LinkageStatus, LocalizationBasis, Severity, VerificationLevel)
from oncoprecision_lab.foundation.hashing import sha256_json
from oncoprecision_lab.foundation.provenance import Provenance, is_unsafe_path
from oncoprecision_lab.ingestion.pathology_ingestion import apply_linkage_audit, parse_diagnosis


class CBISDDSMAdapter(TabularImageAdapter):
    """CBIS-DDSM (digitized screen film: a separate acquisition domain, never merged with FFDM).
    metadata_csv is one of the *case_description* CSVs: one row per abnormality, so image rows repeat."""
    dataset_id = "cbis_ddsm"
    implementation_level = "SCHEMA_ASSUMPTION"
    REQUIRED = ("patient_id", "file_path")
    ACQUISITION_TYPE = AcquisitionType.SCREEN_FILM_DIGITIZED
    COUNTRY = "US"
    ALLOW_REPEATED_IMAGE_ROWS = True
    ALIASES = {
        "laterality": ("left or right breast",), "view": ("image view",), "abnormality_id": ("abnormality id",),
        "abnormality_type": ("abnormality type",), "assessment": ("assessment",), "pathology": ("pathology",),
        "roi_mask_path": ("roi mask file path",), "file_path": ("image file path",),
        "density": ("breast density", "breast_density"),
    }

    def __init__(self, config) -> None:
        super().__init__(config)
        self._masked: set[str] = set()

    def image_source_id(self, vals):
        fp = vals.get("file_path")
        return fp.replace("\\", "/").split("/")[0] if fp else None

    def _pre_build(self, rows, cols):
        fp, mk = cols.get("file_path"), cols.get("roi_mask_path")
        if fp and mk:
            for r in rows:
                if (r.get(mk) or "").strip() and (r.get(fp) or "").strip():
                    self._masked.add(r[fp].strip().replace("\\", "/").split("/")[0])

    def localization_for(self, vals, image_src):
        if image_src in self._masked:
            return AssertionState.POSITIVE, LocalizationBasis.ANNOTATED
        return AssertionState.UNKNOWN, LocalizationBasis.NO_ANNOTATION_SOURCE

    def _lesion_cid(self, entry) -> str | None:
        v = entry["vals"]
        if not v.get("roi_mask_path"):
            return None
        return make_canonical_id(self.dataset_id, "annotation", f"{entry['image_src']}#{v.get('abnormality_id') or entry['lineno']}")

    def read_annotations(self):
        built, out, seen = self._build(), [], set()
        for e in built["entries"]:
            v = e["vals"]
            cid = self._lesion_cid(e)
            if cid is None or cid in seen:
                continue
            path = v["roi_mask_path"].replace("\\", "/")
            if is_unsafe_path(path):
                self.issue(Severity.WARNING, "UNSAFE_MASK_PATH", "mask path dropped (privacy)", f"line {e['lineno']}")
                continue
            seen.add(cid)
            kind = (v.get("abnormality_type") or "").lower()
            cat = FindingCategory.CALCIFICATION if "calc" in kind else (
                FindingCategory.MASS if "mass" in kind else FindingCategory.UNMAPPED)
            out.append(AnnotationRecord(
                dataset_id=self.dataset_id, source_record_id=cid.split("/", 2)[2], source_version=self.config.release,
                source_hash=sha256_json(v), provenance=Provenance(parser=self.parser_id, origin_file=built["rel"],
                                                                   origin_locator=f"line {e['lineno']}"),
                image_id=e["image_cid"], kind=AnnotationKind.MASK, geometry=MaskRef(path=path),
                finding_categories=(cat,), finding_birads=normalize_birads(v.get("assessment")),
                source_label_raw=v.get("abnormality_type")))
        return AdapterResult.ok(out)

    def read_pathology(self):
        built, records = self._build(), []
        for e in built["entries"]:
            v = e["vals"]
            if not v.get("pathology"):
                continue
            lat = e["laterality"]
            breast_ids = built["breast_index"].get((e["patient_src"], lat.value), [])
            lesion = self._lesion_cid(e)
            records.append(PathologyRecord(
                dataset_id=self.dataset_id, source_record_id=f"{e['patient_src']}|{lat.value}|{v.get('abnormality_id') or e['lineno']}|{e['lineno']}",
                source_version=self.config.release, source_hash=sha256_json(v),
                provenance=Provenance(parser=self.parser_id, origin_file=built["rel"], origin_locator=f"line {e['lineno']}"),
                patient_id=e["patient_cid"], scope=LabelScope.LESION, diagnosis=parse_diagnosis(v["pathology"]),
                laterality=lat, linkage=PathologyLinkage(status=LinkageStatus.UNVERIFIED,
                                                         breast_id=breast_ids[0] if len(breast_ids) == 1 else None,
                                                         lesion_id=lesion),
                verification=VerificationLevel.SOURCE_DECLARED,
                completeness=Availability.AVAILABLE if lat is not Laterality.UNKNOWN else Availability.PARTIAL,
                source_diagnosis_term=v["pathology"]))
        audit_rel = self.config.options.get("linkage_audit_csv")
        if audit_rel:
            _, audit_rows = read_csv(self.config.root / audit_rel)
            records, _ = apply_linkage_audit(records, audit_rows, audit_ref=audit_rel)
        return AdapterResult.ok(records) if records else AdapterResult.unavailable("no pathology column populated")
