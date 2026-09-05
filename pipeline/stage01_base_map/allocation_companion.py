"""Deterministic, lossless Stage 1 allocation-companion projection.

The companion is deliberately a serialization boundary only: every allocation
field comes from the final P0-A6R ``AllocationInventory``.  It must never use
the renderer projection or re-open a source dataset.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
from typing import Any, Mapping

from .allocation_inventory import (
    ALLOCATION_INVENTORY_SCHEMA_VERSION,
    AllocationInventory,
    LosslessAllocationBuilding,
    validate_allocation_inventory,
)


ALLOCATION_COMPANION_SCHEMA_VERSION = "stage01-allocation-companion/v1"


class AllocationCompanionError(ValueError):
    pass


@dataclass(frozen=True)
class AllocationCompanionArtifact:
    path: Path
    schema_version: str
    sha256: str
    record_count: int
    strategy: str
    authoritative_inventory_signature: str
    stable_id_set_signature: str

    def manifest_entry(self, *, relative_to: Path) -> dict[str, object]:
        return {
            "artifact_type": "stage1_allocation_companion",
            "path": str(self.path.relative_to(relative_to)),
            "schema_version": self.schema_version,
            "sha256": self.sha256,
            "record_count": self.record_count,
            "strategy": self.strategy,
            "authoritative_inventory_signature": self.authoritative_inventory_signature,
            "stable_id_set_signature": self.stable_id_set_signature,
            "validation_status": "PASS",
        }


def write_allocation_companion(inventory: AllocationInventory, destination: Path) -> AllocationCompanionArtifact:
    """Write canonical NDJSON features from the already-final inventory."""
    _require_final_inventory(inventory)
    result = validate_allocation_inventory(inventory)
    if result["status"] != "PASS":
        raise AllocationCompanionError(str(result["error"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as stream:
        for record in inventory.records:
            stream.write(_canonical_json(_feature(record)) + "\n")
    artifact = AllocationCompanionArtifact(
        destination, ALLOCATION_COMPANION_SCHEMA_VERSION, _file_sha256(destination),
        len(inventory.records), inventory.strategy, inventory.semantic_signature,
        stable_id_set_signature(inventory.records),
    )
    validate_allocation_companion(destination, expected=artifact)
    return artifact


def read_allocation_companion(path: Path, *, expected: AllocationCompanionArtifact | None = None) -> AllocationInventory:
    """Read the portable projection back to the P0-A6R internal contract."""
    if not path.is_file():
        raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_REQUIRED")
    if expected is not None and _file_sha256(path) != expected.sha256:
        raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_HASH_MISMATCH")
    records: list[LosslessAllocationBuilding] = []
    schema: str | None = None
    strategy: str | None = None
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                raise AllocationCompanionError(f"INVALID_ALLOCATION_COMPANION_RECORD:{line_number}")
            try:
                feature = json.loads(line)
                record = _record_from_feature(feature)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                raise AllocationCompanionError(f"INVALID_ALLOCATION_COMPANION_RECORD:{line_number}") from error
            value_schema = feature["properties"].get("schema_version")
            if schema is None:
                schema = value_schema
                strategy = record.strategy
            if value_schema != schema or record.strategy != strategy:
                raise AllocationCompanionError("INCONSISTENT_ALLOCATION_COMPANION_SCHEMA_OR_STRATEGY")
            records.append(record)
    # An approved creator exclusion may legitimately leave an empty final
    # building set.  The manifest remains the artifact-level schema authority
    # in that case because NDJSON has no header record.
    if not records and expected is not None:
        schema, strategy = expected.schema_version, expected.strategy
    if schema != ALLOCATION_COMPANION_SCHEMA_VERSION or strategy is None:
        raise AllocationCompanionError("UNSUPPORTED_ALLOCATION_COMPANION_SCHEMA")
    inventory = AllocationInventory(
        ALLOCATION_INVENTORY_SCHEMA_VERSION, strategy, tuple(records),
        _inventory_signature(records), {"record_count": len(records), "final_approved": True},
    )
    result = validate_allocation_inventory(inventory)
    if result["status"] != "PASS":
        raise AllocationCompanionError(str(result["error"]))
    if expected is not None:
        if len(records) != expected.record_count:
            raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_RECORD_COUNT_MISMATCH")
        if stable_id_set_signature(records) != expected.stable_id_set_signature:
            raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_STABLE_ID_SIGNATURE_MISMATCH")
        if inventory.semantic_signature != expected.authoritative_inventory_signature:
            raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_INVENTORY_SIGNATURE_MISMATCH")
    return inventory


def validate_allocation_companion(path: Path, *, expected: AllocationCompanionArtifact) -> dict[str, object]:
    """Validate Stage 1 output without reconstructing a second 1M-record inventory."""
    if not path.is_file() or _file_sha256(path) != expected.sha256:
        raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_HASH_MISMATCH")
    count = 0; schema = None; strategy = None; previous = None
    inventory_hash = _stream_hash_start(); id_hash = _stream_hash_start()
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip(): raise AllocationCompanionError(f"INVALID_ALLOCATION_COMPANION_RECORD:{line_number}")
            try: record = _record_from_feature(json.loads(line))
            except (TypeError, ValueError, json.JSONDecodeError) as error: raise AllocationCompanionError(f"INVALID_ALLOCATION_COMPANION_RECORD:{line_number}") from error
            if schema is None: schema, strategy = ALLOCATION_COMPANION_SCHEMA_VERSION, record.strategy
            if record.strategy != strategy or record.building_id <= (previous or "") or not _valid_record(record): raise AllocationCompanionError("INVALID_ALLOCATION_COMPANION_STREAM")
            previous = record.building_id; _stream_hash_item(inventory_hash, record.as_dict(), count); _stream_hash_item(id_hash, record.building_id, count); count += 1
    _stream_hash_finish(inventory_hash); _stream_hash_finish(id_hash)
    if count == 0:
        schema, strategy = expected.schema_version, expected.strategy
    if count != expected.record_count or schema != expected.schema_version or strategy != expected.strategy: raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_RECORD_COUNT_MISMATCH")
    if inventory_hash.hexdigest() != expected.authoritative_inventory_signature: raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_INVENTORY_SIGNATURE_MISMATCH")
    if id_hash.hexdigest() != expected.stable_id_set_signature: raise AllocationCompanionError("STAGE1_ALLOCATION_COMPANION_STABLE_ID_SIGNATURE_MISMATCH")
    return {"status": "PASS", "record_count": count, "strategy": strategy}


def stable_id_set_signature(records: tuple[LosslessAllocationBuilding, ...] | list[LosslessAllocationBuilding]) -> str:
    digest = _stream_hash_start()
    for index, record in enumerate(records): _stream_hash_item(digest, record.building_id, index)
    _stream_hash_finish(digest); return digest.hexdigest()


def _feature(record: LosslessAllocationBuilding) -> dict[str, object]:
    return {
        "type": "Feature",
        "geometry": record.geometry,
        "properties": {
            "schema_version": ALLOCATION_COMPANION_SCHEMA_VERSION,
            "building_id": record.building_id,
            "allocation_point": list(record.allocation_point),
            "allocation_point_crs": record.allocation_point_crs,
            "footprint_area_m2": record.footprint_area_m2,
            "source_lineage": dict(record.source_lineage),
            "building_strategy": record.strategy,
            "strategy_data": dict(record.strategy_data),
        },
    }


def _record_from_feature(feature: Mapping[str, Any]) -> LosslessAllocationBuilding:
    if feature.get("type") != "Feature" or not isinstance(feature.get("geometry"), dict):
        raise ValueError("feature")
    props = feature.get("properties")
    if not isinstance(props, Mapping) or props.get("schema_version") != ALLOCATION_COMPANION_SCHEMA_VERSION:
        raise ValueError("properties")
    point = props.get("allocation_point")
    area = props.get("footprint_area_m2")
    if not isinstance(point, list) or len(point) != 2 or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in point):
        raise ValueError("point")
    if not isinstance(area, (int, float)) or not math.isfinite(area):
        raise ValueError("area")
    required_mappings = ("source_lineage", "strategy_data")
    if not isinstance(props.get("building_id"), str) or not all(isinstance(props.get(key), Mapping) for key in required_mappings):
        raise ValueError("required")
    return LosslessAllocationBuilding(
        props["building_id"], dict(feature["geometry"]), (float(point[0]), float(point[1])),
        str(props.get("allocation_point_crs")), float(area), dict(props["source_lineage"]),
        str(props.get("building_strategy")), dict(props["strategy_data"]),
    )


def _require_final_inventory(inventory: AllocationInventory) -> None:
    if inventory.schema_version != ALLOCATION_INVENTORY_SCHEMA_VERSION or inventory.metrics.get("final_approved") is not True:
        raise AllocationCompanionError("ALLOCATION_COMPANION_REQUIRES_FINAL_APPROVED_INVENTORY")


def _inventory_signature(records: list[LosslessAllocationBuilding]) -> str:
    digest = _stream_hash_start()
    for index, record in enumerate(records): _stream_hash_item(digest, record.as_dict(), index)
    _stream_hash_finish(digest); return digest.hexdigest()

def _valid_record(record: LosslessAllocationBuilding) -> bool:
    return bool(record.building_id and record.source_lineage and record.allocation_point_crs == "EPSG:5179" and math.isfinite(record.footprint_area_m2) and record.footprint_area_m2 > 0 and len(record.allocation_point) == 2 and all(math.isfinite(value) for value in record.allocation_point))

def _stream_hash_start():
    digest = sha256(); digest.update(b"["); return digest
def _stream_hash_item(digest, value: object, index: int) -> None:
    if index: digest.update(b",")
    digest.update(_canonical_json(value).encode("utf-8"))
def _stream_hash_finish(digest) -> None: digest.update(b"]")


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
