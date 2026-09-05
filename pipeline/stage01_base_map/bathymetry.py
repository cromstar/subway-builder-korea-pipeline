"""Generic Stage 1 point-bathymetry projection.

This module deliberately contains no provider or city decisions.  Providers
normalize samples into the CSV contract and city configuration supplies a
receipt and policy.  A single piecewise-linear surface is used for both the
visible ``ocean_foundations`` polygons and the runtime cell index, preventing
the two artifacts from drifting apart.
"""
from __future__ import annotations

import csv
import heapq
import os
import tempfile
import gzip
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence
import fiona

from scipy.spatial import Delaunay
from shapely.geometry import GeometryCollection, Polygon, box, mapping, shape
from shapely.ops import transform, unary_union
from shapely import STRtree
from pyproj import Transformer


INDEX_SCHEMA_VERSION = "ocean-depth-index/v1"
FOUNDATION_SCHEMA_VERSION = "ocean-foundations/v1"


@dataclass(frozen=True, order=True)
class BathymetrySample:
    longitude: float
    latitude: float
    source_depth_m: float


@dataclass(frozen=True)
class BathymetrySourceReceipt:
    provider: str
    dataset: str
    path: Path
    sha256: str
    receipt_id: str | None = None
    longitude_field: str = "longitude"
    latitude_field: str = "latitude"
    depth_field: str = "source_depth"
    depth_unit: str = "m"
    vertical_reference: str = "UNVERIFIED"
    positive_source_sign: str = "DEPTH_MAGNITUDE"

    def validate(self) -> None:
        if not self.provider or not self.dataset or self.depth_unit != "m":
            raise ValueError("UNSUPPORTED_BATHYMETRY_RECEIPT")
        if self.positive_source_sign != "DEPTH_MAGNITUDE":
            raise ValueError("UNSUPPORTED_BATHYMETRY_SOURCE_SIGN")
        if not self.path.is_file() or _sha256(self.path) != self.sha256:
            raise ValueError("BATHYMETRY_SOURCE_RECEIPT_INVALID")


@dataclass(frozen=True)
class BathymetryPolicy:
    """Explicit execution policy.  All distances are metres."""
    bands_m: tuple[float, ...]
    interpolation: str = "LINEAR_WITHIN_LOCAL_AUTHORITATIVE_SUPPORT"
    support_edge_m: float = 300.0
    fallback_depth_m: float = -5.0
    cell_size_degrees: float = 0.0027
    chunk_cells: int = 32

    def validate(self) -> None:
        if self.interpolation != "LINEAR_WITHIN_LOCAL_AUTHORITATIVE_SUPPORT":
            raise ValueError("UNSUPPORTED_BATHYMETRY_INTERPOLATION")
        if not self.bands_m or tuple(sorted(self.bands_m)) != self.bands_m or self.bands_m[0] <= 0:
            raise ValueError("INVALID_BATHYMETRY_BANDS")
        if not math.isfinite(self.support_edge_m) or self.support_edge_m <= 0:
            raise ValueError("INVALID_BATHYMETRY_SUPPORT_EDGE")
        if self.fallback_depth_m >= 0 or self.cell_size_degrees <= 0 or not isinstance(self.chunk_cells, int) or self.chunk_cells < 1:
            raise ValueError("INVALID_BATHYMETRY_RENDER_POLICY")

    @property
    def renderer_depth_mins(self) -> tuple[float, ...]:
        return tuple(-value for value in self.bands_m)


@dataclass(frozen=True)
class BathymetryResult:
    foundations: tuple[dict, ...]
    depth_index: dict
    counters: Mapping[str, int | float]


def load_samples(receipt: BathymetrySourceReceipt) -> tuple[BathymetrySample, ...]:
    """Load deterministic samples, collapsing exact duplicate coordinates.

    A coordinate with different source values is a source error: choosing one
    would make an authoritative surface non-reproducible.
    """
    receipt.validate()
    values: dict[tuple[float, float], float] = {}
    with receipt.path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                lon = float(row[receipt.longitude_field]); lat = float(row[receipt.latitude_field]); depth = float(row[receipt.depth_field])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("INVALID_BATHYMETRY_SAMPLE") from exc
            if not all(math.isfinite(value) for value in (lon, lat, depth)) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError("INVALID_BATHYMETRY_SAMPLE")
            key = (lon, lat)
            old = values.get(key)
            if old is not None and old != depth:
                raise ValueError("CONFLICTING_BATHYMETRY_DUPLICATE")
            values[key] = depth
    return tuple(BathymetrySample(lon, lat, values[(lon, lat)]) for lon, lat in sorted(values))


