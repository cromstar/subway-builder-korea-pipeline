import copy
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage01_base_map.geospatial import repair_building_feature, repair_polygonal_geometry
from pipeline.stage01_base_map.buildings import SourceReceipt, normalize_osm_buildings
from pipeline.stage01_base_map.manifest import (
    GEOJSON_FEATURE_COLLECTION_SCHEMA,
    OCEAN_DEPTH_INDEX_SCHEMA,
    file_sha256,
    patch_manifest_with_bathymetry,
    validate_stage1_manifest,
)
from pipeline.stage01_base_map.validate import validate_map_config


ROOT = Path(__file__).parents[1]


def _manifest():
    return {
        "schema_version": "stage01-production-manifest/v1",
        "city": "TST", "profile": {}, "bbox": [0, 0, 1, 1],
        "building_strategy": "OSM_ONLY", "source_receipts": {"osm": "x"},
        "source_hashes": {"osm": "0" * 64},
        "source_lineage": {"osm": {"source_type": "OSM_PBF"}},
        "height_policy": {"policy_id": "x", "policy_basis": "USER_APPROVED_POLICY", "fallback_height_m": 4},
        "bilingual": {"enabled": False, "mapping_sha256": None, "mapping_reference": None},
        "overrides": {}, "toolchain": {}, "metrics": {}, "outputs": {},
        "validation": {"status": "PASS"}, "bathymetry_enabled": False,
    }


def _write_assets(root: Path):
    marine = root / "marine.geojson"
    marine.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]}), encoding="utf-8")
    foundations = root / "foundations.geojson"
    foundations.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    index = root / "index.json.gz"
    payload = b'{"schema_version":"ocean-depth-index/v1","cs":0.1,"bbox":[0,0,1,1],"grid":[10,10],"cells":[],"depths":[],"stats":{"count":0,"minDepth":0,"maxDepth":0}}'
    with index.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
            stream.write(payload)
    bathymetry = {
        "schema_version": "stage01-bathymetry-manifest/v1",
        "source": {"provider": "x", "dataset": "x", "sha256": "1" * 64, "depth_unit": "m", "vertical_reference": "UNVERIFIED"},
        "marine_mask": {"semantic_validation": "PASS", "output": {"path": marine.name, "sha256": file_sha256(marine)}},
        "policy": {}, "policy_sha256": "2" * 64,
        "outputs": {
            "ocean_depth_index": {"path": index.name, "sha256": file_sha256(index)},
            "ocean_foundations": {"path": foundations.name, "sha256": file_sha256(foundations)},
        },
        "counters": {"MARINE_MASK_FEATURE_COUNT": 1, "INDEX_CELL_COUNT": 0, "INDEX_DEPTH_ENTRY_COUNT": 0, "FOUNDATION_FEATURE_COUNT": 0},
        "semantic_validation": "PASS",
    }
    return bathymetry


def _config(enabled: bool):
    return {"production_build": {"bathymetry": {} if enabled else None}}


class Stage1PrecertGapTests(unittest.TestCase):
    def test_bathymetry_enabled_manifest_requires_companion_links(self):
        manifest = _manifest(); manifest["bathymetry_enabled"] = True
        self.assertEqual(validate_stage1_manifest(manifest, map_config=_config(True))["status"], "FAIL")

    def test_bathymetry_disabled_manifest_does_not_require_links(self):
        self.assertEqual(validate_stage1_manifest(_manifest(), map_config=_config(False))["status"], "PASS")

    def test_missing_linked_bathymetry_file_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); patched = patch_manifest_with_bathymetry(_manifest(), _write_assets(root), artifact_root=root)
            (root / "marine.geojson").unlink()
            self.assertEqual(validate_stage1_manifest(patched, map_config=_config(True), artifact_root=root)["status"], "FAIL")

    def test_linked_bathymetry_hash_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); patched = patch_manifest_with_bathymetry(_manifest(), _write_assets(root), artifact_root=root)
            patched["bathymetry"]["outputs"]["ocean_depth_index"]["sha256"] = "f" * 64
            self.assertEqual(validate_stage1_manifest(patched, map_config=_config(True), artifact_root=root)["status"], "FAIL")

    def test_valid_bathymetry_manifest_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); patched = patch_manifest_with_bathymetry(_manifest(), _write_assets(root), artifact_root=root)
            item = patched["bathymetry"]["outputs"]["ocean_depth_index"]
            self.assertEqual((item["schema_version"], item["cell_count"], item["depth_count"]), (OCEAN_DEPTH_INDEX_SCHEMA, 0, 0))
            self.assertEqual(validate_stage1_manifest(patched, map_config=_config(True), artifact_root=root)["status"], "PASS")

    def test_existing_non_bathymetry_city_configs_remain_valid(self):
        for city in ("SEL", "TAE", "KWJ"):
            self.assertEqual(validate_map_config(json.loads((ROOT / "cities" / city / "map.json").read_text()))["status"], "PASS")
        self.assertFalse((ROOT / "cities/DJN/map.json").exists())

    def test_invalid_geometry_is_detected_and_repaired(self):
        bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}
        result = repair_polygonal_geometry(bowtie)
        self.assertEqual(result.repair_method, "BUFFER_ZERO_EXISTING_GENERIC_POLICY")

    def test_source_normalizer_applies_ogc_validity_gate(self):
        bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}
        result = normalize_osm_buildings(
            [{"id": "w1", "properties": {"building": "yes"}, "geometry": bowtie}],
            source=SourceReceipt("OSM_PBF", "fixture", "EPSG:4326"), bbox=(-1, -1, 2, 2),
        )
        self.assertEqual(result.records[0].geometry_status, "REPAIRED_BY_EXISTING_GENERIC_POLICY")

    def test_generic_repair_is_deterministic(self):
        bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}
        self.assertEqual(repair_polygonal_geometry(bowtie).geometry, repair_polygonal_geometry(bowtie).geometry)

    def test_building_repair_preserves_stable_id_and_attributes(self):
        feature = {"type": "Feature", "properties": {"stable_id": "public:x", "height": 12, "name": "A"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}}
        repaired, _ = repair_building_feature(feature)
        self.assertEqual(repaired["properties"], feature["properties"])

    def test_unrepairable_geometry_is_not_silently_dropped(self):
        feature = {"type": "Feature", "properties": {"stable_id": "public:x"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 0], [0, 0], [0, 0]]]}}
        with self.assertRaises(ValueError):
            repair_building_feature(feature)

    def test_manifest_patch_is_deterministic_and_non_mutating(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); manifest = _manifest(); original = copy.deepcopy(manifest); bathymetry = _write_assets(root)
            first = patch_manifest_with_bathymetry(manifest, bathymetry, artifact_root=root)
            second = patch_manifest_with_bathymetry(manifest, bathymetry, artifact_root=root)
            self.assertEqual(first, second); self.assertEqual(manifest, original)

    def test_manifest_schema_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); patched = patch_manifest_with_bathymetry(_manifest(), _write_assets(root), artifact_root=root)
            patched["bathymetry"]["marine_mask"]["output"]["schema_version"] = "wrong"
            self.assertEqual(validate_stage1_manifest(patched, map_config=_config(True), artifact_root=root)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
