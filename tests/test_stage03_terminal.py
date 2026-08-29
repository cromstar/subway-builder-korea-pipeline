import copy, gzip, json, tempfile, unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from pipeline.stage02_commute.core import parse_route_response
from pipeline.stage03_terminal.airport import airport_layer, convert_activity, distribute_origins, require_supported_hub, split_terminals, validate_activity
from pipeline.stage03_terminal.merge import merge_airport_additive, validate_airport_layer, validate_payload
from pipeline.stage03_terminal.validate import validate_terminal_profile
from pipeline.stage03_terminal.validate import validate_transport_hub_profile
from pipeline.stage03_terminal.transport_hub import ActivityReceipt, Stage3Error, allocate_origins, facilities_from_profile, largest_remainder, load_profile, merge_transport_hub_layer, payload_sha256, resident_weights, validate_merged_payload, verify_receipt_files
from pipeline.stage03_terminal.production import run_transport_hub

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
    def test_generic_transport_hub_profile_and_additive_merge(self):
        data=load_profile(ROOT/'cities'/'KWJ'/'transport_hub.json',city_code='KWJ')
        self.assertEqual(validate_transport_hub_profile(data,'KWJ')['status'],'PASS')
        facilities=facilities_from_profile(data); verify_receipt_files(facilities,ROOT/'audit'/'kwj_stage3_transport_source_audit_20260829')
        capacities=largest_remainder({x.facility_id:x.capacity() for x in facilities})
        self.assertEqual((sum(capacities.values()),capacities['KWJ_BUS_YUSQUARE']), (22670,6455))
        self.assertEqual(len(facilities),8)
        self.assertTrue(set(data['deferred_facility_ids']).isdisjoint({x.facility_id for x in facilities}))
        airport=next(x for x in facilities if x.facility_id=='KWJ_AIR_GWANGJU')
        self.assertEqual((str(airport.longitude),str(airport.latitude)),('126.81082371666668','35.13986881666667'))
        tiny={"points":[{"id":"R1","location":[126.8,35.1],"residents":2,"jobs":1,"popIds":["base"]},{"id":"R2","location":[126.9,35.2],"residents":1,"jobs":1,"popIds":["base"]}],"pops":[{"id":"base","size":1,"residenceId":"R1","jobId":"R2","drivingDistance":1,"drivingSeconds":1}]}
        one={facilities[0].facility_id:facilities[0]}; alloc=allocate_origins({facilities[0].facility_id:3},resident_weights(tiny))
        routed=[{"facility_id":facilities[0].facility_id,"origin_id":origin,"flow":flow,"routing_status":"SUCCESS","drivingDistance":10,"drivingSeconds":2} for origin,flow in alloc[facilities[0].facility_id].items()]
        merged=merge_transport_hub_layer(tiny,one,routed,max_group_size=2); validate_merged_payload(merged,max_group_size=2)
        self.assertEqual(sum(x['size'] for x in merged['pops']),4)
        self.assertEqual(tiny['pops'][0]['id'],'base')
        destination=next(x for x in merged['points'] if x['id']==facilities[0].destination_point_id())
        incoming=[x for x in merged['pops'] if x['jobId']==destination['id']]
        self.assertEqual(destination['jobs'],3)
        self.assertEqual({x['id'] for x in incoming},set(destination['popIds']))
        self.assertTrue(destination['id'].startswith('AIR_'))

    def test_bidirectional_receipt_is_halved_exactly_once(self):
        receipt=ActivityReceipt('fixture',None,None,'daily','BOARDINGS_PLUS_ALIGHTINGS','BIDIRECTIONAL',12909,1,True)
        self.assertEqual(receipt.capacity(),Decimal('6454.5'))
        data=load_profile(ROOT/'cities'/'KWJ'/'transport_hub.json')
        data['facilities'][0]['receipts'][0]['divide_by_2']=False
        self.assertEqual(validate_transport_hub_profile(data,'KWJ')['status'],'FAIL')

    def test_largest_remainder_and_origin_allocation_are_stable(self):
        self.assertEqual(largest_remainder({'B':Decimal('1.5'),'A':Decimal('1.5')}),{'A':2,'B':1})
        capacity={'H':7}; weights={'R2':1,'R1':2}
        self.assertEqual(allocate_origins(capacity,weights),allocate_origins(capacity,dict(reversed(list(weights.items())))))

    def test_special_destination_contracts_fail_closed(self):
        data=load_profile(ROOT/'cities'/'KWJ'/'transport_hub.json'); facility=facilities_from_profile(data)[0]
        tiny={"points":[{"id":"R1","location":[126.8,35.1],"residents":1,"jobs":0,"popIds":[]}],"pops":[]}
        merged=merge_transport_hub_layer(tiny,{facility.facility_id:facility},[{"facility_id":facility.facility_id,"origin_id":"R1","flow":2,"routing_status":"SUCCESS","drivingDistance":10,"drivingSeconds":2}],max_group_size=2)
        destination=next(point for point in merged['points'] if point['id']==facility.destination_point_id())
        self.assertTrue(destination['id'].startswith('AIR_'))
        broken=copy.deepcopy(merged); next(point for point in broken['points'] if point['id']==destination['id'])['jobs']=1
        with self.assertRaisesRegex(Stage3Error,'STAGE3_DESTINATION_JOBS_MISMATCH'): validate_merged_payload(broken,max_group_size=2)
        broken=copy.deepcopy(merged); pop=next(pop for pop in broken['pops'] if pop.get('stage'))
        next(point for point in broken['points'] if point['id']==pop['residenceId'])['popIds'].remove(pop['id'])
        with self.assertRaisesRegex(Stage3Error,'MISSING_ENDPOINT_POP_LINK'): validate_merged_payload(broken,max_group_size=2)
        broken=copy.deepcopy(merged); next(point for point in broken['points'] if point['id']==pop['jobId'])['popIds'].remove(pop['id'])
        with self.assertRaisesRegex(Stage3Error,'MISSING_ENDPOINT_POP_LINK'): validate_merged_payload(broken,max_group_size=2)

    def test_transport_hub_merge_is_deterministic_and_group_capped(self):
        data=load_profile(ROOT/'cities'/'KWJ'/'transport_hub.json'); facility=facilities_from_profile(data)[0]
        tiny={"points":[{"id":"R2","location":[126.9,35.2],"residents":1,"jobs":0,"popIds":[]},{"id":"R1","location":[126.8,35.1],"residents":1,"jobs":0,"popIds":[]}],"pops":[]}
        routes=[{"facility_id":facility.facility_id,"origin_id":"R2","flow":3,"routing_status":"SUCCESS","drivingDistance":10,"drivingSeconds":2},{"facility_id":facility.facility_id,"origin_id":"R1","flow":3,"routing_status":"SUCCESS","drivingDistance":10,"drivingSeconds":2}]
        first=merge_transport_hub_layer(tiny,{facility.facility_id:facility},routes,max_group_size=2)
        second=merge_transport_hub_layer(tiny,{facility.facility_id:facility},list(reversed(routes)),max_group_size=2)
        self.assertEqual(payload_sha256(first),payload_sha256(second))
        self.assertTrue(all(pop['size']<=2 for pop in first['pops']))

    def test_production_runner_routes_and_publishes_additively(self):
        payload={"points":[{"id":"R1","location":[126.8,35.1],"residents":2,"jobs":0,"popIds":["base"]},{"id":"R2","location":[126.9,35.2],"residents":1,"jobs":1,"popIds":["base"]}],"pops":[{"id":"base","size":4,"residenceId":"R1","jobId":"R2","drivingDistance":1,"drivingSeconds":1}]}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); package=root/'stage2'; (package/'data').mkdir(parents=True)
            (package/'data'/'demand_data.json.gz').write_bytes(gzip.compress(json.dumps(payload).encode(),mtime=0))
            output=root/'stage3'; checkpoint=root/'checkpoint.json'
            with patch('pipeline.stage03_terminal.production._route',return_value=(10.0,2.0)):
                result=run_transport_hub(profile_path=ROOT/'cities/KWJ/transport_hub.json',audit_source_root=ROOT/'audit/kwj_stage3_transport_source_audit_20260829',stage2_package=package,output_directory=output,endpoint='unused',checkpoint=checkpoint)
            merged=json.loads(gzip.decompress((output/'data'/'demand_data.json.gz').read_bytes()))
            self.assertEqual(result['manifest']['route_count'],16)
            self.assertEqual(result['manifest']['base_flow'],4)
            self.assertEqual(result['manifest']['stage3_flow'],22670)
            self.assertEqual(result['manifest']['final_flow'],22674)
            validate_merged_payload(merged)
