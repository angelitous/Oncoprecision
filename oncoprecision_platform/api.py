"""Authenticated loopback API for the local OncoPrecision research platform."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from bcqe.experiment_adapter import (
    build_experiment_event,
    register_with_module05,
    write_outbox_event,
)
from oncoprecision_platform.store import PlatformStore
from oncoprecision_platform.identity import IdentityPseudonymizer


class LocalModule05RegistryClient:
    """Module 05 adapter bound to the local restricted SQLite registry."""

    privacy_scope = "LOCAL_RESTRICTED"

    def __init__(self, store: PlatformStore) -> None:
        self.store = store

    def register_experiment(self, event: dict[str, Any]) -> dict[str, Any]:
        return self.store.register_experiment_event(event)


def _default_data_root() -> Path:
    override = os.environ.get("OP_DATA_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "OncoPrecision" / "platform-data"


def create_app(*, data_root: str | Path | None = None,
               api_token: str | None = None,
               code_commit: str | None = None,
               environment_id: str | None = None,
               subject_hmac_key: str | bytes | None = None) -> FastAPI:
    """Create the authenticated local platform API.

    All routes except /healthz require a bearer token of at least 32 bytes.
    The CLI binds to 127.0.0.1 only. Remote access and cloud forwarding are
    deliberately outside this service.
    """
    token = api_token if api_token is not None else os.environ.get("OP_API_TOKEN", "")
    if len(token.encode("utf-8")) < 32:
        raise ValueError("OP_API_TOKEN must contain at least 32 bytes.")
    store = PlatformStore(
        data_root or _default_data_root(),
        code_commit=code_commit or os.environ.get("ONCOPRECISION_CODE_COMMIT", "UNPINNED_LOCAL"),
        environment_id=environment_id or os.environ.get("ONCOPRECISION_ENVIRONMENT_ID", "LOCAL_UNPINNED"),
    )
    app = FastAPI(
        title="OncoPrecision Local Research Platform",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.store = store
    app.state.api_token = token
    hmac_key = subject_hmac_key if subject_hmac_key is not None else os.environ.get("OP_SUBJECT_HMAC_KEY")
    app.state.identity = IdentityPseudonymizer(hmac_key) if hmac_key else None

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        expected = "Bearer " + app.state.api_token
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="AUTHENTICATION_REQUIRED")

    def translate_error(exc: Exception) -> HTTPException:
        if isinstance(exc, HTTPException):
            return exc
        message = str(exc)
        if isinstance(exc, (KeyError, FileNotFoundError)) or message.endswith("_NOT_FOUND"):
            return HTTPException(status_code=404, detail=message.strip("'"))
        if any(marker in message for marker in (
            "IMMUTABLE_CONFLICT", "ALREADY_BOUND", "IDEMPOTENCY_KEY_REUSE",
            "CANDIDATE_VERIFICATION_CONFLICT", "CANDIDATE_VERIFICATION_TRANSITION_INVALID",
        )):
            return HTTPException(status_code=409, detail=message)
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=403, detail=message)
        if isinstance(exc, (ValueError, TypeError)):
            return HTTPException(status_code=422, detail=message)
        return HTTPException(status_code=500, detail="INTERNAL_PLATFORM_ERROR")

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "oncoprecision-local-platform", "mode": "LOCAL_RESTRICTED"}

    @app.post("/v1/datasets/derive-patient-groups", dependencies=[Depends(require_auth)])
    def derive_patient_groups(body: dict[str, Any]) -> dict[str, Any]:
        if app.state.identity is None:
            raise HTTPException(status_code=503, detail="OP_SUBJECT_HMAC_KEY_NOT_CONFIGURED")
        try:
            if set(body) != {"dataset_id", "dataset_version", "source_subjects"}:
                raise ValueError("Expected dataset_id, dataset_version and source_subjects.")
            return app.state.identity.patient_group_manifest(
                body["dataset_id"], body["dataset_version"], body["source_subjects"]
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/datasets", dependencies=[Depends(require_auth)])
    def register_dataset(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return store.register_dataset(
                body.get("dataset_manifest"),
                body.get("patient_group_manifest"),
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.get("/v1/datasets/{dataset_id}/{dataset_version}", dependencies=[Depends(require_auth)])
    def get_dataset(dataset_id: str, dataset_version: str) -> dict[str, Any]:
        try:
            row = store.get_dataset(dataset_id, dataset_version)
            return {
                "dataset_id": row["dataset_id"],
                "dataset_version": row["dataset_version"],
                "access_basis_id": row["access_basis_id"],
                "manifest_sha256": row["manifest_sha256"],
                "patient_group_manifest_sha256": row["patient_group_manifest_sha256"],
                "created_utc": row["created_utc"],
            }
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/images", dependencies=[Depends(require_auth)])
    async def ingest_image(
        dicom_file: UploadFile = File(...),
        metadata_json: str = Form(...),
    ) -> dict[str, Any]:
        try:
            metadata = json.loads(metadata_json)
            if not isinstance(metadata, dict):
                raise ValueError("metadata_json must encode a JSON object.")
            raw = await dicom_file.read()
            if len(raw) > 512 * 1024 * 1024:
                raise ValueError("DICOM payload exceeds the 512 MiB safety limit.")
            raw_identity_keys = {"dataset_id", "dataset_version", "source_subject_id", "source_study_id"}
            if set(metadata) == raw_identity_keys:
                if app.state.identity is None:
                    raise HTTPException(status_code=503, detail="OP_SUBJECT_HMAC_KEY_NOT_CONFIGURED")
                metadata = {
                    "dataset_id": metadata["dataset_id"],
                    "dataset_version": metadata["dataset_version"],
                    "subject_key": app.state.identity.subject_key(metadata["dataset_id"], metadata["source_subject_id"]),
                    "study_key": app.state.identity.study_key(metadata["dataset_id"], metadata["source_study_id"]),
                }
            return store.ingest_dicom(raw, metadata)
        except Exception as exc:
            raise translate_error(exc) from exc
        finally:
            await dicom_file.close()

    @app.get("/v1/images/{image_sha256}", dependencies=[Depends(require_auth)])
    def get_image(image_sha256: str) -> dict[str, Any]:
        try:
            return store.get_image(image_sha256)
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/images/{image_sha256}/roi", dependencies=[Depends(require_auth)])
    async def attach_roi(
        image_sha256: str,
        mask_file: UploadFile = File(...),
        status: str = Form(...),
        provenance: str = Form(...),
        pectoral_exclusion_status: str = Form(default="NOT_ASSESSED"),
        annotator_key: str | None = Form(default=None),
    ) -> dict[str, Any]:
        try:
            raw = await mask_file.read()
            mask = np.load(BytesIO(raw), allow_pickle=False)
            return store.attach_breast_roi(
                image_sha256, mask, status=status, provenance=provenance,
                pectoral_exclusion_status=pectoral_exclusion_status,
                annotator_key=annotator_key,
            )
        except Exception as exc:
            raise translate_error(exc) from exc
        finally:
            await mask_file.close()

    @app.post("/v1/images/{image_sha256}/candidates", dependencies=[Depends(require_auth)])
    def register_candidate(image_sha256: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            if set(body) - {
                "geometry_type", "bbox_xyxy", "verification_status",
                "verification_source_id", "annotator_key",
            }:
                raise ValueError("Unknown candidate fields.")
            return store.register_candidate(
                image_sha256,
                geometry_type=body.get("geometry_type", ""),
                bbox_xyxy=body.get("bbox_xyxy"),
                verification_status=body.get("verification_status", "UNVERIFIED"),
                verification_source_id=body.get("verification_source_id"),
                annotator_key=body.get("annotator_key"),
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/images/{image_sha256}/candidates/mask", dependencies=[Depends(require_auth)])
    async def register_mask_candidate(
        image_sha256: str,
        mask_file: UploadFile = File(...),
        verification_status: str = Form(default="UNVERIFIED"),
        verification_source_id: str | None = Form(default=None),
        annotator_key: str | None = Form(default=None),
    ) -> dict[str, Any]:
        try:
            raw = await mask_file.read()
            if len(raw) > 256 * 1024 * 1024:
                raise ValueError("Candidate mask upload exceeds the 256 MiB safety limit.")
            mask = np.load(BytesIO(raw), allow_pickle=False)
            return store.register_candidate(
                image_sha256,
                geometry_type="MASK_2D",
                mask=mask,
                verification_status=verification_status,
                verification_source_id=verification_source_id,
                annotator_key=annotator_key,
            )
        except Exception as exc:
            raise translate_error(exc) from exc
        finally:
            await mask_file.close()

    @app.post(
        "/v1/candidates/{candidate_key}/verification-events",
        dependencies=[Depends(require_auth)],
    )
    def record_candidate_verification(candidate_key: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            required = {
                "expected_current_status", "verification_status",
                "verification_source_id", "annotator_key",
            }
            if set(body) != required:
                raise ValueError(f"Expected exactly {sorted(required)}.")
            return store.record_candidate_verification(
                candidate_key,
                expected_current_status=body["expected_current_status"],
                verification_status=body["verification_status"],
                verification_source_id=body["verification_source_id"],
                annotator_key=body["annotator_key"],
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.get(
        "/v1/candidates/{candidate_key}/verification-events",
        dependencies=[Depends(require_auth)],
    )
    def get_candidate_verification_events(candidate_key: str) -> dict[str, Any]:
        try:
            return store.get_candidate_verification_events(candidate_key)
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/tc04/fcm/{image_sha256}", dependencies=[Depends(require_auth)])
    def execute_fcm(image_sha256: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            allowed = {"allow_qc_warning", "config", "seeds", "perturbation_std"}
            if set(body) - allowed:
                raise ValueError("Unknown FCM execution fields.")
            allow_warning = body.get("allow_qc_warning", False)
            if not isinstance(allow_warning, bool):
                raise ValueError("allow_qc_warning must be a JSON boolean.")
            config_values = body.get("config") or {}
            if not isinstance(config_values, dict):
                raise ValueError("config must be a JSON object.")
            seed_values = body.get("seeds", [42, 43, 44])
            if not isinstance(seed_values, list) or any(isinstance(value, bool) or not isinstance(value, int) for value in seed_values):
                raise ValueError("seeds must be a JSON array of integers.")
            seeds = tuple(seed_values)
            if len(seeds) < 2 or len(set(seeds)) != len(seeds):
                raise ValueError("FCM requires at least two unique seeds.")
            perturbation_std = body.get("perturbation_std", 0.005)
            if isinstance(perturbation_std, bool) or not isinstance(perturbation_std, (int, float)):
                raise ValueError("perturbation_std must be a finite JSON number.")
            return store.execute_fcm(
                image_sha256,
                allow_qc_warning=allow_warning,
                config_values=config_values,
                seeds=seeds,
                perturbation_std=float(perturbation_std),
            )
        except Exception as exc:
            raise translate_error(exc) from exc


    @app.post("/v1/tc04/nvce/{image_sha256}", dependencies=[Depends(require_auth)])
    def execute_nvce(image_sha256: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            allowed = {"allow_qc_warning", "noise_levels", "random_state"}
            if set(body) - allowed:
                raise ValueError("Unknown NVCE execution fields.")
            allow_warning = body.get("allow_qc_warning", False)
            if not isinstance(allow_warning, bool):
                raise ValueError("allow_qc_warning must be a JSON boolean.")
            noise_values = body.get("noise_levels", [0.001, 0.003, 0.005])
            if not isinstance(noise_values, list) or not 1 <= len(noise_values) <= 10:
                raise ValueError("noise_levels must be a JSON array with 1 to 10 values.")
            if any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in noise_values
            ):
                raise ValueError("noise_levels must contain JSON numbers.")
            random_state = body.get("random_state", 42)
            if isinstance(random_state, bool) or not isinstance(random_state, int):
                raise ValueError("random_state must be a JSON integer.")
            return store.execute_nvce(
                image_sha256,
                allow_qc_warning=allow_warning,
                noise_levels=tuple(float(value) for value in noise_values),
                random_state=random_state,
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/tc04/mlle/{image_sha256}", dependencies=[Depends(require_auth)])
    def execute_mlle(image_sha256: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            allowed = {"allow_qc_warning", "require_physical_geometry"}
            if set(body) - allowed:
                raise ValueError("Unknown MLLE execution fields.")
            allow_warning = body.get("allow_qc_warning", False)
            require_physical = body.get("require_physical_geometry", False)
            if not isinstance(allow_warning, bool) or not isinstance(require_physical, bool):
                raise ValueError("QC and physical geometry flags must be JSON booleans.")
            return store.execute_mlle(
                image_sha256,
                allow_qc_warning=allow_warning,
                require_physical_geometry=require_physical,
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.get("/v1/runs/{run_id}/artifacts/{artifact_name}", dependencies=[Depends(require_auth)])
    def get_run_artifact(run_id: str, artifact_name: str) -> FileResponse:
        try:
            path = store.run_artifact_path(run_id, artifact_name)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            return FileResponse(
                path,
                filename=artifact_name,
                media_type="application/octet-stream",
                headers={"X-Content-SHA256": digest, "Cache-Control": "no-store"},
            )
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.post("/v1/experiments/register-run/{run_id}", dependencies=[Depends(require_auth)])
    def register_run(run_id: str) -> dict[str, Any]:
        try:
            paths = store.result_paths_for_run(run_id)
            results = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
            first = results[0]
            run_context = {
                "dataset_id": first["dataset"]["dataset_id"],
                "dataset_version": first["dataset"]["dataset_version"],
                "code_commit": first["provenance"]["code_commit"],
                "environment_id": first["provenance"]["environment_id"],
                "split_manifest_sha256": first["provenance"]["split_manifest_sha256"],
            }
            event = build_experiment_event(paths, run_context)
            outbox_path = write_outbox_event(event, store.run_root / run_id)
            receipt = register_with_module05(event, LocalModule05RegistryClient(store))
            return {
                "receipt": receipt,
                "event_sha256": hashlib.sha256(outbox_path.read_bytes()).hexdigest(),
            }
        except Exception as exc:
            raise translate_error(exc) from exc

    @app.get("/v1/experiments/{idempotency_key}", dependencies=[Depends(require_auth)])
    def get_experiment(idempotency_key: str) -> dict[str, Any]:
        try:
            return store.get_experiment_event(idempotency_key)
        except Exception as exc:
            raise translate_error(exc) from exc

    return app
