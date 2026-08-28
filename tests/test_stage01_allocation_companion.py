import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage01_base_map.allocation_companion import (
    AllocationCompanionError, read_allocation_companion, write_allocation_companion,
)
from pipeline.stage01_base_map.allocation_inventory import (
    AllocationPreparationContext, AllocationUsageFeature, apply_inventory_exclusions,
    prepare_allocation_inventory,
)
from pipeline.stage01_base_map.buildings import SourceReceipt, normalize_osm_buildings, normalize_public_buildings
from pipeline.stage01_base_map.matching import TAE_RC2_LEGACY_POLICY, merge_building_sources
from pipeline.stage02_commute.contracts import Stage1OutputReference
from pipeline.stage02_commute.nodes import load_stage1_allocation_companion

from tests.test_stage01_allocation_inventory import BBOX, OPS, box


OSM = SourceReceipt("OSM_PBF", "OSM", "EPSG:4326")
PUBLIC = SourceReceipt("PUBLIC_BUILDINGS", "PUBLIC", "EPSG:4326")


def osm(identifier, geometry, **props):
    return normalize_osm_buildings([{"id": identifier, "properties": {"building": "yes", **props}, "geometry": geometry}], source=OSM, bbox=BBOX).records[0]


def public(identifier, geometry, **props):
    return normalize_public_buildings([{"id": identifier, "properties": {"A0": identifier, "A1": identifier, **props}, "geometry": geometry}], source=PUBLIC, bbox=BBOX).records[0]


class AllocationCompanionTests(unittest.TestCase):
    def _sel(self):
        merged = merge_building_sources(strategy="OSM_PRIMARY", public_records=None, osm_records=[osm("w1", box(0, 0, 10, 10), building="apartments")], geometry_ops=OPS).records
        inventory = prepare_allocation_inventory(records=merged, strategy="OSM_PRIMARY", geometry_ops=OPS, context=AllocationPreparationContext((AllocationUsageFeature(box(-1, -1, 11, 11), {"osm_type": "way", "osm_id": "1", "primary_class": "residential", "usage_classes": "residential", "area_m2": 100, "building": "apartments"}),)))
        return apply_inventory_exclusions(inventory, ())

    def _tae(self):
        merged = merge_building_sources(strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", public_records=[public("p1", box(0, 0, 10, 10), A8="01000", A26="3")], osm_records=[osm("w1", box(0, 0, 10, 10), amenity="school")], geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY).records
        inventory = prepare_allocation_inventory(records=merged, strategy="PUBLIC_PRIMARY_OSM_SUPPLEMENT", geometry_ops=OPS, context=AllocationPreparationContext((AllocationUsageFeature(box(-1, -1, 11, 11), {"amenity": "school"}),)))
        return apply_inventory_exclusions(inventory, ())

    def test_osm_primary_lossless_deterministic_roundtrip_without_fake_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            first = write_allocation_companion(self._sel(), Path(directory) / "one.ndjson")
            second = write_allocation_companion(self._sel(), Path(directory) / "two.ndjson")
            roundtrip = read_allocation_companion(first.path, expected=first)
        self.assertEqual((first.sha256, first.record_count, first.authoritative_inventory_signature), (second.sha256, second.record_count, second.authoritative_inventory_signature))
        self.assertEqual(roundtrip.records[0].strategy_data["residential_class_factor"], 1.0)
        self.assertFalse(any(key in roundtrip.records[0].strategy_data for key in ("allocation_eligible", "residential_suitable", "workplace_suitable")))

    def test_public_primary_preserves_exact_fields_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = write_allocation_companion(self._tae(), Path(directory) / "allocation.ndjson")
            roundtrip = read_allocation_companion(artifact.path, expected=artifact)
            data = roundtrip.records[0].strategy_data
            self.assertEqual((data["allocation_eligible"], data["residential_suitable"], data["workplace_suitable"], data["contextual_workplace_repair"]), (True, True, True, True))
            line = json.loads(artifact.path.read_text(encoding="utf-8")); line["properties"]["strategy_data"].pop("classification_repair_policy")
            artifact.path.write_text(json.dumps(line, sort_keys=True) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(AllocationCompanionError, "HASH_MISMATCH"):
                read_allocation_companion(artifact.path, expected=artifact)

    def test_actual_strategy_inventory_companions_reach_p0b4_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, city, inventory in (("sel", "SEL", self._sel()), ("tae", "TAE", self._tae())):
                artifact = write_allocation_companion(inventory, root / name / "layers" / "allocation_buildings.ndjson")
                manifest = root / name / "stage1_manifest.json"
                manifest.write_text(json.dumps({"city": city, "allocation_companion": artifact.manifest_entry(relative_to=manifest.parent)}), encoding="utf-8")
                reference = Stage1OutputReference(manifest, root / name / "renderer-not-used.geojson", "not-used", city)
                self.assertEqual(load_stage1_allocation_companion(reference)[0].properties["building_strategy"], inventory.strategy)
