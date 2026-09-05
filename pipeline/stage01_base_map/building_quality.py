"""Generic, review-only Stage 1 building geometry quality primitives."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Iterable, Mapping

from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree


ROAD_REVIEW_HALF_WIDTH_M = {"highway": 7.5, "major": 5.0, "minor": 3.0}
AREA_BUCKETS = ((0, 5, "LT_5"), (5, 10, "5_10"), (10, 20, "10_20"),
                (20, 30, "20_30"), (30, 40, "30_40"), (40, 60, "40_60"),
                (60, 100, "60_100"), (100, float("inf"), "GE_100"))


def source_category(stable_id: str) -> str:
    if stable_id.startswith("public:"):
        return "PUBLIC_PRIMARY"
    if stable_id.startswith("osm:"):
        return "OSM_SUPPLEMENT"
    return "OTHER"


def area_bucket(area_m2: float) -> str:
    for lower, upper, label in AREA_BUCKETS:
        if lower <= area_m2 < upper:
            return label
    raise ValueError("INVALID_BUILDING_AREA")


def road_intrusion_metrics(building: BaseGeometry, road_review_area: BaseGeometry) -> dict[str, float] | None:
    if building.is_empty or road_review_area.is_empty or not building.intersects(road_review_area):
        return None
    overlap = building.intersection(road_review_area).area
    if overlap <= 0 or building.area <= 0:
        return None
    return {"building_area_m2": building.area, "road_intersection_area_m2": overlap,
            "road_intrusion_ratio": overlap / building.area}


def iter_overlap_pairs(features: Iterable[tuple[str, BaseGeometry, Mapping]]) -> Iterable[dict]:
    """Yield each positive-area pair once for a bounded fixture/batch."""
    records = list(features)
    geometries = [item[1] for item in records]
    tree = STRtree(geometries)
    for index, (stable_id, geometry, properties) in enumerate(records):
        for other_index in tree.query(geometry):
            other_index = int(other_index)
            if other_index <= index:
                continue
            other_id, other, other_properties = records[other_index]
            intersection = geometry.intersection(other)
            if intersection.is_empty or intersection.area <= 0:
                continue
            area_a, area_b = geometry.area, other.area
            yield {"stable_id_a": stable_id, "stable_id_b": other_id, "geometry": intersection,
                   "area_a_m2": area_a, "area_b_m2": area_b, "overlap_area_m2": intersection.area,
                   "overlap_ratio_a": intersection.area / area_a,
                   "overlap_ratio_b": intersection.area / area_b,
                   "overlap_ratio_min": intersection.area / min(area_a, area_b),
                   "properties_a": dict(properties), "properties_b": dict(other_properties)}


def nearest_building(target_id: str, target: BaseGeometry, candidates: Iterable[tuple[str, BaseGeometry]]) -> tuple[str | None, float | None]:
    best_id = None; best_distance = None
    for stable_id, geometry in candidates:
        if stable_id == target_id:
            continue
        distance = target.distance(geometry)
        if best_distance is None or (distance, stable_id) < (best_distance, best_id):
            best_id, best_distance = stable_id, distance
    return best_id, best_distance


def issue_membership(*, road_ids: Iterable[str], overlap_ids: Iterable[str], tiny_ids: Iterable[str]) -> dict[str, tuple[str, ...]]:
    issues: dict[str, set[str]] = {}
    for name, values in (("ROAD_INTRUSION", road_ids), ("BUILDING_OVERLAP", overlap_ids), ("TINY_BUILDING", tiny_ids)):
        for value in values:
            issues.setdefault(value, set()).add(name)
    return {key: tuple(sorted(value)) for key, value in sorted(issues.items()) if len(value) > 1}


def source_stratification(records: Iterable[tuple[str, str]]) -> dict[str, dict[str, int]]:
    result: dict[str, Counter] = {}
    for issue, stable_id in records:
        result.setdefault(issue, Counter())[source_category(stable_id)] += 1
    return {issue: dict(sorted(counts.items())) for issue, counts in sorted(result.items())}


def merge_removal_receipts(paths: Iterable[Path], output: Path) -> int:
    ids: set[str] = set()
    for path in paths:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                value = line.strip()
                if value:
                    ids.add(value)
    output.write_text("".join(f"{value}\n" for value in sorted(ids)), encoding="utf-8", newline="\n")
    return len(ids)
