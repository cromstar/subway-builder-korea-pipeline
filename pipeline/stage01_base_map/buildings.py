"""Portable Stage 1 source adapters before cross-source building integration.

The adapters deliberately stop at source-normalized records.  They do not
match, deduplicate, enrich, or combine public and OSM buildings; those are
P0-A3 responsibilities.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .geospatial import repair_polygonal_geometry


NORMALIZED_CRS = "EPSG:4326"
OSM_ROLE = "OSM_PBF"
PUBLIC_ROLE = "PUBLIC_BUILDINGS"
BBox = tuple[float, float, float, float]
CoordinateTransformer = Callable[[float, float, str, str], tuple[float, float]]
GeometryRepair = Callable[[dict[str, Any]], dict[str, Any] | None]


@dataclass(frozen=True)
class SourceReceipt:
    """A profile-declared source identity; raw source bytes remain external."""

    role: str
    receipt_id: str
    source_crs: str
    path_template: str | None = None
    parser_options: Mapping[str, Any] | None = None

    @classmethod
    def from_declaration(cls, declaration: Mapping[str, Any]) -> "SourceReceipt":
        return cls(
            role=str(declaration["role"]),
            receipt_id=str(declaration["receipt_id"]),
            source_crs=str(declaration["source_crs"]),
            path_template=declaration.get("path_template"),
            parser_options=declaration.get("parser_options"),
        )


@dataclass(frozen=True)
class NormalizedBuilding:
    """One source feature normalized for P0-A3 matching and attribute policy."""

    normalized_id: str
    source_kind: str
    source_receipt_id: str
    source_feature_id: str
    source_crs: str
    normalized_crs: str
    geometry: dict[str, Any]
    raw_height: Any
    raw_levels: Any
    raw_building_type: Any
    raw_name: Any
    source_attributes: dict[str, Any]
    lineage: dict[str, str]
    geometry_status: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AdapterResult:
    records: tuple[NormalizedBuilding, ...]
    metrics: dict[str, int | str]


def write_normalized_ndjson(result: AdapterResult, destination: Path) -> dict[str, int | str]:
    """Write sorted normalized records to an external work artifact deterministically.

    The destination is caller-selected (normally under the external data-root
    work area). This function never chooses a city path or writes into Git.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as stream:
        for record in result.records:
            stream.write(json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    return {"format": "stage01-normalized-buildings-ndjson/v1", "record_count": len(result.records), "path": str(destination)}


def source_receipt_from_profile(profile: Mapping[str, Any], source_name: str) -> SourceReceipt:
    """Resolve one already-validated Stage 1 source declaration from a profile."""
    declaration = profile.get("production_build", {}).get("building_sources", {}).get(source_name)
    if not isinstance(declaration, Mapping):
        raise ValueError(f"building source declaration missing: {source_name}")
    return SourceReceipt.from_declaration(declaration)


def resolve_source_path(source: SourceReceipt, data_root: Path) -> Path:
    """Expand only the approved external-data-root template; never fall back locally."""
    if not source.path_template or not source.path_template.startswith("${SUBWAY_BUILDER_DATA}/"):
        raise ValueError("source receipt has no portable ${SUBWAY_BUILDER_DATA}/ path template")
    return data_root / source.path_template.removeprefix("${SUBWAY_BUILDER_DATA}/")


def normalize_osm_buildings(
    features: Iterable[Mapping[str, Any]], *, source: SourceReceipt, bbox: BBox,
    transform: CoordinateTransformer | None = None, geometry_repair: GeometryRepair | None = None,
) -> AdapterResult:
    """Extract OSM-tagged building features into stable, WGS84 normalized records."""
    if source.role != OSM_ROLE:
        raise ValueError(f"OSM adapter requires {OSM_ROLE} receipt")
    _validate_source_crs(source, transform)
    return _normalize_features(
        features, source=source, bbox=bbox, source_kind="OSM", require_building_tag=True,
        field_map={"height": "height", "levels": ("building:levels", "levels"), "type": "building", "name": "name"},
        transform=transform, geometry_repair=geometry_repair,
    )


def iter_normalized_osm_buildings(
    features: Iterable[Mapping[str, Any]], *, source: SourceReceipt, bbox: BBox,
    transform: CoordinateTransformer | None = None, geometry_repair: GeometryRepair | None = None,
) -> Iterable[NormalizedBuilding]:
    """Yield OSM normalized records without retaining a city-wide tuple.

    The normalizer remains the single source of validation semantics.  A
    one-feature adapter invocation deliberately trades a small amount of CPU
    for bounded source composition memory in the production public-primary
    strategy; no feature is silently skipped beyond established normalization
    rejection rules.
    """
    if source.role != OSM_ROLE:
        raise ValueError(f"OSM adapter requires {OSM_ROLE} receipt")
    _validate_source_crs(source, transform)
    for feature in features:
        result = _normalize_features(
            (feature,), source=source, bbox=bbox, source_kind="OSM", require_building_tag=True,
            field_map={"height": "height", "levels": ("building:levels", "levels"), "type": "building", "name": "name"},
            transform=transform, geometry_repair=geometry_repair,
        )
        yield from result.records


def normalize_public_buildings(
    features: Iterable[Mapping[str, Any]], *, source: SourceReceipt, bbox: BBox,
    transform: CoordinateTransformer | None = None, geometry_repair: GeometryRepair | None = None,
) -> AdapterResult:
    """Normalize raw public-building features without dissolve, matching, or merge.

    The field mapping preserves the MOLIT RC2 source columns used by the TAE
    legacy script: A8 (use code), A9 (use name), A16 (height), A24 (name), and
    A26 (ground levels).  Alternate explicit public_* aliases are accepted for
    source adapters that have already named their source columns.
    """
    if source.role != PUBLIC_ROLE:
        raise ValueError(f"public adapter requires {PUBLIC_ROLE} receipt")
    _validate_source_crs(source, transform)
    return _normalize_features(
        features, source=source, bbox=bbox, source_kind="PUBLIC", require_building_tag=False,
        field_map={"height": ("A16", "public_height"), "levels": ("A26", "public_levels"),
                   "type": ("A8", "public_use_code"), "name": ("A24", "public_name")},
        transform=transform, geometry_repair=geometry_repair,
    )


def iter_normalized_public_buildings(
    features: Iterable[Mapping[str, Any]], *, source: SourceReceipt, bbox: BBox,
    transform: CoordinateTransformer | None = None, geometry_repair: GeometryRepair | None = None,
) -> Iterable[NormalizedBuilding]:
    """Yield validated public records without first constructing an AdapterResult tuple."""
    if source.role != PUBLIC_ROLE:
        raise ValueError(f"public adapter requires {PUBLIC_ROLE} receipt")
    _validate_source_crs(source, transform)
    for feature in features:
        result = _normalize_features(
            (feature,), source=source, bbox=bbox, source_kind="PUBLIC", require_building_tag=False,
            field_map={"height": ("A16", "public_height"), "levels": ("A26", "public_levels"),
                       "type": ("A8", "public_use_code"), "name": ("A24", "public_name")},
            transform=transform, geometry_repair=geometry_repair,
        )
        yield from result.records


def load_public_shapefile_zip(source: Path, *, receipt: SourceReceipt, bbox: BBox) -> Iterable[dict[str, Any]]:
    """Read an explicitly selected public-building shapefile from a ZIP.

    This is deliberately source-format driven: a receipt must declare the
    selected ``member``; archives with multiple layers never choose one by
    accident.  GeoPandas is a production GIS runtime dependency, loaded only
    when this adapter is selected.
    """
    if receipt.role != PUBLIC_ROLE:
        raise ValueError(f"public adapter requires {PUBLIC_ROLE} receipt")
    options = receipt.parser_options or {}
    member = options.get("member")
    if not isinstance(member, str) or not member.lower().endswith(".shp") or member.startswith(("/", "\\")) or ".." in member.split("/"):
        raise ValueError("PUBLIC_SHAPEFILE_MEMBER_REQUIRED")
    def iterator() -> Iterable[dict[str, Any]]:
        try:
            archive = zipfile.ZipFile(source)
        except zipfile.BadZipFile as error:
            raise ValueError("INVALID_PUBLIC_SHAPEFILE_ARCHIVE") from error
        with archive:
            names = set(archive.namelist()); stem = member[:-4]
            required = [stem + suffix for suffix in (".shp", ".shx", ".dbf")]
            if not all(name in names for name in required):
                raise ValueError("PUBLIC_SHAPEFILE_SIDECAR_MISSING")
            native_bbox = bbox
            if receipt.source_crs != NORMALIZED_CRS:
                try:
                    from pyproj import Transformer
                except ImportError as error:
                    raise RuntimeError("STAGE1_GEOSPATIAL_RUNTIME_REQUIRED") from error
                transformer = Transformer.from_crs(NORMALIZED_CRS, receipt.source_crs, always_xy=True)
                points = [transformer.transform(x, y) for x in (bbox[0], bbox[2]) for y in (bbox[1], bbox[3])]
                native_bbox = (min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points))
            try:
                import fiona
            except ImportError as error:
                raise RuntimeError("STAGE1_GEOSPATIAL_RUNTIME_REQUIRED") from error
            archive_uri = f"zip://{source}!{member}"
            required_fields = ("A1", "A8", "A16", "A24", "A26")
            with fiona.open(archive_uri, include_fields=required_fields) as layer:
                if not layer.crs: raise ValueError("PUBLIC_SHAPEFILE_CRS_MISSING")
                for feature in layer.filter(bbox=native_bbox):
                    geometry = feature.get("geometry")
                    if geometry is None: continue
                    properties = feature.get("properties") or {}
                    yield {"type": "Feature", "id": str(feature.get("id", "")),
                           "properties": {name: properties.get(name) for name in required_fields if name in properties},
                           "geometry": geometry}
    return iterator()


