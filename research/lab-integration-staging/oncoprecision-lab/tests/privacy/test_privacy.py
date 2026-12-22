"""Privacy: canonical artifacts carry pseudonymous ids and relative paths only."""
import json
import re

from oncoprecision_lab.foundation.serialization import canonical_json, to_jsonable
from oncoprecision_lab.experiments.manifest import ExperimentManifest
from tests import helpers as h

ABSOLUTE = re.compile(r'(^|["\s:=])(/(home|tmp|root|Users|mnt|var|etc)/|[A-Za-z]:\\\\)')
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}\b")


def assert_clean(text: str, root) -> None:
    assert str(root) not in text
    assert not ABSOLUTE.search(text), ABSOLUTE.search(text)
    assert not EMAIL.search(text)


def test_snapshot_serialization_has_no_absolute_paths(mx_root, mx):
    text = canonical_json(mx[2])
    assert_clean(text, mx_root)
    for img in mx[2].images.values():
        assert img.original_file is None or not img.original_file.startswith("/")


def test_adapter_drops_absolute_paths_from_the_source(tmp_path):
    h.write_csv(tmp_path / "m.csv", ["patient_id", "image_id", "file_path"],
                [["p", "a", f"{tmp_path}/images/a.dcm"], ["p", "b", "/etc/private/b.dcm"], ["p", "c", "C:\\data\\c.dcm"]])
    from oncoprecision_lab.dataset_adapters import create_adapter
    from oncoprecision_lab.dataset_adapters.base import AdapterConfig
    snap = create_adapter("mammo_mx", AdapterConfig(root=tmp_path, release="r", metadata_csv="m.csv")).build_snapshot()
    files = {i.source_record_id: i.original_file for i in snap.images.values()}
    assert files == {"a": "images/a.dcm", "b": None, "c": None}      # inside-root path relativized, others dropped
    assert_clean(canonical_json(snap), tmp_path)


def test_manifests_and_evidence_are_relative_and_clean(mx_root, mx, vindr_detection_run):
    assert_clean(json.dumps(mx[1].to_dict()), mx_root)
    assert_clean(canonical_json(mx[3]), mx_root)
    assert_clean(json.dumps(vindr_detection_run[0].manifest.to_dict()), "/nonexistent")


def test_canonical_records_have_no_direct_identifier_fields(mx):
    forbidden = {"name", "patient_name", "birth_date", "dob", "address", "phone", "email", "mrn", "ssn"}
    def keys(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k.lower()
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    assert not (set(keys(to_jsonable(mx[2]))) & forbidden)


def test_institution_is_a_code_not_a_free_text_name(tmp_path):
    h.write_csv(tmp_path / "m.csv", ["patient_id", "image_id", "institution"], [["p", "a", "SITE-07"]])
    from oncoprecision_lab.dataset_adapters import create_adapter
    from oncoprecision_lab.dataset_adapters.base import AdapterConfig
    snap = create_adapter("mammo_mx", AdapterConfig(root=tmp_path, release="r", metadata_csv="m.csv")).build_snapshot()
    assert next(iter(snap.acquisitions.values())).institution_code == "SITE-07"
