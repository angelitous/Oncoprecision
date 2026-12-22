from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from oncoprecision_lab.canonical.annotation import AnnotationRecord, BoundingBox
from oncoprecision_lab.canonical.base import make_canonical_id
from oncoprecision_lab.canonical.vocab import normalize_birads, normalize_finding_category
from oncoprecision_lab.dataset_adapters.base import AdapterResult
from oncoprecision_lab.dataset_adapters.tabular import (
    TabularImageAdapter, cell, parse_float, parse_list_literal, read_csv, resolve_columns)
from oncoprecision_lab.foundation.enums import (
    AcquisitionType, AnnotationKind, AssertionState, Check, FindingCategory, LabelScope, LocalizationBasis,
    Severity, VerificationLevel)
from oncoprecision_lab.foundation.hashing import sha256_json
from oncoprecision_lab.foundation.provenance import Provenance

FINDING_ALIASES = {
    "image_id": ("image_id",),
    "finding_categories": ("finding_categories", "categories"),
    "finding_birads": ("finding_birads",),
    "xmin": ("xmin",), "ymin": ("ymin",), "xmax": ("xmax",), "ymax": ("ymax",),
}
_SUSPICIOUS = {"3", "4", "4A", "4B", "4C", "5"}


@dataclass(frozen=True)
class _Finding:
    line: int
    categories: tuple[FindingCategory, ...]
    birads: Optional[str]
    box: Optional[BoundingBox]
    raw: Optional[str]


class VinDrMammoAdapter(TabularImageAdapter):
    """VinDr-Mammo. breast-level table = one row per image; findings table = boxes.

    Source semantics encoded here (verify against the release documentation):
      * BI-RADS 1  -> localization EXPLICIT_NEGATIVE (source declares no finding)
      * BI-RADS 2  -> localization NOT_ANNOTATED     (benign findings were NOT boxed; NOT a negative)
      * BI-RADS 3-5 without a box on this image -> UNKNOWN (an annotation was expected but is absent)
      * grouping unit is the exam: there is no patient identifier across exams."""
    dataset_id = "vindr_mammo"
    implementation_level = "SCHEMA_ASSUMPTION"
    DEFAULT_METADATA_CSV = "breast-level_annotations.csv"
    REQUIRED = ("image_id", "study_id")
    ACQUISITION_TYPE = AcquisitionType.FFDM_NATIVE
    COUNTRY = "VN"
    DEFAULT_LABEL_SCOPE = LabelScope.BREAST
    LABEL_VERIFICATION = VerificationLevel.EXPERT_CONSENSUS
    ALIASES = {"patient_id": ()}   # VinDr exposes no patient id; the column must not be guessed

    def __init__(self, config) -> None:
        super().__init__(config)
        self._f: Optional[dict[str, list[_Finding]]] = None
        self._findings_rel: Optional[str] = None

    @property
    def _aliases(self):
        aliases = dict(super()._aliases)
        aliases.pop("patient_id", None)
        return aliases

    def image_path(self, vals):
        tpl = self.config.options.get("image_path_template", "images/{study_id}/{image_id}.dicom")
        if vals.get("study_id") and vals.get("image_id"):
            return tpl.format(study_id=vals["study_id"], image_id=vals["image_id"])
        return None

    def _findings(self) -> dict[str, list[_Finding]]:
        if self._f is not None:
            return self._f
        rel = self.config.options.get("findings_csv", "finding_annotations.csv")
        self._findings_rel = rel
        path = self.config.root / rel
        self._f = {}
        if not path.is_file():
            self.issue(Severity.WARNING, "FINDINGS_FILE_MISSING", f"{rel} not found: no boxes available",
                       check_id=Check.ANNOTATION_COVERAGE)
            return self._f
        header, rows = read_csv(path)
        cols = resolve_columns(header, FINDING_ALIASES, {}, ("image_id",))
        for lineno, row in enumerate(rows, start=2):
            vals = {k: cell(row, c) for k, c in cols.items() if c}
            img = vals.get("image_id")
            if not img:
                continue
            cats = tuple(normalize_finding_category(c) for c in parse_list_literal(vals.get("finding_categories")))
            coords = [parse_float(vals.get(k)) for k in ("xmin", "ymin", "xmax", "ymax")]
            box = BoundingBox(*coords) if all(c is not None for c in coords) else None
            if box is None and any(c is not None for c in coords):
                self.issue(Severity.WARNING, "PARTIAL_BOX", "some but not all box coordinates present; ignored",
                           f"{rel}:line {lineno}", Check.GEOMETRY_VALIDITY)
            self._f.setdefault(img, []).append(
                _Finding(lineno, cats, normalize_birads(vals.get("finding_birads")), box, vals.get("finding_categories")))
        return self._f

    def localization_for(self, vals, image_src):
        fs = self._findings().get(image_src, [])
        if any(f.box is not None for f in fs):
            return AssertionState.POSITIVE, LocalizationBasis.ANNOTATED
        birads = normalize_birads(vals.get("birads"))
        if birads == "1":
            return AssertionState.EXPLICIT_NEGATIVE, LocalizationBasis.SOURCE_DECLARES_NO_FINDING
        if birads == "2":
            return AssertionState.NOT_ANNOTATED, LocalizationBasis.SOURCE_DECLARES_UNBOXED_FINDINGS
        if birads in _SUSPICIOUS:
            self.issue(Severity.WARNING, "EXPECTED_ANNOTATION_ABSENT",
                       f"image {image_src!r} belongs to a BI-RADS {birads} breast but has no box",
                       check_id=Check.ANNOTATION_COVERAGE)
            return AssertionState.UNKNOWN, LocalizationBasis.EXPECTED_ANNOTATION_ABSENT
        return AssertionState.UNKNOWN, LocalizationBasis.NO_ANNOTATION_SOURCE

    def discover(self):
        res = super().discover()
        if res.value is not None and (self.config.root / self.config.options.get(
                "findings_csv", "finding_annotations.csv")).is_file():
            res.value.append(self.config.options.get("findings_csv", "finding_annotations.csv"))
        return res

    def read_annotations(self):
        built = self._build()
        images = built["images"]
        out: list[AnnotationRecord] = []
        for img_src, fs in self._findings().items():
            cid = make_canonical_id(self.dataset_id, "image", img_src)
            if cid not in images:
                if any(f.box is not None for f in fs):
                    self.issue(Severity.ERROR, "ORPHAN_ANNOTATION", f"finding rows reference unknown image {img_src!r}",
                               self._findings_rel, Check.METADATA_IMAGE_CORRESPONDENCE)
                continue
            n = 0
            for f in fs:
                if f.box is None:
                    continue
                n += 1
                out.append(AnnotationRecord(
                    dataset_id=self.dataset_id, source_record_id=f"{img_src}#{n}", source_version=self.config.release,
                    source_hash=sha256_json({"image": img_src, "line": f.line, "raw": f.raw, "box": f.box,
                                             "birads": f.birads}),
                    provenance=Provenance(parser=self.parser_id, origin_file=self._findings_rel,
                                          origin_locator=f"line {f.line}"),
                    image_id=cid, kind=AnnotationKind.BBOX, geometry=f.box, finding_categories=f.categories,
                    finding_birads=f.birads, source_label_raw=f.raw))
        return AdapterResult.ok(out)

    def read_pathology(self):
        return AdapterResult.unavailable("pathology support is incomplete in this source and is not ingested")