def _normalize_features(
    features: Iterable[Mapping[str, Any]], *, source: SourceReceipt, bbox: BBox,
    source_kind: str, require_building_tag: bool, field_map: Mapping[str, Any],
    transform: CoordinateTransformer | None, geometry_repair: GeometryRepair | None,
) -> AdapterResult:
    _validate_bbox(bbox)
    accepted: list[NormalizedBuilding] = []
    seen_source_ids: set[str] = set()
    input_count = excluded_non_building = excluded_bbox = invalid_geometry = 0
    for index, feature in enumerate(features):
        input_count += 1
        properties = _properties(feature)
        if require_building_tag and not _has_building_tag(properties):
            excluded_non_building += 1
            continue
        source_feature_id = _source_feature_id(feature, properties, index)
        if source_feature_id in seen_source_ids:
            raise ValueError(f"duplicate source feature ID in {source_kind}: {source_feature_id}")
        seen_source_ids.add(source_feature_id)
        try:
            geometry, geometry_status = _normalize_geometry(
                feature.get("geometry"), source.source_crs, transform, geometry_repair
            )
        except ValueError:
            invalid_geometry += 1
            continue
        if not _intersects_bbox(geometry, bbox):
            excluded_bbox += 1
            continue
        accepted.append(NormalizedBuilding(
            normalized_id=f"{source_kind.lower()}:{source.receipt_id}:{source_feature_id}",
            source_kind=source_kind,
            source_receipt_id=source.receipt_id,
            source_feature_id=source_feature_id,
            source_crs=source.source_crs,
            normalized_crs=NORMALIZED_CRS,
            geometry=geometry,
            raw_height=_first(properties, field_map["height"]),
            raw_levels=_first(properties, field_map["levels"]),
            raw_building_type=_first(properties, field_map["type"]),
            raw_name=_first(properties, field_map["name"]),
            source_attributes=dict(properties),
            lineage={"source_kind": source_kind, "source_receipt_id": source.receipt_id,
                     "source_feature_id": source_feature_id, "normalization": "P0A2_SOURCE_NORMALIZATION"},
            geometry_status=geometry_status,
        ))
    accepted.sort(key=lambda record: record.normalized_id)
    return AdapterResult(tuple(accepted), {
        "source_kind": source_kind, "input_features": input_count, "accepted_features": len(accepted),
        "excluded_non_building": excluded_non_building, "excluded_bbox": excluded_bbox,
        "invalid_geometry": invalid_geometry, "cross_source_matching": "NOT_EXECUTED",
        "cross_source_deduplication": "NOT_EXECUTED",
    })


