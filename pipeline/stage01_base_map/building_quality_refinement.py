"""Review-only geometry signals. Never modifies buildings or decides removal.

All lengths/areas must be computed in a metre-based projected CRS. Cutoffs
are configurable review heuristics, not renderer/source/deletion policies.
"""
from __future__ import annotations

from dataclasses import dataclass
import csv
import math
from pathlib import Path

import fiona
from shapely.geometry import mapping


HIGH = "ACTIONABLE_HIGH"
MEDIUM = "REVIEW_MEDIUM"
LOW = "DEFER_LOW"


@dataclass(frozen=True)
class RefinementPolicy:
    road_high_length_m: float = 8.0
    road_high_normalized_length: float = .9
    road_high_clearance_m: float = 2.0
    road_medium_length_m: float = 5.0
    road_medium_normalized_length: float = .75
    road_medium_clearance_m: float = 1.0
    tiny_road_length_m: float = 2.0
    tiny_road_normalized_length: float = .4
    tiny_road_clearance_m: float = .25
    duplicate_mutual_overlap: float = .95
    duplicate_area_ratio: float = .9
    duplicate_normalized_centroid: float = .05
    containment_ratio: float = .995
    containment_high_area_ratio: float = .5
    containment_high_normalized_centroid: float = .2
    containment_medium_area_ratio: float = .25
    major_overlap_ratio: float = .5
    major_mutual_overlap: float = .25
    severe_mutual_overlap: float = .75
    severe_normalized_centroid: float = .25
    tiny_scope_m2: float = 5.0

    def __post_init__(self):
        for value in self.__dict__.values():
            if not math.isfinite(value) or value <= 0:
                raise ValueError("INVALID_REVIEW_POLICY")


def _lines(geometry):
    if geometry.geom_type in ("LineString", "LinearRing"):
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _lines(part)


def centerline_metrics(building, line):
    """Boundary-only contact contributes zero; buildings are never buffered."""
    if not building.is_valid or building.is_empty or building.area <= 0 or not line.is_valid:
        raise ValueError("INVALID_INPUT_GEOMETRY")
    inside = line.intersection(building).difference(building.boundary)
    parts = list(_lines(inside))  # one local intersection, not the inventory
    length = sum(part.length for part in parts)
    clearance = max((part.interpolate(.5, normalized=True).distance(building.boundary)
                     for part in parts), default=0.0)
    # Shapely crosses also allows a road ending in the polygon. Separate this
    # from an actual outside-to-outside traversal using boundary endpoints.
    traverses = any(building.boundary.distance(part.interpolate(0)) < 1e-7 and
                    building.boundary.distance(part.interpolate(1, normalized=True)) < 1e-7
                    and part.length > 1e-7 for part in parts)
    return {"ROAD_CENTERLINE_INTERSECTS_BUILDING": "YES" if length > 1e-7 else "NO",
            "CENTERLINE_INTERSECTION_LENGTH_M": length,
            "NORMALIZED_INTERSECTION_LENGTH": length / math.sqrt(building.area),
            "MIDSEGMENT_CLEARANCE_M": clearance,
            "BUILDING_CROSSES_CENTERLINE": "YES" if traverses else "NO"}


def classify_road(metrics, policy=RefinementPolicy()):
    length = metrics["CENTERLINE_INTERSECTION_LENGTH_M"]
    normalized = metrics["NORMALIZED_INTERSECTION_LENGTH"]
    if (metrics["BUILDING_CROSSES_CENTERLINE"] == "YES" and
            length >= policy.road_high_length_m and normalized >= policy.road_high_normalized_length and
            metrics["MIDSEGMENT_CLEARANCE_M"] >= policy.road_high_clearance_m):
        return HIGH, "OUTSIDE_TO_OUTSIDE_CENTERLINE_TRAVERSAL_WITH_INTERIOR_CLEARANCE"
    if (length >= policy.road_medium_length_m and normalized >= policy.road_medium_normalized_length
            and metrics['MIDSEGMENT_CLEARANCE_M'] >= policy.road_medium_clearance_m):
        return MEDIUM, "MEANINGFUL_INTERIOR_CENTERLINE_LENGTH_REVIEW_ENDPOINT_OR_EDGE_CASE"
    return LOW, "NO_MEANINGFUL_CENTERLINE_PENETRATION_BUFFER_OVERLAP_ALONE_INSUFFICIENT"


def overlap_metrics(a, b, overlap_area=None):
    if not a.is_valid or not b.is_valid or min(a.area, b.area) <= 0:
        raise ValueError("INVALID_INPUT_GEOMETRY")
    inter = a.intersection(b).area if overlap_area is None else overlap_area
    if not math.isfinite(inter) or inter <= 0 or inter > min(a.area, b.area) + 1e-6:
        raise ValueError("INVALID_OVERLAP_AREA")
    return {"AREA_A_M2": a.area, "AREA_B_M2": b.area, "OVERLAP_AREA_M2": inter,
            "OVERLAP_RATIO_A": inter / a.area, "OVERLAP_RATIO_B": inter / b.area,
            "OVERLAP_RATIO_MIN": inter / min(a.area, b.area),
            "AREA_RATIO": min(a.area, b.area) / max(a.area, b.area),
            "CENTROID_DISTANCE_M": a.centroid.distance(b.centroid),
            "NORMALIZED_CENTROID_DISTANCE": a.centroid.distance(b.centroid) / math.sqrt(min(a.area, b.area)),
            "SHAPE_IOU": inter / (a.area + b.area - inter)}


