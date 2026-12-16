import json

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import (
    DigitalMammographyXRayImageStorageForPresentation,
    ExplicitVRLittleEndian,
    generate_uid,
)

from scripts.create_mammo_mx_pixel_privacy_review import (
    PixelReviewError,
    create_gallery,
    build_html,
    make_display_views,
    validate_human_review,
    write_grayscale_png,
)


def make_test_dataset(photometric: str, pixel_bytes: bytes) -> FileDataset:
    file_meta = FileMetaDataset()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset("synthetic.dcm", {}, file_meta=file_meta, preamble=b"\x00" * 128)
    ds.Rows = 2
    ds.Columns = 3 if len(pixel_bytes) == 6 else 2
    ds.SamplesPerPixel = 1
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PhotometricInterpretation = photometric
    ds.PixelData = pixel_bytes
    return ds


def test_pixel_display_views_are_two_dimensional_and_monochrome():
    ds = make_test_dataset("MONOCHROME2", bytes([0, 20, 40, 60, 80, 100]))

    auto_view, full_view = make_display_views(ds)

    assert auto_view.shape == (2, 3)
    assert full_view.shape == (2, 3)
    assert auto_view.dtype == np.uint8
    assert full_view.dtype == np.uint8
    assert int(full_view.min()) == 0
    assert int(full_view.max()) < 255


def test_monochrome1_is_inverted_for_privacy_display():
    base = make_test_dataset("MONOCHROME2", bytes([0, 64, 128, 255]))
    inverted = make_test_dataset("MONOCHROME1", bytes([0, 64, 128, 255]))

    normal_auto, normal_full = make_display_views(base)
    inverted_auto, inverted_full = make_display_views(inverted)

    assert np.array_equal(inverted_auto, 255 - normal_auto)
    assert np.array_equal(inverted_full, 255 - normal_full)


def test_png_writer_creates_valid_png_signature(tmp_path):
    pixels = np.array([[0, 128], [200, 255]], dtype=np.uint8)
    path = tmp_path / "preview.png"

    write_grayscale_png(path, pixels)

    payload = path.read_bytes()
    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(payload) > 40


def test_gallery_html_is_offline_and_uses_only_pseudonyms():
    cards = [{
        "image_id": "img_" + ("a" * 32),
        "rows": 2,
        "columns": 3,
    }]
    page = build_html(cards, "mammo-mx-17740027")

    assert "https://" not in page
    assert "http://" not in page
    assert "img_" + ("a" * 32) in page
    assert "PATIENT-NAME-SECRET" not in page
    assert "direct_identifier_visible" in page
    assert "Export local review JSON" in page


def test_human_review_validator_exports_aggregate_only(tmp_path):
    review = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "review_scope": "DERIVED_B0_IMAGES_ONLY",
        "reviewed_at": "2026-12-15T23:30:00+00:00",
        "reviewer": {
            "name": "SYNTHETIC REVIEWER SECRET",
            "qualification": "Synthetic test",
            "authorization_reference": "SYNTHETIC-AUTH-001",
        },
        "images": [
            {
                "image_id": "img_" + ("a" * 32),
                "burned_in_text": "NO",
                "direct_identifier_visible": "NO",
                "other_identifying_information": "NO",
                "anatomy_at_risk": "NO",
                "note": "SYNTHETIC LOCAL NOTE",
            },
            {
                "image_id": "img_" + ("b" * 32),
                "burned_in_text": "NO",
                "direct_identifier_visible": "NO",
                "other_identifying_information": "NO",
                "anatomy_at_risk": "NO",
                "note": "SYNTHETIC LOCAL NOTE",
            },
        ],
    }
    source = tmp_path / "review.json"
    source.write_text(json.dumps(review), encoding="utf-8")
    manifest = tmp_path / "derivation_manifest.local.json"
    manifest.write_text(json.dumps({
        "derived_instances": [
            {"derived_image_id": "img_" + ("a" * 32)},
            {"derived_image_id": "img_" + ("b" * 32)},
        ]
    }), encoding="utf-8")

    summary = validate_human_review(source, manifest, expected_count=2)
    serialized = json.dumps(summary)

    assert summary["reviewed_images"] == 2
    assert summary["all_images_marked_clear"] is True
    assert summary["privacy_decision"] == "VISUAL_SCREEN_CLEAR_PENDING_GOVERNANCE"
    assert summary["reviewer_identity_exported"] is False
    assert summary["per_image_decisions_exported"] is False
    assert "SYNTHETIC REVIEWER SECRET" not in serialized
    assert "SYNTHETIC LOCAL NOTE" not in serialized

def test_gallery_failure_does_not_promote_partial_output(tmp_path):
    source_root = tmp_path / "derived-dicom"
    source_root.mkdir()

    for index in range(20):
        file_meta = FileMetaDataset()
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        file_meta.MediaStorageSOPClassUID = DigitalMammographyXRayImageStorageForPresentation
        file_meta.MediaStorageSOPInstanceUID = generate_uid()
        image_id = "img_" + f"{index:032x}"
        ds = FileDataset(
            str(source_root / f"{image_id}.dcm"),
            {},
            file_meta=file_meta,
            preamble=b"\x00" * 128,
        )
        ds.SOPClassUID = DigitalMammographyXRayImageStorageForPresentation
        ds.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
        ds.Modality = "MG"
        ds.NumberOfFrames = 1
        ds.Rows = 1
        ds.Columns = 1
        ds.save_as(str(source_root / f"{image_id}.dcm"), enforce_file_format=True)

    output_root = tmp_path / "pixel-review"
    with __import__("pytest").raises(
        PixelReviewError,
        match="UNEXPECTED_TRANSFER_SYNTAX_FOR_B0_REVIEW",
    ):
        create_gallery(source_root, output_root, expected_count=20)

    assert not output_root.exists()
    assert output_root.with_name(output_root.name + ".staging").exists()

