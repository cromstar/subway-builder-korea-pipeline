import copy
import json
import unittest
from pathlib import Path

from pipeline.stage02_commute.balancing import Stage2PolicyError, balance_zone_demand, normalize_marginals
from pipeline.stage02_commute.balancing import (
    analyze_support_components,
    analyze_transport_support_feasibility,
    repair_minimal_component_bridge,
    repair_minimal_hall_support,
    STRUCTURAL_SUPPORT_PSEUDOCOUNT,
)
from pipeline.stage02_commute.core import ipf_balance
from pipeline.stage02_commute.sources import GridDemandRecord, NormalizedODRecord, Stage2NormalizedSources


ROOT = Path(__file__).resolve().parents[1]


def profile(city="TAE"):
    value = json.loads((ROOT / "cities" / city / "commute.json").read_text())
    value["production"] = copy.deepcopy(value["production"])
    value["production"]["normalization_policy"] = {"policy_type": "FIXED_TARGETS", "resident_total_target": 10, "job_total_target": 10}
    value["production"]["point_budget"] = 5
    value["production"]["zero_marginal_overrides"] = {"JOB": "JOB_ONLY_ZERO_ORIGIN", "OFF": "INACTIVE_ZERO_MARGINAL"}
    return value


def normalized(records=None):
    return Stage2NormalizedSources(
        grid_demand_records=(
            GridDemandRecord("g2", "JOB", 0, 4, 1, 1, ("g2",)),
            GridDemandRecord("g1", "ACTIVE", 8, 6, 0, 0, ("g1",)),
            GridDemandRecord("g3", "OFF", 0, 0, 2, 2, ("g3",)),
        ), zone_records=(),
        od_records=tuple(records or (
            NormalizedODRecord("a", "a", 5, True, "ACTIVE", "ACTIVE", "INTERNAL_INTERNAL"),
            NormalizedODRecord("a", "j", 5, False, "ACTIVE", "JOB", "INTERNAL_INTERNAL"),
            NormalizedODRecord("a", "x", 90, False, "ACTIVE", "X", "INTERNAL_EXTERNAL"),
            NormalizedODRecord("x", "a", 5, False, "X", "ACTIVE", "EXTERNAL_INTERNAL"),
        )), source_metrics={"fixture": True}, source_provenance={"fixture": {"hash": "h"}},
    )


