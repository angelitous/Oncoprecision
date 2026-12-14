"""Execute the real-data TC04 B0 pilot and publish aggregate-only evidence.

The HMAC key is read from the process environment and is never printed,
serialized, or uploaded. Patient-level outputs remain in the ephemeral runner.
Only aggregate metrics with identifiers removed are exported.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


METRIC_KEYS = (
    "seed_pairwise_ari_mean",
    "seed_pairwise_ari_min",
    "seed_pairwise_ari_max",
    "perturbation_adjusted_rand_index",
    "mean_normalized_entropy",
    "mean_max_membership",
    "fcm_iterations",
    "fcm_objective",
    "roi_area_fraction",
    "roi_qc_warning_count",
)


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _mean(values: list[float]) -> float | None:
    clean = [float(value) for value in values if _finite_number(value)]
    return round(statistics.fmean(clean), 8) if clean else None


def _processed_cohort_counts(result_payloads: list[dict[str, Any]]) -> tuple[int, int]:
    """Count distinct processed HMAC subjects and images; reject unsafe identities."""
    subject_keys: set[str] = set()
    image_keys: set[str] = set()
    for index, result in enumerate(result_payloads):
        identifiers = result.get("identifiers")
        if not isinstance(identifiers, dict):
            raise ValueError(f"TC04 result {index} is missing its identifiers object.")
        subject_key = identifiers.get("subject_key")
        image_key = identifiers.get("image_key")
        if not isinstance(subject_key, str) or not re.fullmatch(r"[0-9a-f]{64}", subject_key):
            raise ValueError("Aggregate publication requires HMAC-SHA256 subject keys in every processed result.")
        if not isinstance(image_key, str) or not re.fullmatch(r"[0-9a-f]{64}", image_key):
            raise ValueError("Aggregate publication requires SHA-256 image keys in every processed result.")
        if result.get("status") != "COMPLETED":
            raise ValueError("Only COMPLETED TC04 image results may contribute to the public aggregate.")
        if image_key in image_keys:
            raise ValueError("Duplicate image_key detected; refusing to double-count an image.")
        subject_keys.add(subject_key)
        image_keys.add(image_key)
    return len(subject_keys), len(image_keys)


def build_aggregate_summary(
    processing: dict[str, Any],
    result_payloads: list[dict[str, Any]],
    feature_payloads: list[dict[str, Any]] | None = None,
    code_commit: str = "UNPINNED",
) -> dict[str, Any]:
    """Create an aggregate-only summary; never copy subject/image keys or paths."""
    if not isinstance(processing, dict):
        raise ValueError("Missing TC04 processing report.")
    selected_subject_count = int(processing.get("selected_subject_count", 0))
    if selected_subject_count < 5:
        raise ValueError("Aggregate publication is blocked below five selected distinct patients.")
    if not result_payloads:
        raise ValueError("No valid TC04 result envelopes were produced.")

    processed_subject_count, processed_image_count = _processed_cohort_counts(result_payloads)
    if processed_subject_count < 5:
        raise ValueError(
            "Aggregate publication is blocked below five successfully processed distinct patients."
        )
    if processed_subject_count > selected_subject_count:
        raise ValueError("Processed patient count exceeds the selected patient count in the run report.")
    if processed_image_count != len(result_payloads):
        raise ValueError("Processed image identity count does not match the result envelope count.")
    reported_processed_count = processing.get("processed_image_count")
    if reported_processed_count is not None and int(reported_processed_count) != processed_image_count:
        raise ValueError("Run-report processed_image_count does not match the validated result envelopes.")

    metric_rows = [
        result.get("evaluation", {}).get("metrics", {})
        for result in result_payloads
    ]
    aggregate_metrics = {
        key: _mean([row.get(key) for row in metric_rows])
        for key in METRIC_KEYS
    }
    converged_values = [
        row.get("fcm_converged")
        for row in metric_rows
        if isinstance(row.get("fcm_converged"), bool)
    ]
    aggregate_metrics["fcm_convergence_rate"] = (
        round(sum(converged_values) / len(converged_values), 8)
        if converged_values else None
    )

    cluster_keys = sorted({
        key for row in metric_rows for key in row
        if key.endswith("_intensity_rank_proportion")
    })
    cluster_means = {
        key: _mean([row.get(key) for row in metric_rows])
        for key in cluster_keys
    }

    feature_rows: dict[str, list[float]] = defaultdict(list)
    for payload in feature_payloads or []:
        features = payload.get("features", {})
        if not isinstance(features, dict):
            continue
        for name, value in features.items():
            if _finite_number(value):
                feature_rows[str(name)].append(float(value))
    feature_means = {
        name: _mean(values)
        for name, values in sorted(feature_rows.items())
    }

    selected = int(processing.get("selected_image_count", 0))
    processed = processed_image_count
    failed = int(processing.get("failed_image_count", 0))
    status = "COMPLETED" if failed == 0 and processed == selected else "PARTIAL"

    return {
        "schema_version": "1.0.0",
        "contract_id": "OP-TC04-B0-AGGREGATE",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "dataset": {
            "dataset_id": str(processing.get("dataset_id", "Mammo-MX")),
            "dataset_version": str(processing.get("dataset_version", "unknown")),
            "cohort_stratum": "BI-RADS B0",
        },
        "provenance": {
            "code_commit": str(code_commit),
            "pipeline": str(processing.get("pipeline", "TC04_B0_RUNNER_1.0.0")),
        },
        "sample": {
            "selection_unit": "PATIENT",
            "selected_subject_count": selected_subject_count,
            "processed_subject_count": processed_subject_count,
            "selected_image_count": selected,
            "processed_image_count": processed,
            "failed_image_count": failed,
            "unit_of_analysis_for_metrics": "IMAGE",
        },
        "aggregate_metrics": aggregate_metrics,
        "mean_cluster_intensity_rank_proportions": cluster_means,
        "mean_nvce_features_across_images": feature_means,
        "module05_handoff": {
            "status": processing.get("module05_registry_handoff", {}).get(
                "status", "UNKNOWN"
            ),
            "live_registration_performed": False,
        },
        "scientific_scope": {
            "evaluation_scope": "EXPLORATORY_NO_REFERENCE",
            "fcm_semantics": "UNSUPERVISED_INTENSITY_RANK_PARTITIONS_ONLY",
            "anatomical_accuracy_evaluated": False,
            "clinical_validation": False,
            "density_model_training_performed": False,
            "tissueseg_model_training_performed": False,
            "warning": (
                "Aggregate FCM/NVCE results describe algorithmic partitions and "
                "image features only; they do not establish anatomical or clinical validity."
            ),
        },
        "privacy": {
            "patient_level_identifiers_in_summary": False,
            "image_level_identifiers_in_summary": False,
            "source_filenames_in_summary": False,
            "hmac_secret_exported": False,
            "patient_level_artifacts_uploaded": False,
        },
    }


def prepare_aime_runtime(aime_module: Any) -> Path:
    """Copy the repository downloader into AIME's configured runtime root."""
    import shutil

    repository_root = Path(__file__).resolve().parents[1]
    source = repository_root / "oncoprecision_redownload_mammo_mx.py"
    if not source.is_file():
        raise FileNotFoundError(f"Required Mammo-MX downloader is missing: {source.name}")
    runtime_root = Path(aime_module.AIME_ROOT)
    runtime_root.mkdir(parents=True, exist_ok=True)
    destination = runtime_root / source.name
    shutil.copy2(source, destination)
    return destination