def build_bathymetry(*, samples: Sequence[BathymetrySample], policy: BathymetryPolicy,
                     bbox: tuple[float, float, float, float], water_mask: Mapping | Sequence[Mapping],
                     chunk_ids: frozenset[str] | None = None, build_index: bool = True) -> BathymetryResult:
    """Build non-overlapping bands and legacy-compatible cell index.

    Positive source magnitudes become negative renderer depths.  Negative raw
    source values are intentionally retained only in counters and excluded
    from interpolation until their source sign semantics are independently
    resolved.  Delaunay triangles with any edge longer than ``support_edge_m``
    are discarded, so the surface has neither extrapolation nor long-gap
    bridging.
    """
    policy.validate()
    if len(bbox) != 4 or not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
        raise ValueError("INVALID_BATHYMETRY_BBOX")
    # Feature collections remain indexed; do not construct an unbounded global
    # union for a large city.  Every emitted polygon has one canonical chunk.
    water_features = _water_features(water_mask)
    positive = tuple(sample for sample in samples if sample.source_depth_m > 0)
    negative_count = sum(sample.source_depth_m < 0 for sample in samples)
    if len(positive) < 3 or not water_features:
        bands = {depth: GeometryCollection() for depth in policy.renderer_depth_mins}
        return _result_from_bands(bands, bbox, policy, len(samples), len(positive), negative_count, 0, GeometryCollection())
    triangles, rejected = _supported_triangles(positive, policy.support_edge_m)
    water_tree = STRtree(water_features); tri_geometries = [Polygon(vertices) for vertices, _ in triangles]; tri_tree = STRtree(tri_geometries)
    west,south,east,north=bbox; step_x=policy.cell_size_degrees/math.cos(math.radians((south+north)/2)); step_y=policy.cell_size_degrees
    width=math.ceil((east-west)/step_x); height=math.ceil((north-south)/step_y); features=[]; candidate_counts=[]
    for cx in range(0,width,policy.chunk_cells):
        for cy in range(0,height,policy.chunk_cells):
            chunk_id=f"{cx // policy.chunk_cells:04d}-{cy // policy.chunk_cells:04d}"
            if chunk_ids is not None and chunk_id not in chunk_ids:
                continue
            core=box(west+cx*step_x,south+cy*step_y,min(east,west+min(width,cx+policy.chunk_cells)*step_x),min(north,south+min(height,cy+policy.chunk_cells)*step_y))
            # Halo derives exactly from the interpolation support rule.
            halo=policy.support_edge_m/111_320.0; query=core.buffer(halo)
            candidate_ids=sorted(int(i) for i in water_tree.query(query)); candidate_counts.append(len(candidate_ids))
            local_water=_repair(unary_union([water_features[i] for i in candidate_ids])).intersection(query) if candidate_ids else GeometryCollection()
            local=[]
            for tri_id in sorted(int(i) for i in tri_tree.query(query)):
                vertices,magnitudes=triangles[tri_id]
                # Most authoritative soundings in a city bbox are inland.
                # Reject those triangles before performing the per-band clips;
                # this is exactly equivalent to clipping every band to water.
                if local_water.is_empty or not tri_geometries[tri_id].intersects(local_water):
                    continue
                for lower,upper,depth in _band_ranges(policy):
                    coords=_clip_triangle_band(vertices,magnitudes,lower,upper)
                    if len(coords)>=3:
                        geom=_repair(Polygon(coords)).intersection(local_water).intersection(core)
                        for poly in _polygons(geom): local.append((depth,poly))
            for depth,poly in local:
                features.append({"type":"Feature","properties":{"kind":"ocean_foundation","depth_min":_number(depth)},"geometry":mapping(poly)})
    # Chunks own closed-open grid rectangles; boundary line contacts do not
    # overlap by area.  Sorting gives deterministic independent merge order.
    features=sorted(features,key=lambda f:(-f["properties"]["depth_min"],json.dumps(f["geometry"],sort_keys=True,separators=(",",":"))))
    index=_build_index(features,bbox,policy.cell_size_degrees) if build_index else {}
    counters={"SOURCE_POINT_COUNT":len(samples),"SOURCE_POINTS_USED":len(positive),"NEGATIVE_SOURCE_POINT_COUNT":negative_count,"NEGATIVE_SOURCE_POINTS_EXCLUDED":negative_count,"REJECTED_UNSUPPORTED_TRIANGLE_COUNT":rejected,"FOUNDATION_FEATURE_COUNT":len(features),"PROCESSING_CHUNK_COUNT":len(candidate_counts),"TOTAL_PROCESSING_CHUNK_COUNT":math.ceil(width/policy.chunk_cells)*math.ceil(height/policy.chunk_cells),"MAX_WATER_CANDIDATES_PER_CHUNK":max(candidate_counts,default=0),"AVG_WATER_CANDIDATES_PER_CHUNK":sum(candidate_counts)/len(candidate_counts) if candidate_counts else 0}
    return BathymetryResult(tuple(features),index,counters)


