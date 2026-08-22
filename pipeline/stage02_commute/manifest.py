"""Deterministic portable provenance for a completed Stage 2 composition."""
from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import json
from pathlib import Path
import re
from typing import Mapping

from .contracts import OSRMRuntimeConfig, Stage1OutputReference
from .handoffs import Stage2Composition
from .sources import Stage2SourceRuntime


STAGE2_MANIFEST_SCHEMA = "stage02-manifest/v1"
DEMAND_DATA_SCHEMA = "stage02-demand-data/canonical-points-pops/v1"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Stage2ManifestOutput:
    path: Path
    sha256: str
    semantic_sha256: str


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _logical_reference(path: Path, relative_to: Path) -> str:
    try:
        result = path.resolve().relative_to(relative_to.resolve()).as_posix()
    except ValueError:
        result = path.name
    if not result or Path(result).is_absolute() or "\\" in result:
        raise ValueError("INVALID_PORTABLE_ARTIFACT_REFERENCE")
    return result


def _source_provenance(runtime: Stage2SourceRuntime) -> list[dict[str, object]]:
    return [
        {
            "source_id": receipt.source_id,
            "source_type": receipt.source_type.value,
            "version": receipt.version,
            "provider": receipt.provider,
            "format": receipt.format,
            "logical_reference": receipt.path_template,
            "sha256": receipt.expected_sha256,
            "crs": receipt.crs,
        }
        for receipt in sorted(runtime.receipts, key=lambda row: row.source_type.value)
    ]


