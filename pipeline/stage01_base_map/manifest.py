"""Deterministic Stage 1 build manifest, separate from FINAL packaging."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(*, city: str, profile: Mapping[str, Any], bbox: tuple[float, float, float, float], strategy: str, source_receipts: Mapping[str, str], source_hashes: Mapping[str, str], source_lineage: Mapping[str, Any], height_policy: Mapping[str, Any], bilingual: Mapping[str, Any], overrides: Mapping[str, Any], toolchain: Mapping[str, str], metrics: Mapping[str, Any], outputs: Mapping[str, Path], validation: Mapping[str, Any]) -> dict[str, Any]:
    return {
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
    }


def validate_stage1_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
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
    if bilingual.get("enabled") is not True or not isinstance(bilingual.get("mapping_sha256"), str): errors.append("approved bilingual mapping hash required")
    if manifest.get("validation", {}).get("status") != "PASS": errors.append("passing validation result required")
    label_override = manifest.get("overrides", {}).get("label_override")
    if label_override is not None and (not isinstance(label_override.get("sha256"), str) or not isinstance(label_override.get("applied_count"), int) or not isinstance(label_override.get("unresolved_target_count"), int)):
        errors.append("label override provenance required")
    for name, item in manifest.get("outputs", {}).items():
        if not isinstance(item, Mapping) or not isinstance(item.get("sha256"), str): errors.append(f"output hash required: {name}")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage01-production-manifest/v1"}


def write_manifest(manifest: Mapping[str, Any], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
