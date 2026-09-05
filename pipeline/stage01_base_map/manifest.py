"""Deterministic Stage 1 build manifest, separate from FINAL packaging."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping


BATHYMETRY_MANIFEST_SCHEMA = "stage01-bathymetry-manifest/v1"
OCEAN_DEPTH_INDEX_SCHEMA = "ocean-depth-index/v1"
GEOJSON_FEATURE_COLLECTION_SCHEMA = "geojson-feature-collection/v1"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(*, city: str, profile: Mapping[str, Any], bbox: tuple[float, float, float, float], strategy: str, source_receipts: Mapping[str, str], source_hashes: Mapping[str, str], source_lineage: Mapping[str, Any], height_policy: Mapping[str, Any], bilingual: Mapping[str, Any], overrides: Mapping[str, Any], toolchain: Mapping[str, str], metrics: Mapping[str, Any], outputs: Mapping[str, Path], validation: Mapping[str, Any], allocation_companion: Mapping[str, Any] | None = None, bathymetry: Mapping[str, Any] | None = None, bathymetry_enabled: bool | None = None) -> dict[str, Any]:
    if bathymetry_enabled is None:
        bathymetry_enabled = bathymetry is not None
    if not isinstance(bathymetry_enabled, bool):
        raise ValueError("bathymetry_enabled must be boolean")
    if bathymetry_enabled != (bathymetry is not None):
        raise ValueError("enabled bathymetry requires a paired manifest entry")
    manifest = {
        "schema_version": "stage01-production-manifest/v1",
        "city": city,
        "profile": dict(sorted(profile.items())),
        "bbox": list(bbox),
        "building_strategy": strategy,
        "source_receipts": dict(sorted(source_receipts.items())),
        "source_hashes": dict(sorted(source_hashes.items())),
        "source_lineage": dict(sorted(source_lineage.items())),
        "height_policy": dict(sorted(height_policy.items())),
        "bilingual": dict(sorted(bilingual.items())),
        "overrides": dict(sorted(overrides.items())),
        "toolchain": dict(sorted(toolchain.items())),
        "metrics": dict(sorted(metrics.items())),
        "outputs": {key: {"path": str(path), "sha256": file_sha256(path) if path.is_file() else None} for key, path in sorted(outputs.items())},
        "validation": dict(validation),
        "bathymetry_enabled": bathymetry_enabled,
    }
    if allocation_companion is not None:
        manifest["allocation_companion"] = dict(allocation_companion)
    if bathymetry is not None:
        manifest["bathymetry"] = dict(bathymetry)
    return manifest


def validate_stage1_manifest(
    manifest: Mapping[str, Any], *, map_config: Mapping[str, Any] | None = None,
    artifact_root: Path | None = None,
) -> dict[str, Any]:
    """Validate required Stage 1 provenance after output validation succeeds."""
    errors: list[str] = []
    required = {"city", "profile", "bbox", "building_strategy", "source_receipts", "source_hashes", "source_lineage", "height_policy", "bilingual", "overrides", "toolchain", "metrics", "outputs", "validation"}
    missing = sorted(required - set(manifest))
    if missing: errors.append("missing manifest fields: " + ", ".join(missing))
    if not isinstance(manifest.get("bbox"), list) or len(manifest["bbox"]) != 4: errors.append("bbox required")
    if not all(isinstance(value, str) and len(value) == 64 for value in manifest.get("source_hashes", {}).values()): errors.append("source hashes required")
    if not isinstance(manifest.get("source_lineage", {}).get("osm"), Mapping) or manifest["source_lineage"]["osm"].get("source_type") != "OSM_PBF": errors.append("OSM PBF source lineage required")
    policy = manifest.get("height_policy", {})
    if not all(key in policy for key in ("policy_id", "policy_basis", "fallback_height_m")): errors.append("height policy provenance required")
    bilingual = manifest.get("bilingual", {})
    if bilingual.get("enabled") is True and not isinstance(bilingual.get("mapping_sha256"), str): errors.append("approved bilingual mapping hash required")
    if bilingual.get("enabled") is False and (bilingual.get("mapping_sha256") is not None or bilingual.get("mapping_reference") is not None): errors.append("absent bilingual mapping provenance invalid")
    if manifest.get("validation", {}).get("status") != "PASS": errors.append("passing validation result required")
    label_override = manifest.get("overrides", {}).get("label_override")
    if label_override is not None and (not isinstance(label_override.get("sha256"), str) or not isinstance(label_override.get("applied_count"), int) or not isinstance(label_override.get("unresolved_target_count"), int)):
        errors.append("label override provenance required")
    for name, item in manifest.get("outputs", {}).items():
        if not isinstance(item, Mapping) or not isinstance(item.get("sha256"), str): errors.append(f"output hash required: {name}")
    companion = manifest.get("allocation_companion")
    if companion is not None:
        required_companion = {"artifact_type", "path", "schema_version", "sha256", "record_count", "strategy", "authoritative_inventory_signature", "stable_id_set_signature", "validation_status"}
        if not isinstance(companion, Mapping) or not required_companion <= set(companion): errors.append("allocation companion manifest contract required")
        elif companion.get("artifact_type") != "stage1_allocation_companion" or not isinstance(companion.get("path"), str) or companion["path"].startswith("/") or not isinstance(companion.get("sha256"), str) or len(companion["sha256"]) != 64 or not isinstance(companion.get("record_count"), int) or companion["record_count"] < 0 or companion.get("validation_status") != "PASS": errors.append("invalid allocation companion manifest entry")
    bathymetry = manifest.get("bathymetry")
    declared_enabled = manifest.get("bathymetry_enabled", bathymetry is not None)
    if not isinstance(declared_enabled, bool):
        errors.append("bathymetry_enabled must be boolean")
        declared_enabled = False
    configured_enabled = None
    if map_config is not None:
        configured_bathymetry = map_config.get("production_build", {}).get("bathymetry")
        configured_enabled = isinstance(configured_bathymetry, Mapping)
        if declared_enabled != configured_enabled:
            errors.append("bathymetry enablement differs from typed city config")
    bathymetry_required = configured_enabled if configured_enabled is not None else declared_enabled
    if bathymetry_required and bathymetry is None:
        errors.append("enabled bathymetry requires companion manifest linkage")
    if not bathymetry_required and bathymetry is not None:
        errors.append("disabled bathymetry must not declare companion assets")
    if bathymetry is not None:
        required_bathymetry = {"schema_version", "source", "marine_mask", "policy", "policy_sha256", "outputs", "counters", "semantic_validation"}
        if not isinstance(bathymetry, Mapping) or not required_bathymetry <= set(bathymetry): errors.append("bathymetry manifest contract required")
        elif bathymetry.get("schema_version") != BATHYMETRY_MANIFEST_SCHEMA or bathymetry.get("semantic_validation") != "PASS": errors.append("invalid bathymetry manifest status")
        else:
            source = bathymetry.get("source", {}); marine_mask = bathymetry.get("marine_mask", {}); output_items = bathymetry.get("outputs", {})
            if source.get("depth_unit") != "m" or not isinstance(source.get("sha256"), str) or len(source["sha256"]) != 64: errors.append("invalid bathymetry source receipt")
            if configured_enabled:
                typed_source = configured_bathymetry
                for key in ("receipt_id", "provider", "depth_unit", "vertical_reference"):
                    if key in typed_source and source.get(key) != typed_source.get(key):
                        errors.append(f"bathymetry source/config mismatch: {key}")
                typed_marine = typed_source.get("marine_mask", {})
                recorded_marine = marine_mask.get("source_receipt", {})
                for key in ("receipt_id", "provider", "mode", "source_crs", "member", "sha256"):
                    if key in typed_marine and recorded_marine.get(key) != typed_marine.get(key):
                        errors.append(f"marine source/config mismatch: {key}")
                policy = bathymetry.get("policy", {})
                for manifest_key, config_key in (("interpolation", "interpolation"), ("support_edge_m", "support_edge_m"), ("bands_m", "bands_m")):
                    if config_key in typed_source and policy.get(manifest_key) != typed_source.get(config_key):
                        errors.append(f"bathymetry policy/config mismatch: {manifest_key}")
            marine_output = marine_mask.get("output", {})
            if marine_mask.get("semantic_validation") != "PASS" or not isinstance(marine_output, Mapping):
                errors.append("paired marine mask receipt/output required")
            else:
                _validate_bathymetry_asset(marine_output, "marine_mask", errors, artifact_root,
                                           schema=GEOJSON_FEATURE_COLLECTION_SCHEMA, count_field="feature_count")
            if not {"ocean_depth_index", "ocean_foundations"} <= set(output_items): errors.append("paired bathymetry outputs required")
            if isinstance(output_items, Mapping):
                if "ocean_depth_index" in output_items:
                    _validate_bathymetry_asset(output_items["ocean_depth_index"], "ocean_depth_index", errors, artifact_root,
                                               schema=OCEAN_DEPTH_INDEX_SCHEMA, count_field="depth_count")
                if "ocean_foundations" in output_items:
                    _validate_bathymetry_asset(output_items["ocean_foundations"], "ocean_foundations", errors, artifact_root,
                                               schema=GEOJSON_FEATURE_COLLECTION_SCHEMA, count_field="feature_count")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage01-production-manifest/v1"}


def patch_manifest_with_bathymetry(
    manifest: Mapping[str, Any], bathymetry: Mapping[str, Any], *, artifact_root: Path,
    map_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a deterministic, fully linked manifest without mutating source evidence."""
    patched = deepcopy(dict(manifest))
    entry = deepcopy(dict(bathymetry))
    if map_config is not None:
        typed = map_config.get("production_build", {}).get("bathymetry")
        if not isinstance(typed, Mapping):
            raise ValueError("TYPED_BATHYMETRY_CONFIG_REQUIRED")
        entry.setdefault("source", {}).update({
            "receipt_id": typed.get("receipt_id"),
            "path_template": typed.get("path_template"),
        })
        marine_typed = typed.get("marine_mask")
        if not isinstance(marine_typed, Mapping):
            raise ValueError("TYPED_MARINE_MASK_CONFIG_REQUIRED")
        entry.setdefault("marine_mask", {})["source_receipt"] = {
            key: marine_typed.get(key)
            for key in ("receipt_id", "provider", "mode", "source_crs", "path_template", "member", "sha256")
        }
    counters = entry.get("counters", {})
    marine = entry.get("marine_mask", {}).get("output", {})
    outputs = entry.get("outputs", {})
    _enrich_linked_asset(marine, artifact_root, GEOJSON_FEATURE_COLLECTION_SCHEMA,
                         "feature_count", counters.get("MARINE_MASK_FEATURE_COUNT"))
    index = outputs.get("ocean_depth_index", {})
    _enrich_linked_asset(index, artifact_root, OCEAN_DEPTH_INDEX_SCHEMA,
                         "depth_count", counters.get("INDEX_DEPTH_ENTRY_COUNT"))
    if isinstance(index, dict) and isinstance(counters.get("INDEX_CELL_COUNT"), int):
        index["cell_count"] = counters["INDEX_CELL_COUNT"]
    foundations = outputs.get("ocean_foundations", {})
    _enrich_linked_asset(foundations, artifact_root, GEOJSON_FEATURE_COLLECTION_SCHEMA,
                         "feature_count", counters.get("FOUNDATION_FEATURE_COUNT"))
    patched["bathymetry_enabled"] = True
    patched["bathymetry"] = entry
    result = validate_stage1_manifest(patched, map_config=map_config, artifact_root=artifact_root)
    if result["status"] != "PASS":
        raise ValueError("INVALID_LINKED_BATHYMETRY_MANIFEST: " + "; ".join(result["errors"]))
    return patched


