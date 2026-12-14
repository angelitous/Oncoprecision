"""JSON Schema and semantic validation for Experiment Intelligence manifests."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable
import os
import sys

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource


def _default_schema_dir() -> Path:
    configured = os.environ.get("ONCOPRECISION_CONTRACTS_DIR")
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser().resolve())
    candidates.extend([
        Path.cwd() / "contracts" / "v1",
        Path(sys.prefix) / "share" / "oncoprecision" / "contracts" / "v1",
        Path(__file__).resolve().parents[3] / "contracts" / "v1",
    ])
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    return candidates[0]
FORBIDDEN_IDENTIFIER_KEYS = {
    "patientid",
    "patientidentifier",
    "mrn",
    "medicalrecordnumber",
    "accessionnumber",
    "patientname",
    "birthdate",
    "dateofbirth",
    "imageid",
    "studyinstanceuid",
    "seriesinstanceuid",
    "sopinstanceuid",
}


class ContractValidationError(ValueError):
    """Raised when a contract or cross-field invariant is invalid."""

    def __init__(self, issues: Iterable[str]):
        self.issues = tuple(str(item) for item in issues)
        super().__init__("; ".join(self.issues))


def _key_token(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _find_forbidden_identifier_keys(value: Any, path: str = "$") -> list[str]:
    issues: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and _key_token(key) in FORBIDDEN_IDENTIFIER_KEYS:
                issues.append(f"{path}.{key}: direct patient/image identifier fields are forbidden")
            issues.extend(_find_forbidden_identifier_keys(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            issues.extend(_find_forbidden_identifier_keys(child, f"{path}[{index}]"))
    return issues


@lru_cache(maxsize=8)
def _load_schema_catalog(schema_dir_string: str):
    schema_dir = Path(schema_dir_string).resolve()
    if not schema_dir.is_dir():
        raise FileNotFoundError(f"Schema directory does not exist: {schema_dir}")

    schemas: dict[str, dict[str, Any]] = {}
    registry = Registry()

    for schema_path in sorted(schema_dir.glob("*.schema.json")):
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        # A stable file URI gives relative local $refs an unambiguous base.
        schema["$id"] = schema_path.resolve().as_uri()
        Draft202012Validator.check_schema(schema)
        schemas[schema_path.name] = schema
        registry = registry.with_resource(
            schema["$id"],
            Resource.from_contents(schema),
        )

    if not schemas:
        raise FileNotFoundError(f"No *.schema.json contracts found in {schema_dir}")
    return schemas, registry


def validate_schema_instance(
    instance: Any,
    schema_name: str,
    schema_dir: str | Path | None = None,
) -> None:
    """Validate an instance against a repository JSON Schema contract."""
    resolved_dir = Path(schema_dir).resolve() if schema_dir else _default_schema_dir()
    schemas, registry = _load_schema_catalog(str(resolved_dir))
    try:
        schema = schemas[schema_name]
    except KeyError as exc:
        raise FileNotFoundError(f"Unknown schema contract: {schema_name}") from exc

    validator = Draft202012Validator(
        schema,
        registry=registry,
        format_checker=FormatChecker(),
    )
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda error: (
            tuple(str(part) for part in error.absolute_path),
            error.message,
        ),
    )
    if errors:
        issues = []
        for error in errors:
            location = "$"
            for part in error.absolute_path:
                location += f"[{part}]" if isinstance(part, int) else f".{part}"
            issues.append(f"{location}: {error.message}")
        raise ContractValidationError(issues)


def _check_unique(values: list[str], label: str, issues: list[str]) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            issues.append(f"duplicate {label}: {value}")
        seen.add(value)


def _collect_artifact_refs(value: Any, found: dict[str, str], issues: list[str]) -> None:
    if isinstance(value, dict):
        artifact_id = value.get("artifact_id")
        digest = value.get("digest")
        if isinstance(artifact_id, str) and isinstance(digest, dict):
            digest_value = digest.get("value")
            if isinstance(digest_value, str):
                previous = found.setdefault(artifact_id, digest_value)
                if previous != digest_value:
                    issues.append(f"artifact_id {artifact_id} is associated with multiple content digests")
        for child in value.values():
            _collect_artifact_refs(child, found, issues)
    elif isinstance(value, list):
        for child in value:
            _collect_artifact_refs(child, found, issues)


def _check_acyclic(pathways: list[dict[str, Any]], issues: list[str]) -> None:
    graph = {item["pathway_id"]: item.get("depends_on", []) for item in pathways}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str, trail: tuple[str, ...]) -> None:
        if node in visiting:
            issues.append("pathway dependency cycle: " + " -> ".join((*trail, node)))
            return
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph.get(node, []):
            if dependency in graph:
                visit(dependency, (*trail, node))
        visiting.remove(node)
        visited.add(node)

    for pathway_id in graph:
        visit(pathway_id, ())


def _validate_experiment_semantics(manifest: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    issues.extend(_find_forbidden_identifier_keys(manifest))

    datasets = manifest.get("datasets", [])
    dataset_versions: dict[tuple[str, str], dict[str, Any]] = {}
    for dataset in datasets:
        key = (dataset.get("dataset_id"), dataset.get("dataset_version"))
        if key in dataset_versions:
            issues.append(f"duplicate dataset snapshot: {key[0]}@{key[1]}")
        dataset_versions[key] = dataset

    pathways = manifest.get("pathways", [])
    pathway_map: dict[str, dict[str, Any]] = {}
    for pathway in pathways:
        pathway_id = pathway.get("pathway_id")
        if pathway_id in pathway_map:
            issues.append(f"duplicate pathway_id: {pathway_id}")
        pathway_map[pathway_id] = pathway

    model_ids = [item.get("model_id") for item in manifest.get("model_inputs", [])]
    _check_unique(model_ids, "model_id", issues)
    known_models = set(model_ids)

    for pathway in pathways:
        pathway_id = pathway.get("pathway_id", "<unknown>")
        dependencies = pathway.get("depends_on", [])
        _check_unique(dependencies, f"dependency in {pathway_id}", issues)

        for dependency in dependencies:
            if dependency == pathway_id:
                issues.append(f"pathway {pathway_id} cannot depend on itself")
                continue
            source = pathway_map.get(dependency)
            if source is None:
                issues.append(f"pathway {pathway_id} depends on undeclared pathway {dependency}")
            elif not source.get("enabled", False):
                issues.append(f"pathway {pathway_id} depends on disabled pathway {dependency}")

        for binding in pathway.get("inputs", []):
            if binding.get("kind") == "dataset":
                key = (binding.get("dataset_id"), binding.get("dataset_version"))
                if key not in dataset_versions:
                    issues.append(
                        f"pathway {pathway_id} references undeclared dataset snapshot "
                        f"{key[0]}@{key[1]}"
                    )
            elif binding.get("kind") == "pathway_output":
                source_id = binding.get("source_pathway_id")
                source = pathway_map.get(source_id)
                if source is None:
                    issues.append(
                        f"pathway {pathway_id} references output from undeclared pathway {source_id}"
                    )
                else:
                    if source_id not in dependencies:
                        issues.append(
                            f"pathway {pathway_id} must declare dependency on {source_id} "
                            "for pathway_output inputs"
                        )
                    if binding.get("source_output") not in source.get("outputs", []):
                        issues.append(
                            f"pathway {pathway_id} references undeclared output "
                            f"{source_id}.{binding.get('source_output')}"
                        )

        for model_id in pathway.get("model_input_ids", []):
            if model_id not in known_models:
                issues.append(f"pathway {pathway_id} references undeclared model input {model_id}")

    _check_acyclic(pathways, issues)

    parent_id = manifest.get("parent_experiment_id")
    if parent_id and parent_id == manifest.get("experiment_id"):
        issues.append("parent_experiment_id cannot equal experiment_id")

    artifact_digests: dict[str, str] = {}
    _collect_artifact_refs(manifest, artifact_digests, issues)
    return issues


def validate_experiment_manifest(
    manifest: dict[str, Any],
    schema_dir: str | Path | None = None,
) -> None:
    """Validate JSON Schema plus dataset/model/pathway/provenance invariants."""
    validate_schema_instance(manifest, "experiment-manifest.schema.json", schema_dir)
    issues = _validate_experiment_semantics(manifest)
    if issues:
        raise ContractValidationError(issues)


def resolve_pathway_selection(
    manifest: dict[str, Any],
    selected_pathway_ids: Iterable[str],
    schema_dir: str | Path | None = None,
) -> tuple[str, ...]:
    """Return a deterministic topological closure for a selected pathway set.

    Required upstream dependencies are included automatically. Independent nodes
    remain independent and can be scheduled concurrently by the future coordinator.
    """
    validate_experiment_manifest(manifest, schema_dir)
    selected = tuple(selected_pathway_ids)
    if not selected:
        raise ContractValidationError(["at least one pathway must be selected"])
    _check_unique(list(selected), "selected pathway_id", issues := [])

    pathway_map = {item["pathway_id"]: item for item in manifest["pathways"]}
    for pathway_id in selected:
        if pathway_id not in pathway_map:
            issues.append(f"unknown selected pathway: {pathway_id}")
        elif not pathway_map[pathway_id].get("enabled", False):
            issues.append(f"selected pathway is disabled: {pathway_id}")
    if issues:
        raise ContractValidationError(issues)

    required: set[str] = set()

    def include(pathway_id: str) -> None:
        if pathway_id in required:
            return
        required.add(pathway_id)
        for dependency in pathway_map[pathway_id].get("depends_on", []):
            include(dependency)

    for pathway_id in selected:
        include(pathway_id)

    ordered: list[str] = []
    visited: set[str] = set()

    def append_topological(pathway_id: str) -> None:
        if pathway_id in visited:
            return
        for dependency in pathway_map[pathway_id].get("depends_on", []):
            if dependency in required:
                append_topological(dependency)
        visited.add(pathway_id)
        ordered.append(pathway_id)

    declaration_order = [item["pathway_id"] for item in manifest["pathways"]]
    for pathway_id in declaration_order:
        if pathway_id in required:
            append_topological(pathway_id)
    return tuple(ordered)
