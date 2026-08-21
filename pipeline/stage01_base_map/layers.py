"""Legacy field contracts for Stage 1 non-building vector layers.

PBF extraction remains an external osmium operation. These functions normalize
its GeoJSON-sequence features deterministically and do not choose a city path.
"""
from __future__ import annotations

import hashlib
from typing import Iterable


ROAD_TAGS = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential"}
GREEN_TAGS = {
    "leisure": {"park", "garden", "nature_reserve"},
    "landuse": {"forest", "grass", "meadow", "recreation_ground", "village_green", "cemetery"},
    "natural": {"wood", "grassland", "scrub", "wetland"},
}


def normalize_roads(features: Iterable[dict]) -> tuple[dict, ...]:
    result = []
    for feature in features:
        props = dict(feature.get("properties", {})); highway = props.get("highway")
        if highway not in ROAD_TAGS or not feature.get("geometry"):
            continue
        result.append(_feature(feature, {"stable_id": _source_id(feature), "roadClass": "highway" if highway in {"motorway", "trunk"} else "major" if highway in {"primary", "secondary"} else "minor", "structure": "bridge" if props.get("bridge") else "tunnel" if props.get("tunnel") else "normal", "name": props.get("name", "")}))
    return _ordered(result)


def normalize_water(features: Iterable[dict]) -> tuple[dict, ...]:
    result = []
    for feature in features:
        props = dict(feature.get("properties", {}))
        if not feature.get("geometry") or not (props.get("natural") == "water" or props.get("landuse") in {"water", "reservoir"} or props.get("water")):
            continue
        result.append(_feature(feature, {"stable_id": _source_id(feature), "kind": props.get("water") or props.get("natural") or props.get("landuse") or "water", "name": props.get("name", ""), "sort_rank": 200}))
    return _dedup_geometry(result)


def normalize_parks(features: Iterable[dict]) -> tuple[dict, ...]:
    result = []
    for feature in features:
        props = dict(feature.get("properties", {}))
        kind = next((value for key, values in GREEN_TAGS.items() if (value := props.get(key)) in values), None)
        if kind and feature.get("geometry"):
            result.append(_feature(feature, {"stable_id": _source_id(feature), "kind": kind, "name": props.get("name", ""), "sort_rank": 190}))
    return _ordered(result)


def osmium_command(source_pbf: str, output_pbf: str, *, selector: str) -> tuple[str, ...]:
    """Return the retained osmium tags-filter invocation without executing it."""
    return ("osmium", "tags-filter", source_pbf, selector, "-o", output_pbf, "--overwrite")


def _feature(source: dict, properties: dict) -> dict:
    return {"type": "Feature", "properties": properties, "geometry": source["geometry"]}


def _source_id(feature: dict) -> str:
    props = feature.get("properties", {})
    value = props.get("stable_id", props.get("@id", feature.get("id")))
    if value is not None and str(value).strip():
        return str(value)
    return "generated_" + hashlib.sha256(repr(feature.get("geometry")).encode()).hexdigest()[:20]


def _ordered(features: Iterable[dict]) -> tuple[dict, ...]:
    return tuple(sorted(features, key=lambda item: item["properties"]["stable_id"]))


def _dedup_geometry(features: Iterable[dict]) -> tuple[dict, ...]:
    seen: set[str] = set(); result = []
    for feature in _ordered(features):
        key = repr(feature["geometry"])
        if key not in seen:
            seen.add(key); result.append(feature)
    return tuple(result)
