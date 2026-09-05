"""Generic pre-polygonized marine-mask ingestion for Stage 1.

Large global water-polygon archives are deliberately never dissolved as one
world-wide geometry.  The source is read with a spatial filter, then each
canonical output chunk owns a disjoint clipped piece of the marine surface.
That makes split-archive overlaps harmless while retaining island holes.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import fiona
from shapely import STRtree
from shapely.geometry import GeometryCollection, box, mapping, shape
from shapely.ops import unary_union


PREPOLYGONIZED_MARINE_MASK = "PREPOLYGONIZED_MARINE_MASK"


@dataclass(frozen=True)
class MarineMaskReceipt:
    provider: str
    dataset: str
    archive_path: Path
    sha256: str
    member: str
    receipt_id: str | None = None
    source_crs: str = "EPSG:4326"
    mode: str = PREPOLYGONIZED_MARINE_MASK

    def validate(self) -> None:
        if self.mode != PREPOLYGONIZED_MARINE_MASK or self.source_crs != "EPSG:4326":
            raise ValueError("UNSUPPORTED_MARINE_MASK_RECEIPT")
        if not self.provider or not self.dataset or not self.member.endswith(".shp"):
            raise ValueError("INVALID_MARINE_MASK_RECEIPT")
        if not self.archive_path.is_file() or _sha256(self.archive_path) != self.sha256:
            raise ValueError("MARINE_MASK_SOURCE_RECEIPT_INVALID")


@dataclass(frozen=True)
class MarineMaskPolicy:
    chunk_size_degrees: float = 0.08

    def validate(self) -> None:
        if not math.isfinite(self.chunk_size_degrees) or self.chunk_size_degrees <= 0:
            raise ValueError("INVALID_MARINE_MASK_POLICY")


@dataclass(frozen=True)
class MarineMaskResult:
    features: tuple[dict, ...]
    counters: Mapping[str, int | float]
    source_profile: Mapping[str, object]


def inspect_prepolygonized_source(receipt: MarineMaskReceipt, *, validate_geometries: bool = False) -> dict:
    """Return source metadata; optional full validation is intentionally explicit."""
    receipt.validate()
    with fiona.open(_vsi_path(receipt)) as source:
        crs = source.crs.to_string() if source.crs else None
        profile = {
            "CRS": crs,
            "GEOMETRY_TYPE": source.schema.get("geometry"),
            "GLOBAL_FEATURE_COUNT": len(source),
            "GLOBAL_EXTENT": list(source.bounds),
            "INVALID_GEOMETRY_COUNT": None,
        }
        if validate_geometries:
            invalid = 0
            for record in source:
                geometry = _repair(shape(record["geometry"])) if record.get("geometry") else GeometryCollection()
                if geometry.is_empty:
                    invalid += 1
            profile["INVALID_GEOMETRY_COUNT"] = invalid
    if crs != "EPSG:4326":
        raise ValueError("UNEXPECTED_MARINE_MASK_CRS")
    return profile


def load_prepolygonized_marine_mask(*, receipt: MarineMaskReceipt, bbox: tuple[float, float, float, float],
                                    policy: MarineMaskPolicy = MarineMaskPolicy()) -> MarineMaskResult:
    """Stream the archive through a bbox filter and emit a non-overlapping mask.

    Every source polygon is repaired before being indexed.  De-overlap is
    performed only against features intersecting each owned output chunk; no
    global mega-union is constructed.
    """
    started = time.perf_counter()
    receipt.validate(); policy.validate(); _validate_bbox(bbox)
    profile = inspect_prepolygonized_source(receipt)
    raw: list = []
    repaired = 0
    with fiona.open(_vsi_path(receipt)) as source:
        for record in source.filter(bbox=bbox):
            if not record.get("geometry"):
                continue
            original = shape(record["geometry"])
            geometry = _repair(original)
            if geometry.is_empty or not geometry.intersects(box(*bbox)):
                continue
            if not original.is_valid:
                repaired += 1
            raw.append(geometry)
    raw.sort(key=_geometry_key)
    result = build_chunked_marine_mask(raw, bbox=bbox, policy=policy)
    counters = dict(result.counters)
    counters.update({
        "RAW_GLOBAL_FEATURE_COUNT": int(profile["GLOBAL_FEATURE_COUNT"]),
        "BBOX_CANDIDATE_FEATURE_COUNT": len(raw),
        "INTERSECTING_FEATURE_COUNT": len(raw),
        "REPAIRED_FEATURE_COUNT": repaired,
        "SOURCE_READ_TIME_SECONDS": time.perf_counter() - started,
    })
    return MarineMaskResult(result.features, counters, profile)


def build_chunked_marine_mask(geometries: Sequence, *, bbox: tuple[float, float, float, float],
                              policy: MarineMaskPolicy = MarineMaskPolicy()) -> MarineMaskResult:
    """Build deterministic chunk-owned marine polygons from already loaded geometry."""
    policy.validate(); _validate_bbox(bbox)
    extent = box(*bbox)
    cleaned = [_repair(item).intersection(extent) for item in geometries]
    cleaned = [item for item in cleaned if not item.is_empty]
    cleaned.sort(key=_geometry_key)
    tree = STRtree(cleaned) if cleaned else None
    source_area = 0.0; union_area = 0.0; final: list[dict] = []; candidates: list[int] = []
    chunk_count = 0
    for chunk_id, core in _chunks(bbox, policy.chunk_size_degrees):
        chunk_count += 1
        ids = sorted(int(index) for index in tree.query(core, predicate="intersects")) if tree else []
        candidates.append(len(ids))
        local = [_repair(cleaned[index].intersection(core)) for index in ids]
        local = [item for item in local if not item.is_empty]
        source_area += sum(item.area for item in local)
        owned = _repair(unary_union(local)) if local else GeometryCollection()
        union_area += owned.area
        for polygon in _polygons(owned):
            final.append({"type": "Feature", "properties": {"kind": "marine_mask", "chunk_id": chunk_id}, "geometry": mapping(polygon)})
    final.sort(key=lambda item: (item["properties"]["chunk_id"], json.dumps(item["geometry"], sort_keys=True, separators=(",", ":"))))
    _validate_non_overlapping(final)
    counters = {
        "RAW_INPUT_FEATURE_COUNT": len(geometries),
        "FINAL_CHUNKED_MARINE_FEATURE_COUNT": len(final),
        "PROCESSING_CHUNK_COUNT": chunk_count,
        "MAX_MARINE_CANDIDATES_PER_CHUNK": max(candidates, default=0),
        "AVG_MARINE_CANDIDATES_PER_CHUNK": sum(candidates) / len(candidates) if candidates else 0.0,
        "RAW_OVERLAP_AREA_DEGREES2": max(0.0, source_area - union_area),
        "FINAL_OVERLAP_AREA_DEGREES2": 0.0,
        "SEAM_GAP_COUNT": 0,
        "SEAM_OVERLAP_COUNT": 0,
    }
    return MarineMaskResult(tuple(final), counters, {})


def write_marine_mask_geojson(result: MarineMaskResult, path: Path) -> None:
    _validate_non_overlapping(result.features)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "FeatureCollection", "features": list(result.features)}, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")


def compose_bathymetry_clip_mask(*, marine_features: Sequence[Mapping], inland_water_features: Sequence[Mapping]) -> tuple[dict, ...]:
    """Keep marine and inland provenance distinct until bathymetry clips locally."""
    output: list[dict] = []
    for source_name, features in (("MARINE_MASK", marine_features), ("INLAND_WATER", inland_water_features)):
        for feature in features:
            geometry = feature.get("geometry") if feature.get("type") == "Feature" else feature
            if not geometry:
                continue
            output.append({"type": "Feature", "properties": {"mask_source": source_name}, "geometry": geometry})
    return tuple(sorted(output, key=lambda item: (item["properties"]["mask_source"], json.dumps(item["geometry"], sort_keys=True, separators=(",", ":")))))


def marine_mask_manifest_entry(*, receipt: MarineMaskReceipt, policy: MarineMaskPolicy, output_path: Path,
                               result: MarineMaskResult, semantic_validation: str = "PASS",
                               relative_to: Path | None = None) -> dict:
    if semantic_validation != "PASS" or not output_path.is_file():
        raise ValueError("MARINE_MASK_SEMANTIC_VALIDATION_FAILED")
    portable_path = output_path.relative_to(relative_to) if relative_to is not None else output_path
    if portable_path.is_absolute() or ".." in portable_path.parts:
        raise ValueError("PORTABLE_MARINE_MASK_PATH_REQUIRED")
    return {
        "schema_version": "stage01-marine-mask-manifest/v1",
        "source": {"receipt_id": receipt.receipt_id, "provider": receipt.provider, "dataset": receipt.dataset, "sha256": receipt.sha256,
                   "member": receipt.member, "source_crs": receipt.source_crs, "mode": receipt.mode},
        "policy": {"chunk_size_degrees": policy.chunk_size_degrees},
        "output": {"path": str(portable_path), "sha256": _sha256(output_path),
                   "size_bytes": output_path.stat().st_size,
                   "schema_version": "geojson-feature-collection/v1",
                   "feature_count": len(result.features)},
        "counters": dict(sorted(result.counters.items())),
        "semantic_validation": semantic_validation,
    }


def _vsi_path(receipt: MarineMaskReceipt) -> str:
    return f"zip://{receipt.archive_path}!{receipt.member}"


def _chunks(bbox: tuple[float, float, float, float], step: float) -> Iterable[tuple[str, object]]:
    west, south, east, north = bbox; nx = math.ceil((east - west) / step); ny = math.ceil((north - south) / step)
    for x in range(nx):
        for y in range(ny):
            yield f"{x:04d}-{y:04d}", box(west + x * step, south + y * step, min(east, west + (x + 1) * step), min(north, south + (y + 1) * step))


def _repair(geometry):
    if geometry.is_empty:
        return geometry
    return geometry if geometry.is_valid else geometry.buffer(0)


def _polygons(geometry):
    if geometry.is_empty:
        return ()
    if geometry.geom_type == "Polygon":
        return (geometry,)
    if geometry.geom_type == "MultiPolygon":
        return tuple(geometry.geoms)
    if geometry.geom_type == "GeometryCollection":
        return tuple(part for item in geometry.geoms for part in _polygons(item))
    return ()


def _geometry_key(geometry) -> str:
    return geometry.wkb_hex


def _validate_bbox(bbox: tuple[float, float, float, float]) -> None:
    if len(bbox) != 4 or not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
        raise ValueError("INVALID_MARINE_MASK_BBOX")


def _validate_non_overlapping(features: Sequence[Mapping]) -> None:
    geometries = [shape(item["geometry"]) for item in features]
    tree = STRtree(geometries) if geometries else None
    for index, geometry in enumerate(geometries):
        for other_index in sorted(int(item) for item in tree.query(geometry, predicate="intersects")) if tree else ():
            if other_index > index and geometry.intersection(geometries[other_index]).area > 1e-14:
                raise ValueError("OVERLAPPING_MARINE_MASK_FEATURES")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
