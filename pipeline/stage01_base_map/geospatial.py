"""Concrete CRS-aware Stage 1 geometry operations."""
from __future__ import annotations
import json
from typing import Sequence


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
