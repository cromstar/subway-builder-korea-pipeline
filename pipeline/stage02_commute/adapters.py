"""Portable external-data adapters for Stage 2.

The adapters accept records supplied by an approved caller.  File paths are
only expanded from `${SUBWAY_BUILDER_DATA}` and raw data is never stored here.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .core import coalesce_nodes, largest_remainder, require_marginals, validate_zone_mapping

DATA_PREFIX = "${SUBWAY_BUILDER_DATA}/"


def expand_data_template(template: str, environ: dict[str, str] | None = None) -> Path:
    """Expand the sole supported external-data root or fail clearly."""
    if not isinstance(template, str) or not template.startswith(DATA_PREFIX):
        raise ValueError("source path must start with ${SUBWAY_BUILDER_DATA}/")
    root = (environ or os.environ).get("SUBWAY_BUILDER_DATA")
    if not root:
        raise FileNotFoundError("SUBWAY_BUILDER_DATA is required for external Stage 2 source data")
    return Path(root) / template[len(DATA_PREFIX):]


def read_json_rows(template: str, environ: dict[str, str] | None = None) -> list[dict]:
    path = expand_data_template(template, environ)
    if not path.is_file():
        raise FileNotFoundError(f"approved external source is unavailable: {template}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("external source must be a JSON array of records")
    return data


def canonicalize_source_rows(rows: Iterable[dict], fields: dict[str, str], provenance: dict) -> list[dict]:
    """Map a source-specific row schema to canonical marginal records."""
    required = {"zone_id", "resident", "job"}
    if set(fields) - {"zone_id", "resident", "job", "location_id"} or not required <= set(fields):
        raise ValueError("source field mapping requires zone_id, resident, and job")
    if not isinstance(provenance.get("dataset_id"), str) or not isinstance(provenance.get("version"), str):
        raise ValueError("source provenance requires dataset_id and version")
    result = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict): raise ValueError("source row must be object")
        try:
            zone = normalize_zone_id(row[fields["zone_id"]])
            resident, job = row[fields["resident"]], row[fields["job"]]
        except KeyError as error:
            raise ValueError(f"source row {index} lacks mapped field {error.args[0]}") from error
        if not all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in (resident, job)):
            raise ValueError("source quantities must be non-negative integers")
        location = row.get(fields.get("location_id", ""), f"row-{index}")
        if not isinstance(location, (str, int)): raise ValueError("location identity must be string or integer")
        result.append({"zone_id": zone, "resident": resident, "job": job, "location_id": str(location), "provenance": dict(provenance)})
    return result


def marginals_from_records(records: Iterable[dict]) -> tuple[dict[str, int], dict[str, int]]:
    residents: dict[str, int] = defaultdict(int); jobs: dict[str, int] = defaultdict(int)
    for record in records:
        residents[record["zone_id"]] += record["resident"]; jobs[record["zone_id"]] += record["job"]
    require_marginals(dict(residents), dict(jobs))
    return dict(sorted(residents.items())), dict(sorted(jobs.items()))


def normalize_zone_id(value: object) -> str:
    if isinstance(value, bool) or value is None: raise ValueError("invalid zone identifier")
    normalized = str(value).strip().upper()
    if not normalized: raise ValueError("empty zone identifier")
    return normalized


def canonicalize_buildings(rows: Iterable[dict]) -> list[dict]:
    """Validate only caller-provided suitability; no nationwide policy is implied."""
    result = []; seen: set[str] = set()
    for row in rows:
        stable_id = row.get("stable_id")
        if not isinstance(stable_id, str) or not stable_id or stable_id in seen: raise ValueError("building stable_id must be unique")
        seen.add(stable_id)
        longitude, latitude = row.get("longitude"), row.get("latitude")
        if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in (longitude, latitude)): raise ValueError("building representative position required")
        if not -180 <= longitude <= 180 or not -90 <= latitude <= 90: raise ValueError("building position outside WGS84")
        zone = normalize_zone_id(row.get("zone_id")); grid = row.get("grid_id")
        if not isinstance(grid, (str, int)): raise ValueError("building grid_id required")
        resident_weight, job_weight = row.get("resident_weight", 0), row.get("job_weight", 0)
        if any(not isinstance(value, (int, float)) or value < 0 for value in (resident_weight, job_weight)): raise ValueError("building weights must be non-negative")
        result.append({"stable_id": stable_id, "longitude": longitude, "latitude": latitude, "zone_id": zone, "grid_id": str(grid), "resident_weight": resident_weight, "job_weight": job_weight, "fallback_eligible": bool(row.get("fallback_eligible", False)), "suitability": row.get("suitability", {})})
    return sorted(result, key=lambda item: item["stable_id"])


def allocate_buildings(buildings: list[dict], residents: dict[str, int], jobs: dict[str, int]) -> list[dict]:
    """Supply allocated building records to node generation; conserve by zone."""
    output = []
    for zone in residents:
        choices = [item for item in buildings if item["zone_id"] == zone]
        if not choices: raise ValueError(f"zone {zone} has no eligible building")
        resident = largest_remainder(residents[zone], {item["stable_id"]: item["resident_weight"] for item in choices})
        job = largest_remainder(jobs[zone], {item["stable_id"]: item["job_weight"] for item in choices})
        output.extend({**item, "residents": resident[item["stable_id"]], "jobs": job[item["stable_id"]]} for item in choices)
    return sorted(output, key=lambda item: item["stable_id"])


def nodes_from_allocated_buildings(buildings: list[dict], budget: int, merge_key_field: str = "grid_id") -> list[dict]:
    records = [{"merge_key": f"{item['zone_id']}:{item[merge_key_field]}", "residents": item["residents"], "jobs": item["jobs"]} for item in buildings]
    nodes = coalesce_nodes(records, budget)
    for node in nodes: node["zone"] = node["id"].split(":", 1)[0]
    validate_zone_mapping(nodes, {node["zone"] for node in nodes})
    return nodes


def assign_zones(locations: Iterable[dict], candidates_by_location: dict[str, Iterable[object]]) -> list[dict]:
    """Assign normalized zones with lexicographic deterministic boundary ties."""
    result = []
    for location in locations:
        location_id = str(location.get("id")); candidates = sorted({normalize_zone_id(value) for value in candidates_by_location.get(location_id, [])})
        if not candidates: raise ValueError(f"unmatched location: {location_id}")
        result.append({**location, "zone": candidates[0], "boundary_tie_count": len(candidates)})
    validate_zone_mapping(result, {item["zone"] for item in result})
    return sorted(result, key=lambda item: item["id"])


def frozen_mapping_json(records: Iterable[dict]) -> str:
    return json.dumps([{ "id": row["id"], "zone": row["zone"] } for row in sorted(records, key=lambda item: item["id"])], separators=(",", ":"), ensure_ascii=False)


def node_weights(nodes: Iterable[dict], zone: str, role: str) -> dict[str, float]:
    field = "residents" if role == "origin" else "jobs" if role == "destination" else None
    if field is None: raise ValueError("role must be origin or destination")
    weights = {row["id"]: row[field] for row in nodes if row.get("zone") == zone and row.get(field, 0) > 0}
    if not weights: raise ValueError(f"zone {zone} has no positive {role} node weight")
    return dict(sorted(weights.items()))


def assemble_commute_payload(nodes: Iterable[dict], routed_od: Iterable[dict]) -> dict:
    """Assemble a deterministic commute-only game payload from routed node O/D."""
    node_rows = sorted((dict(row) for row in nodes), key=lambda item: item["id"])
    node_ids = {row.get("id") for row in node_rows}
    points = [{"id": row["id"], "popIds": []} for row in node_rows]
    point_by_id = {row["id"]: row for row in points}
    populations = []
    for index, route in enumerate(sorted(routed_od, key=lambda item: (item["origin_id"], item["destination_id"]))):
        origin, destination, size = route.get("origin_id"), route.get("destination_id"), route.get("size")
        if origin not in node_ids or destination not in node_ids or not isinstance(size, int) or size <= 0: raise ValueError("invalid routed node O/D")
        distance, seconds = route.get("drivingDistance"), route.get("drivingSeconds")
        if not all(isinstance(value, (int, float)) and value >= 0 for value in (distance, seconds)): raise ValueError("routed O/D requires distance and seconds")
        pop_id = f"commute-{index:08d}"
        populations.append({"id": pop_id, "size": size, "residenceId": origin, "jobId": destination, "drivingDistance": distance, "drivingSeconds": seconds})
        point_by_id[origin]["popIds"].append(pop_id); point_by_id[destination]["popIds"].append(pop_id)
    payload = {"points": points, "populations": populations}
    errors = validate_commute_payload(payload)
    if errors: raise ValueError("invalid commute payload: " + "; ".join(errors))
    return payload


def validate_commute_payload(payload: dict) -> list[str]:
    points = payload.get("points"); populations = payload.get("populations")
    if not isinstance(points, list) or not isinstance(populations, list): return ["points and populations must be arrays"]
    ids = {point.get("id") for point in points if isinstance(point, dict)}; population_ids = set(); errors = []
    for population in populations:
        if not isinstance(population, dict) or population.get("id") in population_ids: errors.append("invalid or duplicate population id"); continue
        population_ids.add(population["id"])
        if population.get("residenceId") not in ids or population.get("jobId") not in ids: errors.append("orphan residenceId/jobId")
        if not isinstance(population.get("size"), int) or population["size"] <= 0: errors.append("invalid population size")
        if not all(isinstance(population.get(key), (int, float)) and population[key] >= 0 for key in ("drivingDistance", "drivingSeconds")): errors.append("missing route fields")
    for point in points:
        if not isinstance(point, dict) or not all(pop_id in population_ids for pop_id in point.get("popIds", [])): errors.append("orphan popId")
    return errors