def _portable_asset_path(value: Any) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        return None
    return Path(value)


def _validate_bathymetry_asset(item: Any, name: str, errors: list[str], artifact_root: Path | None, *, schema: str, count_field: str) -> None:
    if not isinstance(item, Mapping):
        errors.append(f"bathymetry asset contract required: {name}")
        return
    relative = _portable_asset_path(item.get("path"))
    if relative is None:
        errors.append(f"portable bathymetry asset path required: {name}")
    digest = item.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64:
        errors.append(f"bathymetry output hash required: {name}")
    if item.get("schema_version") != schema:
        errors.append(f"bathymetry asset schema mismatch: {name}")
    if not isinstance(item.get("size_bytes"), int) or item["size_bytes"] < 0:
        errors.append(f"bathymetry asset size required: {name}")
    if not isinstance(item.get(count_field), int) or item[count_field] < 0:
        errors.append(f"bathymetry asset count required: {name}")
    if artifact_root is not None and relative is not None:
        resolved = artifact_root / relative
        if not resolved.is_file():
            errors.append(f"linked bathymetry asset missing: {name}")
        else:
            hash_matches = isinstance(digest, str) and file_sha256(resolved) == digest
            if isinstance(digest, str) and not hash_matches:
                errors.append(f"linked bathymetry asset hash mismatch: {name}")
            if isinstance(item.get("size_bytes"), int) and resolved.stat().st_size != item["size_bytes"]:
                errors.append(f"linked bathymetry asset size mismatch: {name}")
            if hash_matches:
                try:
                    if name == "ocean_depth_index":
                        from .bathymetry import validate_streamed_depth_index
                        receipt = validate_streamed_depth_index(
                            resolved,
                            expected_cells=item.get("cell_count"),
                            expected_depths=item.get("depth_count"),
                        )
                        if receipt["schema_version"] != schema:
                            errors.append(f"linked bathymetry asset schema mismatch: {name}")
                    elif name == "ocean_foundations":
                        from .bathymetry import validate_streamed_foundations
                        validate_streamed_foundations(resolved, expected_feature_count=item.get("feature_count"))
                    else:
                        import fiona
                        with fiona.open(resolved) as collection:
                            if len(collection) != item.get("feature_count"):
                                errors.append(f"linked bathymetry asset count mismatch: {name}")
                except (OSError, RuntimeError, ValueError):
                    errors.append(f"linked bathymetry asset schema mismatch: {name}")


def _enrich_linked_asset(item: Any, artifact_root: Path, schema: str, count_field: str, count: Any) -> None:
    if not isinstance(item, dict):
        raise ValueError("BATHYMETRY_ASSET_LINK_REQUIRED")
    relative = _portable_asset_path(item.get("path"))
    if relative is None:
        raise ValueError("PORTABLE_BATHYMETRY_ASSET_PATH_REQUIRED")
    source = artifact_root / relative
    if not source.is_file() or file_sha256(source) != item.get("sha256"):
        raise ValueError("BATHYMETRY_ASSET_RECEIPT_MISMATCH")
    if not isinstance(count, int) or count < 0:
        # Marine-mask receipts created before this contract did not record the
        # count.  Fiona supplies it without materializing the feature stream.
        if schema != GEOJSON_FEATURE_COLLECTION_SCHEMA:
            raise ValueError("BATHYMETRY_ASSET_COUNT_REQUIRED")
        import fiona
        with fiona.open(source) as collection:
            count = len(collection)
    item.update({"size_bytes": source.stat().st_size, "schema_version": schema, count_field: count})


def write_manifest(manifest: Mapping[str, Any], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
