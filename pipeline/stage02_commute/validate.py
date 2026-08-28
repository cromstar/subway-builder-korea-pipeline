"""Stage 2 profile validator; it validates only portable metadata."""
from __future__ import annotations
import argparse, json, re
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

def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(); parser.add_argument("--city", required=True); parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2]); args=parser.parse_args(argv)
    profile_path = args.repo_root / "cities" / args.city / "commute.json"
    if not profile_path.is_file():
        print(json.dumps({"status":"FAIL","errors":["required commute profile is missing"]}, ensure_ascii=False, sort_keys=True)); return 1
    result=validate_commute_profile(json.loads(profile_path.read_text()), args.city)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True)); return 0 if result["status"] == "PASS" else 1
if __name__ == "__main__": raise SystemExit(main())
