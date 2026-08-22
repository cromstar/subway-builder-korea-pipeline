import unittest
from pathlib import Path
from unittest.mock import patch
from pipeline.stage02_commute.handoffs import run_b2,run_b3,run_b4,run_b5
class HandoffTests(unittest.TestCase):
 def test_b2_and_b3_delegate_without_core_duplication(self):
  with patch('pipeline.stage02_commute.handoffs.build_normalized_sources',return_value='normalized') as b2:
   self.assertEqual(run_b2(grid_demand_records=(),zones=(),od_records=(),sgis_metrics={},od_metrics={},receipts=()),'normalized');b2.assert_called_once()
  with patch('pipeline.stage02_commute.handoffs.balance_zone_demand',return_value='balanced') as b3:
   self.assertEqual(run_b3('normalized',{'production':{}}),'balanced');b3.assert_called_once_with('normalized',{'production':{}})
 def test_b4_and_b5_delegate_in_order(self):
  with patch('pipeline.stage02_commute.handoffs.build_demand_nodes',return_value='nodes') as b4:
   self.assertEqual(run_b4('balanced','companion',{'p':1}),'nodes');b4.assert_called_once_with('balanced','companion',{'p':1})
  nodes=type('N',(),{'nodes':'node-set'})()
  with patch('pipeline.stage02_commute.handoffs.decompose_node_od',return_value='pairs') as decomp,patch('pipeline.stage02_commute.handoffs.route_node_od',return_value='routed') as route:
   self.assertEqual(run_b5(nodes,type('B',(),{'integer_od':'od'})(),'cfg',Path('/tmp/checkpoint'),'controlled'),'routed')
   decomp.assert_called_once_with(nodes,'od');route.assert_called_once_with('pairs','node-set','cfg',Path('/tmp/checkpoint'),'controlled')