def write_bathymetry_outputs(result: BathymetryResult, *, index_path: Path, foundations_path: Path) -> None:
    """Write deterministic gzip index and GeoJSON foundations."""
    validate_bathymetry_outputs(result.depth_index, result.foundations)
    index_path.parent.mkdir(parents=True, exist_ok=True); foundations_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
            stream.write(json.dumps(result.depth_index, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    foundations_path.write_text(json.dumps({"type": "FeatureCollection", "features": list(result.foundations)}, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")


def validate_bathymetry_outputs(index: Mapping, foundations: Sequence[Mapping]) -> None:
    required = {"schema_version", "cs", "bbox", "grid", "cells", "depths", "stats"}
    if not required <= set(index) or index.get("schema_version") != INDEX_SCHEMA_VERSION:
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    if index["cs"] <= 0 or len(index["bbox"]) != 4 or len(index["grid"]) != 2:
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    depths = index["depths"]
    for cell in index["cells"]:
        if not isinstance(cell, list) or len(cell) < 3 or not all(isinstance(i, int) for i in cell): raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
        if not (0 <= cell[0] < index["grid"][0] and 0 <= cell[1] < index["grid"][1]): raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
        if any(not 0 <= ref < len(depths) for ref in cell[2:]): raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    index_depths = {entry["d"] for entry in depths}
    feature_depths = set()
    geometries = []
    for feature in foundations:
        properties = feature.get("properties", {})
        if properties.get("kind") != "ocean_foundation" or not isinstance(properties.get("depth_min"), (int, float)) or properties["depth_min"] >= 0:
            raise ValueError("MALFORMED_OCEAN_FOUNDATIONS")
        geom = _repair(shape(feature.get("geometry")))
        if geom.is_empty: raise ValueError("MALFORMED_OCEAN_FOUNDATIONS")
        feature_depths.add(properties["depth_min"]); geometries.append(geom)
    if not index_depths <= feature_depths: raise ValueError("OCEAN_OUTPUT_DEPTH_DIVERGENCE")
    for index_a, geom_a in enumerate(geometries):
        for geom_b in geometries[index_a + 1:]:
            if geom_a.intersection(geom_b).area > 1e-14: raise ValueError("OVERLAPPING_OCEAN_FOUNDATION_BANDS")


def bathymetry_manifest_entry(*, receipt: BathymetrySourceReceipt, marine_mask: Mapping,
                              policy: BathymetryPolicy, index_path: Path, foundations_path: Path,
                              counters: Mapping, relative_to: Path | None = None) -> dict:
    """Portable manifest fragment; callers attach it to the Stage 1 manifest."""
    # Keep manifest construction on the same bounded-memory validation path as
    # streaming finalization; neither renderer array may be materialized here.
    index_receipt = validate_streamed_depth_index(index_path)
    foundation_receipt = validate_streamed_foundations(foundations_path)
    policy_data = {"bands_m": list(policy.bands_m), "interpolation": policy.interpolation, "support_edge_m": policy.support_edge_m, "fallback_depth_m": policy.fallback_depth_m, "cell_size_degrees": policy.cell_size_degrees}
    if marine_mask.get("semantic_validation") != "PASS" or not marine_mask.get("output", {}).get("sha256"):
        raise ValueError("PAIRED_MARINE_MASK_RECEIPT_REQUIRED")
    marine_entry = dict(marine_mask)
    if "source_receipt" not in marine_entry and isinstance(marine_entry.get("source"), Mapping):
        marine_entry["source_receipt"] = dict(marine_entry["source"])
    def portable(path: Path) -> str:
        value = path.relative_to(relative_to) if relative_to is not None else path
        if value.is_absolute() or ".." in value.parts:
            raise ValueError("PORTABLE_BATHYMETRY_ASSET_PATH_REQUIRED")
        return str(value)
    return {"schema_version": "stage01-bathymetry-manifest/v1", "source": {"receipt_id": receipt.receipt_id, "provider": receipt.provider, "dataset": receipt.dataset, "sha256": receipt.sha256, "depth_unit": receipt.depth_unit, "vertical_reference": receipt.vertical_reference}, "marine_mask": marine_entry, "policy": policy_data, "policy_sha256": _json_hash(policy_data), "outputs": {"ocean_depth_index": {"path": portable(index_path), "sha256": index_receipt["sha256"], "size_bytes": index_path.stat().st_size, "schema_version": index_receipt["schema_version"], "cell_count": index_receipt["cell_count"], "depth_count": index_receipt["depth_count"]}, "ocean_foundations": {"path": portable(foundations_path), "sha256": foundation_receipt["sha256"], "size_bytes": foundations_path.stat().st_size, "schema_version": "geojson-feature-collection/v1", "feature_count": foundation_receipt["feature_count"]}}, "counters": dict(sorted(counters.items())), "semantic_validation": "PASS"}


def _supported_triangles(samples: Sequence[BathymetrySample], support_edge_m: float):
    projector = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True).transform
    projected = [projector(sample.longitude, sample.latitude) for sample in samples]
    triangulation = Delaunay(projected)
    output = []; rejected = 0
    for simplex in triangulation.simplices:
        indices = tuple(int(index) for index in simplex); coords = [projected[index] for index in indices]
        if max(math.dist(a, b) for pos, a in enumerate(coords) for b in coords[pos + 1:]) > support_edge_m:
            rejected += 1; continue
        output.append(([(samples[index].longitude, samples[index].latitude) for index in indices], [samples[index].source_depth_m for index in indices]))
    return output, rejected


def _clip_triangle_band(vertices, values, lower: float, upper: float | None):
    items = list(zip(vertices, values))
    items = _clip_scalar(items, lower, keep_greater=True)
    if upper is not None:
        items = _clip_scalar(items, upper, keep_greater=False)
    return [item[0] for item in items]


def _clip_scalar(items, threshold: float, *, keep_greater: bool):
    if not items: return []
    output = []
    previous_point, previous_value = items[-1]
    previous_inside = previous_value >= threshold if keep_greater else previous_value < threshold
    for point, value in items:
        inside = value >= threshold if keep_greater else value < threshold
        if inside != previous_inside:
            ratio = (threshold - previous_value) / (value - previous_value)
            output.append(((previous_point[0] + ratio * (point[0] - previous_point[0]), previous_point[1] + ratio * (point[1] - previous_point[1])), threshold))
        if inside: output.append((point, value))
        previous_point, previous_value, previous_inside = point, value, inside
    return output


def _band_ranges(policy: BathymetryPolicy):
    previous = 0.0
    for index, limit in enumerate(policy.bands_m):
        yield previous, limit if index + 1 < len(policy.bands_m) else None, -limit
        previous = limit


def _non_overlapping(bands: Mapping[float, object]) -> dict[float, object]:
    result = {}; occupied = GeometryCollection()
    for depth in sorted(bands, reverse=True):  # -5, -10: shallow before deep
        geometry = _repair(bands[depth]).difference(occupied)
        result[depth] = _repair(geometry)
        occupied = _repair(unary_union([occupied, result[depth]]))
    return result


def _result_from_bands(bands, bbox, policy, source_count, used_count, negative_count, rejected, water):
    features = []
    for depth in sorted(bands, reverse=True):
        for polygon in _polygons(bands[depth]):
            features.append({"type": "Feature", "properties": {"kind": "ocean_foundation", "depth_min": _number(depth)}, "geometry": mapping(polygon)})
    index = _build_index(features, bbox, policy.cell_size_degrees)
    counters = {"SOURCE_POINT_COUNT": source_count, "SOURCE_POINTS_USED": used_count, "NEGATIVE_SOURCE_POINT_COUNT": negative_count, "NEGATIVE_SOURCE_POINTS_EXCLUDED": negative_count, "REJECTED_UNSUPPORTED_TRIANGLE_COUNT": rejected, "FOUNDATION_FEATURE_COUNT": len(features), "WATER_MASK_AREA_DEG2": water.area}
    return BathymetryResult(tuple(features), index, counters)


def _build_index(features: Sequence[Mapping], bbox, cell_size):
    west, south, east, north = bbox; step_x = cell_size / math.cos(math.radians((south + north) / 2)); step_y = cell_size
    width = math.ceil((east - west) / step_x); height = math.ceil((north - south) / step_y)
    # Feature-driven candidate cells avoid a renderer-cell scan over every
    # global foundation. Exact intersections remain the renderer contract.
    entries = []; refs_by_cell: dict[tuple[int, int], list[int]] = {}
    for feature in features:
        geometry = _repair(shape(feature["geometry"]))
        if geometry.is_empty: continue
        min_x,min_y,max_x,max_y=geometry.bounds
        lo_x=max(0,math.floor((min_x-west)/step_x)); hi_x=min(width-1,math.floor((max_x-west-1e-14)/step_x))
        lo_y=max(0,math.floor((min_y-south)/step_y)); hi_y=min(height-1,math.floor((max_y-south-1e-14)/step_y))
        for cx in range(lo_x,hi_x+1):
            for cy in range(lo_y,hi_y+1):
                cell=box(west+cx*step_x,south+cy*step_y,min(east,west+(cx+1)*step_x),min(north,south+(cy+1)*step_y))
                clipped=_repair(geometry.intersection(cell))
                for poly in _polygons(clipped):
                    refs_by_cell.setdefault((cx,cy),[]).append(len(entries)); entries.append(_depth_entry(poly,feature["properties"]["depth_min"]))
    cells=[[cx,cy,*refs_by_cell[(cx,cy)]] for cx,cy in sorted(refs_by_cell)]
    values = [entry["d"] for entry in entries]
    return {"schema_version": INDEX_SCHEMA_VERSION, "cs": cell_size, "bbox": list(bbox), "grid": [width, height], "cells": cells, "depths": entries, "stats": {"count": len(entries), "minDepth": min(values) if values else 0, "maxDepth": 0}}


def _depth_entry(poly, depth):
    exterior = [[round(x, 6), round(y, 6)] for x, y in poly.exterior.coords]
    holes = [[[round(x, 6), round(y, 6)] for x, y in ring.coords] for ring in poly.interiors]
    return {"b": [round(value, 6) for value in poly.bounds], "d": _number(depth), "p": [exterior, *holes]}


def stream_foundation_checkpoint(path: Path):
    """Yield GeoJSON checkpoint features through OGR; never json-load it."""
    with fiona.open(path) as source:
        for feature in source:
            geometry = feature.get("geometry"); props = dict(feature.get("properties") or {})
            if not geometry or props.get("kind") != "ocean_foundation" or not isinstance(props.get("depth_min"), (int, float)):
                raise ValueError("MALFORMED_FOUNDATION_CHECKPOINT")
            # Fiona returns a Geometry proxy, not a JSON-serializable mapping.
            # Normalize each streamed feature at the vector boundary while it is
            # still the sole foundation geometry retained by the finalizer.
            yield {"type": "Feature", "properties": props, "geometry": mapping(shape(geometry))}


def iter_checkpoint_cell_records(path: Path, *, bbox, cell_size):
    """Yield canonical geometry-bearing cell fragments for one checkpoint."""
    west,south,east,north=bbox; step_x=cell_size/math.cos(math.radians((south+north)/2)); step_y=cell_size
    width=math.ceil((east-west)/step_x); height=math.ceil((north-south)/step_y)
    for feature in stream_foundation_checkpoint(path):
        geometry=_repair(shape(feature["geometry"])); min_x,min_y,max_x,max_y=geometry.bounds
        for cx in range(max(0,math.floor((min_x-west)/step_x)),min(width-1,math.floor((max_x-west-1e-14)/step_x))+1):
            for cy in range(max(0,math.floor((min_y-south)/step_y)),min(height-1,math.floor((max_y-south-1e-14)/step_y))+1):
                clipped=_repair(geometry.intersection(box(west+cx*step_x,south+cy*step_y,min(east,west+(cx+1)*step_x),min(north,south+(cy+1)*step_y))))
                for poly in _polygons(clipped):
                    entry=_depth_entry(poly,feature["properties"]["depth_min"])
                    yield {"cell_key":[cx,cy],"depth_min":_number(feature["properties"]["depth_min"]),"geometry":entry,"geometry_hash":_json_hash(entry)}


def checkpoint_cell_records(path: Path, *, bbox, cell_size) -> list[dict]:
    """Compatibility helper; production finalizers must use the iterator."""
    return sorted(iter_checkpoint_cell_records(path,bbox=bbox,cell_size=cell_size),key=lambda r:(r["cell_key"],r["depth_min"],r["geometry_hash"]))


def write_sorted_cell_checkpoint(records, output: Path, *, spill_limit: int = 10000) -> dict:
    """Bounded external sort for geometry-bearing cell fragments."""
    if spill_limit < 1: raise ValueError("INVALID_BATHYMETRY_SPILL_LIMIT")
    output.parent.mkdir(parents=True, exist_ok=True); runs=[]; buffer=[]; count=0
    def flush():
        if not buffer: return
        buffer.sort(key=lambda r:(r["cell_key"][0],r["cell_key"][1],r["depth_min"],r["geometry_hash"]))
        handle=tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=output.parent,delete=False)
        with handle:
            for item in buffer: handle.write(json.dumps(item,sort_keys=True,separators=(",",":"))+"\n")
        runs.append(Path(handle.name)); buffer.clear()
    for record in records:
        validate_cell_record(record); buffer.append(record); count += 1
        if len(buffer) >= spill_limit: flush()
    flush()
    streams=[path.open(encoding="utf-8") for path in runs]; heap=[]
    def push(index):
        line=streams[index].readline()
        if line:
            item=json.loads(line); validate_cell_record(item); heapq.heappush(heap,((item["cell_key"][0],item["cell_key"][1],item["depth_min"],item["geometry_hash"]),index,item))
    for index in range(len(streams)): push(index)
    with output.open("w",encoding="utf-8") as target:
        while heap:
            _,index,item=heapq.heappop(heap); target.write(json.dumps(item,sort_keys=True,separators=(",",":"))+"\n"); push(index)
    for stream in streams: stream.close()
    for path in runs: path.unlink()
    return {"record_count":count,"spill_run_count":len(runs),"sha256":_sha256(output)}


def validate_cell_record(record: Mapping) -> None:
    if set(record) != {"cell_key","depth_min","geometry","geometry_hash"} or not isinstance(record["cell_key"],list) or len(record["cell_key"]) != 2 or not all(isinstance(x,int) and x >= 0 for x in record["cell_key"]): raise ValueError("MALFORMED_BATHYMETRY_CELL_RECORD")
    entry=record["geometry"]
    if not isinstance(record["depth_min"],(int,float)) or record["depth_min"] >= 0 or not isinstance(entry,Mapping) or entry.get("d") != record["depth_min"] or not isinstance(entry.get("b"),list) or not isinstance(entry.get("p"),list) or _json_hash(entry) != record["geometry_hash"]: raise ValueError("MALFORMED_BATHYMETRY_CELL_RECORD")


def validate_sorted_cell_checkpoint(path: Path, *, expected_sha256: str | None = None, expected_record_count: int | None = None) -> dict:
    """Streaming validator/receipt for a canonical geometry-bearing NDJSON file."""
    digest=_sha256(path)
    if expected_sha256 is not None and digest != expected_sha256: raise ValueError("BATHYMETRY_CHECKPOINT_SHA_MISMATCH")
    previous=None; count=0
    with path.open(encoding="utf-8") as stream:
        for number,line in enumerate(stream,1):
            if not line.endswith("\n") or not line.strip(): raise ValueError("MALFORMED_BATHYMETRY_CHECKPOINT")
            try: record=json.loads(line)
            except json.JSONDecodeError as exc: raise ValueError("MALFORMED_BATHYMETRY_CHECKPOINT") from exc
            validate_cell_record(record); key=(record["cell_key"][0],record["cell_key"][1],record["depth_min"],record["geometry_hash"])
            if previous is not None and key < previous: raise ValueError("UNSORTED_BATHYMETRY_CHECKPOINT")
            previous=key; count += 1
    if expected_record_count is not None and count != expected_record_count: raise ValueError("BATHYMETRY_CHECKPOINT_RECORD_COUNT_MISMATCH")
    return {"schema_version":"stage01-bathymetry-cell-checkpoint/v1","path":str(path),"sha256":digest,"record_count":count,"sort_valid":True,"schema_valid":True,"sort_order":"cell_x,cell_y,depth_min,geometry_hash"}


def validate_cell_checkpoint_receipt(receipt: Mapping) -> None:
    required={"schema_version","source_foundation_checkpoint","source_foundation_sha256","bathymetry_policy_hash","cell_record_schema","record_count","sha256","sort_order"}
    if not required <= set(receipt) or receipt.get("schema_version") != "stage01-bathymetry-cell-checkpoint/v1" or receipt.get("cell_record_schema") != "geometry-bearing-cell-record/v1" or receipt.get("sort_order") != "cell_x,cell_y,depth_min,geometry_hash" or not isinstance(receipt.get("record_count"),int) or receipt["record_count"] < 0 or any(not isinstance(receipt.get(key),str) or len(receipt[key]) != 64 for key in ("source_foundation_sha256","bathymetry_policy_hash","sha256")): raise ValueError("INVALID_BATHYMETRY_CHECKPOINT_RECEIPT")


def iter_merged_cell_groups(paths: Sequence[Path], *, counters: dict | None = None):
    """Heap merge sorted checkpoint streams; yield one canonical cell group."""
    streams=[path.open(encoding="utf-8") for path in sorted(paths,key=str)]; heap=[]; stats={"INPUT_RECORD_COUNT":0,"OUTPUT_RECORD_COUNT":0,"EXACT_DUPLICATE_COUNT":0,"SAME_DEPTH_DISTINCT_COUNT":0,"MULTI_DEPTH_CELL_COUNT":0}
    def push(index):
        line=streams[index].readline()
        if line:
            record=json.loads(line); validate_cell_record(record); heapq.heappush(heap,((record["cell_key"][0],record["cell_key"][1],record["depth_min"],record["geometry_hash"]),index,record))
    for index in range(len(streams)): push(index)
    try:
        while heap:
            cell=heap[0][0][:2]; group=[]
            while heap and heap[0][0][:2] == cell:
                _,index,record=heapq.heappop(heap); group.append(record); stats["INPUT_RECORD_COUNT"] += 1; push(index)
            kept=[]; seen=set()
            for record in sorted(group,key=lambda r:(r["depth_min"],r["geometry_hash"])):
                identity=(record["depth_min"],record["geometry_hash"],json.dumps(record["geometry"],sort_keys=True,separators=(",",":")))
                if identity in seen: stats["EXACT_DUPLICATE_COUNT"] += 1; continue
                seen.add(identity); kept.append(record)
            stats["OUTPUT_RECORD_COUNT"] += len(kept)
            if len({r["depth_min"] for r in kept}) > 1: stats["MULTI_DEPTH_CELL_COUNT"] += 1
            depth_counts = {}
            for record in kept:
                depth_counts[record["depth_min"]] = depth_counts.get(record["depth_min"], 0) + 1
            # A same-depth fragment is only redundant when its complete
            # canonical geometry is identical (handled above).  Count each
            # additional retained fragment so audit receipts cannot mistake
            # valid intra-band geometry for a scalar depth conflict.
            stats["SAME_DEPTH_DISTINCT_COUNT"] += sum(count - 1 for count in depth_counts.values() if count > 1)
            yield cell,tuple(kept)
    finally:
        for stream in streams: stream.close()
        if counters is not None: counters.update(stats)


def write_temp_depth_and_cell_streams(groups, *, depth_path: Path, cell_path: Path, policy_hash: str) -> dict:
    """Assign zero-based renderer depth refs in one pass over merged cells."""
    depth_path.parent.mkdir(parents=True,exist_ok=True); cell_path.parent.mkdir(parents=True,exist_ok=True)
    depth_count=cell_count=max_refs=multi_depth=0; previous=None
    with depth_path.open("w",encoding="utf-8") as depths, cell_path.open("w",encoding="utf-8") as cells:
        for key,records in groups:
            if previous is not None and key <= previous: raise ValueError("UNSORTED_MERGED_CELL_GROUP")
            previous=key; refs=[]
            for record in records:
                validate_cell_record(record); refs.append(depth_count); depths.write(json.dumps(record["geometry"],sort_keys=True,separators=(",",":"))+"\n"); depth_count += 1
            if not refs: raise ValueError("EMPTY_MERGED_CELL_GROUP")
            cells.write(json.dumps([key[0],key[1],*refs],separators=(",",":"))+"\n"); cell_count += 1; max_refs=max(max_refs,len(refs)); multi_depth += len({r["depth_min"] for r in records}) > 1
    depth_receipt={"schema_version":"stage01-bathymetry-depth-stream/v1","record_count":depth_count,"sha256":_sha256(depth_path),"depth_ref_base":0,"bathymetry_policy_hash":policy_hash}
    cell_receipt={"schema_version":"stage01-bathymetry-cell-stream/v1","record_count":cell_count,"sha256":_sha256(cell_path),"depth_ref_base":0,"final_depth_record_count":depth_count,"sort_order":"cell_x,cell_y"}
    validate_temp_depth_stream(depth_path,receipt=depth_receipt); validate_temp_cell_stream(cell_path,receipt=cell_receipt)
    return {"depth_receipt":depth_receipt,"cell_receipt":cell_receipt,"FINAL_CELL_COUNT":cell_count,"FINAL_DEPTH_ENTRY_COUNT":depth_count,"MAX_DEPTH_REFS_PER_CELL":max_refs,"MULTI_DEPTH_CELL_COUNT":multi_depth}


def validate_temp_depth_stream(path: Path, *, receipt: Mapping) -> None:
    if receipt.get("schema_version") != "stage01-bathymetry-depth-stream/v1" or receipt.get("depth_ref_base") != 0 or receipt.get("sha256") != _sha256(path): raise ValueError("INVALID_BATHYMETRY_DEPTH_STREAM_RECEIPT")
    count=0
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            entry=json.loads(line)
            if not isinstance(entry,Mapping) or not {"b","d","p"} <= set(entry) or not isinstance(entry["d"],(int,float)) or entry["d"] >= 0: raise ValueError("MALFORMED_BATHYMETRY_DEPTH_STREAM")
            count += 1
    if count != receipt.get("record_count"): raise ValueError("BATHYMETRY_DEPTH_STREAM_COUNT_MISMATCH")


def validate_temp_cell_stream(path: Path, *, receipt: Mapping) -> None:
    if receipt.get("schema_version") != "stage01-bathymetry-cell-stream/v1" or receipt.get("depth_ref_base") != 0 or receipt.get("sha256") != _sha256(path): raise ValueError("INVALID_BATHYMETRY_CELL_STREAM_RECEIPT")
    count=0; previous=None; limit=receipt.get("final_depth_record_count")
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row=json.loads(line)
            if not isinstance(row,list) or len(row)<3 or not all(isinstance(x,int) for x in row) or row[0]<0 or row[1]<0 or any(ref<0 or ref>=limit for ref in row[2:]): raise ValueError("MALFORMED_BATHYMETRY_CELL_STREAM")
            key=tuple(row[:2])
            if previous is not None and key <= previous: raise ValueError("UNSORTED_BATHYMETRY_CELL_STREAM")
            previous=key; count += 1
    if count != receipt.get("record_count"): raise ValueError("BATHYMETRY_CELL_STREAM_COUNT_MISMATCH")


def write_streamed_depth_index(*, cell_path: Path, depth_path: Path, cell_receipt: Mapping, depth_receipt: Mapping, bbox, cell_size: float, output: Path) -> dict:
    """Write the existing index schema without materializing cells/depths."""
    validate_temp_depth_stream(depth_path,receipt=depth_receipt); validate_temp_cell_stream(cell_path,receipt=cell_receipt)
    west,south,east,north=bbox; sx=cell_size/math.cos(math.radians((south+north)/2)); grid=[math.ceil((east-west)/sx),math.ceil((north-south)/cell_size)]
    temporary=output.with_suffix(output.suffix+".tmp")
    with temporary.open("wb") as raw:
        with gzip.GzipFile(filename="",mode="wb",fileobj=raw,mtime=0) as zipped:
            def write(value): zipped.write(value.encode("utf-8"))
            write('{"schema_version":"ocean-depth-index/v1","cs":'+json.dumps(cell_size,separators=(",",":"))+',"bbox":'+json.dumps(list(bbox),separators=(",",":"))+',"grid":'+json.dumps(grid,separators=(",",":"))+',"cells":[')
            first=True
            with cell_path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not first: write(',')
                    write(line.rstrip("\n")); first=False
            write('],"depths":['); first=True
            with depth_path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not first: write(',')
                    write(line.rstrip("\n")); first=False
            write('],"stats":{"count":'+str(depth_receipt["record_count"])+',"minDepth":0,"maxDepth":0}}')
    receipt=validate_streamed_depth_index(temporary,expected_cells=cell_receipt["record_count"],expected_depths=depth_receipt["record_count"])
    temporary.replace(output)
    return {**receipt, "path": str(output)}


def validate_streamed_depth_index(path: Path, *, expected_cells: int | None = None, expected_depths: int | None = None) -> dict:
    """Validate the final index without materializing its cells or depths.

    The index has a deliberately fixed field order so a small incremental JSON
    reader can validate the large arrays in bounded memory.  Cell references
    are checked against the final streamed depth count after both arrays have
    been consumed.
    """
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        reader = _IncrementalJSONReader(stream)
        reader.expect("{")
        values = {}
        cell_count = depth_count = 0
        max_ref = -1
        previous = None
        for position, field in enumerate(("schema_version", "cs", "bbox", "grid", "cells", "depths", "stats")):
            if reader.decode() != field:
                raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
            reader.expect(":")
            if field == "cells":
                for cell in reader.iter_array():
                    if (not isinstance(cell, list) or len(cell) < 3 or
                            any(not isinstance(value, int) for value in cell)):
                        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
                    key = tuple(cell[:2])
                    if key[0] < 0 or key[1] < 0 or (previous is not None and key <= previous):
                        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
                    if any(ref < 0 for ref in cell[2:]):
                        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
                    previous = key
                    max_ref = max(max_ref, *cell[2:])
                    cell_count += 1
            elif field == "depths":
                for entry in reader.iter_array():
                    _validate_renderer_depth_entry(entry)
                    depth_count += 1
            else:
                values[field] = reader.decode()
            if position < 6:
                reader.expect(",")
        reader.expect("}")
        reader.ensure_end()
    if values.get("schema_version") != INDEX_SCHEMA_VERSION:
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    if not isinstance(values.get("cs"), (int, float)) or not isinstance(values.get("bbox"), list) or not isinstance(values.get("grid"), list):
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    if not isinstance(values.get("stats"), Mapping) or values["stats"].get("count") != depth_count:
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    if expected_cells is not None and cell_count != expected_cells:
        raise ValueError("OCEAN_DEPTH_INDEX_CELL_COUNT_MISMATCH")
    if expected_depths is not None and depth_count != expected_depths:
        raise ValueError("OCEAN_DEPTH_INDEX_DEPTH_COUNT_MISMATCH")
    if max_ref >= depth_count:
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    return {"path":str(path),"sha256":_sha256(path),"cell_count":cell_count,"depth_count":depth_count,"schema_version":values["schema_version"],"valid":True}


class _IncrementalJSONReader:
    """Minimal bounded reader for the fixed ocean-depth-index JSON grammar."""

    def __init__(self, stream):
        self.stream = stream; self.buffer = ""; self.position = 0; self.eof = False
        self.decoder = json.JSONDecoder(); self._fill()

    def _fill(self):
        if self.position:
            self.buffer = self.buffer[self.position:]; self.position = 0
        chunk = self.stream.read(1 << 16)
        if chunk:
            self.buffer += chunk
        else:
            self.eof = True

    def _skip(self):
        while True:
            while self.position < len(self.buffer) and self.buffer[self.position].isspace(): self.position += 1
            if self.position < len(self.buffer) or self.eof: return
            self._fill()

    def _character(self):
        self._skip()
        if self.position >= len(self.buffer): raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
        return self.buffer[self.position]

    def expect(self, value):
        for character in value:
            if self._character() != character: raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
            self.position += 1

    def decode(self):
        while True:
            self._skip()
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.position)
                self.position = end
                return value
            except json.JSONDecodeError as exc:
                if self.eof: raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX") from exc
                self._fill()

    def iter_array(self):
        self.expect("["); first = True
        while True:
            if self._character() == "]":
                self.position += 1; return
            if not first: self.expect(",")
            yield self.decode(); first = False

    def ensure_end(self):
        self._skip()
        if self.position != len(self.buffer): raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")


def _validate_renderer_depth_entry(entry):
    if (not isinstance(entry, Mapping) or set(entry) != {"b", "d", "p"} or
            not isinstance(entry["d"], (int, float)) or not math.isfinite(entry["d"]) or entry["d"] >= 0 or
            not isinstance(entry["b"], list) or len(entry["b"]) != 4 or
            not all(isinstance(value, (int, float)) and math.isfinite(value) for value in entry["b"]) or
            not isinstance(entry["p"], list) or not entry["p"]):
        raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")
    for ring in entry["p"]:
        if not isinstance(ring, list) or len(ring) < 4 or any(not isinstance(point, list) or len(point) != 2 or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in point) for point in ring):
            raise ValueError("MALFORMED_OCEAN_DEPTH_INDEX")