def _stage1_provenance(reference: Stage1OutputReference) -> dict[str, object]:
    try:
        payload = json.loads(reference.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("INVALID_STAGE1_COMPANION_MANIFEST") from error
    entry = payload.get("allocation_companion")
    if not isinstance(entry, Mapping):
        raise ValueError("STAGE1_ALLOCATION_COMPANION_REQUIRED")
    required = {"path", "schema_version", "sha256", "record_count", "strategy", "authoritative_inventory_signature", "stable_id_set_signature", "validation_status"}
    if not required <= set(entry) or entry.get("validation_status") != "PASS":
        raise ValueError("INVALID_STAGE1_ALLOCATION_COMPANION_MANIFEST")
    return {
        "manifest_reference": reference.manifest_path.name,
        "manifest_sha256": _file_sha256(reference.manifest_path),
        "city": reference.expected_city,
        "companion": {key: entry[key] for key in sorted(required)},
    }


def _demand_artifact(path: Path, manifest_path: Path) -> dict[str, object]:
    try:
        parsed = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    except (OSError, gzip.BadGzipFile, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("INVALID_STAGE2_DEMAND_ARTIFACT") from error
    return {
        "role": "stage2_demand_data",
        "logical_reference": _logical_reference(path, manifest_path.parent),
        "sha256": _file_sha256(path),
        "byte_size": path.stat().st_size,
        "schema": DEMAND_DATA_SCHEMA,
        "semantic_sha256": _sha256_bytes(_canonical_bytes(parsed)),
    }


def build_stage2_manifest_payload(*, source_runtime: Stage2SourceRuntime, stage1_output: Stage1OutputReference, profile: Mapping[str, object], runtime_config: OSRMRuntimeConfig, composition: Stage2Composition, demand_data_path: Path, manifest_path: Path) -> dict[str, object]:
    """Build portable semantic provenance from the exact completed run state."""
    production = profile["production"]
    policy = {
        "normalization_policy": production["normalization_policy"],
        "external_flow_policy": production["external_flow_policy"],
        "zero_marginal_overrides": production.get("zero_marginal_overrides", {}),
        "protected_pair_policy": production.get("protected_pair_policy", {}),
        "ipf_policy": production.get("ipf_policy", {}),
        "grid_inclusion_policy": production.get("grid_inclusion_policy", {}),
        "allocation_policy": production["allocation_policy"],
        "point_budget": production["point_budget"],
    }
    routing = {
        "mode": composition.routing_mode,
        "profile": runtime_config.profile,
        "timeout_seconds": runtime_config.timeout_seconds,
        "batch_size": runtime_config.batch_size,
        "concurrency": runtime_config.concurrency,
        "retry_limit": runtime_config.retry_limit,
        "checkpoint_policy": runtime_config.checkpoint_policy,
        "routing_config_signature": composition.routed.routing_config_signature,
    }
    composition_summary = {
        "normalized_sources_signature": composition.normalized_sources_signature,
        "balanced_zone_signature": composition.balanced_zone_signature,
        "node_signature": composition.node_signature,
        "routed_od_signature": composition.routed_od_signature,
        "zone_count": len(composition.normalized.zone_records),
        "normalized_grid_count": len(composition.normalized.grid_demand_records),
        "normalized_od_count": len(composition.normalized.od_records),
        "resident_total": sum(composition.balanced.resident_marginals.values()),
        "job_total": sum(composition.balanced.job_marginals.values()),
        "integer_od_total": sum(composition.balanced.integer_od.values()),
        "integer_od_pair_count": len(composition.balanced.integer_od),
        "final_node_count": composition.nodes.final_node_count,
        "node_od_count": len(composition.routed.node_od_records),
        "routed_pair_count": len(composition.routed.routing_results),
        "routed_flow_total": sum(row.flow for row in composition.routed.routing_results),
        "routing_success_count": composition.routed.routing_metrics["success_count"],
        "routing_failure_count": composition.routed.routing_metrics["failure_count"],
    }
    return {
        "schema": STAGE2_MANIFEST_SCHEMA,
        "stage": 2,
        "city_code": profile["city_code"],
        "sources": _source_provenance(source_runtime),
        "stage1": _stage1_provenance(stage1_output),
        "policy": policy,
        "routing": routing,
        "composition": composition_summary,
        "artifact": _demand_artifact(demand_data_path, manifest_path),
    }


def validate_stage2_manifest(payload: Mapping[str, object]) -> None:
    if not isinstance(payload, Mapping) or payload.get("schema") != STAGE2_MANIFEST_SCHEMA or payload.get("stage") != 2:
        raise ValueError("UNSUPPORTED_STAGE2_MANIFEST_SCHEMA")
    required = {"city_code", "sources", "stage1", "policy", "routing", "composition", "artifact"}
    if not required <= set(payload):
        raise ValueError("MALFORMED_STAGE2_MANIFEST")
    sources = payload["sources"]
    roles = {"SGIS_RESIDENT_GRID", "SGIS_EMPLOYMENT_GRID", "SGIS_GRID_BOUNDARY", "ADMIN_ZONE_BOUNDARY", "COMMUTE_OD", "COMMUTE_OD_CODEBOOK"}
    if not isinstance(sources, list) or {row.get("source_type") for row in sources if isinstance(row, Mapping)} != roles:
        raise ValueError("MALFORMED_STAGE2_MANIFEST_SOURCES")
    for row in sources:
        if not isinstance(row, Mapping) or not isinstance(row.get("logical_reference"), str) or not _SHA256.fullmatch(str(row.get("sha256"))):
            raise ValueError("MALFORMED_STAGE2_MANIFEST_SOURCES")
    stage1 = payload["stage1"]
    artifact = payload["artifact"]
    if not isinstance(stage1, Mapping) or not isinstance(stage1.get("companion"), Mapping) or not _SHA256.fullmatch(str(stage1.get("manifest_sha256"))) or not _SHA256.fullmatch(str(stage1["companion"].get("sha256"))):
        raise ValueError("MALFORMED_STAGE2_MANIFEST_STAGE1")
    if not isinstance(artifact, Mapping) or artifact.get("schema") != DEMAND_DATA_SCHEMA or not _SHA256.fullmatch(str(artifact.get("sha256"))) or not _SHA256.fullmatch(str(artifact.get("semantic_sha256"))):
        raise ValueError("MALFORMED_STAGE2_MANIFEST_ARTIFACT")
    encoded = _canonical_bytes(payload).decode("utf-8")
    if re.search(r"(?:^|[\"'])/(?:home|mnt|tmp)/|[A-Za-z]:\\\\", encoded):
        raise ValueError("MACHINE_LOCAL_PATH_IN_STAGE2_MANIFEST")


def write_stage2_manifest(*, source_runtime: Stage2SourceRuntime, stage1_output: Stage1OutputReference, profile: Mapping[str, object], runtime_config: OSRMRuntimeConfig, composition: Stage2Composition, demand_data_path: Path, output_path: Path) -> Stage2ManifestOutput:
    payload = build_stage2_manifest_payload(source_runtime=source_runtime, stage1_output=stage1_output, profile=profile, runtime_config=runtime_config, composition=composition, demand_data_path=demand_data_path, manifest_path=output_path)
    validate_stage2_manifest(payload)
    raw = _canonical_bytes(payload) + b"\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(raw)
    return Stage2ManifestOutput(output_path, _sha256_bytes(raw), _sha256_bytes(_canonical_bytes(payload)))


def load_stage2_manifest(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("INVALID_STAGE2_MANIFEST") from error
    validate_stage2_manifest(payload)
    return payload
