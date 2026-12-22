from __future__ import annotations

import json

from oncoprecision.datasets.source_adapters.cli import build_parser, main


def test_source_audit_cli_exposes_both_source_commands(tmp_path):
    parser = build_parser()
    cbis = parser.parse_args([
        "audit-cbis-ddsm",
        "--data-root", str(tmp_path / "cbis"),
        "--crosswalk", str(tmp_path / "cbis-crosswalk.csv"),
        "--mass-train-csv", str(tmp_path / "mass-train.csv"),
        "--mass-test-csv", str(tmp_path / "mass-test.csv"),
        "--calc-train-csv", str(tmp_path / "calc-train.csv"),
        "--calc-test-csv", str(tmp_path / "calc-test.csv"),
        "--output", str(tmp_path / "cbis-index.json"),
    ])
    inbreast = parser.parse_args([
        "audit-inbreast",
        "--dicom-dir", str(tmp_path / "AllDICOMs"),
        "--xml-dir", str(tmp_path / "AllXML"),
        "--crosswalk", str(tmp_path / "inbreast-crosswalk.csv"),
        "--output", str(tmp_path / "inbreast-index.json"),
    ])

    assert cbis.command == "audit-cbis-ddsm"
    assert cbis.mass_train_csv.name == "mass-train.csv"
    assert cbis.calc_test_csv.name == "calc-test.csv"
    assert inbreast.command == "audit-inbreast"
    assert inbreast.dicom_dir.name == "AllDICOMs"
    assert inbreast.xml_dir.name == "AllXML"


def test_source_audit_cli_fails_closed_on_missing_external_source_root(tmp_path, capsys):
    result = main([
        "audit-cbis-ddsm",
        "--data-root", str(tmp_path / "missing-source"),
        "--crosswalk", str(tmp_path / "missing-crosswalk.csv"),
        "--mass-train-csv", str(tmp_path / "mass-train.csv"),
        "--mass-test-csv", str(tmp_path / "mass-test.csv"),
        "--calc-train-csv", str(tmp_path / "calc-train.csv"),
        "--calc-test-csv", str(tmp_path / "calc-test.csv"),
        "--output", str(tmp_path / "audit-index.json"),
    ])

    assert result == 2
    assert json.loads(capsys.readouterr().err) == {
        "error": "INPUT_PATH_MISSING_OR_UNREADABLE"
    }
    assert not (tmp_path / "audit-index.json").exists()
