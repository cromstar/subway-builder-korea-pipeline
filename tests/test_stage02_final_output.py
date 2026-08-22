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
