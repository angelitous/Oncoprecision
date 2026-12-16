from __future__ import annotations

import argparse
import html
import json
import re
import struct
import zlib
from datetime import datetime
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pydicom
from pydicom.pixels import get_decoder

PSEUDONYM_PATTERN = re.compile(r"^img_[0-9a-f]{32}$")
SUPPORTED_TRANSFER_SYNTAXES = {"1.2.840.10008.1.2.4.70"}
REVIEW_VALUES = {"YES", "NO", "UNCERTAIN"}


class PixelReviewError(RuntimeError):
    """Raised when a local privacy-review gallery cannot be generated safely."""


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", checksum)


def write_grayscale_png(path: Path, pixels: np.ndarray) -> None:
    if pixels.ndim != 2 or pixels.dtype != np.uint8:
        raise PixelReviewError("PNG_INPUT_MUST_BE_2D_UINT8")
    height, width = pixels.shape
    rows = b"".join(b"\x00" + pixels[row].tobytes() for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(rows, level=6))
        + png_chunk(b"IEND", b"")
    )


def scale_uint8(array: np.ndarray, lower: float, upper: float) -> np.ndarray:
    if not np.isfinite(lower) or not np.isfinite(upper) or upper <= lower:
        finite = array[np.isfinite(array)]
        if finite.size == 0:
            raise PixelReviewError("PIXEL_ARRAY_HAS_NO_FINITE_VALUES")
        lower, upper = float(finite.min()), float(finite.max())
    if upper <= lower:
        return np.zeros(array.shape, dtype=np.uint8)
    scaled = (array.astype(np.float64) - lower) * (255.0 / (upper - lower))
    return np.clip(scaled, 0, 255).astype(np.uint8)


def make_display_views(ds: pydicom.dataset.Dataset) -> tuple[np.ndarray, np.ndarray]:
    try:
        decoded = np.asarray(ds.pixel_array)
    except Exception as exc:
        raise PixelReviewError("PIXEL_DECODE_FAILED_INSTALL_PYTHON_GDCM") from exc
    if decoded.ndim != 2:
        raise PixelReviewError("PIXEL_REVIEW_REQUIRES_SINGLE_FRAME_MONOCHROME")
    photo = str(getattr(ds, "PhotometricInterpretation", "")).upper()
    if photo not in {"MONOCHROME1", "MONOCHROME2"}:
        raise PixelReviewError("PIXEL_REVIEW_REQUIRES_MONOCHROME1_OR_2")

    values = decoded.astype(np.float64, copy=False)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        raise PixelReviewError("PIXEL_ARRAY_HAS_NO_FINITE_VALUES")

    low, high = np.percentile(finite, [0.5, 99.5])
    auto_view = scale_uint8(values, float(low), float(high))

    bits = int(getattr(ds, "BitsStored", 0) or 0)
    if not 1 <= bits <= 32:
        raise PixelReviewError("BITS_STORED_INVALID")
    signed = int(getattr(ds, "PixelRepresentation", 0) or 0) == 1
    full_low = -(2 ** (bits - 1)) if signed else 0
    full_high = (2 ** (bits - 1)) - 1 if signed else (2**bits) - 1
    full_view = scale_uint8(values, float(full_low), float(full_high))

    if photo == "MONOCHROME1":
        auto_view = 255 - auto_view
        full_view = 255 - full_view
    return auto_view, full_view


def build_html(cards: list[dict[str, Any]], dataset_id: str) -> str:
    sections = []
    for card in cards:
        image_id = html.escape(card["image_id"], quote=True)
        sections.append(
            f"""
<section class="card" data-image-id="{image_id}">
<h2>{image_id}</h2>
<p>{card["rows"]} × {card["columns"]} pixels. Privacy screening only; not diagnostic interpretation.</p>
<div class="images">
<figure><figcaption>Auto contrast</figcaption><a href="images/{image_id}_auto.png" target="_blank" rel="noopener"><img src="images/{image_id}_auto.png" alt="Auto contrast view"></a></figure>
<figure><figcaption>Stored code-value range</figcaption><a href="images/{image_id}_full.png" target="_blank" rel="noopener"><img src="images/{image_id}_full.png" alt="Full range view"></a></figure>
</div>
<div class="decisions">
<label>Burned-in text visible?<select data-field="burned_in_text"><option value="">Select</option><option>NO</option><option>YES</option><option>UNCERTAIN</option></select></label>
<label>Direct identifier visible?<select data-field="direct_identifier_visible"><option value="">Select</option><option>NO</option><option>YES</option><option>UNCERTAIN</option></select></label>
<label>Other identifying information visible?<select data-field="other_identifying_information"><option value="">Select</option><option>NO</option><option>YES</option><option>UNCERTAIN</option></select></label>
<label>Could redaction impair breast tissue or clinical content?<select data-field="anatomy_at_risk"><option value="">Select</option><option>NO</option><option>YES</option><option>UNCERTAIN</option></select></label>
<label>Local note (do not enter patient identifiers)<textarea data-field="note" rows="2"></textarea></label>
</div>
</section>
"""
        )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>OncoPrecision local pixel privacy review</title>
