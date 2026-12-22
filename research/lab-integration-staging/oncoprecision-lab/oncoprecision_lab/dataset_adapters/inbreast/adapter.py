from __future__ import annotations

import plistlib
import re
from typing import Optional

from oncoprecision_lab.canonical.annotation import AnnotationRecord, Contour, PointGeometry
from oncoprecision_lab.canonical.base import make_canonical_id
from oncoprecision_lab.dataset_adapters.base import AdapterResult
from oncoprecision_lab.dataset_adapters.tabular import TabularImageAdapter
from oncoprecision_lab.canonical.vocab import normalize_finding_category
from oncoprecision_lab.foundation.enums import (
    AcquisitionType, AnnotationKind, AssertionState, Check, LocalizationBasis, Severity)
from oncoprecision_lab.foundation.hashing import sha256_json
from oncoprecision_lab.foundation.provenance import Provenance

_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)")


class INbreastAdapter(TabularImageAdapter):
    """INbreast: metadata CSV + one OsiriX-plist XML per image (options.xml_dir, default AnnotationsXML).
    The plist layout (Images[0].ROIs[*].Name / Point_px) is an ASSUMPTION to check on the real release.
    Intended use: segmentation/geometry validation, not training a model from scratch."""
    dataset_id = "inbreast"
    implementation_level = "SCHEMA_ASSUMPTION"
    REQUIRED = ("image_id", "patient_id")
    ACQUISITION_TYPE = AcquisitionType.FFDM_NATIVE
    COUNTRY = "PT"
    ALIASES = {"birads": ("bi_rads", "bi-rads", "birads")}

    def __init__(self, config) -> None:
        super().__init__(config)
        self._rois_cache: dict[str, Optional[list[tuple[str, list[tuple[float, float]]]]]] = {}

    def _rois(self, image_src: str):
        if image_src in self._rois_cache:
            return self._rois_cache[image_src]
        xml_dir = self.config.options.get("xml_dir", "AnnotationsXML")
        path = self.config.root / xml_dir / f"{image_src}.xml"
        result = None
        if path.is_file():
            try:
                with path.open("rb") as fh:
                    doc = plistlib.load(fh)
                rois = []
                for roi in doc["Images"][0].get("ROIs", []):
                    pts = []
                    for s in roi.get("Point_px", []):
                        nums = _NUM.findall(str(s))
                        if len(nums) >= 2:
                            pts.append((float(nums[0]), float(nums[1])))
                    if pts:
                        rois.append((str(roi.get("Name", "")), pts))
                result = rois
            except Exception as exc:  # malformed XML/plist: fail loudly in issues, never guess
                self.issue(Severity.ERROR, "XML_PARSE_ERROR", f"{path.name}: {exc}", check_id=Check.METADATA_IMAGE_CORRESPONDENCE)
        self._rois_cache[image_src] = result
        return result

    def localization_for(self, vals, image_src):
        if self._rois(image_src):
            return AssertionState.POSITIVE, LocalizationBasis.ANNOTATED
        return AssertionState.UNKNOWN, LocalizationBasis.NO_ANNOTATION_SOURCE

    def read_annotations(self):
        built, out = self._build(), []
        xml_dir = self.config.options.get("xml_dir", "AnnotationsXML")
        for img_cid, img in built["images"].items():
            rois = self._rois(img.source_record_id)
            for k, (name, pts) in enumerate(rois or [], start=1):
                geom, kind = (PointGeometry(*pts[0]), AnnotationKind.POINT) if len(pts) == 1 else (
                    Contour(points=tuple(pts)), AnnotationKind.CONTOUR)
                out.append(AnnotationRecord(
                    dataset_id=self.dataset_id, source_record_id=f"{img.source_record_id}#{k}",
                    source_version=self.config.release, source_hash=sha256_json({"image": img.source_record_id, "roi": k, "pts": pts}),
                    provenance=Provenance(parser=self.parser_id, origin_file=f"{xml_dir}/{img.source_record_id}.xml",
                                          origin_locator=f"ROI {k}"),
                    image_id=img_cid, kind=kind, geometry=geom,
                    finding_categories=(normalize_finding_category(name),), source_label_raw=name))
        return AdapterResult.ok(out)
