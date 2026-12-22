"""Normalization of source label vocabularies. Anything that cannot be mapped returns None;
callers must keep the raw value with state UNKNOWN instead of guessing."""
from __future__ import annotations

import re
from typing import Any, Optional

from oncoprecision_lab.foundation.enums import FindingCategory

BIRADS_VALUES = ("0", "1", "2", "3", "4", "4A", "4B", "4C", "5", "6")
DENSITY_VALUES = ("A", "B", "C", "D")


def normalize_birads(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().upper()
    for token in ("BI-RADS", "BIRADS", "BI RADS", "CATEGORY"):
        s = s.replace(token, "")
    s = s.strip(" _-:")
    try:
        f = float(s)
        if f.is_integer():
            s = str(int(f))
    except ValueError:
        pass
    return s if s in BIRADS_VALUES else None


def normalize_density(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().upper().replace("DENSITY", "").strip(" _-:")
    return s if s in DENSITY_VALUES else None


_CATEGORY_TABLE = {
    "mass": FindingCategory.MASS, "masses": FindingCategory.MASS,
    "calcification": FindingCategory.CALCIFICATION, "calcifications": FindingCategory.CALCIFICATION,
    "suspicious calcification": FindingCategory.CALCIFICATION,
    "architectural distortion": FindingCategory.ARCHITECTURAL_DISTORTION,
    "distortion": FindingCategory.ARCHITECTURAL_DISTORTION,
    "asymmetry": FindingCategory.ASYMMETRY, "focal asymmetry": FindingCategory.FOCAL_ASYMMETRY,
    "global asymmetry": FindingCategory.GLOBAL_ASYMMETRY,
    "nipple retraction": FindingCategory.NIPPLE_RETRACTION,
    "skin thickening": FindingCategory.SKIN_THICKENING, "skin retraction": FindingCategory.SKIN_RETRACTION,
    "suspicious lymph node": FindingCategory.SUSPICIOUS_LYMPH_NODE,
    "no finding": FindingCategory.NO_FINDING,
}


def normalize_finding_category(raw: Any) -> FindingCategory:
    s = re.sub(r"[^a-z]+", " ", str(raw).lower()).strip()
    return _CATEGORY_TABLE.get(s, FindingCategory.UNMAPPED)
