from __future__ import annotations
import argparse,json,re
from pathlib import Path
ABS=re.compile(r'(?:^/|^[A-Za-z]:[\\/])')
def validate_profile(data,city=None):
 e=[]
 if not isinstance(data,dict):return {'status':'FAIL','errors':['profile object required']}
 if data.get('schema_version')!='stage05-hospital-profile/v1':e.append('invalid schema')
 if city and data.get('city_code')!=city:e.append('city mismatch')
 policy=data.get('policy',{});share=policy.get('internal_share')
 template=data.get('city_code')=='TEMPLATE'
 if template:
  if data.get('template_status')!='NON_EXECUTABLE_REQUIRES_APPROVED_CITY_POLICY':e.append('template status required')
  if share is not None or policy.get('internal_share_basis')!='REQUIRED_APPROVED_INPUT':e.append('template internal share must be unresolved')
  if policy.get('conversion_basis')!='REQUIRED_APPROVED_INPUT' or policy.get('conversion_coefficients')!={}:e.append('template conversion policy must be unresolved')
 else:
  if not isinstance(share,(int,float)) or not 0<=share<=1 or policy.get('internal_share_basis') not in {'FIXED_POLICY','APPROVED_ACTIVITY_SPECIFIC','DATA_DERIVED'}:e.append('invalid internal share')
  if policy.get('internal_share_basis')=='DATA_DERIVED' and not policy.get('evidence_reference'):e.append('data-derived needs evidence')
  if not isinstance(policy.get('conversion_coefficients'),dict) or not policy['conversion_coefficients']:e.append('coefficients required')
  if any(not isinstance(v,(int,float)) or v<0 for v in policy.get('conversion_coefficients',{}).values()):e.append('invalid coefficient')
 def walk(v):
  if isinstance(v,dict):
   for k,x in v.items():
    if re.search(r'(secret|token|password|credential|api[_-]?key)',k,re.I):e.append('secret-like field')
    walk(x)
  elif isinstance(v,list):
   for x in v:walk(x)
  elif isinstance(v,str) and ABS.search(v):e.append('machine-local path')
 walk(data);return {'status':('TEMPLATE' if template else 'PASS') if not e else 'FAIL','errors':e,'executable':False if template else True,'validator':'stage05-hospital-profile/v1'}
def main(argv=None):
 p=argparse.ArgumentParser();p.add_argument('--city',required=True,choices=('SEL','TAE'));p.add_argument('--repo-root',type=Path,default=Path(__file__).resolve().parents[2]);a=p.parse_args(argv);r=validate_profile(json.loads((a.repo_root/'cities'/a.city/'hospital.json').read_text()),a.city);print(json.dumps(r,sort_keys=True));return 0 if r['status']=='PASS' else 1
if __name__=='__main__':raise SystemExit(main())
