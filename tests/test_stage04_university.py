import copy,json,unittest
from pathlib import Path
from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage04_university.merge import merge_university,validate_payload
from pipeline.stage04_university.enrollment import validate_enrollment_record
from pipeline.stage04_university.university import convert_student_demand,distribute_origins,reconcile_enrollment,university_layer,validate_campus
from pipeline.stage04_university.validate import validate_profile
ROOT=Path(__file__).parents[1]
def profile(city): return json.loads((ROOT/'cities'/city/'university.json').read_text())
def campus(cid,mode,**extra): return {"institution_id":"I","campus_id":cid,"physical_location":[127.0,37.0],"allocation_mode":mode,"provenance_status":"fixture",**extra}
def base(): return {"points":[{"id":"N1","popIds":[]},{"id":"N2","popIds":[]}],"populations":[]}
class Stage04Tests(unittest.TestCase):
 def test_profiles_pass(self): self.assertEqual(validate_profile(profile('SEL'),'SEL')['status'],'PASS');self.assertEqual(validate_profile(profile('TAE'),'TAE')['status'],'PASS')
 def test_physical_campus_and_duplicate_rejection(self):
  validate_campus(campus('A','OFFICIAL_CAMPUS_VALUE',verified_enrollment=10))
  with self.assertRaises(ValueError): reconcile_enrollment([campus('A','OFFICIAL_CAMPUS_VALUE',verified_enrollment=1),campus('A','OFFICIAL_CAMPUS_VALUE',verified_enrollment=1)])
 def test_enrollment_receipt_contract(self):
  validate_enrollment_record({'campus_id':'A','source_id':'official','enrollment_period':'2025','value':1,'unit':'students','verification_status':'VERIFIED','source_class':'OFFICIAL'})
  with self.assertRaises(ValueError): validate_enrollment_record({'campus_id':'A'})
 def test_official_and_excluded_allocation(self):
  self.assertEqual(reconcile_enrollment([campus('A','OFFICIAL_CAMPUS_VALUE',verified_enrollment=7)]),{'A':7})
  self.assertEqual(reconcile_enrollment([campus('A','EXCLUDED_UNVERIFIED')]),{'A':0})
 def test_approved_equal_and_ratio_proxy(self):
  equal=[campus('A','APPROVED_EQUAL_SPLIT',approved_proxy=True,institution_enrollment=5),campus('B','APPROVED_EQUAL_SPLIT',approved_proxy=True,institution_enrollment=5)]
  ratio=[campus('A','APPROVED_HISTORICAL_RATIO',approved_proxy=True,institution_enrollment=10,approved_ratio=1),campus('B','APPROVED_HISTORICAL_RATIO',approved_proxy=True,institution_enrollment=10,approved_ratio=3)]
  self.assertEqual(sum(reconcile_enrollment(equal).values()),5);self.assertEqual(reconcile_enrollment(ratio),{'A':3,'B':7})
 def test_unapproved_proxy_never_silent_split(self):
  with self.assertRaises(ValueError): reconcile_enrollment([campus('A','APPROVED_EQUAL_SPLIT',institution_enrollment=2),campus('B','APPROVED_EQUAL_SPLIT',institution_enrollment=2)])
 def test_080_conversion_and_origin_conservation(self):
  self.assertEqual(convert_student_demand({'A':5}),{'A':4});self.assertEqual(sum(distribute_origins(7,{'N1':2,'N2':1}).values()),7)
 def test_route_parser_reuse(self): self.assertEqual(parse_route_response({'routes':[{'distance':1,'duration':2}]}),{'drivingDistance':1.0,'drivingSeconds':2.0})
 def test_layer_merge_and_duplicate_rejection(self):
  layer=university_layer([{'id':'UNI'}],[{'origin_id':'N1','destination_id':'UNI','size':3,'drivingDistance':1.0,'drivingSeconds':2.0}],{'N1','N2'}); before=base();saved=copy.deepcopy(before);merged=merge_university(before,layer)
  self.assertEqual(before,saved);self.assertEqual(sum(p['size'] for p in merged['populations']),3);self.assertEqual(validate_payload(merged),[])
  layer['points'][0]['id']='N1';
  with self.assertRaises(ValueError): merge_university(base(),layer)
 def test_synthetic_end_to_end(self):
  campuses=[campus('A','OFFICIAL_CAMPUS_VALUE',verified_enrollment=3),campus('B','OFFICIAL_CAMPUS_VALUE',verified_enrollment=2)]
  demand=convert_student_demand(reconcile_enrollment(campuses));routes=[]
  for destination,total in demand.items():
   for origin,size in distribute_origins(total,{'N1':1,'N2':1}).items():
    if size: routes.append({'origin_id':origin,'destination_id':destination,'size':size,'drivingDistance':2.0,'drivingSeconds':1.0})
  layer=university_layer([{'id':'A'},{'id':'B'}],routes,{'N1','N2'}); merged=merge_university(base(),layer)
  self.assertEqual((sum(demand.values()),sum(p['size'] for p in layer['populations']),sum(p['size'] for p in merged['populations'])),(4,4,4));self.assertEqual(validate_payload(merged),[])
