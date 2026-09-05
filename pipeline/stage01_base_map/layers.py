"""Legacy field contracts for Stage 1 non-building vector layers.

PBF extraction remains an external osmium operation. These functions normalize
its GeoJSON-sequence features deterministically and do not choose a city path.
"""
from __future__ import annotations

import hashlib
import math
import re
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
    """Normalize water while retaining a deterministic source/fallback depth.

    ``depth`` is the only OSM depth tag whose unit semantics this contract
    currently supports: a bare finite number is metres and an explicit ``m``
    or ``ft`` suffix is converted to metres.  OSM depth is conventionally a
    positive magnitude, whereas the renderer's physical vertical convention
    is negative below the water surface.  Thus a positive source value becomes
    negative; an explicitly negative source value is preserved.  Other
    depth-like tags are deliberately reported as unsupported rather than
    guessed from (for example) bridge-clearance semantics.
    """
    result = []
    for feature in features:
        props = dict(feature.get("properties", {}))
        if not feature.get("geometry") or not (props.get("natural") == "water" or props.get("landuse") in {"water", "reservoir"} or props.get("water")):
            continue
        source_depth, depth_source = _water_depth(props)
        finalized = -5.0 if source_depth is None else source_depth
        result.append(_feature(feature, {
            "stable_id": _source_id(feature),
            "kind": props.get("water") or props.get("natural") or props.get("landuse") or "water",
            "name": props.get("name", ""), "sort_rank": 200,
            "sourceDepthM": source_depth,
            "finalizedDepthM": finalized,
            "depthSource": depth_source,
        }))
    return _dedup_geometry(result)


_DEPTH_VALUE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(m|metre|metres|meter|meters|ft|feet)?$", re.IGNORECASE)
_UNSUPPORTED_DEPTH_KEYS = ("maxdepth", "min_depth", "depth:mean", "depth:average", "depth:maximum")


def _water_depth(properties: dict) -> tuple[float | None, str]:
    """Return renderer-convention source depth and explicit provenance."""
    if "depth" in properties and str(properties.get("depth", "")).strip():
        match = _DEPTH_VALUE.fullmatch(str(properties["depth"]).strip())
        if match is None:
            return None, "INVALID_DEPTH_FALLBACK_MINUS5"
        value = float(match.group(1)); unit = (match.group(2) or "m").lower()
        if not math.isfinite(value):
            return None, "INVALID_DEPTH_FALLBACK_MINUS5"
        metres = value * 0.3048 if unit in {"ft", "feet"} else value
        return (-metres if metres > 0 else metres), "OSM_DEPTH"
    if any(str(properties.get(key, "")).strip() for key in _UNSUPPORTED_DEPTH_KEYS):
        return None, "UNSUPPORTED_DEPTH_ATTRIBUTE_FALLBACK_MINUS5"
    return None, "MISSING_DEPTH_FALLBACK_MINUS5"


def water_depth_metrics(features: Iterable[dict]) -> dict[str, int]:
    """Return audit counters from already-normalized water features."""
    counts = {
        "SOURCE_DEPTH_GEOMETRY_COUNT": 0,
        "MINUS5_FALLBACK_GEOMETRY_COUNT": 0,
        "INVALID_DEPTH_COUNT": 0,
        "UNSUPPORTED_DEPTH_ATTRIBUTE_COUNT": 0,
    }
    for feature in features:
        source = feature.get("properties", {}).get("depthSource")
        if source == "OSM_DEPTH": counts["SOURCE_DEPTH_GEOMETRY_COUNT"] += 1
        elif source in {"MISSING_DEPTH_FALLBACK_MINUS5", "INVALID_DEPTH_FALLBACK_MINUS5", "UNSUPPORTED_DEPTH_ATTRIBUTE_FALLBACK_MINUS5"}:
            counts["MINUS5_FALLBACK_GEOMETRY_COUNT"] += 1
        if source == "INVALID_DEPTH_FALLBACK_MINUS5": counts["INVALID_DEPTH_COUNT"] += 1
        if source == "UNSUPPORTED_DEPTH_ATTRIBUTE_FALLBACK_MINUS5": counts["UNSUPPORTED_DEPTH_ATTRIBUTE_COUNT"] += 1
    return counts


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
