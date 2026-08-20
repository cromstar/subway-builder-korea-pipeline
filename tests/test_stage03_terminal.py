import copy, json, unittest
from pathlib import Path

from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage03_terminal.airport import airport_layer, convert_activity, distribute_origins, require_supported_hub, split_terminals, validate_activity
from pipeline.stage03_terminal.merge import merge_airport_additive, validate_airport_layer, validate_payload
from pipeline.stage03_terminal.validate import validate_terminal_profile

ROOT=Path(__file__).parents[1]
def profile(city): return json.loads((ROOT/'cities'/city/'terminal.json').read_text())
def base(): return {"points":[{"id":"N1","popIds":[]},{"id":"N2","popIds":[]}],"populations":[]}
def layer(): return airport_layer([{"id":"AIR_TEST"}],[{"origin_id":"N1","destination_id":"AIR_TEST","size":3,"drivingDistance":100.0,"drivingSeconds":20.0}],{"N1","N2"})

class Stage03TerminalTests(unittest.TestCase):
    def test_profiles_pass(self):
        self.assertEqual(validate_terminal_profile(profile('SEL'),'SEL')['status'],'PASS')
        self.assertEqual(validate_terminal_profile(profile('TAE'),'TAE')['status'],'PASS')
    def test_activity_and_conversion(self):
        activity={"hub_type":"airport","airport_id":"A","terminal_id":"T","source_id":"fixture","source_period":"2025","activity_type":"passengers","activity_value":7300,"activity_unit":"annual","provenance_status":"fixture"}
        validate_activity(activity); self.assertEqual(convert_activity(activity,{"activity_divisor":730,"numerator":1,"denominator":1}),10)
    def test_split_and_origin_distribution_conserve_deterministically(self):
        self.assertEqual(split_terminals(5,{"A":1,"B":1}),{"A":3,"B":2})
        self.assertEqual(sum(distribute_origins(7,{"N1":2,"N2":1}).values()),7)
    def test_route_parser_is_reused(self): self.assertEqual(parse_route_response({"routes":[{"distance":1,"duration":2}]}),{"drivingDistance":1.0,"drivingSeconds":2.0})
    def test_airport_layer_and_stage2_merge_preserve_base(self):
        before=base(); original=copy.deepcopy(before); additive=layer(); merged=merge_airport_additive(before,additive)
        self.assertEqual(before,original); self.assertEqual(sum(p['size'] for p in additive['populations']),3)
        self.assertEqual(sum(p['size'] for p in merged['populations']),3); self.assertEqual(validate_payload(merged),[])
        self.assertIn(additive['populations'][0]['id'],next(p for p in merged['points'] if p['id']=='N1')['popIds'])
    def test_synthetic_airport_end_to_end(self):
        activity={"hub_type":"airport","airport_id":"A","terminal_id":"ALL","source_id":"fixture","source_period":"2025","activity_type":"passengers","activity_value":2920,"activity_unit":"annual","provenance_status":"fixture"}
        demand=convert_activity(activity,{"activity_divisor":730,"numerator":1,"denominator":1})
        terminals=split_terminals(demand,{"AIR_DOM":1,"AIR_INT":1})
        origins={terminal:distribute_origins(size,{"N1":1,"N2":1}) for terminal,size in terminals.items()}
        routed=[{"origin_id":origin,"destination_id":terminal,"size":size,"drivingDistance":10.0,"drivingSeconds":2.0} for terminal,allocations in origins.items() for origin,size in allocations.items() if size]
        additive=airport_layer([{"id":"AIR_DOM"},{"id":"AIR_INT"}],routed,{"N1","N2"})
        merged=merge_airport_additive(base(),additive)
        self.assertEqual((demand,sum(p["size"] for p in additive["populations"]),len(merged["populations"])),(4,4,4))
        self.assertEqual(validate_payload(merged),[])
    def test_duplicate_identifier_fails(self):
        additive=layer(); duplicate=copy.deepcopy(additive); duplicate['points'][0]['id']='N1'
        with self.assertRaises(ValueError): merge_airport_additive(base(),duplicate)
    def test_invalid_airport_link_fails(self):
        additive=layer(); additive['populations'][0]['residenceId']='MISSING'
        self.assertTrue(validate_airport_layer(additive,{'N1','N2'}))
    def test_non_airport_types_are_not_implemented(self):
        for kind in ('railway','bus','ferry'):
            with self.assertRaises(NotImplementedError): require_supported_hub(kind)
    def test_profile_rejects_non_airport_type(self):
        data=profile('SEL'); data['implemented_types']=['airport','railway']
        self.assertEqual(validate_terminal_profile(data,'SEL')['status'],'FAIL')