<style>
body{{margin:0 auto;padding:22px;max-width:1450px;font-family:Segoe UI,Arial,sans-serif;color:#222;background:#f4f5f6}}
header,.card{{background:white;border:1px solid #d7dbe0;border-radius:10px;padding:18px;margin-bottom:18px}}
.notice{{padding:12px;background:#fff7e6;border-left:4px solid #bd7a16}}
.reviewer,.decisions{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}}
label{{display:flex;flex-direction:column;gap:5px;font-size:14px}}
input,select,textarea{{font:inherit;padding:8px;border:1px solid #9ba3ad;border-radius:5px}}
.images{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}}
figure{{margin:0;background:#111;color:white;padding:8px}} img{{width:100%;height:auto;max-height:900px;object-fit:contain;display:block}}
.actions{{display:flex;gap:10px;position:sticky;bottom:0;padding:12px;background:#f4f5f6}}
button{{padding:12px 18px;border:0;border-radius:6px;background:#24384c;color:white;font:inherit;cursor:pointer}}
</style></head><body>
<header><h1>OncoPrecision — local pixel privacy review</h1>
<p><strong>Dataset:</strong> {html.escape(dataset_id)}</p>
<p class="notice"><strong>Research privacy screen only.</strong> Inspect every image at full resolution by opening its PNG link. This is not a diagnostic viewer and does not certify de-identification. Do not mask automatically: any redaction needs a separately reviewed ROI and proof that breast tissue and clinical information are not obscured. This page is offline and sends no data over the network.</p>
<div class="reviewer">
<label>Reviewer name<input id="reviewer_name" autocomplete="off"></label>
<label>Qualification / role<input id="reviewer_qualification" autocomplete="off"></label>
<label>Institution / authorization reference<input id="reviewer_authorization" autocomplete="off"></label>
</div><p id="progress">0 / {len(cards)} images reviewed</p></header>
{''.join(sections)}
<div class="actions"><button type="button" id="export">Export local review JSON</button><button type="button" id="summary">Show completion summary</button></div>
<script>
"use strict";
const cards = Array.from(document.querySelectorAll(".card"));
function collect() {{
 return cards.map(card => {{
  const row = {{image_id: card.dataset.imageId}};
  card.querySelectorAll("[data-field]").forEach(control => row[control.dataset.field] = control.value);
  return row;
 }});
}}
function updateProgress() {{
 const rows = collect();
 const complete = rows.filter(row => ["burned_in_text","direct_identifier_visible","other_identifying_information","anatomy_at_risk"].every(key => ["YES","NO","UNCERTAIN"].includes(row[key]))).length;
 document.getElementById("progress").textContent = complete + " / " + rows.length + " images reviewed";
}}
document.addEventListener("change", updateProgress);
document.getElementById("export").addEventListener("click", () => {{
 const reviewer = {{
  name: document.getElementById("reviewer_name").value.trim(),
  qualification: document.getElementById("reviewer_qualification").value.trim(),
  authorization_reference: document.getElementById("reviewer_authorization").value.trim()
 }};
 const rows = collect();
 const complete = rows.every(row => ["burned_in_text","direct_identifier_visible","other_identifying_information","anatomy_at_risk"].every(key => ["YES","NO","UNCERTAIN"].includes(row[key])));
 if (!reviewer.name || !reviewer.qualification || !reviewer.authorization_reference || !complete) {{
  alert("Complete reviewer authorization and all four decisions for every image before exporting.");
  return;
 }}
 const payload = {{
  schema_version:"1.0", dataset_id:"{html.escape(dataset_id)}", review_scope:"DERIVED_B0_IMAGES_ONLY",
  reviewer:reviewer, reviewed_at:new Date().toISOString(), images:rows,
  automatic_deidentification_claim:false, final_release_decision:"REQUIRES_INDEPENDENT_GOVERNANCE_REVIEW"
 }};
 const blob = new Blob([JSON.stringify(payload,null,2)],{{type:"application/json"}});
 const url = URL.createObjectURL(blob);
 const anchor = document.createElement("a"); anchor.href=url;
 anchor.download="aime_b0_pixel_privacy_review.local.json"; anchor.click();
 URL.revokeObjectURL(url);
}});
document.getElementById("summary").addEventListener("click", () => {{
 const rows = collect();
 const count = key => rows.filter(row => row[key] === "YES").length + " YES / " + rows.filter(row => row[key] === "UNCERTAIN").length + " UNCERTAIN";
 alert("Images: "+rows.length+"\\nBurned-in text: "+count("burned_in_text")+"\\nDirect identifiers: "+count("direct_identifier_visible")+"\\nOther identifiers: "+count("other_identifying_information")+"\\nAnatomy at risk: "+count("anatomy_at_risk"));
}});
updateProgress();
</script></body></html>"""


def create_gallery(dicom_root: Path, output_root: Path, expected_count: int = 20) -> dict[str, Any]:
    if not dicom_root.is_dir():
        raise FileNotFoundError("DERIVED_DICOM_DIRECTORY_MISSING")
    staging_root = output_root.with_name(output_root.name + ".staging")
    if output_root.exists() or staging_root.exists():
        raise PixelReviewError("PIXEL_REVIEW_OUTPUT_ALREADY_EXISTS")

    files = sorted(path for path in dicom_root.glob("*.dcm") if path.is_file() and not path.is_symlink())
    if len(files) != expected_count:
        raise PixelReviewError("DERIVED_DICOM_COUNT_MISMATCH")

    staging_root.mkdir(parents=True, exist_ok=False)
    image_root = staging_root / "images"
    image_root.mkdir()
    cards = []
    transfer_counts = Counter()
    seen = set()

    for path in files:
        image_id = path.stem
        if not PSEUDONYM_PATTERN.fullmatch(image_id) or image_id in seen:
            raise PixelReviewError("DERIVED_FILENAME_NOT_UNIQUE_PSEUDONYM")
        seen.add(image_id)

        ds = pydicom.dcmread(str(path), force=False)
        if str(getattr(ds, "Modality", "")).upper() != "MG":
            raise PixelReviewError("DERIVED_MODALITY_NOT_MG")
        if int(getattr(ds, "NumberOfFrames", 1)) != 1:
            raise PixelReviewError("MULTIFRAME_PIXEL_REVIEW_NOT_SUPPORTED")
        transfer = str(ds.file_meta.TransferSyntaxUID)
        if transfer not in SUPPORTED_TRANSFER_SYNTAXES:
            raise PixelReviewError("UNEXPECTED_TRANSFER_SYNTAX_FOR_B0_REVIEW")
        if not get_decoder(transfer).available_plugins:
            raise PixelReviewError("JPEG_LOSSLESS_SV1_DECODER_MISSING_INSTALL_PYTHON_GDCM")

        auto_view, full_view = make_display_views(ds)
        write_grayscale_png(image_root / (image_id + "_auto.png"), auto_view)
        write_grayscale_png(image_root / (image_id + "_full.png"), full_view)
        cards.append({
            "image_id": image_id,
            "rows": int(ds.Rows),
            "columns": int(ds.Columns),
        })
        transfer_counts[transfer] += 1

    (staging_root / "index.html").write_text(
        build_html(cards, "mammo-mx-17740027"), encoding="utf-8"
    )
    manifest = {
        "schema_version": "1.0",
        "dataset_id": "mammo-mx-17740027",
        "scope": "DERIVED_B0_LOCAL_VISUAL_PRIVACY_REVIEW",
        "images": len(cards),
        "preview_images_created": len(cards) * 2,
        "transfer_syntax_distribution": dict(transfer_counts),
        "raw_identifiers_emitted": False,
        "source_filenames_emitted": False,
        "source_dicom_modified": False,
        "pixel_data_decoded": True,
        "pixel_data_modified": False,
        "human_review_required": True,
        "pixel_privacy_status": "REQUIRES_HUMAN_REVIEW",
        "network_access": False,
        "clinical_interpretation": False,
    }
    (staging_root / "pixel_review_manifest.local.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    staging_root.rename(output_root)
    return manifest


def validate_human_review(
    review_path: Path,
    derived_manifest_path: Path,
    expected_count: int = 20,
) -> dict[str, Any]:
    payload = json.loads(review_path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != "1.0":
        raise PixelReviewError("HUMAN_REVIEW_SCHEMA_VERSION_INVALID")
    if payload.get("dataset_id") != "mammo-mx-17740027":
        raise PixelReviewError("HUMAN_REVIEW_DATASET_ID_MISMATCH")
    if payload.get("review_scope") != "DERIVED_B0_IMAGES_ONLY":
        raise PixelReviewError("HUMAN_REVIEW_SCOPE_INVALID")

    reviewed_at = str(payload.get("reviewed_at", "")).strip()
    try:
        review_timestamp = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PixelReviewError("HUMAN_REVIEW_TIMESTAMP_INVALID") from exc
    if review_timestamp.tzinfo is None:
        raise PixelReviewError("HUMAN_REVIEW_TIMESTAMP_MUST_INCLUDE_TIMEZONE")

    local_manifest = json.loads(derived_manifest_path.read_text(encoding="utf-8"))
    expected_ids = {
        str(item.get("derived_image_id", ""))
        for item in local_manifest.get("derived_instances", [])
    }
    if len(expected_ids) != expected_count or "" in expected_ids:
        raise PixelReviewError("DERIVED_MANIFEST_IMAGE_SET_INVALID")

    images = payload.get("images", [])
    if len(images) != expected_count:
        raise PixelReviewError("HUMAN_REVIEW_IMAGE_COUNT_MISMATCH")
    reviewer = payload.get("reviewer", {})
    if not all(str(reviewer.get(field, "")).strip() for field in (
        "name", "qualification", "authorization_reference"
    )):
        raise PixelReviewError("REVIEWER_ATTESTATION_INCOMPLETE")

    seen = set()
    fields = (
        "burned_in_text", "direct_identifier_visible",
        "other_identifying_information", "anatomy_at_risk",
    )
    counts = {field: Counter() for field in fields}
    for image in images:
        image_id = str(image.get("image_id", ""))
        if not PSEUDONYM_PATTERN.fullmatch(image_id) or image_id in seen:
            raise PixelReviewError("REVIEW_IMAGE_ID_INVALID_OR_DUPLICATED")
        seen.add(image_id)
        for field in fields:
            value = image.get(field)
            if value not in REVIEW_VALUES:
                raise PixelReviewError("REVIEW_DECISION_INVALID_OR_MISSING")
            counts[field][value] += 1

    if seen != expected_ids:
        raise PixelReviewError("HUMAN_REVIEW_IMAGE_SET_DOES_NOT_MATCH_DERIVED_MANIFEST")

    all_clear = all(counts[field]["NO"] == expected_count for field in fields)
    return {
        "schema_version": "1.0",
        "dataset_id": payload.get("dataset_id", "mammo-mx-17740027"),
        "scope": "DERIVED_B0_LOCAL_VISUAL_PRIVACY_REVIEW",
        "reviewed_images": len(images),
        "burned_in_text": dict(counts["burned_in_text"]),
        "direct_identifier_visible": dict(counts["direct_identifier_visible"]),
        "other_identifying_information": dict(counts["other_identifying_information"]),
        "anatomy_at_risk": dict(counts["anatomy_at_risk"]),
        "all_images_marked_clear": all_clear,
        "reviewer_authorization_present": True,
        "reviewer_identity_exported": False,
        "per_image_decisions_exported": False,
        "pixel_data_modified": False,
        "patient_identity_removed_claim": False,
        "privacy_decision": (
            "VISUAL_SCREEN_CLEAR_PENDING_GOVERNANCE"
            if all_clear else "REQUIRES_PIXEL_REDACTION_OR_SECOND_REVIEW"
        ),
        "training_eligible": False,
        "clinical_use": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Local-only Mammo-MX B0 pixel privacy review.")
    sub = parser.add_subparsers(dest="command", required=True)
    gallery = sub.add_parser("gallery")
    gallery.add_argument("--dicom-root", type=Path, required=True)
    gallery.add_argument("--output-root", type=Path, required=True)
    gallery.add_argument("--expected-count", type=int, default=20)

    validate = sub.add_parser("validate")
    validate.add_argument("--review-json", type=Path, required=True)
    validate.add_argument("--derived-manifest", type=Path, required=True)
    validate.add_argument("--output", type=Path, required=True)
    validate.add_argument("--expected-count", type=int, default=20)
    args = parser.parse_args()

    if args.command == "gallery":
        manifest = create_gallery(args.dicom_root, args.output_root, args.expected_count)
        print("PIXEL_PRIVACY_GALLERY=COMPLETE")
        print(f"IMAGES={manifest['images']}")
        print(f"PIXEL_REVIEW={manifest['pixel_privacy_status']}")
        print(f"HTML={args.output_root / 'index.html'}")
        return 0

    summary = validate_human_review(
        args.review_json,
        args.derived_manifest,
        args.expected_count,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("PIXEL_HUMAN_REVIEW_VALIDATION=COMPLETE")
    print(f"REVIEWED_IMAGES={summary['reviewed_images']}")
    print(f"PRIVACY_DECISION={summary['privacy_decision']}")
    print("REVIEWER_IDENTITY_EXPORTED=FALSE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
