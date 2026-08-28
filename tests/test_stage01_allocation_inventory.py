import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from pipeline.stage01_base_map.allocation_inventory import AllocationPreparationContext, AllocationUsageFeature, apply_inventory_exclusions, prepare_allocation_inventory, validate_allocation_inventory
from pipeline.stage01_base_map.buildings import SourceReceipt, normalize_osm_buildings, normalize_public_buildings
from pipeline.stage01_base_map.foundations import TAE_LEGACY_FOUNDATION_POLICY
from pipeline.stage01_base_map.height import SEL_FIXED_10M_HEIGHT_POLICY, TAE_RC2_HEIGHT_POLICY
from pipeline.stage01_base_map.matching import TAE_RC2_LEGACY_POLICY, merge_building_sources
from pipeline.stage01_base_map.orchestrate import build_subset
from pipeline.stage01_base_map.strategies import BuildingStrategy


def box(left, bottom, right, top):
    return {"type": "Polygon", "coordinates": [[[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]]}


class MetricOps:
    def area(self, geometry):
        points = geometry["coordinates"][0]
        return abs(sum(points[i][0] * points[i + 1][1] - points[i + 1][0] * points[i][1] for i in range(len(points) - 1))) / 2

    def metric_area(self, geometry): return self.area(geometry)

    def point_on_surface(self, geometry):
        points = geometry["coordinates"][0]
        return ((min(x for x, _ in points) + max(x for x, _ in points)) / 2, (min(y for _, y in points) + max(y for _, y in points)) / 2)

    def metric_point_on_surface(self, geometry): return self.point_on_surface(geometry)

    def covers_point(self, geometry, point):
        points = geometry["coordinates"][0]
        return min(x for x, _ in points) <= point[0] <= max(x for x, _ in points) and min(y for _, y in points) <= point[1] <= max(y for _, y in points)

    def candidate_indices(self, geometry, candidates): return range(len(candidates))
    def intersection_area(self, left, right): return min(self.area(left), self.area(right))
    def nearest_indices(self, geometry, candidates, maximum_distance_m): return ()
    def union(self, geometries): return geometries[0]
    def geometry_key(self, geometry): return json.dumps(geometry, sort_keys=True)


OPS = MetricOps()
OSM = SourceReceipt("OSM_PBF", "OSM", "EPSG:4326")
PUBLIC = SourceReceipt("PUBLIC_BUILDINGS", "PUBLIC", "EPSG:4326")
BBOX = (-100, -100, 100, 100)


def osm(identifier, geometry, **props):
    return normalize_osm_buildings([{"id": identifier, "properties": {"building": "yes", **props}, "geometry": geometry}], source=OSM, bbox=BBOX).records[0]


def public(identifier, geometry, **props):
    return normalize_public_buildings([{"id": identifier, "properties": {"A0": identifier, "A1": identifier, **props}, "geometry": geometry}], source=PUBLIC, bbox=BBOX).records[0]


class AllocationInventoryTests(unittest.TestCase):
    def test_actual_format_osm_primary_inventory_retains_legacy_inputs_without_fake_booleans(self):
        merged = merge_building_sources(strategy="OSM_PRIMARY", public_records=None, osm_records=[osm("w1", box(0, 0, 10, 10), building="apartments")], geometry_ops=OPS).records
        usage = AllocationUsageFeature(box(-1, -1, 11, 11), {"osm_type": "way", "osm_id": "1", "primary_class": "residential", "usage_classes": "residential", "area_m2": 100, "building": "apartments"})
        context = AllocationPreparationContext((usage,))
        first = prepare_allocation_inventory(records=merged, strategy="OSM_PRIMARY", geometry_ops=OPS, context=context)
        second = prepare_allocation_inventory(records=merged, strategy="OSM_PRIMARY", geometry_ops=OPS, context=context)
        record = first.records[0]
        self.assertEqual((record.footprint_area_m2, record.strategy_data["usage_primary_class"], record.strategy_data["usage_match_source"], first.semantic_signature == second.semantic_signature), (100.0, "residential", "explicit_building", True))
        self.assertFalse(any(key in record.strategy_data for key in ("allocation_eligible", "residential_suitable", "workplace_suitable")))
        self.assertEqual(validate_allocation_inventory(first)["status"], "PASS")

    def test_actual_format_public_primary_inventory_preserves_repaired_tae_fields(self):
        merged = merge_building_sources(strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", public_records=[public("p1", box(0, 0, 10, 10), A8="01000", A26="3")], osm_records=[osm("w1", box(0, 0, 10, 10), amenity="school")], geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY).records
        context = AllocationPreparationContext((AllocationUsageFeature(box(-1, -1, 11, 11), {"amenity": "school"}),))
        inventory = prepare_allocation_inventory(records=merged, strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", geometry_ops=OPS, context=context)
        data = inventory.records[0].strategy_data
        self.assertEqual((inventory.records[0].footprint_area_m2, data["allocation_eligible"], data["residential_suitable"], data["workplace_suitable"], data["contextual_workplace_repair"], data["classification_repair_policy"]), (100.0, True, True, True, True, "OSM_FACILITY_OR_WORK_LANDUSE_POINT_WITHIN_REPAIR"))
        self.assertEqual(validate_allocation_inventory(inventory)["status"], "PASS")

    def test_strategy_specific_validation_rejects_public_missing_exact_eligibility(self):
        merged = merge_building_sources(strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", public_records=[public("p1", box(0, 0, 10, 10), A8="01000", A26="3")], osm_records=[], geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY).records
        inventory = prepare_allocation_inventory(records=merged, strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", geometry_ops=OPS, context=AllocationPreparationContext())
        bad_data = dict(inventory.records[0].strategy_data); bad_data.pop("allocation_eligible")
        bad = replace(inventory, records=(replace(inventory.records[0], strategy_data=bad_data),))
        self.assertEqual(validate_allocation_inventory(bad)["error"], "INVALID_PUBLIC_PRIMARY_ALLOCATION_FIELDS")

    def test_creator_exclusion_removes_same_identity_from_inventory_renderer_and_foundation(self):
        merged = merge_building_sources(strategy="OSM_PRIMARY", public_records=None, osm_records=[osm("w1", box(0, 0, 10, 10))], geometry_ops=OPS).records
        usage = AllocationUsageFeature(box(-1, -1, 11, 11), {"primary_class": "unclassified", "usage_classes": "unclassified", "area_m2": 100})
        with tempfile.TemporaryDirectory() as directory:
            exclusion = Path(directory) / "exclude.json"; exclusion.write_text(json.dumps({"stable_ids": [merged[0].merged_id]}), encoding="utf-8")
            subset = build_subset(merged_buildings=merged, height_policy=SEL_FIXED_10M_HEIGHT_POLICY, foundation_policy=TAE_LEGACY_FOUNDATION_POLICY, road_features=(), water_features=(), park_features=(), label_features=(), building_exclusion=exclusion, allocation_strategy="OSM_PRIMARY", allocation_geometry_ops=OPS, allocation_context=AllocationPreparationContext((usage,)))
            self.assertEqual((len(subset.allocation_inventory.records), len(subset.buildings), len(subset.foundations)), (0, 0, 0))

    def test_inventory_exclusion_is_deterministic(self):
        merged = merge_building_sources(strategy="OSM_PRIMARY", public_records=None, osm_records=[osm("w2", box(20, 0, 30, 10)), osm("w1", box(0, 0, 10, 10))], geometry_ops=OPS).records
        context = AllocationPreparationContext((AllocationUsageFeature(box(-1, -1, 31, 11), {"primary_class": "unclassified", "usage_classes": "unclassified", "area_m2": 100}),))
        inventory = prepare_allocation_inventory(records=merged, strategy="OSM_PRIMARY", geometry_ops=OPS, context=context)
        retained = apply_inventory_exclusions(inventory, [inventory.records[0].building_id])
        self.assertEqual(([item.building_id for item in retained.records], retained.metrics["excluded_count"]), ([inventory.records[1].building_id], 1))
