"""Typed raw-source adapters and reconciliation for Stage 2.

This module stops at normalized source records.  It never scales marginals,
filters external O/D flows, balances O/D, allocates buildings, or routes.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .contracts import Stage2SourceType, TypedSourceReceipt, resolve_receipt, validate_typed_receipt, verify_receipt_hash


class Stage2SourceSchemaError(ValueError):
    pass


class Stage2ReconciliationError(ValueError):
    pass


@dataclass(frozen=True)
class GridValueRecord:
    grid_id: str
    value: int
    metric: str
    source_receipt_id: str
    source_lineage: str


@dataclass(frozen=True)
class BoundaryRecord:
    feature_id: str
    geometry: object
    source_crs: str
    longitude: float | None = None
    latitude: float | None = None
    zone_name: str | None = None
    source_receipt_id: str = ""


@dataclass(frozen=True)
class ZoneCentroidRecord:
    """An official, ID-keyed KTDB zone centroid in WGS84."""
    source_zone_code: str
    longitude: float
    latitude: float
    source_crs: str
    source_receipt_id: str
    source_lineage: str


@dataclass(frozen=True)
class CodebookRecord:
    source_zone_code: str
    canonical_zone_id: str
    zone_name: str
    is_internal: bool
    source_receipt_id: str
    source_lineage: str
    source_scope: str = ""
    map_scope: str | None = None
    administrative_hierarchy: tuple[str, ...] = ()


@dataclass(frozen=True)
class AllocationGeometryRecord:
    """An official detailed administrative polygon usable for KTDB allocation.

    ``hierarchy`` is an exact source identity reconstructed only through the
    declared parent key.  It is deliberately not a name-normalized fallback.
    """
    feature_id: str
    geometry: object
    source_crs: str
    hierarchy: tuple[str, ...]
    source_receipt_id: str


@dataclass(frozen=True)
class NormalizedODRecord:
    origin_source_code: str
    destination_source_code: str
    flow: float
    same_zone: bool
    origin_zone_id: str | None = None
    destination_zone_id: str | None = None
    classification: str | None = None
    source_receipt_id: str = ""
    source_lineage: str = ""


@dataclass(frozen=True)
class GridDemandRecord:
    grid_id: str
    zone_id: str
    resident_source_value: int
    employment_source_value: int
    longitude: float
    latitude: float
    lineage: tuple[str, ...]


@dataclass(frozen=True)
class Stage2NormalizedSources:
    grid_demand_records: tuple[GridDemandRecord, ...]
    zone_records: tuple[BoundaryRecord, ...]
    od_records: tuple[NormalizedODRecord, ...]
    source_metrics: Mapping[str, object]
    source_provenance: Mapping[str, object]


RAW_RUNTIME_SOURCE_TYPES = (
    Stage2SourceType.SGIS_RESIDENT_GRID,
    Stage2SourceType.SGIS_EMPLOYMENT_GRID,
    Stage2SourceType.SGIS_GRID_BOUNDARY,
    Stage2SourceType.ADMIN_ZONE_BOUNDARY,
    Stage2SourceType.COMMUTE_OD,
    Stage2SourceType.COMMUTE_OD_CODEBOOK,
)


def required_runtime_source_types(receipts: Iterable[TypedSourceReceipt]) -> tuple[Stage2SourceType, ...]:
    """Return the explicit raw source contract selected by receipt policy.

    The centroid source is deliberately conditional: certified cities whose
    detailed KTDB scope is wholly map-internal retain the six-source runtime;
    a codebook that declares centroid bbox classification must supply it.
    """
    codebook = next((row for row in receipts if row.source_type is Stage2SourceType.COMMUTE_OD_CODEBOOK), None)
    options = codebook.parser_options or {} if codebook is not None else {}
    extra: list[Stage2SourceType] = []
    if options.get("map_scope_geometry_source") == "KTDB_ZONE_CENTROID":
        extra.append(Stage2SourceType.KTDB_ZONE_CENTROID)
    if options.get("map_scope_geometry_source") == "KTDB_ZONE_ALLOCATION_GEOMETRY" or options.get("allocation_geometry_source") == "KTDB_ZONE_ALLOCATION_GEOMETRY":
        extra.append(Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY)
    return (*RAW_RUNTIME_SOURCE_TYPES, *dict.fromkeys(extra))


@dataclass(frozen=True)
class Stage2SourceRuntime:
    """The one explicit raw B2 input state used by preflight and execution."""
    receipts: tuple[TypedSourceReceipt, ...]
    data_root: Path
    grid_bbox: tuple[float, float, float, float]
    target_scope: Mapping[str, object] | None = None
    reconciled_target_geometries: Mapping[str, object] | None = None


def reconcile_grid_resolved_target_geometry(residents, employment, grids, geometries, target_zone_ids, *, bbox):
    """Aggregate grids to an explicit, already-reconciled target geometry map."""
    try:
        from shapely.strtree import STRtree
    except ImportError as error: raise Stage2SourceSchemaError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
    targets=tuple(sorted(str(value) for value in target_zone_ids)); mapping=dict(geometries or {})
    if set(mapping)!=set(targets): raise Stage2ReconciliationError("RECONCILED_TARGET_GEOMETRY_COVERAGE_MISMATCH")
    rows=[]
    for zone in targets:
        geometry=mapping[zone]
        if geometry is None or getattr(geometry,"is_empty",True) or not getattr(geometry,"is_valid",False): raise Stage2ReconciliationError("INVALID_RECONCILED_TARGET_GEOMETRY")
        rows.append((zone,geometry))
    if len({id(geometry) for _,geometry in rows}) != len(rows): raise Stage2ReconciliationError("DUPLICATE_RECONCILED_TARGET_GEOMETRY")
    tree=STRtree(tuple(geometry for _,geometry in rows)); resident={x.grid_id:x for x in residents}; jobs={x.grid_id:x for x in employment}; output=[]
    west,south,east,north=bbox
    for grid in sorted(grids,key=lambda x:x.feature_id):
        if grid.longitude is None or not (west<=grid.longitude<=east and south<=grid.latitude<=north): continue
        hits=[int(x) for x in tree.query(grid.geometry) if rows[int(x)][1].covers(grid.geometry)]
        if len(hits)>1: raise Stage2ReconciliationError("AMBIGUOUS_RECONCILED_TARGET_GEOMETRY")
        if not hits: continue
        zone=rows[hits[0]][0]; r=resident.get(grid.feature_id); j=jobs.get(grid.feature_id)
        output.append(GridDemandRecord(grid.feature_id,zone,r.value if r else 0,j.value if j else 0,grid.longitude,grid.latitude,()))
    zones=tuple(BoundaryRecord(zone,geometry,"EPSG:4326") for zone,geometry in rows)
    return tuple(output),zones,{"resolved_target_zone_count":len(rows),"membership_rule":"RECONCILED_TARGET_GEOMETRY_COVERS_GRID_POINT"}


def _expect_type(receipt: TypedSourceReceipt, *allowed: Stage2SourceType) -> None:
    if receipt.source_type not in allowed:
        raise Stage2SourceSchemaError("STAGE2_SOURCE_TYPE_DISPATCH_MISMATCH")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def resolve_and_verify(receipt: TypedSourceReceipt, data_root: Path) -> Path:
    path = resolve_receipt(receipt, data_root=data_root)
    verify_receipt_hash(path, receipt)
    return path


def _nonnegative_integer(value: object, source: str) -> int:
    text = str(value).strip()
    if text == "":
        raise Stage2SourceSchemaError(f"MISSING_NUMERIC_VALUE:{source}")
    try:
        number = float(text)
    except ValueError as error:
        raise Stage2SourceSchemaError(f"INVALID_NUMERIC_VALUE:{source}") from error
    if not math.isfinite(number) or number < 0 or number != int(number):
        raise Stage2SourceSchemaError(f"INVALID_NUMERIC_VALUE:{source}")
    return int(number)


def load_sgis_metric_csv(receipt: TypedSourceReceipt, path: Path, *, metric_code: str, metric_name: str) -> tuple[GridValueRecord, ...]:
    """Read the legacy SGIS CP949 headerless 100m statistic table."""
    _expect_type(receipt, Stage2SourceType.SGIS_RESIDENT_GRID, Stage2SourceType.SGIS_EMPLOYMENT_GRID)
    if receipt.format not in {"SGIS_100M_LEGACY_CSV", "SGIS_100M_TABLE"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_SGIS_FORMAT")
    records: dict[str, GridValueRecord] = {}
    with path.open("r", encoding="cp949", newline="") as stream:
        reader = csv.reader(stream)
        for row_number, row in enumerate(reader, 1):
            if len(row) != 4:
                raise Stage2SourceSchemaError(f"SGIS_REQUIRED_COLUMNS:row={row_number}")
            _, grid_id, item_code, value = (item.strip() for item in row)
            if not grid_id:
                raise Stage2SourceSchemaError(f"MISSING_GRID_ID:row={row_number}")
            if item_code != metric_code:
                continue
            parsed = _nonnegative_integer(value, f"row={row_number}")
            if grid_id in records:
                raise Stage2ReconciliationError(f"DUPLICATE_GRID_KEY:{grid_id}")
            records[grid_id] = GridValueRecord(grid_id, parsed, metric_name, receipt.source_id, f"{receipt.source_id}:row:{row_number}")
    if not records:
        raise Stage2SourceSchemaError("SGIS_METRIC_CODE_NOT_FOUND")
    return tuple(records[key] for key in sorted(records))


def _geodataframe(path: Path):
    try:
        import geopandas as gpd
    except ImportError as error:
        raise RuntimeError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
    return gpd.read_file(path)


def _read_vector(path: Path, *, member: str | None = None, bbox: tuple[float, float, float, float] | None = None):
    """Read a declared vector member, optionally with a conservative WGS84 window.

    The window is a memory-bound source-read optimization only.  Callers must
    still apply their declared exact spatial predicate afterwards.
    """
    def read_windowed(candidate):
        if bbox is None:
            return _geodataframe(candidate)
        try:
            import geopandas as gpd
            from pyproj import Transformer
        except ImportError as error:
            raise RuntimeError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
        sample = gpd.read_file(candidate, rows=1)
        if sample.crs is None: return sample
        west, south, east, north = bbox
        # Source CRS datum definitions occasionally make a bare transformed
        # envelope too tight at its edges.  This constant is generic and only
        # expands the input query; final membership remains exact.
        pad = 0.02
        transformer = Transformer.from_crs("EPSG:4326", sample.crs, always_xy=True)
        corners = [transformer.transform(x, y) for x in (west-pad, east+pad) for y in (south-pad, north+pad)]
        xs, ys = zip(*corners)
        return gpd.read_file(candidate, bbox=(min(xs), min(ys), max(xs), max(ys)))
    if path.suffix.lower() != ".zip":
        if member is not None:
            raise Stage2SourceSchemaError("VECTOR_MEMBER_ONLY_SUPPORTED_FOR_ARCHIVES")
        return read_windowed(path)
    if bbox is not None:
        with zipfile.ZipFile(path) as archive:
            shapes = sorted(item.filename for item in archive.infolist() if item.filename.lower().endswith(".shp"))
        selected = member if member is not None else shapes[0] if len(shapes) == 1 else None
        if selected is None or selected not in shapes:
            raise Stage2SourceSchemaError("AMBIGUOUS_VECTOR_SOURCE")
        return read_windowed(f"zip://{path}!{selected}")
    with tempfile.TemporaryDirectory(prefix="stage2-source-") as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(path) as archive:
            names = [item.filename for item in archive.infolist()]
            shapes = sorted(name for name in names if name.lower().endswith(".shp"))
            selected = member if member is not None else shapes[0] if len(shapes) == 1 else None
            if selected is None or selected not in shapes:
                raise Stage2SourceSchemaError("AMBIGUOUS_VECTOR_SOURCE")
            stem = selected[:-4]
            selected_members = [name for name in names if name == selected or name.startswith(stem + ".")]
            for name in selected_members:
                target = (root / name).resolve()
                if root.resolve() not in target.parents and target != root.resolve():
                    raise Stage2SourceSchemaError("UNSAFE_SOURCE_ARCHIVE")
                archive.extract(name, root)
        return _geodataframe(root / selected)


def _vector_member(receipt: TypedSourceReceipt) -> str | None:
    options = receipt.parser_options or {}
    member = options.get("member")
    if member is not None and (not isinstance(member, str) or not member.lower().endswith(".shp") or member.startswith(("/", "\\")) or ".." in member.split("/")):
        raise Stage2SourceSchemaError("INVALID_VECTOR_MEMBER")
    return member


def load_grid_boundary(receipt: TypedSourceReceipt, path: Path, *, bbox: tuple[float, float, float, float] | None = None) -> tuple[BoundaryRecord, ...]:
    _expect_type(receipt, Stage2SourceType.SGIS_GRID_BOUNDARY)
    if receipt.format not in {"SGIS_100M_SHAPEFILE", "SGIS_GRID_BOUNDARY"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_GRID_BOUNDARY_FORMAT")
    frame = _read_vector(path, member=_vector_member(receipt), bbox=bbox)
    if frame.crs is None:
        raise Stage2SourceSchemaError("MISSING_SOURCE_CRS")
    if "GRID_CD" not in frame.columns:
        raise Stage2SourceSchemaError("MISSING_GRID_CD_COLUMN")
    if frame.geometry.isna().any() or not frame.geometry.is_valid.all():
        raise Stage2SourceSchemaError("INVALID_GRID_BOUNDARY_GEOMETRY")
    points = frame.geometry.centroid
    point_frame = frame[["GRID_CD"]].copy(); point_frame["geometry"] = points
    point_frame = point_frame.set_geometry("geometry", crs=frame.crs).to_crs("EPSG:4326")
    seen: set[str] = set(); output = []
    for index, row in point_frame.iterrows():
        grid_id = str(row["GRID_CD"]).strip()
        if not grid_id or grid_id in seen: raise Stage2ReconciliationError(f"DUPLICATE_GRID_KEY:{grid_id}")
        seen.add(grid_id); point = row.geometry
        output.append(BoundaryRecord(grid_id, point, str(frame.crs), float(point.x), float(point.y), source_receipt_id=receipt.source_id))
    return tuple(sorted(output, key=lambda item: item.feature_id))


def load_admin_boundary(
    receipt: TypedSourceReceipt,
    path: Path,
    *,
    zone_code_field: str = "ADM_CD",
    zone_name_field: str = "ADM_NM",
    hierarchy_field: str | None = None,
    hierarchy_values: Iterable[object] | None = None,
    hierarchy_parent_field: str | None = None,
) -> tuple[BoundaryRecord, ...]:
    _expect_type(receipt, Stage2SourceType.ADMIN_ZONE_BOUNDARY)
    if receipt.format not in {"SGIS_ADMIN_SHAPEFILE", "ADMIN_BOUNDARY"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_ADMIN_BOUNDARY_FORMAT")
    frame = _read_vector(path, member=_vector_member(receipt))
    if frame.crs is None: raise Stage2SourceSchemaError("MISSING_SOURCE_CRS")
    required = {zone_code_field, zone_name_field}
    if hierarchy_field is not None:
        required.add(hierarchy_field)
    if hierarchy_parent_field is not None:
        required.add(hierarchy_parent_field)
    if not required <= set(frame.columns): raise Stage2SourceSchemaError("MISSING_ADMIN_BOUNDARY_COLUMNS")
    full_names: dict[str, str] = {}
    if hierarchy_parent_field is not None:
        names = {str(row[zone_code_field]).strip(): str(row[zone_name_field]).strip() for _, row in frame.iterrows()}
        parents = {str(row[zone_code_field]).strip(): str(row[hierarchy_parent_field]).strip() for _, row in frame.iterrows()}
        def full_name(code: str, trail: tuple[str, ...] = ()) -> str:
            if code in full_names: return full_names[code]
            if code in trail or code not in names: raise Stage2SourceSchemaError("INVALID_ADMIN_HIERARCHY")
            parent = parents.get(code, "")
            value = " ".join(part for part in ((full_name(parent, trail + (code,)) if parent in names else ""), names[code]) if part)
            full_names[code] = value
            return value
        for code in names: full_name(code)
    if hierarchy_field is not None:
        if hierarchy_values is None:
            raise Stage2SourceSchemaError("MISSING_ADMIN_HIERARCHY_VALUES")
        accepted = {str(value).strip() for value in hierarchy_values}
        if not accepted:
            raise Stage2SourceSchemaError("INVALID_ADMIN_HIERARCHY_VALUES")
        frame = frame[frame[hierarchy_field].map(lambda value: str(value).strip() in accepted)]
        if frame.empty:
            raise Stage2SourceSchemaError("EMPTY_ADMIN_HIERARCHY_SELECTION")
    if frame.geometry.isna().any() or not frame.geometry.is_valid.all(): raise Stage2SourceSchemaError("INVALID_ADMIN_BOUNDARY_GEOMETRY")
    frame = frame.to_crs("EPSG:4326"); seen: set[str] = set(); output = []
    for index, row in frame.iterrows():
        zone = str(row[zone_code_field]).strip()
        if not zone or zone in seen: raise Stage2ReconciliationError(f"DUPLICATE_ZONE_KEY:{zone}")
        seen.add(zone); point = row.geometry.representative_point()
        output.append(BoundaryRecord(zone, row.geometry, str(frame.crs), float(point.x), float(point.y), full_names.get(zone, str(row[zone_name_field]).strip()), receipt.source_id))
    return tuple(sorted(output, key=lambda item: item.feature_id))


def _open_od_csv(path: Path):
    if path.suffix.lower() != ".zip": return path.open("r", encoding="utf-8-sig", newline="")
    archive = zipfile.ZipFile(path); members = [member for member in archive.namelist() if member.lower().endswith(".csv")]
    if len(members) != 1:
        archive.close(); raise Stage2SourceSchemaError("AMBIGUOUS_OD_ARCHIVE_CSV")
    return io.TextIOWrapper(archive.open(members[0]), encoding="utf-8-sig", newline="")


def _xlsx_parser_options(receipt: TypedSourceReceipt, required: set[str]) -> Mapping[str, object]:
    options = receipt.parser_options
    if not isinstance(options, Mapping) or not required <= set(options):
        raise Stage2SourceSchemaError("MISSING_XLSX_PARSER_OPTIONS")
    if any(not isinstance(options[key], str) or not options[key].strip() for key in required):
        raise Stage2SourceSchemaError("INVALID_XLSX_PARSER_OPTIONS")
    return options


def _load_xlsx_workbook(receipt: TypedSourceReceipt, path: Path):
    """Open a declared XLSX, including one exactly named ZIP member."""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise RuntimeError("STAGE2_XLSX_RUNTIME_REQUIRED") from error
    if receipt.format in {"KTDB_PURPOSE_OD_XLSX", "KTDB_ZONE_CODEBOOK_XLSX"}:
        return load_workbook(path, read_only=True, data_only=True), None
    if receipt.format not in {"KTDB_PURPOSE_OD_XLSX_ZIP_MEMBER", "KTDB_ZONE_CODEBOOK_XLSX_ZIP_MEMBER"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_XLSX_SOURCE_FORMAT")
    options = receipt.parser_options or {}; member = options.get("archive_member")
    if not isinstance(member, str) or not member or member.startswith(("/", "\\")) or ".." in member.split("/"):
        raise Stage2SourceSchemaError("INVALID_XLSX_ARCHIVE_MEMBER")
    try:
        with zipfile.ZipFile(path) as archive:
            matches = [item for item in archive.infolist() if item.filename == member]
            if len(matches) != 1: raise Stage2SourceSchemaError("MISSING_OR_DUPLICATE_XLSX_ARCHIVE_MEMBER")
            stream = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b"); digest = hashlib.sha256()
            with archive.open(matches[0]) as source:
                while block := source.read(1024 * 1024): digest.update(block); stream.write(block)
        expected = options.get("archive_member_sha256")
        if expected is not None and (not isinstance(expected, str) or digest.hexdigest() != expected):
            stream.close(); raise Stage2SourceSchemaError("XLSX_ARCHIVE_MEMBER_SHA256_MISMATCH")
        stream.seek(0); return load_workbook(stream, read_only=True, data_only=True), stream
    except zipfile.BadZipFile as error:
        raise Stage2SourceSchemaError("INVALID_XLSX_ARCHIVE") from error


def apply_explicit_zone_allowlist(codebook: Iterable[CodebookRecord], *, zone_ids: Iterable[str], municipality_by_zone: Mapping[str, str], expected_counts: Mapping[str, int]) -> tuple[tuple[CodebookRecord, ...], dict]:
    """Apply a typed exact target scope without bbox or name inference."""
    rows=tuple(sorted(codebook,key=lambda row:row.source_zone_code)); requested=tuple(str(value).strip() for value in zone_ids)
    if not requested or any(not value for value in requested) or len(requested)!=len(set(requested)): raise Stage2ReconciliationError("INVALID_EXPLICIT_ZONE_ALLOWLIST")
    mapping={row.source_zone_code:row for row in rows}; unknown=sorted(set(requested)-set(mapping))
    if unknown: raise Stage2ReconciliationError(f"UNKNOWN_EXPLICIT_ZONE_ALLOWLIST_ID:{unknown[0]}")
    if any(not mapping[value].is_internal for value in requested): raise Stage2ReconciliationError("EXTERNAL_ZONE_IN_EXPLICIT_ZONE_ALLOWLIST")
    if set(requested)!=set(municipality_by_zone): raise Stage2ReconciliationError("EXPLICIT_ZONE_ALLOWLIST_MUNICIPALITY_RECEIPT_MISMATCH")
    counts={name:sum(municipality_by_zone[zone]==name for zone in requested) for name in expected_counts}
    if counts!=dict(expected_counts): raise Stage2ReconciliationError("EXPLICIT_ZONE_ALLOWLIST_COUNT_MISMATCH")
    wanted=set(requested); output=[]
    for row in rows:
        scope="MAP_INTERNAL" if row.source_zone_code in wanted else ("OUT_OF_BBOX_SCOPE1" if row.is_internal else "EXTERNAL_AGGREGATE")
        output.append(CodebookRecord(row.source_zone_code,row.canonical_zone_id,row.zone_name,row.is_internal,row.source_receipt_id,row.source_lineage,row.source_scope,scope,row.administrative_hierarchy))
    return tuple(output), {"scope_mode":"EXPLICIT_ZONE_ALLOWLIST","target_zone_count":len(requested),"municipality_counts":dict(sorted(counts.items()))}


def reconcile_codebook_centroids_to_geometry(codebook: Iterable[CodebookRecord], centroids: Iterable[ZoneCentroidRecord], geometries: Iterable[AllocationGeometryRecord]) -> tuple[dict[str, AllocationGeometryRecord], dict]:
    """ID-keyed official centroids to authoritative polygons; no fuzzy names."""
    try:
        from shapely.geometry import Point
        from shapely.strtree import STRtree
    except ImportError as error: raise Stage2SourceSchemaError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
    rows=tuple(codebook); centroid_rows=tuple(centroids); by_centroid={row.source_zone_code:row for row in centroid_rows}
    if len(by_centroid)!=len(centroid_rows): raise Stage2ReconciliationError("DUPLICATE_KTDB_CENTROID_ZONE_ID")
    shapes=tuple(geometries); tree=STRtree(tuple(row.geometry for row in shapes)); output={}
    for row in rows:
        centroid=by_centroid.get(row.source_zone_code)
        if centroid is None: raise Stage2ReconciliationError(f"MISSING_KTDB_CENTROID_ZONE_ID:{row.source_zone_code}")
        point=Point(centroid.longitude,centroid.latitude); matches=[]
        for value in tree.query(point):
            shape=shapes[int(value)] if isinstance(value,int) or hasattr(value,'__index__') else next(item for item in shapes if item.geometry is value)
            if shape.geometry.covers(point): matches.append(shape)
        if len(matches)!=1: raise Stage2ReconciliationError(f"AMBIGUOUS_OR_UNRESOLVED_CENTROID_GEOMETRY:{row.source_zone_code}")
        output[row.source_zone_code]=matches[0]
    return dict(sorted(output.items())), {"match_method":"SPATIAL_CONFIRMED","resolved":len(output),"ambiguous":0,"unresolved":0}


def _xlsx_code(value: object, *, row_number: int, field: str) -> str:
    if value is None or isinstance(value, bool):
        raise Stage2SourceSchemaError(f"MISSING_OD_CODE:row={row_number}:{field}")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    code = str(value).strip()
    if not code:
        raise Stage2SourceSchemaError(f"MISSING_OD_CODE:row={row_number}:{field}")
    return code


def load_commute_od(receipt: TypedSourceReceipt, path: Path) -> tuple[NormalizedODRecord, ...]:
    _expect_type(receipt, Stage2SourceType.COMMUTE_OD)
    if receipt.format in {"KTDB_PURPOSE_OD_XLSX", "KTDB_PURPOSE_OD_XLSX_ZIP_MEMBER"}:
        options = _xlsx_parser_options(receipt, {"sheet", "origin_column", "destination_column", "flow_column"})
        workbook, backing = _load_xlsx_workbook(receipt, path)
        sheet = str(options["sheet"])
        if sheet not in workbook.sheetnames:
            raise Stage2SourceSchemaError("MISSING_OD_SHEET")
        rows = workbook[sheet].iter_rows(values_only=True)
        try:
            header = next(rows)
        except StopIteration as error:
            raise Stage2SourceSchemaError("MISSING_OD_REQUIRED_COLUMNS") from error
        indexes = {str(value).strip(): index for index, value in enumerate(header) if value is not None}
        fields = {key: str(options[key]) for key in ("origin_column", "destination_column", "flow_column")}
        if not set(fields.values()) <= set(indexes):
            raise Stage2SourceSchemaError("MISSING_OD_REQUIRED_COLUMNS")
        output = []
        for row_number, row in enumerate(rows, 2):
            origin = _xlsx_code(row[indexes[fields["origin_column"]]], row_number=row_number, field="origin")
            destination = _xlsx_code(row[indexes[fields["destination_column"]]], row_number=row_number, field="destination")
            try:
                flow = float(row[indexes[fields["flow_column"]]])
            except (TypeError, ValueError) as error:
                raise Stage2SourceSchemaError(f"INVALID_OD_FLOW:row={row_number}") from error
            if not math.isfinite(flow) or flow < 0:
                raise Stage2SourceSchemaError(f"INVALID_OD_FLOW:row={row_number}")
            output.append(NormalizedODRecord(origin, destination, flow, origin == destination, source_receipt_id=receipt.source_id, source_lineage=f"{receipt.source_id}:sheet:{sheet}:row:{row_number}"))
        workbook.close()
        if backing is not None: backing.close()
        return tuple(sorted(output, key=lambda item: (item.origin_source_code, item.destination_source_code, item.source_lineage)))
    if receipt.format not in {"KTDB_PURPOSE_OD_CSV", "OD_TABLE"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_COMMUTE_OD_FORMAT")
    with _open_od_csv(path) as stream:
        reader = csv.DictReader(stream)
        required = {"o_admdong_cd", "d_admdong_cd", "cnt"}
        if reader.fieldnames is None or not required <= set(reader.fieldnames): raise Stage2SourceSchemaError("MISSING_OD_REQUIRED_COLUMNS")
        output = []
        for row_number, row in enumerate(reader, 2):
            origin, destination = str(row["o_admdong_cd"]).strip(), str(row["d_admdong_cd"]).strip()
            if not origin or not destination: raise Stage2SourceSchemaError(f"MISSING_OD_CODE:row={row_number}")
            try:
                flow = float(str(row["cnt"]).strip())
            except ValueError as error:
                raise Stage2SourceSchemaError(f"INVALID_OD_FLOW:row={row_number}") from error
            if not math.isfinite(flow) or flow < 0: raise Stage2SourceSchemaError(f"INVALID_OD_FLOW:row={row_number}")
            output.append(NormalizedODRecord(origin, destination, flow, origin == destination, source_receipt_id=receipt.source_id, source_lineage=f"{receipt.source_id}:row:{row_number}"))
    return tuple(sorted(output, key=lambda item: (item.origin_source_code, item.destination_source_code, item.source_lineage)))


def load_od_codebook(receipt: TypedSourceReceipt, path: Path) -> tuple[CodebookRecord, ...]:
    _expect_type(receipt, Stage2SourceType.COMMUTE_OD_CODEBOOK)
    if receipt.format in {"KTDB_ZONE_CODEBOOK_XLSX", "KTDB_ZONE_CODEBOOK_XLSX_ZIP_MEMBER"}:
        workbook, backing = _load_xlsx_workbook(receipt, path)
        options = receipt.parser_options or {}
        sheet = str(options.get("sheet", "존체계"))
        if sheet not in workbook.sheetnames: raise Stage2SourceSchemaError("MISSING_CODEBOOK_SHEET")
        if receipt.parser_options is not None and ({"internal_scope_values", "external_scope_values"} - set(options)):
            raise Stage2SourceSchemaError("INVALID_CODEBOOK_SCOPE_OPTIONS")
        internal_values = options.get("internal_scope_values", (1,))
        external_values = options.get("external_scope_values", (0,))
        if not isinstance(internal_values, (list, tuple, set)) or not isinstance(external_values, (list, tuple, set)):
            raise Stage2SourceSchemaError("INVALID_CODEBOOK_SCOPE_OPTIONS")
        internal_values, external_values = set(internal_values), set(external_values)
        if not internal_values or not external_values or internal_values & external_values:
            raise Stage2SourceSchemaError("INVALID_CODEBOOK_SCOPE_OPTIONS")
        rows = list(workbook[sheet].iter_rows(min_row=2, values_only=True))
        output = []
        for row_number, row in enumerate(rows, 2):
            if len(row) < 6: raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            sido, sigungu, dong, zone_id, national_zone_id, scope = row[:6]
            code = str(zone_id).strip()
            canonical_source = options.get("canonical_zone_id_source", "national_zone_id")
            if canonical_source == "zone_id":
                canonical = code
            elif canonical_source == "national_zone_id":
                canonical = str(national_zone_id if national_zone_id is not None else zone_id).strip()
            else:
                raise Stage2SourceSchemaError("INVALID_CODEBOOK_CANONICAL_ZONE_ID_SOURCE")
            name = " ".join(str(value).strip() for value in (sido, sigungu, dong) if value is not None and str(value).strip())
            if not code or not canonical or not name or scope not in internal_values | external_values: raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            hierarchy = tuple(str(value).strip() for value in (sido, sigungu, dong))
            if any(not value for value in hierarchy): raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            output.append(CodebookRecord(code, canonical, name, scope in internal_values, receipt.source_id, f"{receipt.source_id}:row:{row_number}", str(scope), None, hierarchy))
        codes = [row.source_zone_code for row in output]
        if len(codes) != len(set(codes)): raise Stage2ReconciliationError("DUPLICATE_CODEBOOK_MAPPING")
        workbook.close()
        if backing is not None: backing.close()
        return tuple(sorted(output, key=lambda item: item.source_zone_code))
    if receipt.format == "KTDB_ZONE_CROSSWALK_CSV":
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream); required = {"od_zone_code", "full_nm"}
            if reader.fieldnames is None or not required <= set(reader.fieldnames): raise Stage2SourceSchemaError("MISSING_CODEBOOK_REQUIRED_COLUMNS")
            output = [CodebookRecord(str(row["od_zone_code"]).strip(), str(row["od_zone_code"]).strip(), str(row["full_nm"]).strip(), True, receipt.source_id, f"{receipt.source_id}:row:{row_number}") for row_number, row in enumerate(reader, 2)]
        if any(not row.source_zone_code or not row.zone_name for row in output): raise Stage2SourceSchemaError("INVALID_CODEBOOK_ROW")
        if len({row.source_zone_code for row in output}) != len(output): raise Stage2ReconciliationError("DUPLICATE_CODEBOOK_MAPPING")
        return tuple(sorted(output, key=lambda item: item.source_zone_code))
    if receipt.format not in {"KTDB_ZONE_CODEBOOK_CSV", "CODEBOOK"}: raise Stage2SourceSchemaError("UNSUPPORTED_CODEBOOK_FORMAT")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream); required = {"source_zone_code", "canonical_zone_id", "zone_name", "is_internal"}
        if reader.fieldnames is None or not required <= set(reader.fieldnames): raise Stage2SourceSchemaError("MISSING_CODEBOOK_REQUIRED_COLUMNS")
        output = []
        for row_number, row in enumerate(reader, 2):
            code, canonical, name = (str(row[key]).strip() for key in ("source_zone_code", "canonical_zone_id", "zone_name"))
            internal = str(row["is_internal"]).strip().lower()
            if not code or not canonical or not name or internal not in {"true", "false", "1", "0"}: raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            output.append(CodebookRecord(code, canonical, name, internal in {"true", "1"}, receipt.source_id, f"{receipt.source_id}:row:{row_number}"))
    codes = [row.source_zone_code for row in output]
    if len(codes) != len(set(codes)): raise Stage2ReconciliationError("DUPLICATE_CODEBOOK_MAPPING")
    return tuple(sorted(output, key=lambda item: item.source_zone_code))


def load_ktdb_zone_allocation_geometry(receipt: TypedSourceReceipt, path: Path, *, bbox: tuple[float, float, float, float] | None = None) -> tuple[AllocationGeometryRecord, ...]:
    """Load declared official administrative geometry for exact KTDB allocation.

    The boundary itself is not assumed to contain a KTDB zone code.  The
    caller joins its declared hierarchy to the authoritative KTDB codebook.
    """
    _expect_type(receipt, Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY)
    if receipt.format not in {"KTDB_ADMINISTRATIVE_SHAPEFILE", "KTDB_ZONE_ALLOCATION_GEOMETRY"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_KTDB_ZONE_ALLOCATION_GEOMETRY_FORMAT")
    if not receipt.crs:
        raise Stage2SourceSchemaError("MISSING_KTDB_ZONE_ALLOCATION_GEOMETRY_CRS")
    options = receipt.parser_options or {}
    required = {"member", "zone_code_field", "zone_name_field", "hierarchy_field", "hierarchy_values", "hierarchy_parent_field"}
    if not required <= set(options):
        raise Stage2SourceSchemaError("MISSING_KTDB_ZONE_ALLOCATION_GEOMETRY_OPTIONS")
    query_bbox = options.get("query_bbox", bbox)
    if query_bbox is not None and (not isinstance(query_bbox, (list, tuple)) or len(query_bbox) != 4 or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in query_bbox)):
        raise Stage2SourceSchemaError("INVALID_KTDB_ZONE_ALLOCATION_GEOMETRY_QUERY_BBOX")
    frame = _read_vector(path, member=_vector_member(receipt), bbox=tuple(query_bbox) if query_bbox is not None else None)
    if frame.crs is None:
        raise Stage2SourceSchemaError("MISSING_SOURCE_CRS")
    fields = {str(options[key]) for key in ("zone_code_field", "zone_name_field", "hierarchy_field", "hierarchy_parent_field")}
    if not fields <= set(frame.columns):
        raise Stage2SourceSchemaError("MISSING_KTDB_ZONE_ALLOCATION_GEOMETRY_COLUMNS")
    code_field, name_field = str(options["zone_code_field"]), str(options["zone_name_field"])
    hierarchy_field, parent_field = str(options["hierarchy_field"]), str(options["hierarchy_parent_field"])
    accepted = {str(value).strip() for value in options["hierarchy_values"]}
    if not accepted:
        raise Stage2SourceSchemaError("INVALID_KTDB_ZONE_ALLOCATION_GEOMETRY_HIERARCHY")
    names = {str(row[code_field]).strip(): str(row[name_field]).strip() for _, row in frame.iterrows()}
    parents = {str(row[code_field]).strip(): str(row[parent_field]).strip() for _, row in frame.iterrows()}
    if any(not code or not name for code, name in names.items()):
        raise Stage2SourceSchemaError("INVALID_KTDB_ZONE_ALLOCATION_GEOMETRY_HIERARCHY")
    full_names: dict[str, tuple[str, ...]] = {}
    def hierarchy(code: str, trail: tuple[str, ...] = ()) -> tuple[str, ...]:
        if code in full_names: return full_names[code]
        if code in trail: raise Stage2SourceSchemaError("INVALID_KTDB_ZONE_ALLOCATION_GEOMETRY_HIERARCHY")
        parent = parents.get(code, "")
        result = (hierarchy(parent, trail + (code,)) if parent in names else ()) + (names[code],)
        full_names[code] = result
        return result
    for code in names: hierarchy(code)
    selected = frame[frame[hierarchy_field].map(lambda value: str(value).strip() in accepted)]
    if selected.empty or selected.geometry.isna().any() or not selected.geometry.is_valid.all():
        raise Stage2SourceSchemaError("INVALID_KTDB_ZONE_ALLOCATION_GEOMETRY")
    source_crs = str(frame.crs)
    selected = selected.to_crs("EPSG:4326")
    output = []
    seen: set[str] = set()
    for _, row in selected.iterrows():
        code = str(row[code_field]).strip()
        if code in seen: raise Stage2ReconciliationError(f"DUPLICATE_KTDB_ALLOCATION_GEOMETRY_KEY:{code}")
        seen.add(code)
        output.append(AllocationGeometryRecord(code, row.geometry, source_crs, full_names[code], receipt.source_id))
    return tuple(sorted(output, key=lambda row: row.feature_id))


def load_ktdb_zone_centroids(receipt: TypedSourceReceipt, path: Path) -> tuple[ZoneCentroidRecord, ...]:
    """Read official EMME KTDB centroid nodes and transform them to WGS84.

    The source has no header, so its typed receipt declares the exact token
    indexes from the published network record contract.  This adapter never
    joins administrative names or infers a coordinate reference system.
    """
    _expect_type(receipt, Stage2SourceType.KTDB_ZONE_CENTROID)
    if receipt.format != "KTDB_EMME_NETWORK_CENTROIDS":
        raise Stage2SourceSchemaError("UNSUPPORTED_KTDB_ZONE_CENTROID_FORMAT")
    if not receipt.crs:
        raise Stage2SourceSchemaError("MISSING_KTDB_CENTROID_CRS")
    options = receipt.parser_options or {}
    required = {"record_prefix", "zone_id_field_position", "x_field_position", "y_field_position"}
    if not required <= set(options) or not isinstance(options["record_prefix"], str):
        raise Stage2SourceSchemaError("MISSING_KTDB_CENTROID_PARSER_OPTIONS")
    indexes = []
    for key in ("zone_id_field_position", "x_field_position", "y_field_position"):
        value = options[key]
        if not isinstance(value, int) or value < 0:
            raise Stage2SourceSchemaError("INVALID_KTDB_CENTROID_PARSER_OPTIONS")
        indexes.append(value)
    try:
        from pyproj import CRS, Transformer
        transformer = Transformer.from_crs(CRS.from_user_input(receipt.crs), "EPSG:4326", always_xy=True)
    except Exception as error:
        raise Stage2SourceSchemaError("INVALID_KTDB_CENTROID_CRS") from error
    output: dict[str, ZoneCentroidRecord] = {}
    with path.open("r", encoding=str(options.get("encoding", "utf-8")), errors="strict") as stream:
        for row_number, line in enumerate(stream, 1):
            tokens = line.split()
            if not tokens or tokens[0] != options["record_prefix"]:
                continue
            if len(tokens) <= max(indexes):
                raise Stage2SourceSchemaError(f"INVALID_KTDB_CENTROID_ROW:row={row_number}")
            zone_id = tokens[indexes[0]].strip()
            try:
                x, y = float(tokens[indexes[1]]), float(tokens[indexes[2]])
                longitude, latitude = transformer.transform(x, y)
            except Exception as error:
                raise Stage2SourceSchemaError(f"INVALID_KTDB_CENTROID_ROW:row={row_number}") from error
            if not zone_id or not math.isfinite(longitude) or not math.isfinite(latitude) or not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
                raise Stage2SourceSchemaError(f"INVALID_KTDB_CENTROID_ROW:row={row_number}")
            if zone_id in output:
                raise Stage2ReconciliationError(f"DUPLICATE_KTDB_CENTROID_ZONE_ID:{zone_id}")
            output[zone_id] = ZoneCentroidRecord(zone_id, longitude, latitude, receipt.crs, receipt.source_id, f"{receipt.source_id}:row:{row_number}")
    if not output:
        raise Stage2SourceSchemaError("KTDB_CENTROID_RECORDS_NOT_FOUND")
    return tuple(output[key] for key in sorted(output))


def dispatch_source(receipt: TypedSourceReceipt, path: Path, **options):
    """Dispatch by declared receipt type; callers never infer from extension."""
    # Parser metadata belongs to the typed receipt.  Explicit caller options
    # remain an intentional override seam for controlled runtime use.
    options = {**dict(receipt.parser_options or {}), **options}
    if receipt.source_type is Stage2SourceType.SGIS_RESIDENT_GRID:
        return load_sgis_metric_csv(receipt, path, metric_code=options.get("metric_code", "to_in_001"), metric_name="resident")
    if receipt.source_type is Stage2SourceType.SGIS_EMPLOYMENT_GRID:
        return load_sgis_metric_csv(receipt, path, metric_code=options.get("metric_code", "to_em_020"), metric_name="employment")
    if receipt.source_type is Stage2SourceType.SGIS_GRID_BOUNDARY:
        return load_grid_boundary(receipt, path, bbox=options.get("bbox"))
    if receipt.source_type is Stage2SourceType.ADMIN_ZONE_BOUNDARY:
        return load_admin_boundary(receipt, path, zone_code_field=options.get("zone_code_field", "ADM_CD"), zone_name_field=options.get("zone_name_field", "ADM_NM"), hierarchy_field=options.get("hierarchy_field"), hierarchy_values=options.get("hierarchy_values"), hierarchy_parent_field=options.get("hierarchy_parent_field"))
    if receipt.source_type is Stage2SourceType.COMMUTE_OD:
        return load_commute_od(receipt, path)
    if receipt.source_type is Stage2SourceType.COMMUTE_OD_CODEBOOK:
        return load_od_codebook(receipt, path)
    if receipt.source_type is Stage2SourceType.KTDB_ZONE_CENTROID:
        return load_ktdb_zone_centroids(receipt, path)
    if receipt.source_type is Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY:
        return load_ktdb_zone_allocation_geometry(receipt, path, bbox=options.get("bbox"))
    raise Stage2SourceSchemaError("STAGE2_SOURCE_TYPE_NOT_PARSABLE_IN_P0_B2")


def load_runtime_source(receipt: TypedSourceReceipt, *, data_root: Path, **options):
    """Resolve/hash-check a typed receipt and invoke its declared adapter."""
    members = (receipt.parser_options or {}).get("members")
    if members is not None:
        member_types = {Stage2SourceType.SGIS_GRID_BOUNDARY, Stage2SourceType.SGIS_RESIDENT_GRID, Stage2SourceType.SGIS_EMPLOYMENT_GRID}
        if receipt.source_type not in member_types or not isinstance(members, list) or not members:
            raise Stage2SourceSchemaError("INVALID_MULTI_SOURCE_MEMBERS")
        output = []; seen = set()
        for index, item in enumerate(members):
            if not isinstance(item, Mapping) or not isinstance(item.get("path_template"), str) or not isinstance(item.get("expected_sha256"), str):
                raise Stage2SourceSchemaError("INVALID_MULTI_SOURCE_MEMBER")
            member_options = dict(receipt.parser_options or {}); member_options.pop("members", None)
            if "member" in item: member_options["member"] = item["member"]
            child = TypedSourceReceipt(receipt.source_type, f"{receipt.source_id}:member:{index:03d}", receipt.version, receipt.provider, receipt.format, receipt.required, receipt.approval_status, item["path_template"], item["expected_sha256"], receipt.crs, receipt.provenance_note, member_options)
            rows = dispatch_source(child, resolve_and_verify(child, data_root), **options)
            for row in rows:
                key = row.feature_id if hasattr(row, "feature_id") else row.grid_id
                if key in seen: raise Stage2ReconciliationError(f"DUPLICATE_GRID_KEY:{key}")
                seen.add(key); output.append(row)
        return tuple(sorted(output, key=lambda row: row.feature_id if hasattr(row, "feature_id") else row.grid_id))
    return dispatch_source(receipt, resolve_and_verify(receipt, data_root), **options)


def reconcile_grid_admin(residents: Iterable[GridValueRecord], employment: Iterable[GridValueRecord], grids: Iterable[BoundaryRecord], zones: Iterable[BoundaryRecord], *, bbox: tuple[float, float, float, float]) -> tuple[tuple[GridDemandRecord, ...], dict]:
    resident_rows, job_rows, grid_rows = tuple(residents), tuple(employment), tuple(grids)
    resident = {item.grid_id: item for item in resident_rows}; job = {item.grid_id: item for item in job_rows}; grid = {item.feature_id: item for item in grid_rows}
    if len(grid) != len(grid_rows): raise Stage2ReconciliationError("DUPLICATE_GRID_KEY")
    west, south, east, north = bbox
    selected = [item for item in grid.values() if item.longitude is not None and item.latitude is not None and west <= item.longitude <= east and south <= item.latitude <= north]
    zone_list = tuple(zones); output = []; unmatched = []
    # Production grids and administrative areas are Shapely geometries.  Use
    # their envelopes to avoid an O(selected grids × nationwide zones) scan,
    # then retain the authoritative exact ``covers`` check below.  The small
    # non-Shapely test seam deliberately falls back to the same prior loop.
    zone_index = None
    zone_geometries = tuple(zone.geometry for zone in zone_list)
    if zone_geometries:
        try:
            from shapely.geometry.base import BaseGeometry
            from shapely.strtree import STRtree
            if all(isinstance(geometry, BaseGeometry) for geometry in zone_geometries):
                zone_index = STRtree(zone_geometries)
        except ImportError:
            zone_index = None

    def candidate_zones(item: BoundaryRecord) -> tuple[BoundaryRecord, ...]:
        if zone_index is None or not hasattr(item.geometry, "bounds"):
            return zone_list
        queried = zone_index.query(item.geometry)
        if not len(queried):
            return ()
        first = queried[0]
        if isinstance(first, int) or hasattr(first, "__index__"):
            return tuple(zone_list[int(index)] for index in queried)
        positions = {id(geometry): index for index, geometry in enumerate(zone_geometries)}
        return tuple(zone_list[positions[id(geometry)]] for geometry in queried)

    for item in sorted(selected, key=lambda value: value.feature_id):
        candidates = [zone for zone in candidate_zones(item) if zone.geometry.covers(item.geometry)]
        if len(candidates) != 1: unmatched.append(item.feature_id); continue
        zone = candidates[0]; r = resident.get(item.feature_id); j = job.get(item.feature_id)
        output.append(GridDemandRecord(item.feature_id, zone.feature_id, r.value if r else 0, j.value if j else 0, item.longitude or 0.0, item.latitude or 0.0, tuple(value for value in (r.source_lineage if r else None, j.source_lineage if j else None, f"grid:{item.feature_id}", f"zone:{zone.feature_id}") if value)))
    metrics = {"input_grid_count": len(grid), "retained_bbox_count": len(selected), "dropped_bbox_count": len(grid) - len(selected), "zone_assigned_count": len(output), "unmatched_grid_count": len(unmatched), "unmatched_grid_ids": tuple(sorted(unmatched)), "resident_source_total": sum(item.value for item in resident.values()), "employment_source_total": sum(item.value for item in job.values()), "resident_matched_total": sum(item.resident_source_value for item in output), "employment_matched_total": sum(item.employment_source_value for item in output)}
    return tuple(output), metrics


def reconcile_grid_ktdb_allocation(
    residents: Iterable[GridValueRecord], employment: Iterable[GridValueRecord], grids: Iterable[BoundaryRecord],
    allocation_geometries: Iterable[AllocationGeometryRecord], codebook: Iterable[CodebookRecord], *, bbox: tuple[float, float, float, float],
) -> tuple[tuple[GridDemandRecord, ...], tuple[BoundaryRecord, ...], dict]:
    """Allocate selected SGIS grid representative points to canonical KTDB zones.

    The join is exact declared hierarchy equality; spatial candidate order is
    never used to choose a zone.  ``covers`` supplies an inclusive, stable
    convention for a point on an official polygon boundary.
    """
    resident = {item.grid_id: item for item in residents}; job = {item.grid_id: item for item in employment}
    grid_rows = tuple(grids); grid = {item.feature_id: item for item in grid_rows}
    if len(grid) != len(grid_rows): raise Stage2ReconciliationError("DUPLICATE_GRID_KEY")
    # Allocation is defined over every detailed source-scope-1 zone.  Map
    # scope classifies OD treatment, not whether a selected SGIS grid has an
    # authoritative detailed-zone identity; a zone polygon can intersect the
    # city bbox while its official centroid is outside it.
    internal = [row for row in codebook if row.is_internal]
    by_hierarchy: dict[tuple[str, ...], CodebookRecord] = {}
    for row in internal:
        if not row.administrative_hierarchy:
            raise Stage2ReconciliationError("MISSING_KTDB_ADMIN_HIERARCHY")
        if row.administrative_hierarchy in by_hierarchy:
            raise Stage2ReconciliationError("AMBIGUOUS_KTDB_ADMIN_HIERARCHY")
        by_hierarchy[row.administrative_hierarchy] = row
    geometry_rows = tuple(allocation_geometries)
    geometry_to_zone: dict[str, CodebookRecord] = {}
    for row in geometry_rows:
        target = by_hierarchy.get(row.hierarchy)
        if target is not None:
            geometry_to_zone[row.feature_id] = target
    missing = sorted(set(by_hierarchy) - {row.hierarchy for row in geometry_rows})
    ambiguous = sorted({row.hierarchy for row in geometry_rows if row.hierarchy in by_hierarchy and sum(other.hierarchy == row.hierarchy for other in geometry_rows) != 1})
    if missing: raise Stage2ReconciliationError("MISSING_KTDB_ALLOCATION_GEOMETRY_HIERARCHY")
    if ambiguous: raise Stage2ReconciliationError("AMBIGUOUS_KTDB_ALLOCATION_GEOMETRY_HIERARCHY")
    matched_geometries = tuple(row for row in geometry_rows if row.feature_id in geometry_to_zone)
    try:
        from shapely.geometry.base import BaseGeometry
        from shapely.strtree import STRtree
        if not all(isinstance(row.geometry, BaseGeometry) for row in matched_geometries): raise ImportError
        tree = STRtree(tuple(row.geometry for row in matched_geometries))
    except ImportError as error:
        raise Stage2SourceSchemaError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
    geometries = tuple(row.geometry for row in matched_geometries)
    index_by_identity = {id(geometry): index for index, geometry in enumerate(geometries)}
    west, south, east, north = bbox
    selected = [item for item in grid.values() if item.longitude is not None and item.latitude is not None and west <= item.longitude <= east and south <= item.latitude <= north]
    output = []; unmatched = []; ambiguous_grid = []
    for item in sorted(selected, key=lambda value: value.feature_id):
        queried = tree.query(item.geometry)
        candidates = []
        for value in queried:
            index = int(value) if isinstance(value, int) or hasattr(value, "__index__") else index_by_identity[id(value)]
            row = matched_geometries[index]
            if row.geometry.covers(item.geometry): candidates.append(row)
        if len(candidates) == 0: unmatched.append(item.feature_id); continue
        if len(candidates) != 1: ambiguous_grid.append(item.feature_id); continue
        geometry = candidates[0]; zone = geometry_to_zone[geometry.feature_id]
        r, j = resident.get(item.feature_id), job.get(item.feature_id)
        output.append(GridDemandRecord(item.feature_id, zone.canonical_zone_id, r.value if r else 0, j.value if j else 0, item.longitude or 0.0, item.latitude or 0.0, tuple(value for value in (r.source_lineage if r else None, j.source_lineage if j else None, f"grid:{item.feature_id}", f"ktdb_zone:{zone.canonical_zone_id}", f"allocation_geometry:{geometry.feature_id}") if value)))
    if unmatched: raise Stage2ReconciliationError(f"UNMAPPED_SGIS_GRID:{unmatched[0]}")
    if ambiguous_grid: raise Stage2ReconciliationError(f"AMBIGUOUS_SGIS_GRID_ALLOCATION:{ambiguous_grid[0]}")
    canonical = {row.canonical_zone_id: row for row in geometry_to_zone.values()}
    if len(canonical) != len(geometry_to_zone): raise Stage2ReconciliationError("DUPLICATE_CANONICAL_KTDB_ALLOCATION_ZONE")
    zones = tuple(sorted((BoundaryRecord(zone.canonical_zone_id, geometry.geometry, geometry.source_crs, source_receipt_id=geometry.source_receipt_id) for geometry in matched_geometries for zone in (geometry_to_zone[geometry.feature_id],)), key=lambda row: row.feature_id))
    metrics = {"input_grid_count": len(grid), "retained_bbox_count": len(selected), "dropped_bbox_count": len(grid)-len(selected), "zone_assigned_count": len(output), "unmatched_grid_count": 0, "ambiguous_grid_count": 0, "positive_grid_count": sum((resident.get(row.grid_id).value if resident.get(row.grid_id) else 0) > 0 or (job.get(row.grid_id).value if job.get(row.grid_id) else 0) > 0 for row in output), "positive_grid_assigned_count": sum((row.resident_source_value > 0 or row.employment_source_value > 0) for row in output), "resident_source_total": sum(item.value for item in resident.values()), "employment_source_total": sum(item.value for item in job.values()), "resident_matched_total": sum(item.resident_source_value for item in output), "employment_matched_total": sum(item.employment_source_value for item in output), "ktdb_hierarchy_matched_count": len(geometry_to_zone), "ktdb_hierarchy_unmatched_count": 0, "ktdb_hierarchy_ambiguous_count": 0, "membership_rule": "GRID_REPRESENTATIVE_POINT_COVERS_OFFICIAL_ALLOCATION_POLYGON"}
    return tuple(output), zones, metrics


def classify_codebook_map_scope(codebook: Iterable[CodebookRecord], centroids: Iterable[ZoneCentroidRecord], *, bbox: tuple[float, float, float, float]) -> tuple[tuple[CodebookRecord, ...], dict]:
    """Separate source scope from map scope using official KTDB centroids."""
    west, south, east, north = bbox
    codebook_rows = tuple(sorted(codebook, key=lambda value: value.source_zone_code))
    centroid_rows = tuple(centroids)
    by_zone = {row.source_zone_code: row for row in centroid_rows}
    if len(by_zone) != len(centroid_rows):
        raise Stage2ReconciliationError("DUPLICATE_KTDB_CENTROID_ZONE_ID")
    known = {row.source_zone_code for row in codebook_rows}
    unknown = sorted(set(by_zone) - known)
    if unknown:
        raise Stage2ReconciliationError(f"UNKNOWN_KTDB_CENTROID_ZONE_ID:{','.join(unknown)}")
    output = []
    missing_scope1: list[str] = []
    for row in codebook_rows:
        if not row.is_internal:
            scope = "EXTERNAL_AGGREGATE"
        else:
            point = by_zone.get(row.source_zone_code)
            if point is None:
                missing_scope1.append(row.source_zone_code)
                continue
            scope = "MAP_INTERNAL" if west <= point.longitude <= east and south <= point.latitude <= north else "OUT_OF_BBOX_SCOPE1"
        output.append(CodebookRecord(row.source_zone_code, row.canonical_zone_id, row.zone_name, row.is_internal, row.source_receipt_id, row.source_lineage, row.source_scope or ("1" if row.is_internal else "2"), scope, row.administrative_hierarchy))
    if missing_scope1:
        raise Stage2ReconciliationError(f"MISSING_KTDB_SCOPE1_CENTROID:{','.join(sorted(missing_scope1))}")
    metrics = {"scope1_total_zones": sum(row.is_internal for row in output), "scope1_internal_to_bbox": sum(row.map_scope == "MAP_INTERNAL" for row in output), "scope1_outside_bbox": sum(row.map_scope == "OUT_OF_BBOX_SCOPE1" for row in output), "scope2_external_zones": sum(row.map_scope == "EXTERNAL_AGGREGATE" for row in output), "centroid_zone_ids_read": len(centroid_rows), "centroid_zone_ids_matched": sum(row.is_internal and row.source_zone_code in by_zone for row in codebook_rows), "centroid_zone_ids_unmatched": len(missing_scope1), "centroid_duplicate_zone_ids": 0}
    return tuple(output), metrics


def classify_codebook_map_scope_by_geometry(codebook: Iterable[CodebookRecord], geometries: Iterable[AllocationGeometryRecord], *, bbox: tuple[float, float, float, float]) -> tuple[tuple[CodebookRecord, ...], dict]:
    """Classify detailed map scope from authoritative polygons, not names.

    A polygon that intersects (including only touching) the configured bbox is
    map-internal.  Its coverage is tracked separately because SGIS selected
    grids—not whole-zone geometry—remain the marginal-domain boundary.
    """
    try:
        from shapely.geometry import box
    except ImportError as error:
        raise Stage2SourceSchemaError("STAGE2_GEOSPATIAL_RUNTIME_REQUIRED") from error
    west, south, east, north = bbox; map_box = box(west, south, east, north)
    rows = tuple(sorted(codebook, key=lambda row: row.source_zone_code)); source = tuple(geometries)
    by_hierarchy: dict[tuple[str, ...], AllocationGeometryRecord] = {}
    for geometry in source:
        if geometry.hierarchy in by_hierarchy: raise Stage2ReconciliationError("AMBIGUOUS_KTDB_ALLOCATION_GEOMETRY_HIERARCHY")
        by_hierarchy[geometry.hierarchy] = geometry
    output=[]; missing=[]; full=partial=outside=0
    for row in rows:
        if not row.is_internal:
            scope="EXTERNAL_AGGREGATE"
        else:
            geometry=by_hierarchy.get(row.administrative_hierarchy)
            if geometry is None: missing.append(row.source_zone_code); continue
            if geometry.geometry.intersects(map_box):
                scope="MAP_INTERNAL"
                if map_box.covers(geometry.geometry): full += 1
                else: partial += 1
            else:
                scope="OUT_OF_BBOX_SCOPE1"; outside += 1
        output.append(CodebookRecord(row.source_zone_code,row.canonical_zone_id,row.zone_name,row.is_internal,row.source_receipt_id,row.source_lineage,row.source_scope or ("1" if row.is_internal else "2"),scope,row.administrative_hierarchy))
    if missing: raise Stage2ReconciliationError(f"MISSING_KTDB_ALLOCATION_GEOMETRY:{','.join(sorted(missing))}")
    metrics={"scope1_total_zones":sum(row.is_internal for row in output),"scope1_fully_internal":full,"scope1_partially_internal":partial,"scope1_internal_to_bbox":full+partial,"scope1_outside_bbox":outside,"scope2_external_zones":sum(row.map_scope=="EXTERNAL_AGGREGATE" for row in output),"geometry_hierarchy_matched":sum(row.is_internal for row in output),"membership_rule":"AUTHORITATIVE_ZONE_POLYGON_INTERSECTS_CONFIGURED_BBOX","evidence":"ZONE_POLYGON"}
    return tuple(output),metrics


def reconcile_od_codebook(records: Iterable[NormalizedODRecord], codebook: Iterable[CodebookRecord]) -> tuple[tuple[NormalizedODRecord, ...], dict]:
    mapping = {item.source_zone_code: item for item in codebook}; output = []
    unmatched_origin: set[str] = set(); unmatched_destination: set[str] = set()
    for record in records:
        origin, destination = mapping.get(record.origin_source_code), mapping.get(record.destination_source_code)
        if origin is None: unmatched_origin.add(record.origin_source_code)
        if destination is None: unmatched_destination.add(record.destination_source_code)
        if origin is None or destination is None:
            classification = "UNMATCHED"
        elif (origin.map_scope or ("MAP_INTERNAL" if origin.is_internal else "EXTERNAL_AGGREGATE")) == "MAP_INTERNAL" and (destination.map_scope or ("MAP_INTERNAL" if destination.is_internal else "EXTERNAL_AGGREGATE")) == "MAP_INTERNAL": classification = "INTERNAL_INTERNAL"
        elif (origin.map_scope or ("MAP_INTERNAL" if origin.is_internal else "EXTERNAL_AGGREGATE")) == "MAP_INTERNAL": classification = "INTERNAL_EXTERNAL"
        elif (destination.map_scope or ("MAP_INTERNAL" if destination.is_internal else "EXTERNAL_AGGREGATE")) == "MAP_INTERNAL": classification = "EXTERNAL_INTERNAL"
        else: classification = "EXTERNAL_EXTERNAL"
        output.append(NormalizedODRecord(record.origin_source_code, record.destination_source_code, record.flow, record.same_zone, origin.canonical_zone_id if origin else None, destination.canonical_zone_id if destination else None, classification, record.source_receipt_id, record.source_lineage))
    ordered = tuple(sorted(output, key=lambda item: (item.origin_source_code, item.destination_source_code, item.source_lineage)))
    metrics = {"input_od_rows": len(ordered), "unique_origin_codes": len({item.origin_source_code for item in ordered}), "unique_destination_codes": len({item.destination_source_code for item in ordered}), "matched_rows": sum(item.classification != "UNMATCHED" for item in ordered), "unmatched_origin_codes": tuple(sorted(unmatched_origin)), "unmatched_destination_codes": tuple(sorted(unmatched_destination)), "duplicate_codebook_mappings": 0, "ambiguous_mappings": 0, "invalid_flows": 0, "flow_totals_by_classification": {key: sum(item.flow for item in ordered if item.classification == key) for key in ("INTERNAL_INTERNAL", "INTERNAL_EXTERNAL", "EXTERNAL_INTERNAL", "EXTERNAL_EXTERNAL", "UNMATCHED")}}
    return ordered, metrics


def build_normalized_sources_from_runtime(runtime: Stage2SourceRuntime) -> Stage2NormalizedSources:
    """Compose existing P0-B2 raw readers and reconcilers for production B2.

    This is intentionally only a dispatcher/reconciliation orchestrator.
    Parsing, CRS handling, spatial matching, code mapping, and classification
    remain in the pre-existing authoritative functions below and above.
    """
    if not isinstance(runtime, Stage2SourceRuntime):
        raise Stage2SourceSchemaError("INVALID_STAGE2_SOURCE_RUNTIME")
    if not isinstance(runtime.data_root, Path):
        raise Stage2SourceSchemaError("INVALID_STAGE2_SOURCE_RUNTIME")
    if len(runtime.grid_bbox) != 4 or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in runtime.grid_bbox):
        raise Stage2SourceSchemaError("INVALID_STAGE2_GRID_BBOX")
    west, south, east, north = runtime.grid_bbox
    if west > east or south > north:
        raise Stage2SourceSchemaError("INVALID_STAGE2_GRID_BBOX")
    by_type: dict[Stage2SourceType, TypedSourceReceipt] = {}
    for receipt in runtime.receipts:
        validate_typed_receipt(receipt)
        if receipt.source_type not in {*RAW_RUNTIME_SOURCE_TYPES, Stage2SourceType.KTDB_ZONE_CENTROID, Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY}:
            raise Stage2SourceSchemaError("STAGE2_SOURCE_TYPE_NOT_PARSABLE_IN_P0_B2")
        if receipt.source_type in by_type:
            raise Stage2ReconciliationError("DUPLICATE_STAGE2_RUNTIME_RECEIPT_TYPE")
        by_type[receipt.source_type] = receipt
    required_types = required_runtime_source_types(runtime.receipts)
    if set(by_type) != set(required_types):
        missing = sorted(kind.value for kind in set(required_types) - set(by_type))
        raise Stage2SourceSchemaError(f"MISSING_STAGE2_RUNTIME_SOURCE:{','.join(missing)}")

    options = by_type[Stage2SourceType.COMMUTE_OD_CODEBOOK].parser_options or {}
    allocation_mode = options.get("allocation_geometry_source") == "KTDB_ZONE_ALLOCATION_GEOMETRY"
    polygon_scope_mode = options.get("map_scope_geometry_source") == "KTDB_ZONE_ALLOCATION_GEOMETRY"
    # The legacy administrative source remains a required, hash-verified
    # receipt for compatibility and B2 provenance.  Allocation mode instead
    # consumes the separately declared historical KTDB geometry, so avoid
    # materializing an unused nationwide geometry collection.
    loaded = {}
    for kind in required_types:
        if (allocation_mode or polygon_scope_mode) and kind in {Stage2SourceType.ADMIN_ZONE_BOUNDARY, Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY}:
            continue
        loader_options = {"bbox": tuple(float(value) for value in runtime.grid_bbox)} if kind is Stage2SourceType.SGIS_GRID_BOUNDARY else {}
        loaded[kind] = load_runtime_source(by_type[kind], data_root=runtime.data_root, **loader_options)
    codebook = loaded[Stage2SourceType.COMMUTE_OD_CODEBOOK]
    # Scope selection is an explicit runtime input.  It is applied before any
    # bbox-derived map classification or grid reconciliation, so a declared
    # allowlist can never be expanded by the map extent.
    target_scope = runtime.target_scope
    if target_scope is not None:
        if not isinstance(target_scope, Mapping) or target_scope.get("scope_mode") != "EXPLICIT_ZONE_ALLOWLIST":
            raise Stage2SourceSchemaError("UNSUPPORTED_RUNTIME_TARGET_SCOPE")
        ids = target_scope.get("zone_ids")
        municipalities = target_scope.get("municipality_by_zone")
        counts = target_scope.get("expected_municipality_counts")
        if not isinstance(ids, (list, tuple)) or not isinstance(municipalities, Mapping) or not isinstance(counts, Mapping):
            raise Stage2SourceSchemaError("MISSING_EXPLICIT_ZONE_ALLOWLIST")
        codebook, scope_metrics = apply_explicit_zone_allowlist(codebook, zone_ids=ids, municipality_by_zone=municipalities, expected_counts=counts)
    else:
        scope_metrics = {}
    allocation_geometry = None
    if polygon_scope_mode or allocation_mode:
        allocation_geometry = load_runtime_source(by_type[Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY], data_root=runtime.data_root, bbox=tuple(float(value) for value in runtime.grid_bbox))
    if options.get("map_scope_geometry_source") == "KTDB_ZONE_CENTROID":
        codebook, scope_metrics = classify_codebook_map_scope(codebook, loaded[Stage2SourceType.KTDB_ZONE_CENTROID], bbox=tuple(float(value) for value in runtime.grid_bbox))
    elif polygon_scope_mode:
        codebook, scope_metrics = classify_codebook_map_scope_by_geometry(codebook, allocation_geometry, bbox=tuple(float(value) for value in runtime.grid_bbox))
    elif target_scope is not None:
        # The allowlist has already established map scope; bbox remains only a
        # source-read window and must not replace the selected target set.
        pass
    if runtime.reconciled_target_geometries is not None:
        target_ids = [row.source_zone_code for row in codebook if row.map_scope == "MAP_INTERNAL"]
        grids, allocation_zones, sgis_metrics = reconcile_grid_resolved_target_geometry(
            loaded[Stage2SourceType.SGIS_RESIDENT_GRID], loaded[Stage2SourceType.SGIS_EMPLOYMENT_GRID],
            loaded[Stage2SourceType.SGIS_GRID_BOUNDARY], runtime.reconciled_target_geometries, target_ids,
            bbox=tuple(float(value) for value in runtime.grid_bbox),
        )
    elif allocation_mode:
        grids, allocation_zones, sgis_metrics = reconcile_grid_ktdb_allocation(
            loaded[Stage2SourceType.SGIS_RESIDENT_GRID],
            loaded[Stage2SourceType.SGIS_EMPLOYMENT_GRID],
            loaded[Stage2SourceType.SGIS_GRID_BOUNDARY],
            allocation_geometry, codebook,
            bbox=tuple(float(value) for value in runtime.grid_bbox),
        )
    else:
        grids, sgis_metrics = reconcile_grid_admin(
            loaded[Stage2SourceType.SGIS_RESIDENT_GRID],
            loaded[Stage2SourceType.SGIS_EMPLOYMENT_GRID],
            loaded[Stage2SourceType.SGIS_GRID_BOUNDARY],
            loaded[Stage2SourceType.ADMIN_ZONE_BOUNDARY],
            bbox=tuple(float(value) for value in runtime.grid_bbox),
        )
        allocation_zones = loaded[Stage2SourceType.ADMIN_ZONE_BOUNDARY]
    od_rows, od_metrics = reconcile_od_codebook(loaded[Stage2SourceType.COMMUTE_OD], codebook)
    od_metrics = {**od_metrics, "map_scope": scope_metrics}
    return build_normalized_sources(
        grid_demand_records=grids,
        zones=allocation_zones,
        od_records=od_rows,
        sgis_metrics=sgis_metrics,
        od_metrics=od_metrics,
        receipts=tuple(by_type[kind] for kind in required_types),
    )


def build_normalized_sources(*, grid_demand_records: Iterable[GridDemandRecord], zones: Iterable[BoundaryRecord], od_records: Iterable[NormalizedODRecord], sgis_metrics: Mapping[str, object], od_metrics: Mapping[str, object], receipts: Iterable[TypedSourceReceipt]) -> Stage2NormalizedSources:
    """Create the P0-B3 handoff without executing any demand policy."""
    receipt_rows = tuple(receipts)
    provenance = {row.source_id: {"source_type": row.source_type.value, "version": row.version, "expected_sha256": row.expected_sha256, "approval_status": row.approval_status} for row in receipt_rows}
    return Stage2NormalizedSources(tuple(sorted(grid_demand_records, key=lambda item: item.grid_id)), tuple(sorted(zones, key=lambda item: item.feature_id)), tuple(sorted(od_records, key=lambda item: (item.origin_source_code, item.destination_source_code, item.source_lineage))), {"sgis": dict(sgis_metrics), "od": dict(od_metrics)}, provenance)
