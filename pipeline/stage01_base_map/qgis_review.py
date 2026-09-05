"""Streaming, stable-ID based QGIS review artifacts for final Stage 1 buildings."""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any, Mapping

import fiona
from shapely.geometry import shape


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _candidate_catalogue(path: Path, layer: str) -> dict[str, dict[str, Any]]:
    catalogue: dict[str, dict[str, Any]] = {}
    with fiona.open(path, layer=layer) as source:
        for feature in source:
            properties = dict(feature["properties"])
            stable_id = str(properties.get("STABLE_ID") or properties.get("stable_id") or "")
            if not stable_id or stable_id in catalogue:
                raise ValueError("INVALID_OR_DUPLICATE_STATION_CANDIDATE_ID")
            catalogue[stable_id] = properties
    return catalogue


def write_full_building_review(
    *, buildings_source: Path, candidate_source: Path, candidate_layer: str,
    output: Path, batch_size: int = 5_000,
) -> dict[str, Any]:
    """Stream final buildings into a GeoPackage and reconcile a small candidate set.

    Only the candidate catalogue is held in memory.  Every building geometry is
    copied byte-for-value from the final GeoJSON feature supplied by Stage 1.
    """
    if output.exists():
        raise ValueError("QGIS_REVIEW_OUTPUT_ALREADY_EXISTS")
    candidates = _candidate_catalogue(candidate_source, candidate_layer)
    main_schema = {"geometry": "Unknown", "properties": {
        "STABLE_ID": "str", "HEIGHT": "float", "HEIGHT_SOURCE": "str", "HEIGHT_RULE": "str",
        "RAW_A16": "float", "RAW_A26": "float", "RAW_OSM_HEIGHT": "str", "RAW_OSM_LEVELS": "str",
        "A16_REJECTION_REASON": "str",
    }}
    candidate_schema = {"geometry": "Unknown", "properties": {
        "STABLE_ID": "str", "STATION_NAME": "str", "STATION_OSM_ID": "str",
        "DISTANCE_TO_STATION_M": "float", "RAILWAY_EVIDENCE": "str", "REVIEW_REASON": "str",
        "REVIEW_PRIORITY": "str", "RECOMMENDATION": "str",
    }}
    count = invalid = null_ids = 0; found_candidates: dict[str, dict[str, Any]] = {}
    with fiona.open(buildings_source) as source, fiona.open(
        output, "w", driver="GPKG", layer="buildings_all", crs=source.crs,
        schema=main_schema, SPATIAL_INDEX="YES",
    ) as target:
        batch: list[dict[str, Any]] = []
        for feature in source:
            properties = dict(feature["properties"]); stable_id = str(properties.get("stable_id") or "")
            geometry = dict(feature["geometry"])
            count += 1
            if not stable_id: null_ids += 1
            item = shape(geometry)
            if item.is_empty or not item.is_valid: invalid += 1
            batch.append({"type": "Feature", "geometry": geometry, "properties": {
                "STABLE_ID": stable_id, "HEIGHT": properties.get("height"),
                "HEIGHT_SOURCE": properties.get("heightSource"), "HEIGHT_RULE": properties.get("heightRule"),
                "RAW_A16": properties.get("RAW_A16"), "RAW_A26": properties.get("RAW_A26"),
                "RAW_OSM_HEIGHT": properties.get("RAW_OSM_HEIGHT"), "RAW_OSM_LEVELS": properties.get("RAW_OSM_LEVELS"),
                "A16_REJECTION_REASON": properties.get("A16_REJECTION_REASON"),
            }})
            if stable_id in candidates:
                found_candidates[stable_id] = {"geometry": geometry, "properties": candidates[stable_id]}
            if len(batch) >= batch_size:
                target.writerecords(batch); batch.clear()
        if batch: target.writerecords(batch)
    if found_candidates.keys() != candidates.keys():
        raise ValueError("STATION_CANDIDATE_NOT_FOUND_IN_FINAL_BUILDINGS")
    with fiona.open(output, "w", append_subdataset=True, driver="GPKG", layer="surface_station_candidates", crs="EPSG:4326", schema=candidate_schema, SPATIAL_INDEX="YES") as target:
        for stable_id in sorted(found_candidates):
            old = found_candidates[stable_id]["properties"]
            target.write({"type": "Feature", "geometry": found_candidates[stable_id]["geometry"], "properties": {
                "STABLE_ID": stable_id, "STATION_NAME": old.get("STATION_NAME"),
                "STATION_OSM_ID": old.get("STATION_OSM_ID"), "DISTANCE_TO_STATION_M": old.get("DISTANCE_TO_STATION_M"),
                "RAILWAY_EVIDENCE": old.get("RAILWAY_EVIDENCE"), "REVIEW_REASON": old.get("REVIEW_REASON"),
                "REVIEW_PRIORITY": old.get("REVIEW_PRIORITY"), "RECOMMENDATION": "REVIEW",
            }})
    return {"building_feature_count": count, "candidate_feature_count": len(found_candidates), "invalid_geometry_count": invalid, "stable_id_null_count": null_ids}


def validate_full_building_review(path: Path, *, expected_buildings: int, expected_candidates: int) -> dict[str, Any]:
    with sqlite3.connect(path) as connection:
        building_count = connection.execute("SELECT COUNT(*) FROM buildings_all").fetchone()[0]
        candidate_count = connection.execute("SELECT COUNT(*) FROM surface_station_candidates").fetchone()[0]
        nulls = connection.execute('SELECT COUNT(*) FROM buildings_all WHERE STABLE_ID IS NULL OR STABLE_ID = ""').fetchone()[0]
        duplicates = connection.execute("SELECT COUNT(*) FROM (SELECT STABLE_ID FROM buildings_all GROUP BY STABLE_ID HAVING COUNT(*) > 1)").fetchone()[0]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    buildings_index = "rtree_buildings_all_geom" in tables
    candidates_index = "rtree_surface_station_candidates_geom" in tables
    layers = fiona.listlayers(path)
    with fiona.open(path, layer="buildings_all") as source:
        crs = source.crs.to_epsg()
        sample = next(iter(source), None)
    valid = (building_count == expected_buildings and candidate_count == expected_candidates and not nulls and not duplicates
             and buildings_index and candidates_index and crs == 4326 and sample is not None)
    return {"status": "PASS" if valid else "FAIL", "path": str(path), "sha256": _sha256(path), "size_bytes": path.stat().st_size,
            "crs": "EPSG:4326" if crs == 4326 else str(crs), "building_feature_count": building_count,
            "candidate_feature_count": candidate_count, "stable_id_null_count": nulls, "stable_id_duplicate_count": duplicates,
            "spatial_index_present_buildings": buildings_index, "spatial_index_present_candidates": candidates_index,
            "layers": layers, "sample_stable_id": sample["properties"]["STABLE_ID"] if sample else None}


def extract_selected_stable_ids(*, selected_source: Path, output: Path, layer: str | None = None) -> int:
    """Create the deterministic manual-finalization receipt from QGIS selection export."""
    open_args = {"layer": layer} if layer else {}
    ids: set[str] = set()
    with fiona.open(selected_source, **open_args) as source:
        for feature in source:
            stable_id = str(feature["properties"].get("STABLE_ID") or feature["properties"].get("stable_id") or "")
            if not stable_id or stable_id in ids:
                raise ValueError("INVALID_OR_DUPLICATE_SELECTED_STABLE_ID")
            ids.add(stable_id)
    output.write_text("".join(f"{value}\n" for value in sorted(ids)), encoding="utf-8", newline="\n")
    return len(ids)