def _validate_source_crs(source: SourceReceipt, transform: CoordinateTransformer | None) -> None:
    if not source.source_crs.startswith("EPSG:"):
        raise ValueError("source CRS must be an EPSG identifier")
    if source.source_crs != NORMALIZED_CRS and transform is None:
        raise ValueError(f"CRS transform required: {source.source_crs} -> {NORMALIZED_CRS}")


def _properties(feature: Mapping[str, Any]) -> Mapping[str, Any]:
    properties = feature.get("properties", {})
    if not isinstance(properties, Mapping):
        raise ValueError("feature properties must be an object")
    return properties


def _source_feature_id(feature: Mapping[str, Any], properties: Mapping[str, Any], index: int) -> str:
    for value in (properties.get("source_feature_id"), properties.get("@id"), properties.get("A0"), feature.get("id")):
        if value is not None and str(value).strip():
            return str(value)
    return f"feature-{index:012d}"


def _has_building_tag(properties: Mapping[str, Any]) -> bool:
    value = properties.get("building")
    return value is not None and str(value).strip().lower() not in {"", "no", "false", "0"}


def _first(properties: Mapping[str, Any], names: str | tuple[str, ...]) -> Any:
    if isinstance(names, str):
        names = (names,)
    for name in names:
        value = properties.get(name)
        if value is not None and str(value).strip() not in {"", "nan", "None"}:
            return value
    return None


