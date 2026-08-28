"""Read-only Stage 1 PMTiles metadata and map-config validation."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from .strategies import BuildingStrategy, parse_building_strategy


PORTABLE_DATA_PREFIX = "${SUBWAY_BUILDER_DATA}/"
SOURCE_ROLES = {"osm": "OSM_PBF", "public_buildings": "PUBLIC_BUILDINGS"}
OVERRIDE_STATUSES = {"NOT_APPLICABLE", "OPTIONAL_REVIEWED_INPUT", "REQUIRED_REVIEWED_INPUT"}
OVERRIDE_KEYS = {"surface_station_buildings", "label_overrides", "building_attribute_overrides"}


def _error(errors: list[dict], field: str, message: str) -> None:
    errors.append({"field": field, "message": message})


def validate_map_config(data: object) -> dict:
    errors: list[dict] = []
    if not isinstance(data, dict):
        return {"status": "FAIL", "errors": [{"field": "$", "message": "must be object"}]}
    required = {"schema_version", "city_code", "pmtiles", "layers", "labels", "buildings", "water_parks", "foundations", "overrides", "production_build"}
    for key in data:
        if key not in required:
            _error(errors, key, "unsupported field")
    if data.get("schema_version") != "stage01-map-config/v1": _error(errors, "schema_version", "must be stage01-map-config/v1")
    if not isinstance(data.get("city_code"), str) or not re.fullmatch(r"[A-Z0-9]{2,8}", data["city_code"]): _error(errors, "city_code", "invalid city code")
    pm = data.get("pmtiles", {})
    prebuild = isinstance(pm, dict) and pm.get("status") == "PENDING_STAGE1_BUILD"
    if not isinstance(pm, dict) or pm.get("maxzoom") != 15:
        _error(errors, "pmtiles", "requires confirmed maxzoom 15")
    elif prebuild:
        if pm.get("sha256") is not None:
            _error(errors, "pmtiles.sha256", "pre-build output hash must be null")
    elif not isinstance(pm.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", pm.get("sha256", "")):
        _error(errors, "pmtiles", "requires canonical SHA-256 after publication")
    layers = data.get("layers", {})
    if not isinstance(layers, dict) or set(layers) != {"required", "required_labels", "optional"}:
        _error(errors, "layers", "requires required, required_labels, optional lists")
    elif not all(isinstance(layers[k], list) and layers[k] for k in ("required", "required_labels")):
        _error(errors, "layers", "required layers and labels must be non-empty lists")
    labels = data.get("labels", {})
    if not isinstance(labels, dict) or not isinstance(labels.get("fields"), list) or not labels["fields"]:
        _error(errors, "labels", "requires confirmed label fields")
    for value in _walk_strings(data):
        if value.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", value): _error(errors, "path", "absolute local paths are forbidden")
    production = validate_production_build(data.get("production_build"), data.get("city_code"))
    errors.extend(production["errors"])
    if errors:
        return {"status": "FAIL", "errors": errors, "validator": "stage01-map-config/v1", "executable": False}
    if production["status"] == "TEMPLATE":
        return {"status": "TEMPLATE", "errors": [], "validator": "stage01-map-config/v1", "executable": False}
    return {"status": "PASS", "errors": [], "validator": "stage01-map-config/v1", "executable": True}


def validate_production_build(data: object, city_code: object = None) -> dict:
    """Validate declarations only; no source, GIS, or PMTiles work occurs here."""
    errors: list[dict] = []
    if not isinstance(data, dict):
        return {"status": "FAIL", "errors": [{"field": "production_build", "message": "required object"}], "executable": False}
    template = data.get("status") == "NON_EXECUTABLE_REQUIRES_APPROVED_BUILDING_STRATEGY"
    if template:
        if data.get("building_strategy") is not None:
            _error(errors, "production_build.building_strategy", "template must not select an executable strategy")
        if data.get("building_sources") != {}:
            _error(errors, "production_build.building_sources", "template must have no source declarations")
        if data.get("manual_overrides") != {}:
            _error(errors, "production_build.manual_overrides", "template must have no executable overrides")
        return {"status": "TEMPLATE" if not errors else "FAIL", "errors": errors, "executable": False}
    if data.get("status") != "REQUIRES_APPROVED_INPUTS":
        _error(errors, "production_build.status", "production city requires REQUIRES_APPROVED_INPUTS")
    try:
        strategy = parse_building_strategy(data.get("building_strategy"))
    except ValueError as error:
        _error(errors, "production_build.building_strategy", str(error))
        strategy = None
    sources = data.get("building_sources")
    if not isinstance(sources, dict):
        _error(errors, "production_build.building_sources", "must be object")
        sources = {}
    for name, role in SOURCE_ROLES.items():
        required = name == "osm" or strategy is BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT
        source = sources.get(name)
        if required and not isinstance(source, dict):
            _error(errors, f"production_build.building_sources.{name}", "required for selected strategy")
            continue
        if source is None:
            continue
        if not isinstance(source, dict):
            _error(errors, f"production_build.building_sources.{name}", "must be object")
            continue
        if source.get("role") != role:
            _error(errors, f"production_build.building_sources.{name}.role", f"must be {role}")
        if not isinstance(source.get("receipt_id"), str) or not source["receipt_id"].strip():
            _error(errors, f"production_build.building_sources.{name}.receipt_id", "non-empty receipt_id required")
        if not isinstance(source.get("source_crs"), str) or not source["source_crs"].startswith("EPSG:"):
            _error(errors, f"production_build.building_sources.{name}.source_crs", "EPSG source_crs required")
        template_value = source.get("path_template")
        if template_value is not None and (not isinstance(template_value, str) or not template_value.startswith(PORTABLE_DATA_PREFIX)):
            _error(errors, f"production_build.building_sources.{name}.path_template", "must use ${SUBWAY_BUILDER_DATA}/ when declared")
    for name in sources:
        if name not in SOURCE_ROLES:
            _error(errors, f"production_build.building_sources.{name}", "unsupported source role")
    overrides = data.get("manual_overrides")
    if not isinstance(overrides, dict):
        _error(errors, "production_build.manual_overrides", "must be object")
        overrides = {}
    for name, item in overrides.items():
        if name not in OVERRIDE_KEYS:
            _error(errors, f"production_build.manual_overrides.{name}", "unsupported override type")
            continue
        if not isinstance(item, dict) or item.get("status") not in OVERRIDE_STATUSES:
            _error(errors, f"production_build.manual_overrides.{name}", "valid override status required")
            continue
        reference = item.get("reference")
        if item["status"] == "REQUIRED_REVIEWED_INPUT" and not isinstance(reference, str):
            _error(errors, f"production_build.manual_overrides.{name}.reference", "required reviewed input needs reference")
        if reference is not None:
            valid = isinstance(reference, str) and reference.startswith("cities/") and "/overrides/" in reference and ".." not in reference.split("/")
            if not valid:
                _error(errors, f"production_build.manual_overrides.{name}.reference", "must be a portable cities/<CITY>/overrides/ reference")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "executable": not errors}


def _walk_strings(value: object):
    if isinstance(value, dict):
        for child in value.values(): yield from _walk_strings(child)
    elif isinstance(value, list):
        for child in value: yield from _walk_strings(child)
    elif isinstance(value, str): yield value


def validate_pmtiles_metadata(config: dict, metadata: dict) -> dict:
    errors: list[dict] = []
    vector = {item.get("id"): item for item in metadata.get("vector_layers", []) if isinstance(item, dict)}
    stats = {item.get("layer"): item for item in metadata.get("tilestats", {}).get("layers", []) if isinstance(item, dict)}
    for name in config["layers"]["required"] + config["layers"]["required_labels"]:
        if name not in vector: _error(errors, f"layers.{name}", "missing required layer")
        elif stats.get(name, {}).get("count", 0) <= 0: _error(errors, f"tilestats.{name}", "required layer is empty")
    for name in config["layers"]["required_labels"]:
        fields = vector.get(name, {}).get("fields", {})
        if not any(field in fields for field in config["labels"]["fields"]): _error(errors, f"labels.{name}", "no confirmed label field")
    landuse = vector.get("landuse", {}).get("fields", {})
    if "kind" not in landuse: _error(errors, "water_parks.park_semantics", "landuse.kind is required for park semantics")
    if metadata.get("maxzoom") not in (None, "15", 15): _error(errors, "metadata.maxzoom", "must match confirmed maxzoom")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage01-pmtiles-metadata/v1"}


def read_metadata(pmtiles: Path) -> dict:
    subprocess.run(["pmtiles", "verify", str(pmtiles)], check=True, capture_output=True, text=True)
    result = subprocess.run(["pmtiles", "show", str(pmtiles), "--metadata"], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Stage 1 PMTiles metadata validator.")
    parser.add_argument("--city", required=True)
    parser.add_argument("--pmtiles", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    config_path = args.repo_root / "cities" / args.city / "map.json"
    if not config_path.is_file():
        print(json.dumps({"status": "FAIL", "errors": [{"field": "city", "message": "required map configuration is missing"}]}, sort_keys=True))
        return 1
    config = json.loads(config_path.read_text())
    result = validate_map_config(config)
    if result["status"] == "PASS": result = validate_pmtiles_metadata(config, read_metadata(args.pmtiles))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__": raise SystemExit(main())
