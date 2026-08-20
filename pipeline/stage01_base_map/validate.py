"""Read-only Stage 1 PMTiles metadata and map-config validation."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path


def _error(errors: list[dict], field: str, message: str) -> None:
    errors.append({"field": field, "message": message})


def validate_map_config(data: object) -> dict:
    errors: list[dict] = []
    if not isinstance(data, dict):
        return {"status": "FAIL", "errors": [{"field": "$", "message": "must be object"}]}
    required = {"schema_version", "city_code", "pmtiles", "layers", "labels", "buildings", "water_parks", "foundations", "overrides"}
    for key in data:
        if key not in required:
            _error(errors, key, "unsupported field")
    if data.get("schema_version") != "stage01-map-config/v1": _error(errors, "schema_version", "must be stage01-map-config/v1")
    if not isinstance(data.get("city_code"), str) or not re.fullmatch(r"[A-Z0-9]{2,8}", data["city_code"]): _error(errors, "city_code", "invalid city code")
    pm = data.get("pmtiles", {})
    if not isinstance(pm, dict) or pm.get("maxzoom") != 15 or not isinstance(pm.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", pm.get("sha256", "")):
        _error(errors, "pmtiles", "requires canonical SHA-256 and confirmed maxzoom 15")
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
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage01-map-config/v1"}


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
    parser.add_argument("--city", required=True, choices=("SEL", "TAE"))
    parser.add_argument("--pmtiles", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    config = json.loads((args.repo_root / "cities" / args.city / "map.json").read_text())
    result = validate_map_config(config)
    if result["status"] == "PASS": result = validate_pmtiles_metadata(config, read_metadata(args.pmtiles))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__": raise SystemExit(main())
