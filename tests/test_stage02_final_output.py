import gzip,tempfile,unittest
from pathlib import Path
from pipeline.stage02_commute.final_output import write_demand_data,validate_demand_data
from pipeline.stage02_commute.routing import RoutedNodeODRecord,Stage2RoutedNodeOD
from tests.test_stage02_routing import demand
class FinalOutputTests(unittest.TestCase):
 def routed(self):
  rs=(RoutedNodeODRecord('a1','a1',2,'SUCCESS',0.,0.,0),RoutedNodeODRecord('a1','b1',1,'SUCCESS',100.,20.,1),RoutedNodeODRecord('a2','b1',2,'SUCCESS',100.,20.,1),RoutedNodeODRecord('b1','b1',1,'SUCCESS',0.,0.,0))
  return Stage2RoutedNodeOD((),rs,'n','o','c',{}, {}, {})
 def test_deterministic_gzip_links_and_totals(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'a.gz';b=Path(d)/'b.gz';ha,pa=write_demand_data(demand(),self.routed(),a);hb,pb=write_demand_data(demand(),self.routed(),b)
   self.assertEqual((ha,pa),(hb,pb));self.assertEqual(gzip.open(a,'rt').read(),gzip.open(b,'rt').read())
 def test_unknown_pop_link_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   _,p=write_demand_data(demand(),self.routed(),Path(d)/'a.gz');p['points'][0]['popIds']=['missing']
   with self.assertRaisesRegex(ValueError,'POP_LINK'):validate_demand_data(p,demand(),self.routed())
 def test_population_groups_link_both_residence_and_job_points(self):
  with tempfile.TemporaryDirectory() as d:
   _,p=write_demand_data(demand(),self.routed(),Path(d)/'a.gz')
   points={point['id']:point for point in p['points']}
   for pop in p['pops']:
    self.assertIn(pop['id'],points[pop['residenceId']]['popIds'])
    self.assertIn(pop['id'],points[pop['jobId']]['popIds'])
   same_location=[pop for pop in p['pops'] if pop['residenceId']==pop['jobId']]
   for pop in same_location:
    self.assertEqual(points[pop['residenceId']]['popIds'].count(pop['id']),1)
 def test_missing_residence_link_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   _,p=write_demand_data(demand(),self.routed(),Path(d)/'a.gz')
   pop=next(item for item in p['pops'] if item['residenceId'] != item['jobId'])
   residence=next(point for point in p['points'] if point['id']==pop['residenceId'])
   residence['popIds'].remove(pop['id'])
   with self.assertRaisesRegex(ValueError,'MISSING_RESIDENCE_POP_LINK'):
    validate_demand_data(p,demand(),self.routed())
 def test_group_sharding_is_same_location_deterministic_and_capped(self):
  def routed(flow):
   record=RoutedNodeODRecord('a1','b1',flow,'SUCCESS',100.,20.,1)
   return Stage2RoutedNodeOD((),(record,),'n','o','c',{}, {}, {})
  with tempfile.TemporaryDirectory() as d:
   for flow,expected in ((200,[200]),(201,[201]),(400,[400]),(401,[400,1]),(1601,[400,400,400,400,1])):
    _,payload=write_demand_data(demand(),routed(flow),Path(d)/f'{flow}.gz',max_group_size=400)
    self.assertEqual([item['size'] for item in payload['pops']],expected)
    self.assertEqual({item['residenceId'] for item in payload['pops']},{'a1'})
    self.assertEqual({item['jobId'] for item in payload['pops']},{'b1'})
    points={point['id']:point for point in payload['points']}
    self.assertEqual(points['a1']['popIds'],[item['id'] for item in payload['pops']])
    self.assertEqual(points['b1']['popIds'],[item['id'] for item in payload['pops']])
    self.assertEqual(sum(item['size'] for item in payload['pops']),flow)
    self.assertEqual(len(payload['points']),len(demand().nodes))
  with self.assertRaisesRegex(ValueError,'GROUP_MAX'):
   write_demand_data(demand(),routed(1),Path('/tmp/invalid-group.gz'),max_group_size=401)
