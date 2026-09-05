import tempfile
import unittest
from pathlib import Path

import fiona

from pipeline.stage01_base_map.qgis_review import extract_selected_stable_ids, validate_full_building_review, write_full_building_review


class QgisReviewTests(unittest.TestCase):
    def feature(self, stable_id, x):
        return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[x, 0], [x + .1, 0], [x + .1, .1], [x, .1], [x, 0]]]}, "properties": {"stable_id": stable_id, "height": 4.0, "heightSource": "FIXED_FALLBACK", "heightRule": "RULE", "RAW_A16": None, "RAW_A26": None, "RAW_OSM_HEIGHT": None, "RAW_OSM_LEVELS": None, "A16_REJECTION_REASON": None}}

    def test_streamed_review_and_id_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); buildings = root / "buildings.geojson"; candidates = root / "candidates.gpkg"; output = root / "review.gpkg"; selected = root / "selected.gpkg"; ids = root / "ids.txt"
            schema = {"geometry": "Polygon", "properties": {"stable_id": "str", "height": "float", "heightSource": "str", "heightRule": "str", "RAW_A16": "float", "RAW_A26": "float", "RAW_OSM_HEIGHT": "str", "RAW_OSM_LEVELS": "str", "A16_REJECTION_REASON": "str"}}
            with fiona.open(buildings, "w", driver="GeoJSON", crs="EPSG:4326", schema=schema) as sink:
                sink.writerecords([self.feature("a", 0), self.feature("b", 1), self.feature("c", 2)])
            candidate_schema = {"geometry": "Polygon", "properties": {"STABLE_ID": "str", "STATION_NAME": "str", "STATION_OSM_ID": "str", "DISTANCE_TO_STATION_M": "float", "RAILWAY_EVIDENCE": "str", "REVIEW_REASON": "str", "REVIEW_PRIORITY": "str", "RECOMMENDATION": "str"}}
            with fiona.open(candidates, "w", driver="GPKG", layer="surface_station_building_review", crs="EPSG:4326", schema=candidate_schema) as sink:
                sink.write({"type": "Feature", "geometry": self.feature("b", 1)["geometry"], "properties": {"STABLE_ID": "b", "STATION_NAME": "S", "STATION_OSM_ID": "1", "DISTANCE_TO_STATION_M": 0., "RAILWAY_EVIDENCE": "station", "REVIEW_REASON": "test", "REVIEW_PRIORITY": "HIGH", "RECOMMENDATION": "REVIEW"}})
            result = write_full_building_review(buildings_source=buildings, candidate_source=candidates, candidate_layer="surface_station_building_review", output=output, batch_size=1)
            self.assertEqual((result["building_feature_count"], result["candidate_feature_count"], result["invalid_geometry_count"]), (3, 1, 0))
            validation = validate_full_building_review(output, expected_buildings=3, expected_candidates=1)
            self.assertEqual(validation["status"], "PASS")
            with fiona.open(output, layer="surface_station_candidates") as source:
                self.assertEqual(next(iter(source))["properties"]["STABLE_ID"], "b")
            with fiona.open(selected, "w", driver="GPKG", layer="selected", crs="EPSG:4326", schema={"geometry": "Polygon", "properties": {"STABLE_ID": "str"}}) as sink:
                sink.write({"type": "Feature", "geometry": self.feature("a", 0)["geometry"], "properties": {"STABLE_ID": "a"}})
            self.assertEqual(extract_selected_stable_ids(selected_source=selected, layer="selected", output=ids), 1)
            self.assertEqual(ids.read_text(), "a\n")
