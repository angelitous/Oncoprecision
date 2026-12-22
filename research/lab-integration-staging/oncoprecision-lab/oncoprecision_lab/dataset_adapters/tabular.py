"""Shared machinery for adapters whose metadata is a CSV with (at least) one row per image."""
from __future__ import annotations

import ast
import csv
import re
from pathlib import Path
from typing import Any, ClassVar, Mapping, Optional

from oncoprecision_lab.canonical.acquisition import AcquisitionRecord
from oncoprecision_lab.canonical.base import make_canonical_id, parse_canonical_id
from oncoprecision_lab.canonical.breast import BreastRecord
from oncoprecision_lab.canonical.image import ImageRecord, ScaleInfo
from oncoprecision_lab.canonical.labels import LabelAssertion
from oncoprecision_lab.canonical.patient import PatientRecord
from oncoprecision_lab.canonical.snapshot import AdapterIssue
from oncoprecision_lab.canonical.study import StudyRecord
from oncoprecision_lab.canonical.vocab import normalize_birads, normalize_density
from oncoprecision_lab.dataset_adapters.base import AdapterResult, DatasetAdapter
from oncoprecision_lab.foundation.enums import (
    AcquisitionType, AssertionState, Availability, Check, Concept, IdentityResolution, Laterality,
    LabelOrigin, LabelScope, LocalizationBasis, Severity, Split, SplitOrigin, StudyGrouping,
    VerificationLevel, ViewPosition)
from oncoprecision_lab.foundation.errors import SourceIntegrityError, SourceSchemaError
from oncoprecision_lab.foundation.hashing import is_sha256, sha256_json
from oncoprecision_lab.foundation.provenance import Provenance, is_unsafe_path

_MISSING = {"", "nan", "none", "null", "n/a", "na"}
_FLOATS = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

COMMON_ALIASES: dict[str, tuple[str, ...]] = {
    "patient_id": ("patient_id", "patientid", "id_paciente", "paciente", "patient", "subject_id"),
    "study_id": ("study_id", "studyid", "study_instance_uid", "studyinstanceuid", "exam_id", "examen"),
    "image_id": ("image_id", "imageid", "sop_instance_uid", "sopinstanceuid", "file_name", "filename"),
    "laterality": ("laterality", "imagelaterality", "side", "lateralidad", "left_right"),
    "view": ("view_position", "viewposition", "view", "proyeccion", "image_view"),
    "birads": ("breast_birads", "birads", "bi_rads", "birads_category", "birads_assessment"),
    "density": ("breast_density", "density", "densidad", "acr_density", "breast_composition"),
    "manufacturer": ("manufacturer", "fabricante"),
    "model": ("manufacturer_model_name", "manufacturermodelname", "model", "modelo", "model_name"),
    "institution": ("institution", "institutionname", "site", "institution_code"),
    "rows": ("rows", "height", "image_height"),
    "cols": ("columns", "cols", "width", "image_width"),
    "pixel_spacing_row": ("pixel_spacing_row", "pixelspacingrow", "row_spacing"),
    "pixel_spacing_col": ("pixel_spacing_col", "pixelspacingcol", "col_spacing", "column_spacing"),
    "pixel_spacing": ("pixel_spacing", "pixelspacing", "imager_pixel_spacing"),
    "kvp": ("kvp",),
    "exposure": ("exposure_mas", "exposure", "exposureinmas"),
    "compression_force": ("compression_force", "compressionforce", "compression_force_n"),
    "file_path": ("file_path", "filepath", "path", "dicom_path", "image_path"),
    "file_sha256": ("file_sha256", "sha256"),
    "split": ("split", "subset", "partition"),
}


