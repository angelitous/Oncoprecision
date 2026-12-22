"""Synthetic fixtures. They demonstrate SOFTWARE behaviour only: no scientific performance claim can rest on them."""
from __future__ import annotations

import csv
import dataclasses
import plistlib
from pathlib import Path

from oncoprecision_lab.dataset_adapters import create_adapter
from oncoprecision_lab.dataset_adapters.base import AdapterConfig
from oncoprecision_lab.dataset_registry.inventory import build_file_manifest
from oncoprecision_lab.dataset_registry.registry import DatasetSourceRegistry
from oncoprecision_lab.domain_validation import DomainValidator
from oncoprecision_lab.foundation.enums import DicomConformance
from oncoprecision_lab.ingestion.metadata_ingestion import ingest


def write_csv(path: Path, header, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def fake_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())


def make_mammo_mx(root: Path, n_patients: int = 3, split_col: bool = False, birads_by_breast: bool = True) -> None:
    header = ["patient_id", "image_id", "laterality", "view", "birads", "breast_density", "manufacturer", "model",
              "rows", "cols", "pixel_spacing_row", "pixel_spacing_col", "file_path"] + (["split"] if split_col else [])
    rows = []
    for p in range(n_patients):
        for lat in ("L", "R"):
            for view in ("CC", "MLO"):
                iid = f"MX{p}{lat}{view}"
                rel = f"images/{iid}.dcm"
                fake_file(root / rel, f"mx-pixels-{iid}")
                row = [f"P{p}", iid, lat, view, "2" if lat == "L" else "1", "B", "HOLOGIC", "Selenia Dimensions",
                       3000, 2400, 0.07, 0.07, rel]
                if split_col:
                    row.append("train" if p % 2 == 0 else "test")
                rows.append(row)
    write_csv(root / "metadata.csv", header, rows)


VINDR_BREAST_HEADER = ["study_id", "series_id", "image_id", "laterality", "view_position", "height", "width",
                       "breast_birads", "breast_density", "split"]
VINDR_FIND_HEADER = ["study_id", "series_id", "image_id", "laterality", "view_position", "height", "width",
                     "breast_birads", "breast_density", "finding_categories", "finding_birads", "xmin", "ymin",
                     "xmax", "ymax", "split"]


def make_vindr(root: Path, box=(100.0, 200.0, 400.0, 500.0), extra_finding_rows=(), conflict=False) -> None:
    """s1: L=BI-RADS 4 (box on L-CC only), R=BI-RADS 1.  s2: BI-RADS 2 (findings NOT boxed).
    s3, s4: test split, BI-RADS 1."""
    plan = [("s1", "L", "CC", "4", "training"), ("s1", "L", "MLO", "4", "training"),
            ("s1", "R", "CC", "1", "training"), ("s1", "R", "MLO", "1", "training"),
            ("s2", "L", "CC", "2", "training"), ("s2", "R", "MLO", "2", "training"),
            ("s3", "L", "CC", "1", "test"), ("s3", "R", "CC", "1", "test"),
            ("s4", "L", "CC", "1", "test"), ("s4", "R", "MLO", "1", "test")]
    breast, find = [], []
    for study, lat, view, bi, split in plan:
        iid = f"{study}-{lat}{view}"
        fake_file(root / f"images/{study}/{iid}.dicom", f"vindr-{iid}")
        shown = "5" if (conflict and iid == "s1-LMLO") else bi
        breast.append([study, "ser", iid, lat, view, 3000, 2400, f"BI-RADS {shown}", "DENSITY B", split])
        if iid == "s1-LCC":
            find.append([study, "ser", iid, lat, view, 3000, 2400, "BI-RADS 4", "DENSITY B", "['Mass']", "BI-RADS 4",
                         *box, split])
        else:
            find.append([study, "ser", iid, lat, view, 3000, 2400, f"BI-RADS {bi}", "DENSITY B", "['No Finding']",
                         "", "", "", "", "", split])
    find.extend(extra_finding_rows)
    write_csv(root / "breast-level_annotations.csv", VINDR_BREAST_HEADER, breast)
    write_csv(root / "finding_annotations.csv", VINDR_FIND_HEADER, find)


