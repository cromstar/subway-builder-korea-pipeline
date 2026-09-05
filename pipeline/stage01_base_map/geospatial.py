"""Concrete CRS-aware Stage 1 geometry operations."""
from __future__ import annotations
from dataclasses import dataclass
import json
from typing import Mapping, Sequence


@dataclass(frozen=True)
class PolygonalRepairResult:
    geometry: dict
    repair_method: str
    original_geometry_type: str
    repaired_geometry_type: str
    original_area: float
    repaired_area: float


def repair_polygonal_geometry(geometry: Mapping) -> PolygonalRepairResult:
    """Apply the pipeline's existing deterministic ``buffer(0)`` repair.

    Marine-mask and bathymetry normalization already use this exact rule.  The
    pre-certification building finalizer exposes it as a typed operation and
    fails closed rather than dropping an empty or non-polygonal result.
    """
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    original = shape(geometry)
    if original.is_empty or original.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("INVALID_OR_EMPTY_POLYGONAL_GEOMETRY")
    repaired = original if original.is_valid else original.buffer(0)
    if repaired.geom_type == "GeometryCollection":
        polygons = [part for part in repaired.geoms if part.geom_type in {"Polygon", "MultiPolygon"} and not part.is_empty]
        repaired = unary_union(polygons) if polygons else repaired
    if repaired.is_empty or repaired.geom_type not in {"Polygon", "MultiPolygon"} or not repaired.is_valid:
        raise ValueError("UNREPAIRABLE_POLYGONAL_GEOMETRY")
    return PolygonalRepairResult(
        geometry=json.loads(json.dumps(mapping(repaired), separators=(",", ":"))),
        repair_method="BUFFER_ZERO_EXISTING_GENERIC_POLICY" if not original.is_valid else "NO_REPAIR_REQUIRED",
        original_geometry_type=original.geom_type,
        repaired_geometry_type=repaired.geom_type,
        original_area=float(original.area),
        repaired_area=float(repaired.area),
    )


def repair_building_feature(feature: Mapping) -> tuple[dict, PolygonalRepairResult]:
    """Repair one finalized building while preserving identity and attributes."""
    if feature.get("type", "Feature") != "Feature" or not isinstance(feature.get("properties"), Mapping):
        raise ValueError("MALFORMED_FINAL_BUILDING_FEATURE")
    stable_id = feature["properties"].get("stable_id")
    if not isinstance(stable_id, str) or not stable_id:
        raise ValueError("FINAL_BUILDING_STABLE_ID_REQUIRED")
    result = repair_polygonal_geometry(feature.get("geometry", {}))
    repaired = {
        "type": "Feature",
        "geometry": result.geometry,
        "properties": dict(feature["properties"]),
    }
    if feature.get("id") is not None:
        repaired["id"] = feature["id"]
    return repaired, result


class ShapelyGeometryOps:
    """EPSG:5179 metric operations with deterministic STRtree candidates."""
    metric_crs = "EPSG:5179"

    def __init__(self):
        try:
            from shapely.geometry import shape
            from shapely.ops import transform
            from pyproj import Transformer
        except ImportError as error:
            raise RuntimeError("STAGE1_GEOSPATIAL_RUNTIME_REQUIRED") from error
        from shapely.strtree import STRtree
        self._shape, self._transform, self._STRtree = shape, transform, STRtree
        self._to_metric = Transformer.from_crs("EPSG:4326", self.metric_crs, always_xy=True).transform
        self._indexes = {}

    def _index(self, candidates):
        key = id(candidates)
        cached = self._indexes.get(key)
        if cached is None:
            geometries = tuple(self._geo(item) for item in candidates)
            cached = (self._STRtree(geometries), geometries)
            self._indexes[key] = cached
        return cached

    def _geo(self, value): return self._shape(value)
    def _metric(self, value): return self._transform(self._to_metric, self._geo(value))
    def candidate_indices(self, geometry, candidates: Sequence[dict]):
        query = self._geo(geometry); tree, geometries = self._index(candidates)
        indices = tree.query(query, predicate="intersects")
        return tuple(sorted(int(index) for index in indices if query.intersects(geometries[int(index)])))
    def area(self, geometry): return self._metric(geometry).area
    def metric_area(self, geometry): return self.area(geometry)
    def intersection_area(self, left, right): return self._metric(left).intersection(self._metric(right)).area
    def point_on_surface(self, geometry):
        point = self._geo(geometry).representative_point(); return (point.x, point.y)
    def metric_point_on_surface(self, geometry):
        point = self._metric(geometry).representative_point(); return (point.x, point.y)
    def covers_point(self, geometry, point): return self._metric(geometry).covers(__import__('shapely').geometry.Point(point))
    def nearest_indices(self, geometry, candidates, maximum_distance_m):
        query = self._metric(geometry); rows=[]
        tree, _ = self._index(candidates)
        # Conservative WGS84 envelope; metric distance remains authoritative.
        indices = tree.query(self._geo(geometry).buffer(maximum_distance_m / 100000.0))
        for index in sorted({int(value) for value in indices}):
            distance=query.distance(self._metric(candidates[index]))
            if distance <= maximum_distance_m: rows.append((index,distance))
        return tuple(sorted(rows,key=lambda row:(row[1],row[0])))
    def union(self, geometries):
        from shapely.ops import unary_union
        return unary_union([self._geo(item) for item in geometries]).__geo_interface__
    def geometry_key(self, geometry): return json.dumps(geometry, sort_keys=True, separators=(",",":"))
