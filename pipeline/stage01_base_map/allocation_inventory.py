"""Lossless, strategy-specific Stage 1 allocation preparation.

This module deliberately produces an internal contract only.  It is not the
renderer schema and it does not write a Stage 2 companion artifact.  The
semantics are ports of the production-used SEL and TAE preparation scripts
identified by P0-A6E.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from statistics import median
from typing import Any, Iterable, Mapping, Protocol, Sequence

from .matching import GeometryOps, MergedBuilding
from .strategies import BuildingStrategy, parse_building_strategy


ALLOCATION_INVENTORY_SCHEMA_VERSION = "stage01-lossless-allocation-inventory/v1"
_SEL_CLASS_PRIORITY = {"education": 100, "healthcare": 95, "transport": 90, "civic": 85, "commercial": 80, "industrial": 75, "visitor": 70, "residential": 65, "other_building": 30, "other_landuse": 20, "other": 10, "unclassified": 0}
_SEL_GENERIC_BUILDINGS = {"", "yes", "no", "roof", "construction", "proposed"}
_SEL_FACILITY_FIELDS = ("amenity", "healthcare", "shop", "office", "tourism", "leisure", "aeroway", "railway", "public_transport")
_SEL_CLASS_FACTORS = {
    "residential": (1.00, 0.12), "commercial": (0.08, 1.00), "industrial": (0.01, 1.00),
    "education": (0.03, 0.90), "healthcare": (0.02, 1.00), "transport": (0.01, 0.80),
    "visitor": (0.05, 0.60), "civic": (0.02, 0.80), "other_building": (0.60, 0.60),
    "other_landuse": (0.50, 0.50), "other": (0.50, 0.50), "unclassified": (0.60, 0.60),
}
_SEL_MATCH_CONFIDENCE = {"explicit_building": 1.00, "facility": 0.90, "landuse": 0.75, "other": 0.55, "none": 0.40}
_SEL_AMBIGUOUS = {"other_building", "other_landuse", "other", "unclassified"}
_TAE_RESIDENTIAL_CODES = {"01000", "01003", "02000"}
_TAE_WORKPLACE_CODES = {"03000", "04000", "05000", "06000", "07000", "08000", "09000", "10000", "11000", "12000", "13000", "14000", "15000", "16000", "17000", "18000", "19000", "20000", "21000", "22000", "23000", "24000", "25000", "26000", "27000", "29000", "Z3000", "Z5000", "Z6000", "Z8000", "Z9000"}
_TAE_EXCLUDED_CODES = {"28000"}
_TAE_OSM_RESIDENTIAL = {"house", "apartments", "residential", "detached", "semidetached_house", "terrace", "dormitory"}
_TAE_WORK_LANDUSE = {"commercial", "retail", "industrial", "institutional", "education"}


class AllocationMetricOps(Protocol):
    """Approved allocation geometry boundary: values are EPSG:5179 metric."""
    def metric_area(self, geometry: dict[str, Any]) -> float: ...
    def metric_point_on_surface(self, geometry: dict[str, Any]) -> tuple[float, float]: ...
    def covers_point(self, geometry: dict[str, Any], point: tuple[float, float]) -> bool: ...


@dataclass(frozen=True)
class AllocationUsageFeature:
    """An approved legacy usage-area record, not raw universal landuse output."""
    geometry: dict[str, Any]
    properties: Mapping[str, Any]


@dataclass(frozen=True)
class AllocationPreparationContext:
    """Explicit strategy input required for legacy spatial classification/repair."""
    usage_features: tuple[AllocationUsageFeature, ...] = ()
    metric_crs: str = "EPSG:5179"
    strategy_metadata: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class LosslessAllocationBuilding:
    building_id: str
    geometry: dict[str, Any]
    allocation_point: tuple[float, float]
    allocation_point_crs: str
    footprint_area_m2: float
    source_lineage: Mapping[str, str]
    strategy: str
    strategy_data: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AllocationInventory:
    schema_version: str
    strategy: str
    records: tuple[LosslessAllocationBuilding, ...]
    semantic_signature: str
    metrics: Mapping[str, Any]


def prepare_allocation_inventory(*, records: Iterable[MergedBuilding], strategy: BuildingStrategy | str,
                                 geometry_ops: AllocationMetricOps, context: AllocationPreparationContext) -> AllocationInventory:
    """Prepare a final-set-independent rich inventory from merged buildings.

    The explicit metric adapter returns EPSG:5179 square metres/coordinates.
    No WGS84 planar area is accepted as an internal implementation shortcut.
    """
    selected = parse_building_strategy(strategy)
    if context.metric_crs != "EPSG:5179":
        raise ValueError("ALLOCATION_METRIC_CRS_MUST_BE_EPSG_5179")
    ordered = tuple(sorted(records, key=lambda item: item.merged_id))
    _validate_merged_ids(ordered)
    if selected is BuildingStrategy.OSM_PRIMARY:
        prepared = tuple(_prepare_sel(record, geometry_ops, context) for record in ordered)
    else:
        prepared = _prepare_tae(ordered, geometry_ops, context)
    validated = validate_allocation_inventory(AllocationInventory(ALLOCATION_INVENTORY_SCHEMA_VERSION, selected.value, prepared, "", {}))
    if validated["status"] != "PASS":
        raise ValueError(validated["error"])
    signature = _signature(prepared)
    return AllocationInventory(ALLOCATION_INVENTORY_SCHEMA_VERSION, selected.value, prepared, signature, {
        "record_count": len(prepared), "metric_crs": context.metric_crs,
        "strategy_metadata": dict(context.strategy_metadata or {}),
    })


def apply_inventory_exclusions(inventory: AllocationInventory, excluded_ids: Iterable[str]) -> AllocationInventory:
    excluded = {str(value) for value in excluded_ids}
    retained = tuple(item for item in inventory.records if item.building_id not in excluded)
    return AllocationInventory(inventory.schema_version, inventory.strategy, retained, _signature(retained), {
        **inventory.metrics, "excluded_count": len(inventory.records) - len(retained), "final_approved": True,
    })


def validate_allocation_inventory(inventory: AllocationInventory) -> dict[str, Any]:
    if inventory.schema_version != ALLOCATION_INVENTORY_SCHEMA_VERSION:
        return {"status": "FAIL", "error": "INVALID_ALLOCATION_INVENTORY_SCHEMA"}
    try:
        strategy = parse_building_strategy(inventory.strategy)
    except ValueError:
        return {"status": "FAIL", "error": "INVALID_ALLOCATION_STRATEGY"}
    ids = [item.building_id for item in inventory.records]
    if ids != sorted(ids) or len(ids) != len(set(ids)) or any(not value for value in ids):
        return {"status": "FAIL", "error": "INVALID_ALLOCATION_BUILDING_IDS"}
    for item in inventory.records:
        if not _finite_positive(item.footprint_area_m2) or not _valid_polygon(item.geometry) or not all(math.isfinite(v) for v in item.allocation_point):
            return {"status": "FAIL", "error": "INVALID_ALLOCATION_COMMON_FIELD"}
        if not item.source_lineage or item.allocation_point_crs != "EPSG:5179":
            return {"status": "FAIL", "error": "MISSING_ALLOCATION_LINEAGE_OR_CRS"}
        data = item.strategy_data
        if strategy is BuildingStrategy.OSM_PRIMARY:
            required = {"usage_primary_class", "usage_match_source", "residential_class_factor", "employment_class_factor", "match_confidence", "allocation_strategy_id"}
            if not required <= set(data) or any(key in data for key in ("allocation_eligible", "residential_suitable", "workplace_suitable")):
                return {"status": "FAIL", "error": "INVALID_OSM_PRIMARY_ALLOCATION_FIELDS"}
        else:
            required = {"allocation_eligible", "residential_suitable", "workplace_suitable", "general_suitable", "classification", "effective_levels", "usable_floor_area_m2", "contextual_workplace_repair", "classification_repair_policy", "allocation_strategy_id"}
            if not required <= set(data) or not _finite_positive(float(data["effective_levels"])) or not _finite_positive(float(data["usable_floor_area_m2"])):
                return {"status": "FAIL", "error": "INVALID_PUBLIC_PRIMARY_ALLOCATION_FIELDS"}
    return {"status": "PASS", "record_count": len(inventory.records), "strategy": inventory.strategy}


def _prepare_sel(record: MergedBuilding, ops: AllocationMetricOps, context: AllocationPreparationContext) -> LosslessAllocationBuilding:
    area, point = _metric_geometry(record, ops)
    winner = _sel_usage_winner(point, area, context.usage_features, ops)
    primary = str(winner.get("primary_class", "unclassified"))
    match_source = str(winner.get("match_source", "none"))
    resident_factor, employment_factor = _SEL_CLASS_FACTORS.get(primary, _SEL_CLASS_FACTORS["unclassified"])
    data = {
        "allocation_strategy_id": "SEL_OSM_USAGE_SUITABILITY_V1",
        "usage_primary_class": primary, "usage_match_source": match_source,
        "usage_classes": str(winner.get("usage_classes", "unclassified")),
        "residential_class_factor": resident_factor, "employment_class_factor": employment_factor,
        "match_confidence": _SEL_MATCH_CONFIDENCE.get(match_source, _SEL_MATCH_CONFIDENCE["none"]),
        "ambiguous_class": primary in _SEL_AMBIGUOUS,
        "weight_derivation": "footprint_area_m2*class_factor*match_confidence*stage2_sgis_cell_mix",
        "minimum_candidate_area_m2": 20.0,
    }
    return LosslessAllocationBuilding(record.merged_id, record.geometry, point, "EPSG:5179", area, dict(record.lineage), BuildingStrategy.OSM_PRIMARY.value, data)


def _prepare_tae(records: Sequence[MergedBuilding], ops: AllocationMetricOps, context: AllocationPreparationContext) -> tuple[LosslessAllocationBuilding, ...]:
    # The former ``base`` list retained every MergedBuilding, its full source
    # provenance, metric geometry result and a combined attribute dictionary
    # while the equally large output list was constructed.  Only use-code
    # level medians need a first pass; derive them without retaining records.
    observed: dict[str, list[float]] = {}
    for record in records:
        code = _text(_first_public(record, "A8", "public_use_code")).upper()
        levels, source = _tae_observed_levels(record)
        if levels is not None:
            observed.setdefault(code, []).append(levels)
    medians = {code: float(median(values)) for code, values in observed.items()}
    output: list[LosslessAllocationBuilding] = []
    for record in records:
        attrs = _combined_attributes(record)
        code = _text(_first_public(record, "A8", "public_use_code")).upper()
        observed_levels, levels_source = _tae_observed_levels(record)
        levels = observed_levels if observed_levels is not None else medians.get(code, 1.0)
        levels_source = levels_source if levels_source is not None else "MOLIT_USE_CODE_MEDIAN_OR_ONE"
        area, point = _metric_geometry(record, ops)
        residential, workplace, excluded = _tae_base_classification(attrs, code)
        contextual = _contextual_workplace_repair(point, context.usage_features, ops)
        repaired_workplace = workplace or contextual
        mixed = residential and repaired_workplace
        general = not (residential or repaired_workplace or excluded)
        classification = "EXCLUDED_STRUCTURE" if excluded else "MIXED_RESIDENTIAL_WORKPLACE_REPAIRED" if mixed else "RESIDENTIAL" if residential else "WORKPLACE_REPAIRED" if repaired_workplace else "GENERAL_UNKNOWN"
        abnormal = area > 100_000.0
        eligible = not excluded and not abnormal and area >= 40.0
        data = {
            "allocation_strategy_id": "TAE_RC3_PUBLIC_PRIMARY_REPAIRED_V1",
            "allocation_eligible": eligible, "residential_suitable": residential,
            "workplace_suitable": repaired_workplace, "general_suitable": general,
            "excluded_structure": excluded, "classification": classification,
            "effective_levels": float(levels), "levels_source": levels_source,
            "usable_floor_area_m2": area * float(levels), "area_abnormal_large": abnormal,
            "contextual_workplace_repair": contextual,
            "repaired_workplace_suitable": repaired_workplace,
            "classification_repair_policy": "OSM_FACILITY_OR_WORK_LANDUSE_POINT_WITHIN_REPAIR" if contextual else "BASELINE_CLASSIFICATION",
            "weight_derivation": "quantized_weight(footprint_area_m2,effective_levels,suitability_tier)",
        }
        output.append(LosslessAllocationBuilding(record.merged_id, record.geometry, point, "EPSG:5179", area, dict(record.lineage), BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT.value, data))
    return tuple(output)


def _metric_geometry(record: MergedBuilding, ops: AllocationMetricOps) -> tuple[float, tuple[float, float]]:
    area = float(ops.metric_area(record.geometry))
    point = tuple(float(value) for value in ops.metric_point_on_surface(record.geometry))
    if not _finite_positive(area) or len(point) != 2 or not all(math.isfinite(value) for value in point):
        raise ValueError("INVALID_METRIC_ALLOCATION_GEOMETRY")
    return area, point


def _sel_usage_winner(point: tuple[float, float], area: float, usage: Sequence[AllocationUsageFeature], ops: AllocationMetricOps) -> Mapping[str, Any]:
    candidates = []
    for feature in usage:
        if not ops.covers_point(feature.geometry, point):
            continue
        props = feature.properties
        source = _usage_match_source(props)
        primary = _text(props.get("primary_class")) or "unclassified"
        usage_area = _number(props.get("area_m2"))
        penalty = abs(math.log(usage_area / area)) if usage_area and usage_area > 0 else math.inf
        candidates.append((-{"explicit_building": 400, "facility": 300, "landuse": 200, "other": 100}[source], -_SEL_CLASS_PRIORITY.get(primary, 0), penalty, usage_area if usage_area else math.inf, _text(props.get("osm_type")) + ":" + _text(props.get("osm_id")), json.dumps(dict(props), sort_keys=True, default=str), primary, source, props))
    if not candidates:
        return {}
    best = min(candidates)
    props = dict(best[-1]); props["primary_class"] = best[-3]; props["match_source"] = best[-2]
    return props


def _usage_match_source(props: Mapping[str, Any]) -> str:
    building = _text(props.get("building")).lower()
    if (building and building not in _SEL_GENERIC_BUILDINGS) or _text(props.get("building_use") or props.get("building:use")):
        return "explicit_building"
    if any(_text(props.get(key)) for key in _SEL_FACILITY_FIELDS):
        return "facility"
    if _text(props.get("landuse")):
        return "landuse"
    return "other"


def _tae_base_classification(attrs: Mapping[str, Any], code: str) -> tuple[bool, bool, bool]:
    residential = code in _TAE_RESIDENTIAL_CODES
    workplace = code in _TAE_WORKPLACE_CODES
    excluded = code in _TAE_EXCLUDED_CODES
    building = _text(attrs.get("building")).lower()
    residential = residential or building in _TAE_OSM_RESIDENTIAL
    workplace = workplace or any(_text(attrs.get(key)) for key in ("amenity", "shop", "office", "industrial")) or _text(attrs.get("landuse")).lower() in _TAE_WORK_LANDUSE
    return residential and not excluded, workplace and not excluded, excluded


def _contextual_workplace_repair(point: tuple[float, float], usage: Sequence[AllocationUsageFeature], ops: AllocationMetricOps) -> bool:
    for feature in usage:
        if ops.covers_point(feature.geometry, point):
            props = feature.properties
            if any(_text(props.get(key)) for key in ("amenity", "shop", "office", "industrial")) or _text(props.get("landuse")).lower() in _TAE_WORK_LANDUSE:
                return True
    return False


def _tae_observed_levels(record: MergedBuilding) -> tuple[float | None, str | None]:
    value = _number(_first_public(record, "A26", "public_levels"))
    if value and value > 0: return value, "MOLIT_A26_GROUND_LEVELS"
    value = _number(_first_osm(record, "building:levels", "levels"))
    if value and value > 0: return value, "OSM_BUILDING_LEVELS"
    value = _number(_first_public(record, "A16", "public_height"))
    if value and value > 0: return value / 3.0, "MOLIT_A16_HEIGHT_DIV_3M"
    return None, None


def _first_public(record: MergedBuilding, *names: str) -> Any:
    for attrs in record.raw_source_attributes.get("public", ()):
        for name in names:
            if attrs.get(name) is not None: return attrs[name]
    return None


def _first_osm(record: MergedBuilding, *names: str) -> Any:
    for attrs in record.raw_source_attributes.get("osm", ()):
        for name in names:
            if attrs.get(name) is not None: return attrs[name]
    return None


def _combined_attributes(record: MergedBuilding) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for source in ("public", "osm"):
        for attrs in record.raw_source_attributes.get(source, ()):
            for key, value in attrs.items():
                if key not in result or not _text(result[key]): result[key] = value
    return result


def _validate_merged_ids(records: Sequence[MergedBuilding]) -> None:
    ids = [record.merged_id for record in records]
    if len(ids) != len(set(ids)) or any(not value for value in ids): raise ValueError("INVALID_ALLOCATION_BUILDING_IDS")


def _signature(records: Sequence[LosslessAllocationBuilding]) -> str:
    # Preserve the canonical JSON-array hash while avoiding a second complete
    # list/dict/string allocation for production-scale inventories.
    digest = sha256(); digest.update(b"[")
    for index, item in enumerate(records):
        if index: digest.update(b",")
        digest.update(json.dumps(item.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    digest.update(b"]")
    return digest.hexdigest()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _finite_positive(value: float) -> bool: return math.isfinite(value) and value > 0
def _text(value: Any) -> str: return "" if value is None else str(value).strip()
def _valid_polygon(geometry: Mapping[str, Any]) -> bool: return geometry.get("type") in {"Polygon", "MultiPolygon"} and bool(geometry.get("coordinates"))
