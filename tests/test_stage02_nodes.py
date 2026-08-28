import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage02_commute.balancing import Stage2BalancedZoneDemand
from pipeline.stage02_commute.contracts import Stage1OutputReference
from pipeline.stage02_commute.nodes import Stage1Building, Stage2AllocationError, _eligible_building_index, _scale_grid_values, build_demand_nodes, load_certified_stage1_buildings, load_stage1_allocation_companion
from pipeline.stage01_base_map.allocation_companion import write_allocation_companion
from pipeline.stage01_base_map.allocation_inventory import ALLOCATION_INVENTORY_SCHEMA_VERSION, AllocationInventory, LosslessAllocationBuilding, _signature
from pipeline.stage02_commute.sources import GridDemandRecord
from pipeline.stage01_base_map.foundations import TAE_LEGACY_FOUNDATION_POLICY
from pipeline.stage01_base_map.height import SEL_FIXED_10M_HEIGHT_POLICY
from pipeline.stage01_base_map.matching import MergedBuilding
from pipeline.stage01_base_map.orchestrate import build_subset


ROOT = Path(__file__).resolve().parents[1]


def balanced():
    grids = (
        GridDemandRecord("g1", "A", 6, 4, 127.0000, 37.0000, ("g1",)),
        GridDemandRecord("g2", "A", 3, 3, 127.0010, 37.0000, ("g2",)),
        GridDemandRecord("g3", "A", 1, 3, 127.0200, 37.0000, ("g3",)),
    )
    return Stage2BalancedZoneDemand({"A": 10}, {"A": 10}, {("A", "A"): 10.0}, {("A", "A"): 10}, ("A",), (), (), {}, {}, {}, {"raw_source_reprocessing": "FORBIDDEN"}, 2, grids)


def profile():
    value = json.loads((ROOT / "cities" / "TAE" / "commute.json").read_text())
    value = copy.deepcopy(value); value["production"]["point_budget"] = 2
    return value


