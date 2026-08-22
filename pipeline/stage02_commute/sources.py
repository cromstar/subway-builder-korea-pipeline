"""Typed raw-source adapters and reconciliation for Stage 2.

This module stops at normalized source records.  It never scales marginals,
filters external O/D flows, balances O/D, allocates buildings, or routes.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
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
class CodebookRecord:
    source_zone_code: str
    canonical_zone_id: str
    zone_name: str
    is_internal: bool
    source_receipt_id: str
    source_lineage: str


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


@dataclass(frozen=True)
class Stage2SourceRuntime:
    """The one explicit raw B2 input state used by preflight and execution."""
    receipts: tuple[TypedSourceReceipt, ...]
    data_root: Path
    grid_bbox: tuple[float, float, float, float]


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


def _read_vector(path: Path):
    if path.suffix.lower() != ".zip":
        return _geodataframe(path)
    with tempfile.TemporaryDirectory(prefix="stage2-source-") as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                target = (root / member.filename).resolve()
                if root.resolve() not in target.parents and target != root.resolve():
                    raise Stage2SourceSchemaError("UNSAFE_SOURCE_ARCHIVE")
            archive.extractall(root)
        shapes = sorted(root.rglob("*.shp"))
        if len(shapes) != 1:
            raise Stage2SourceSchemaError("AMBIGUOUS_VECTOR_SOURCE")
        return _geodataframe(shapes[0])


def load_grid_boundary(receipt: TypedSourceReceipt, path: Path) -> tuple[BoundaryRecord, ...]:
    _expect_type(receipt, Stage2SourceType.SGIS_GRID_BOUNDARY)
    if receipt.format not in {"SGIS_100M_SHAPEFILE", "SGIS_GRID_BOUNDARY"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_GRID_BOUNDARY_FORMAT")
    frame = _read_vector(path)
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


def load_admin_boundary(receipt: TypedSourceReceipt, path: Path, *, zone_code_field: str = "ADM_CD", zone_name_field: str = "ADM_NM") -> tuple[BoundaryRecord, ...]:
    _expect_type(receipt, Stage2SourceType.ADMIN_ZONE_BOUNDARY)
    if receipt.format not in {"SGIS_ADMIN_SHAPEFILE", "ADMIN_BOUNDARY"}:
        raise Stage2SourceSchemaError("UNSUPPORTED_ADMIN_BOUNDARY_FORMAT")
    frame = _read_vector(path)
    if frame.crs is None: raise Stage2SourceSchemaError("MISSING_SOURCE_CRS")
    required = {zone_code_field, zone_name_field}
    if not required <= set(frame.columns): raise Stage2SourceSchemaError("MISSING_ADMIN_BOUNDARY_COLUMNS")
    if frame.geometry.isna().any() or not frame.geometry.is_valid.all(): raise Stage2SourceSchemaError("INVALID_ADMIN_BOUNDARY_GEOMETRY")
    frame = frame.to_crs("EPSG:4326"); seen: set[str] = set(); output = []
    for index, row in frame.iterrows():
        zone = str(row[zone_code_field]).strip()
        if not zone or zone in seen: raise Stage2ReconciliationError(f"DUPLICATE_ZONE_KEY:{zone}")
        seen.add(zone); point = row.geometry.representative_point()
        output.append(BoundaryRecord(zone, row.geometry, str(frame.crs), float(point.x), float(point.y), str(row[zone_name_field]).strip(), receipt.source_id))
    return tuple(sorted(output, key=lambda item: item.feature_id))


def _open_od_csv(path: Path):
    if path.suffix.lower() != ".zip": return path.open("r", encoding="utf-8-sig", newline="")
    archive = zipfile.ZipFile(path); members = [member for member in archive.namelist() if member.lower().endswith(".csv")]
    if len(members) != 1:
        archive.close(); raise Stage2SourceSchemaError("AMBIGUOUS_OD_ARCHIVE_CSV")
    return io.TextIOWrapper(archive.open(members[0]), encoding="utf-8-sig", newline="")


def load_commute_od(receipt: TypedSourceReceipt, path: Path) -> tuple[NormalizedODRecord, ...]:
    _expect_type(receipt, Stage2SourceType.COMMUTE_OD)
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
    if receipt.format == "KTDB_ZONE_CODEBOOK_XLSX":
        try:
            from openpyxl import load_workbook
        except ImportError as error:
            raise RuntimeError("STAGE2_XLSX_RUNTIME_REQUIRED") from error
        workbook = load_workbook(path, read_only=True, data_only=True)
        if "존체계" not in workbook.sheetnames: raise Stage2SourceSchemaError("MISSING_CODEBOOK_SHEET")
        rows = list(workbook["존체계"].iter_rows(min_row=2, values_only=True))
        output = []
        for row_number, row in enumerate(rows, 2):
            if len(row) < 6: raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            sido, sigungu, dong, zone_id, national_zone_id, scope = row[:6]
            code = str(zone_id).strip(); canonical = str(national_zone_id if national_zone_id is not None else zone_id).strip()
            name = " ".join(str(value).strip() for value in (sido, sigungu, dong) if value is not None and str(value).strip())
            if not code or not canonical or not name or scope not in (0, 1): raise Stage2SourceSchemaError(f"INVALID_CODEBOOK_ROW:row={row_number}")
            output.append(CodebookRecord(code, canonical, name, scope == 1, receipt.source_id, f"{receipt.source_id}:row:{row_number}"))
        codes = [row.source_zone_code for row in output]
        if len(codes) != len(set(codes)): raise Stage2ReconciliationError("DUPLICATE_CODEBOOK_MAPPING")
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


def dispatch_source(receipt: TypedSourceReceipt, path: Path, **options):
    """Dispatch by declared receipt type; callers never infer from extension."""
    if receipt.source_type is Stage2SourceType.SGIS_RESIDENT_GRID:
        return load_sgis_metric_csv(receipt, path, metric_code=options.get("metric_code", "to_in_001"), metric_name="resident")
    if receipt.source_type is Stage2SourceType.SGIS_EMPLOYMENT_GRID:
        return load_sgis_metric_csv(receipt, path, metric_code=options.get("metric_code", "to_em_020"), metric_name="employment")
    if receipt.source_type is Stage2SourceType.SGIS_GRID_BOUNDARY:
        return load_grid_boundary(receipt, path)
    if receipt.source_type is Stage2SourceType.ADMIN_ZONE_BOUNDARY:
        return load_admin_boundary(receipt, path, zone_code_field=options.get("zone_code_field", "ADM_CD"), zone_name_field=options.get("zone_name_field", "ADM_NM"))
    if receipt.source_type is Stage2SourceType.COMMUTE_OD:
        return load_commute_od(receipt, path)
    if receipt.source_type is Stage2SourceType.COMMUTE_OD_CODEBOOK:
        return load_od_codebook(receipt, path)
    raise Stage2SourceSchemaError("STAGE2_SOURCE_TYPE_NOT_PARSABLE_IN_P0_B2")


def load_runtime_source(receipt: TypedSourceReceipt, *, data_root: Path, **options):
    """Resolve/hash-check a typed receipt and invoke its declared adapter."""
    return dispatch_source(receipt, resolve_and_verify(receipt, data_root), **options)


def reconcile_grid_admin(residents: Iterable[GridValueRecord], employment: Iterable[GridValueRecord], grids: Iterable[BoundaryRecord], zones: Iterable[BoundaryRecord], *, bbox: tuple[float, float, float, float]) -> tuple[tuple[GridDemandRecord, ...], dict]:
    resident_rows, job_rows, grid_rows = tuple(residents), tuple(employment), tuple(grids)
    resident = {item.grid_id: item for item in resident_rows}; job = {item.grid_id: item for item in job_rows}; grid = {item.feature_id: item for item in grid_rows}
    if len(grid) != len(grid_rows): raise Stage2ReconciliationError("DUPLICATE_GRID_KEY")
    west, south, east, north = bbox
    selected = [item for item in grid.values() if item.longitude is not None and item.latitude is not None and west <= item.longitude <= east and south <= item.latitude <= north]
    zone_list = tuple(zones); output = []; unmatched = []
    for item in sorted(selected, key=lambda value: value.feature_id):
        candidates = [zone for zone in zone_list if zone.geometry.covers(item.geometry)]
        if len(candidates) != 1: unmatched.append(item.feature_id); continue
        zone = candidates[0]; r = resident.get(item.feature_id); j = job.get(item.feature_id)
        output.append(GridDemandRecord(item.feature_id, zone.feature_id, r.value if r else 0, j.value if j else 0, item.longitude or 0.0, item.latitude or 0.0, tuple(value for value in (r.source_lineage if r else None, j.source_lineage if j else None, f"grid:{item.feature_id}", f"zone:{zone.feature_id}") if value)))
    metrics = {"input_grid_count": len(grid), "retained_bbox_count": len(selected), "dropped_bbox_count": len(grid) - len(selected), "zone_assigned_count": len(output), "unmatched_grid_count": len(unmatched), "unmatched_grid_ids": tuple(sorted(unmatched)), "resident_source_total": sum(item.value for item in resident.values()), "employment_source_total": sum(item.value for item in job.values()), "resident_matched_total": sum(item.resident_source_value for item in output), "employment_matched_total": sum(item.employment_source_value for item in output)}
    return tuple(output), metrics


def reconcile_od_codebook(records: Iterable[NormalizedODRecord], codebook: Iterable[CodebookRecord]) -> tuple[tuple[NormalizedODRecord, ...], dict]:
    mapping = {item.source_zone_code: item for item in codebook}; output = []
    unmatched_origin: set[str] = set(); unmatched_destination: set[str] = set()
    for record in records:
        origin, destination = mapping.get(record.origin_source_code), mapping.get(record.destination_source_code)
        if origin is None: unmatched_origin.add(record.origin_source_code)
        if destination is None: unmatched_destination.add(record.destination_source_code)
        if origin is None or destination is None:
            classification = "UNMATCHED"
        elif origin.is_internal and destination.is_internal: classification = "INTERNAL_INTERNAL"
        elif origin.is_internal: classification = "INTERNAL_EXTERNAL"
        elif destination.is_internal: classification = "EXTERNAL_INTERNAL"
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
        if receipt.source_type not in RAW_RUNTIME_SOURCE_TYPES:
            raise Stage2SourceSchemaError("STAGE2_SOURCE_TYPE_NOT_PARSABLE_IN_P0_B2")
        if receipt.source_type in by_type:
            raise Stage2ReconciliationError("DUPLICATE_STAGE2_RUNTIME_RECEIPT_TYPE")
        by_type[receipt.source_type] = receipt
    if set(by_type) != set(RAW_RUNTIME_SOURCE_TYPES):
        missing = sorted(kind.value for kind in set(RAW_RUNTIME_SOURCE_TYPES) - set(by_type))
        raise Stage2SourceSchemaError(f"MISSING_STAGE2_RUNTIME_SOURCE:{','.join(missing)}")

    loaded = {
        kind: load_runtime_source(by_type[kind], data_root=runtime.data_root)
        for kind in RAW_RUNTIME_SOURCE_TYPES
    }
    grids, sgis_metrics = reconcile_grid_admin(
        loaded[Stage2SourceType.SGIS_RESIDENT_GRID],
        loaded[Stage2SourceType.SGIS_EMPLOYMENT_GRID],
        loaded[Stage2SourceType.SGIS_GRID_BOUNDARY],
        loaded[Stage2SourceType.ADMIN_ZONE_BOUNDARY],
        bbox=tuple(float(value) for value in runtime.grid_bbox),
    )
    od_rows, od_metrics = reconcile_od_codebook(
        loaded[Stage2SourceType.COMMUTE_OD],
        loaded[Stage2SourceType.COMMUTE_OD_CODEBOOK],
    )
    return build_normalized_sources(
        grid_demand_records=grids,
        zones=loaded[Stage2SourceType.ADMIN_ZONE_BOUNDARY],
        od_records=od_rows,
        sgis_metrics=sgis_metrics,
        od_metrics=od_metrics,
        receipts=tuple(by_type[kind] for kind in RAW_RUNTIME_SOURCE_TYPES),
    )


def build_normalized_sources(*, grid_demand_records: Iterable[GridDemandRecord], zones: Iterable[BoundaryRecord], od_records: Iterable[NormalizedODRecord], sgis_metrics: Mapping[str, object], od_metrics: Mapping[str, object], receipts: Iterable[TypedSourceReceipt]) -> Stage2NormalizedSources:
    """Create the P0-B3 handoff without executing any demand policy."""
    receipt_rows = tuple(receipts)
    provenance = {row.source_id: {"source_type": row.source_type.value, "version": row.version, "expected_sha256": row.expected_sha256, "approval_status": row.approval_status} for row in receipt_rows}
    return Stage2NormalizedSources(tuple(sorted(grid_demand_records, key=lambda item: item.grid_id)), tuple(sorted(zones, key=lambda item: item.feature_id)), tuple(sorted(od_records, key=lambda item: (item.origin_source_code, item.destination_source_code, item.source_lineage))), {"sgis": dict(sgis_metrics), "od": dict(od_metrics)}, provenance)