def classify_overlap(m, policy=RefinementPolicy()):
    mutual = min(m["OVERLAP_RATIO_A"], m["OVERLAP_RATIO_B"])
    center = m["NORMALIZED_CENTROID_DISTANCE"]
    if (mutual >= policy.duplicate_mutual_overlap and m["AREA_RATIO"] >= policy.duplicate_area_ratio
            and center <= policy.duplicate_normalized_centroid):
        return "NEAR_DUPLICATE", HIGH, "HIGH_MUTUAL_OVERLAP_SIMILAR_AREA_AND_CENTROID"
    if m["OVERLAP_RATIO_MIN"] >= policy.containment_ratio:
        if m["AREA_RATIO"] >= policy.containment_high_area_ratio and center <= policy.containment_high_normalized_centroid:
            return "CONTAINMENT", HIGH, "NEAR_FULL_NESTING_COMPARABLE_AREA_AND_CENTRAL_POSITION"
        if m["AREA_RATIO"] >= policy.containment_medium_area_ratio:
            return "CONTAINMENT", MEDIUM, "NEAR_FULL_NESTING_POSSIBLE_ANNEX_CANOPY_OR_SOURCE_MODEL"
        return "CONTAINMENT", LOW, "SMALL_NESTED_FOOTPRINT_NOT_ENOUGH_EVIDENCE_OF_DUPLICATION"
    if m["OVERLAP_RATIO_MIN"] >= policy.major_overlap_ratio and mutual >= policy.major_mutual_overlap:
        if mutual >= policy.severe_mutual_overlap and center <= policy.severe_normalized_centroid:
            return "MAJOR_CONFLICT", HIGH, "SEVERE_MUTUAL_OVERLAP_AND_CLOSE_CENTROID"
        return "MAJOR_CONFLICT", MEDIUM, "SUBSTANTIAL_MUTUAL_OVERLAP_REQUIRES_CONTEXT"
    return "MINOR_OVERLAP", LOW, "LIMITED_OR_ASYMMETRIC_OVERLAP_POSSIBLY_NORMAL_COMPLEX"


def tiny_road_signal(metrics, policy=RefinementPolicy()):
    """Small-scale independent road signal; does not expand main road queue."""
    return (metrics['CENTERLINE_INTERSECTION_LENGTH_M'] >= policy.tiny_road_length_m and
            metrics['NORMALIZED_INTERSECTION_LENGTH'] >= policy.tiny_road_normalized_length and
            metrics['MIDSEGMENT_CLEARANCE_M'] >= policy.tiny_road_clearance_m)


def classify_tiny(area, road_class=LOW, overlap_class=LOW, policy=RefinementPolicy(), *, tiny_centerline=False):
    signals = []
    if area >= policy.tiny_scope_m2:
        return LOW, signals
    signals.append("TINY")
    if road_class in (HIGH, MEDIUM) or tiny_centerline:
        signals.append("MEANINGFUL_ROAD_CENTERLINE")
    if overlap_class == HIGH:
        signals.append("STRONG_OVERLAP")
    elif overlap_class == MEDIUM:
        signals.append("SUBSTANTIAL_OVERLAP")
    if "MEANINGFUL_ROAD_CENTERLINE" in signals or "STRONG_OVERLAP" in signals:
        return HIGH, sorted(signals)
    if "SUBSTANTIAL_OVERLAP" in signals:
        return MEDIUM, sorted(signals)
    return LOW, sorted(signals)


def classify_multi(issues, road_class, overlap_class, tiny_class, *, tiny_centerline=False):
    issues = set(issues)
    strong_road = road_class in (HIGH, MEDIUM) or tiny_centerline
    if len(issues) >= 2 and ((strong_road and ("BUILDING_OVERLAP" in issues or "TINY_BUILDING" in issues))
                            or (overlap_class == HIGH and "TINY_BUILDING" in issues)):
        return HIGH
    if len(issues) >= 2 and (overlap_class == MEDIUM or tiny_class == MEDIUM):
        return MEDIUM
    return LOW


def canonical_pair(a, b):
    if not a or not b or a == b:
        raise ValueError("INVALID_PAIR_IDS")
    return tuple(sorted((a, b)))


def write_review_layer(path, layer, fields, records):
    """Bounded 1000-feature batches; caller supplies canonical record order."""
    with fiona.open(path, "w", driver="GPKG", layer=layer, append_subdataset=True,
                    crs="EPSG:4326", schema={"geometry": "Unknown", "properties": fields},
                    SPATIAL_INDEX="YES") as target:
        batch = []; count = 0
        for geometry, properties in records:
            if geometry.is_empty or not geometry.is_valid:
                raise ValueError("INVALID_REVIEW_GEOMETRY")
            batch.append({"geometry": mapping(geometry), "properties": properties})
            count += 1
            if len(batch) >= 1000:
                target.writerecords(batch); batch.clear()
        if batch:
            target.writerecords(batch)
    return count


def extract_decision_ids(csv_paths, output):
    """Only explicit REMOVE decisions; reject malformed/conflicting decisions."""
    decisions = {}
    for path in sorted(map(Path, csv_paths)):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not {"STABLE_ID", "DECISION"} <= set(reader.fieldnames or []):
                raise ValueError("MISSING_DECISION_FIELDS")
            for row in reader:
                sid, decision = row["STABLE_ID"].strip(), row["DECISION"].strip()
                if not sid or any(c in sid for c in "\r\n") or decision not in {"KEEP", "REMOVE", "REPAIR_REQUIRED"}:
                    raise ValueError("INVALID_REVIEW_DECISION")
                if sid in decisions and decisions[sid] != decision:
                    raise ValueError("CONFLICTING_REVIEW_DECISIONS")
                decisions[sid] = decision
    ids = sorted(sid for sid, decision in decisions.items() if decision == "REMOVE")
    with Path(output).open("x", encoding="utf-8", newline="\n") as stream:
        stream.writelines(sid + "\n" for sid in ids)
    return len(ids)