def make_cmmd(root: Path, audit: str = "none") -> None:
    rows = []
    for p in ("C1", "C2"):
        for lat in ("L", "R"):
            for view in ("CC", "MLO"):
                iid = f"{p}{lat}{view}"
                rel = f"images/{iid}.dcm"
                fake_file(root / rel, f"cmmd-{iid}")
                rows.append([p, iid, lat, view, "GE", "Senographe", 3000, 2400, rel])
    write_csv(root / "images.csv", ["patient_id", "image_id", "laterality", "view", "manufacturer", "model", "rows",
                                    "cols", "file_path"], rows)
    write_csv(root / "clinical.csv", ["ID1", "LeftRight", "classification", "subtype"],
              [["C1", "L", "Malignant", "Luminal A"], ["C2", "R", "Benign", ""]])
    audit_rows = {"none": [], "partial": [["C1", "L", "biopsy_after_imaging", "SP-1"]],
                  "full": [["C1", "L", "biopsy_after_imaging", "SP-1"], ["C2", "R", "biopsy_after_imaging", ""]]}[audit]
    if audit != "none":
        write_csv(root / "audit.csv", ["patient_id", "laterality", "temporal_relation", "specimen_id"], audit_rows)


def make_cbis(root: Path) -> None:
    header = ["patient_id", "breast density", "left or right breast", "image view", "abnormality id",
              "abnormality type", "assessment", "pathology", "image file path", "ROI mask file path"]
    rows = [["P_001", "2", "LEFT", "CC", "1", "calcification", "4", "MALIGNANT",
             "Calc-Test_P_001_LEFT_CC/1.2/3/000000.dcm", "Calc-Test_P_001_LEFT_CC_1/1.2/3/000001.dcm"],
            ["P_001", "2", "LEFT", "CC", "2", "calcification", "3", "BENIGN_WITHOUT_CALLBACK",
             "Calc-Test_P_001_LEFT_CC/1.2/3/000000.dcm", "Calc-Test_P_001_LEFT_CC_2/1.2/3/000001.dcm"]]
    write_csv(root / "calc_case_description_test_set.csv", header, rows)


def make_inbreast(root: Path) -> None:
    write_csv(root / "INbreast.csv", ["File Name", "Patient ID", "Laterality", "View", "Bi-Rads"],
              [["20586908", "pt1", "R", "CC", "4"], ["20586934", "pt1", "R", "MLO", "4"]])
    doc = {"Images": [{"ROIs": [
        {"Name": "Mass", "Point_px": ["(10.0, 10.0)", "(50.0, 10.0)", "(50.0, 60.0)", "(10.0, 60.0)"]},
        {"Name": "Calcification", "Point_px": ["(100.0, 100.0)"]}]}]}
    (root / "AnnotationsXML").mkdir(parents=True, exist_ok=True)
    (root / "AnnotationsXML" / "20586908.xml").write_bytes(plistlib.dumps(doc))


def profile_for(dataset_id: str, release: str, conformant: bool = False):
    p = DatasetSourceRegistry.load_default().get(dataset_id)
    p = dataclasses.replace(p, reference_releases=(release,))
    return dataclasses.replace(p, dicom_conformance=DicomConformance.CONFORMANT) if conformant else p


def build(dataset_id: str, root: Path, release: str, *, options=None, overrides=None, metadata_csv=None,
          conformant: bool = False):
    """adapter -> manifest -> snapshot -> evidence. Returns (profile, manifest, snapshot, report)."""
    adapter = create_adapter(dataset_id, AdapterConfig(root=root, release=release, metadata_csv=metadata_csv,
                                                       column_overrides=overrides or {}, options=options or {}))
    manifest = build_file_manifest(root, dataset_id, release)
    snap = ingest(adapter, manifest)
    profile = profile_for(dataset_id, release, conformant)
    return profile, manifest, snap, DomainValidator(profile).run(snap, manifest, root)
