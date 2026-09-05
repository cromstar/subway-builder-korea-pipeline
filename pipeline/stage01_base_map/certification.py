"""Typed, local Stage 1 certification receipts.

Certification binds an immutable validated candidate to a city configuration.
It deliberately does not package, publish, or start Stage 2.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .manifest import file_sha256, validate_stage1_manifest

SCHEMA_VERSION = "stage01-certification/v1"
LOCK_STATE = "LOCKED_LOCAL"


def _portable(value: object) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        return None
    return Path(value)


def validate_stage1_certification_receipt(
    receipt: Mapping[str, Any], *, repo_root: Path, map_config: Mapping[str, Any] | None = None,
) -> dict[str, object]:
    errors: list[str] = []
    required = {"schema_version", "city", "stage", "status", "lock_state", "candidate_path", "artifacts", "counts", "user_approval", "rollback_boundary", "audit_path"}
    if not required <= set(receipt): errors.append("certification receipt fields required")
    if receipt.get("schema_version") != SCHEMA_VERSION: errors.append("certification schema mismatch")
    if not isinstance(receipt.get("city"), str) or not receipt["city"]: errors.append("city required")
    if receipt.get("stage") != 1 or receipt.get("status") != "CERTIFIED" or receipt.get("lock_state") != LOCK_STATE: errors.append("certification state invalid")
    candidate_rel = _portable(receipt.get("candidate_path")); audit_rel = _portable(receipt.get("audit_path"))
    if candidate_rel is None or not (repo_root / candidate_rel).is_dir(): errors.append("candidate path invalid")
    if audit_rel is None or not (repo_root / audit_rel).is_dir(): errors.append("audit path invalid")
    artifacts = receipt.get("artifacts")
    required_artifacts = {"base_pmtiles", "foundation_pmtiles", "manifest", "allocation_companion", "buildings", "foundations"}
    if not isinstance(artifacts, Mapping) or not required_artifacts <= set(artifacts): errors.append("certification artifacts required")
    else:
        for name in required_artifacts:
            item = artifacts[name]
            if not isinstance(item, Mapping): errors.append(f"artifact contract invalid: {name}"); continue
            relative = _portable(item.get("path")); digest = item.get("sha256")
            if relative is None or not isinstance(digest, str) or len(digest) != 64:
                errors.append(f"artifact contract invalid: {name}"); continue
            path = repo_root / relative
            if not path.is_file(): errors.append(f"artifact missing: {name}")
            elif file_sha256(path) != digest: errors.append(f"artifact hash mismatch: {name}")
    counts = receipt.get("counts", {})
    if not isinstance(counts, Mapping) or not all(isinstance(counts.get(name), int) and counts[name] >= 0 for name in ("buildings", "foundations", "allocation_records")):
        errors.append("certification counts invalid")
    approval = receipt.get("user_approval", {})
    if not isinstance(approval, Mapping) or approval.get("status") != "FINAL_QGIS_ACCEPTED": errors.append("final user approval required")
    else:
        relative = _portable(approval.get("path")); digest = approval.get("sha256")
        if relative is None or not isinstance(digest, str) or len(digest) != 64 or not (repo_root / relative).is_file() or file_sha256(repo_root / relative) != digest:
            errors.append("user approval receipt invalid")
    rollback = receipt.get("rollback_boundary", {})
    if not isinstance(rollback, Mapping) or rollback.get("type") != "IMMUTABLE_MANIFEST_SHA256" or not isinstance(rollback.get("manifest_sha256"), str): errors.append("rollback boundary invalid")
    if not errors and isinstance(artifacts, Mapping):
        manifest_path = repo_root / artifacts["manifest"]["path"]
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            result = validate_stage1_manifest(manifest, map_config=map_config, artifact_root=repo_root)
            if result["status"] != "PASS": errors.append("stage1 manifest validation failed")
            elif manifest.get("city") != receipt["city"]: errors.append("certification city/manifest mismatch")
        except (OSError, ValueError, json.JSONDecodeError): errors.append("certification manifest unreadable")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage01-certification/v1"}
