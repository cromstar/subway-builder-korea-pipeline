"""Typed, local certification receipts for additive Stage 3 candidates.

The contract is city-agnostic: it binds a validated transport-hub profile and
an immutable Stage 2 boundary to a published Stage 3 candidate.  It neither
publishes artifacts nor starts a later stage.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from .transport_hub import Stage3Error, facilities_from_profile, load_profile, validate_merged_payload

SCHEMA_VERSION = "stage03-certification/v1"
LOCK_STATE = "LOCKED_LOCAL"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _portable_path(value: object) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        return None
    return Path(value)


def _verified_artifact(item: object, *, repo_root: Path, errors: list[str], label: str) -> Path | None:
    if not isinstance(item, Mapping):
        errors.append(f"artifact contract invalid: {label}")
        return None
    relative = _portable_path(item.get("path"))
    digest = item.get("sha256")
    if relative is None or not isinstance(digest, str) or len(digest) != 64:
        errors.append(f"artifact contract invalid: {label}")
        return None
    path = repo_root / relative
    if not path.is_file():
        errors.append(f"artifact missing: {label}")
    elif file_sha256(path) != digest:
        errors.append(f"artifact hash mismatch: {label}")
    return path


def validate_stage3_certification_receipt(receipt: Mapping[str, Any], *, repo_root: Path) -> dict[str, object]:
    """Fail closed unless a local Stage 3 certificate pins every critical input."""
    errors: list[str] = []
    required = {"schema_version", "city", "stage", "status", "lock_state", "candidate_path", "artifacts", "stage2_boundary", "counts", "provenance", "rollback_boundary", "audit_path"}
    if not isinstance(receipt, Mapping) or not required <= set(receipt):
        errors.append("certification receipt fields required")
    if receipt.get("schema_version") != SCHEMA_VERSION:
        errors.append("certification schema mismatch")
    if not isinstance(receipt.get("city"), str) or not receipt.get("city"):
        errors.append("city required")
    if receipt.get("stage") != 3 or receipt.get("status") != "CERTIFIED" or receipt.get("lock_state") != LOCK_STATE:
        errors.append("certification state invalid")
    candidate = _portable_path(receipt.get("candidate_path")); audit = _portable_path(receipt.get("audit_path"))
    if candidate is None or not (repo_root / candidate).is_dir():
        errors.append("candidate path invalid")
    if audit is None or not (repo_root / audit).is_dir():
        errors.append("audit path invalid")

    artifacts = receipt.get("artifacts")
    required_artifacts = {"demand_data", "manifest", "transport_hub_profile", "human_review"}
    paths: dict[str, Path | None] = {}
    if not isinstance(artifacts, Mapping) or not required_artifacts <= set(artifacts):
        errors.append("certification artifacts required")
    else:
        for label in required_artifacts:
            paths[label] = _verified_artifact(artifacts[label], repo_root=repo_root, errors=errors, label=label)

    stage2 = receipt.get("stage2_boundary")
    if not isinstance(stage2, Mapping) or not isinstance(stage2.get("git_commit"), str) or not isinstance(stage2.get("manifest_sha256"), str) or len(stage2["manifest_sha256"]) != 64:
        errors.append("stage2 boundary invalid")
    elif (certificate_path := _portable_path(stage2.get("certificate_path"))) is not None:
        try:
            lower = json.loads((repo_root / certificate_path).read_text(encoding="utf-8"))
            if lower.get("status") != "CERTIFIED" or lower.get("lock_state") != LOCK_STATE or lower.get("rollback_boundary", {}).get("manifest_sha256") != stage2["manifest_sha256"]:
                errors.append("stage2 certificate boundary mismatch")
        except (OSError, ValueError, json.JSONDecodeError):
            errors.append("stage2 certificate unreadable")

    counts = receipt.get("counts")
    required_counts = {"production_facilities", "resident_origins", "logical_route_pairs", "routing_pairs", "routing_success_count", "routing_failure_count", "base_total", "special_total", "final_total"}
    if not isinstance(counts, Mapping) or not required_counts <= set(counts) or any(not isinstance(counts.get(key), int) or counts[key] < 0 for key in required_counts):
        errors.append("certification counts invalid")
    elif counts["routing_pairs"] != counts["routing_success_count"] or counts["routing_failure_count"] != 0 or counts["logical_route_pairs"] < counts["routing_pairs"] or counts["base_total"] + counts["special_total"] != counts["final_total"]:
        errors.append("certification count conservation invalid")

    provenance = receipt.get("provenance")
    if not isinstance(provenance, Mapping) or provenance.get("facility_provenance_missing_count") != 0 or provenance.get("facility_provenance_complete_count") != (counts.get("production_facilities") if isinstance(counts, Mapping) else None):
        errors.append("facility provenance incomplete")

    rollback = receipt.get("rollback_boundary")
    if not isinstance(rollback, Mapping) or rollback.get("type") != "IMMUTABLE_MANIFEST_SHA256" or not isinstance(rollback.get("manifest_sha256"), str):
        errors.append("rollback boundary invalid")

    if not errors:
        try:
            profile = load_profile(paths["transport_hub_profile"], city_code=receipt["city"])
            facilities = facilities_from_profile(profile)
            if len(facilities) != counts["production_facilities"]:
                errors.append("profile facility count mismatch")
            approval = json.loads(paths["human_review"].read_text(encoding="utf-8"))
            if approval.get("review_type") != "TRANSPORT_HUB_ANCHOR" or approval.get("status") != "APPROVED" or approval.get("approved_facility_count") != len(facilities) or approval.get("approval_source") != "USER_EXPLICIT_APPROVAL":
                errors.append("human review approval invalid")
            manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
            if manifest.get("schema_version") != "stage03-transport-hub-manifest/v1" or manifest.get("profile_sha256") != file_sha256(paths["transport_hub_profile"]) or manifest.get("route_count") != counts["routing_pairs"] or manifest.get("base_flow") != counts["base_total"] or manifest.get("stage3_flow") != counts["special_total"] or manifest.get("final_flow") != counts["final_total"] or manifest.get("demand_sha256") != file_sha256(paths["demand_data"]):
                errors.append("stage3 manifest mismatch")
            if rollback.get("manifest_sha256") != file_sha256(paths["manifest"]):
                errors.append("rollback manifest mismatch")
            payload = json.loads(gzip.decompress(paths["demand_data"].read_bytes()).decode("utf-8"))
            validate_merged_payload(payload)
            special = [pop for pop in payload["pops"] if pop.get("stage") == "TRANSPORT_HUB_SPECIAL_DEMAND"]
            if sum(pop["size"] for pop in payload["pops"]) != counts["final_total"] or sum(pop["size"] for pop in special) != counts["special_total"]:
                errors.append("demand totals mismatch")
            if any(not isinstance(pop.get("drivingDistance"), int) or not isinstance(pop.get("drivingSeconds"), int) or pop["drivingDistance"] < 0 or pop["drivingSeconds"] < 0 for pop in special):
                errors.append("invalid routed special demand")
        except (OSError, ValueError, json.JSONDecodeError, Stage3Error):
            errors.append("certification artifact unreadable or invalid")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage03-certification/v1"}
