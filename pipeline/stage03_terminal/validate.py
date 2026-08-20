"""Portable Stage 3 airport-only profile validation."""
from __future__ import annotations
import argparse, json, re
from pathlib import Path
from .airport import require_supported_hub

SECRET_RE = re.compile(r"(?:secret|token|password|credential|api[_-]?key)", re.I)
ABS_RE = re.compile(r"(?:^/|^[A-Za-z]:[\\/])")

def validate_terminal_profile(data: object, city: str | None = None) -> dict:
    errors=[]
    if not isinstance(data, dict): return {"status":"FAIL","errors":["profile must be object"]}
    if data.get("schema_version") != "stage03-terminal-profile/v1": errors.append("invalid schema_version")
    if city and data.get("city_code") != city: errors.append("city-code mismatch")
    if data.get("implemented_types") != ["airport"]: errors.append("only airport may be implemented")
    airports=data.get("airports")
    if not isinstance(airports,list): errors.append("airports must be list"); airports=[]
    for airport in airports:
        try: require_supported_hub(airport.get("hub_type"))
        except (AttributeError, NotImplementedError): errors.append("unsupported terminal type")
        if not isinstance(airport.get("airport_id"),str) or not isinstance(airport.get("terminals"),list) or not airport["terminals"]: errors.append("airport identity/terminals required")
    def walk(value, path=""):
        if isinstance(value,dict):
            for key,child in value.items():
                if SECRET_RE.search(key): errors.append(f"secret-like field: {path}.{key}")
                walk(child, f"{path}.{key}")
        elif isinstance(value,list):
            for child in value: walk(child,path)
        elif isinstance(value,str) and ABS_RE.search(value): errors.append(f"machine-local absolute path: {path}")
    walk(data)
    return {"status":"PASS" if not errors else "FAIL","errors":errors,"validator":"stage03-terminal-profile/v1"}

def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument("--city",required=True,choices=("SEL","TAE")); parser.add_argument("--repo-root",type=Path,default=Path(__file__).resolve().parents[2]); args=parser.parse_args(argv)
    result=validate_terminal_profile(json.loads((args.repo_root/"cities"/args.city/"terminal.json").read_text()),args.city)
    print(json.dumps(result,ensure_ascii=False,sort_keys=True)); return 0 if result["status"]=="PASS" else 1
if __name__=="__main__": raise SystemExit(main())
