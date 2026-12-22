"""Command line: inspect columns, ingest a real release, validate and write the compatibility matrix."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from oncoprecision_lab.compatibility.source_task_matrix import build_matrix
from oncoprecision_lab.dataset_adapters import ADAPTERS, create_adapter
from oncoprecision_lab.dataset_adapters.base import AdapterConfig
from oncoprecision_lab.dataset_registry.inventory import build_file_manifest, build_inventory
from oncoprecision_lab.dataset_registry.manifests import DatasetManifest
from oncoprecision_lab.dataset_registry.registry import DatasetSourceRegistry
from oncoprecision_lab.domain_validation import DomainValidator
from oncoprecision_lab.foundation.serialization import to_jsonable
from oncoprecision_lab.ingestion.metadata_ingestion import ingest


def _config(a) -> AdapterConfig:
    return AdapterConfig(root=Path(a.root), release=a.release, metadata_csv=a.metadata_csv,
                         column_overrides=json.loads(a.overrides or "{}"), options=json.loads(a.options or "{}"))


def _common(p) -> None:
    p.add_argument("--dataset", required=True, choices=sorted(ADAPTERS))
    p.add_argument("--root", required=True)
    p.add_argument("--release", required=True)
    p.add_argument("--metadata-csv")
    p.add_argument("--options", help="JSON: adapter options (birads_scope, clinical_csv, ...)")
    p.add_argument("--overrides", help='JSON: {"logical_field": "actual column name"}')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="oncoprecision-ingest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("profiles")
    _common(sub.add_parser("inspect-columns"))
    ing = sub.add_parser("ingest")
    _common(ing)
    ing.add_argument("--out", required=True)
    ing.add_argument("--manifest", help="existing DATASET_MANIFEST.json (skips re-hashing the release)")
    ing.add_argument("--register-release", action="store_true",
                     help="declare that you verified the profile claims for THIS release (otherwise every task is BLOCK)")
    a = ap.parse_args(argv)
    reg = DatasetSourceRegistry.load_default()

    if a.cmd == "profiles":
        for pid in reg.ids():
            p = reg.get(pid)
            print(f"{pid:12s} {p.profile_status.value:20s} releases={list(p.reference_releases)} adapter={ADAPTERS[pid].implementation_level}")
        return 0
    adapter = create_adapter(a.dataset, _config(a))
    if a.cmd == "inspect-columns":
        print(json.dumps(adapter.inspect_columns(), indent=2))
        return 0

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    root = Path(a.root)
    manifest = (DatasetManifest.from_dict(json.loads(Path(a.manifest).read_text())) if a.manifest
                else build_file_manifest(root, a.dataset, a.release))
    snap = ingest(adapter, manifest)
    profile = reg.add_reference_release(a.dataset, a.release) if a.register_release else reg.get(a.dataset)
    report = DomainValidator(profile).run(snap, manifest, root)
    matrix = build_matrix({a.dataset: profile}, {a.dataset: report}, {a.dataset: a.release})
    (out / "DATASET_MANIFEST.json").write_text(json.dumps(manifest.to_dict(), indent=1))
    (out / "snapshot_summary.json").write_text(json.dumps(
        {"summary": snap.summary(), "content_hash": snap.content_hash(), "reader_status": snap.reader_status}, indent=1))
    (out / "validation_report.json").write_text(json.dumps(to_jsonable(report), indent=1))
    (out / "DATASET_COMPATIBILITY_MATRIX.json").write_text(json.dumps(matrix, indent=1))
    (out / "DATASET_INVENTORY.json").write_text(json.dumps(build_inventory([(profile, manifest, snap.summary())]), indent=1))
    print("evidence:", json.dumps(report.summary()))
    for task, row in matrix["datasets"][a.dataset]["tasks"].items():
        print(f"  {task:24s} {row['decision']:24s} {','.join(row['restrictions']) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
