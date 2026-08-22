"""Small deterministic primitives used by the Stage 2 commute contract.

These functions deliberately operate on supplied records only.  They do not
read raw SGIS/KTDB data, call OSRM, or build city demand artifacts.
"""
from __future__ import annotations

import math
from collections import defaultdict


def require_marginals(residents: dict[str, int], jobs: dict[str, int]) -> None:
    """Validate non-negative integer marginals with exactly equal totals."""
    if set(residents) != set(jobs):
        raise ValueError("resident and job zone sets differ")
    for value in list(residents.values()) + list(jobs.values()):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError("marginals must be non-negative integers")
    if sum(residents.values()) != sum(jobs.values()):
        raise ValueError("resident and job totals differ")


def largest_remainder(total: int, weights: dict[str, float]) -> dict[str, int]:
    """Allocate an integer total deterministically, conserving it exactly."""
    if total < 0 or not weights or any(value < 0 for value in weights.values()):
        raise ValueError("invalid allocation input")
    weight_total = sum(weights.values())
    if weight_total <= 0:
        raise ValueError("positive weight required")
    raw = {key: total * value / weight_total for key, value in weights.items()}
    result = {key: math.floor(value) for key, value in raw.items()}
    for key in sorted(weights, key=lambda item: (-(raw[item] - result[item]), item))[: total - sum(result.values())]:
        result[key] += 1
    return result


def coalesce_nodes(records: list[dict], budget: int) -> list[dict]:
    """Coalesce records by a caller-provided merge key without losing demand.

    Spatial grouping/merge distance is an adapter concern; this common primitive
    makes the aggregation, stable ordering, and budget guard explicit.
    """
    grouped: dict[str, dict] = {}
    for record in records:
        key = record.get("merge_key")
        if not isinstance(key, str) or not key:
            raise ValueError("each node record needs a merge_key")
        resident, job = record.get("residents", 0), record.get("jobs", 0)
        if not all(isinstance(value, int) and value >= 0 for value in (resident, job)):
            raise ValueError("node demand must be non-negative integers")
        target = grouped.setdefault(key, {"id": key, "residents": 0, "jobs": 0})
        target["residents"] += resident; target["jobs"] += job
    if not 0 < len(grouped) <= budget:
        raise ValueError("merge result does not satisfy base-point budget")
    return [grouped[key] for key in sorted(grouped)]


def validate_zone_mapping(records: list[dict], allowed_zones: set[str]) -> None:
    """Require one unique approved zone assignment for every node record."""
    ids: set[str] = set()
    for record in records:
        node_id, zone = record.get("id"), record.get("zone")
        if not isinstance(node_id, str) or node_id in ids or zone not in allowed_zones:
            raise ValueError("invalid or duplicate node-to-zone mapping")
        ids.add(node_id)


def filter_internal_flows(flows: list[dict], allowed_zones: set[str]) -> list[dict]:
    """Return deterministic internal/internal O/D flows only."""
    return [flow for flow in flows if flow["origin_zone"] in allowed_zones and flow["destination_zone"] in allowed_zones]


def ipf_balance(seed: dict[tuple[str, str], float], residents: dict[str, int], jobs: dict[str, int], *, iterations: int = 1000, tolerance: float = 1e-9, return_metrics: bool = False):
    """Balance positive supported seed cells without creating structural-zero cells."""
    require_marginals(residents, jobs)
    result = {key: float(value) for key, value in seed.items() if value > 0}
    if not result and sum(residents.values()):
        raise ValueError("positive seed support required")
    for iteration in range(1, iterations + 1):
        for origin, target in residents.items():
            keys = [key for key in result if key[0] == origin]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"origin {origin} lacks supported seed")
            if current:
                for key in keys: result[key] *= target / current
        for destination, target in jobs.items():
            keys = [key for key in result if key[1] == destination]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"destination {destination} lacks supported seed")
            if current:
                for key in keys: result[key] *= target / current
        row_error = max((abs(sum(value for (o, _), value in result.items() if o == zone) - target) for zone, target in residents.items()), default=0)
        col_error = max((abs(sum(value for (_, d), value in result.items() if d == zone) - target) for zone, target in jobs.items()), default=0)
        if max(row_error, col_error) <= tolerance:
            if return_metrics:
                return result, {"iterations": iteration, "tolerance": tolerance, "max_row_residual": row_error, "max_column_residual": col_error, "converged": True}
            return result
    raise ValueError("IPF did not converge within the supplied iteration limit")


