import json
import copy
from pathlib import Path
import unittest

from pipeline.stage02_commute.core import (coalesce_nodes, disaggregate_pair, filter_internal_flows, integerize_supported, ipf_balance, largest_remainder, parse_route_response, require_marginals, validate_base_demand, validate_zone_mapping)
from pipeline.stage02_commute.validate import validate_commute_profile, validate_production_profile

ROOT = Path(__file__).parents[1]
def profile(city): return json.loads((ROOT / "cities" / city / "commute.json").read_text())

class Stage02Tests(unittest.TestCase):
    def test_2a_profiles_and_marginals_pass(self):
        for city in ("SEL", "TAE"): self.assertEqual(validate_commute_profile(profile(city), city)["status"], "PASS")
        require_marginals({"a": 2}, {"a": 2})
    def test_2b_largest_remainder_conserves(self): self.assertEqual(sum(largest_remainder(7, {"a": 1, "b": 2}).values()), 7)
    def test_2c_coalescing_conserves_and_respects_budget(self):
        result=coalesce_nodes([{"merge_key":"a","residents":1,"jobs":2},{"merge_key":"a","residents":2,"jobs":1},{"merge_key":"b","residents":1,"jobs":0}],2)
        self.assertEqual((len(result),sum(node["residents"] for node in result),sum(node["jobs"] for node in result)),(2,4,3))
    def test_2d_zone_mapping_rejects_mismatch(self):
        with self.assertRaises(ValueError): require_marginals({"a": 1}, {"b": 1})
        validate_zone_mapping([{"id":"n","zone":"a"}], {"a"})
        with self.assertRaises(ValueError): validate_zone_mapping([{"id":"n","zone":"x"}], {"a"})
    def test_2e_internal_only_filter(self):
        rows=[{"origin_zone":"a","destination_zone":"b"},{"origin_zone":"a","destination_zone":"x"}]
        self.assertEqual(filter_internal_flows(rows, {"a","b"}), [rows[0]])
    def test_2f_ipf_preserves_marginals(self):
        result=ipf_balance({("a","a"):1, ("a","b"):1, ("b","a"):1, ("b","b"):1},{"a":2,"b":2},{"a":3,"b":1})
        self.assertAlmostEqual(sum(v for (o,_),v in result.items() if o=="a"),2)
        self.assertAlmostEqual(sum(v for (_,d),v in result.items() if d=="a"),3)
    def test_2g_integerization_preserves_exact_marginals(self):
        result=integerize_supported({("a","a"):1.5,("a","b"):0.5,("b","a"):0.5,("b","b"):1.5},{"a":2,"b":2},{"a":2,"b":2})
        self.assertEqual(sum(result.values()),4)
        self.assertEqual(sum(v for (o,_),v in result.items() if o=="a"),2)
    def test_integerization_uses_existing_fractional_support_for_exact_residuals(self):
        flows = {("a", "a"): 0.4, ("a", "b"): 0.6, ("b", "a"): 0.6, ("b", "b"): 0.4}
        result = integerize_supported(flows, {"a": 1, "b": 1}, {"a": 1, "b": 1})
        self.assertEqual(set(result), set(flows))
        self.assertEqual(sum(result.values()), 2)
        self.assertEqual(sum(value for (origin, _), value in result.items() if origin == "a"), 1)
        self.assertEqual(sum(value for (_, destination), value in result.items() if destination == "a"), 1)
    def test_2h_disaggregation_conserves_pair(self): self.assertEqual(sum(disaggregate_pair(5,{"o1":1,"o2":1},{"d1":2,"d2":1}).values()),5)
    def test_2i_route_parser_and_failure(self):
        self.assertEqual(parse_route_response({"routes":[{"distance":3,"duration":4}]}),{"drivingDistance":3.0,"drivingSeconds":4.0})
        with self.assertRaises(ValueError): parse_route_response({"routes":[]})
    def test_2j_assembly_detects_orphans(self):
        valid={"points":[{"id":"a","residenceId":"a","jobId":"a","popIds":["p"],"drivingDistance":1,"drivingSeconds":1}],"populations":[{"id":"p"}]}
        self.assertEqual(validate_base_demand(valid),[])
        valid["points"][0]["jobId"]="x"; self.assertTrue(validate_base_demand(valid))
    def test_portability_and_secret_fields_fail(self):
        data=profile("SEL"); data["routing"]["profile_reference"]="/home/tedws/route"; self.assertEqual(validate_commute_profile(data,"SEL")["status"],"FAIL")
        data=profile("TAE"); data["api_key"]="not-printed"; self.assertEqual(validate_commute_profile(data,"TAE")["status"],"FAIL")
    def test_bsn_structural_support_profile_is_read_only_production_ready(self):
        value = profile("BSN")
        self.assertEqual(validate_commute_profile(value, "BSN")["status"], "PASS")
        self.assertEqual(validate_production_profile(value, ROOT, "BSN")["status"], "PASS")
        production = value["production"]
        self.assertEqual(production["structural_zero_policy"]["policy_type"], "MINIMAL_COMPONENT_BRIDGE")
        self.assertEqual(production["hall_support_policy"]["policy_type"], "MINIMAL_HALL_SUPPORT_REPAIR")
        self.assertEqual(production["structural_zero_policy"]["pseudocount"], 1e-12)
        self.assertEqual(production["hall_support_policy"]["pseudocount"], 1e-12)
    def test_bsn_missing_hall_receipt_fails_final_profile_validation(self):
        value = copy.deepcopy(profile("BSN"))
        del value["production"]["hall_support_policy"]["repair_receipt"]
        result = validate_production_profile(value, ROOT, "BSN")
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("Hall repair" in error for error in result["errors"]))
