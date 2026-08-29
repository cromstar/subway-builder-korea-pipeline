"""Approved-mapping-only label transforms; automatic romanization is forbidden."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable


APPROVED_STATUSES = {"APPROVED", "OFFICIAL_CONFIRMED", "MANUALLY_VERIFIED"}
CANONICAL_LABEL_LAYERS = ("city_labels", "suburb_labels", "neighborhood_labels")
_PLACE_TO_LAYER = {
    "city": "city_labels",
    "borough": "suburb_labels", "county": "suburb_labels", "town": "suburb_labels", "suburb": "suburb_labels",
    "quarter": "neighborhood_labels", "village": "neighborhood_labels", "neighbourhood": "neighborhood_labels", "hamlet": "neighborhood_labels",
}


def normalize_labels(features: Iterable[dict]) -> tuple[dict, ...]:
    """Retain only source labels with a local-language name and stable ordering."""
    result = []
    for feature in features:
        props = dict(feature.get("properties", {}))
        if props.get("name") is None or not str(props["name"]).strip() or not feature.get("geometry"):
            continue
        key = str(props.get("stable_id", feature.get("id", "")))
        if not key:
            raise ValueError("label source needs a stable ID")
        props["stable_id"] = key
        result.append({"type": "Feature", "properties": props, "geometry": feature["geometry"]})
    return tuple(sorted(result, key=lambda item: item["properties"]["stable_id"]))


def route_canonical_label_layers(features: Iterable[dict]) -> dict[str, tuple[dict, ...]]:
    """Preserve the retained MapGen city/suburb/neighborhood layer partition."""
    grouped: dict[str, list[dict]] = {name: [] for name in CANONICAL_LABEL_LAYERS}
    for feature in features:
        props = feature["properties"]
        layer = _PLACE_TO_LAYER.get(str(props.get("place", "")).lower())
        if layer is None:
            raise ValueError("label source needs a retained MapGen place category")
        grouped[layer].append(feature)
    return {name: tuple(sorted(rows, key=lambda item: item["properties"]["stable_id"])) for name, rows in grouped.items()}


def load_approved_bilingual_mapping(path: Path) -> tuple[dict[str, dict], str]:
    """Load creator-approved mappings and reject candidate/automatic entries."""
    raw = path.read_bytes(); data = json.loads(raw)
    rows = data.get("mappings", data if isinstance(data, list) else None)
    if not isinstance(rows, list):
        raise ValueError("MISSING_APPROVED_BILINGUAL_MAPPING")
    mapping: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") not in APPROVED_STATUSES:
            raise ValueError("unverified automatic romanization is forbidden")
        key, english = row.get("feature_key"), row.get("name_en")
        if not isinstance(key, str) or not isinstance(english, str) or not english.strip() or key in mapping:
            raise ValueError("invalid approved bilingual mapping")
        mapping[key] = {"name_en": english, "status": row["status"], "source": row.get("source", "")}
    return mapping, hashlib.sha256(raw).hexdigest()


def apply_bilingual_mapping(features: Iterable[dict], mapping: dict[str, dict]) -> tuple[dict, ...]:
    """Compose the renderer-facing Korean/newline/English label.

    Source ``name:en`` is authoritative when present.  The reviewed mapping
    supplies only missing English values; neither path invents a translation.
    """
    result = []; seen: set[str] = set()
    for feature in features:
        props = dict(feature.get("properties", {})); key = str(props.get("stable_id", feature.get("id", "")))
        korean = str(props.get("name_ko") or props.get("name:ko") or str(props.get("name", "")).split("\n", 1)[0]).strip()
        english = str(props.get("name_en") or props.get("name:en") or "").strip()
        if key in mapping:
            seen.add(key)
            if not english:
                english = mapping[key]["name_en"].strip()
                props["bilingual_mapping_status"] = mapping[key]["status"]
        if korean:
            props["name_ko"] = korean
        if english:
            props["name_en"] = english
        if korean and english and korean != english:
            props["name"] = f"{korean}\n{english}"
        result.append({"type": "Feature", "properties": props, "geometry": feature.get("geometry")})
    unresolved = sorted(set(mapping) - seen)
    if unresolved:
        raise ValueError("BILINGUAL_MAPPING_TARGET_UNRESOLVED: " + ",".join(unresolved))
    return tuple(sorted(result, key=lambda item: str(item["properties"].get("stable_id", ""))))


def load_approved_label_override(path: Path) -> tuple[dict[str, dict], dict]:
    """Load a creator-approved legacy override/v1 label artifact by stable ID."""
    raw = path.read_bytes(); data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema_version") != "override/v1" or data.get("domain") != "label":
        raise ValueError("USER_LABEL_OVERRIDE_REQUIRED")
    if not all(isinstance(data.get(key), str) and data[key].strip() for key in ("override_id", "city", "target_version")):
        raise ValueError("label override identity is required")
    if data.get("validation", {}).get("result") != "PASS" or not data.get("approval", {}).get("record_id"):
        raise ValueError("label override must be creator-approved")
    ids = data.get("target", {}).get("object_ids")
    after = data.get("after")
    if not isinstance(ids, list) or not ids or not isinstance(after, dict):
        raise ValueError("USER_LABEL_OVERRIDE_REQUIRED")
    allowed = {key: value for key, value in after.items() if key in {"name", "name_en", "name_ko"} and isinstance(value, str) and value.strip()}
    if not allowed or len({str(value) for value in ids}) != len(ids):
        raise ValueError("invalid creator label override")
    return {str(value): dict(allowed) for value in ids}, {"reference": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "record_count": len(ids), "approval_record_id": data["approval"]["record_id"]}


def apply_label_override(features: Iterable[dict], overrides: dict[str, dict]) -> tuple[tuple[dict, ...], dict]:
    """Apply exact stable-ID overrides without changing the canonical layer route."""
    result = []; seen: set[str] = set()
    for feature in features:
        props = dict(feature["properties"]); key = str(props["stable_id"])
        if key in overrides:
            props.update(overrides[key]); seen.add(key)
        result.append({"type": "Feature", "properties": props, "geometry": feature.get("geometry")})
    unresolved = sorted(set(overrides) - seen)
    if unresolved:
        raise ValueError("USER_LABEL_OVERRIDE_TARGET_UNRESOLVED: " + ",".join(unresolved))
    return tuple(sorted(result, key=lambda item: item["properties"]["stable_id"])), {"applied_count": len(seen), "unresolved_target_count": 0}
