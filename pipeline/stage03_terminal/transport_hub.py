"""Generic additive Stage 3 transport-hub demand.

The module deliberately has no city branches.  A city profile supplies approved
facilities and source receipts; this module verifies, integerizes, allocates,
routes, shards, and merges them onto an already-certified Stage 2 payload.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from hashlib import sha256
import copy
import json
from pathlib import Path
from typing import Callable, Iterable, Mapping


DEFAULT_GROUP_MAX = 200
HARD_GROUP_MAX = 400
SUPPORTED_HUB_TYPES = frozenset({"AIRPORT", "INTERCITY_RAIL", "INTERCITY_BUS", "EXPRESS_BUS", "INTERREGIONAL_PASSENGER_PORT"})
DISPLAY_ID_PREFIX_BY_HUB_TYPE = {"AIRPORT": "AIR_"}
SOURCE_METRICS_REQUIRING_HALF = frozenset({"ARRIVALS_PLUS_DEPARTURES", "BOARDINGS_PLUS_ALIGHTINGS"})
SOURCE_DIRECTIONALITY = frozenset({"BIDIRECTIONAL", "ONE_WAY"})
CATCHMENT_POLICIES = frozenset({"DIRECT_OBSERVED_FACILITY_MODE_EVIDENCE", "FULL_MAP_ATTRIBUTION"})


class Stage3Error(ValueError):
    pass


@dataclass(frozen=True)
class ActivityReceipt:
    source_id: str
    source_file: str | None
    sha256: str | None
    source_period: str
    source_metric: str
    source_directionality: str
    raw_activity: int
    period_days: int
    divide_by_2: bool

    def capacity(self) -> Decimal:
        if self.raw_activity < 0 or self.period_days <= 0:
            raise Stage3Error("INVALID_ACTIVITY_RECEIPT")
        value = Decimal(self.raw_activity) / Decimal(self.period_days)
        return value / Decimal(2) if self.divide_by_2 else value


@dataclass(frozen=True)
class FacilityConfig:
    facility_id: str
    facility_name: str
    facility_type: str
    longitude: Decimal
    latitude: Decimal
    anchor_source: str
    receipts: tuple[ActivityReceipt, ...]

    def capacity(self) -> Decimal:
        return sum((receipt.capacity() for receipt in self.receipts), Decimal())

    def destination_point_id(self) -> str:
        """Return the game-facing destination identity for this hub type.

        Subway Builder's established airport renderer uses the ``AIR_`` point
        identifier prefix. Other transport hubs retain the Stage 3 namespace.
        """
        prefix = DISPLAY_ID_PREFIX_BY_HUB_TYPE.get(self.facility_type)
        return f"{prefix}{self.facility_id}" if prefix else f"STAGE3_HUB_{self.facility_id}"


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise Stage3Error("INVALID_DECIMAL") from exc


def validate_profile_header(data: Mapping[str, object], *, city_code: str | None = None) -> None:
    if not isinstance(data, dict) or data.get("schema_version") != "stage03-transport-hub-profile/v1":
        raise Stage3Error("INVALID_STAGE3_PROFILE")
    if city_code is not None and data.get("city_code") != city_code:
        raise Stage3Error("STAGE3_CITY_MISMATCH")
    if data.get("demand_unit") != "DAILY_ONE_WAY_PASSENGER_TRIP_EQUIVALENTS":
        raise Stage3Error("INVALID_DEMAND_UNIT")
    if data.get("facility_selection_policy") != "ALL_INTERREGIONAL_PASSENGER_TERMINALS_PLUS_HUMAN_REVIEW":
        raise Stage3Error("INVALID_FACILITY_SELECTION_POLICY")
    if data.get("catchment_policy") not in CATCHMENT_POLICIES:
        raise Stage3Error("UNAPPROVED_CATCHMENT_POLICY")
    if data.get("catchment_policy") == "FULL_MAP_ATTRIBUTION" and data.get("human_review", {}).get("status") != "APPROVED":
        raise Stage3Error("FULL_MAP_ATTRIBUTION_REQUIRES_HUMAN_REVIEW")
    facilities = data.get("facilities")
    if not isinstance(facilities, list) or not facilities:
        raise Stage3Error("MISSING_STAGE3_FACILITIES")
    ids = set()
    for facility in facilities:
        if not isinstance(facility, dict) or facility.get("facility_id") in ids:
            raise Stage3Error("DUPLICATE_OR_INVALID_FACILITY")
        ids.add(facility["facility_id"])


def load_profile(path: Path, *, city_code: str | None = None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_profile_header(data, city_code=city_code)
    return data


def facilities_from_profile(profile: Mapping[str, object]) -> tuple[FacilityConfig, ...]:
    validate_profile_header(profile)
    output = []
    for row in profile["facilities"]:
        if row.get("facility_type") not in SUPPORTED_HUB_TYPES:
            raise Stage3Error("UNSUPPORTED_HUB_TYPE")
        receipts = []
        for receipt in row.get("receipts", []):
            required = ("source_id", "source_period", "source_metric", "source_directionality", "raw_activity", "period_days", "divide_by_2")
            if any(key not in receipt for key in required):
                raise Stage3Error("INCOMPLETE_ACTIVITY_RECEIPT")
            metric = str(receipt["source_metric"])
            directionality = str(receipt["source_directionality"])
            divide_by_2 = bool(receipt["divide_by_2"])
            if directionality not in SOURCE_DIRECTIONALITY:
                raise Stage3Error("INVALID_SOURCE_DIRECTIONALITY")
            if metric in SOURCE_METRICS_REQUIRING_HALF and not divide_by_2:
                raise Stage3Error("BIDIRECTIONAL_METRIC_REQUIRES_HALF")
            if directionality == "ONE_WAY" and divide_by_2:
                raise Stage3Error("ONE_WAY_METRIC_MUST_NOT_BE_HALVED")
            receipts.append(ActivityReceipt(
                source_id=str(receipt["source_id"]), source_file=receipt.get("source_file"), sha256=receipt.get("sha256"),
                source_period=str(receipt["source_period"]), source_metric=metric,
                source_directionality=directionality, raw_activity=int(receipt["raw_activity"]),
                period_days=int(receipt["period_days"]), divide_by_2=divide_by_2))
        if not receipts:
            raise Stage3Error("MISSING_ACTIVITY_RECEIPT")
        output.append(FacilityConfig(str(row["facility_id"]), str(row["facility_name"]), str(row["facility_type"]),
            _decimal(row["longitude"]), _decimal(row["latitude"]), str(row["anchor_source"]), tuple(receipts)))
    return tuple(sorted(output, key=lambda item: item.facility_id))


def verify_receipt_files(facilities: Iterable[FacilityConfig], audit_root: Path) -> None:
    """Verify only configured raw receipts; synthetic/policy receipts have no file."""
    for facility in facilities:
        for receipt in facility.receipts:
            if receipt.source_file is None:
                continue
            path = audit_root / receipt.source_file
            if not path.is_file() or receipt.sha256 is None:
                raise Stage3Error("MISSING_RECEIPT_FILE")
            if sha256(path.read_bytes()).hexdigest() != receipt.sha256:
                raise Stage3Error("RECEIPT_SHA256_MISMATCH")


def largest_remainder(values: Mapping[str, Decimal]) -> dict[str, int]:
    if any(value < 0 for value in values.values()):
        raise Stage3Error("NEGATIVE_CAPACITY")
    floors = {key: int(value.to_integral_value(rounding=ROUND_FLOOR)) for key, value in values.items()}
    target = int(sum(values.values()).to_integral_value(rounding=ROUND_HALF_UP))
    extra = target - sum(floors.values())
    if extra < 0 or extra > len(values):
        raise Stage3Error("INTEGERIZATION_INCONSISTENCY")
    for key in sorted(values, key=lambda item: (-(values[item] - floors[item]), item))[:extra]:
        floors[key] += 1
    return dict(sorted(floors.items()))


def resident_weights(stage2_payload: Mapping[str, object]) -> dict[str, int]:
    points = stage2_payload.get("points")
    if not isinstance(points, list):
        raise Stage3Error("INVALID_STAGE2_PAYLOAD")
    result = {str(point["id"]): int(point["residents"]) for point in points if isinstance(point, dict) and int(point.get("residents", 0)) > 0}
    if not result or sum(result.values()) <= 0:
        raise Stage3Error("MISSING_STAGE2_RESIDENT_ORIGINS")
    return dict(sorted(result.items()))


def allocate_origins(facility_capacities: Mapping[str, int], weights: Mapping[str, int]) -> dict[str, dict[str, int]]:
    total_weight = sum(weights.values())
    if total_weight <= 0:
        raise Stage3Error("INVALID_RESIDENT_WEIGHTS")
    result: dict[str, dict[str, int]] = {}
    for facility_id, capacity in sorted(facility_capacities.items()):
        exact = {origin: Decimal(capacity) * Decimal(weight) / Decimal(total_weight) for origin, weight in sorted(weights.items())}
        parts = largest_remainder(exact)
        if sum(parts.values()) != capacity:
            raise Stage3Error("ORIGIN_ALLOCATION_CONSERVATION_FAILURE")
        result[facility_id] = {origin: size for origin, size in parts.items() if size}
    return result


def build_unrouted_od(allocations: Mapping[str, Mapping[str, int]]) -> list[dict]:
    return [{"facility_id": facility, "origin_id": origin, "flow": flow} for facility, origins in sorted(allocations.items()) for origin, flow in sorted(origins.items()) if flow > 0]


def route_od(records: Iterable[Mapping[str, object]], points: Mapping[str, Mapping[str, object]], facilities: Mapping[str, FacilityConfig], route: Callable[[float, float, float, float], tuple[float, float]]) -> list[dict]:
    """Route every origin/facility pair.  A caller owns durable checkpointing."""
    routed = []
    for record in records:
        origin = points.get(str(record["origin_id"])); facility = facilities[str(record["facility_id"])]
        if not origin or not isinstance(origin.get("location"), list) or len(origin["location"]) != 2:
            raise Stage3Error("INVALID_STAGE2_ORIGIN_ANCHOR")
        try:
            distance, seconds = route(float(origin["location"][0]), float(origin["location"][1]), float(facility.longitude), float(facility.latitude))
        except Exception as exc:
            raise Stage3Error("STAGE3_ROUTE_FAILED") from exc
        if distance < 0 or seconds < 0:
            raise Stage3Error("INVALID_STAGE3_ROUTE")
        routed.append({**record, "drivingDistance": int(round(distance)), "drivingSeconds": int(round(seconds)), "routing_status": "SUCCESS"})
    return routed


def merge_transport_hub_layer(stage2_payload: Mapping[str, object], facilities: Mapping[str, FacilityConfig], routed: Iterable[Mapping[str, object]], *, max_group_size: int = DEFAULT_GROUP_MAX) -> dict:
    if not 0 < max_group_size <= HARD_GROUP_MAX:
        raise Stage3Error("INVALID_GROUP_SIZE_LIMIT")
    base = copy.deepcopy(stage2_payload)
    if not isinstance(base.get("points"), list) or not isinstance(base.get("pops"), list):
        raise Stage3Error("INVALID_STAGE2_PAYLOAD")
    base_ids = {point.get("id") for point in base["points"]}
    if len(base_ids) != len(base["points"]):
        raise Stage3Error("DUPLICATE_STAGE2_POINT")
    point_by_id = {point["id"]: point for point in base["points"]}
    destination_ids = {facility.destination_point_id() for facility in facilities.values()}
    if base_ids & destination_ids:
        raise Stage3Error("STAGE3_POINT_ID_COLLISION")
    routed_records = sorted(routed, key=lambda item: (str(item["facility_id"]), str(item["origin_id"])))
    destination_jobs = {facility_id: 0 for facility_id in facilities}
    for record in routed_records:
        facility_id = str(record["facility_id"])
        if facility_id not in destination_jobs:
            raise Stage3Error("UNKNOWN_STAGE3_FACILITY")
        if record.get("routing_status") != "SUCCESS" or int(record.get("flow", 0)) <= 0:
            raise Stage3Error("UNROUTED_STAGE3_FLOW")
        destination_jobs[facility_id] += int(record["flow"])
    for facility_id, facility in sorted(facilities.items()):
        # Subway Builder renders destination demand from the point's jobs value.
        # The value must therefore equal the incoming Stage 3 population flow.
        base["points"].append({"id": facility.destination_point_id(), "location": [float(facility.longitude), float(facility.latitude)], "jobs": destination_jobs[facility_id], "residents": 0, "popIds": []})
    point_by_id = {point["id"]: point for point in base["points"]}
    existing = {pop.get("id") for pop in base["pops"]}; new = []
    for index, record in enumerate(routed_records):
        left = int(record["flow"]); shard = 0; destination = facilities[str(record["facility_id"])].destination_point_id()
        while left:
            size = min(left, max_group_size); pop_id = f"stage3-{index:08d}-{shard:04d}"
            if pop_id in existing:
                raise Stage3Error("STAGE3_POP_ID_COLLISION")
            pop = {"id": pop_id, "size": size, "residenceId": record["origin_id"], "jobId": destination, "drivingDistance": int(record["drivingDistance"]), "drivingSeconds": int(record["drivingSeconds"]), "stage": "TRANSPORT_HUB_SPECIAL_DEMAND", "facilityId": record["facility_id"]}
            new.append(pop); point_by_id[record["origin_id"]].setdefault("popIds", []).append(pop_id); point_by_id[destination]["popIds"].append(pop_id)
            existing.add(pop_id); left -= size; shard += 1
    base["points"] = sorted(base["points"], key=lambda item: item["id"]); base["pops"] = sorted(base["pops"] + new, key=lambda item: item["id"])
    validate_merged_payload(base, max_group_size)
    return base


def validate_merged_payload(payload: Mapping[str, object], max_group_size: int = DEFAULT_GROUP_MAX) -> None:
    points, pops = payload.get("points"), payload.get("pops")
    if not isinstance(points, list) or not isinstance(pops, list):
        raise Stage3Error("INVALID_DEMAND_SCHEMA")
    point_ids = [point.get("id") for point in points if isinstance(point, dict)]; pop_ids = [pop.get("id") for pop in pops if isinstance(pop, dict)]
    if len(point_ids) != len(points) or len(set(point_ids)) != len(point_ids) or len(set(pop_ids)) != len(pops):
        raise Stage3Error("DUPLICATE_DEMAND_IDENTIFIER")
    point_set, pop_set = set(point_ids), set(pop_ids)
    for pop in pops:
        if not isinstance(pop, dict) or not isinstance(pop.get("size"), int) or not 0 < pop["size"] <= max_group_size:
            raise Stage3Error("INVALID_POPULATION_GROUP")
        if pop.get("residenceId") not in point_set or pop.get("jobId") not in point_set:
            raise Stage3Error("DANGLING_POPULATION_LINK")
    point_by_id = {point["id"]: point for point in points}
    links = {point["id"]: set(point.get("popIds", [])) for point in points}
    if any(not listed <= pop_set for listed in links.values()):
        raise Stage3Error("DANGLING_POINT_POP_LINK")
    for pop in pops:
        if pop["id"] not in links[pop["residenceId"]] or pop["id"] not in links[pop["jobId"]]:
            raise Stage3Error("MISSING_ENDPOINT_POP_LINK")
    stage3_destinations: dict[str, int] = {}
    for pop in pops:
        if pop.get("stage") == "TRANSPORT_HUB_SPECIAL_DEMAND":
            destination = pop["jobId"]
            stage3_destinations[destination] = stage3_destinations.get(destination, 0) + pop["size"]
    for destination, incoming_flow in stage3_destinations.items():
        point = point_by_id[destination]
        if not isinstance(point.get("jobs"), int) or point["jobs"] != incoming_flow:
            raise Stage3Error("STAGE3_DESTINATION_JOBS_MISMATCH")


def payload_sha256(payload: Mapping[str, object]) -> str:
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