def write_streamed_foundations(checkpoints: Sequence[Path], output: Path) -> dict:
    """Stream checkpoint features directly to a GeoJSON FeatureCollection."""
    temporary=output.with_suffix(output.suffix+".tmp"); count=0
    with temporary.open("w",encoding="utf-8") as target:
        target.write('{"type":"FeatureCollection","features":['); first=True
        for checkpoint in sorted(checkpoints,key=str):
            for feature in stream_foundation_checkpoint(checkpoint):
                if not first: target.write(',')
                target.write(json.dumps(feature,sort_keys=True,separators=(",",":"))); first=False; count += 1
        target.write(']}')
    receipt = validate_streamed_foundations(temporary, expected_feature_count=count)
    temporary.replace(output)
    return {**receipt, "path": str(output)}


def validate_streamed_foundations(path: Path, *, expected_feature_count: int | None = None) -> dict:
    """Stream-validate renderer foundations without constructing a feature list."""
    count = 0
    with fiona.open(path) as source:
        for feature in source:
            geometry = feature.get("geometry")
            properties = feature.get("properties") or {}
            depth = properties.get("depth_min")
            if not geometry or not isinstance(depth, (int, float)) or not math.isfinite(depth) or depth >= 0:
                raise ValueError("MALFORMED_OCEAN_FOUNDATIONS")
            parsed = shape(geometry)
            if parsed.is_empty or not parsed.is_valid:
                raise ValueError("MALFORMED_OCEAN_FOUNDATIONS")
            count += 1
    if expected_feature_count is not None and count != expected_feature_count:
        raise ValueError("FOUNDATION_STREAM_COUNT_MISMATCH")
    return {"path": str(path), "sha256": _sha256(path), "feature_count": count, "valid": True}