# ---- low-level helpers ------------------------------------------------------------------------
def norm_header(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        header = list(reader.fieldnames or [])
        rows = [{k: v for k, v in r.items() if k is not None} for r in reader]
    return header, rows


def resolve_columns(header: list[str], aliases: Mapping[str, tuple[str, ...]],
                    overrides: Mapping[str, str], required: tuple[str, ...]) -> dict[str, Optional[str]]:
    by_norm = {norm_header(h): h for h in header}
    resolved: dict[str, Optional[str]] = {}
    for logical, names in aliases.items():
        actual = overrides.get(logical)
        if actual is not None:
            if actual not in header:
                raise SourceSchemaError(f"override {logical!r} -> {actual!r} is not in the file header {header}")
        else:
            actual = next((by_norm[norm_header(n)] for n in (logical, *names) if norm_header(n) in by_norm), None)
        resolved[logical] = actual
    missing = [l for l in required if resolved.get(l) is None]
    if missing:
        raise SourceSchemaError(f"required logical columns not found: {missing}. Header: {header}. "
                                "Use column_overrides to map them explicitly.")
    return resolved


def cell(row: Mapping[str, Any], col: Optional[str]) -> Optional[str]:
    if col is None:
        return None
    v = row.get(col)
    if v is None:
        return None
    v = str(v).strip()
    return None if v.lower() in _MISSING else v


def parse_laterality(raw: Optional[str]) -> Laterality:
    v = (raw or "").strip().upper()
    return {"L": Laterality.LEFT, "LEFT": Laterality.LEFT, "R": Laterality.RIGHT,
            "RIGHT": Laterality.RIGHT}.get(v, Laterality.UNKNOWN)


def parse_view(raw: Optional[str]) -> ViewPosition:
    v = (raw or "").strip().upper()
    if not v:
        return ViewPosition.UNKNOWN
    if v.endswith("MLO"):
        return ViewPosition.MLO
    if v.endswith("CC") and "X" not in v:
        return ViewPosition.CC
    return ViewPosition.OTHER


def parse_float(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def parse_int(raw: Optional[str]) -> Optional[int]:
    v = parse_float(raw)
    return int(v) if v is not None and float(v).is_integer() else None


def parse_split(raw: Optional[str]) -> Split:
    v = (raw or "").strip().lower()
    return {"train": Split.TRAIN, "training": Split.TRAIN, "val": Split.VALIDATION,
            "valid": Split.VALIDATION, "validation": Split.VALIDATION,
            "test": Split.TEST, "testing": Split.TEST}.get(v, Split.UNASSIGNED)


def parse_list_literal(raw: Optional[str]) -> list[str]:
    if raw is None:
        return []
    s = raw.strip()
    if s.startswith("["):
        try:
            v = ast.literal_eval(s)
            return [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]
        except (ValueError, SyntaxError):
            s = s.strip("[]")
    return [p.strip().strip("'\"") for p in s.split(",") if p.strip()]


# ---- the shared adapter -------------------------------------------------------------------------
class TabularImageAdapter(DatasetAdapter):
    ALIASES: ClassVar[Mapping[str, tuple[str, ...]]] = {}
    REQUIRED: ClassVar[tuple[str, ...]] = ("image_id",)
    ACQUISITION_TYPE: ClassVar[AcquisitionType] = AcquisitionType.UNKNOWN
    COUNTRY: ClassVar[Optional[str]] = None
    DEFAULT_LABEL_SCOPE: ClassVar[LabelScope] = LabelScope.UNKNOWN
    LABEL_VERIFICATION: ClassVar[VerificationLevel] = VerificationLevel.SOURCE_DECLARED
    DEFAULT_METADATA_CSV: ClassVar[Optional[str]] = None
    ALLOW_REPEATED_IMAGE_ROWS: ClassVar[bool] = False

    def __init__(self, config) -> None:
        super().__init__(config)
        self._table: Optional[tuple] = None
        self._built: Optional[dict[str, Any]] = None

    # -- hooks -----------------------------------------------------------------------------------
    def image_source_id(self, vals: Mapping[str, Optional[str]]) -> Optional[str]:
        return vals.get("image_id")

    def image_path(self, vals: Mapping[str, Optional[str]]) -> Optional[str]:
        """Relative path of the image file. Uses options.image_path_template (e.g. "images/{image_id}.dcm")
        when the metadata has no path column; a placeholder with no value yields None, never a guess."""
        tpl = self.config.options.get("image_path_template")
        if tpl:
            try:
                return tpl.format(**{k: v for k, v in vals.items() if v is not None})
            except KeyError:
                return None
        return vals.get("file_path")

    def localization_for(self, vals: Mapping[str, Optional[str]], image_src: str) -> tuple[AssertionState, LocalizationBasis]:
        return AssertionState.UNKNOWN, LocalizationBasis.NO_ANNOTATION_SOURCE

    def label_scope(self, concept: Concept) -> LabelScope:
        key = {Concept.BIRADS: "birads_scope", Concept.BREAST_DENSITY: "density_scope"}[concept]
        raw = self.config.options.get(key)
        return LabelScope(raw) if raw else self.DEFAULT_LABEL_SCOPE

    def _pre_build(self, rows: list[dict], cols: Mapping[str, Optional[str]]) -> None:
        return None

    # -- table access ----------------------------------------------------------------------------
    @property
    def _aliases(self) -> dict[str, tuple[str, ...]]:
        return {**COMMON_ALIASES, **self.ALIASES}

    def _metadata_rel(self) -> str:
        rel = self.config.metadata_csv or self.DEFAULT_METADATA_CSV
        if not rel:
            raise SourceSchemaError(f"{self.dataset_id}: config.metadata_csv is required")
        return rel

    def _load_table(self) -> tuple:
        if self._table is None:
            rel = self._metadata_rel()
            path = self.config.root / rel
            if not path.is_file():
                raise SourceIntegrityError(f"metadata file not found: {rel}")
            header, rows = read_csv(path)
            cols = resolve_columns(header, self._aliases, dict(self.config.column_overrides), self.REQUIRED)
            self._table = (rel, header, cols, rows)
        return self._table

    def inspect_columns(self) -> dict[str, Any]:
        """Report how logical fields resolve against the real header (run this first on a new release)."""
        rel = self._metadata_rel()
        header, _ = read_csv(self.config.root / rel)
        cols = resolve_columns(header, self._aliases, dict(self.config.column_overrides), ())
        return {"file": rel, "header": header,
                "resolved": {k: v for k, v in cols.items() if v},
                "unresolved": sorted(k for k, v in cols.items() if not v),
                "missing_required": [r for r in self.REQUIRED if not cols.get(r)]}

    # -- helpers used by _build ------------------------------------------------------------------
    def _relative_file(self, path: Optional[str], locator: str) -> Optional[str]:
        if path is None:
            return None
        p = path.strip().replace("\\", "/")
        if is_unsafe_path(p):
            try:
                p = Path(p).relative_to(self.config.root).as_posix()
            except ValueError:
                self.issue(Severity.WARNING, "ABSOLUTE_PATH_IN_SOURCE",
                           "absolute or traversing path dropped (privacy)", locator)
                return None
            if is_unsafe_path(p):
                return None
        return p

    def _scale(self, vals: Mapping[str, Optional[str]], locator: str) -> ScaleInfo:
        r, c = parse_float(vals.get("pixel_spacing_row")), parse_float(vals.get("pixel_spacing_col"))
        if r is None and c is None and vals.get("pixel_spacing"):
            nums = [float(x) for x in _FLOATS.findall(vals["pixel_spacing"] or "")]
            if len(nums) == 1:
                r = c = nums[0]
            elif len(nums) >= 2:
                r, c = nums[0], nums[1]
        if r is None or c is None:
            return ScaleInfo()
        if r <= 0 or c <= 0:
            self.issue(Severity.WARNING, "NONPOSITIVE_PIXEL_SPACING", "pixel spacing <= 0 treated as UNKNOWN", locator,
                       Check.PIXEL_SPACING)
            return ScaleInfo()
        return ScaleInfo(state=Availability.AVAILABLE, row_mm=r, col_mm=c, source="metadata")

    def _positive(self, raw: Optional[str], name: str, locator: str) -> Optional[float]:
        v = parse_float(raw)
        if v is None:
            return None
        if v <= 0:
            self.issue(Severity.WARNING, "NONPOSITIVE_ACQUISITION_VALUE", f"{name} <= 0 treated as UNKNOWN", locator)
            return None
        return v

    # -- the single pass over the table ------------------------------------------------------------
    def _build(self) -> dict[str, Any]:
        if self._built is not None:
            return self._built
        rel, header, cols, rows = self._load_table()
        ds, ver, parser = self.dataset_id, self.config.release, self.parser_id
        self._pre_build(rows, cols)
        patients: dict[str, PatientRecord] = {}
        studies: dict[str, StudyRecord] = {}
        breasts: dict[str, BreastRecord] = {}
        acqs: dict[str, AcquisitionRecord] = {}
        images: dict[str, ImageRecord] = {}
        labels: dict[str, LabelAssertion] = {}
        split_pairs: list[tuple[str, Split, SplitOrigin]] = []
        split_seen: dict[str, Split] = {}
        breast_index: dict[tuple[str, str], list[str]] = {}
        entries: list[dict[str, Any]] = []
        has_patient_col = bool(cols.get("patient_id"))

        for lineno, row in enumerate(rows, start=2):
            vals = {k: cell(row, c) for k, c in cols.items() if c}
            rhash = sha256_json(row)
            loc = f"line {lineno}"
            prov = Provenance(parser=parser, origin_file=rel, origin_locator=loc)
            image_src = self.image_source_id(vals)
            if image_src is None:
                self.issue(Severity.ERROR, "MISSING_IMAGE_ID", "row without an image identifier", f"{rel}:{loc}",
                           Check.METADATA_IMAGE_CORRESPONDENCE)
                continue
            pat_src, study_src = vals.get("patient_id"), vals.get("study_id")
            if has_patient_col:
                if pat_src is None:
                    self.issue(Severity.ERROR, "MISSING_PATIENT_ID", "row without a patient identifier",
                               f"{rel}:{loc}", Check.PATIENT_IDENTITY)
                    continue
                ident = IdentityResolution.SOURCE_PATIENT_ID
            else:
                if study_src is None:
                    self.issue(Severity.ERROR, "MISSING_STUDY_ID", "no patient column and row without study id",
                               f"{rel}:{loc}", Check.PATIENT_IDENTITY)
                    continue
                pat_src, ident = study_src, IdentityResolution.SURROGATE_PER_STUDY
            grouping = StudyGrouping.SOURCE_DEFINED
            if study_src is None:
                study_src, grouping = pat_src, StudyGrouping.SURROGATE_PER_PATIENT

            pat = patients.get(pat_src)
            if pat is None:
                pat = PatientRecord(dataset_id=ds, source_record_id=pat_src, source_version=ver,
                                    source_hash=rhash, provenance=prov, identity_resolution=ident)
                patients[pat_src] = pat
            study = studies.get(study_src)
            if study is None:
                study = StudyRecord(dataset_id=ds, source_record_id=study_src, source_version=ver,
                                    source_hash=rhash, provenance=prov, patient_id=pat.canonical_id, grouping=grouping)
                studies[study_src] = study
            elif study.patient_id != pat.canonical_id:
                self.issue(Severity.ERROR, "STUDY_ID_MULTI_PATIENT", f"study {study_src!r} appears under several patients",
                           f"{rel}:{loc}", Check.PATIENT_IDENTITY)
            lat = parse_laterality(vals.get("laterality"))
            bsrc = f"{study_src}|{lat.value}" if lat is not Laterality.UNKNOWN else f"{study_src}|UNKNOWN|{image_src}"
            breast = breasts.get(bsrc)
            if breast is None:
                breast = BreastRecord(dataset_id=ds, source_record_id=bsrc, source_version=ver, source_hash=rhash,
                                      provenance=prov, patient_id=pat.canonical_id, study_id=study.canonical_id,
                                      laterality=lat)
                breasts[bsrc] = breast
                breast_index.setdefault((pat_src, lat.value), []).append(breast.canonical_id)

            img_cid = make_canonical_id(ds, "image", image_src)
            entries.append({"lineno": lineno, "vals": vals, "image_src": image_src, "image_cid": img_cid,
                            "patient_src": pat_src, "patient_cid": pat.canonical_id, "laterality": lat,
                            "breast_cid": breast.canonical_id, "prov_loc": loc})
            if img_cid in images:
                if not self.ALLOW_REPEATED_IMAGE_ROWS:
                    self.issue(Severity.ERROR, "DUPLICATE_SOURCE_RECORD", f"image {image_src!r} appears twice",
                               f"{rel}:{loc}", Check.METADATA_IMAGE_CORRESPONDENCE)
                continue

            acq = AcquisitionRecord(
                dataset_id=ds, source_record_id=image_src, source_version=ver, source_hash=rhash, provenance=prov,
                acquisition_type=self.ACQUISITION_TYPE, manufacturer=vals.get("manufacturer"),
                model=vals.get("model"), institution_code=vals.get("institution"), country=self.COUNTRY,
                kvp=self._positive(vals.get("kvp"), "kvp", loc),
                exposure_mas=self._positive(vals.get("exposure"), "exposure", loc),
                compression_force_n=self._positive(vals.get("compression_force"), "compression_force", loc))
            acqs[image_src] = acq
            rows_v, cols_v = parse_int(vals.get("rows")), parse_int(vals.get("cols"))
            if (rows_v is not None and rows_v <= 0) or (cols_v is not None and cols_v <= 0):
                self.issue(Severity.WARNING, "NONPOSITIVE_DIMENSIONS", "image dimensions <= 0 treated as UNKNOWN",
                           f"{rel}:{loc}", Check.GEOMETRY_VALIDITY)
                rows_v = cols_v = None
            sha = vals.get("file_sha256")
            sha = sha.lower() if sha else None
            if sha and not is_sha256(sha):
                self.issue(Severity.WARNING, "INVALID_HASH_IN_SOURCE", "file_sha256 column is not a SHA-256", f"{rel}:{loc}")
                sha = None
            split = parse_split(vals.get("split"))
            state, basis = self.localization_for(vals, image_src)
            images[img_cid] = ImageRecord(
                dataset_id=ds, source_record_id=image_src, source_version=ver, source_hash=rhash, provenance=prov,
                patient_id=pat.canonical_id, study_id=study.canonical_id, breast_id=breast.canonical_id,
                acquisition_id=acq.canonical_id, laterality=lat, view=parse_view(vals.get("view")),
                rows=rows_v, cols=cols_v, scale=self._scale(vals, loc),
                original_file=self._relative_file(self.image_path(vals), f"{rel}:{loc}"), file_sha256=sha,
                published_split=split, localization_state=state, localization_basis=basis)
            if split is not Split.UNASSIGNED:
                prev = split_seen.get(pat.canonical_id)
                if prev is None:
                    split_seen[pat.canonical_id] = split
                    split_pairs.append((pat.canonical_id, split, SplitOrigin.PUBLISHED))
                elif prev != split:
                    self.issue(Severity.ERROR, "SPLIT_CONFLICT_WITHIN_PATIENT",
                               f"patient {pat_src!r} has images in {prev} and {split}", f"{rel}:{loc}", Check.SPLIT_LEAKAGE)

            for concept, key, normalizer in ((Concept.BIRADS, "birads", normalize_birads),
                                             (Concept.BREAST_DENSITY, "density", normalize_density)):
                raw = vals.get(key)
                if raw is None:
                    continue
                value = normalizer(raw)
                if value is None:
                    self.issue(Severity.WARNING, "UNMAPPED_LABEL_VALUE",
                               f"{concept.value} value {raw!r} not in the controlled vocabulary; kept as UNKNOWN",
                               f"{rel}:{loc}", Check.LABEL_SCOPE)
                scope = self.label_scope(concept)
                target = {LabelScope.IMAGE: img_cid, LabelScope.UNKNOWN: img_cid, LabelScope.BREAST: breast.canonical_id,
                          LabelScope.STUDY: study.canonical_id, LabelScope.PATIENT: pat.canonical_id}.get(scope)
                if target is None:
                    raise SourceSchemaError(f"label scope {scope} is not valid for {concept} in a tabular image table")
                val = value or raw
                lsrc = f"{parse_canonical_id(target)[2]}|{concept.value}|{val}"
                if make_canonical_id(ds, "label", lsrc) in labels:
                    continue
                labels[make_canonical_id(ds, "label", lsrc)] = LabelAssertion(
                    dataset_id=ds, source_record_id=lsrc, source_version=ver, source_hash=rhash, provenance=prov,
                    concept=concept, value=val, scope=scope, target_id=target,
                    origin=LabelOrigin.RADIOLOGIST_ASSESSMENT, verification=self.LABEL_VERIFICATION,
                    state=AssertionState.POSITIVE if value else AssertionState.UNKNOWN,
                    completeness=Availability.AVAILABLE if value else Availability.PARTIAL)

        self._built = {"patients": patients, "studies": studies, "breasts": breasts, "acquisitions": acqs,
                       "images": images, "labels": labels, "splits": split_pairs, "breast_index": breast_index,
                       "entries": entries, "rel": rel}
        return self._built

    # -- readers -----------------------------------------------------------------------------------
    def discover(self) -> AdapterResult[list[str]]:
        try:
            rel = self._metadata_rel()
        except SourceSchemaError as exc:
            return AdapterResult.unavailable(str(exc))
        if not (self.config.root / rel).is_file():
            return AdapterResult.unavailable(f"metadata file not found: {rel}")
        return AdapterResult.ok([rel])

    def read_metadata(self) -> AdapterResult[list[dict]]:
        return AdapterResult.ok(list(self._load_table()[3]))

    def validate_source_integrity(self):
        found: list[AdapterIssue] = []
        if self.config.options.get("check_files", True):
            for img in self._build()["images"].values():
                if img.original_file and not (self.config.root / img.original_file).is_file():
                    found.append(AdapterIssue(Severity.ERROR, "MISSING_FILE", f"image file missing: {img.original_file}",
                                              img.canonical_id, Check.METADATA_IMAGE_CORRESPONDENCE))
        return AdapterResult.ok(found)

    def resolve_patient_identity(self):
        return AdapterResult.ok(list(self._build()["patients"].values()))

    def read_studies(self):
        return AdapterResult.ok(list(self._build()["studies"].values()))

    def read_breasts(self):
        return AdapterResult.ok(list(self._build()["breasts"].values()))

    def read_acquisitions(self):
        return AdapterResult.ok(list(self._build()["acquisitions"].values()))

    def read_images(self):
        return AdapterResult.ok(list(self._build()["images"].values()))

    def read_labels(self):
        return AdapterResult.ok(list(self._build()["labels"].values()))

    def read_split_assignments(self):
        pairs = self._build()["splits"]
        return AdapterResult.ok(pairs) if pairs else AdapterResult.unavailable("source declares no split")
