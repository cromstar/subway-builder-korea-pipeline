import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage01_base_map.buildings import (
    PUBLIC_ROLE,
    SourceReceipt,
    normalize_osm_buildings,
    normalize_public_buildings,
    resolve_source_path,
    source_receipt_from_profile,
    write_normalized_ndjson,
)
from pipeline.stage01_base_map.validate import validate_map_config


ROOT = Path(__file__).parents[1]
BBOX = (126.0, 37.0, 127.0, 38.0)


def polygon(x=126.5, y=37.5):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + .01, y], [x + .01, y + .01], [x, y + .01], [x, y]]]}


def feature(identifier, properties, geometry=None):
    return {"id": identifier, "properties": properties, "geometry": geometry or polygon()}


def profile(city):
    return json.loads((ROOT / "cities" / city / "map.json").read_text())


class Stage1BuildingAdapterTests(unittest.TestCase):
    def test_osm_record_normalizes_and_preserves_raw_attributes(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        result = normalize_osm_buildings([feature("way/10", {"building": "apartments", "height": "31", "building:levels": "10", "name": "A"})], source=source, bbox=BBOX)
        record = result.records[0]
        self.assertEqual((record.source_kind, record.source_feature_id, record.normalized_crs), ("OSM", "way/10", "EPSG:4326"))
        self.assertEqual((record.raw_height, record.raw_levels, record.raw_building_type, record.raw_name), ("31", "10", "apartments", "A"))
        self.assertEqual(record.geometry_status, "VALIDATED_NO_REPAIR")

    def test_osm_extraction_requires_building_tag(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        result = normalize_osm_buildings([feature("way/1", {"highway": "residential"})], source=source, bbox=BBOX)
        self.assertEqual((len(result.records), result.metrics["excluded_non_building"]), (0, 1))

    def test_osm_levels_alias_is_preserved_for_later_precedence(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        result = normalize_osm_buildings([feature("way/1", {"building": "yes", "levels": "4"})], source=source, bbox=BBOX)
        self.assertEqual(result.records[0].raw_levels, "4")

    def test_public_record_preserves_molit_raw_fields(self):
        source = SourceReceipt(PUBLIC_ROLE, "TAE_MOLIT", "EPSG:4326")
        result = normalize_public_buildings([feature("ignored", {"A0": "raw-1", "A1": "integrated-1", "A8": "01000", "A9": "residential", "A16": "18", "A24": "Public name", "A26": "6"})], source=source, bbox=BBOX)
        record = result.records[0]
        self.assertEqual(record.source_feature_id, "raw-1")
        self.assertEqual((record.raw_height, record.raw_levels, record.raw_building_type, record.raw_name), ("18", "6", "01000", "Public name"))
        self.assertEqual(record.source_attributes["A1"], "integrated-1")

    def test_non_wgs84_source_requires_or_uses_explicit_transform(self):
        source = SourceReceipt(PUBLIC_ROLE, "TAE_MOLIT", "EPSG:5186")
        raw = feature("public-1", {"A0": "raw-1"}, polygon(1, 1))
        with self.assertRaisesRegex(ValueError, "CRS transform required"):
            normalize_public_buildings([raw], source=source, bbox=BBOX)
        def transform(x, y, source_crs, target_crs):
            self.assertEqual((source_crs, target_crs), ("EPSG:5186", "EPSG:4326"))
            return x + 125.5, y + 36.5
        result = normalize_public_buildings([raw], source=source, bbox=BBOX, transform=transform)
        self.assertEqual((len(result.records), result.records[0].normalized_crs), (1, "EPSG:4326"))

    def test_missing_crs_and_source_path_fallback_fail(self):
        with self.assertRaisesRegex(ValueError, "source CRS"):
            normalize_osm_buildings([feature("way/1", {"building": "yes"})], source=SourceReceipt("OSM_PBF", "SEL", ""), bbox=BBOX)
        with self.assertRaisesRegex(ValueError, "no portable"):
            resolve_source_path(SourceReceipt("OSM_PBF", "SEL", "EPSG:4326"), Path("/empty"))
        source = SourceReceipt("OSM_PBF", "SEL", "EPSG:4326", "${SUBWAY_BUILDER_DATA}/osm/city.osm.pbf")
        self.assertEqual(resolve_source_path(source, Path("/tmp/external-root")), Path("/tmp/external-root/osm/city.osm.pbf"))

    def test_empty_or_invalid_geometry_is_not_emitted(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        bad = feature("way/1", {"building": "yes"}, {"type": "Polygon", "coordinates": []})
        result = normalize_osm_buildings([bad], source=source, bbox=BBOX)
        self.assertEqual((len(result.records), result.metrics["invalid_geometry"]), (0, 1))

    def test_approved_repair_adapter_is_explicit(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        bad = feature("way/1", {"building": "yes"}, {"type": "Polygon", "coordinates": [[[126.5, 37.5], [126.6, 37.5], [126.5, 37.5]]]})
        repaired = normalize_osm_buildings([bad], source=source, bbox=BBOX, geometry_repair=lambda _: polygon())
        self.assertEqual(repaired.records[0].geometry_status, "REPAIRED_BY_APPROVED_ADAPTER")

    def test_bbox_is_intersection_filter_without_clipping(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        intersecting = feature("way/1", {"building": "yes"}, polygon(126.99, 37.5))
        outside = feature("way/2", {"building": "yes"}, polygon(128, 39))
        result = normalize_osm_buildings([outside, intersecting], source=source, bbox=BBOX)
        self.assertEqual([record.source_feature_id for record in result.records], ["way/1"])
        self.assertEqual(result.records[0].geometry["coordinates"][0][1], [127.0, 37.5])

    def test_order_and_identifiers_are_deterministic(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        features = [feature("way/20", {"building": "yes"}), feature("way/10", {"building": "yes"})]
        one = normalize_osm_buildings(features, source=source, bbox=BBOX)
        two = normalize_osm_buildings(reversed(features), source=source, bbox=BBOX)
        self.assertEqual([record.as_dict() for record in one.records], [record.as_dict() for record in two.records])

    def test_normalized_ndjson_is_deterministic_external_work_output(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        result = normalize_osm_buildings([feature("way/2", {"building": "yes"}), feature("way/1", {"building": "yes"})], source=source, bbox=BBOX)
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "a.ndjson"
            second = Path(directory) / "b.ndjson"
            self.assertEqual(write_normalized_ndjson(result, first)["record_count"], 2)
            write_normalized_ndjson(result, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_duplicate_source_ids_fail_within_source_only(self):
        source = SourceReceipt("OSM_PBF", "SEL_RECEIPT", "EPSG:4326")
        with self.assertRaisesRegex(ValueError, "duplicate source feature ID"):
            normalize_osm_buildings([feature("way/1", {"building": "yes"}), feature("way/1", {"building": "yes"})], source=source, bbox=BBOX)

    def test_profile_receipts_support_sel_tae_source_contracts(self):
        sel = source_receipt_from_profile(profile("SEL"), "osm")
        tae_osm = source_receipt_from_profile(profile("TAE"), "osm")
        tae_public = source_receipt_from_profile(profile("TAE"), "public_buildings")
        self.assertEqual((sel.role, tae_osm.role, tae_public.role, tae_public.source_crs), ("OSM_PBF", "OSM_PBF", "PUBLIC_BUILDINGS", "EPSG:5186"))

    def test_cross_source_work_is_not_executed(self):
        osm = normalize_osm_buildings([feature("way/1", {"building": "yes"})], source=SourceReceipt("OSM_PBF", "OSM", "EPSG:4326"), bbox=BBOX)
        public = normalize_public_buildings([feature("public-1", {"A0": "same-footprint"})], source=SourceReceipt(PUBLIC_ROLE, "PUBLIC", "EPSG:4326"), bbox=BBOX)
        self.assertEqual((osm.metrics["cross_source_matching"], public.metrics["cross_source_deduplication"]), ("NOT_EXECUTED", "NOT_EXECUTED"))

    def test_p0a1_strategy_profiles_remain_valid(self):
        self.assertEqual(validate_map_config(profile("SEL"))["status"], "PASS")
        self.assertEqual(validate_map_config(profile("TAE"))["status"], "PASS")
        self.assertEqual(validate_map_config(profile("TEMPLATE"))["status"], "TEMPLATE")
