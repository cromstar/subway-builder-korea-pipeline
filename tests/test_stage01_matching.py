import unittest

from pipeline.stage01_base_map.buildings import SourceReceipt, normalize_osm_buildings, normalize_public_buildings
from pipeline.stage01_base_map.matching import TAE_RC2_LEGACY_POLICY, matching_policy_from_config, merge_building_sources, merge_public_primary_partitioned
from pipeline.stage01_base_map.strategies import BuildingStrategy


def box(left, bottom, right, top):
    return {"type": "Polygon", "coordinates": [[[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]]}


class RectangleOps:
    """Small synthetic geometry adapter; production uses a legacy-compatible spatial adapter."""
    @staticmethod
    def bounds(geometry):
        points = geometry["coordinates"][0]
        return min(point[0] for point in points), min(point[1] for point in points), max(point[0] for point in points), max(point[1] for point in points)

    def candidate_indices(self, geometry, candidates):
        a = self.bounds(geometry)
        return [index for index, candidate in enumerate(candidates) if self._intersects(a, self.bounds(candidate))]

    def area(self, geometry):
        left, bottom, right, top = self.bounds(geometry)
        return (right - left) * (top - bottom)

    def intersection_area(self, left, right):
        a, b = self.bounds(left), self.bounds(right)
        width, height = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
        return max(0.0, width) * max(0.0, height)

    def point_on_surface(self, geometry):
        left, bottom, right, top = self.bounds(geometry)
        return ((left + right) / 2, (bottom + top) / 2)

    def covers_point(self, geometry, point):
        left, bottom, right, top = self.bounds(geometry)
        return left <= point[0] <= right and bottom <= point[1] <= top

    def nearest_indices(self, geometry, candidates, maximum_distance_m):
        a = self.bounds(geometry)
        values = []
        for index, candidate in enumerate(candidates):
            b = self.bounds(candidate)
            dx, dy = max(b[0] - a[2], a[0] - b[2], 0), max(b[1] - a[3], a[1] - b[3], 0)
            distance = (dx * dx + dy * dy) ** .5
            if distance <= maximum_distance_m:
                values.append((index, distance))
        return values

    def union(self, geometries):
        left = min(self.bounds(item)[0] for item in geometries); bottom = min(self.bounds(item)[1] for item in geometries)
        right = max(self.bounds(item)[2] for item in geometries); top = max(self.bounds(item)[3] for item in geometries)
        return box(left, bottom, right, top)

    def geometry_key(self, geometry):
        return repr(self.bounds(geometry))

    @staticmethod
    def _intersects(a, b):
        return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


OPS = RectangleOps()
SOURCE_OSM = SourceReceipt("OSM_PBF", "OSM", "EPSG:4326")
SOURCE_PUBLIC = SourceReceipt("PUBLIC_BUILDINGS", "PUBLIC", "EPSG:4326")
BBOX = (-100.0, -100.0, 100.0, 100.0)


def osm(identifier, geometry, **tags):
    properties = {"building": "yes", **tags}
    return normalize_osm_buildings([{"id": identifier, "properties": properties, "geometry": geometry}], source=SOURCE_OSM, bbox=BBOX).records[0]


def public(identifier, geometry, integrated=None, **fields):
    properties = {"A0": identifier, **fields}
    if integrated is not None:
        properties["A1"] = integrated
    return normalize_public_buildings([{"id": identifier, "properties": properties, "geometry": geometry}], source=SOURCE_PUBLIC, bbox=BBOX).records[0]


class Stage1MatchingTests(unittest.TestCase):
    def test_typed_approved_policy_is_generic_matcher_input(self):
        policy = matching_policy_from_config({
            "schema_version": "stage01-building-matching-policy/v1", "policy_id": "CITY_CONSERVATIVE_V1",
            "status": "USER_APPROVED", "policy_type": "BUILDING_MATCHING", "selection": "CONSERVATIVE",
            "source_strategy": "PUBLIC_PRIMARY_OSM_SUPPLEMENT", "iou_minimum": .20,
            "minimum_coverage_minimum": .60, "containment_coverage_minimum": .30,
            "nearest_edge_distance_maximum_m": .5, "geometry_precedence": "PUBLIC", "evidence_audit": "audit/city"})
        result = merge_building_sources(strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", public_records=[public("p", box(0, 0, 10, 10), "P")], osm_records=[osm("o", box(0, 0, 10, 10))], geometry_ops=OPS, policy=policy)
        self.assertEqual((policy.iou_minimum, policy.minimum_coverage_minimum, policy.containment_coverage_minimum, policy.nearest_edge_distance_maximum_m, result.metrics["policy_id"]), (.20, .60, .30, .5, "CITY_CONSERVATIVE_V1"))

    def test_typed_policy_fails_closed_on_unapproved_or_invalid_strategy(self):
        data = {"schema_version": "stage01-building-matching-policy/v1", "policy_id": "X", "status": "USER_APPROVED", "policy_type": "BUILDING_MATCHING", "selection": "X", "source_strategy": "PUBLIC_PRIMARY_OSM_SUPPLEMENT", "iou_minimum": .2, "minimum_coverage_minimum": .6, "containment_coverage_minimum": .3, "nearest_edge_distance_maximum_m": .5, "geometry_precedence": "PUBLIC", "evidence_audit": "audit/x"}
        data["status"] = "PENDING"
        with self.assertRaisesRegex(ValueError, "UNAPPROVED"):
            matching_policy_from_config(data)
        data["status"] = "USER_APPROVED"; data["source_strategy"] = "OSM_PRIMARY"
        with self.assertRaisesRegex(ValueError, "MISMATCH"):
            matching_policy_from_config(data)
    def merge(self, public_records, osm_records):
        return merge_building_sources(strategy=BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT, public_records=public_records, osm_records=osm_records, geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY)

    def partitioned(self, public_records, osm_records):
        return merge_public_primary_partitioned(public_records=public_records, osm_records=osm_records, geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY)

    def test_partitioned_composition_matches_full_reference(self):
        public_records = [
            public("p2", box(0, 0, 11, 10), "B", A16="5", A8="PUBLIC"),
            public("p1", box(0, 0, 10, 10), "A", A16="10", A8="PUBLIC"),
            public("p3", box(30, 30, 32, 32), "C"),
        ]
        osm_records = [
            osm("o3", box(50, 50, 51, 51), name="unmatched"),
            osm("o1", box(1, 1, 9, 9), name="winner"),
            osm("o2", box(10.5, 0, 12, 2)),
        ]
        reference = self.merge(public_records, osm_records)
        bounded = self.partitioned(iter(public_records), iter(osm_records))
        self.assertEqual([item.as_dict() for item in bounded.records], [item.as_dict() for item in reference.records])
        self.assertEqual([item.__dict__ for item in bounded.audits], [item.__dict__ for item in reference.audits])
        self.assertEqual(bounded.metrics, reference.metrics)

    def test_partitioned_composition_consumes_osm_iteratively(self):
        seen = []
        def source():
            for identifier in ("o1", "o2"):
                seen.append(identifier)
                yield osm(identifier, box(10 if identifier == "o1" else 20, 0, 11 if identifier == "o1" else 21, 1))
        result = self.partitioned([public("p1", box(0, 0, 1, 1), "A")], source())
        self.assertEqual(seen, ["o1", "o2"])
        self.assertEqual(result.metrics["osm_input_count"], 2)

    def test_one_to_one_match_uses_legacy_intersection_policy(self):
        result = self.merge([public("p1", box(0, 0, 10, 10), "A", A16="10", A26="3", A8="public")], [osm("o1", box(0, 0, 10, 10), name="OSM name")])
        record = result.records[0]
        self.assertEqual((record.match_classification, record.geometry_source, record.raw_name), ("MATCHED_ONE_TO_ONE", "PUBLIC", "OSM name"))
        self.assertEqual(result.metrics["matched_pair_count"], 1)

    def test_public_only_and_osm_only_are_retained(self):
        result = self.merge([public("p1", box(0, 0, 2, 2), "A")], [osm("o1", box(10, 10, 12, 12))])
        self.assertEqual([record.match_classification for record in result.records], ["OSM_ONLY", "PUBLIC_ONLY"])
        self.assertEqual((result.metrics["public_only_count"], result.metrics["osm_only_count"]), (1, 1))

    def test_one_public_to_many_osm_is_explicit(self):
        result = self.merge([public("p1", box(0, 0, 10, 10), "A")], [osm("o1", box(0, 0, 4, 4)), osm("o2", box(6, 6, 9, 9))])
        record = result.records[0]
        self.assertEqual((record.match_classification, record.osm_source_ids, result.metrics["one_to_many_count"]), ("MATCHED_ONE_PUBLIC_TO_MANY_OSM", ("o1", "o2"), 1))

    def test_many_public_to_one_osm_uses_legacy_deterministic_winner_and_audit(self):
        result = self.merge([public("p2", box(0, 0, 11, 10), "B"), public("p1", box(0, 0, 10, 10), "A")], [osm("o1", box(1, 1, 9, 9))])
        matched = [record for record in result.records if record.match_classification != "PUBLIC_ONLY"][0]
        self.assertEqual(matched.public_source_ids, ("p1",))
        self.assertEqual(result.audits[0].classification, "AMBIGUOUS")
        self.assertEqual(result.metrics["many_to_one_count"], 1)

    def test_nearest_edge_fallback_is_legacy_one_meter_rule(self):
        result = self.merge([public("p1", box(0, 0, 2, 2), "A")], [osm("o1", box(2.5, 0, 4, 2))])
        self.assertEqual((result.records[0].match_rule, result.metrics["nearest_edge_matches"]), ("NEAREST_EDGE_1M", 1))

    def test_geometry_and_raw_attribute_precedence(self):
        result = self.merge([public("p1", box(0, 0, 10, 10), "A", A16="33", A26="11", A8="PUBLIC_TYPE", A24="Public")], [osm("o1", box(1, 1, 2, 2), height="99", **{"building:levels": "33", "name": "OSM"})])
        record = result.records[0]
        self.assertEqual((record.geometry, record.raw_height, record.raw_levels, record.raw_building_type, record.raw_name), (box(0, 0, 10, 10), "33", "11", "PUBLIC_TYPE", "OSM"))

    def test_public_integrated_id_dissolve_and_geometry_dedup_are_deterministic(self):
        result = self.merge([public("p2", box(0, 0, 1, 1), "A", A16="2"), public("p1", box(1, 0, 2, 1), "A", A16="4"), public("p3", box(0, 0, 2, 1), "B")], [])
        self.assertEqual((len(result.records), result.records[0].public_source_ids, result.records[0].raw_height, result.metrics["public_geometry_deduplicated"]), (1, ("p1", "p2"), "4", 1))

    def test_lineage_and_osm_supplement_preservation(self):
        result = self.merge([public("p1", box(0, 0, 1, 1), "A")], [osm("o1", box(5, 5, 6, 6), name="supplement")])
        supplement = [record for record in result.records if record.match_classification == "OSM_ONLY"][0]
        self.assertEqual((supplement.match_rule, supplement.lineage["primary_source"], supplement.raw_source_attributes["osm"][0]["name"]), ("OSM_NONOVERLAPPING_SUPPLEMENT", "OSM", "supplement"))

    def test_output_order_and_ids_are_stable(self):
        public_records = [public("p2", box(5, 5, 6, 6), "B"), public("p1", box(0, 0, 1, 1), "A")]
        osm_records = [osm("o2", box(20, 20, 21, 21)), osm("o1", box(10, 10, 11, 11))]
        one, two = self.merge(public_records, osm_records), self.merge(reversed(public_records), reversed(osm_records))
        self.assertEqual([record.as_dict() for record in one.records], [record.as_dict() for record in two.records])
        self.assertEqual(len({record.merged_id for record in one.records}), len(one.records))

    def test_osm_primary_bypasses_cross_source_matching(self):
        result = merge_building_sources(strategy=BuildingStrategy.OSM_PRIMARY, public_records=[public("p1", box(0, 0, 1, 1), "A")], osm_records=[osm("o1", box(0, 0, 1, 1))], geometry_ops=OPS)
        self.assertEqual((result.metrics["cross_source_matching"], result.records[0].match_classification), ("BYPASSED", "OSM_ONLY"))

    def test_public_primary_requires_both_sets_not_none(self):
        with self.assertRaisesRegex(ValueError, "requires both"):
            merge_building_sources(strategy=BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT, public_records=None, osm_records=[], geometry_ops=OPS)
        with self.assertRaisesRegex(ValueError, "requires both"):
            merge_building_sources(strategy=BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT, public_records=[], osm_records=None, geometry_ops=OPS)
        with self.assertRaisesRegex(ValueError, "explicit approved"):
            merge_building_sources(strategy=BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT, public_records=[], osm_records=[], geometry_ops=OPS)
