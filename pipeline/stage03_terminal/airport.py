"""Portable airport-only additive-demand primitives."""
from __future__ import annotations
from .merge import validate_airport_layer


SUPPORTED_HUB_TYPES = {"airport"}


def require_supported_hub(hub_type: str) -> None:
    if hub_type not in SUPPORTED_HUB_TYPES:
        raise NotImplementedError(f"terminal type {hub_type!r} is NOT_IMPLEMENTED; airport methodology must not be reused")


def validate_activity(record: dict) -> None:
    required = ("airport_id", "terminal_id", "source_id", "source_period", "activity_type", "activity_unit", "provenance_status")
    if record.get("hub_type") != "airport" or any(not isinstance(record.get(key), str) or not record[key] for key in required):
        raise ValueError("invalid airport activity record")
    if not isinstance(record["activity_value"], int) or record["activity_value"] < 0:
        raise ValueError("airport activity_value must be a non-negative integer")


def convert_activity(record: dict, policy: dict) -> int:
    """Apply an explicitly supplied, city/airport-specific conversion policy."""
    validate_activity(record)
    divisor = policy.get("activity_divisor"); numerator = policy.get("numerator", 1); denominator = policy.get("denominator", 1)
    if not all(isinstance(value, int) and value > 0 for value in (divisor, numerator, denominator)):
        raise ValueError("conversion policy requires positive integer divisor/numerator/denominator")
    return (record["activity_value"] * numerator + divisor * denominator // 2) // (divisor * denominator)


def split_terminals(total: int, terminal_weights: dict[str, int]) -> dict[str, int]:
    if not isinstance(total, int) or total < 0 or not terminal_weights or any(not isinstance(v, int) or v < 0 for v in terminal_weights.values()):
        raise ValueError("invalid terminal split")
    weight = sum(terminal_weights.values())
    if total and not weight: raise ValueError("positive terminal weight required")
    raw = {key: total * value / weight for key, value in terminal_weights.items()} if weight else {key: 0 for key in terminal_weights}
    result = {key: int(value) for key, value in raw.items()}
    for key in sorted(terminal_weights, key=lambda item: (-(raw[item] - result[item]), item))[:total - sum(result.values())]: result[key] += 1
    return result


def distribute_origins(total: int, origin_weights: dict[str, int]) -> dict[str, int]:
    """Deterministic integer distribution of one airport terminal's demand."""
    return split_terminals(total, origin_weights)


def airport_layer(terminal_points: list[dict], routed_od: list[dict], base_point_ids: set[str]) -> dict:
    """Create a commute-compatible airport-only additive layer from routed O/D."""
    points = [{"id": item["id"], "popIds": []} for item in sorted(terminal_points, key=lambda item: item["id"])]
    point_by_id = {item["id"]: item for item in points}
    if len(point_by_id) != len(points): raise ValueError("duplicate airport point id")
    populations = []
    for index, route in enumerate(sorted(routed_od, key=lambda item: (item["origin_id"], item["destination_id"]))):
        origin, destination, size = route.get("origin_id"), route.get("destination_id"), route.get("size")
        if origin not in base_point_ids or destination not in point_by_id or not isinstance(size, int) or size <= 0:
            raise ValueError("invalid airport routed O/D")
        if not all(isinstance(route.get(key), (int, float)) and route[key] >= 0 for key in ("drivingDistance", "drivingSeconds")):
            raise ValueError("airport route fields required")
        pop_id = f"airport-{index:08d}"
        population = {"id": pop_id, "size": size, "residenceId": origin, "jobId": destination, "drivingDistance": route["drivingDistance"], "drivingSeconds": route["drivingSeconds"]}
        populations.append(population); point_by_id[destination]["popIds"].append(pop_id)
    layer = {"points": points, "populations": populations}
    errors = validate_airport_layer(layer, base_point_ids)
    if errors: raise ValueError("invalid airport layer: " + "; ".join(errors))
    return layer
