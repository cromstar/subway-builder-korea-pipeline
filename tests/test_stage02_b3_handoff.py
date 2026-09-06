import tempfile
import unittest
from pathlib import Path

from pipeline.stage02_commute.b3_handoff import load_b3_integer_od_handoff, write_b3_integer_od_handoff
from pipeline.stage02_commute.balancing import Stage2BalancedZoneDemand


def _balanced():
    return Stage2BalancedZoneDemand(
        {"A": 3, "B": 2}, {"A": 2, "B": 3},
        {("A", "A"): 1.4, ("A", "B"): 1.6, ("B", "A"): 0.6, ("B", "B"): 1.4},
        {("A", "A"): 1, ("A", "B"): 2, ("B", "A"): 1, ("B", "B"): 1},
        ("A", "B"), (), (), {"transport_support": {}}, {"converged": True}, {"source": "fixture"}, {"stage1": "fixture"}, 10, (),
    )


class B3IntegerODHandoffTests(unittest.TestCase):
    def test_roundtrip_is_deterministic_and_preserves_exact_marginals(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "b3_integer_od.json"
            first = write_b3_integer_od_handoff(_balanced(), path)
            second = write_b3_integer_od_handoff(_balanced(), path)
            loaded = load_b3_integer_od_handoff(path, expected_sha256=second.sha256)
        self.assertEqual(first.sha256, second.sha256)
        self.assertEqual(loaded.origin_zone_ids, ("A", "B"))
        self.assertEqual(loaded.destination_zone_ids, ("A", "B"))
        self.assertEqual(loaded.integer_od, _balanced().integer_od)
        self.assertEqual({zone: sum(flow for (origin, _), flow in loaded.integer_od.items() if origin == zone) for zone in loaded.origin_zone_ids}, _balanced().resident_marginals)
        self.assertEqual({zone: sum(flow for (_, destination), flow in loaded.integer_od.items() if destination == zone) for zone in loaded.destination_zone_ids}, _balanced().job_marginals)

    def test_hash_and_malformed_handoff_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "b3_integer_od.json"
            output = write_b3_integer_od_handoff(_balanced(), path)
            with self.assertRaisesRegex(ValueError, "SHA256"):
                load_b3_integer_od_handoff(path, expected_sha256="0" * 64)
            path.write_text('{"schema":"bad"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "UNSUPPORTED"):
                load_b3_integer_od_handoff(path)
