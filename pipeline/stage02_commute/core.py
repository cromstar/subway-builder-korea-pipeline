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
    # Preserve the legacy per-zone/per-cell ordering while avoiding repeated
    # scans of every supported cell for every marginal.  This is materially
    # important for metropolitan matrices with many support cells, but it does
    # not change the sequence of floating-point sums or scale operations.
    by_origin = {zone: [] for zone in residents}
    by_destination = {zone: [] for zone in jobs}
    for key in result:
        by_origin[key[0]].append(key)
        by_destination[key[1]].append(key)
    # Production-scale matrices can need thousands of balancing iterations.
    # Prefer the installed numerical runtime for linear-time vector passes;
    # retain the ordered Python path as the portable fallback used by minimal
    # environments and fixtures.
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        origins = tuple(residents)
        destinations = tuple(jobs)
        origin_index = {zone: index for index, zone in enumerate(origins)}
        destination_index = {zone: index for index, zone in enumerate(destinations)}
        keys = tuple(result)
        origin_positions = np.fromiter((origin_index[key[0]] for key in keys), dtype=np.intp)
        destination_positions = np.fromiter((destination_index[key[1]] for key in keys), dtype=np.intp)
        values = np.fromiter((result[key] for key in keys), dtype=np.float64)
        row_targets = np.fromiter((residents[zone] for zone in origins), dtype=np.float64)
        column_targets = np.fromiter((jobs[zone] for zone in destinations), dtype=np.float64)
        for iteration in range(1, iterations + 1):
            row_sums = np.bincount(origin_positions, weights=values, minlength=len(origins))
            if np.any((row_targets > 0) & (row_sums == 0)):
                raise ValueError(f"origin {origins[int(np.flatnonzero((row_targets > 0) & (row_sums == 0))[0])]} lacks supported seed")
            row_scale = np.ones_like(row_sums)
            np.divide(row_targets, row_sums, out=row_scale, where=row_sums != 0)
            values *= row_scale[origin_positions]
            column_sums = np.bincount(destination_positions, weights=values, minlength=len(destinations))
            if np.any((column_targets > 0) & (column_sums == 0)):
                raise ValueError(f"destination {destinations[int(np.flatnonzero((column_targets > 0) & (column_sums == 0))[0])]} lacks supported seed")
            column_scale = np.ones_like(column_sums)
            np.divide(column_targets, column_sums, out=column_scale, where=column_sums != 0)
            values *= column_scale[destination_positions]
            row_sums = np.bincount(origin_positions, weights=values, minlength=len(origins))
            column_sums = np.bincount(destination_positions, weights=values, minlength=len(destinations))
            row_error = float(np.max(np.abs(row_sums - row_targets), initial=0.0))
            col_error = float(np.max(np.abs(column_sums - column_targets), initial=0.0))
            if max(row_error, col_error) <= tolerance:
                balanced = {key: float(value) for key, value in zip(keys, values)}
                if return_metrics:
                    return balanced, {"iterations": iteration, "tolerance": tolerance, "max_row_residual": row_error, "max_column_residual": col_error, "converged": True}
                return balanced
        raise ValueError("IPF did not converge within the supplied iteration limit")
    for iteration in range(1, iterations + 1):
        for origin, target in residents.items():
            keys = by_origin[origin]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"origin {origin} lacks supported seed")
            if current:
                for key in keys: result[key] *= target / current
        for destination, target in jobs.items():
            keys = by_destination[destination]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"destination {destination} lacks supported seed")
            if current:
                for key in keys: result[key] *= target / current
        row_error = max((abs(sum(result[key] for key in by_origin[zone]) - target) for zone, target in residents.items()), default=0)
        col_error = max((abs(sum(result[key] for key in by_destination[zone]) - target) for zone, target in jobs.items()), default=0)
        if max(row_error, col_error) <= tolerance:
            if return_metrics:
                return result, {"iterations": iteration, "tolerance": tolerance, "max_row_residual": row_error, "max_column_residual": col_error, "converged": True}
            return result
    raise ValueError("IPF did not converge within the supplied iteration limit")


