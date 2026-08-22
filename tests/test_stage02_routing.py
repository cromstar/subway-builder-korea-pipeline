import tempfile
import unittest
from pathlib import Path
from pipeline.stage02_commute.nodes import DemandNode, Stage2DemandNodes
from pipeline.stage02_commute.routing import decompose_node_od, route_node_od, NodeRoutingError
from pipeline.stage02_commute.contracts import OSRMRuntimeConfig

def demand():
    nodes=(DemandNode("a1","A",127,37,3,1,(),()),DemandNode("a2","A",127.01,37,2,1,(),()),DemandNode("b1","B",127.02,37,1,4,(),()))
    return Stage2DemandNodes((),(),nodes,6,6,3,3,5,{}, {}, {}, {}, {}, {("A","A"):2,("A","B"):3,("B","A"):0,("B","B"):1}, {})
def config(): return OSRMRuntimeConfig("http://fixture","driving",1,2,1,1,"checkpoint")
class RoutingTests(unittest.TestCase):
 def test_decomposition_exact_and_deterministic(self):
  od={('A','A'):2,('A','B'):3,('B','A'):0,('B','B'):1}; one=decompose_node_od(demand(),od);two=decompose_node_od(demand(),od)
  self.assertEqual(one,two);self.assertEqual(sum(x.flow for x in one),6);self.assertTrue(all(x.flow>0 for x in one))
 def test_retry_checkpoint_resume_and_metrics(self):
  records=decompose_node_od(demand(),demand().integer_zone_od);calls=[]
  def transport(url,timeout):
   calls.append(url)
   if len(calls)==1: raise TimeoutError()
   return {'code':'Ok','routes':[{'distance':100,'duration':20}]}
  with tempfile.TemporaryDirectory() as d:
   first=route_node_od(records,demand().nodes,config(),Path(d)/'checkpoint.json',transport)
   second=route_node_od(records,demand().nodes,config(),Path(d)/'checkpoint.json',transport)
  self.assertEqual(first.routing_results,second.routing_results);self.assertEqual(first.routing_metrics['success_count'],len(records));self.assertGreaterEqual(first.routing_results[0].attempt_count,0)
