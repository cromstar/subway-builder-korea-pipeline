import copy,json,unittest
from pathlib import Path
from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage05_hospital.hospital import convert_activity,distribute_origins,hospital_layer,validate_hospital
from pipeline.stage05_hospital.merge import merge_hospital,validate
from pipeline.stage05_hospital.validate import validate_profile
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
