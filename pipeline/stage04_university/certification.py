"""Typed, local certification receipts for additive Stage 4 candidates."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from .production import Stage4Error, load_stage4_config, validate_stage4_payload

SCHEMA_VERSION = "stage04-certification/v1"
LOCK_STATE = "LOCKED_LOCAL"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _portable(value: object) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        return None
    return Path(value)


def _artifact(item: object, *, repo_root: Path, errors: list[str], name: str) -> Path | None:
    if not isinstance(item, Mapping):
        errors.append(f"artifact contract invalid: {name}"); return None
    relative, digest = _portable(item.get("path")), item.get("sha256")
    if relative is None or not isinstance(digest, str) or len(digest) != 64:
        errors.append(f"artifact contract invalid: {name}"); return None
    path = repo_root / relative
    if not path.is_file(): errors.append(f"artifact missing: {name}")
    elif file_sha256(path) != digest: errors.append(f"artifact hash mismatch: {name}")
    return path


def validate_stage4_certification_receipt(receipt: Mapping[str, Any], *, repo_root: Path) -> dict[str, object]:
    """Fail closed unless all certified Stage 4 inputs and totals are pinned."""
    errors: list[str] = []
    required = {"schema_version","city","stage","status","lock_state","candidate_path","artifacts","stage3_boundary","counts","provenance","rollback_boundary","audit_path"}
    if not isinstance(receipt, Mapping) or not required <= set(receipt): errors.append("certification receipt fields required")
    if receipt.get("schema_version") != SCHEMA_VERSION: errors.append("certification schema mismatch")
    if not isinstance(receipt.get("city"), str) or not receipt.get("city"): errors.append("city required")
    if receipt.get("stage") != 4 or receipt.get("status") != "CERTIFIED" or receipt.get("lock_state") != LOCK_STATE: errors.append("certification state invalid")
    candidate, audit = _portable(receipt.get("candidate_path")), _portable(receipt.get("audit_path"))
    if candidate is None or not (repo_root/candidate).is_dir(): errors.append("candidate path invalid")
    if audit is None or not (repo_root/audit).is_dir(): errors.append("audit path invalid")
    labels = {"demand_data","candidate_manifest","certification_manifest","university_profile","human_review","inventory"}
    paths: dict[str, Path | None] = {}
    artifacts = receipt.get("artifacts")
    if not isinstance(artifacts, Mapping) or not labels <= set(artifacts): errors.append("certification artifacts required")
    else:
        for label in labels: paths[label] = _artifact(artifacts[label],repo_root=repo_root,errors=errors,name=label)
    counts = receipt.get("counts")
    required_counts = {"production_universities","excluded_universities","unresolved_universities","active_students","routing_pairs","routing_success_count","routing_failure_count","base_total","special_total","final_total"}
    if not isinstance(counts, Mapping) or not required_counts <= set(counts) or any(not isinstance(counts.get(k),int) or counts[k]<0 for k in required_counts):
        errors.append("certification counts invalid")
    elif counts["routing_pairs"] != counts["routing_success_count"] or counts["routing_failure_count"] != 0 or counts["base_total"] + counts["special_total"] != counts["final_total"] or counts["unresolved_universities"] != 0:
        errors.append("certification count conservation invalid")
    provenance = receipt.get("provenance")
    if not isinstance(provenance, Mapping) or provenance.get("facility_provenance_complete_count") != (counts.get("production_universities") if isinstance(counts,Mapping) else None) or provenance.get("facility_provenance_missing_count") != 0:
        errors.append("facility provenance incomplete")
    lower = receipt.get("stage3_boundary")
    if not isinstance(lower,Mapping) or not isinstance(lower.get("git_commit"),str) or not isinstance(lower.get("manifest_sha256"),str) or len(lower["manifest_sha256"]) != 64:
        errors.append("stage3 boundary invalid")
    rollback=receipt.get("rollback_boundary")
    if not isinstance(rollback,Mapping) or rollback.get("type") != "IMMUTABLE_MANIFEST_SHA256" or not isinstance(rollback.get("manifest_sha256"),str): errors.append("rollback boundary invalid")
    if errors: return {"status":"FAIL","errors":errors,"validator":SCHEMA_VERSION}
    try:
        profile,campuses=load_stage4_config(paths["university_profile"])
        if profile.get("city_code") != receipt["city"] or len(campuses) != counts["production_universities"] or sum(c.enrollment for c in campuses) != counts["active_students"]:
            errors.append("university profile mismatch")
        approval=json.loads(paths["human_review"].read_text(encoding="utf-8"))
        if approval.get("status") != "APPROVED" or approval.get("approval_source") != "USER_EXPLICIT_APPROVAL" or approval.get("final_ready_count") != len(campuses) or approval.get("final_unresolved_count") != 0:
            errors.append("human review approval invalid")
        inventory=json.loads(paths["inventory"].read_text(encoding="utf-8"))
        if len(inventory.get("final_ready",[])) != counts["production_universities"] or len(inventory.get("final_excluded",[])) != counts["excluded_universities"]:
            errors.append("inventory mismatch")
        candidate_manifest=json.loads(paths["candidate_manifest"].read_text(encoding="utf-8"))
        if candidate_manifest.get("schema_version") != "stage04-university-manifest/v1" or candidate_manifest.get("profile_sha256") != file_sha256(paths["university_profile"]) or candidate_manifest.get("route_count") != counts["routing_pairs"] or candidate_manifest.get("stage4_flow") != counts["special_total"] or candidate_manifest.get("final_flow") != counts["final_total"]:
            errors.append("candidate manifest mismatch")
        manifest=json.loads(paths["certification_manifest"].read_text(encoding="utf-8"))
        if manifest.get("schema_version") != "stage04-university-certification-manifest/v1" or manifest.get("candidate_manifest_sha256") != file_sha256(paths["candidate_manifest"]) or manifest.get("demand_sha256") != file_sha256(paths["demand_data"]) or manifest.get("final_total") != counts["final_total"]:
            errors.append("certification manifest mismatch")
        if rollback.get("manifest_sha256") != file_sha256(paths["certification_manifest"]): errors.append("rollback manifest mismatch")
        payload=json.loads(gzip.decompress(paths["demand_data"].read_bytes()).decode("utf-8")); validate_stage4_payload(payload)
        special=[p for p in payload["pops"] if p.get("stage")=="UNIVERSITY_SPECIAL_DEMAND"]
        if sum(p["size"] for p in payload["pops"]) != counts["final_total"] or sum(p["size"] for p in special) != counts["special_total"] or any(not isinstance(p.get("drivingDistance"),int) or not isinstance(p.get("drivingSeconds"),int) or p["drivingDistance"]<0 or p["drivingSeconds"]<0 for p in special):
            errors.append("demand payload mismatch")
    except (OSError,ValueError,json.JSONDecodeError,Stage4Error): errors.append("certification artifact unreadable or invalid")
    return {"status":"PASS" if not errors else "FAIL","errors":errors,"validator":SCHEMA_VERSION}
