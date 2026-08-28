"""P0-B4 Stage 1 building allocation and legacy-backed demand-node reduction.

This module consumes only a certified Stage 1 building layer and P0-B3's
balanced handoff.  It never opens OSM/public-building inputs, decomposes O/D,
or contacts OSRM.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from pipeline.stage01_base_map.allocation_companion import (
    ALLOCATION_COMPANION_SCHEMA_VERSION, AllocationCompanionArtifact,
    AllocationCompanionError, read_allocation_companion,
)

from .balancing import Stage2BalancedZoneDemand
from .core import largest_remainder
from .contracts import Stage1OutputReference


class Stage2AllocationError(ValueError):
    pass


@dataclass(frozen=True)
class Stage1Building:
    stable_id: str
    longitude: float
    latitude: float
    properties: Mapping[str, object]


@dataclass(frozen=True)
class BuildingAllocation:
    allocation_id: str
    grid_id: str
    zone_id: str
    building_id: str | None
    longitude: float
    latitude: float
    residents: int
    jobs: int
    resident_method: str | None
    job_method: str | None
    resident_distance_m: float | None
    job_distance_m: float | None
    lineage: tuple[str, ...]


@dataclass(frozen=True)
class DemandNode:
    node_id: str
    zone_id: str
    longitude: float
    latitude: float
    residents: int
    jobs: int
    raw_node_ids: tuple[str, ...]
    lineage: tuple[str, ...]


@dataclass(frozen=True)
class Stage2DemandNodes:
    allocations: tuple[BuildingAllocation, ...]
    raw_nodes: tuple[DemandNode, ...]
    nodes: tuple[DemandNode, ...]
    resident_total: int
    job_total: int
    raw_node_count: int
    final_node_count: int
    point_budget: int
    allocation_metrics: Mapping[str, object]
    merge_metrics: Mapping[str, object]
    zone_metrics: Mapping[str, object]
    provenance: Mapping[str, object]
    stage1_input_reference: Mapping[str, object]
    integer_zone_od: Mapping[tuple[str, str], int]
    zone_policy_states: Mapping[str, str]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _point(geometry: object) -> tuple[float, float]:
    if not isinstance(geometry, Mapping):
        raise Stage2AllocationError("STAGE1_BUILDING_GEOMETRY_REQUIRED")
    coordinates = geometry.get("coordinates")
    kind = geometry.get("type")
    if kind == "Point" and isinstance(coordinates, (list, tuple)) and len(coordinates) >= 2:
        return float(coordinates[0]), float(coordinates[1])
    # Stage 1 emits Polygon/MultiPolygon in WGS84.  A deterministic vertex
    # centroid is enough for the legacy candidate/nearest boundary; no raw map
    # geometry is interpreted again here.
    def visit(value):
        if isinstance(value, (list, tuple)) and len(value) >= 2 and isinstance(value[0], (int, float)):
            yield float(value[0]), float(value[1])
        elif isinstance(value, (list, tuple)):
            for child in value: yield from visit(child)
    vertices = tuple(visit(coordinates))
    if not vertices: raise Stage2AllocationError("STAGE1_BUILDING_GEOMETRY_REQUIRED")
    return sum(point[0] for point in vertices) / len(vertices), sum(point[1] for point in vertices) / len(vertices)


def load_certified_stage1_buildings(reference: Stage1OutputReference) -> tuple[Stage1Building, ...]:
    """Verify and load the actual Stage-1 FeatureCollection building contract."""
    if not reference.manifest_path.is_file() or not reference.building_path.is_file():
        raise Stage2AllocationError("MISSING_STAGE1_OUTPUT")
    try:
        manifest = json.loads(reference.manifest_path.read_text(encoding="utf-8"))
        payload = json.loads(reference.building_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise Stage2AllocationError("INVALID_STAGE1_OUTPUT") from error
    if manifest.get("city") != reference.expected_city: raise Stage2AllocationError("STAGE1_OUTPUT_CITY_MISMATCH")
    if _sha256(reference.building_path) != reference.expected_building_sha256: raise Stage2AllocationError("STAGE1_BUILDING_SHA256_MISMATCH")
    if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
        raise Stage2AllocationError("INVALID_STAGE1_BUILDING_FEATURE_COLLECTION")
    output = []
    for index, feature in enumerate(payload["features"]):
        props = feature.get("properties") if isinstance(feature, Mapping) else None
        stable_id = props.get("stable_id") if isinstance(props, Mapping) else None
        if not isinstance(stable_id, str) or not stable_id: raise Stage2AllocationError(f"MISSING_STAGE1_BUILDING_ID:{index}")
        for attribute in reference.required_attributes:
            if attribute == "stable_id": continue
            if attribute == "geometry" and feature.get("geometry") is not None: continue
            if attribute not in props: raise Stage2AllocationError(f"MISSING_STAGE1_BUILDING_ATTRIBUTE:{attribute}")
        lon, lat = _point(feature.get("geometry"))
        if not all(math.isfinite(value) for value in (lon, lat)): raise Stage2AllocationError("INVALID_STAGE1_BUILDING_COORDINATE")
        output.append(Stage1Building(stable_id, lon, lat, dict(props)))
    if len({item.stable_id for item in output}) != len(output): raise Stage2AllocationError("DUPLICATE_STAGE1_BUILDING_ID")
    return tuple(sorted(output, key=lambda item: item.stable_id))


def load_stage1_allocation_companion(reference: Stage1OutputReference) -> tuple[Stage1Building, ...]:
    """Read only the manifest-declared P0-A6 companion; never fall back.

    ``building_path`` is intentionally not consulted.  It remains on the
    reference for older Stage 1 renderer consumers, not as an allocation
    source of truth.
    """
    if not reference.manifest_path.is_file():
        raise Stage2AllocationError("STAGE1_ALLOCATION_COMPANION_REQUIRED")
    try:
        manifest = json.loads(reference.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise Stage2AllocationError("INVALID_STAGE1_OUTPUT") from error
    if manifest.get("city") != reference.expected_city:
        raise Stage2AllocationError("STAGE1_OUTPUT_CITY_MISMATCH")
    entry = manifest.get("allocation_companion")
    if not isinstance(entry, Mapping):
        raise Stage2AllocationError("STAGE1_ALLOCATION_COMPANION_REQUIRED")
    required = {"path", "schema_version", "sha256", "record_count", "strategy", "authoritative_inventory_signature", "stable_id_set_signature", "validation_status"}
    if not required <= set(entry) or entry.get("schema_version") != ALLOCATION_COMPANION_SCHEMA_VERSION:
        raise Stage2AllocationError("INVALID_STAGE1_ALLOCATION_COMPANION_MANIFEST")
    raw_path = entry["path"]
    if not isinstance(raw_path, str) or Path(raw_path).is_absolute():
        raise Stage2AllocationError("INVALID_STAGE1_ALLOCATION_COMPANION_MANIFEST")
    path = (reference.manifest_path.parent / raw_path).resolve()
    if reference.manifest_path.parent.resolve() not in path.parents:
        raise Stage2AllocationError("INVALID_STAGE1_ALLOCATION_COMPANION_MANIFEST")
    try:
        artifact = AllocationCompanionArtifact(path, str(entry["schema_version"]), str(entry["sha256"]), int(entry["record_count"]), str(entry["strategy"]), str(entry["authoritative_inventory_signature"]), str(entry["stable_id_set_signature"]))
        inventory = read_allocation_companion(path, expected=artifact)
    except (AllocationCompanionError, TypeError, ValueError) as error:
        raise Stage2AllocationError(str(error)) from error
    if inventory.strategy != entry["strategy"]:
        raise Stage2AllocationError("STAGE1_ALLOCATION_COMPANION_STRATEGY_MISMATCH")
    output = []
    for record in inventory.records:
        lon, lat = _point(record.geometry)
        if not all(math.isfinite(value) for value in (lon, lat)):
            raise Stage2AllocationError("INVALID_STAGE1_BUILDING_COORDINATE")
        output.append(Stage1Building(record.building_id, lon, lat, {
            "footprint_area_m2": record.footprint_area_m2,
            "building_strategy": record.strategy,
            "source_lineage": dict(record.source_lineage),
            "allocation_point": record.allocation_point,
            "allocation_point_crs": record.allocation_point_crs,
            **dict(record.strategy_data),
        }))
    return tuple(sorted(output, key=lambda item: item.stable_id))


def _distance_m(a_lon: float, a_lat: float, b_lon: float, b_lat: float) -> float:
    # The P0-B2 geometry adapters normalize all input locations to WGS84.  This
    # local, deterministic metre conversion is used only for the retained
    # legacy 250m candidate radius; the raw 200m cell below uses the same basis.
    dx = (a_lon - b_lon) * 111_320.0 * math.cos(math.radians((a_lat + b_lat) / 2.0))
    dy = (a_lat - b_lat) * 110_574.0
    return math.hypot(dx, dy)


def _metric_xy(lon: float, lat: float) -> tuple[float, float]:
    return lon * 111_320.0 * math.cos(math.radians(lat)), lat * 110_574.0


def _eligible(building: Stage1Building, demand: str) -> bool:
    props = building.properties
    strategy = props.get("building_strategy")
    if strategy == "OSM_PRIMARY":
        factor = "residential_class_factor" if demand == "resident" else "employment_class_factor"
        return float(props.get("footprint_area_m2", 0.0)) > 0 and float(props.get(factor, 0.0)) > 0 and float(props.get("match_confidence", 0.0)) > 0
    if strategy == "PUBLIC_PRIMARY_OSM_SUPPLEMENT":
        if props.get("allocation_eligible") is not True or props.get("excluded_structure") is True: return False
        key = "residential_suitable" if demand == "resident" else "workplace_suitable"
        return props.get(key) is True or props.get("general_suitable") is True
    if props.get("allocation_eligible") is False or props.get("excluded_structure") is True: return False
    key = "residential_suitable" if demand == "resident" else "workplace_suitable"
    # Stage 1's certified layer does not manufacture a new use classifier.
    # When legacy suitability enrichments are present, honour them; otherwise
    # an approved Stage-1 final building is the generic eligible fallback.
    return props.get(key) is not False


def _weight(building: Stage1Building, demand: str = "resident") -> int:
    props = building.properties
    area = props.get("footprint_area_m2", props.get("area_m2", 1.0))
    if props.get("building_strategy") == "OSM_PRIMARY":
        factor = props.get("residential_class_factor" if demand == "resident" else "employment_class_factor", 0.0)
        confidence = props.get("match_confidence", 0.0)
        try: value = float(area) * float(factor) * float(confidence)
        except (TypeError, ValueError): value = 0.0
    else:
        height = props.get("effective_levels", props.get("height", 1.0))
        try: value = float(area) * float(height)
        except (TypeError, ValueError): value = 1.0
    return max(1, int(round(max(0.0, value) * 1_000_000)))


def _scale_grid_values(records, zone_targets: Mapping[str, int], field: str) -> dict[str, int]:
    by_zone: dict[str, list] = {}
    for record in records: by_zone.setdefault(record.zone_id, []).append(record)
    values: dict[str, int] = {}
    for zone, target in sorted(zone_targets.items()):
        rows = sorted(by_zone.get(zone, ()), key=lambda row: row.grid_id)
        if target and not rows: raise Stage2AllocationError(f"MISSING_GRID_LINEAGE_FOR_ZONE:{zone}")
        weights = {row.grid_id: int(getattr(row, field)) for row in rows}
        if not target:
            # A retained zero-marginal zone can legitimately have only zero
            # source grid weights.  It contributes no allocation record and
            # must not be sent to largest-remainder, which correctly requires
            # a positive weight only for a positive target.
            values.update({row.grid_id: 0 for row in rows})
            continue
        if not sum(weights.values()):
            # P0-B3 has an approved zone marginal but source cells are all zero:
            # fail explicitly rather than inventing a spatial distribution.
            raise Stage2AllocationError(f"ZERO_GRID_SUPPORT_FOR_ZONE:{zone}")
        values.update(largest_remainder(int(target), weights) if rows else {})
    return values


def _map_domain_bbox(policy: Mapping[str, object]) -> tuple[float, float, float, float] | None:
    value = policy.get("map_domain_bbox")
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4 or not all(isinstance(item, (int, float)) and math.isfinite(item) for item in value):
        raise Stage2AllocationError("INVALID_ALLOCATION_MAP_DOMAIN_BBOX")
    west, south, east, north = tuple(float(item) for item in value)
    if west >= east or south >= north:
        raise Stage2AllocationError("INVALID_ALLOCATION_MAP_DOMAIN_BBOX")
    return west, south, east, north


def _within_map_domain(building: Stage1Building, domain: tuple[float, float, float, float] | None) -> bool:
    return domain is None or (domain[0] <= building.longitude <= domain[2] and domain[1] <= building.latitude <= domain[3])


def _eligible_building_index(buildings: tuple[Stage1Building, ...], nearby_radius_m: float, map_domain_bbox: tuple[float, float, float, float] | None = None) -> dict[str, tuple[tuple[Stage1Building, ...], Mapping[str, tuple[Stage1Building, ...]], Mapping[tuple[int, int], tuple[Stage1Building, ...]], float]]:
    """Build the immutable allocation candidate views once per B4 run.

    Eligibility is a building-level invariant for a given demand type.  The
    former per-grid recomputation scanned the entire certified companion for
    every resident and employment grid, which is not production-scale safe.
    The tuples retain the already stable-id-sorted companion order, preserving
    the exact same-grid distribution and nearest candidate tie-breaking.
    """
    if not math.isfinite(nearby_radius_m) or nearby_radius_m <= 0:
        raise Stage2AllocationError("INVALID_NEARBY_BUILDING_RADIUS")
    # Half-radius cells plus a one-cell guard make the coarse lookup
    # conservative; final eligibility always uses the established exact metric
    # distance below.  This avoids a per-grid full-companion scan without
    # changing the 250m policy or stable-id tie break.
    cell_size = max(1.0, nearby_radius_m / 2.0)
    output = {}
    for demand in ("resident", "job"):
        eligible = tuple(item for item in buildings if _eligible(item, demand) and _within_map_domain(item, map_domain_bbox))
        by_grid: dict[str, list[Stage1Building]] = {}
        for item in eligible:
            grid_id = str(item.properties.get("grid_id", ""))
            by_grid.setdefault(grid_id, []).append(item)
        by_cell: dict[tuple[int, int], list[Stage1Building]] = {}
        for item in eligible:
            x, y = _metric_xy(item.longitude, item.latitude)
            by_cell.setdefault((math.floor(x / cell_size), math.floor(y / cell_size)), []).append(item)
        output[demand] = (eligible, {grid_id: tuple(items) for grid_id, items in by_grid.items()}, {cell: tuple(items) for cell, items in by_cell.items()}, cell_size)
    return output


def _choose_building(grid, eligible: tuple[Stage1Building, ...], by_grid: Mapping[str, tuple[Stage1Building, ...]], by_cell: Mapping[tuple[int, int], tuple[Stage1Building, ...]], cell_size: float, demand: str, policy: Mapping[str, object]) -> tuple[Stage1Building | None, str, float | None, tuple[Stage1Building, ...]]:
    same = by_grid.get(grid.grid_id, ())
    if same: return None, "SAME_GRID", 0.0, same
    radius = float(policy.get("nearby_radius_m", 250.0))
    x, y = _metric_xy(grid.longitude, grid.latitude)
    cell_x, cell_y = math.floor(x / cell_size), math.floor(y / cell_size)
    reach = math.ceil(radius / cell_size) + 1
    candidates = tuple(item for candidate_x in range(cell_x - reach, cell_x + reach + 1) for candidate_y in range(cell_y - reach, cell_y + reach + 1) for item in by_cell.get((candidate_x, candidate_y), ()))
    ranked = sorted(((_distance_m(grid.longitude, grid.latitude, item.longitude, item.latitude), item) for item in candidates), key=lambda item: (item[0], item[1].stable_id))
    if ranked and ranked[0][0] <= radius: return ranked[0][1], "NEARBY_250M", ranked[0][0], ()
    if policy.get("fallback_mode") == "GRID_CENTROID_FALLBACK_POINT": return None, "GRID_CENTROID_FALLBACK_POINT", None, ()
    raise Stage2AllocationError(f"UNALLOCATED_{demand.upper()}_DEMAND:{grid.grid_id}")


def _allocation_policy(profile: Mapping[str, object]) -> Mapping[str, object]:
    policy = profile["production"].get("allocation_policy")
    if not isinstance(policy, Mapping): raise Stage2AllocationError("MISSING_ALLOCATION_POLICY")
    return policy


def allocate_buildings(balanced: Stage2BalancedZoneDemand, buildings: tuple[Stage1Building, ...], profile: Mapping[str, object]) -> tuple[tuple[BuildingAllocation, ...], Mapping[str, object]]:
    policy = _allocation_policy(profile)
    map_domain_bbox = _map_domain_bbox(policy)
    # The legacy allocation eligibility and weighting are not derivable from a
    # renderer-only Stage 1 layer.  Fail explicitly rather than silently
    # treating every rendered building as suitable (a new demand policy).
    strategies = {item.properties.get("building_strategy") for item in buildings}
    if strategies == {"OSM_PRIMARY"}:
        required = ("footprint_area_m2", "residential_class_factor", "employment_class_factor", "match_confidence")
    elif strategies == {"PUBLIC_PRIMARY_OSM_SUPPLEMENT"}:
        required = ("footprint_area_m2", "allocation_eligible", "residential_suitable", "workplace_suitable", "general_suitable", "classification_repair_policy")
    else:
        raise Stage2AllocationError("INVALID_STAGE1_ALLOCATION_COMPANION_STRATEGY")
    absent = sorted({field for building in buildings for field in required if field not in building.properties})
    if absent: raise Stage2AllocationError("MISSING_STAGE1_ALLOCATION_ATTRIBUTES:" + ",".join(absent))
    resident_grid = _scale_grid_values(balanced.grid_demand_records, balanced.resident_marginals, "resident_source_value")
    job_grid = _scale_grid_values(balanced.grid_demand_records, balanced.job_marginals, "employment_source_value")
    candidate_index = _eligible_building_index(buildings, float(policy.get("nearby_radius_m", 250.0)), map_domain_bbox)
    records: dict[tuple[str, str], dict] = {}
    metrics = {kind: {"same": 0, "nearby": 0, "fallback": 0, "unallocated": 0, "distance_total": 0.0, "distance_count": 0, "max_distance_m": 0.0} for kind in ("resident", "job")}
    for grid in sorted(balanced.grid_demand_records, key=lambda item: item.grid_id):
        if map_domain_bbox is not None and not (map_domain_bbox[0] <= grid.longitude <= map_domain_bbox[2] and map_domain_bbox[1] <= grid.latitude <= map_domain_bbox[3]):
            raise Stage2AllocationError(f"GRID_OUTSIDE_ALLOCATION_MAP_DOMAIN:{grid.grid_id}")
        for demand, total in (("resident", resident_grid.get(grid.grid_id, 0)), ("job", job_grid.get(grid.grid_id, 0))):
            if not total: continue
            eligible, by_grid, by_cell, cell_size = candidate_index[demand]
            selected, method, distance, same = _choose_building(grid, eligible, by_grid, by_cell, cell_size, demand, policy)
            targets = same if same else ((selected,) if selected is not None else ())
            if targets:
                distribution = largest_remainder(total, {item.stable_id: _weight(item, demand) for item in targets})
                for building in targets:
                    amount = distribution[building.stable_id]
                    if not amount: continue
                    key = (grid.grid_id, building.stable_id); record = records.setdefault(key, {"grid": grid, "building": building, "residents": 0, "jobs": 0, "resident_method": None, "job_method": None, "resident_distance_m": None, "job_distance_m": None})
                    record[f"{demand}s" if demand == "job" else "residents"] += amount
                    record[f"{demand}_method"] = method; record[f"{demand}_distance_m"] = distance
            else:
                key = (grid.grid_id, f"fallback:{grid.grid_id}"); record = records.setdefault(key, {"grid": grid, "building": None, "residents": 0, "jobs": 0, "resident_method": None, "job_method": None, "resident_distance_m": None, "job_distance_m": None})
                record["jobs" if demand == "job" else "residents"] += total; record[f"{demand}_method"] = method
            bucket = "same" if method == "SAME_GRID" else "nearby" if method == "NEARBY_250M" else "fallback"
            metrics[demand][bucket] += total
            if distance is not None:
                metrics[demand]["distance_total"] += distance * total; metrics[demand]["distance_count"] += total; metrics[demand]["max_distance_m"] = max(metrics[demand]["max_distance_m"], distance)
    output = []
    for index, ((grid_id, target), record) in enumerate(sorted(records.items()), 1):
        grid, building = record["grid"], record["building"]
        output.append(BuildingAllocation(f"STAGE2_ALLOC_{index:08d}", grid_id, grid.zone_id, None if building is None else building.stable_id, grid.longitude if building is None else building.longitude, grid.latitude if building is None else building.latitude, record["residents"], record["jobs"], record["resident_method"], record["job_method"], record["resident_distance_m"], record["job_distance_m"], tuple(grid.lineage) + ((f"stage1:{building.stable_id}",) if building else ("grid_centroid_fallback",))))
    result = tuple(output)
    if sum(item.residents for item in result) != sum(balanced.resident_marginals.values()) or sum(item.jobs for item in result) != sum(balanced.job_marginals.values()): raise Stage2AllocationError("BUILDING_ALLOCATION_TOTAL_MISMATCH")
    for kind in metrics:
        metrics[kind]["weighted_average_distance_m"] = metrics[kind]["distance_total"] / metrics[kind]["distance_count"] if metrics[kind]["distance_count"] else None
    return result, metrics


def build_raw_nodes(allocations: tuple[BuildingAllocation, ...]) -> tuple[DemandNode, ...]:
    grouped: dict[tuple[str, int, int], list[BuildingAllocation]] = {}
    for item in allocations:
        x, y = _metric_xy(item.longitude, item.latitude); key = (item.zone_id, math.floor(x / 200.0), math.floor(y / 200.0)); grouped.setdefault(key, []).append(item)
    output = []
    for index, ((zone, cell_x, cell_y), members) in enumerate(sorted(grouped.items()), 1):
        ordered = sorted(members, key=lambda item: item.allocation_id); activity = [item.residents + item.jobs for item in ordered]; total = sum(activity)
        lon = sum(item.longitude * weight for item, weight in zip(ordered, activity)) / total; lat = sum(item.latitude * weight for item, weight in zip(ordered, activity)) / total
        output.append(DemandNode(f"STAGE2_RAW200_{index:08d}", zone, lon, lat, sum(item.residents for item in ordered), sum(item.jobs for item in ordered), tuple(item.allocation_id for item in ordered), ("STAGE1_BUILDING_ALLOCATION", "ZONE_PRESERVING_200M_CELL")))
    return tuple(output)


def _quotas(nodes: tuple[DemandNode, ...], budget: int) -> dict[str, int]:
    if len(nodes) <= budget: return {zone: sum(1 for item in nodes if item.zone_id == zone) for zone in {item.zone_id for item in nodes}}
    groups: dict[str, list[DemandNode]] = {}
    for item in nodes: groups.setdefault(item.zone_id, []).append(item)
    rows = [[zone, len(group), sum(math.sqrt(item.residents + item.jobs) for item in group), 2 if len(group) >= 2 and sum(item.residents for item in group) and sum(item.jobs for item in group) else 1] for zone, group in sorted(groups.items())]
    remaining = budget - sum(row[3] for row in rows)
    if remaining < 0 or budget > len(nodes): raise Stage2AllocationError("POINT_BUDGET_INFEASIBLE")
    while remaining:
        available = [row for row in rows if row[3] < row[1]]; total = sum(row[2] for row in available)
        if not available or total <= 0: raise Stage2AllocationError("POINT_BUDGET_INFEASIBLE")
        awards = [(row, min(row[1]-row[3], math.floor(remaining * row[2] / total)), remaining * row[2] / total % 1) for row in available]
        floor_total = sum(item[1] for item in awards)
        if floor_total:
            for row, award, _ in awards: row[3] += award
            remaining -= floor_total
        else:
            for row, _, _ in sorted(awards, key=lambda item: (-item[2], item[0][0]))[:remaining]: row[3] += 1
            remaining = 0
    return {row[0]: row[3] for row in rows}


def _cluster(group: list[DemandNode], count: int) -> list[list[DemandNode]]:
    if count == len(group): return [[item] for item in group]
    ordered = sorted(group, key=lambda item: item.node_id); weights = [math.sqrt(item.residents + item.jobs) for item in ordered]
    first = min(range(len(ordered)), key=lambda index: (-weights[index], ordered[index].node_id)); centers = [(ordered[first].longitude, ordered[first].latitude)]; used = {first}
    while len(centers) < count:
        candidates = []
        for index, item in enumerate(ordered):
            if index in used: continue
            distance2 = min(_distance_m(item.longitude, item.latitude, lon, lat) ** 2 for lon, lat in centers); candidates.append((distance2 * weights[index], item.node_id, index))
        _, _, index = max(candidates, key=lambda item: (item[0], tuple(-ord(c) for c in item[1]))); centers.append((ordered[index].longitude, ordered[index].latitude)); used.add(index)
    labels = [0] * len(ordered)
    for _ in range(50):
        new = [min(range(count), key=lambda cluster: (_distance_m(item.longitude, item.latitude, *centers[cluster]), cluster)) for item in ordered]
        for cluster in range(count):
            members = [index for index, label in enumerate(new) if label == cluster]
            if not members:
                index = max(range(len(ordered)), key=lambda i: (_distance_m(ordered[i].longitude, ordered[i].latitude, *centers[new[i]]), ordered[i].node_id)); new[index] = cluster; members = [index]
            total = sum(weights[index] for index in members); centers[cluster] = (sum(ordered[index].longitude * weights[index] for index in members) / total, sum(ordered[index].latitude * weights[index] for index in members) / total)
        if new == labels: labels = new; break
        labels = new
    return [[ordered[index] for index, label in enumerate(labels) if label == cluster] for cluster in range(count)]


def optimize_nodes(raw: tuple[DemandNode, ...], budget: int) -> tuple[tuple[DemandNode, ...], Mapping[str, object]]:
    quotas = _quotas(raw, budget); output = []; distances = []
    for zone in sorted(quotas):
        groups = _cluster([item for item in raw if item.zone_id == zone], quotas[zone])
        for cluster_index, members in enumerate(groups, 1):
            weights = [math.sqrt(item.residents + item.jobs) for item in members]; center_lon = sum(item.longitude*w for item,w in zip(members,weights))/sum(weights); center_lat = sum(item.latitude*w for item,w in zip(members,weights))/sum(weights)
            representative = min(members, key=lambda item: (_distance_m(item.longitude,item.latitude,center_lon,center_lat), -(item.residents+item.jobs), item.node_id))
            output.append(DemandNode(f"STAGE2_BASE_{len(output)+1:08d}", zone, representative.longitude, representative.latitude, sum(item.residents for item in members), sum(item.jobs for item in members), tuple(sorted(item.node_id for item in members)), ("ZONE_PRESERVING_SQRT_DEMAND_CLUSTER",)))
            distances.extend((_distance_m(item.longitude,item.latitude,representative.longitude,representative.latitude), item.residents+item.jobs) for item in members)
    activity = sum(weight for _, weight in distances)
    metrics = {"raw_node_count":len(raw), "final_node_count":len(output), "point_budget":budget, "merge_weight":"sqrt_demand", "weighted_average_merge_distance_m":sum(distance*weight for distance,weight in distances)/activity if activity else 0.0, "maximum_merge_distance_m":max((distance for distance,_ in distances),default=0.0), "weighted_share_over_1km":sum(weight for distance,weight in distances if distance>1000)/activity if activity else 0.0}
    return tuple(output), metrics


def validate_demand_nodes(result: Stage2DemandNodes, balanced: Stage2BalancedZoneDemand) -> None:
    if result.resident_total != sum(balanced.resident_marginals.values()) or result.job_total != sum(balanced.job_marginals.values()):
        raise Stage2AllocationError("NODE_TOTAL_MISMATCH")
    if result.final_node_count > result.point_budget or len({item.node_id for item in result.nodes}) != len(result.nodes):
        raise Stage2AllocationError("INVALID_OPTIMIZED_NODE_CONTRACT")
    for item in (*result.raw_nodes, *result.nodes):
        if item.residents < 0 or item.jobs < 0 or not all(math.isfinite(value) for value in (item.longitude, item.latitude)):
            raise Stage2AllocationError("INVALID_DEMAND_NODE")
    for zone, expected in balanced.resident_marginals.items():
        actual = sum(item.residents for item in result.nodes if item.zone_id == zone)
        if actual != expected: raise Stage2AllocationError(f"NODE_RESIDENT_ZONE_TOTAL_MISMATCH:{zone}")
    for zone, expected in balanced.job_marginals.items():
        actual = sum(item.jobs for item in result.nodes if item.zone_id == zone)
        if actual != expected: raise Stage2AllocationError(f"NODE_JOB_ZONE_TOTAL_MISMATCH:{zone}")


def build_demand_nodes(balanced: Stage2BalancedZoneDemand, reference: Stage1OutputReference, profile: Mapping[str, object]) -> Stage2DemandNodes:
    buildings = load_stage1_allocation_companion(reference); allocations, allocation_metrics = allocate_buildings(balanced, buildings, profile); raw = build_raw_nodes(allocations); nodes, merge_metrics = optimize_nodes(raw, balanced.point_budget)
    residents, jobs = sum(item.residents for item in nodes), sum(item.jobs for item in nodes)
    if residents != sum(balanced.resident_marginals.values()) or jobs != sum(balanced.job_marginals.values()): raise Stage2AllocationError("NODE_TOTAL_MISMATCH")
    zone_metrics = {zone: {"residents":sum(item.residents for item in nodes if item.zone_id==zone), "jobs":sum(item.jobs for item in nodes if item.zone_id==zone)} for zone in sorted(balanced.resident_marginals)}
    if any(zone_metrics[zone]["residents"] != balanced.resident_marginals[zone] or zone_metrics[zone]["jobs"] != balanced.job_marginals[zone] for zone in zone_metrics): raise Stage2AllocationError("NODE_ZONE_TOTAL_MISMATCH")
    states = {zone: "INACTIVE" if zone in balanced.excluded_zones else "ACTIVE" for zone in balanced.resident_marginals}
    result = Stage2DemandNodes(allocations, raw, nodes, residents, jobs, len(raw), len(nodes), balanced.point_budget, allocation_metrics, merge_metrics, zone_metrics, {"allocation_policy":dict(_allocation_policy(profile)), "stage1_building_sha256":reference.expected_building_sha256, "raw_building_source_reprocessing":"FORBIDDEN"}, dict(balanced.stage1_dependency), balanced.integer_od, states)
    validate_demand_nodes(result, balanced)
    return result
