"""Freeze an externally reviewed D1-D4 density protocol into a local immutable copy.

The command records an approver and a freeze reference supplied by the operator; it
does not authenticate the underlying institutional approval document.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile


def _canonical(payload: dict) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def freeze_protocol(
    *,
    draft_path: Path,
    output_path: Path,
    approved_by: str,
    freeze_record_reference: str,
    repository_root: Path,
) -> dict:
    draft_candidate = draft_path.expanduser().absolute()
    if draft_candidate.is_symlink() or any(parent.is_symlink() for parent in draft_candidate.parents):
        raise ValueError("PROTOCOL_DRAFT_SYMLINK_REJECTED")
    draft = draft_candidate.resolve(strict=True)

    output = output_path.expanduser().absolute()
    if output.is_symlink() or any(parent.is_symlink() for parent in output.parents):
        raise ValueError("PROTOCOL_OUTPUT_SYMLINK_REJECTED")
    try:
        output.resolve(strict=False).relative_to(repository_root.resolve(strict=True))
    except ValueError:
        pass
    else:
        raise ValueError("FROZEN_PROTOCOL_COPY_MUST_REMAIN_OUTSIDE_REPOSITORY")
    if output.exists():
        raise ValueError("FROZEN_PROTOCOL_OUTPUT_ALREADY_EXISTS")
    if not approved_by.strip() or not freeze_record_reference.strip():
        raise ValueError("APPROVER_AND_FREEZE_RECORD_REFERENCE_REQUIRED")

    payload = json.loads(draft.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("task_id") != "bcqe-reader-density-agreement":
        raise ValueError("DENSITY_PROTOCOL_DRAFT_INVALID")
    if payload.get("status") != "DRAFT" or payload.get("synthetic_only") is not False:
        raise ValueError("ONLY_REAL_DRAFT_DENSITY_PROTOCOL_CAN_BE_FROZEN")

    calibration = payload.get("calibration")
    if (
        not isinstance(calibration, dict)
        or calibration.get("method") != "SCALAR_TEMPERATURE_SCALING"
        or calibration.get("fit_partition") != "VALIDATION_CALIBRATION_HOLDOUT"
        or calibration.get("model_selection_partition")
            != "PATIENT_DISJOINT_VALIDATION_MODEL_SELECTION_SUBSET"
        or calibration.get("sealed_test_access") != "PROHIBITED_DURING_FIT"
        or calibration.get("refit_on_test") is not False
    ):
        raise ValueError("DENSITY_PROTOCOL_CALIBRATION_CONTRACT_INVALID")

    payload.update({
        "status": "FROZEN",
        "approved_by": approved_by.strip(),
        "freeze_record_reference": freeze_record_reference.strip(),
        "freeze_timestamp_utc": datetime.now(timezone.utc).isoformat(),
    })
    payload["freeze_copy_sha256"] = hashlib.sha256(_canonical(payload)).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=str(output.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                payload,
                stream,
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return {
        "status": "FROZEN_COPY_CREATED",
        "protocol_id": payload["protocol_id"],
        "protocol_sha256": hashlib.sha256(_canonical(payload)).hexdigest(),
        "freeze_copy": str(output),
        "approved_by_recorded": True,
        "external_approval_authenticated": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Freeze a reviewed D1-D4 density protocol into a local immutable copy."
    )
    parser.add_argument("--draft", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approved-by", required=True)
    parser.add_argument("--freeze-record-reference", required=True)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args(argv)
    try:
        result = freeze_protocol(
            draft_path=args.draft,
            output_path=args.output,
            approved_by=args.approved_by,
            freeze_record_reference=args.freeze_record_reference,
            repository_root=args.repo_root.expanduser().resolve(strict=True),
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason_code": str(exc)[:120]}, indent=2))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
