"""Safe CLI for source-native CBIS-DDSM and INbreast import audits."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from oncoprecision.datasets.source_adapters.cbis_ddsm import (
    import_cbis_ddsm,
    write_cbis_ddsm_import_index,
)
from oncoprecision.datasets.source_adapters.common import SourceAdapterError
from oncoprecision.datasets.source_adapters.inbreast import (
    import_inbreast,
    write_inbreast_import_index,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oncoprecision-source",
        description="Audit source-native mammography dataset annotations; never train or admit cohorts.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    cbis = commands.add_parser(
        "audit-cbis-ddsm",
        help="Reconcile the four TCIA case CSVs, DICOMs, ROI masks and participant crosswalk.",
    )
    cbis.add_argument("--data-root", type=Path, required=True)
    cbis.add_argument("--crosswalk", type=Path, required=True)
    cbis.add_argument("--mass-train-csv", type=Path, required=True)
    cbis.add_argument("--mass-test-csv", type=Path, required=True)
    cbis.add_argument("--calc-train-csv", type=Path, required=True)
    cbis.add_argument("--calc-test-csv", type=Path, required=True)
    cbis.add_argument("--output", type=Path, required=True)

    inbreast = commands.add_parser(
        "audit-inbreast",
        help="Pair exact or uniquely suffixed DICOM/XML stems and preserve OsiriX source polygons.",
    )
    inbreast.add_argument("--dicom-dir", type=Path, required=True)
    inbreast.add_argument("--xml-dir", type=Path, required=True)
    inbreast.add_argument("--crosswalk", type=Path, required=True)
    inbreast.add_argument("--output", type=Path, required=True)
    return parser


def _summary(manifest: dict[str, Any], output: Path) -> dict[str, Any]:
    if manifest["manifest_type"] == "CBIS_DDSM_SOURCE_IMPORT_INDEX":
        return {
            "status": "SOURCE_IMPORT_AUDIT_COMPLETE",
            "manifest_type": manifest["manifest_type"],
            "image_count": manifest["unique_full_mammogram_count"],
            "finding_count": manifest["finding_record_count"],
            "manifest_sha256": manifest["manifest_sha256"],
            "training_admission_status": manifest["training_admission_status"],
            "output": str(output),
        }
    return {
        "status": "SOURCE_IMPORT_AUDIT_COMPLETE",
        "manifest_type": manifest["manifest_type"],
        "image_count": manifest["dicom_image_count"],
        "source_contour_count": manifest["source_contour_count"],
        "unknown_image_count": manifest["images_without_source_contours_retained_as_unknown"],
        "manifest_sha256": manifest["manifest_sha256"],
        "training_admission_status": manifest["training_admission_status"],
        "output": str(output),
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "audit-cbis-ddsm":
            manifest = import_cbis_ddsm(
                data_root=args.data_root,
                description_csvs={
                    "mass_train": args.mass_train_csv,
                    "mass_test": args.mass_test_csv,
                    "calc_train": args.calc_train_csv,
                    "calc_test": args.calc_test_csv,
                },
                patient_crosswalk_csv=args.crosswalk,
            )
            output = write_cbis_ddsm_import_index(manifest, args.output)
        else:
            manifest = import_inbreast(
                dicom_dir=args.dicom_dir,
                xml_dir=args.xml_dir,
                patient_crosswalk_csv=args.crosswalk,
            )
            output = write_inbreast_import_index(manifest, args.output)
    except SourceAdapterError as exc:
        print(json.dumps({"error": exc.code}), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": "SOURCE_IMPORT_FAILED", "detail": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(_summary(manifest, output), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
