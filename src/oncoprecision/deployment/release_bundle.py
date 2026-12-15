"""Build a verifiable, Windows-oriented local deployment bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tomllib
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence


BUNDLE_FILES = (
    "README.md",
    "docs/deployment/LOCAL_HYBRID_RELEASE.md",
    "pyproject.toml",
    "docs/architecture/MASTER_PIPELINE_AND_PHASES.md",
    "docs/research/STREAMING_ASSET_LIFECYCLE.md",
    "docs/research/STREAMING_STORAGE_POLICY.md",
    "scripts/windows/Install-OncoPrecisionAutonomousWorker.ps1",
    "scripts/windows/Install-OncoPrecisionRelease.ps1",
    "examples/autonomous-worker.config.example.json",
)

QUICKSTART = """OncoPrecision local-first deployment
=====================================

1. Run Install-OncoPrecisionRelease.ps1 from an elevated-free PowerShell session.
2. The installer verifies the release checksum and every bundled file hash.
3. The installer creates an isolated Python environment and installs the
   OncoPrecision wheel plus the optional PhysioNet connector.
4. The example worker configuration is copied only if a private configuration
   does not already exist. No scheduled worker is started automatically.

Before processing any source images:
- Keep the DatasetRecord, DUA/access attestation, PhysioNet session, identity
  keys, source DICOMs and all patient-bearing files outside this bundle and Git.
- Confirm accepted governance and exact source/version authorization.
- Use the existing Experiment Registry and an active verified run.
- Retrieve only source assets requested by an authorized pathway. The raw-image
  cache is bounded and SHA-256 verified; durable run evidence and selected
  checkpoints are stored separately.

This package installs software only. It does not download patient data, create
labels, train a model, connect a PACS, create a remote database, or authorize
clinical use. OncoPrecision remains a research prototype, not a medical device.
"""


@dataclass(frozen=True, slots=True)
class BundleResult:
    archive_path: Path
    checksum_path: Path
    manifest_path: Path
    version: str
    channel: str
    commit: str


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _project_version(project_root: Path) -> str:
    pyproject_path = project_root / "pyproject.toml"
    with pyproject_path.open("rb") as stream:
        project = tomllib.load(stream).get("project", {})
    version = project.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("pyproject.toml must define a non-empty project.version.")
    if not re.fullmatch(r"[0-9A-Za-z.+!-]+", version):
        raise ValueError("Project version contains unsupported filename characters.")
    return version


def build_release_bundle(
    project_root: Path,
    wheel_dir: Path,
    output_dir: Path,
    channel: str,
    commit: str,
) -> BundleResult:
    """Build a self-verifying bundle without copying dataset or patient files."""
    root = project_root.resolve(strict=True)
    wheels = wheel_dir.resolve(strict=True)
    output = output_dir.resolve()
    if channel not in {"edge", "stable"}:
        raise ValueError("channel must be either 'edge' or 'stable'.")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit):
        raise ValueError("commit must be a Git SHA containing 7 to 40 hex characters.")

    wheel_candidates = sorted(wheels.glob("oncoprecision-*.whl"))
    if len(wheel_candidates) != 1:
        raise ValueError(
            f"Expected exactly one oncoprecision wheel in {wheels}; "
            f"found {len(wheel_candidates)}."
        )

    version = _project_version(root)
    wheel = wheel_candidates[0]
    if f"-{version}-" not in wheel.name:
        raise ValueError(
            f"Wheel version does not match pyproject version {version}: {wheel.name}"
        )

    sources: list[tuple[str, Path]] = []
    for relative in BUNDLE_FILES:
        source = (root / relative).resolve(strict=True)
        if not source.is_file() or root not in source.parents:
            raise ValueError(f"Required bundle file is missing or outside project: {relative}")
        sources.append((relative, source))
    sources.append((f"wheels/{wheel.name}", wheel))

    output.mkdir(parents=True, exist_ok=True)
    archive_name = (
        f"OncoPrecision-{version}-{channel}-{commit[:10].lower()}-windows.zip"
    )
    archive_path = output / archive_name
    manifest_path = output / "bundle-manifest.json"
    checksum_path = output / f"{archive_name}.sha256"

    manifest_files = []
    for relative, source in sources:
        manifest_files.append(
            {
                "path": relative.replace("\\", "/"),
                "size_bytes": source.stat().st_size,
                "sha256": _sha256(source),
            }
        )

    manifest = {
        "schema_version": 1,
        "product": "OncoPrecision",
        "version": version,
        "channel": channel,
        "git_commit": commit.lower(),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "target": {
            "operating_system": "Windows",
            "python": ">=3.11",
            "deployment_model": "local-first-hybrid",
        },
        "data_policy": {
            "patient_images_included": False,
            "dicom_pixel_data_included": False,
            "credentials_or_dua_included": False,
            "source_data_must_be_retrieved_through_authorized_adapters": True,
        },
        "files": manifest_files,
    }
    manifest_bytes = (
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    try:
        with zipfile.ZipFile(
            archive_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for relative, source in sources:
                archive.write(source, arcname=relative.replace("\\", "/"))
            archive.writestr("bundle-manifest.json", manifest_bytes)
            archive.writestr("DEPLOYMENT-QUICKSTART.txt", QUICKSTART)
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise

    archive_digest = _sha256(archive_path)
    checksum_path.write_text(
        f"{archive_digest}  {archive_path.name}\n", encoding="ascii"
    )
    manifest_path.write_bytes(manifest_bytes)
    return BundleResult(
        archive_path=archive_path,
        checksum_path=checksum_path,
        manifest_path=manifest_path,
        version=version,
        channel=channel,
        commit=commit.lower(),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--channel", choices=("edge", "stable"), required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args(argv)

    result = build_release_bundle(
        project_root=args.project_root,
        wheel_dir=args.wheel_dir,
        output_dir=args.output_dir,
        channel=args.channel,
        commit=args.commit,
    )
    print(f"Bundle: {result.archive_path}")
    print(f"SHA-256: {result.checksum_path}")
    print(f"Manifest: {result.manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