def ipf_balance_legacy_ordered(seed: dict[tuple[str, str], float], residents: dict[str, int], jobs: dict[str, int], *, iterations: int = 1000, tolerance: float = 1e-9, return_metrics: bool = False):
    """Reproduce the pre-vectorized deterministic IPF execution order.

    Durable new B3 handoffs eliminate the need to call this path.  It exists
    only so a previously approved summary-only B3 can be rehydrated against
    its recorded implementation provenance rather than silently drifting when
    a performance optimization changes floating-point reduction order.
    """
    require_marginals(residents, jobs)
    result = {key: float(value) for key, value in seed.items() if value > 0}
    if not result and sum(residents.values()):
        raise ValueError("positive seed support required")
    # Keep the original per-zone, insertion-order reductions while avoiding
    # billions of Python-level cell visits for a historical metropolitan run.
    # `add.accumulate` performs the same left-to-right float64 reduction as
    # the legacy `sum` loop; only its execution location changes.
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        keys = tuple(result)
        values = np.fromiter((result[key] for key in keys), dtype=np.float64)
        by_origin = {zone: np.fromiter((index for index, key in enumerate(keys) if key[0] == zone), dtype=np.intp) for zone in residents}
        by_destination = {zone: np.fromiter((index for index, key in enumerate(keys) if key[1] == zone), dtype=np.intp) for zone in jobs}
        def sequential_sum(indices):
            return float(np.add.accumulate(values[indices], dtype=np.float64)[-1]) if len(indices) else 0.0
        for iteration in range(1, iterations + 1):
            for origin, target in residents.items():
                indices = by_origin[origin]; current = sequential_sum(indices)
                if target and not current:
                    raise ValueError(f"origin {origin} lacks supported seed")
                if current:
                    values[indices] *= target / current
            for destination, target in jobs.items():
                indices = by_destination[destination]; current = sequential_sum(indices)
                if target and not current:
                    raise ValueError(f"destination {destination} lacks supported seed")
                if current:
                    values[indices] *= target / current
            row_error = max((abs(sequential_sum(by_origin[zone]) - target) for zone, target in residents.items()), default=0)
            column_error = max((abs(sequential_sum(by_destination[zone]) - target) for zone, target in jobs.items()), default=0)
            if max(row_error, column_error) <= tolerance:
                balanced = {key: float(value) for key, value in zip(keys, values)}
                metrics = {"iterations": iteration, "tolerance": tolerance, "max_row_residual": row_error, "max_column_residual": column_error, "converged": True}
                return (balanced, metrics) if return_metrics else balanced
        raise ValueError("IPF did not converge within the supplied iteration limit")
    for iteration in range(1, iterations + 1):
        for origin, target in residents.items():
            keys = [key for key in result if key[0] == origin]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"origin {origin} lacks supported seed")
            if current:
                for key in keys:
                    result[key] *= target / current
        for destination, target in jobs.items():
            keys = [key for key in result if key[1] == destination]
            current = sum(result[key] for key in keys)
            if target and not current:
                raise ValueError(f"destination {destination} lacks supported seed")
            if current:
                for key in keys:
                    result[key] *= target / current
        row_error = max((abs(sum(value for (origin, _), value in result.items() if origin == zone) - target) for zone, target in residents.items()), default=0)
        column_error = max((abs(sum(value for (_, destination), value in result.items() if destination == zone) - target) for zone, target in jobs.items()), default=0)
        if max(row_error, column_error) <= tolerance:
            metrics = {"iterations": iteration, "tolerance": tolerance, "max_row_residual": row_error, "max_column_residual": column_error, "converged": True}
            return (result, metrics) if return_metrics else result
    raise ValueError("IPF did not converge within the supplied iteration limit")


