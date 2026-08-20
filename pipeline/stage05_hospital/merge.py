from __future__ import annotations
import copy
def validate(payload:dict,base_ids:set[str]|None=None)->list[str]:
 points,pops=payload.get('points'),payload.get('populations')
 if not isinstance(points,list) or not isinstance(pops,list):return ['invalid payload']
 ids={x.get('id') for x in points if isinstance(x,dict)};pids={x.get('id') for x in pops if isinstance(x,dict)};errors=[]
 if len(ids)!=len(points) or len(pids)!=len(pops):errors.append('duplicate IDs')
 origins=ids if base_ids is None else base_ids
 for p in pops:
  if not isinstance(p,dict) or p.get('residenceId') not in origins or p.get('jobId') not in ids:errors.append('orphan link');continue
  if not isinstance(p.get('size'),int) or p['size']<=0:errors.append('invalid size')
  if not all(isinstance(p.get(k),(int,float)) and p[k]>=0 for k in ('drivingDistance','drivingSeconds')):errors.append('route fields')
 return errors
def merge_hospital(base:dict,layer:dict)->dict:
 if validate(base):raise ValueError('invalid base')
 b,l=copy.deepcopy(base),copy.deepcopy(layer);ids={x['id'] for x in b['points']}
 if validate(l,ids):raise ValueError('invalid layer')
 if ids&{x['id'] for x in l['points']} or {x['id'] for x in b['populations']}&{x['id'] for x in l['populations']}:raise ValueError('duplicate additive IDs')
 by={x['id']:x for x in b['points']}
 for p in l['populations']:by[p['residenceId']].setdefault('popIds',[]).append(p['id'])
 out={'points':sorted(b['points']+l['points'],key=lambda x:x['id']),'populations':sorted(b['populations']+l['populations'],key=lambda x:x['id'])}
 if validate(out):raise ValueError('invalid merge')
 return out
