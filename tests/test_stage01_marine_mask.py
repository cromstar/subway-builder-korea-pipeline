import hashlib
import tempfile
import unittest
from pathlib import Path

from shapely.geometry import Point, box, shape

from pipeline.stage01_base_map.marine_mask import (
    MarineMaskPolicy,
    MarineMaskReceipt,
    build_chunked_marine_mask,
    compose_bathymetry_clip_mask,
    marine_mask_manifest_entry,
    write_marine_mask_geojson,
)


def polygon(*coordinates):
    return box(*coordinates)


class MarineMaskTests(unittest.TestCase):
    def test_split_overlap_is_removed_by_chunk_owner(self):
        result = build_chunked_marine_mask([polygon(0, 0, 1, 1), polygon(.5, 0, 1.5, 1)], bbox=(0, 0, 1.5, 1), policy=MarineMaskPolicy(.5))
        self.assertGreater(result.counters["RAW_OVERLAP_AREA_DEGREES2"], 0)
        self.assertEqual(result.counters["FINAL_OVERLAP_AREA_DEGREES2"], 0)
        self.assertEqual(result.counters["SEAM_OVERLAP_COUNT"], 0)

    def test_deterministic_chunk_ownership(self):
        geometries = [polygon(0, 0, 1, 1), polygon(.5, 0, 1.5, 1)]
        first = build_chunked_marine_mask(geometries, bbox=(0, 0, 1.5, 1), policy=MarineMaskPolicy(.5))
        second = build_chunked_marine_mask(list(reversed(geometries)), bbox=(0, 0, 1.5, 1), policy=MarineMaskPolicy(.5))
        self.assertEqual(first.features, second.features)

    def test_island_hole_is_retained(self):
        water = shape({"type": "Polygon", "coordinates": [[[0,0],[2,0],[2,2],[0,2],[0,0]], [[.8,.8],[1.2,.8],[1.2,1.2],[.8,1.2],[.8,.8]]]})
        result = build_chunked_marine_mask([water], bbox=(0, 0, 2, 2), policy=MarineMaskPolicy(1))
        self.assertFalse(any(shape(item["geometry"]).contains(Point(1, 1)) for item in result.features))

    def test_malformed_receipt_fails_closed(self):
        receipt = MarineMaskReceipt("x", "x", Path("/missing.zip"), "0" * 64, "water.shp")
        with self.assertRaisesRegex(ValueError, "RECEIPT"):
            receipt.validate()

    def test_output_and_manifest_require_semantic_pass(self):
        result = build_chunked_marine_mask([polygon(0, 0, 1, 1)], bbox=(0, 0, 1, 1), policy=MarineMaskPolicy(.5))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "marine.geojson"; write_marine_mask_geojson(result, output)
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            receipt = MarineMaskReceipt("x", "x", output, digest, "water.shp")
            with self.assertRaisesRegex(ValueError, "SEMANTIC"):
                marine_mask_manifest_entry(receipt=receipt, policy=MarineMaskPolicy(.5), output_path=output, result=result, semantic_validation="FAIL")

    def test_empty_mask_has_no_land_intrusion(self):
        result = build_chunked_marine_mask([], bbox=(0, 0, 1, 1), policy=MarineMaskPolicy(.5))
        self.assertEqual(result.features, ())
        self.assertEqual(result.counters["SEAM_GAP_COUNT"], 0)

    def test_marine_and_inland_provenance_stay_separate(self):
        result = build_chunked_marine_mask([polygon(0, 0, 1, 1)], bbox=(0, 0, 1, 1), policy=MarineMaskPolicy(.5))
        clip = compose_bathymetry_clip_mask(marine_features=result.features, inland_water_features=({"type": "Feature", "geometry": polygon(2, 2, 3, 3).__geo_interface__, "properties": {}},))
        self.assertEqual({item["properties"]["mask_source"] for item in clip}, {"MARINE_MASK", "INLAND_WATER"})
