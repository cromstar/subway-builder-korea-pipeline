import copy,json,unittest
from pathlib import Path
from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage04_university.merge import merge_university,validate_payload
from pipeline.stage04_university.enrollment import validate_enrollment_record
from pipeline.stage04_university.university import convert_student_demand,distribute_origins,reconcile_enrollment,university_layer,validate_campus
from pipeline.stage04_university.validate import validate_profile
from pipeline.stage04_university.production import Campus,merge_university_layer,repair_university_display_contract,validate_stage4_payload,_read_checkpoint,_write_checkpoint
from pipeline.stage03_terminal.transport_hub import largest_remainder
ROOT=Path(__file__).parents[1]
def profile(city): return json.loads((ROOT/'cities'/city/'university.json').read_text())
def campus(cid,mode,**extra): return {"institution_id":"I","campus_id":cid,"physical_location":[127.0,37.0],"allocation_mode":mode,"provenance_status":"fixture",**extra}
def base(): return {"points":[{"id":"N1","popIds":[]},{"id":"N2","popIds":[]}],"populations":[]}
class Stage04Tests(unittest.TestCase):
 def test_profiles_pass(self):
  self.assertEqual(validate_profile(profile('SEL'),'SEL')['status'],'PASS');self.assertEqual(validate_profile(profile('TAE'),'TAE')['status'],'PASS')
  kwj=profile('KWJ'); self.assertEqual(validate_profile(kwj,'KWJ')['status'],'PASS')
  self.assertEqual((len(kwj['campuses']),kwj['expected_enrollment_total'],kwj['expected_stage4_flow']),(23,93350,74680))
  self.assertFalse({'KWJ-CNU-CT','KWJ-CNU-HS','KWJ-KOPO-GJ2'} & {row['campus_id'] for row in kwj['campuses']})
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
 def test_production_global_integerization_and_additive_links(self):
  receipts=dict(source_file='fixture.xlsx',source_sha256='0'*64,source_period='2026',selected_metric='active',leave_of_absence_excluded=True,human_policy=None)
  campuses={"A":Campus("A","I","A",127,37,"fixture",3,**receipts),"B":Campus("B","I","B",127.1,37.1,"fixture",2,**receipts)}
  self.assertEqual(largest_remainder({k:v.exact_demand() for k,v in campuses.items()}),{"A":2,"B":2})
  payload={"points":[{"id":"N1","location":[126,36],"residents":10,"jobs":0,"popIds":[]}],"pops":[{"id":"base","size":10,"residenceId":"N1","jobId":"N1"}]}
  payload["points"][0]["popIds"].append("base")
  saved=copy.deepcopy(payload)
  rows=[{"campus_id":"A","origin_id":"N1","flow":2,"routing_status":"SUCCESS","drivingDistance":1,"drivingSeconds":1},{"campus_id":"B","origin_id":"N1","flow":2,"routing_status":"SUCCESS","drivingDistance":1,"drivingSeconds":1}]
  merged=merge_university_layer(payload,campuses,rows,max_group_size=2)
  self.assertEqual(sum(p['size'] for p in merged['pops'] if p.get('stage')=='UNIVERSITY_SPECIAL_DEMAND'),4)
  self.assertEqual(merged['points'][1]['jobs']+merged['points'][2]['jobs'],4); self.assertEqual(payload,saved); validate_stage4_payload(merged,max_group_size=2)
 def test_checkpoint_write_is_atomic_without_shared_fixed_temp_name(self):
  import tempfile
  with tempfile.TemporaryDirectory() as directory:
   path=Path(directory)/'routing_checkpoint.json'
   _write_checkpoint(path,{'B':{'key':'B'},'A':{'key':'A'}})
   self.assertEqual(_read_checkpoint(path),{'A':{'key':'A'},'B':{'key':'B'}})
   self.assertFalse((Path(directory)/'routing_checkpoint.tmp').exists())
 def test_display_repair_uses_established_uni_identity_without_route_change(self):
  payload={"points":[{"id":"N1","location":[126,36],"residents":1,"jobs":0,"popIds":["legacy"]},{"id":"STAGE4_UNIVERSITY_A","location":[127,37],"residents":0,"jobs":1,"popIds":["legacy"]}],"pops":[{"id":"legacy","size":1,"residenceId":"N1","jobId":"STAGE4_UNIVERSITY_A","drivingDistance":2,"drivingSeconds":1,"stage":"UNIVERSITY_SPECIAL_DEMAND","campusId":"A"}]}
  repaired=repair_university_display_contract(payload)
  self.assertEqual(repaired['pops'][0]['jobId'],'UNI_A'); self.assertTrue(repaired['pops'][0]['id'].startswith('UNI_A__UORIGIN_'))
  self.assertEqual(repaired['pops'][0]['drivingDistance'],2); self.assertEqual(repaired['points'][1]['jobs'],1)
