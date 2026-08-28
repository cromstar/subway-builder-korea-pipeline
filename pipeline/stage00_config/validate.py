"""Dependency-free validator for the Stage 0 city configuration contract."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

CODE_RE = re.compile(r"^[A-Z0-9]{2,8}$")
SECRET_RE = re.compile(r"(?:secret|token|password|credential|api[_-]?key)", re.I)
PATH_RE = re.compile(r"(?:path|template|reference)$", re.I)


def _error(errors: list[dict], field: str, message: str) -> None:
    errors.append({"field": field, "message": message})


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _walk(value: object, errors: list[dict], prefix: str = "") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            field = f"{prefix}.{key}" if prefix else key
            if SECRET_RE.search(key):
                _error(errors, field, "secret-like fields are forbidden")
            if PATH_RE.search(key) and isinstance(child, str):
                if child.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", child):
                    _error(errors, field, "machine-local absolute paths are forbidden")
                if ".." in child.split("/"):
                    _error(errors, field, "path traversal is forbidden")
            _walk(child, errors, field)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk(child, errors, f"{prefix}[{index}]")


def _allowed(data: dict, allowed: set[str], errors: list[dict], field: str) -> None:
    for key in data:
        if key not in allowed:
            _error(errors, f"{field}.{key}" if field else key, "unsupported field")


def validate_city_config(data: object, sources: object | None = None, manifest: object | None = None) -> dict:
    errors: list[dict] = []
    if not isinstance(data, dict):
        return {"status": "FAIL", "errors": [{"field": "$", "message": "must be object"}]}
    _allowed(data, {"schema_version", "lifecycle", "identity", "spatial", "map", "demand", "sources"}, errors, "")
    if data.get("schema_version") != "stage00-city-config/v1":
        _error(errors, "schema_version", "must be stage00-city-config/v1")

    lifecycle = data.get("lifecycle", {"status": "PUBLISHED"})
    if not isinstance(lifecycle, dict) or set(lifecycle) != {"status"} or lifecycle.get("status") not in {"PUBLISHED", "PRE_PUBLICATION"}:
        _error(errors, "lifecycle", "must declare PUBLISHED or PRE_PUBLICATION")
        lifecycle = {"status": "PUBLISHED"}
    pre_publication = lifecycle["status"] == "PRE_PUBLICATION"

    identity = data.get("identity")
    if not isinstance(identity, dict):
        _error(errors, "identity", "must be object")
        identity = {}
    else:
        _allowed(identity, {"code", "name", "country", "creator", "canonical_version"}, errors, "identity")
    code = identity.get("code")
    if not isinstance(code, str) or not CODE_RE.fullmatch(code):
        _error(errors, "identity.code", "must be 2–8 uppercase letters or digits")
    for field in ("name", "country", "canonical_version"):
        if not isinstance(identity.get(field), str) or not identity[field]:
            _error(errors, f"identity.{field}", "required non-empty string")
    if identity.get("creator") is not None and not isinstance(identity["creator"], str):
        _error(errors, "identity.creator", "must be string when present")

    spatial = data.get("spatial")
    if not isinstance(spatial, dict):
        _error(errors, "spatial", "must be object")
        spatial = {}
    else:
        _allowed(spatial, {"bbox", "thumbnail_bbox", "initial_view"}, errors, "spatial")
    for field in ("bbox", "thumbnail_bbox"):
        bbox = spatial.get(field)
        if not isinstance(bbox, list) or len(bbox) != 4 or not all(_number(v) for v in bbox):
            _error(errors, f"spatial.{field}", "must contain four numeric values")
        else:
            west, south, east, north = bbox
            if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                _error(errors, f"spatial.{field}", "must be [west, south, east, north] within WGS84 ranges")
    view = spatial.get("initial_view")
    if not isinstance(view, dict):
        _error(errors, "spatial.initial_view", "must be object")
        view = {}
    else:
        _allowed(view, {"longitude", "latitude", "zoom", "bearing", "pitch"}, errors, "spatial.initial_view")
    for field in ("longitude", "latitude", "zoom"):
        if not _number(view.get(field)):
            _error(errors, f"spatial.initial_view.{field}", "must be numeric")
    if _number(view.get("longitude")) and not -180 <= view["longitude"] <= 180:
        _error(errors, "spatial.initial_view.longitude", "must be within longitude range")
    if _number(view.get("latitude")) and not -90 <= view["latitude"] <= 90:
        _error(errors, "spatial.initial_view.latitude", "must be within latitude range")
    if _number(view.get("zoom")) and not 0 <= view["zoom"] <= 24:
        _error(errors, "spatial.initial_view.zoom", "must be within 0..24")

    map_config = data.get("map")
    if not isinstance(map_config, dict):
        _error(errors, "map", "must be object")
        map_config = {}
    else:
        _allowed(map_config, {"has_foundation_tiles", "has_ocean_depth"}, errors, "map")
    for field in ("has_foundation_tiles", "has_ocean_depth"):
        if not isinstance(map_config.get(field), bool):
            _error(errors, f"map.{field}", "must be boolean")

    demand = data.get("demand")
    if not isinstance(demand, dict):
        _error(errors, "demand", "must be object")
        demand = {}
    else:
        _allowed(demand, {"status", "population_target", "base_point_budget", "population_group_max_observed_final", "final_payload_point_count"}, errors, "demand")
    if pre_publication:
        _allowed(demand, {"status", "population_target", "base_point_budget", "population_group_max_observed_final", "final_payload_point_count"}, errors, "demand")
        if demand.get("status") != "PENDING_STAGE2":
            _error(errors, "demand.status", "pre-publication city must declare PENDING_STAGE2")
        if not isinstance(demand.get("base_point_budget"), int) or isinstance(demand.get("base_point_budget"), bool) or demand["base_point_budget"] <= 0:
            _error(errors, "demand.base_point_budget", "must be a positive integer")
        for field in ("population_target", "population_group_max_observed_final", "final_payload_point_count"):
            if demand.get(field) is not None:
                _error(errors, f"demand.{field}", "must remain null until Stage 2 publication")
    else:
        for field in ("population_target", "base_point_budget", "population_group_max_observed_final", "final_payload_point_count"):
            if not isinstance(demand.get(field), int) or isinstance(demand.get(field), bool) or demand[field] <= 0:
                _error(errors, f"demand.{field}", "must be a positive integer")

    source_ref = data.get("sources")
    if not isinstance(source_ref, dict):
        _error(errors, "sources", "must be object")
        source_ref = {}
    else:
        _allowed(source_ref, {"metadata_file", "canonical_package_template"}, errors, "sources")
    if source_ref.get("metadata_file") != "sources.json":
        _error(errors, "sources.metadata_file", "must reference sources.json")
    template = source_ref.get("canonical_package_template")
    if not isinstance(template, str) or not template.startswith("${SUBWAY_BUILDER_DATA}/canonical/"):
        _error(errors, "sources.canonical_package_template", "must use the SUBWAY_BUILDER_DATA canonical template")

    if isinstance(sources, dict):
        if sources.get("schema_version") != "stage00-city-sources/v1":
            _error(errors, "sources.json.schema_version", "must be stage00-city-sources/v1")
        if sources.get("city_code") != code:
            _error(errors, "sources.json.city_code", "must match identity.code")
        source_status = sources.get("source_metadata_status")
        source_records = sources.get("sources")
        if source_status == "INFORMATIONAL_TBD":
            if source_records != []:
                _error(errors, "sources.json.sources", "must not assert unverified source records")
        elif source_status == "VERIFIED_RUNTIME_SOURCES":
            if not isinstance(source_records, list) or not source_records:
                _error(errors, "sources.json.sources", "verified runtime sources require non-empty records")
            else:
                for index, row in enumerate(source_records):
                    if not isinstance(row, dict) or not {"role", "source_id", "reference", "sha256"} <= set(row):
                        _error(errors, f"sources.json.sources[{index}]", "verified source requires role, source_id, reference, and sha256")
                    elif not all(isinstance(row[key], str) and row[key] for key in ("role", "source_id", "reference", "sha256")) or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
                        _error(errors, f"sources.json.sources[{index}]", "invalid verified source record")
        else:
            _error(errors, "sources.json.source_metadata_status", "must be INFORMATIONAL_TBD or VERIFIED_RUNTIME_SOURCES")
    else:
        _error(errors, "sources.json", "required source metadata file is missing or invalid")

    if pre_publication:
        if manifest is not None:
            _error(errors, "reference.final_manifest", "pre-publication city must not claim a final manifest")
    elif isinstance(manifest, dict):
        if manifest.get("city") != code:
            _error(errors, "reference.final_manifest.city", "must match identity.code")
        if manifest.get("canonical_version") != identity.get("canonical_version"):
            _error(errors, "reference.final_manifest.canonical_version", "must match identity.canonical_version")
        if manifest.get("canonical_zip") != template:
            _error(errors, "reference.final_manifest.canonical_zip", "must match canonical package template")
    else:
        _error(errors, "reference.final_manifest", "required canonical baseline manifest is missing or invalid")
    _walk(data, errors)
    _walk(sources, errors, "sources.json")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage00-city-config/v1"}


def _read(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_city(repo_root: Path, city: str) -> dict:
    city_dir = repo_root / "cities" / city
    city_config = _read(city_dir / "city.json")
    lifecycle = city_config.get("lifecycle", {}) if isinstance(city_config, dict) else {}
    manifest_path = repo_root / "reference" / city / "final_manifest.json"
    return validate_city_config(
        city_config,
        _read(city_dir / "sources.json"),
        None if lifecycle.get("status") == "PRE_PUBLICATION" else _read(manifest_path),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a Stage 0 city config without reading source datasets.")
    parser.add_argument("--city", required=True)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    try:
        result = validate_city(args.repo_root, args.city)
    except (FileNotFoundError, json.JSONDecodeError):
        result = {"status": "FAIL", "errors": [{"field": "city", "message": "required city configuration files are missing or invalid"}]}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
