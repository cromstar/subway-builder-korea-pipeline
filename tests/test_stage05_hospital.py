import copy,json,unittest
from decimal import Decimal
from pathlib import Path
from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage05_hospital.hospital import convert_activity,distribute_origins,hospital_layer,validate_hospital
from pipeline.stage05_hospital.merge import merge_hospital,validate
from pipeline.stage05_hospital.validate import validate_profile
from pipeline.stage05_hospital.production import Hospital,hospital_exact_demand,merge_hospital_layer,validate_stage5_payload
from pipeline.stage03_terminal.transport_hub import largest_remainder
ROOT=Path(__file__).parents[1]
def profile(c):return json.loads((ROOT/'cities'/c/'hospital.json').read_text())
def rec(i,activity='patient_activity',value=100):return {'hospital_id':i,'destination_id':'H'+i,'location':[127.,37.],'hospital_class':'large','source_id':'fixture','source_period':'2025','activity_type':activity,'activity_value':value,'activity_unit':'visits','inclusion_status':'INCLUDE','provenance_status':'fixture'}
def base():return {'points':[{'id':'N1','popIds':[]},{'id':'N2','popIds':[]}],'populations':[]}
class Stage05Tests(unittest.TestCase):
 def test_profiles(self):self.assertEqual(validate_profile(profile('SEL'),'SEL')['status'],'PASS');self.assertEqual(validate_profile(profile('TAE'),'TAE')['status'],'PASS')
 def test_template_requires_approved_city_policy(self):
  p=profile('TEMPLATE');r=validate_profile(p,'TEMPLATE');self.assertEqual((r['status'],r['executable']),('TEMPLATE',False));self.assertIsNone(p['policy']['internal_share']);self.assertEqual(p['policy']['internal_share_basis'],'REQUIRED_APPROVED_INPUT')
  with self.assertRaises(ValueError):convert_activity(rec('A'),p['policy'])
 def test_hospital_validation_duplicate_contract(self):
  validate_hospital(rec('A'))
  with self.assertRaises(ValueError):validate_hospital({'hospital_id':'A'})
 def test_sel_fixed_policy(self):self.assertEqual(convert_activity(rec('A'),profile('SEL')['policy']),37)
 def test_tae_activity_specific(self):
  p=profile('TAE')['policy'];self.assertEqual(convert_activity(rec('A','outpatient',100),p),29);self.assertEqual(convert_activity(rec('B','admission_discharge',100),p),21)
 def test_missing_coefficient_no_sel_fallback(self):
  with self.assertRaises(ValueError):convert_activity(rec('A','unknown',100),profile('TAE')['policy'])
 def test_deterministic_origin_conservation(self):self.assertEqual(sum(distribute_origins(7,{'N1':2,'N2':1}).values()),7)
 def test_route_parser_reuse(self):self.assertEqual(parse_route_response({'routes':[{'distance':1,'duration':2}]}),{'drivingDistance':1.0,'drivingSeconds':2.0})
 def test_layer_merge_duplicate_orphan(self):
  layer=hospital_layer([{'id':'HA'}],[{'origin_id':'N1','destination_id':'HA','size':3,'drivingDistance':1.,'drivingSeconds':2.}],{'N1','N2'});b=base();saved=copy.deepcopy(b);m=merge_hospital(b,layer)
  self.assertEqual(b,saved);self.assertEqual(validate(m),[]);layer['points'][0]['id']='N1'
  with self.assertRaises(ValueError):merge_hospital(base(),layer)
 def test_synthetic_integration(self):
  p=profile('TAE')['policy'];totals={'HA':convert_activity(rec('A','outpatient',100),p),'HB':convert_activity(rec('B','admission_discharge',100),p)}; routes=[]
  for dest,total in totals.items():
   for origin,size in distribute_origins(total,{'N1':1,'N2':1}).items():
    if size:routes.append({'origin_id':origin,'destination_id':dest,'size':size,'drivingDistance':1.,'drivingSeconds':1.})
  layer=hospital_layer([{'id':'HA'},{'id':'HB'}],routes,{'N1','N2'});m=merge_hospital(base(),layer);self.assertEqual((sum(totals.values()),sum(x['size'] for x in m['populations'])),(50,50));self.assertEqual(validate(m),[])
 def test_kwj_full_map_proxy_removes_external_attribution_only(self):
  p=profile('KWJ'); self.assertEqual(validate_profile(p,'KWJ')['status'],'PASS')
  h=Hospital('A','A','hospital',127,37,100,'receipt.xlsx','0'*64,'2026-06')
  self.assertEqual(hospital_exact_demand(h,p['proxy']),Decimal('154.65'))
  self.assertEqual(str(p['proxy']['external_attribution_rate']),'1.0')
 def test_hosp_identity_jobs_and_endpoint_popids(self):
  payload={'points':[{'id':'R','location':[127.,37.],'jobs':0,'residents':10,'popIds':[]}],'pops':[]}
  h={'A':Hospital('A','A','hospital',127,37,10,'x','0'*64,'2026')}
  result=merge_hospital_layer(payload,h,[{'hospital_id':'A','origin_id':'R','flow':3,'drivingDistance':1,'drivingSeconds':1,'routing_status':'SUCCESS'}])
  self.assertEqual(result['points'][0]['id'],'HOSP_A'); self.assertEqual(result['points'][0]['jobs'],3); self.assertEqual(validate_stage5_payload(result),None)
  self.assertTrue(result['pops'][0]['id'].startswith('HOSP_A__HORIGIN_')); self.assertIn(result['pops'][0]['id'],result['points'][1]['popIds'])
 def test_full_map_profile_rejects_external_attribution_and_keeps_exclusion(self):
  p=profile('KWJ'); altered=copy.deepcopy(p); altered['proxy']['external_attribution_rate']='0.82'
  self.assertEqual(validate_profile(altered,'KWJ')['status'],'FAIL')
  altered=copy.deepcopy(p); altered['demand_method']=''
  self.assertEqual(validate_profile(altered,'KWJ')['status'],'FAIL')
  self.assertEqual([x['institution_name'] for x in p['excluded_hospitals']],['동아병원'])
  self.assertEqual(len(p['hospitals']),7)
 def test_largest_remainder_and_prior_stages_are_preserved(self):
  self.assertEqual(largest_remainder({'A':Decimal('1.6'),'B':Decimal('1.4')}),{'A':2,'B':1})
  payload={'points':[{'id':'R','location':[127.,37.],'jobs':0,'residents':10,'popIds':['S2','S3','S4']}],
           'pops':[{'id':'S2','size':2,'residenceId':'R','jobId':'R','drivingDistance':0,'drivingSeconds':0},
                   {'id':'S3','size':3,'residenceId':'R','jobId':'R','drivingDistance':0,'drivingSeconds':0,'stage':'TRANSPORT_HUB_SPECIAL_DEMAND'},
                   {'id':'S4','size':4,'residenceId':'R','jobId':'R','drivingDistance':0,'drivingSeconds':0,'stage':'UNIVERSITY_SPECIAL_DEMAND'}]}
  h={'A':Hospital('A','A','hospital',127,37,10,'x','0'*64,'2026')}
  result=merge_hospital_layer(payload,h,[{'hospital_id':'A','origin_id':'R','flow':5,'drivingDistance':1,'drivingSeconds':1,'routing_status':'SUCCESS'}],max_group_size=2)
  self.assertEqual(sum(p['size'] for p in result['pops'] if p['id'] in {'S2','S3','S4'}),9)
  new=[p for p in result['pops'] if p.get('stage')=='HOSPITAL_SPECIAL_DEMAND'];self.assertEqual(sum(p['size'] for p in new),5);self.assertTrue(all(p['size']<=2 for p in new))
 def test_generic_producer_has_no_city_branch_and_renderer_limit_is_documented(self):
  source=(ROOT/'pipeline/stage05_hospital/production.py').read_text()
  self.assertNotIn('city ==',source);self.assertNotIn('city_id ==',source);self.assertNotIn('KWJ',source);self.assertNotIn('6931',source)
  docs=(ROOT/'docs/05_hospital_demand.md').read_text()
  self.assertIn('current game renderer has no dedicated',docs);self.assertIn('`HOSP_` icon',docs);self.assertIn('accepted',docs)
