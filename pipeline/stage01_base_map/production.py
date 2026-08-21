"""Stage 1 source-to-output production orchestration.

External sources and tools are explicit inputs.  This module never chooses a
machine path, discovers a station target, or supplies a translation.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .buildings import OSM_ROLE, PUBLIC_ROLE, SourceReceipt, normalize_osm_buildings, normalize_public_buildings, source_receipt_from_profile
from .foundations import FoundationPolicy
from .height import HeightPolicy
from .manifest import build_manifest, file_sha256, validate_stage1_manifest, write_manifest
from .matching import GeometryOps, MatchingPolicy, merge_building_sources
from .orchestrate import Stage1SubsetResult, build_subset
from .pmtiles import foundation_command, pmtiles_convert_command, tippecanoe_command
from .osm_pbf import CommandRunner, load_osm_pbf_buildings, subprocess_runner as pbf_subprocess_runner
from .strategies import BuildingStrategy, parse_building_strategy
from .validate import validate_map_config


Executor = Callable[[tuple[str, ...], Path], None]
Validator = Callable[[Path], Mapping]


@dataclass(frozen=True)
class Stage1Run:
    base_pmtiles: Path
    foundation_pmtiles: Path
    manifest: Path
    validation_report: Path
    run_directory: Path


def resolve_runtime_source(receipt: SourceReceipt, path: Path, data_root: Path) -> Path:
    """Require an existing external input under the supplied data root."""
    resolved, root = path.resolve(), data_root.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
    return resolved


def run_stage1(*, profile: Mapping, city_config: Mapping, data_root: Path, run_directory: Path, osm_source: Path, public_source: Path | None, road_source: Path, water_source: Path, park_source: Path, label_source: Path, geometry_ops: GeometryOps, matching_policy: MatchingPolicy | None, height_policy: HeightPolicy, foundation_policy: FoundationPolicy, bilingual_mapping: Path | None, building_exclusion: Path | None, executor: Executor, validator: Validator, label_override: Path | None = None, transform=None, height_overrides: dict[str, float] | None = None, pbf_runner: CommandRunner = pbf_subprocess_runner) -> Stage1Run:
    config = validate_map_config(profile)
    if config["status"] != "PASS": raise ValueError("INVALID_STAGE1_PROFILE")
    strategy = parse_building_strategy(profile["production_build"]["building_strategy"])
    if bilingual_mapping is None: raise ValueError("MISSING_APPROVED_BILINGUAL_MAPPING")
    bilingual_mapping = _resolve_runtime_artifact(bilingual_mapping, data_root, "MISSING_APPROVED_BILINGUAL_MAPPING")
    building_exclusion = _resolve_declared_override(profile, "surface_station_buildings", building_exclusion, data_root, "MISSING_CREATOR_BUILDING_EXCLUSION")
    label_override = _resolve_declared_override(profile, "label_overrides", label_override, data_root, "MISSING_CREATOR_LABEL_OVERRIDE")
    run_directory.mkdir(parents=True, exist_ok=False)
    source_work = run_directory / "01_sources"; source_work.mkdir()
    osm_receipt = source_receipt_from_profile(profile, "osm"); resolve_runtime_source(osm_receipt, osm_source, data_root)
    public_receipt = None
    if strategy is BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT:
        if public_source is None: raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
        public_receipt = source_receipt_from_profile(profile, "public_buildings"); resolve_runtime_source(public_receipt, public_source, data_root)
        if matching_policy is None: raise ValueError("MISSING_APPROVED_MATCHING_POLICY")
    bbox = tuple(city_config["spatial"]["bbox"])
    osm_features, osm_lineage = _load_runtime_features(osm_source, osm_receipt, source_work / "osm", pbf_runner)
    osm = normalize_osm_buildings(osm_features, source=osm_receipt, bbox=bbox, transform=transform)
    public_features, public_lineage = _load_runtime_features(public_source, public_receipt, source_work / "public", pbf_runner) if public_receipt else (None, None)
    public = normalize_public_buildings(public_features, source=public_receipt, bbox=bbox, transform=transform) if public_receipt else None
    merged = merge_building_sources(strategy=strategy, public_records=None if public is None else public.records, osm_records=osm.records, geometry_ops=geometry_ops, policy=matching_policy)
    subset = build_subset(merged_buildings=merged.records, height_policy=height_policy, foundation_policy=foundation_policy, road_features=_json_features(road_source), water_features=_json_features(water_source), park_features=_json_features(park_source), label_features=_json_features(label_source), bilingual_mapping=bilingual_mapping, label_override=label_override, building_exclusion=building_exclusion, height_overrides=height_overrides)
    layers = run_directory / "layers"; layers.mkdir()
    paths = {"buildings": _write_features(layers / "buildings.geojson", subset.buildings), "roads": _write_features(layers / "roads.geojson", subset.roads), "water": _write_features(layers / "water.geojson", subset.water), "landuse": _write_features(layers / "landuse.geojson", subset.parks), "foundations": _write_features(layers / "foundations.geojson", subset.foundations)}
    paths.update({name: _write_features(layers / f"{name}.geojson", features) for name, features in subset.labels.items()})
    mbtiles = run_directory / "base.mbtiles"; foundation_mbtiles = run_directory / "foundations.mbtiles"; base = run_directory / f"{profile['city_code']}.pmtiles"; foundation = run_directory / f"{profile['city_code']}_foundations.pmtiles"
    executor(tippecanoe_command(output=mbtiles, layers={key: value for key, value in paths.items() if key != "foundations"}, name=f"{profile['city_code']} Basemap"), run_directory)
    executor(pmtiles_convert_command(mbtiles, base), run_directory)
    executor(foundation_command(output=foundation_mbtiles, source=paths["foundations"], name=f"{profile['city_code']} Foundations", minimum_zoom=profile["foundations"]["minzoom"]), run_directory)
    executor(pmtiles_convert_command(foundation_mbtiles, foundation), run_directory)
    validation = dict(validator(base)); validation_path = run_directory / "validation_report.json"; validation_path.write_text(json.dumps(validation, sort_keys=True), encoding="utf-8")
    if validation.get("status") != "PASS": raise ValueError("STAGE1_OUTPUT_VALIDATION_FAILED")
    manifest_path = run_directory / "stage1_manifest.json"
    mapping_provenance = subset.provenance["bilingual_mapping"]
    manifest = build_manifest(city=profile["city_code"], profile={"schema_version": profile["schema_version"], "city_code": profile["city_code"]}, bbox=bbox, strategy=strategy.value, source_receipts={"osm": osm_receipt.receipt_id, **({"public": public_receipt.receipt_id} if public_receipt else {})}, source_hashes={"osm": file_sha256(osm_source), **({"public": file_sha256(public_source)} if public_source else {})}, source_lineage={"osm": osm_lineage, **({"public": public_lineage} if public_lineage else {})}, height_policy={"policy_id": height_policy.policy_id, "policy_basis": height_policy.policy_basis, "fallback_height_m": height_policy.fixed_fallback_height_m, "legacy_derived": height_policy.policy_basis == "LEGACY_BACKED"}, bilingual={"enabled": True, "mapping_reference": str(bilingual_mapping), "mapping_sha256": mapping_provenance["sha256"]}, overrides={key: value for key, value in subset.provenance.items() if value is not None and key != "bilingual_mapping"}, toolchain={"tippecanoe": "external", "pmtiles": "external", "osmium": osm_lineage.get("tool_version", "not-applicable")}, metrics={**merged.metrics, "buildings": len(subset.buildings), "roads": len(subset.roads), "water": len(subset.water), "parks": len(subset.parks), "labels": sum(len(items) for items in subset.labels.values())}, outputs={"base_pmtiles": base, "foundation_pmtiles": foundation, "validation": validation_path}, validation=validation)
    manifest_validation = validate_stage1_manifest(manifest)
    if manifest_validation["status"] != "PASS": raise ValueError("STAGE1_MANIFEST_VALIDATION_FAILED")
    write_manifest(manifest, manifest_path)
    return Stage1Run(base, foundation, manifest_path, validation_path, run_directory)


def subprocess_executor(command: tuple[str, ...], workdir: Path) -> None:
    subprocess.run(list(command), cwd=workdir, check=True, capture_output=True, text=True)


def _json_features(path: Path | None) -> Iterable[dict]:
    if path is None: return ()
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("features", []) if isinstance(data, dict) else data


def _load_runtime_features(path: Path | None, receipt: SourceReceipt | None, workdir: Path, pbf_runner: CommandRunner) -> tuple[Iterable[dict], dict[str, str]]:
    if path is None or receipt is None:
        raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
    if receipt.role == OSM_ROLE:
        result = load_osm_pbf_buildings(path, workdir=workdir, runner=pbf_runner)
        return result.features, result.lineage
    if receipt.role == PUBLIC_ROLE:
        return _json_features(path), {"source_type": "PUBLIC_BUILDINGS", "adapter": "declared_public_feature_adapter"}
    raise ValueError(f"UNSUPPORTED_STAGE1_SOURCE_TYPE: {receipt.role}")


def _resolve_runtime_artifact(path: Path, data_root: Path, error: str) -> Path:
    resolved, root = path.resolve(), data_root.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError(error)
    return resolved


def _resolve_declared_override(profile: Mapping, name: str, path: Path | None, data_root: Path, error: str) -> Path | None:
    declaration = profile["production_build"]["manual_overrides"].get(name, {})
    status = declaration.get("status")
    if status == "REQUIRED_REVIEWED_INPUT" and path is None:
        raise ValueError(error)
    if path is None:
        return None
    return _resolve_runtime_artifact(path, data_root, error)


def _write_features(path: Path, features: Iterable[dict]) -> Path:
    path.write_text(json.dumps({"type": "FeatureCollection", "features": list(features)}, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return path
