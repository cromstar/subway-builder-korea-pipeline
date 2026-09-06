"""Stage 2 profile validator; it validates only portable metadata."""
from __future__ import annotations
import argparse, csv, hashlib, json, re
from collections.abc import Mapping
from pathlib import Path
from .contracts import validate_profile_contract

SECRET_RE = re.compile(r"(?:secret|token|password|credential|api[_-]?key)", re.I)
ABS_RE = re.compile(r"(?:^/|^[A-Za-z]:[\\/])")
REQUIRED = {"schema_version", "city_code", "marginals", "nodes", "od", "routing", "sources", "production"}

def validate_commute_profile(data: object, expected_city: str | None = None) -> dict:
    errors: list[str] = []
    if not isinstance(data, dict): return {"status":"FAIL","errors":["profile must be object"]}
    if set(data) != REQUIRED: errors.append("unsupported or missing top-level field")
    if data.get("schema_version") != "stage02-commute-profile/v2": errors.append("invalid schema_version")
    if expected_city and data.get("city_code") != expected_city: errors.append("city-code mismatch")
    marginals = data.get("marginals", {})
    if not isinstance(marginals, dict) or any(not isinstance(marginals.get(k), int) or marginals[k] <= 0 for k in ("resident_total", "job_total")):
        errors.append("positive resident_total and job_total required")
    elif marginals["resident_total"] != marginals["job_total"]: errors.append("marginal totals differ")
    nodes = data.get("nodes", {})
    if not isinstance(nodes, dict) or not isinstance(nodes.get("base_point_budget"), int) or nodes["base_point_budget"] <= 0: errors.append("positive base_point_budget required")
    od = data.get("od", {})
    if not isinstance(od, dict) or not isinstance(od.get("external_flow_policy"), str): errors.append("external_flow_policy required")
    routing = data.get("routing", {})
    if not isinstance(routing, dict) or routing.get("execution_policy") != "EXISTING_ARTIFACT_OR_MOCK_ONLY": errors.append("routing execution policy must forbid full rerun")
    sources = data.get("sources", {})
    if not isinstance(sources, dict) or sources.get("external_source_schema") != "schemas/stage02_typed_source_receipt.schema.json" or sources.get("availability") != "RUNTIME_REQUIRED": errors.append("portable external source contract required")
    def walk(value: object, path: str = "") -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                current = f"{path}.{key}" if path else key
                if SECRET_RE.search(key): errors.append(f"secret-like field: {current}")
                walk(child, current)
        elif isinstance(value, list):
            for child in value: walk(child, path)
        elif isinstance(value, str) and ABS_RE.search(value): errors.append(f"machine-local absolute path: {path}")
    walk(data)
    contract = validate_profile_contract(data)
    errors.extend(contract["errors"])
    return {"status":"PASS" if not errors else "FAIL", "errors":errors, "validator":"stage02-commute-profile/v2"}


def _verified_receipt(reference: object, repo_root: Path, label: str, errors: list[str]) -> Path | None:
    if not isinstance(reference, Mapping):
        errors.append(f"{label}: receipt reference required")
        return None
    relative_path, expected_sha = reference.get("receipt_path"), reference.get("expected_sha256")
    if not isinstance(relative_path, str) or not relative_path or Path(relative_path).is_absolute() or ".." in Path(relative_path).parts:
        errors.append(f"{label}: portable receipt path required")
        return None
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        errors.append(f"{label}: expected_sha256 required")
        return None
    path = (repo_root / relative_path).resolve()
    if repo_root.resolve() not in path.parents or not path.is_file():
        errors.append(f"{label}: receipt missing")
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected_sha:
        errors.append(f"{label}: receipt sha256 mismatch")
        return None
    return path


