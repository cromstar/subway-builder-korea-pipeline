import copy
import json
import unittest
from pathlib import Path

from pipeline.stage02_commute.balancing import Stage2PolicyError, balance_zone_demand, normalize_marginals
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