def integerize_supported(flows: dict[tuple[str, str], float], residents: dict[str, int], jobs: dict[str, int]) -> dict[tuple[str, str], int]:
    """Floor then solve residual rounding on the existing support graph.

    A ranked greedy pass can strand a column residual even where a valid
    bipartite rounding exists.  Unit-capacity deterministic max-flow finds the
    exact residual assignment without opening any structural-zero cell.
    """
    require_marginals(residents, jobs)
    result = {key: math.floor(value) for key, value in flows.items()}
    row_left = {zone: residents[zone] - sum(value for (o, _), value in result.items() if o == zone) for zone in residents}
    col_left = {zone: jobs[zone] - sum(value for (_, d), value in result.items() if d == zone) for zone in jobs}
    if any(value < 0 for value in (*row_left.values(), *col_left.values())):
        raise ValueError("integer floor exceeds marginal")
    expected = sum(row_left.values())
    if expected != sum(col_left.values()):
        raise ValueError("integer residual marginal mismatch")
    if not expected:
        return result

    class Edge:
        __slots__ = ("target", "reverse", "capacity")
        def __init__(self, target, reverse, capacity):
            self.target, self.reverse, self.capacity = target, reverse, capacity

    origins, destinations = tuple(sorted(residents)), tuple(sorted(jobs))
    origin_index = {zone: index for index, zone in enumerate(origins)}
    destination_index = {zone: index for index, zone in enumerate(destinations)}
    source, origin_offset, destination_offset = 0, 1, 1 + len(origins)
    sink = destination_offset + len(destinations)
    graph = [[] for _ in range(sink + 1)]

    def add_edge(start, target, capacity):
        forward = Edge(target, len(graph[target]), capacity)
        reverse = Edge(start, len(graph[start]), 0)
        graph[start].append(forward); graph[target].append(reverse)
        return forward

    for zone in origins:
        add_edge(source, origin_offset + origin_index[zone], row_left[zone])
    for zone in destinations:
        add_edge(destination_offset + destination_index[zone], sink, col_left[zone])
    support_edges = {}
    # A non-integral positive value may be rounded up exactly once.  Integer
    # cells are already exact and must not receive invented surplus.
    for key in sorted(flows):
        value = flows[key]
        if value <= 0 or value - math.floor(value) <= 1e-12:
            continue
        origin, destination = key
        support_edges[key] = add_edge(origin_offset + origin_index[origin], destination_offset + destination_index[destination], 1)

    maximum = 0
    while True:
        level = [-1] * len(graph); level[source] = 0; queue = [source]
        for node in queue:
            for edge in graph[node]:
                if edge.capacity and level[edge.target] < 0:
                    level[edge.target] = level[node] + 1; queue.append(edge.target)
        if level[sink] < 0:
            break
        cursor = [0] * len(graph)
        def send(node, amount):
            if node == sink:
                return amount
            while cursor[node] < len(graph[node]):
                edge = graph[node][cursor[node]]
                if edge.capacity and level[edge.target] == level[node] + 1:
                    pushed = send(edge.target, min(amount, edge.capacity))
                    if pushed:
                        edge.capacity -= pushed; graph[edge.target][edge.reverse].capacity += pushed
                        return pushed
                cursor[node] += 1
            return 0
        while True:
            pushed = send(source, expected - maximum)
            if not pushed:
                break
            maximum += pushed
    if maximum != expected:
        raise ValueError("supported cells cannot preserve integer marginals")
    for key, edge in support_edges.items():
        if edge.capacity == 0:
            result[key] += 1
    return result


def integerize_supported_legacy_ordered(flows: dict[tuple[str, str], float], residents: dict[str, int], jobs: dict[str, int]) -> dict[tuple[str, str], int]:
    """Reproduce the historical ranked B3 integerization for rehydration."""
    require_marginals(residents, jobs)
    result = {key: math.floor(value) for key, value in flows.items()}
    row_left = {zone: residents[zone] - sum(value for (origin, _), value in result.items() if origin == zone) for zone in residents}
    column_left = {zone: jobs[zone] - sum(value for (_, destination), value in result.items() if destination == zone) for zone in jobs}
    ranked = sorted(flows, key=lambda key: (-(flows[key] - result[key]), key))
    while any(row_left.values()):
        progressed = False
        for origin, destination in ranked:
            if row_left[origin] > 0 and column_left[destination] > 0:
                result[(origin, destination)] += 1
                row_left[origin] -= 1
                column_left[destination] -= 1
                progressed = True
        if not progressed:
            raise ValueError("supported cells cannot preserve integer marginals")
    if any(column_left.values()):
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
