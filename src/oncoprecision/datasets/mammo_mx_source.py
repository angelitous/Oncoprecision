"""Pinned source identity and metadata grammar for Mammo-MX.

Archive MD5 values identify the published Zenodo objects. They are not
per-image SHA-256 values.
"""
from __future__ import annotations

import re

RECORD_ID = 17740027
RECORD_DOI = "10.5281/zenodo.17740027"
EXPECTED_VERSION = "1.0.0"
EXPECTED_LICENSE = "cc-by-4.0"
RECORD_URL = f"https://zenodo.org/records/{RECORD_ID}"
API_URL = f"https://zenodo.org/api/records/{RECORD_ID}"

EXPECTED_FILES = {
    "B0.zip": "ab939d1fd5151d5962f933d61046a9ab",
    "B1.zip": "5c2ae315be42821d7eb0dd3bd35afa6b",
    "B2_Part_I_of_VII.zip": "eaca14492caea6ec6018918bce3f839a",
    "B2_Part_II_of_VII.zip": "df93d75854d37b2ff3842bca54023a70",
    "B2_Part_III_of_VII.zip": "1b67340453578960fb7ba4a8b4b98384",
    "B2_Part_IV_of_VII.zip": "dfeb8cd302b7fb5d7ecf032a914b73e8",
    "B2_Part_V_of_VII.zip": "78d86860acf7b49f228736d43e7c8b13",
    "B2_Part_VI_of_VII.zip": "d8fe085de134e54e4a71044cc59c8851",
    "B2_Part_VII_of_VII.zip": "54b47dd2dcfdda358609f4ae61d9a5f7",
    "B3.zip": "38bf96c5e77ef58dced7fa8a5656d234",
    "B4.zip": "aa6815f7af9b3bd7363fe3afc890a5e8",
    "B5.zip": "42f60e1dbced3f6228b0bc853c2aaf32",
    "B6.zip": "2a86030c08556fecb0bbae721803a3a8",
    "Metadata.csv": "aad9a12b988a684df831ec1338ed616f",
}
EXPECTED_SOURCE_MD5 = EXPECTED_FILES

COHORT_FILES = {
    "B0": ("B0.zip",),
    "B1": ("B1.zip",),
    "B2": tuple(
        f"B2_Part_{part}_of_VII.zip"
        for part in ("I", "II", "III", "IV", "V", "VI", "VII")
    ),
    "B3": ("B3.zip",),
    "B4": ("B4.zip",),
    "B5": ("B5.zip",),
    "B6": ("B6.zip",),
}
ALL_COHORTS = tuple(COHORT_FILES)
COHORT_ARCHIVES = {
    filename for cohort_files in COHORT_FILES.values() for filename in cohort_files
}

REQUIRED_METADATA_COLUMNS = {
    "ImageID",
    "Laterality",
    "View",
    "BIRADS",
    "Breast Density",
    "Patient Age",
    "Rows",
    "Columns",
}
IMAGE_ID_RE = re.compile(
    r"^(?P<patient>\d{6})_(?P<laterality>[RL])_(?P<view>CC|MLO)_"
    r"(?P<birads>B[0-6])_(?P<density>D[1-4])$"
)
DICOM_SUFFIXES = frozenset({".dcm", ".dicom", ".ima"})
