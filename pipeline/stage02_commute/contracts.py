"""Stage 2 production input contracts; this module never parses source data."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping


DATA_PREFIX = "${SUBWAY_BUILDER_DATA}/"


class Stage2SourceType(str, Enum):
    SGIS_RESIDENT_GRID = "SGIS_RESIDENT_GRID"
    SGIS_EMPLOYMENT_GRID = "SGIS_EMPLOYMENT_GRID"
    SGIS_GRID_BOUNDARY = "SGIS_GRID_BOUNDARY"
    ADMIN_ZONE_BOUNDARY = "ADMIN_ZONE_BOUNDARY"
    COMMUTE_OD = "COMMUTE_OD"
    COMMUTE_OD_CODEBOOK = "COMMUTE_OD_CODEBOOK"
    KTDB_ZONE_CENTROID = "KTDB_ZONE_CENTROID"
    KTDB_ZONE_ALLOCATION_GEOMETRY = "KTDB_ZONE_ALLOCATION_GEOMETRY"
    STAGE1_BUILDING_OUTPUT = "STAGE1_BUILDING_OUTPUT"


PREREQUISITE_BY_TYPE = {
    Stage2SourceType.SGIS_RESIDENT_GRID: "MISSING_SGIS_RESIDENT_SOURCE",
    Stage2SourceType.SGIS_EMPLOYMENT_GRID: "MISSING_SGIS_EMPLOYMENT_SOURCE",
    Stage2SourceType.SGIS_GRID_BOUNDARY: "MISSING_GRID_BOUNDARY",
    Stage2SourceType.ADMIN_ZONE_BOUNDARY: "MISSING_ADMIN_BOUNDARY",
    Stage2SourceType.COMMUTE_OD: "MISSING_OD_SOURCE",
    Stage2SourceType.COMMUTE_OD_CODEBOOK: "MISSING_OD_CODEBOOK",
    Stage2SourceType.KTDB_ZONE_CENTROID: "MISSING_KTDB_ZONE_CENTROID_SOURCE",
    Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY: "MISSING_KTDB_ZONE_ALLOCATION_GEOMETRY_SOURCE",
    Stage2SourceType.STAGE1_BUILDING_OUTPUT: "MISSING_STAGE1_OUTPUT",
}
APPROVAL_STATES = {"APPROVED", "CANDIDATE", "REFERENCE_ONLY", "MISSING", "REQUIRES_APPROVAL"}


@dataclass(frozen=True)
class TypedSourceReceipt:
    source_type: Stage2SourceType
    source_id: str
    version: str
    provider: str
    format: str
    required: bool
    approval_status: str
    path_template: str | None = None
    expected_sha256: str | None = None
    crs: str | None = None
    provenance_note: str | None = None
    parser_options: Mapping[str, object] | None = None


@dataclass(frozen=True)
class Stage1OutputReference:
    manifest_path: Path
    building_path: Path
    expected_building_sha256: str
    expected_city: str
    required_attributes: tuple[str, ...] = ("stable_id", "geometry")


@dataclass(frozen=True)
class OSRMRuntimeConfig:
    endpoint: str | None
    profile: str
    timeout_seconds: int
    batch_size: int
    concurrency: int
    retry_limit: int
    checkpoint_policy: str


@dataclass(frozen=True)
class Stage2Output:
    demand_data: Path | None
    manifest: Path | None
    validation_report: Path | None
    routing_report: Path | None
    run_directory: Path


def receipt_from_mapping(value: Mapping) -> TypedSourceReceipt:
    try:
        receipt = TypedSourceReceipt(
            source_type=Stage2SourceType(value["source_type"]), source_id=value["source_id"],
            version=value["version"], provider=value["provider"], format=value["format"],
            required=value["required"], approval_status=value["approval_status"],
            path_template=value.get("path_template"), expected_sha256=value.get("expected_sha256"),
            crs=value.get("crs"), provenance_note=value.get("provenance_note"), parser_options=value.get("parser_options"),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("INVALID_STAGE2_TYPED_SOURCE_RECEIPT") from error
    validate_typed_receipt(receipt)
    return receipt


def validate_typed_receipt(receipt: TypedSourceReceipt) -> None:
    if not all(isinstance(value, str) and value.strip() for value in (receipt.source_id, receipt.version, receipt.provider, receipt.format)):
        raise ValueError("INVALID_STAGE2_TYPED_SOURCE_RECEIPT")
    if not isinstance(receipt.required, bool) or receipt.approval_status not in APPROVAL_STATES:
        raise ValueError("INVALID_STAGE2_TYPED_SOURCE_RECEIPT")
    if receipt.path_template is not None and (not isinstance(receipt.path_template, str) or not receipt.path_template.startswith(DATA_PREFIX)):
        raise ValueError("STAGE2_SOURCE_PATH_MUST_BE_PORTABLE")
    if receipt.expected_sha256 is not None and (not isinstance(receipt.expected_sha256, str) or len(receipt.expected_sha256) != 64 or any(char not in "0123456789abcdef" for char in receipt.expected_sha256)):
        raise ValueError("INVALID_STAGE2_SOURCE_SHA256")
    if receipt.parser_options is not None and not isinstance(receipt.parser_options, Mapping):
        raise ValueError("INVALID_STAGE2_SOURCE_PARSER_OPTIONS")
    if receipt.approval_status == "APPROVED" and (receipt.path_template is None or receipt.expected_sha256 is None):
        raise ValueError("APPROVED_STAGE2_RECEIPT_REQUIRES_PATH_AND_SHA256")


def validate_profile_contract(profile: Mapping) -> dict:
    errors: list[str] = []
    production = profile.get("production")
    if not isinstance(production, dict): return {"status": "FAIL", "errors": ["production contract required"]}
    receipts = production.get("source_receipts")
    if not isinstance(receipts, list): errors.append("typed source_receipts required")
    else:
        parsed = []
        for row in receipts:
            try: parsed.append(receipt_from_mapping(row))
            except ValueError as error: errors.append(str(error))
        types = {item.source_type for item in parsed}
        if len(types) != len(parsed): errors.append("duplicate Stage 2 source type")
        base_types = set(Stage2SourceType) - {Stage2SourceType.KTDB_ZONE_CENTROID, Stage2SourceType.KTDB_ZONE_ALLOCATION_GEOMETRY}
        if not base_types <= types or not types <= set(Stage2SourceType): errors.append("all required Stage 2 source types must be declared")
    external = production.get("external_flow_policy", {})
    if not isinstance(external, dict) or not isinstance(external.get("policy_type"), str) or not isinstance(external.get("represent_external_gateway"), bool) or not isinstance(external.get("redistribute_external_flow"), bool): errors.append("invalid external-flow policy")
    normalization = production.get("normalization_policy", {})
    if not isinstance(normalization, dict) or normalization.get("policy_type") not in {"FIXED_TARGETS", "NORMALIZE_TO_JOB_TOTAL", "EMPLOYMENT_TOTAL_AS_COMMON_TARGET", "PRESERVE_SOURCE_TOTALS"}: errors.append("invalid normalization policy")
    component_policy = production.get("structural_zero_policy")
    hall_policy = production.get("hall_support_policy")
    if component_policy is not None:
        if not isinstance(component_policy, Mapping) or component_policy.get("policy_type") != "MINIMAL_COMPONENT_BRIDGE" or not isinstance(component_policy.get("pseudocount"), (int, float)) or component_policy["pseudocount"] <= 0 or not isinstance(component_policy.get("repair_receipt"), Mapping):
            errors.append("invalid component structural-support policy")
    if hall_policy is not None:
        if component_policy is None:
            errors.append("Hall support policy requires preceding component policy")
        if not isinstance(hall_policy, Mapping) or hall_policy.get("policy_type") != "MINIMAL_HALL_SUPPORT_REPAIR" or not isinstance(hall_policy.get("pseudocount"), (int, float)) or hall_policy["pseudocount"] <= 0 or not isinstance(hall_policy.get("repair_receipt"), Mapping) or not isinstance(hall_policy.get("feasibility_receipt"), Mapping) or not isinstance(hall_policy.get("ipf_audit_receipt"), Mapping):
            errors.append("invalid Hall structural-support policy")
        elif component_policy is not None and component_policy.get("pseudocount") != hall_policy.get("pseudocount"):
            errors.append("structural-support pseudocount must agree across phases")
    if not isinstance(production.get("point_budget"), int) or production["point_budget"] <= 0: errors.append("positive point_budget required")
    allocation = production.get("allocation_policy")
    if profile.get("city_code") == "TEMPLATE":
        if not isinstance(allocation, dict) or allocation.get("status") != "REQUIRES_APPROVAL": errors.append("template allocation policy approval required")
    elif not isinstance(allocation, dict) or not {"primary_match", "nearby_radius_m", "fallback_mode", "weighting_mode", "raw_node_cell_m", "merge_strategy"} <= set(allocation):
        errors.append("Stage 2 building allocation policy required")
    if not isinstance(production.get("stage1_dependency"), dict): errors.append("Stage 1 output dependency required")
    osrm = production.get("osrm_runtime_policy", {})
    required_osrm = {"profile", "timeout_seconds", "batch_size", "concurrency", "retry_limit", "checkpoint_policy"}
    if not isinstance(osrm, dict) or not required_osrm <= set(osrm): errors.append("OSRM runtime policy required")
    status = production.get("status")
    if profile.get("city_code") == "TEMPLATE":
        if status != "NON_EXECUTABLE_REQUIRES_APPROVAL": errors.append("template must be non-executable")
    elif status != "REQUIRES_APPROVED_RUNTIME_INPUTS": errors.append("city must require approved runtime inputs")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors}


def preflight_required_receipts(
    profile: Mapping,
    supplied: Mapping[str, Path] | None = None,
    *,
    runtime_receipts: Iterable[TypedSourceReceipt] | None = None,
    source_types: Iterable[Stage2SourceType] | None = None,
) -> list[str]:
    """Validate declared prerequisites against one explicit supplied state.

    ``supplied`` preserves the original path-presence seam.  Production raw
    runtime composition supplies ``runtime_receipts`` instead, so the exact
    typed receipts subsequently parsed by B2 are what preflight validates.
    """
    selected = set(source_types) if source_types is not None else None
    supplied = supplied or {}
    actual_by_type: dict[Stage2SourceType, TypedSourceReceipt] = {}
    if runtime_receipts is not None:
        for receipt in runtime_receipts:
            validate_typed_receipt(receipt)
            if receipt.source_type in actual_by_type:
                raise ValueError("DUPLICATE_STAGE2_RUNTIME_RECEIPT_TYPE")
            actual_by_type[receipt.source_type] = receipt
    missing: list[str] = []
    for row in profile["production"]["source_receipts"]:
        declared = receipt_from_mapping(row)
        if selected is not None and declared.source_type not in selected:
            continue
        if not declared.required:
            continue
        if runtime_receipts is None:
            valid = declared.approval_status == "APPROVED" and declared.source_id in supplied
        else:
            actual = actual_by_type.get(declared.source_type)
            valid = (
                actual is not None
                and actual.source_id == declared.source_id
                and actual.approval_status == "APPROVED"
                and actual.path_template is not None
                and actual.expected_sha256 is not None
            )
        if not valid:
            missing.append(PREREQUISITE_BY_TYPE[declared.source_type])
    return sorted(set(missing))


def resolve_receipt(receipt: TypedSourceReceipt, *, data_root: Path) -> Path:
    if receipt.approval_status != "APPROVED" or receipt.path_template is None: raise ValueError(PREREQUISITE_BY_TYPE[receipt.source_type])
    path = (data_root / receipt.path_template[len(DATA_PREFIX):]).resolve()
    if data_root.resolve() not in path.parents or not path.is_file(): raise ValueError(PREREQUISITE_BY_TYPE[receipt.source_type])
    return path


def verify_receipt_hash(path: Path, receipt: TypedSourceReceipt) -> str:
    if receipt.expected_sha256 is None: raise ValueError("MISSING_STAGE2_SOURCE_SHA256")
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    digest = hasher.hexdigest()
    if digest != receipt.expected_sha256: raise ValueError("STAGE2_SOURCE_SHA256_MISMATCH")
    return digest


def validate_osrm_runtime(config: OSRMRuntimeConfig) -> None:
    if not isinstance(config.endpoint, str) or not config.endpoint.startswith(("http://", "https://")): raise ValueError("MISSING_OSRM_RUNTIME")
    if config.profile not in {"driving", "car"} or any(not isinstance(value, int) or value <= 0 for value in (config.timeout_seconds, config.batch_size, config.concurrency, config.retry_limit)) or not config.checkpoint_policy:
        raise ValueError("INVALID_OSRM_RUNTIME_CONFIG")


def validate_stage1_output_reference(reference: Stage1OutputReference) -> None:
    if not reference.manifest_path.is_file() or not reference.building_path.is_file(): raise ValueError("MISSING_STAGE1_OUTPUT")
    manifest = json.loads(reference.manifest_path.read_text(encoding="utf-8"))
    if manifest.get("city") != reference.expected_city: raise ValueError("STAGE1_OUTPUT_CITY_MISMATCH")
    if hashlib.sha256(reference.building_path.read_bytes()).hexdigest() != reference.expected_building_sha256: raise ValueError("STAGE1_BUILDING_SHA256_MISMATCH")


def declared_runtime_config(policy: Mapping, endpoint: str | None) -> OSRMRuntimeConfig:
    return OSRMRuntimeConfig(endpoint, policy["profile"], policy["timeout_seconds"], policy["batch_size"], policy["concurrency"], policy["retry_limit"], policy["checkpoint_policy"])