def _water_geometry(value):
    if isinstance(value, Mapping) and value.get("type") == "FeatureCollection": return unary_union([shape(item["geometry"]) for item in value.get("features", []) if item.get("geometry")])
    if isinstance(value, Mapping) and value.get("type") == "Feature": return shape(value["geometry"])
    if isinstance(value, Mapping): return shape(value)
    return unary_union([shape(item["geometry"] if item.get("type") == "Feature" else item) for item in value])

def _water_features(value):
    if isinstance(value, Mapping) and value.get("type")=="FeatureCollection": raw=[item["geometry"] for item in value.get("features",[]) if item.get("geometry")]
    elif isinstance(value, Mapping) and value.get("type")=="Feature": raw=[value["geometry"]]
    elif isinstance(value, Mapping): raw=[value]
    else: raw=[item["geometry"] if item.get("type")=="Feature" else item for item in value]
    return [_repair(shape(item)) for item in raw if not _repair(shape(item)).is_empty]


def _repair(geometry):
    if geometry.is_empty: return geometry
    return geometry if geometry.is_valid else geometry.buffer(0)


def _polygons(geometry):
    if geometry.is_empty: return ()
    if geometry.geom_type == "Polygon": return (geometry,)
    if geometry.geom_type == "MultiPolygon": return tuple(geometry.geoms)
    if geometry.geom_type == "GeometryCollection": return tuple(poly for child in geometry.geoms for poly in _polygons(child))
    return ()


def _number(value): return int(value) if float(value).is_integer() else float(value)
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""): digest.update(chunk)
    return digest.hexdigest()
def _json_hash(value) -> str: return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
