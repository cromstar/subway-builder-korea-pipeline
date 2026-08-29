from __future__ import annotations
import argparse,json,re
from pathlib import Path
SECRET=re.compile(r"(?:secret|token|password|credential|api[_-]?key)",re.I); ABS=re.compile(r"(?:^/|^[A-Za-z]:[\\/])")
def validate_profile(data:object,city:str|None=None)->dict:
 errors=[]
 if not isinstance(data,dict): return {"status":"FAIL","errors":["profile must be object"]}
 if data.get("schema_version")!="stage04-university-profile/v1": errors.append("invalid schema")
 if city and data.get("city_code")!=city: errors.append("city mismatch")
 if "campuses" in data:
  if data.get("demand_unit")!="DAILY_ONE_WAY_STUDENT_COMMUTE_EQUIVALENTS": errors.append("invalid demand unit")
  if not all(isinstance(data.get(key),int) and data[key]>=0 for key in ("expected_campus_count","expected_enrollment_total","expected_stage4_flow")): errors.append("expected totals required")
  if not isinstance(data.get("campuses"),list) or len(data["campuses"])!=data.get("expected_campus_count"): errors.append("approved campuses required")
 else:
  if data.get("commute_rate")!=0.80: errors.append("approved commute_rate must be 0.80")
  if not isinstance(data.get("allocation_modes"),list) or not data["allocation_modes"]: errors.append("allocation modes required")
 def walk(v,path=""):
  if isinstance(v,dict):
   for k,x in v.items():
    if SECRET.search(k): errors.append("secret-like field")
    walk(x,path+'.'+k)
  elif isinstance(v,list):
   for x in v: walk(x,path)
  elif isinstance(v,str) and ABS.search(v): errors.append("machine-local absolute path")
 walk(data)
 return {"status":"PASS" if not errors else "FAIL","errors":errors,"validator":"stage04-university-profile/v1"}
def main(argv=None):
 p=argparse.ArgumentParser();p.add_argument("--city",required=True);p.add_argument("--repo-root",type=Path,default=Path(__file__).resolve().parents[2]);a=p.parse_args(argv)
 r=validate_profile(json.loads((a.repo_root/"cities"/a.city/"university.json").read_text()),a.city);print(json.dumps(r,sort_keys=True));return 0 if r['status']=='PASS' else 1
if __name__=='__main__': raise SystemExit(main())
