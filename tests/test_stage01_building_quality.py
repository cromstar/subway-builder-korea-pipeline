import tempfile
import unittest
from pathlib import Path

from shapely.geometry import box

from pipeline.stage01_base_map.building_quality import (
    area_bucket, issue_membership, iter_overlap_pairs, merge_removal_receipts,
    nearest_building, road_intrusion_metrics, source_category, source_stratification,
)


class BuildingQualityTests(unittest.TestCase):
    def test_road_intrusion_candidate(self):
        value = road_intrusion_metrics(box(0, 0, 10, 10), box(5, -1, 15, 11))
        self.assertEqual((value["road_intersection_area_m2"], value["road_intrusion_ratio"]), (50, .5))

    def test_nonintersecting_road_not_flagged(self):
        self.assertIsNone(road_intrusion_metrics(box(0, 0, 1, 1), box(2, 2, 3, 3)))

    def test_overlap_pair_once_and_containment(self):
        pairs = list(iter_overlap_pairs([("a", box(0, 0, 10, 10), {}), ("b", box(1, 1, 2, 2), {})]))
        self.assertEqual(len(pairs), 1); self.assertEqual(pairs[0]["overlap_ratio_min"], 1)

    def test_nonoverlap_absent(self):
        self.assertEqual(list(iter_overlap_pairs([("a", box(0, 0, 1, 1), {}), ("b", box(2, 2, 3, 3), {})])), [])

    def test_tiny_area_buckets(self):
        self.assertEqual([area_bucket(v) for v in (1, 5, 10, 20, 30, 40, 60, 100)], ["LT_5", "5_10", "10_20", "20_30", "30_40", "40_60", "60_100", "GE_100"])

    def test_source_stratification(self):
        self.assertEqual(source_stratification([("TINY", "public:x"), ("TINY", "osm:y")]), {"TINY": {"OSM_SUPPLEMENT": 1, "PUBLIC_PRIMARY": 1}})

    def test_multi_issue_classification(self):
        self.assertEqual(issue_membership(road_ids=["a"], overlap_ids=["a", "b"], tiny_ids=["a"])["a"], ("BUILDING_OVERLAP", "ROAD_INTRUSION", "TINY_BUILDING"))

    def test_stable_source_classification(self):
        self.assertEqual((source_category("public:a"), source_category("osm:b"), source_category("x")), ("PUBLIC_PRIMARY", "OSM_SUPPLEMENT", "OTHER"))

    def test_nearest_is_deterministic(self):
        self.assertEqual(nearest_building("a", box(0, 0, 1, 1), [("b", box(2, 0, 3, 1)), ("c", box(2, 0, 3, 1))]), ("b", 1))

    def test_deterministic_receipt_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); a = root / "a"; b = root / "b"; out = root / "out"
            a.write_text("z\na\n"); b.write_text("a\nb\n")
            self.assertEqual(merge_removal_receipts([a, b], out), 3); self.assertEqual(out.read_text(), "a\nb\nz\n")