def integerize_supported(flows: dict[tuple[str, str], float], residents: dict[str, int], jobs: dict[str, int]) -> dict[tuple[str, str], int]:
    """Floor then deterministically assign residuals on existing supported cells."""
    require_marginals(residents, jobs)
    result = {key: math.floor(value) for key, value in flows.items()}
    row_left = {zone: residents[zone] - sum(value for (o, _), value in result.items() if o == zone) for zone in residents}
    col_left = {zone: jobs[zone] - sum(value for (_, d), value in result.items() if d == zone) for zone in jobs}
    ranked = sorted(flows, key=lambda key: (-(flows[key] - result[key]), key))
    while any(row_left.values()):
        progressed = False
        for origin, destination in ranked:
            if row_left[origin] > 0 and col_left[destination] > 0:
                result[(origin, destination)] += 1; row_left[origin] -= 1; col_left[destination] -= 1; progressed = True
        if not progressed:
            raise ValueError("supported cells cannot preserve integer marginals")
    if any(col_left.values()):
        raise ValueError("integer column residual remains")
    return result


def disaggregate_pair(total: int, origin_weights: dict[str, float], destination_weights: dict[str, float]) -> dict[tuple[str, str], int]:
    """Split one administrative pair through data-provided node weights."""
    origin = largest_remainder(total, origin_weights)
    destination = largest_remainder(total, destination_weights)
    result: dict[tuple[str, str], int] = {}
    # Pairing sorted residual queues is deterministic and conserves both sides.
    origins = [[key, value] for key, value in sorted(origin.items()) if value]
    destinations = [[key, value] for key, value in sorted(destination.items()) if value]
    oi = di = 0
    while oi < len(origins) and di < len(destinations):
        amount = min(origins[oi][1], destinations[di][1])
        result[(origins[oi][0], destinations[di][0])] = amount
        origins[oi][1] -= amount; destinations[di][1] -= amount
        if not origins[oi][1]: oi += 1
        if not destinations[di][1]: di += 1
    return result


def parse_route_response(response: dict) -> dict[str, float]:
    """Parse one supplied OSRM-style response; networking is intentionally absent."""
    routes = response.get("routes") if isinstance(response, dict) else None
    if not isinstance(routes, list) or len(routes) != 1 or not isinstance(routes[0], dict):
        raise ValueError("exactly one route is required")
    route = routes[0]
    distance, duration = route.get("distance"), route.get("duration")
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 for value in (distance, duration)):
        raise ValueError("route distance and duration must be non-negative numbers")
    return {"drivingDistance": float(distance), "drivingSeconds": float(duration)}


def validate_base_demand(data: dict) -> list[str]:
    """Return structural errors for a commute-only game-demand assembly."""
    errors: list[str] = []
    points = data.get("points", [])
    populations = data.get("populations", [])
    ids = {point.get("id") for point in points if isinstance(point, dict)}
    pop_ids = {population.get("id") for population in populations if isinstance(population, dict)}
    for point in points:
        if not isinstance(point, dict): errors.append("point must be object"); continue
        if point.get("residenceId") not in ids or point.get("jobId") not in ids: errors.append("orphan residenceId/jobId")
        if not isinstance(point.get("drivingDistance"), (int, float)) or not isinstance(point.get("drivingSeconds"), (int, float)): errors.append("missing route fields")
        for pop_id in point.get("popIds", []):
            if pop_id not in pop_ids: errors.append("orphan popId")
    return errors
