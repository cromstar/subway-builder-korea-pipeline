"""Stage 1 source-to-output production orchestration.

External sources and tools are explicit inputs.  This module never chooses a
machine path, discovers a station target, or supplies a translation.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from itertools import chain
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .buildings import OSM_ROLE, PUBLIC_ROLE, SourceReceipt, iter_normalized_osm_buildings, iter_normalized_public_buildings, load_public_shapefile_zip, normalize_osm_buildings, normalize_public_buildings, source_receipt_from_profile
from .allocation_inventory import AllocationInventory, AllocationMetricOps, AllocationPreparationContext
from .allocation_companion import AllocationCompanionArtifact, write_allocation_companion
from .foundations import FoundationPolicy, foundation_policy_from_config
from .height import HeightPolicy, height_policy_from_config
from .manifest import build_manifest, file_sha256, validate_stage1_manifest, write_manifest
from .matching import GeometryOps, MatchingPolicy, PublicPrimaryComposer, matching_policy_from_config, merge_building_sources
from .orchestrate import Stage1SubsetResult, build_subset
from .pmtiles import foundation_command, pmtiles_convert_command, tippecanoe_command
from .osm_pbf import CommandRunner, load_osm_pbf_buildings, subprocess_runner as pbf_subprocess_runner
from .strategies import BuildingStrategy, parse_building_strategy
from .validate import validate_map_config
from .raw_runtime import Stage1RuntimeInputs, build_osm_runtime_inputs


Executor = Callable[[tuple[str, ...], Path], None]
Validator = Callable[[Path], Mapping]
ProgressReporter = Callable[[str, int | None], None]


@dataclass(frozen=True)
class Stage1Run:
    base_pmtiles: Path
    foundation_pmtiles: Path
    manifest: Path
    validation_report: Path
    run_directory: Path
    allocation_inventory: AllocationInventory | None = None
    allocation_companion: AllocationCompanionArtifact | None = None

@dataclass(frozen=True)
class Stage1RawSourceReceipts:
    osm_path: Path
    osm_sha256: str
    public_path: Path | None = None
    public_sha256: str | None = None
    public_paths: tuple[Path, ...] = ()
    public_sha256s: tuple[str, ...] = ()

    def validate(self) -> None:
        if not self.osm_path.is_file() or file_sha256(self.osm_path) != self.osm_sha256: raise ValueError("STAGE1_OSM_RECEIPT_INVALID")
        if self.public_path is not None and self.public_paths:
            raise ValueError("STAGE1_PUBLIC_RECEIPT_AMBIGUOUS")
        if self.public_paths and len(self.public_paths) != len(self.public_sha256s): raise ValueError("STAGE1_PUBLIC_RECEIPT_INVALID")
        declared = ((self.public_path, self.public_sha256),) if self.public_path is not None else ()
        declared += tuple(zip(self.public_paths, self.public_sha256s, strict=True))
        for path, digest in declared:
            if not path.is_file() or not isinstance(digest, str) or file_sha256(path) != digest:
                raise ValueError("STAGE1_PUBLIC_RECEIPT_INVALID")

    def public_inputs(self) -> tuple[Path, ...]:
        if self.public_path is not None:
            return (self.public_path,)
        return self.public_paths

def run_stage1_from_sources(*, profile: Mapping, city_config: Mapping, receipts: Stage1RawSourceReceipts,
                            data_root: Path, run_directory: Path, geometry_ops: GeometryOps,
                            matching_policy: MatchingPolicy | None, height_policy: HeightPolicy | None,
                            foundation_policy: FoundationPolicy | None, executor: Executor, validator: Validator,
                            transform=None, pbf_runner: CommandRunner = pbf_subprocess_runner,
                            allocation_context: AllocationPreparationContext | None = None,
                            allocation_geometry_ops: AllocationMetricOps | None = None,
                            progress: ProgressReporter | None = None,
                            bathymetry_manifest: Mapping | None = None,
                            bathymetry_artifact_root: Path | None = None) -> Stage1Run:
    """Generic city-config + raw-receipt Stage 1 entry point."""
    receipts.validate()
    _progress(progress, "STAGE1_START")
    runtime = build_osm_runtime_inputs(osm_pbf=receipts.osm_path, bbox=tuple(city_config["spatial"]["bbox"]), workdir=run_directory.parent / (run_directory.name + "-raw"), runner=pbf_runner)
    _progress(progress, "RAW_RUNTIME_COMPLETE")
    return run_stage1(profile=profile, city_config=city_config, data_root=data_root, run_directory=run_directory,
        osm_source=receipts.osm_path, public_source=receipts.public_inputs(), road_source=runtime.roads,
        water_source=runtime.water, park_source=runtime.parks, label_source=runtime.labels,
        geometry_ops=geometry_ops, matching_policy=matching_policy, height_policy=height_policy,
        foundation_policy=foundation_policy, bilingual_mapping=runtime.bilingual_mapping, building_exclusion=None,
        executor=executor, validator=validator, transform=transform, pbf_runner=pbf_runner,
        allocation_context=AllocationPreparationContext() if allocation_context is None else allocation_context,
        allocation_geometry_ops=geometry_ops if allocation_geometry_ops is None else allocation_geometry_ops, progress=progress,
        bathymetry_manifest=bathymetry_manifest, bathymetry_artifact_root=bathymetry_artifact_root)


def resolve_runtime_source(receipt: SourceReceipt, path: Path, data_root: Path) -> Path:
    """Require an existing external input under the supplied data root."""
    resolved, root = path.resolve(), data_root.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
    return resolved


def run_stage1(*, profile: Mapping, city_config: Mapping, data_root: Path, run_directory: Path, osm_source: Path, public_source: Path | tuple[Path, ...] | None, road_source: Path, water_source: Path, park_source: Path, label_source: Path, geometry_ops: GeometryOps, matching_policy: MatchingPolicy | None, height_policy: HeightPolicy | None, foundation_policy: FoundationPolicy | None, bilingual_mapping: Path | None, building_exclusion: Path | None, executor: Executor, validator: Validator, label_override: Path | None = None, transform=None, height_overrides: dict[str, float] | None = None, pbf_runner: CommandRunner = pbf_subprocess_runner, allocation_context: AllocationPreparationContext | None = None, allocation_geometry_ops: AllocationMetricOps | None = None, progress: ProgressReporter | None = None, bathymetry_manifest: Mapping | None = None, bathymetry_artifact_root: Path | None = None) -> Stage1Run:
    config = validate_map_config(profile)
    if config["status"] != "PASS": raise ValueError("INVALID_STAGE1_PROFILE")
    strategy = parse_building_strategy(profile["production_build"]["building_strategy"])
    if matching_policy is None and profile["production_build"].get("matching_policy") is not None:
        matching_policy = matching_policy_from_config(profile["production_build"]["matching_policy"], expected_strategy=strategy)
    if height_policy is None and profile["production_build"].get("height_policy") is not None:
        height_policy = height_policy_from_config(profile["production_build"]["height_policy"])
    if height_policy is None:
        raise ValueError("MISSING_APPROVED_HEIGHT_POLICY")
    if foundation_policy is None and profile["production_build"].get("foundation_policy") is not None:
        foundation_policy = foundation_policy_from_config(profile["production_build"]["foundation_policy"])
    if foundation_policy is None:
        raise ValueError("MISSING_APPROVED_FOUNDATION_POLICY")
    bathymetry_enabled = isinstance(profile["production_build"].get("bathymetry"), Mapping)
    if bathymetry_enabled and (bathymetry_manifest is None or bathymetry_artifact_root is None):
        raise ValueError("MISSING_ENABLED_BATHYMETRY_COMPANION_LINKAGE")
    if not bathymetry_enabled and bathymetry_manifest is not None:
        raise ValueError("UNDECLARED_BATHYMETRY_COMPANION_LINKAGE")
    if bilingual_mapping is not None:
        bilingual_mapping = _resolve_runtime_artifact(bilingual_mapping, data_root, "MISSING_APPROVED_BILINGUAL_MAPPING")
    building_exclusion = _resolve_declared_override(profile, "surface_station_buildings", building_exclusion, data_root, "MISSING_CREATOR_BUILDING_EXCLUSION")
    label_override = _resolve_declared_override(profile, "label_overrides", label_override, data_root, "MISSING_CREATOR_LABEL_OVERRIDE")
    run_directory.mkdir(parents=True, exist_ok=False)
    source_work = run_directory / "01_sources"; source_work.mkdir()
    osm_receipt = source_receipt_from_profile(profile, "osm"); resolve_runtime_source(osm_receipt, osm_source, data_root)
    public_receipt = None
    public_sources = _public_sources(public_source)
    if strategy is BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT:
        if not public_sources: raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
        public_receipt = source_receipt_from_profile(profile, "public_buildings")
        for source in public_sources: resolve_runtime_source(public_receipt, source, data_root)
        if matching_policy is None: raise ValueError("MISSING_APPROVED_MATCHING_POLICY")
    bbox = tuple(city_config["spatial"]["bbox"])
    _progress(progress, "PUBLIC_SOURCE_LOAD_START")
    public_features, public_lineage = _load_runtime_features(public_sources, public_receipt, source_work / "public", pbf_runner, bbox=bbox) if public_receipt else (None, None)
    _progress(progress, "PUBLIC_SOURCE_LOAD_COMPLETE")
    if strategy is BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT:
        # Prepare/release the public primary collection before opening the OSM
        # stream.  This preserves public-primary semantics while avoiding the
        # former full normalized OSM + MOLIT coexistence.
        if public_features is None or public_receipt is None or matching_policy is None:
            raise ValueError("PUBLIC_PRIMARY_OSM_SUPPLEMENT requires both sources and matching policy")
        _progress(progress, "PUBLIC_NORMALIZATION_START")
        composer = PublicPrimaryComposer.from_public_records(
            iter_normalized_public_buildings(public_features, source=public_receipt, bbox=bbox, transform=transform),
            geometry_ops=geometry_ops, policy=matching_policy, progress=progress,
        )
        _progress(progress, "PUBLIC_NORMALIZATION_COMPLETE", composer.public_input_count)
        _progress(progress, "PUBLIC_INDEX_BUILD_START", composer.public_input_count)
        # STRtree construction is deferred until the first candidate query.
        _progress(progress, "PUBLIC_INDEX_BUILD_COMPLETE", len(composer.public))
        osm_features, osm_lineage = _load_runtime_features(osm_source, osm_receipt, source_work / "osm", pbf_runner, bbox=bbox, streaming=True)
        _progress(progress, "OSM_PROCESSING_START")
        for osm_record in iter_normalized_osm_buildings(osm_features, source=osm_receipt, bbox=bbox, transform=transform):
            composer.add_osm(osm_record)
        _progress(progress, "OSM_PROCESSING_COMPLETE", composer.osm_input_count)
        _progress(progress, "FINAL_BUILDING_RESULT_START")
        merged = composer.finish()
        _progress(progress, "FINAL_BUILDING_RESULT_COMPLETE", len(merged.records))
        # ``MergeResult`` is the complete downstream contract.  The composer
        # otherwise retains the public records, geometry tuple, match lists and
        # audits alongside the final collection through allocation.
        del composer
    else:
        osm_features, osm_lineage = _load_runtime_features(osm_source, osm_receipt, source_work / "osm", pbf_runner, bbox=bbox)
        osm = normalize_osm_buildings(osm_features, source=osm_receipt, bbox=bbox, transform=transform)
        merged = merge_building_sources(strategy=strategy, public_records=None, osm_records=osm.records, geometry_ops=geometry_ops, policy=matching_policy)
    _progress(progress, "ALLOCATION_START")
    subset = build_subset(merged_buildings=merged.records, height_policy=height_policy, foundation_policy=foundation_policy, road_features=_json_features(road_source), water_features=_json_features(water_source), park_features=_json_features(park_source), label_features=_json_features(label_source), bilingual_mapping=bilingual_mapping, label_override=label_override, building_exclusion=building_exclusion, height_overrides=height_overrides, allocation_strategy=strategy if allocation_context is not None else None, allocation_geometry_ops=allocation_geometry_ops, allocation_context=allocation_context)
    _progress(progress, "ALLOCATION_COMPLETE")
    layers = run_directory / "layers"; layers.mkdir()
    paths = {"buildings": _write_features(layers / "buildings.geojson", subset.buildings), "roads": _write_features(layers / "roads.geojson", subset.roads), "water": _write_features(layers / "water.geojson", subset.water), "landuse": _write_features(layers / "landuse.geojson", subset.parks), "foundations": _write_features(layers / "foundations.geojson", subset.foundations)}
    paths.update({name: _write_features(layers / f"{name}.geojson", features) for name, features in subset.labels.items()})
    _progress(progress, "ALLOCATION_COMPANION_WRITE_START")
    companion = write_allocation_companion(subset.allocation_inventory, layers / "allocation_buildings.ndjson") if subset.allocation_inventory is not None else None
    _progress(progress, "ALLOCATION_COMPANION_WRITE_COMPLETE")
    mbtiles = run_directory / "base.mbtiles"; foundation_mbtiles = run_directory / "foundations.mbtiles"; base = run_directory / f"{profile['city_code']}.pmtiles"; foundation = run_directory / f"{profile['city_code']}_foundations.pmtiles"
    executor(tippecanoe_command(output=mbtiles, layers={key: value for key, value in paths.items() if key != "foundations"}, name=f"{profile['city_code']} Basemap"), run_directory)
    executor(pmtiles_convert_command(mbtiles, base), run_directory)
    executor(foundation_command(output=foundation_mbtiles, source=paths["foundations"], name=f"{profile['city_code']} Foundations", minimum_zoom=profile["foundations"]["minzoom"]), run_directory)
    executor(pmtiles_convert_command(foundation_mbtiles, foundation), run_directory)
    validation = dict(validator(base)); validation_path = run_directory / "validation_report.json"; validation_path.write_text(json.dumps(validation, sort_keys=True), encoding="utf-8")
    if validation.get("status") != "PASS": raise ValueError("STAGE1_OUTPUT_VALIDATION_FAILED")
    manifest_path = run_directory / "stage1_manifest.json"
    mapping_provenance = subset.provenance["bilingual_mapping"]
    bilingual={"enabled": mapping_provenance is not None, "mapping_reference": None if bilingual_mapping is None else str(bilingual_mapping), "mapping_sha256": None if mapping_provenance is None else mapping_provenance["sha256"]}
    public_receipts = {} if public_receipt is None else {f"public_{index}": item.receipt_id for index, item in enumerate(_public_receipts(public_receipt, public_sources))}
    public_hashes = {f"public_{index}": file_sha256(item) for index, item in enumerate(public_sources)}
    public_lineages = {} if public_lineage is None else {f"public_{index}": item for index, item in enumerate(public_lineage)}
    manifest = build_manifest(city=profile["city_code"], profile={"schema_version": profile["schema_version"], "city_code": profile["city_code"]}, bbox=bbox, strategy=strategy.value, source_receipts={"osm": osm_receipt.receipt_id, **public_receipts}, source_hashes={"osm": file_sha256(osm_source), **public_hashes}, source_lineage={"osm": osm_lineage, **public_lineages}, height_policy={"policy_id": height_policy.policy_id, "policy_basis": height_policy.policy_basis, "fallback_height_m": height_policy.fixed_fallback_height_m, "legacy_derived": height_policy.policy_basis == "LEGACY_BACKED"}, bilingual=bilingual, overrides={key: value for key, value in subset.provenance.items() if value is not None and key != "bilingual_mapping"}, toolchain={"tippecanoe": "external", "pmtiles": "external", "osmium": osm_lineage.get("tool_version", "not-applicable")}, metrics={**merged.metrics, "buildings": len(subset.buildings), "roads": len(subset.roads), "water": len(subset.water), "parks": len(subset.parks), "labels": sum(len(items) for items in subset.labels.values()), "allocation_companion_records": 0 if companion is None else companion.record_count}, outputs={"base_pmtiles": base, "foundation_pmtiles": foundation, "validation": validation_path}, validation=validation, allocation_companion=None if companion is None else companion.manifest_entry(relative_to=run_directory), bathymetry=bathymetry_manifest, bathymetry_enabled=bathymetry_enabled)
    manifest_validation = validate_stage1_manifest(manifest, map_config=profile, artifact_root=bathymetry_artifact_root)
    if manifest_validation["status"] != "PASS": raise ValueError("STAGE1_MANIFEST_VALIDATION_FAILED")
    write_manifest(manifest, manifest_path)
    _progress(progress, "STAGE1_COMPLETE")
    return Stage1Run(base, foundation, manifest_path, validation_path, run_directory, subset.allocation_inventory, companion)


def _progress(reporter: ProgressReporter | None, checkpoint: str, processed_count: int | None = None) -> None:
    if os.environ.get("STAGE1_RSS_LOG") == "1":
        try:
            with open("/proc/self/statm", encoding="ascii") as stream:
                resident_pages = int(stream.read().split()[1])
            print(f"RSS_{checkpoint}_MB={resident_pages * os.sysconf('SC_PAGE_SIZE') / (1024 * 1024):.1f}", flush=True)
        except (OSError, IndexError, ValueError):
            pass
    if reporter is not None:
        reporter(checkpoint, processed_count)


def subprocess_executor(command: tuple[str, ...], workdir: Path) -> None:
    subprocess.run(list(command), cwd=workdir, check=True, capture_output=True, text=True)


def _json_features(path: Path | None) -> Iterable[dict]:
    if path is None: return ()
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("features", []) if isinstance(data, dict) else data


def _public_sources(value: Path | tuple[Path, ...] | None) -> tuple[Path, ...]:
    if value is None:
        return ()
    return (value,) if isinstance(value, Path) else tuple(value)


def _public_receipts(receipt: SourceReceipt, sources: tuple[Path, ...]) -> tuple[SourceReceipt, ...]:
    options = receipt.parser_options or {}
    declared = options.get("archives")
    if declared is None:
        if len(sources) != 1:
            raise ValueError("PUBLIC_MULTIPART_ARCHIVE_DECLARATION_REQUIRED")
        return (receipt,)
    if not isinstance(declared, list) or len(declared) != len(sources):
        raise ValueError("PUBLIC_MULTIPART_ARCHIVE_DECLARATION_REQUIRED")
    output = []
    for index, item in enumerate(declared):
        if not isinstance(item, Mapping) or not isinstance(item.get("receipt_id"), str) or not isinstance(item.get("member"), str):
            raise ValueError("PUBLIC_MULTIPART_ARCHIVE_DECLARATION_REQUIRED")
        output.append(SourceReceipt(PUBLIC_ROLE, item["receipt_id"], receipt.source_crs, receipt.path_template, {"member": item["member"]}))
    return tuple(output)


def _load_runtime_features(path: Path | tuple[Path, ...] | None, receipt: SourceReceipt | None, workdir: Path, pbf_runner: CommandRunner, *, bbox=None, streaming: bool = False) -> tuple[Iterable[dict], dict[str, str] | tuple[dict[str, str], ...]]:
    if path is None or receipt is None:
        raise ValueError("SOURCE_RECEIPT_RUNTIME_RESOLUTION_FAILED")
    if receipt.role == OSM_ROLE:
        result = load_osm_pbf_buildings(path, workdir=workdir, runner=pbf_runner, bbox=bbox, streaming=streaming)
        return result.features, result.lineage
    if receipt.role == PUBLIC_ROLE:
        sources = _public_sources(path)
        records = _public_receipts(receipt, sources)
        lineages = []
        streams = []
        for index, (source, public_receipt) in enumerate(zip(sources, records, strict=True)):
            if source.suffix.lower() == ".zip":
                if bbox is None: raise ValueError("PUBLIC_SHAPEFILE_BBOX_REQUIRED")
                streams.append(load_public_shapefile_zip(source, receipt=public_receipt, bbox=bbox))
                lineages.append({"source_type": "PUBLIC_BUILDINGS", "adapter": "declared_public_shapefile_zip_adapter", "member": str((public_receipt.parser_options or {}).get("member")), "receipt_id": public_receipt.receipt_id})
            else:
                streams.append(_json_features(source)); lineages.append({"source_type": "PUBLIC_BUILDINGS", "adapter": "declared_public_feature_adapter", "receipt_id": public_receipt.receipt_id})
        return chain.from_iterable(streams), tuple(lineages)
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