def run_pilot(max_patients: int, output_dir: str | Path) -> dict[str, Any]:
    secret = os.environ.get("OP_SUBJECT_HMAC_KEY", "")
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "Missing GitHub Actions secret OP_SUBJECT_HMAC_KEY. "
            "Configure a stable secret of at least 32 bytes; never paste it into a log or commit."
        )

    # Import after the workflow has set ONCOPRECISION_AIME_ROOT.
    import aime
    from bcqe.schema_validation import validate_contract
    prepare_aime_runtime(aime)

    code_commit = os.environ.get("GITHUB_SHA", os.environ.get("ONCOPRECISION_CODE_COMMIT", "UNPINNED"))
    os.environ["ONCOPRECISION_CODE_COMMIT"] = code_commit

    pilot_report = aime.run_aime_pilot(
        download_b0=True,
        extract_b0=True,
        process_images=True,
        max_patients=max_patients,
        code_commit=code_commit,
    )
    processing = pilot_report.get("processing") or {}
    run_id = processing.get("run_id")
    if not run_id:
        raise RuntimeError("B0 runner completed without a run_id.")
    run_dir = Path(aime.RUN_ROOT) / "TC04_B0_FCM" / str(run_id)
    result_paths = sorted(run_dir.glob("image_*/result.json"))
    if not result_paths:
        raise RuntimeError("No result.json artifacts were produced by the real B0 run.")

    results: list[dict[str, Any]] = []
    feature_payloads: list[dict[str, Any]] = []
    for result_path in result_paths:
        result = json.loads(result_path.read_text(encoding="utf-8"))
        validate_contract(result, "tissue-characterization-result.schema.json")
        results.append(result)
        feature_path = result_path.parent / "features.json"
        if feature_path.is_file():
            feature_payloads.append(json.loads(feature_path.read_text(encoding="utf-8")))

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = build_aggregate_summary(
        processing, results, feature_payloads, code_commit=code_commit
    )
    validate_contract(summary, "tc04-b0-aggregate-summary.v1.schema.json")
    encoded = json.dumps(summary, indent=2, ensure_ascii=False)
    summary_path = out_dir / "tc04_b0_aggregate_summary.json"
    summary_path.write_text(encoded, encoding="utf-8")

    # Verify that no direct 6-digit subject key was accidentally copied into
    # the aggregate summary. Feature values are not scanned as identifiers.
    import re
    for result in results:
        subject_key = str(result.get("identifiers", {}).get("subject_key", ""))
        if re.fullmatch(r"\d{6}", subject_key):
            summary_path.unlink(missing_ok=True)
            raise RuntimeError("Raw six-digit patient identifier found in a TC04 result.")
    if any(
        key in encoded
        for result in results
        for key in (
            str(result.get("identifiers", {}).get("subject_key", "")),
            str(result.get("identifiers", {}).get("image_key", "")),
        )
        if key
    ):
        summary_path.unlink(missing_ok=True)
        raise RuntimeError("Identifier leakage detected in aggregate summary.")

    if int(processing.get("failed_image_count", 0)) > 0:
        print(
            f"TC04 B0 completed partially: {len(results)} images processed; "
            f"{processing.get('failed_image_count')} failed.",
            file=sys.stderr,
        )
    print(json.dumps({
        "status": summary["status"],
        "selected_images": summary["sample"]["selected_image_count"],
        "processed_images": summary["sample"]["processed_image_count"],
        "failed_images": summary["sample"]["failed_image_count"],
        "aggregate_summary": str(summary_path),
        "patient_level_artifacts_uploaded": False,
    }, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-patients", type=int, default=5)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    if not 5 <= args.max_patients <= 10:
        parser.error("--max-patients must be between 5 and 10 for aggregate-only publication")
    try:
        summary = run_pilot(args.max_patients, args.output_dir)
    except Exception as exc:
        print(f"TC04_B0_PILOT_FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0 if summary["status"] == "COMPLETED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
