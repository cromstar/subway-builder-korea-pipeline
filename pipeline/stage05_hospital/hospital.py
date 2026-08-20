"""Parameter-driven patient/guardian hospital demand only."""
from __future__ import annotations
def validate_hospital(record:dict)->None:
 required=('hospital_id','destination_id','location','hospital_class','source_id','source_period','activity_type','activity_value','activity_unit','inclusion_status','provenance_status')
 if any(key not in record for key in required): raise ValueError('incomplete hospital record')
 if not all(isinstance(record[k],str) and record[k] for k in ('hospital_id','destination_id','hospital_class','source_id','source_period','activity_type','activity_unit','inclusion_status','provenance_status')): raise ValueError('invalid hospital metadata')
 if not isinstance(record['activity_value'],(int,float)) or record['activity_value']<0: raise ValueError('invalid hospital activity')
 if not isinstance(record['location'],list) or len(record['location'])!=2: raise ValueError('hospital location required')
def convert_activity(record:dict,policy:dict)->int:
 validate_hospital(record); share=policy.get('internal_share'); basis=policy.get('internal_share_basis'); coeffs=policy.get('conversion_coefficients',{})
 if not isinstance(share,(int,float)) or not 0<=share<=1 or basis not in {'FIXED_POLICY','APPROVED_ACTIVITY_SPECIFIC','DATA_DERIVED'}: raise ValueError('invalid internal-share policy')
 if basis=='DATA_DERIVED' and not policy.get('evidence_reference'): raise ValueError('data-derived share requires evidence reference')
 if record['activity_type'] not in coeffs: raise ValueError('missing approved coefficient; no implicit fallback')
 coefficient=coeffs[record['activity_type']]
 if not isinstance(coefficient,(int,float)) or coefficient<0: raise ValueError('invalid conversion coefficient')
 return int(record['activity_value']*share*coefficient+0.5)
def distribute_origins(total:int,weights:dict[str,int])->dict[str,int]:
 if total<0 or not weights or sum(weights.values())<=0: raise ValueError('invalid origin allocation')
 raw={k:total*v/sum(weights.values()) for k,v in weights.items()};out={k:int(v) for k,v in raw.items()}
 for k in sorted(weights,key=lambda x:(-(raw[x]-out[x]),x))[:total-sum(out.values())]:out[k]+=1
 return out
def hospital_layer(destinations:list[dict],routed:list[dict],base_ids:set[str])->dict:
 points=[{'id':x['id'],'popIds':[]} for x in sorted(destinations,key=lambda x:x['id'])]; by={x['id']:x for x in points}
 if len(by)!=len(points):raise ValueError('duplicate hospital destination')
 pops=[]
 for i,row in enumerate(sorted(routed,key=lambda r:(r['origin_id'],r['destination_id']))):
  if row.get('origin_id') not in base_ids or row.get('destination_id') not in by or not isinstance(row.get('size'),int) or row['size']<=0:raise ValueError('invalid hospital O/D')
  if not all(isinstance(row.get(k),(int,float)) and row[k]>=0 for k in ('drivingDistance','drivingSeconds')):raise ValueError('missing route fields')
  p={'id':f'hospital-{i:08d}','size':row['size'],'residenceId':row['origin_id'],'jobId':row['destination_id'],'drivingDistance':row['drivingDistance'],'drivingSeconds':row['drivingSeconds']};pops.append(p);by[row['destination_id']]['popIds'].append(p['id'])
 return {'points':points,'populations':pops}
