"""Additive airport merge; it never mutates the Stage 2 payload."""
from __future__ import annotations
import copy


def validate_payload(payload: dict) -> list[str]:
    points, populations = payload.get("points"), payload.get("populations")
    if not isinstance(points, list) or not isinstance(populations, list): return ["points and populations must be arrays"]
    point_ids = [item.get("id") for item in points if isinstance(item, dict)]
    pop_ids = [item.get("id") for item in populations if isinstance(item, dict)]
    errors = []
    if len(point_ids) != len(set(point_ids)): errors.append("duplicate point id")
    if len(pop_ids) != len(set(pop_ids)): errors.append("duplicate population id")
    point_set, pop_set = set(point_ids), set(pop_ids)
    for population in populations:
        if not isinstance(population, dict): errors.append("population must be object"); continue
        if population.get("residenceId") not in point_set or population.get("jobId") not in point_set: errors.append("orphan residence/job link")
        if not isinstance(population.get("size"), int) or population["size"] <= 0: errors.append("invalid population size")
        if not all(isinstance(population.get(key), (int, float)) and population[key] >= 0 for key in ("drivingDistance", "drivingSeconds")): errors.append("missing route fields")
    for point in points:
        if not isinstance(point, dict) or not all(pop_id in pop_set for pop_id in point.get("popIds", [])): errors.append("orphan popId")
    return errors


def validate_airport_layer(layer: dict, base_point_ids: set[str]) -> list[str]:
    """Validate an additive layer whose origins are supplied by Stage 2."""
    points, populations = layer.get("points"), layer.get("populations")
    if not isinstance(points, list) or not isinstance(populations, list): return ["points and populations must be arrays"]
    terminal_ids = {item.get("id") for item in points if isinstance(item, dict)}; pop_ids = {item.get("id") for item in populations if isinstance(item, dict)}
    errors=[]
    if len(terminal_ids) != len(points) or len(pop_ids) != len(populations): errors.append("duplicate airport identifiers")
    for population in populations:
        if not isinstance(population,dict): errors.append("population must be object"); continue
        if population.get("residenceId") not in base_point_ids or population.get("jobId") not in terminal_ids: errors.append("airport layer has invalid base/terminal linkage")
        if not isinstance(population.get("size"),int) or population["size"]<=0: errors.append("invalid population size")
        if not all(isinstance(population.get(key),(int,float)) and population[key]>=0 for key in ("drivingDistance","drivingSeconds")): errors.append("missing route fields")
    for point in points:
        if not isinstance(point,dict) or not all(pop_id in pop_ids for pop_id in point.get("popIds",[])): errors.append("orphan popId")
    return errors


def merge_airport_additive(base: dict, airport: dict) -> dict:
    """Return deterministic Stage 2 + airport payload and preserve inputs."""
    if validate_payload(base): raise ValueError("base payload must validate before merge")
    base_copy, airport_copy = copy.deepcopy(base), copy.deepcopy(airport)
    point_ids = {item["id"] for item in base_copy["points"]}; pop_ids = {item["id"] for item in base_copy["populations"]}
    if validate_airport_layer(airport_copy, point_ids): raise ValueError("airport layer must validate against base point IDs")
    if point_ids & {item["id"] for item in airport_copy["points"]} or pop_ids & {item["id"] for item in airport_copy["populations"]}:
        raise ValueError("airport layer duplicates base identifiers")
    base_by_id = {item["id"]: item for item in base_copy["points"]}
    for population in airport_copy["populations"]:
        base_by_id[population["residenceId"]].setdefault("popIds", []).append(population["id"])
    merged = {"points": sorted(base_copy["points"] + airport_copy["points"], key=lambda item: item["id"]), "populations": sorted(base_copy["populations"] + airport_copy["populations"], key=lambda item: item["id"])}
    errors = validate_payload(merged)
    if errors: raise ValueError("merged payload invalid: " + "; ".join(errors))
    return merged