class Stage2NodeTests(unittest.TestCase):
    def _reference(self, root, *, city="TAE", mutate=None):
        features = [
            {"type": "Feature", "properties": {"stable_id": "b-g1-res", "grid_id": "g1", "allocation_eligible": True, "residential_suitable": True, "workplace_suitable": False, "footprint_area_m2": 20, "height": 10}, "geometry": {"type": "Polygon", "coordinates": [[[127,37],[127.0001,37],[127.0001,37.0001],[127,37]]]}},
            {"type": "Feature", "properties": {"stable_id": "b-g1-job", "grid_id": "g1", "allocation_eligible": True, "residential_suitable": False, "workplace_suitable": True, "footprint_area_m2": 30, "height": 10}, "geometry": {"type": "Point", "coordinates": [127.00005,37.00005]}},
            {"type": "Feature", "properties": {"stable_id": "b-near", "allocation_eligible": True, "residential_suitable": True, "workplace_suitable": True, "footprint_area_m2": 10, "height": 10}, "geometry": {"type": "Point", "coordinates": [127.0011,37.0000]}},
        ]
        if mutate: mutate(features)
        buildings = root / "buildings.geojson"; buildings.write_text(json.dumps({"type":"FeatureCollection","features":features}), encoding="utf-8")
        records = []
        for feature in features:
            props = feature["properties"]
            geometry = feature["geometry"]
            if geometry["type"] == "Point":
                x, y = geometry["coordinates"]
                geometry = {"type":"Polygon", "coordinates":[[[x-.00001,y-.00001],[x+.00001,y-.00001],[x+.00001,y+.00001],[x-.00001,y+.00001],[x-.00001,y-.00001]]]}
            data = {"allocation_strategy_id":"TAE_RC3_PUBLIC_PRIMARY_REPAIRED_V1", "allocation_eligible":props["allocation_eligible"], "residential_suitable":props["residential_suitable"], "workplace_suitable":props["workplace_suitable"], "general_suitable":False, "excluded_structure":False, "classification":"FIXTURE", "effective_levels":1.0, "levels_source":"FIXTURE", "usable_floor_area_m2":float(props["footprint_area_m2"]), "area_abnormal_large":False, "contextual_workplace_repair":False, "repaired_workplace_suitable":props["workplace_suitable"], "classification_repair_policy":"BASELINE_CLASSIFICATION", "weight_derivation":"fixture", "grid_id":props.get("grid_id")}
            records.append(LosslessAllocationBuilding(props["stable_id"], geometry, (0.0, 0.0), "EPSG:5179", float(props["footprint_area_m2"]), {"fixture":"stage1"}, "PUBLIC_PRIMARY_OSM_SUPPLEMENT", data))
        records = tuple(sorted(records, key=lambda item:item.building_id))
        inventory = AllocationInventory(ALLOCATION_INVENTORY_SCHEMA_VERSION, "PUBLIC_PRIMARY_OSM_SUPPLEMENT", records, _signature(records), {"final_approved":True})
        artifact = write_allocation_companion(inventory, root / "layers" / "allocation_buildings.ndjson")
        manifest = root / "stage1_manifest.json"; manifest.write_text(json.dumps({"city":city, "allocation_companion":artifact.manifest_entry(relative_to=root)}), encoding="utf-8")
        return Stage1OutputReference(manifest, buildings, hashlib.sha256(buildings.read_bytes()).hexdigest(), city)

    def test_certified_stage1_feature_collection_and_failures(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); reference = self._reference(root)
            loaded = load_certified_stage1_buildings(reference)
            self.assertEqual([item.stable_id for item in loaded], ["b-g1-job", "b-g1-res", "b-near"])
            self.assertEqual(loaded[0].properties["height"], 10)  # actual Stage 1 property spelling
            with self.assertRaisesRegex(Stage2AllocationError, "MISMATCH"):
                load_certified_stage1_buildings(Stage1OutputReference(reference.manifest_path, reference.building_path, "0" * 64, "TAE"))
            with self.assertRaisesRegex(Stage2AllocationError, "CITY"):
                load_certified_stage1_buildings(Stage1OutputReference(reference.manifest_path, reference.building_path, reference.expected_building_sha256, "SEL"))
            with self.assertRaisesRegex(Stage2AllocationError, "MISSING"):
                load_certified_stage1_buildings(Stage1OutputReference(reference.manifest_path, root / "missing.geojson", reference.expected_building_sha256, "TAE"))

    def test_actual_stage1_subset_feature_format_enters_intake(self):
        building = MergedBuilding("stage1:actual-format", "OSM", {"type":"Polygon","coordinates":[[[127,37],[127.001,37],[127.001,37.001],[127,37]]]}, "OSM", None, None, None, None, (), ("actual-format",), "OSM_ONLY", "OSM_PRIMARY", {"osm": ({},)}, {"source":"fixture"})
        subset = build_subset(merged_buildings=(building,), height_policy=SEL_FIXED_10M_HEIGHT_POLICY, foundation_policy=TAE_LEGACY_FOUNDATION_POLICY, road_features=(), water_features=(), park_features=(), label_features=())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); artifact = root / "buildings.geojson"; artifact.write_text(json.dumps({"type":"FeatureCollection","features":list(subset.buildings)}), encoding="utf-8"); manifest = root / "stage1_manifest.json"; manifest.write_text(json.dumps({"city":"SEL"}), encoding="utf-8")
            reference = Stage1OutputReference(manifest, artifact, hashlib.sha256(artifact.read_bytes()).hexdigest(), "SEL")
            self.assertEqual(load_certified_stage1_buildings(reference)[0].stable_id, "stage1:actual-format")
            with self.assertRaisesRegex(Stage2AllocationError, "STAGE1_ALLOCATION_COMPANION_REQUIRED"):
                build_demand_nodes(balanced(), reference, profile())

    def test_companion_manifest_reader_is_the_only_allocator_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); reference = self._reference(root)
            loaded = load_stage1_allocation_companion(reference)
            self.assertEqual([item.stable_id for item in loaded], ["b-g1-job", "b-g1-res", "b-near"])
            self.assertIn("classification_repair_policy", loaded[0].properties)
            self.assertNotIn("stable_id", loaded[0].properties)
            payload = json.loads(reference.manifest_path.read_text(encoding="utf-8")); payload.pop("allocation_companion")
            reference.manifest_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(Stage2AllocationError, "COMPANION_REQUIRED"):
                load_stage1_allocation_companion(reference)

    def test_allocation_fallback_raw_nodes_and_budget_are_exact_and_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            reference = self._reference(Path(temporary)); first = build_demand_nodes(balanced(), reference, profile()); second = build_demand_nodes(balanced(), reference, profile())
        self.assertEqual((first.resident_total, first.job_total), (10, 10))
        self.assertEqual(first.zone_metrics["A"], {"residents": 10, "jobs": 10})
        self.assertEqual(first.allocation_metrics["resident"]["same"], 6)
        self.assertEqual(first.allocation_metrics["resident"]["nearby"], 3)
        self.assertEqual(first.allocation_metrics["resident"]["fallback"], 1)
        self.assertEqual(first.allocation_metrics["job"]["same"], 4)
        self.assertEqual(first.allocation_metrics["job"]["nearby"], 3)
        self.assertEqual(first.allocation_metrics["job"]["fallback"], 3)
        self.assertEqual(first.final_node_count, 2)
        self.assertEqual([(item.node_id, item.residents, item.jobs) for item in first.nodes], [(item.node_id, item.residents, item.jobs) for item in second.nodes])
        self.assertEqual(first.integer_zone_od, {("A", "A"): 10})
        self.assertEqual(first.merge_metrics["merge_weight"], "sqrt_demand")

    def test_profile_budgets_no_unnecessary_merge_and_no_city_branching(self):
        self.assertEqual(json.loads((ROOT / "cities" / "SEL" / "commute.json").read_text())["production"]["point_budget"], 15000)
        self.assertEqual(json.loads((ROOT / "cities" / "TAE" / "commute.json").read_text())["production"]["point_budget"], 5000)
        with tempfile.TemporaryDirectory() as temporary:
            p = profile(); p["production"]["point_budget"] = 99
            result = build_demand_nodes(balanced(), self._reference(Path(temporary)), p)
        self.assertEqual(result.raw_node_count, result.final_node_count)
        source = (ROOT / "pipeline" / "stage02_commute" / "nodes.py").read_text()
        self.assertNotIn('city == "SEL"', source); self.assertNotIn('city == "TAE"', source)

    def test_unapproved_silent_drop_is_not_possible(self):
        with tempfile.TemporaryDirectory() as temporary:
            def hide_all(features):
                for item in features: item["properties"]["allocation_eligible"] = False
            p = profile(); p["production"]["allocation_policy"]["fallback_mode"] = "FAIL"
            with self.assertRaisesRegex(Stage2AllocationError, "UNALLOCATED"):
                build_demand_nodes(balanced(), self._reference(Path(temporary), mutate=hide_all), p)

    def test_zero_target_zero_weight_grid_is_a_valid_no_allocation_case(self):
        records = (GridDemandRecord("zero", "Z", 0, 0, 127.0, 37.0, ("zero",)),)
        self.assertEqual(_scale_grid_values(records, {"Z": 0}, "resident_source_value"), {"zero": 0})

    def test_optional_map_domain_excludes_outside_building_candidates(self):
        props = {"building_strategy": "PUBLIC_PRIMARY_OSM_SUPPLEMENT", "allocation_eligible": True, "excluded_structure": False, "residential_suitable": True, "workplace_suitable": True, "general_suitable": False}
        inside = Stage1Building("inside", 127.0, 37.0, props)
        outside = Stage1Building("outside", 127.01, 37.0, props)
        index = _eligible_building_index((inside, outside), 250.0, (126.99, 36.99, 127.001, 37.01))
        self.assertEqual([item.stable_id for item in index["resident"][0]], ["inside"])
