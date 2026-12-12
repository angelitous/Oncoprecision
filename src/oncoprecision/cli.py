"""Command-line entry point for research-only DICOM and dataset intake."""
import argparse
import json
import os
from pathlib import Path
import numpy as np
from oncoprecision import __version__
from oncoprecision.governance.contracts import DatasetRecord
from oncoprecision.intake.artifacts import persist_pixel_representations
from oncoprecision.pipeline import analyze_dataset_directory, analyze_dicom_file


def main() -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision")
    parser.add_argument("--version", action="version", version=f"OncoPrecision {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    inspect = subparsers.add_parser(
        "inspect", help="Run research-only DICOM characterization and ROI candidate."
    )
    inspect.add_argument("dicom_path", type=Path)
    inspect.add_argument("--foreground-polarity", choices=("bright", "dark"), required=True)
    inspect.add_argument("--output-dir", type=Path)

    intake = subparsers.add_parser(
        "intake", help="Create a reproducible, privacy-minimized dataset manifest and AIME output."
    )
    intake.add_argument("--input-dir", type=Path, required=True)
    intake.add_argument("--dataset-record", type=Path, required=True,
                        help="JSON file containing verified/unknown dataset registry metadata.")
    intake.add_argument("--registry", type=Path, required=True)
    intake.add_argument("--output-dir", type=Path, required=True)
    intake.add_argument("--identity-key-env", default="ONCOPRECISION_IDENTITY_KEY")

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

    if args.command == "intake":
        secret = os.environ.get(args.identity_key_env)
        if secret is None or len(secret.encode("utf-8")) < 32:
            parser.error(f"Environment variable {args.identity_key_env} must contain at least 32 bytes.")
        try:
            record_data = json.loads(args.dataset_record.read_text(encoding="utf-8"))
            record = DatasetRecord.from_dict(record_data)
            result = analyze_dataset_directory(
                args.input_dir, record, secret.encode("utf-8"), args.registry
            )
        except (OSError, ValueError, TypeError) as exc:
            parser.error(f"Intake failed ({type(exc).__name__}); identifiers and paths are not logged.")
        args.output_dir.mkdir(parents=True, exist_ok=True)
        pixel_artifact_paths, pixel_artifact_manifest = persist_pixel_representations(
            result.images,
            args.output_dir,
        )
        (args.output_dir / "dataset_manifest.json").write_text(
            json.dumps(result.manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (args.output_dir / "governance_report.json").write_text(
            json.dumps(result.governance, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (args.output_dir / "dataset_validation.json").write_text(
            json.dumps(result.validation, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (args.output_dir / "pixel_representation_manifest.json").write_text(
            json.dumps(pixel_artifact_manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (args.output_dir / "research_output.json").write_text(
            json.dumps(
                result.to_dict(pixel_artifact_paths),
                indent=2,
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "use": "research_only", "file_count": result.manifest["file_count"],
            "unique_content_count": result.manifest["unique_content_count"],
            "aime_images": len(result.images),
            "pixel_representation_artifacts": len(pixel_artifact_paths),
            "qc_status": result.qc_report.status.value,
            "artifacts": [
                "dataset_manifest.json",
                "governance_report.json",
                "dataset_validation.json",
                "pixel_representation_manifest.json",
                "research_output.json",
            ],
        }, indent=2))
        return 0

    parser.print_help()
    return 0