def _validate_bbox(bbox: BBox) -> None:
    if len(bbox) != 4 or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise ValueError("bbox must be west, south, east, north")


def _normalize_geometry(geometry: Any, source_crs: str, transform: CoordinateTransformer | None,
                        geometry_repair: GeometryRepair | None) -> tuple[dict[str, Any], str]:
    if not isinstance(geometry, Mapping) or geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        raise ValueError("building geometry must be a Polygon or MultiPolygon")
    converted = {"type": geometry["type"], "coordinates": _transform_coordinates(geometry.get("coordinates"), source_crs, transform)}
    if not _is_polygonal_coordinates(converted):
        if geometry_repair is None:
            raise ValueError("invalid polygonal geometry; supply approved repair adapter")
        repaired = geometry_repair(converted)
        if not isinstance(repaired, Mapping) or not _is_polygonal_coordinates(repaired):
            raise ValueError("geometry repair did not return valid polygonal geometry")
        return dict(repaired), "REPAIRED_BY_APPROVED_ADAPTER"
    # Ring closure alone is not OGC validity.  Reuse the deterministic
    # buffer(0) policy already established by the generic marine/bathymetry
    # geometry adapters so self-intersections cannot reach final Stage 1
    # building/foundation/allocation streams unnoticed.
    repaired = repair_polygonal_geometry(converted)
    return repaired.geometry, (
        "REPAIRED_BY_EXISTING_GENERIC_POLICY"
        if repaired.repair_method != "NO_REPAIR_REQUIRED"
        else "VALIDATED_NO_REPAIR"
    )


def _transform_coordinates(value: Any, source_crs: str, transform: CoordinateTransformer | None) -> Any:
    if isinstance(value, (list, tuple)) and value and isinstance(value[0], (int, float)):
        if len(value) < 2:
            raise ValueError("coordinate needs x and y")
        x, y = float(value[0]), float(value[1])
        if source_crs != NORMALIZED_CRS:
            if transform is None:
                raise ValueError(f"CRS transform required: {source_crs} -> {NORMALIZED_CRS}")
            x, y = transform(x, y, source_crs, NORMALIZED_CRS)
        return [x, y] + list(value[2:])
    if not isinstance(value, (list, tuple)):
        raise ValueError("geometry coordinates missing")
    return [_transform_coordinates(item, source_crs, transform) for item in value]


def _is_polygonal_coordinates(geometry: Mapping[str, Any]) -> bool:
    def valid_ring(ring: Any) -> bool:
        return isinstance(ring, list) and len(ring) >= 4 and ring[0][:2] == ring[-1][:2]
    coordinates = geometry.get("coordinates")
    if geometry.get("type") == "Polygon":
        return isinstance(coordinates, list) and bool(coordinates) and all(valid_ring(ring) for ring in coordinates)
    return isinstance(coordinates, list) and bool(coordinates) and all(
        isinstance(polygon, list) and polygon and all(valid_ring(ring) for ring in polygon) for polygon in coordinates
    )


def _intersects_bbox(geometry: Mapping[str, Any], bbox: BBox) -> bool:
    points = list(_points(geometry["coordinates"]))
    if not points:
        return False
    west, south, east, north = bbox
    min_x, min_y = min(x for x, _ in points), min(y for _, y in points)
    max_x, max_y = max(x for x, _ in points), max(y for _, y in points)
    return not (max_x < west or min_x > east or max_y < south or min_y > north)


def _points(value: Any):
    if isinstance(value, list) and value and isinstance(value[0], (int, float)):
        yield float(value[0]), float(value[1])
    elif isinstance(value, list):
        for child in value:
            yield from _points(child)
