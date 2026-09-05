import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

import fiona
from shapely.geometry import LineString, box, shape

from pipeline.stage01_base_map.building_quality_refinement import (
    HIGH, MEDIUM, LOW, RefinementPolicy, centerline_metrics, classify_road,
    overlap_metrics, classify_overlap, classify_tiny, classify_multi,
    canonical_pair, write_review_layer, extract_decision_ids, tiny_road_signal,
)


class QualityRefinementTests(unittest.TestCase):
    def test_centerline_crossing(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, 5), (11, 5)]))
        self.assertEqual(m['CENTERLINE_INTERSECTION_LENGTH_M'], 10)
        self.assertEqual(m['BUILDING_CROSSES_CENTERLINE'], 'YES')
        self.assertEqual(classify_road(m)[0], HIGH)

    def test_mere_buffer_overlap_not_actionable(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, -1), (11, -1)]))
        self.assertEqual(classify_road(m)[0], LOW)

    def test_boundary_touch_has_zero_interior_length(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, 0), (11, 0)]))
        self.assertEqual(m['CENTERLINE_INTERSECTION_LENGTH_M'], 0)
        self.assertEqual(classify_road(m)[0], LOW)

    def test_road_ending_inside_is_not_full_traversal(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, 5), (8, 5)]))
        self.assertEqual(m['BUILDING_CROSSES_CENTERLINE'], 'NO')
        self.assertEqual(classify_road(m)[0], MEDIUM)

    def test_grazing_crossing_lacks_clearance(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, .1), (11, .1)]))
        self.assertEqual(classify_road(m)[0], LOW)

    def test_small_scale_tiny_centerline_not_lost(self):
        m = centerline_metrics(box(0, 0, 2, 2), LineString([(-1, 1), (3, 1)]))
        self.assertEqual(classify_road(m)[0], LOW)
        self.assertTrue(tiny_road_signal(m))
        self.assertEqual(classify_tiny(4, tiny_centerline=tiny_road_signal(m))[0], HIGH)
        self.assertEqual(classify_multi(['ROAD_INTRUSION', 'TINY_BUILDING'], LOW, LOW, HIGH, tiny_centerline=True), HIGH)

    def test_near_duplicate(self):
        m = overlap_metrics(box(0, 0, 10, 10), box(.1, .1, 10.1, 10.1))
        self.assertEqual(classify_overlap(m)[:2], ('NEAR_DUPLICATE', HIGH))

    def test_containment_comparable_area(self):
        m = overlap_metrics(box(0, 0, 10, 10), box(1, 1, 9, 9))
        self.assertEqual(classify_overlap(m)[:2], ('CONTAINMENT', HIGH))

    def test_small_nested_annex_deferred(self):
        m = overlap_metrics(box(0, 0, 10, 10), box(4, 4, 5, 5))
        self.assertEqual(classify_overlap(m)[:2], ('CONTAINMENT', LOW))

    def test_major_conflict(self):
        m = overlap_metrics(box(0, 0, 10, 10), box(4, 0, 14, 10))
        self.assertEqual(classify_overlap(m)[:2], ('MAJOR_CONFLICT', MEDIUM))

    def test_minor_overlap(self):
        m = overlap_metrics(box(0, 0, 10, 10), box(9, 0, 19, 10))
        self.assertEqual(classify_overlap(m)[:2], ('MINOR_OVERLAP', LOW))

    def test_tiny_alone_deferred(self):
        self.assertEqual(classify_tiny(.01), (LOW, ['TINY']))

    def test_tiny_meaningful_road(self):
        c, signals = classify_tiny(4, MEDIUM)
        self.assertEqual(c, HIGH)
        self.assertEqual(signals, ['MEANINGFUL_ROAD_CENTERLINE', 'TINY'])

    def test_tiny_strong_overlap(self):
        self.assertEqual(classify_tiny(4, LOW, HIGH)[0], HIGH)
        self.assertEqual(classify_tiny(4, LOW, MEDIUM)[0], MEDIUM)

    def test_tiny_scope_not_expanded(self):
        self.assertEqual(classify_tiny(10, HIGH, HIGH), (LOW, []))

    def test_multi_issue_high_ranking(self):
        self.assertEqual(classify_multi(['ROAD_INTRUSION', 'TINY_BUILDING'], MEDIUM, LOW, HIGH), HIGH)
        self.assertEqual(classify_multi(['BUILDING_OVERLAP', 'TINY_BUILDING'], LOW, HIGH, HIGH), HIGH)
        self.assertEqual(classify_multi(['ROAD_INTRUSION', 'TINY_BUILDING'], LOW, LOW, LOW), LOW)

    def test_pair_ordering(self):
        self.assertEqual(canonical_pair('b', 'a'), canonical_pair('a', 'b'))
        with self.assertRaises(ValueError): canonical_pair('a', 'a')

    def test_reduction_deterministic(self):
        rows = [(sid, overlap_metrics(box(0, 0, 10, 10), box(x, 0, x+10, 10))) for sid, x in [('c', 9), ('b', .1), ('a', 4)]]
        def classify(rows):
            return sorted((sid, classify_overlap(m)[:2]) for sid, m in rows)
        self.assertEqual(classify(rows), classify(reversed(rows)))
        self.assertEqual(sum(classify_overlap(m)[1] != LOW for _, m in rows), 2)

    def test_configurable_no_city_branch(self):
        m = centerline_metrics(box(0, 0, 10, 10), LineString([(-1, 5), (11, 5)]))
        self.assertEqual(classify_road(m, RefinementPolicy(road_high_length_m=20))[0], MEDIUM)
        with self.assertRaises(ValueError): RefinementPolicy(road_high_length_m=float('nan'))

    def test_geopackage_stable_ids_geometry_crs_and_indexes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'review.gpkg'; original = box(128, 35, 128.001, 35.001)
            fields = {'STABLE_ID': 'str', 'ACTIONABLE_CLASS': 'str'}
            for layer in ('buildings_all', 'road_blocking_actionable'):
                self.assertEqual(write_review_layer(path, layer, fields, [(original, {'STABLE_ID': 'public:one', 'ACTIONABLE_CLASS': HIGH})]), 1)
                with fiona.open(path, layer=layer) as source:
                    self.assertEqual(str(source.crs), 'EPSG:4326')
                    feature = next(iter(source))
                    self.assertEqual(feature['properties']['STABLE_ID'], 'public:one')
                    self.assertTrue(shape(feature['geometry']).equals_exact(original, 0))
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute(f'SELECT COUNT(*) FROM rtree_{layer}_geom').fetchone()[0], 1)

    def test_empty_geopackage_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'review.gpkg'
            self.assertEqual(write_review_layer(path, 'tiny_actionable', {'STABLE_ID': 'str'}, []), 0)
            with fiona.open(path, layer='tiny_actionable') as f: self.assertEqual(len(f), 0)

    def test_decisions_sorted_unique_and_no_repair_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'a.csv';b=root/'b.csv';out=root/'ids.txt'
            a.write_text('STABLE_ID,DECISION\nz,REMOVE\na,REMOVE\nr,REPAIR_REQUIRED\nk,KEEP\n')
            b.write_text('STABLE_ID,DECISION\nz,REMOVE\n')
            self.assertEqual(extract_decision_ids([b,a],out), 2)
            self.assertEqual(out.read_text(), 'a\nz\n')

    def test_conflicting_decisions_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'a.csv';out=root/'ids.txt'
            a.write_text('STABLE_ID,DECISION\na,REMOVE\na,KEEP\n')
            with self.assertRaises(ValueError): extract_decision_ids([a],out)
            self.assertFalse(out.exists())


if __name__ == '__main__': unittest.main()
