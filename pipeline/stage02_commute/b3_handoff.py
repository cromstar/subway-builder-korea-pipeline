"""Durable, deterministic B3 integer O/D handoff for later B5 resumption."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Mapping

from .balancing import Stage2BalancedZoneDemand


B3_INTEGER_OD_HANDOFF_SCHEMA = "stage02-b3-integer-od-handoff/v1"


@dataclass(frozen=True)
class B3IntegerODHandoff:
    path: Path
    sha256: str
    origin_zone_ids: tuple[str, ...]
    destination_zone_ids: tuple[str, ...]
    integer_od: Mapping[tuple[str, str], int]
    total_flow: int
    provenance: Mapping[str, object]


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _payload(*, origin_zone_ids, destination_zone_ids, integer_od, provenance) -> dict[str, object]:
    origins = tuple(sorted(str(value) for value in origin_zone_ids))
    destinations = tuple(sorted(str(value) for value in destination_zone_ids))
    if not origins or origins != tuple(sorted(set(origins))) or not destinations or destinations != tuple(sorted(set(destinations))):
        raise ValueError("INVALID_B3_HANDOFF_ZONE_ORDER")
    rows = []
    for (origin, destination), flow in sorted(integer_od.items()):
        if origin not in origins or destination not in destinations or not isinstance(flow, int) or flow < 0:
            raise ValueError("INVALID_B3_HANDOFF_INTEGER_OD")
        rows.append({"origin_zone_id": origin, "destination_zone_id": destination, "flow": flow})
    if len({(row["origin_zone_id"], row["destination_zone_id"]) for row in rows}) != len(rows):
        raise ValueError("DUPLICATE_B3_HANDOFF_COORDINATE")
    return {
        "schema": B3_INTEGER_OD_HANDOFF_SCHEMA,
        "origin_zone_ids": list(origins),
        "destination_zone_ids": list(destinations),
        "integer_od": rows,
        "total_flow": sum(row["flow"] for row in rows),
        "provenance": dict(provenance),
    }


def write_b3_integer_od_handoff(balanced: Stage2BalancedZoneDemand, output_path: Path) -> B3IntegerODHandoff:
    """Persist the exact B3 output required by `decompose_node_od` atomically."""
    payload = _payload(
        origin_zone_ids=balanced.active_zones,
        destination_zone_ids=balanced.active_zones,
        integer_od=balanced.integer_od,
        provenance={
            "balance_metrics": dict(balanced.balance_metrics),
            "policy_metrics": dict(balanced.policy_metrics),
            "source_provenance": dict(balanced.provenance),
            "stage1_dependency": dict(balanced.stage1_dependency),
            "point_budget": balanced.point_budget,
        },
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.write_bytes(_canonical_bytes(payload) + b"\n")
    os.replace(temporary, output_path)
    return load_b3_integer_od_handoff(output_path)


def load_b3_integer_od_handoff(path: Path, *, expected_sha256: str | None = None) -> B3IntegerODHandoff:
    try:
        raw = path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("INVALID_B3_INTEGER_OD_HANDOFF") from error
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("B3_INTEGER_OD_HANDOFF_SHA256_MISMATCH")
    if not isinstance(payload, Mapping) or payload.get("schema") != B3_INTEGER_OD_HANDOFF_SCHEMA:
        raise ValueError("UNSUPPORTED_B3_INTEGER_OD_HANDOFF")
    origins = payload.get("origin_zone_ids")
    destinations = payload.get("destination_zone_ids")
    rows = payload.get("integer_od")
    provenance = payload.get("provenance")
    if not isinstance(origins, list) or not isinstance(destinations, list) or not isinstance(rows, list) or not isinstance(provenance, Mapping):
        raise ValueError("MALFORMED_B3_INTEGER_OD_HANDOFF")
    origin_ids = tuple(origins); destination_ids = tuple(destinations)
    if origin_ids != tuple(sorted(set(origin_ids))) or destination_ids != tuple(sorted(set(destination_ids))) or not origin_ids or not destination_ids:
        raise ValueError("MALFORMED_B3_HANDOFF_ZONE_ORDER")
    integer_od: dict[tuple[str, str], int] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("MALFORMED_B3_INTEGER_OD_HANDOFF")
        origin, destination, flow = row.get("origin_zone_id"), row.get("destination_zone_id"), row.get("flow")
        if not isinstance(origin, str) or not isinstance(destination, str) or type(flow) is not int or flow < 0:
            raise ValueError("MALFORMED_B3_INTEGER_OD_HANDOFF")
        if origin not in origin_ids or destination not in destination_ids or (origin, destination) in integer_od:
            raise ValueError("MALFORMED_B3_INTEGER_OD_HANDOFF")
        integer_od[(origin, destination)] = flow
    total = sum(integer_od.values())
    if payload.get("total_flow") != total:
        raise ValueError("B3_INTEGER_OD_HANDOFF_TOTAL_MISMATCH")
    return B3IntegerODHandoff(path, digest, origin_ids, destination_ids, dict(sorted(integer_od.items())), total, dict(provenance))
