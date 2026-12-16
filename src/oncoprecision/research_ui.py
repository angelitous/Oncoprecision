"""Local Streamlit research viewer for the OncoPrecision loopback API."""
from __future__ import annotations

import base64
import json
import os
from typing import Any

import requests
import streamlit as st
import streamlit.components.v1 as components


st.set_page_config(
    page_title="OncoPrecision Research",
    page_icon="",
    layout="wide",
    initial_sidebar_state="expanded",
)

DEFAULT_API = os.environ.get("ONCOPRECISION_API_URL", "http://127.0.0.1:8765")


def api_json(base: str, path: str, timeout: int = 15) -> dict[str, Any]:
    response = requests.get(f"{base.rstrip('/')}{path}", timeout=timeout)
    response.raise_for_status()
    return response.json()


def api_post(base: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = requests.post(f"{base.rstrip('/')}{path}", json=payload, timeout=30)
    response.raise_for_status()
    return response.json()


def render_image_viewer(png_bytes: bytes, title: str) -> None:
    encoded = base64.b64encode(png_bytes).decode("ascii")
    html = f"""
<div style="background:#080808;color:#eee;padding:8px;border-radius:8px">
  <div style="font:13px Arial,sans-serif;padding:4px 8px">{title}</div>
  <canvas id="op-viewer" style="width:100%;height:620px;display:block;cursor:grab;background:#000"></canvas>
  <div style="font:12px Arial,sans-serif;color:#aaa;padding:6px 8px">
    Mouse wheel: zoom · Drag: pan · Double-click: fit image · Visualization only; not a diagnostic display.
  </div>
</div>
<script>
(function() {{
  const canvas = document.getElementById("op-viewer");
  const context = canvas.getContext("2d");
  const image = new Image();
  image.src = "data:image/png;base64,{encoded}";
  let scale = 1, offsetX = 0, offsetY = 0, dragging = false, startX = 0, startY = 0;
  function resize() {{
    const ratio = window.devicePixelRatio || 1;
    const box = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(box.width * ratio));
    canvas.height = Math.max(1, Math.round(box.height * ratio));
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    fit();
  }}
  function fit() {{
    const box = canvas.getBoundingClientRect();
    if (!image.naturalWidth) return;
    scale = Math.min(box.width / image.naturalWidth, box.height / image.naturalHeight);
    offsetX = (box.width - image.naturalWidth * scale) / 2;
    offsetY = (box.height - image.naturalHeight * scale) / 2;
    draw();
  }}
  function draw() {{
    const box = canvas.getBoundingClientRect();
    context.fillStyle = "#000";
    context.fillRect(0, 0, box.width, box.height);
    if (image.complete && image.naturalWidth) {{
      context.imageSmoothingEnabled = false;
      context.drawImage(image, offsetX, offsetY, image.naturalWidth * scale, image.naturalHeight * scale);
    }}
  }}
  image.onload = fit;
  canvas.addEventListener("wheel", function(event) {{
    event.preventDefault();
    const box = canvas.getBoundingClientRect();
    const x = event.clientX - box.left, y = event.clientY - box.top;
    const next = Math.max(0.1, Math.min(12, scale * (event.deltaY < 0 ? 1.15 : 0.87)));
    offsetX = x - (x - offsetX) * next / scale;
    offsetY = y - (y - offsetY) * next / scale;
    scale = next;
    draw();
  }}, {{passive:false}});
  canvas.addEventListener("mousedown", function(event) {{
    dragging = true; startX = event.clientX - offsetX; startY = event.clientY - offsetY;
    canvas.style.cursor = "grabbing";
  }});
  window.addEventListener("mouseup", function() {{ dragging = false; canvas.style.cursor = "grab"; }});
  window.addEventListener("mousemove", function(event) {{
    if (!dragging) return;
    offsetX = event.clientX - startX; offsetY = event.clientY - startY; draw();
  }});
  canvas.addEventListener("dblclick", fit);
  window.addEventListener("resize", resize);
  resize();
}})();
</script>
"""
    components.html(html, height=690, scrolling=False)


st.title("OncoPrecision — Local Research Viewer")
st.warning(
    "RESEARCH ONLY — NOT FOR CLINICAL USE. This viewer presents technical intake/QC "
    "outputs, not a diagnosis, screening decision or treatment recommendation."
)

with st.sidebar:
    st.subheader("Local runtime")
    api_url = st.text_input("API URL", value=DEFAULT_API)
    refresh = st.button("Refresh runtime and cases", use_container_width=True)

try:
    health = api_json(api_url, "/api/v1/health")
    if health.get("status") != "READY":
        st.error("Local API is not ready.")
        st.stop()
    st.sidebar.success(f"API ready · OncoPrecision {health.get('version')}")
    if not health.get("identity_key_configured"):
        st.sidebar.error("Identity key not configured; intake is blocked.")
except requests.RequestException as exc:
    st.error("Cannot reach the local OncoPrecision API at the configured loopback address.")
    st.code(str(exc))
    st.stop()

try:
    catalog = api_json(api_url, "/api/v1/catalog")
except requests.RequestException as exc:
    st.error("Cannot read the local case catalog.")
    st.code(str(exc))
    st.stop()

col_a, col_b, col_c = st.columns(3)
col_a.metric("Prepared local cases", len(catalog.get("inbox_case_ids", [])))
col_b.metric("Dataset records", len(catalog.get("dataset_record_ids", [])))
col_c.metric("Network scope", health.get("network_scope", "UNKNOWN"))

st.divider()
st.subheader("1 · Start a governed case run")
case_ids = catalog.get("inbox_case_ids", [])
record_ids = catalog.get("dataset_record_ids", [])
if not case_ids or not record_ids:
    st.info(
        "Prepare a case folder under the local inbox and its DatasetRecord JSON under "
        "the local records folder. Use the synthetic demo generator for a software-only smoke run."
    )
else:
    with st.form("create-run-form"):
        case_id = st.selectbox("Local case folder", case_ids)
        record_id = st.selectbox("DatasetRecord", record_ids)
        submitted = st.form_submit_button("Run canonical intake → AIME → QC → dossier")
    if submitted:
        try:
            result = api_post(
                api_url,
                "/api/v1/runs",
                {"case_id": case_id, "dataset_record_id": record_id},
            )
            st.success(f"Run queued: {result['run_id']}")
            st.session_state["selected_run_id"] = result["run_id"]
        except requests.RequestException as exc:
            st.error("The case run could not be queued.")
            st.code(str(exc))

st.divider()
st.subheader("2 · Run history")
try:
    runs_payload = api_json(api_url, "/api/v1/runs")
    runs = runs_payload.get("runs", [])
except requests.RequestException:
    runs = []

if not runs:
    st.info("No local runs yet.")
    st.stop()

run_labels = {
    f"{item.get('created_at','')} · {item.get('dataset_id','')} · {item.get('status','')} · {item.get('run_id','')}":
    item.get("run_id")
    for item in runs
}
default_run = st.session_state.get("selected_run_id")
labels = list(run_labels)
default_index = next(
    (index for index, label in enumerate(labels) if run_labels[label] == default_run),
    0,
)
selected_label = st.selectbox("Select run", labels, index=default_index)
run_id = run_labels[selected_label]
state = api_json(api_url, f"/api/v1/runs/{run_id}")

status = state.get("status", "UNKNOWN")
status_color = {
    "COMPLETED": "normal",
    "COMPLETED_WITH_REVIEW": "off",
    "FAILED": "inverse",
}.get(status, "off")
st.caption(f"Run ID: {run_id} · Workflow state: {status}")
summary = state.get("summary", {})
m1, m2, m3, m4 = st.columns(4)
m1.metric("Input files", state.get("input_file_count", 0))
m2.metric("Processed images", summary.get("processed_images", 0))
m3.metric("Study dossiers", summary.get("study_dossier_count", 0))
m4.metric("Run integrity", state.get("verification", {}).get("status", "PENDING"))

st.json({
    "dataset": state.get("dataset_id"),
    "run_status": status,
    "admission_status": summary.get("admission_status", "PENDING"),
    "governance_status": summary.get("governance_status", "NOT_REPORTED"),
    "QC": summary.get("qc_status", "NOT_REPORTED"),
    "validation_status": summary.get("validation_status", "NOT_REPORTED"),
    "error_code": state.get("error_code"),
    "report_sha256": summary.get("report_sha256"),
})

if status == "FAILED":
    st.error("This run failed. No result should be interpreted as a negative finding.")
elif summary.get("admission_status") not in ("ACCEPTED", "VALIDATED", "PASS"):
    st.warning("Governance/admission is not fully accepted. The pipeline may have abstained before pixel processing.")

if status in ("COMPLETED", "COMPLETED_WITH_REVIEW"):
    left, right = st.columns(2)
    try:
        dossiers_payload = api_json(api_url, f"/api/v1/runs/{run_id}/dossiers")
        dossiers = dossiers_payload.get("dossiers", [])
        images_payload = api_json(api_url, f"/api/v1/runs/{run_id}/images")
        images = images_payload.get("images", [])
    except requests.RequestException as exc:
        st.error("Run artifacts are not available.")
        st.code(str(exc))
        st.stop()

    st.subheader("3 · Research dossier")
    if dossiers:
        dossier_options = {
            f"{item.get('dossier_id')} · {item.get('qc_status')} · {item.get('image_count')} image(s)":
            item.get("dossier_id")
            for item in dossiers
        }
        selected_dossier_label = st.selectbox("Study dossier", list(dossier_options))
        dossier_id = dossier_options[selected_dossier_label]
        dossier = api_json(api_url, f"/api/v1/runs/{run_id}/dossiers/{dossier_id}")
        dossier_qc = dossier.get("qc", {})
        st.write("Dossier QC state:", dossier_qc.get("status", "NOT_REPORTED"))
        st.json({
            "analysis_unit": dossier.get("analysis_unit"),
            "admission_status": dossier.get("admission_status"),
            "image_count": len(dossier.get("images", [])),
            "scanner_profile_refs": dossier.get("scanner_profile_refs", []),
            "software": dossier.get("software", {}),
            "limitations": dossier.get("limitations", []),
        })
        st.download_button(
            "Download study dossier JSON",
            data=json.dumps(dossier, indent=2, ensure_ascii=False),
            file_name=f"{dossier_id}.json",
            mime="application/json",
        )
        try:
            report_json = requests.get(
                f"{api_url.rstrip('/')}/api/v1/runs/{run_id}/report.json", timeout=30
            )
            report_json.raise_for_status()
            st.download_button(
                "Download full research output JSON",
                data=report_json.content,
                file_name=f"oncoprecision-{run_id}.json",
                mime="application/json",
            )
            report_html = requests.get(
                f"{api_url.rstrip('/')}/api/v1/runs/{run_id}/report.html", timeout=30
            )
            report_html.raise_for_status()
            st.download_button(
                "Download HTML research dossier",
                data=report_html.content,
                file_name=f"oncoprecision-{run_id}.html",
                mime="text/html",
            )
        except requests.RequestException as exc:
            st.warning(f"Report export unavailable: {exc}")
    else:
        st.info("No study dossiers were created for this run.")

    st.subheader("4 · Native-resolution image inspection")
    if images:
        image_map = {item["image_id"]: item for item in images}
        selected_image = st.selectbox("Pseudonymous image", list(image_map))
        reps = image_map[selected_image].get("representations", [])
        representation_names = [item["name"] for item in reps if item.get("name")]
        if representation_names:
            representation = st.selectbox("Pixel representation", representation_names)
            window_left, window_right = st.columns(2)
            lower = window_left.slider("Lower percentile", 0.0, 20.0, 0.5, 0.5)
            upper = window_right.slider("Upper percentile", 80.0, 100.0, 99.5, 0.5)
            if lower >= upper:
                st.error("Lower percentile must be below upper percentile.")
            else:
                try:
                    response = requests.get(
                        f"{api_url.rstrip('/')}/api/v1/runs/{run_id}/images/{selected_image}/preview.png",
                        params={
                            "representation": representation,
                            "lower_percentile": lower,
                            "upper_percentile": upper,
                        },
                        timeout=45,
                    )
                    response.raise_for_status()
                    render_image_viewer(
                        response.content,
                        f"{selected_image} · {representation} · percentile window {lower:g}–{upper:g}",
                    )
                except requests.RequestException as exc:
                    st.error("Image preview unavailable.")
                    st.code(str(exc))
        else:
            st.info("No supported pixel representations.")
    else:
        st.info("No decoded image representations were persisted.")

    st.subheader("5 · Independent run verification")
    if st.button("Re-verify persisted artifacts"):
        try:
            verification = api_json(api_url, f"/api/v1/runs/{run_id}/verify")
            st.json(verification)
        except requests.RequestException as exc:
            st.error(f"Verification failed: {exc}")

st.caption(
    "The UI consumes the canonical API and artifacts. It does not run separate image algorithms, "
    "train a model, approve dataset rights or enable clinical use."
)
