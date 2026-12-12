"""Command-line entry point."""
import argparse
import json
from pathlib import Path
import numpy as np
from oncoprecision import __version__
from oncoprecision.pipeline import analyze_dicom_file


def main() -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision")
    parser.add_argument("--version", action="version", version=f"OncoPrecision {__version__}")
    subparsers = parser.add_subparsers(dest="command")
    inspect = subparsers.add_parser("inspect", help="Run research-only DICOM characterization and ROI candidate.")
    inspect.add_argument("dicom_path", type=Path)
    inspect.add_argument("--foreground-polarity", choices=("bright", "dark"), required=True)
    inspect.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.command == "inspect":
        result = analyze_dicom_file(args.dicom_path, args.foreground_polarity)
        summary = result.to_summary()
        if args.output_dir is not None:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            if result.roi_candidate is not None:
                np.save(args.output_dir / "roi_candidate_mask.npy", result.roi_candidate.mask)
            (args.output_dir / "summary.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0