def validate_production_profile(data: object, repo_root: Path, expected_city: str | None = None) -> dict:
    """Read-only validation of a configured, reproducible Stage 2 input profile.

    This deliberately verifies small city/audit receipts without invoking B2 or
    creating demand artifacts.  Structural support policies must be ordered as
    component repair followed by directed Hall support, before a profile may be
    considered ready for production.
    """
    typed = validate_commute_profile(data, expected_city)
    errors = list(typed["errors"])
    if not isinstance(data, Mapping):
        return {"status": "FAIL", "errors": errors, "validator": "stage02-production-profile/v1"}
    production = data.get("production")
    if not isinstance(production, Mapping):
        return {"status": "FAIL", "errors": errors + ["production contract required"], "validator": "stage02-production-profile/v1"}

    scope = production.get("target_scope")
    if not isinstance(scope, Mapping) or scope.get("scope_mode") != "EXPLICIT_ZONE_ALLOWLIST":
        errors.append("explicit target-zone allowlist required")
    else:
        scope_path = _verified_receipt(scope, repo_root, "target scope", errors)
        target_count = scope.get("target_zone_count")
        if not isinstance(target_count, int) or target_count <= 0:
            errors.append("target scope: positive target_zone_count required")
        elif scope_path:
            with scope_path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            identifiers = [row.get("KTDB_ZONE_ID") for row in rows]
            if len(rows) != target_count or not all(identifiers) or len(set(identifiers)) != len(identifiers):
                errors.append("target scope: receipt does not exactly represent configured zones")

    geometry = production.get("target_geometry_reconciliation")
    geometry_path = _verified_receipt(geometry, repo_root, "target geometry", errors)
    if geometry_path:
        payload = json.loads(geometry_path.read_text(encoding="utf-8"))
        if payload.get("resolved") != geometry.get("resolved_zone_count") or payload.get("ambiguous") != geometry.get("ambiguous_zone_count") or payload.get("unresolved") != geometry.get("unresolved_zone_count") or payload.get("ambiguous") != 0 or payload.get("unresolved") != 0:
            errors.append("target geometry: unresolved or inconsistent reconciliation")

    marginals = production.get("marginal_receipts")
    if not isinstance(marginals, Mapping):
        errors.append("raw and normalized marginal receipts required")
    else:
        raw_path = _verified_receipt(marginals.get("raw"), repo_root, "raw marginals", errors)
        normalized_path = _verified_receipt(marginals.get("normalized"), repo_root, "normalized marginals", errors)
        if raw_path and normalized_path and raw_path == normalized_path:
            with raw_path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            required = {"zone_id", "raw_resident", "raw_employment", "normalized_resident", "normalized_employment"}
            if not rows or not required <= set(rows[0]):
                errors.append("marginals: incomplete receipt columns")
            else:
                resident = sum(float(row["normalized_resident"]) for row in rows)
                employment = sum(float(row["normalized_employment"]) for row in rows)
                configured = data.get("marginals", {})
                if resident != configured.get("resident_total") or employment != configured.get("job_total"):
                    errors.append("marginals: receipt totals do not match profile")

    component = production.get("structural_zero_policy")
    hall = production.get("hall_support_policy")
    component_path = _verified_receipt(component.get("repair_receipt") if isinstance(component, Mapping) else None, repo_root, "component repair", errors)
    hall_path = _verified_receipt(hall.get("repair_receipt") if isinstance(hall, Mapping) else None, repo_root, "Hall repair", errors)
    feasible_path = _verified_receipt(hall.get("feasibility_receipt") if isinstance(hall, Mapping) else None, repo_root, "transport feasibility", errors)
    ipf_path = _verified_receipt(hall.get("ipf_audit_receipt") if isinstance(hall, Mapping) else None, repo_root, "IPF audit", errors)
    pseudo = component.get("pseudocount") if isinstance(component, Mapping) else None
    if pseudo != 1e-12 or not isinstance(hall, Mapping) or hall.get("pseudocount") != pseudo:
        errors.append("structural support phases require a common 1e-12 pseudocount")
    if component_path:
        records = json.loads(component_path.read_text(encoding="utf-8"))
        if not records or any(record.get("POLICY") != "MINIMAL_COMPONENT_BRIDGE" or record.get("ORIGINAL_SEED_VALUE") != 0 or record.get("PSEUDOCOUNT_VALUE") != pseudo or record.get("SYNTHETIC_STRUCTURAL_SUPPORT") is not True for record in records):
            errors.append("component repair: invalid synthetic support provenance")
    if hall_path:
        records = json.loads(hall_path.read_text(encoding="utf-8"))
        if not records or any(record.get("POLICY") != "MINIMAL_HALL_SUPPORT_REPAIR" or record.get("ORIGINAL_SEED_VALUE") != 0 or record.get("PSEUDOCOUNT_VALUE") != pseudo or record.get("SYNTHETIC_SUPPORT") != "YES" or record.get("OBSERVED_KTDB_FLOW") != "NO" for record in records):
            errors.append("Hall repair: invalid synthetic support provenance")
    if feasible_path:
        feasibility = json.loads(feasible_path.read_text(encoding="utf-8"))
        if feasibility.get("FEASIBLE") is not True or float(feasibility.get("DEFICIENCY", -1)) != 0.0:
            errors.append("transport feasibility receipt is not PASS")
    if ipf_path:
        audit = json.loads(ipf_path.read_text(encoding="utf-8"))
        if audit.get("converged") is not True or float(audit.get("total_flow", -1)) != float(data.get("marginals", {}).get("job_total", -2)):
            errors.append("IPF audit receipt is not converged for configured total")
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "validator": "stage02-production-profile/v1"}

def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(); parser.add_argument("--city", required=True); parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2]); args=parser.parse_args(argv)
    profile_path = args.repo_root / "cities" / args.city / "commute.json"
    if not profile_path.is_file():
        print(json.dumps({"status":"FAIL","errors":["required commute profile is missing"]}, ensure_ascii=False, sort_keys=True)); return 1
    result=validate_commute_profile(json.loads(profile_path.read_text()), args.city)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True)); return 0 if result["status"] == "PASS" else 1
if __name__ == "__main__": raise SystemExit(main())
