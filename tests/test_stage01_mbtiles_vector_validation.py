import gzip
import sqlite3
import tempfile
import unittest
from pathlib import Path
import mapbox_vector_tile

from pipeline.stage01_base_map.validate import decode_mbtiles_vector_layer


def tile(layer=None, properties=None):
    if layer is None:
        return mapbox_vector_tile.encode([{"name": "roads", "features": []}])
    return mapbox_vector_tile.encode([{"name": layer, "features": [{"geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": properties or {}}]}])


class MBTilesVectorValidationTests(unittest.TestCase):
    def archive(self, payloads):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "fixture.mbtiles"
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
            connection.executemany("INSERT INTO tiles VALUES (0, 0, ?, ?)", [(index, payload) for index, payload in enumerate(payloads)])
        return path

    def test_later_tile_with_required_layer_passes(self):
        path = self.archive([tile(), tile("buildings", {"stable_id": "a", "height": 4})])
        result = decode_mbtiles_vector_layer(path, required_layer="buildings", required_fields={"stable_id", "height"})
        self.assertEqual((result["status"], result["layer_tile_count"], result["decoded_feature_instance_count"]), ("PASS", 1, 1))

    def test_sparse_tiles_and_gzip_payload_pass(self):
        path = self.archive([tile(), gzip.compress(tile("foundations", {"stable_id": "a", "foundationDepth": 1}))])
        self.assertEqual(decode_mbtiles_vector_layer(path, required_layer="foundations", required_fields={"stable_id", "foundationDepth"})["status"], "PASS")

    def test_absent_layer_fails(self):
        with self.assertRaisesRegex(ValueError, "REQUIRED_VECTOR_LAYER_ABSENT_FROM_ARCHIVE"):
            decode_mbtiles_vector_layer(self.archive([tile(), tile()]), required_layer="buildings", required_fields={"stable_id"})

    def test_missing_field_fails(self):
        with self.assertRaisesRegex(ValueError, "REQUIRED_VECTOR_FIELD_MISSING"):
            decode_mbtiles_vector_layer(self.archive([tile("buildings", {"stable_id": "a"})]), required_layer="buildings", required_fields={"stable_id", "height"})

    def test_malformed_tile_fails(self):
        with self.assertRaisesRegex(ValueError, "MALFORMED_VECTOR_TILE_PAYLOAD"):
            decode_mbtiles_vector_layer(self.archive([b"not-a-vector-tile"]), required_layer="buildings", required_fields={"stable_id"})
