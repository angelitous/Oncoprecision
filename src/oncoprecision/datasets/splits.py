"""Deterministic patient-grouped class-stratified splits for mammography research."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
from typing import Any

from oncoprecision.validation.splits import validate_patient_splits


class DatasetSplitError(ValueError):
    """Raised when the dataset cannot produce a leak-free, class-covered split."""


_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _require_external_path(path: Path) -> None:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(_PROJECT_ROOT)
    except ValueError:
        return
    raise DatasetSplitError("RESEARCH_DATA_AND_SPLIT_MANIFESTS_MUST_REMAIN_OUTSIDE_GIT")


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DatasetSplitError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetSplitError("DATASET_MANIFEST_INVALID") from exc
    if not isinstance(value, dict):
        raise DatasetSplitError("DATASET_MANIFEST_ROOT_INVALID")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    _require_external_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise DatasetSplitError("OUTPUT_PATH_SYMLINK_REJECTED")
    temp = path.with_name(path.name + ".part")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
    temp.replace(path)


def _load_dataset(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest = _read_json(path)
    declared_hash = manifest.pop("manifest_sha256", None)
    calculated_hash = _canonical_sha256(manifest)
    if not isinstance(declared_hash, str) or declared_hash != calculated_hash:
        raise DatasetSplitError("DATASET_MANIFEST_HASH_MISMATCH")
    manifest["manifest_sha256"] = declared_hash
    if manifest.get("admission_status") != "ACCEPTED":
        raise DatasetSplitError("DATASET_ADMISSION_NOT_ACCEPTED")
    if manifest.get("full_cohort_archive_coverage") is not True:
        raise DatasetSplitError("FULL_COHORT_REQUIRED_FOR_RESEARCH_SPLIT")
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise DatasetSplitError("DATASET_ENTRIES_MISSING")
    remote_mode = (
        manifest.get("source_mode") == "ZENODO_ZIP_MEMBER_RANGE"
        or manifest.get("locator_storage") == "AES-256-GCM_ENCRYPTED_MEMBER_PATH_AND_SOURCE_PATIENT_TOKEN"
    )
    seen_hashes: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise DatasetSplitError("DATASET_ENTRY_INVALID")
        digest = item.get("asset_id") if remote_mode else item.get("image_sha256")
        patient = item.get("patient_internal_id")
        label = item.get("density_index")
        if remote_mode:
            if (
                not isinstance(digest, str) or len(digest) != 66
                or not digest.startswith("a_")
                or any(char not in "0123456789abcdef" for char in digest[2:])
                or digest in seen_hashes
            ):
                raise DatasetSplitError("REMOTE_ASSET_ID_INVALID_OR_DUPLICATE")
        elif (
            not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
            or digest in seen_hashes
        ):
            raise DatasetSplitError("IMAGE_HASH_INVALID_OR_DUPLICATE")
        if not isinstance(patient, str) or not patient.startswith("p_") or len(patient) != 34:
            raise DatasetSplitError("PATIENT_PSEUDONYM_INVALID")
        if not isinstance(label, int) or isinstance(label, bool) or label not in range(4):
            raise DatasetSplitError("DENSITY_LABEL_INVALID")
        seen_hashes.add(digest)
    return manifest, entries


def _objective(
    assigned: dict[str, list[int]],
    assigned_sizes: dict[str, int],
    target_classes: dict[str, list[float]],
    target_sizes: dict[str, float],
    split_names: tuple[str, ...],
) -> float:
    score = 0.0
    for name in split_names:
        for index, target in enumerate(target_classes[name]):
            scale = max(target, 1.0)
            score += ((assigned[name][index] - target) / scale) ** 2
        size_scale = max(target_sizes[name], 1.0)
        score += 0.35 * ((assigned_sizes[name] - target_sizes[name]) / size_scale) ** 2
    return score


def _assign_patients(
    patients: dict[str, tuple[int, int, int, int]],
    ratios: dict[str, float],
    seed: int,
    attempts: int = 256,
) -> dict[str, list[str]]:
    names = tuple(ratios)
    total = [sum(vector[i] for vector in patients.values()) for i in range(4)]
    size_targets = {name: len(patients) * ratios[name] for name in names}
    class_targets = {
        name: [total[index] * ratios[name] for index in range(4)]
        for name in names
    }
    rarity = {
        patient: sum(
            (1.0 / max(total[index], 1)) for index, present in enumerate(vector) if present
        )
        for patient, vector in patients.items()
    }
    best: dict[str, list[str]] | None = None
    best_score = float("inf")

    for attempt in range(attempts):
        rng = random.Random(seed + attempt)
        shuffled = list(patients)
        rng.shuffle(shuffled)
        shuffled.sort(key=lambda item: rarity[item], reverse=True)

        assigned = {name: [0, 0, 0, 0] for name in names}
        sizes = {name: 0 for name in names}
        result = {name: [] for name in names}
        for patient in shuffled:
            vector = patients[patient]
            candidates: list[tuple[float, str]] = []
            for name in names:
                assigned[name] = [
                    assigned[name][i] + vector[i] for i in range(4)
                ]
                sizes[name] += 1
                candidates.append((
                    _objective(assigned, sizes, class_targets, size_targets, names),
                    name,
                ))
                sizes[name] -= 1
                assigned[name] = [
                    assigned[name][i] - vector[i] for i in range(4)
                ]
            _, chosen = min(candidates, key=lambda item: item[0])
            result[chosen].append(patient)
            assigned[chosen] = [
                assigned[chosen][i] + vector[i] for i in range(4)
            ]
            sizes[chosen] += 1

        class_coverage = all(
            assigned[name][index] > 0
            for name in names for index in range(4)
        )
        if not class_coverage:
            continue
        score = _objective(assigned, sizes, class_targets, size_targets, names)
        if score < best_score:
            best_score = score
            best = {name: sorted(items) for name, items in result.items()}

    if best is None:
        raise DatasetSplitError(
            "GROUP_STRATIFICATION_INFEASIBLE: each class must occur in enough distinct patients "
            "to cover train, validation and test."
        )
    return best


def create_patient_group_splits(
    *,
    dataset_manifest_path: str | Path,
    output_path: str | Path,
    seed: int = 20261213,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    test_fraction: float = 0.15,
) -> dict[str, Any]:
    """Create a deterministic patient-level split and prove there is no leakage."""
    manifest_path = Path(dataset_manifest_path).expanduser().resolve(strict=True)
    output = Path(output_path).expanduser().absolute()
    _require_external_path(manifest_path)
    _require_external_path(output)
    ratios = {
        "train": float(train_fraction),
        "validation": float(validation_fraction),
        "test": float(test_fraction),
    }
    if any(value <= 0 or value >= 1 for value in ratios.values()):
        raise DatasetSplitError("SPLIT_FRACTIONS_MUST_BE_BETWEEN_ZERO_AND_ONE")
    if abs(sum(ratios.values()) - 1.0) > 1e-9:
        raise DatasetSplitError("SPLIT_FRACTIONS_MUST_SUM_TO_ONE")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise DatasetSplitError("SPLIT_SEED_INVALID")

    dataset_manifest, entries = _load_dataset(manifest_path)
    patient_vectors: dict[str, list[int]] = {}
    patient_image_counts: dict[str, int] = {}
    for item in entries:
        patient = item["patient_internal_id"]
        vector = patient_vectors.setdefault(patient, [0, 0, 0, 0])
        vector[item["density_index"]] = 1
        patient_image_counts[patient] = patient_image_counts.get(patient, 0) + 1

    patients = {key: tuple(value) for key, value in patient_vectors.items()}
    per_class_patient_counts = [
        sum(vector[index] for vector in patients.values()) for index in range(4)
    ]
    if len(patients) < 20 or any(value < 3 for value in per_class_patient_counts):
        raise DatasetSplitError("INSUFFICIENT_PATIENTS_FOR_THREE_WAY_CLASS_COVERAGE")

    assigned = _assign_patients(patients, ratios, seed)
    validated = validate_patient_splits(assigned)
    image_counts = {
        name: sum(patient_image_counts[patient] for patient in assigned[name])
        for name in assigned
    }
    class_patient_counts = {
        name: {
            f"D{index + 1}": sum(patients[p][index] for p in assigned[name])
            for index in range(4)
        }
        for name in assigned
    }
    class_image_counts = {
        name: {
            f"D{index + 1}": sum(
                1 for item in entries
                if item["patient_internal_id"] in set(assigned[name])
                and item["density_index"] == index
            )
            for index in range(4)
        }
        for name in assigned
    }

    payload = {
        "schema_version": "1.0",
        "dataset_id": dataset_manifest["dataset_id"],
        "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
        "split_unit": "PATIENT",
        "strategy": "DETERMINISTIC_GREEDY_STRATIFIED_GROUP_V1",
        "seed": seed,
        "ratios": ratios,
        "patient_count": len(patients),
        "image_count": len(entries),
        "patient_counts_by_split": validated,
        "image_counts_by_split": image_counts,
        "class_patient_counts_by_split": class_patient_counts,
        "class_image_counts_by_split": class_image_counts,
        "splits": assigned,
        "sealed_test_policy": "TEST_PATIENTS_ARE_NOT_USED_FOR_CHECKPOINT_SELECTION",
        "limitations": [
            "All images from one pseudonymized patient are assigned to one partition.",
            "Splits are based on patient-level class presence, not independent image rows.",
            "This is a single-dataset internal split, not external validation.",
            "The sealed test partition must be accessed once after model/configuration freeze.",
        ],
    }
    payload["split_manifest_sha256"] = _canonical_sha256(payload)
    _write_json(output, payload)
    return payload