class Stage2BalancingTests(unittest.TestCase):

    def test_connected_transport_support_can_still_be_hall_infeasible(self):
        seed = {("A", "A"): 1.0, ("B", "A"): 1.0, ("B", "B"): 1.0}
        rows, columns = {"A": 8, "B": 1}, {"A": 2, "B": 7}
        self.assertEqual(len(analyze_support_components(seed, rows, columns, rows)), 1)
        analysis = analyze_transport_support_feasibility(seed, rows, columns, rows)
        self.assertFalse(analysis["FEASIBLE"])
        self.assertEqual(analysis["MAXIMUM_FEASIBLE_FLOW"], 3)
        self.assertEqual(analysis["DEFICIENCY"], 6)
        certificate = analysis["CERTIFICATES"][0]
        self.assertEqual(certificate["SIDE"], "ORIGIN")
        self.assertEqual(certificate["ZONE_IDS"], ("A",))
        self.assertEqual(certificate["REACHABLE_COUNTERPART_ZONE_IDS"], ("A",))

    def test_minimal_hall_repair_uses_adjacent_zero_cell_and_preserves_inputs(self):
        from shapely.geometry import box
        seed = {("A", "A"): 1.0, ("B", "A"): 1.0, ("B", "B"): 1.0}
        rows, columns = {"A": 8, "B": 1}, {"A": 2, "B": 7}
        original_rows, original_columns, original_seed = dict(rows), dict(columns), dict(seed)
        repaired, receipts, iterations, after = repair_minimal_hall_support(
            seed, rows, columns, {"A": box(0, 0, 1, 1), "B": box(1, 0, 2, 1)}, rows
        )
        self.assertTrue(after["FEASIBLE"])
        self.assertEqual(len(receipts), 1)
        self.assertEqual(repaired[("A", "B")], 1e-12)
        self.assertEqual(receipts[0]["GEOMETRIC_RELATION"], "TOUCHES")
        self.assertEqual(receipts[0]["POLICY"], "MINIMAL_HALL_SUPPORT_REPAIR")
        self.assertEqual(receipts[0]["SYNTHETIC_SUPPORT"], "YES")
        self.assertEqual(receipts[0]["OBSERVED_KTDB_FLOW"], "NO")
        self.assertEqual(iterations[0]["REMAINING_DEFICIENCY"], 0)
        self.assertEqual(rows, original_rows); self.assertEqual(columns, original_columns)
        self.assertTrue(all(repaired[key] == value for key, value in original_seed.items()))

    def test_hall_repair_centroid_fallback_and_zone_id_tie_break_are_deterministic(self):
        from shapely.geometry import box
        seed = {("A", "A"): 1.0, ("B", "A"): 1.0, ("B", "B"): 1.0, ("C", "C"): 1.0}
        rows = {"A": 8, "B": 1, "C": 1}; columns = {"A": 2, "B": 4, "C": 4}
        geometry = {"A": box(0, 0, 1, 1), "B": box(3, 0, 4, 1), "C": box(-3, 0, -2, 1)}
        _, first, _, after = repair_minimal_hall_support(seed, rows, columns, geometry, rows)
        _, second, _, _ = repair_minimal_hall_support(seed, rows, columns, geometry, reversed(tuple(rows)))
        self.assertTrue(after["FEASIBLE"])
        self.assertEqual(first, second)
        self.assertEqual((first[0]["FROM_ZONE_ID"], first[0]["TO_ZONE_ID"]), ("A", "B"))
        self.assertEqual(first[0]["GEOMETRIC_RELATION"], "NEAREST_CENTROID")

    def test_hall_repair_opens_one_edge_at_a_time_and_stops_at_feasibility(self):
        from shapely.geometry import box
        seed = {("A", "A"): 1.0, ("B", "B"): 1.0, ("C", "A"): 1.0, ("C", "B"): 1.0, ("C", "C"): 1.0}
        rows = {"A": 4, "B": 4, "C": 1}; columns = {"A": 1, "B": 1, "C": 7}
        geometry = {"A": box(0, 0, 1, 1), "B": box(2, 0, 3, 1), "C": box(4, 0, 5, 1)}
        repaired, receipts, iterations, after = repair_minimal_hall_support(seed, rows, columns, geometry, rows)
        self.assertTrue(after["FEASIBLE"])
        self.assertEqual(len(receipts), len(iterations))
        self.assertEqual([row["EDGE_SEQUENCE_NUMBER"] for row in receipts], list(range(1, len(receipts) + 1)))
        self.assertTrue(all(seed.get((row["FROM_ZONE_ID"], row["TO_ZONE_ID"]), 0) == 0 for row in receipts))
        self.assertTrue(all(repaired[key] == value for key, value in seed.items()))

    def test_repaired_hall_support_allows_ipf_without_changing_marginals(self):
        from shapely.geometry import box
        seed = {("A", "A"): 1.0, ("B", "A"): 1.0, ("B", "B"): 1.0}
        rows, columns = {"A": 8, "B": 1}, {"A": 2, "B": 7}
        repaired, receipts, _, _ = repair_minimal_hall_support(
            seed, rows, columns, {"A": box(0, 0, 1, 1), "B": box(1, 0, 2, 1)}, rows
        )
        balanced, metrics = ipf_balance(repaired, rows, columns, iterations=1000, tolerance=1e-7, return_metrics=True)
        self.assertTrue(metrics["converged"])
        self.assertAlmostEqual(sum(balanced.values()), 9)
        self.assertGreater(balanced[(receipts[0]["FROM_ZONE_ID"], receipts[0]["TO_ZONE_ID"])], 0)

    def test_minimal_component_bridge_is_deterministic_and_preserves_seed(self):
        from shapely.geometry import box
        seed={('A','A'):3.0,('B','B'):2.0}; rows={'A':4,'B':1}; jobs={'A':3,'B':2}; geometry={'A':box(0,0,1,1),'B':box(1,0,2,1)}
        before=analyze_support_components(seed,rows,jobs,('A','B'))
        repaired,receipt,_,after=repair_minimal_component_bridge(seed,rows,jobs,geometry,('A','B'))
        self.assertEqual(len(before),2); self.assertEqual(len(after),1); self.assertEqual(seed[('A','A')],repaired[('A','A')])
        self.assertEqual(receipt[0]['PSEUDOCOUNT_VALUE'],STRUCTURAL_SUPPORT_PSEUDOCOUNT)
    def test_profile_policy_balances_exact_integer_marginals_and_preserves_same_zone(self):
        fixture_profile = profile(); fixture_profile["production"]["protected_pair_policy"] = {"type": "EXPLICIT_PAIRS_ONLY", "approval_status": "APPROVED"}
        result = balance_zone_demand(normalized(), fixture_profile, protected_pairs=(("ACTIVE", "JOB"),))
        self.assertEqual(result.resident_marginals, {"ACTIVE": 10, "JOB": 0, "OFF": 0})
        self.assertEqual(result.job_marginals, {"ACTIVE": 6, "JOB": 4, "OFF": 0})
        self.assertEqual(sum(result.integer_od.values()), 10)
        self.assertEqual(result.integer_od[("ACTIVE", "ACTIVE")], 6)
        self.assertEqual(result.integer_od[("ACTIVE", "JOB")], 4)
        self.assertEqual(result.policy_metrics["external_flow"]["retained_flow"], 10)
        self.assertEqual(result.policy_metrics["external_flow"]["excluded_flow"], 95)
        self.assertEqual(result.excluded_zones, ("OFF",)); self.assertIn(("ACTIVE", "JOB"), result.protected_pairs)
        self.assertTrue(result.balance_metrics["integer_row_exact"]); self.assertTrue(result.balance_metrics["integer_column_exact"])

    def test_balancing_is_deterministic_and_no_city_branching(self):
        first = balance_zone_demand(normalized(), profile())
        second = balance_zone_demand(normalized(list(reversed(normalized().od_records))), profile())
        self.assertEqual(first.integer_od, second.integer_od)
        source = (ROOT / "pipeline" / "stage02_commute" / "balancing.py").read_text()
        self.assertNotIn('city == "SEL"', source); self.assertNotIn('city == "TAE"', source)

    def test_declared_normalization_modes_are_explicit_and_fail_closed(self):
        residents = {"a": 8, "b": 2}; jobs = {"a": 3, "b": 2}
        normalized_residents, normalized_jobs = normalize_marginals(
            residents, jobs, {"policy_type": "EMPLOYMENT_TOTAL_AS_COMMON_TARGET"}
        )
        self.assertEqual(sum(normalized_residents.values()), 5)
        self.assertEqual(sum(normalized_jobs.values()), 5)
        self.assertEqual(normalized_residents, {"a": 4, "b": 1})
        self.assertEqual(normalized_jobs, jobs)
        with self.assertRaisesRegex(Stage2PolicyError, "PRESERVE_SOURCE_TOTALS_REQUIRES_EQUAL_MARGINAL_TOTALS"):
            normalize_marginals(residents, jobs, {"policy_type": "PRESERVE_SOURCE_TOTALS"})
        preserved_residents, preserved_jobs = normalize_marginals(
            {"a": 3, "b": 2}, jobs, {"policy_type": "PRESERVE_SOURCE_TOTALS"}
        )
        self.assertEqual(preserved_residents, {"a": 3, "b": 2})
        self.assertEqual(preserved_jobs, jobs)

    def test_zero_marginal_policy_and_feasibility_fail_closed(self):
        bad = normalized((NormalizedODRecord("a", "a", 1, True, "ACTIVE", "ACTIVE", "INTERNAL_INTERNAL"),))
        with self.assertRaisesRegex(Stage2PolicyError, "UNSUPPORTED_POSITIVE_DESTINATION"):
            balance_zone_demand(bad, profile())
        sel = profile("SEL")
        with self.assertRaisesRegex(Stage2PolicyError, "MISSING_PROTECTED_PAIR_POLICY_INPUT"):
            balance_zone_demand(normalized(), sel)

    def test_sel_tae_approved_targets_and_stage1_point_handoff_remain_profile_driven(self):
        sel = json.loads((ROOT / "cities" / "SEL" / "commute.json").read_text())["production"]
        tae = json.loads((ROOT / "cities" / "TAE" / "commute.json").read_text())["production"]
        self.assertEqual((sel["normalization_policy"]["resident_total_target"], sel["normalization_policy"]["job_total_target"], sel["point_budget"]), (9854918, 9854918, 15000))
        self.assertEqual((tae["normalization_policy"]["resident_total_target"], tae["normalization_policy"]["job_total_target"], tae["point_budget"]), (1095792, 1095792, 5000))
        self.assertEqual(tae["external_flow_policy"]["policy_type"], "INTERNAL_INTERNAL_ONLY")
        self.assertFalse(tae["external_flow_policy"]["represent_external_gateway"])
        self.assertFalse(tae["external_flow_policy"]["redistribute_external_flow"])
