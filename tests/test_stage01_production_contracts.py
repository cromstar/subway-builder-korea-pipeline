import json
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from pipeline.stage01_base_map.height import HeightPolicy, SEL_FIXED_10M_HEIGHT_POLICY, TAE_RC2_HEIGHT_POLICY, finalize_heights, height_policy_from_config
from pipeline.stage01_base_map.allocation_inventory import AllocationPreparationContext, AllocationUsageFeature
from pipeline.stage01_base_map.foundations import FoundationPolicy, TAE_LEGACY_FOUNDATION_POLICY, build_foundation_features, foundation_policy_from_config
from pipeline.stage01_base_map.labels import apply_bilingual_mapping, apply_label_override, load_approved_bilingual_mapping, load_approved_label_override, normalize_labels, route_canonical_label_layers
from pipeline.stage01_base_map.manifest import validate_stage1_manifest
from pipeline.stage01_base_map.layers import normalize_parks, normalize_roads, normalize_water, osmium_command, water_depth_metrics
from pipeline.stage01_base_map.matching import TAE_RC2_LEGACY_POLICY, merge_building_sources
from pipeline.stage01_base_map.overrides import apply_feature_exclusions, load_creator_exclusion
from pipeline.stage01_base_map.orchestrate import build_subset
from pipeline.stage01_base_map.buildings import SourceReceipt
from pipeline.stage01_base_map.production import _load_runtime_features, run_stage1
from pipeline.stage01_base_map.osm_pbf import load_osm_pbf_buildings
from pipeline.stage01_base_map.pmtiles import foundation_command, pmtiles_convert_command, tippecanoe_command
from pipeline.stage01_base_map.strategies import BuildingStrategy
from pipeline.stage01_base_map.validate import validate_pmtiles_metadata
from tests.test_stage01_matching import OPS, box, osm, public


class PbfFixtureOps:
    """Tiny fixture geometry adapter; production retains its existing spatial adapter."""
    @staticmethod
    def _points(value):
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], (int, float)):
            return [value]
        return [point for item in value for point in PbfFixtureOps._points(item)]

    def _bounds(self, geometry):
        points = self._points(geometry["coordinates"]); xs, ys = zip(*[(point[0], point[1]) for point in points])
        return min(xs), min(ys), max(xs), max(ys)

    def candidate_indices(self, geometry, candidates):
        a = self._bounds(geometry)
        return [index for index, candidate in enumerate(candidates) if not (a[2] < self._bounds(candidate)[0] or a[0] > self._bounds(candidate)[2] or a[3] < self._bounds(candidate)[1] or a[1] > self._bounds(candidate)[3])]

    def area(self, geometry):
        x1, y1, x2, y2 = self._bounds(geometry); return (x2 - x1) * (y2 - y1)

    def metric_area(self, geometry): return self.area(geometry)

    def intersection_area(self, left, right):
        a, b = self._bounds(left), self._bounds(right); return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

    def point_on_surface(self, geometry):
        x1, y1, x2, y2 = self._bounds(geometry); return ((x1 + x2) / 2, (y1 + y2) / 2)

    def metric_point_on_surface(self, geometry): return self.point_on_surface(geometry)

    def covers_point(self, geometry, point):
        x1, y1, x2, y2 = self._bounds(geometry); return x1 <= point[0] <= x2 and y1 <= point[1] <= y2

    def nearest_indices(self, geometry, candidates, maximum_distance_m): return ()
    def union(self, geometries): return geometries[0]
    def geometry_key(self, geometry): return json.dumps(geometry, sort_keys=True)


class Stage1ProductionContractsTests(unittest.TestCase):
    def test_generic_renderer_foundation_policy_is_typed_and_auditable(self):
        policy = foundation_policy_from_config({"schema_version": "stage01-foundation-policy/v1", "policy_id": "CITY_RENDERER_V1", "status": "USER_APPROVED", "policy_basis": "USER_APPROVED_POLICY", "policy": "RENDERER_DERIVED_RATIO_CLAMP", "depth_ratio": .25, "minimum_depth_m": 1, "maximum_depth_m": 30, "semantics": "RENDERER_VISUAL_METADATA", "evidence": "audit/city"})
        rendered = finalize_heights(self._tae_record({"A16": "12"}), policy=TAE_RC2_HEIGHT_POLICY)
        feature = build_foundation_features(rendered, policy=policy)[0]
        self.assertEqual((feature["properties"]["foundationDepth"], feature["properties"]["foundationPolicy"], feature["properties"]["foundationSemantics"]), (3.0, "CITY_RENDERER_V1", "RENDERER_VISUAL_METADATA"))
    def test_generic_hybrid_height_policy_rejects_bad_a16_and_preserves_provenance(self):
        policy = height_policy_from_config({"schema_version": "stage01-height-policy/v2", "policy_id": "CITY_HYBRID_V1", "status": "USER_APPROVED", "policy_basis": "USER_APPROVED_POLICY", "policy": "HYBRID_CONSISTENCY", "a16_max_m": 500, "min_height_per_floor_m": 1.5, "max_height_per_floor_m": 6, "floor_height_coefficient_m": 4, "fixed_fallback_height_m": 4, "source_precedence": ["PUBLIC_A16", "PUBLIC_A26_LEVELS", "OSM_EXPLICIT_HEIGHT", "OSM_LEVELS", "FIXED_FALLBACK"], "evidence_audit": "audit/city"})
        absolute = replace(self._tae_record({"A16": "12000", "A26": "8"})[0], merged_id="absolute")
        ratio = replace(self._tae_record({"A16": "80", "A26": "10"})[0], merged_id="ratio")
        osm = replace(self._tae_record({}, {"height": "16 m"})[0], merged_id="osm")
        fallback = replace(self._tae_record({})[0], merged_id="fallback")
        result = {item.building.merged_id: item for item in finalize_heights((absolute, ratio, osm, fallback), policy=policy)}
        self.assertEqual((result[absolute.merged_id].height, result[absolute.merged_id].height_source, result[absolute.merged_id].provenance["A16_REJECTION_REASON"]), (32.0, "PUBLIC_A26_LEVELS", "OUT_OF_ABSOLUTE_RANGE"))
        self.assertEqual((result[ratio.merged_id].height, result[ratio.merged_id].height_source, result[ratio.merged_id].provenance["A16_REJECTION_REASON"]), (40.0, "PUBLIC_A26_LEVELS", "INCONSISTENT_WITH_A26"))
        self.assertEqual((result[osm.merged_id].height, result[osm.merged_id].height_source, result[fallback.merged_id].height_source), (16.0, "OSM_EXPLICIT_HEIGHT", "FIXED_FALLBACK"))
    def test_generic_multipart_public_sources_preserve_declared_receipt_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "first.json", root / "second.json"
            first.write_text(json.dumps({"features": [{"id": "first", "properties": {}, "geometry": None}]}), encoding="utf-8")
            second.write_text(json.dumps({"features": [{"id": "second", "properties": {}, "geometry": None}]}), encoding="utf-8")
            receipt = SourceReceipt("PUBLIC_BUILDINGS", "multipart", "EPSG:4326", parser_options={"archives": [
                {"receipt_id": "first-receipt", "member": "first.shp"},
                {"receipt_id": "second-receipt", "member": "second.shp"},
            ]})
            features, lineage = _load_runtime_features((first, second), receipt, root / "work", lambda *_: "", bbox=(0, 0, 1, 1))
            self.assertEqual([feature["id"] for feature in features], ["first", "second"])
            self.assertEqual([item["receipt_id"] for item in lineage], ["first-receipt", "second-receipt"])

    def _write_tiny_pbf(self, root: Path) -> Path:
        osm = root / "input.osm"
        osm.write_text("""<osm version=\"0.6\"><node id=\"1\" lat=\"0\" lon=\"0\"/><node id=\"2\" lat=\"0\" lon=\"1\"/><node id=\"3\" lat=\"1\" lon=\"1\"/><node id=\"4\" lat=\"1\" lon=\"0\"/><way id=\"10\"><nd ref=\"1\"/><nd ref=\"2\"/><nd ref=\"3\"/><nd ref=\"4\"/><nd ref=\"1\"/><tag k=\"building\" v=\"yes\"/><tag k=\"name\" v=\"PBF Building\"/></way></osm>""", encoding="utf-8")
        pbf = root / "input.osm.pbf"
        subprocess.run(["osmium", "cat", str(osm), "-o", str(pbf), "--overwrite"], check=True, capture_output=True, text=True)
        return pbf

    def _tae_record(self, public_fields, osm_fields=None):
        result = merge_building_sources(
            strategy=BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT,
            public_records=[public("p", box(0, 0, 3, 3), "A", **public_fields)],
            osm_records=[osm("o", box(0, 0, 3, 3), **(osm_fields or {}))],
            geometry_ops=OPS, policy=TAE_RC2_LEGACY_POLICY,
        )
        return result.records

    def test_tae_height_legacy_precedence_and_fallback(self):
        explicit = finalize_heights(self._tae_record({"A16": "30", "A26": "8"}, {"building:levels": "11"}), policy=TAE_RC2_HEIGHT_POLICY)[0]
        self.assertEqual((explicit.effective_levels, explicit.height, explicit.height_source), (8.0, 24.0, "MOLIT_A26_GROUND_LEVELS"))
        fallback = finalize_heights(self._tae_record({"A8": "X"}), policy=TAE_RC2_HEIGHT_POLICY)[0]
        self.assertEqual((fallback.effective_levels, fallback.height_source), (1.0, "MOLIT_USE_CODE_MEDIAN_OR_ONE"))

    def test_unapproved_height_policy_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "not approved"):
            finalize_heights([], policy=HeightPolicy("SEL", "BLOCKED_BY_SEL_HEIGHT_POLICY_EVIDENCE"))

    def test_sel_fixed_10m_policy_preserves_source_override_and_fallback_lineage(self):
        explicit = self._tae_record({"A16": "22"})[0]
        unresolved = self._tae_record({})[0]
        explicit = explicit.__class__(explicit.merged_id, "OSM", explicit.geometry, explicit.geometry_source, 22, None, explicit.raw_building_type, explicit.raw_name, explicit.public_source_ids, explicit.osm_source_ids, explicit.match_classification, explicit.match_rule, {"public": (), "osm": ()}, explicit.lineage)
        unresolved = unresolved.__class__("sel-unresolved", "OSM", unresolved.geometry, unresolved.geometry_source, None, None, unresolved.raw_building_type, unresolved.raw_name, (), unresolved.osm_source_ids, unresolved.match_classification, unresolved.match_rule, {"public": (), "osm": ()}, unresolved.lineage)
        result = finalize_heights([unresolved, explicit], policy=SEL_FIXED_10M_HEIGHT_POLICY, height_overrides={"sel-unresolved": 14.0})
        self.assertEqual([(item.height, item.height_source, item.height_rule) for item in result], [(22.0, "EXPLICIT_SOURCE", "SEL_FIXED_10M_V1"), (14.0, "MANUAL_OVERRIDE", "SEL_FIXED_10M_V1")])
        fallback = finalize_heights([unresolved], policy=SEL_FIXED_10M_HEIGHT_POLICY)[0]
        self.assertEqual((fallback.height, fallback.height_source, SEL_FIXED_10M_HEIGHT_POLICY.policy_basis), (10.0, "FIXED_10M_FALLBACK", "USER_APPROVED_POLICY"))

    def test_sel_levels_are_only_derived_when_an_approved_rule_is_declared(self):
        record = self._tae_record({})[0]
        record = record.__class__("sel-levels", "OSM", record.geometry, record.geometry_source, None, "4", record.raw_building_type, record.raw_name, (), record.osm_source_ids, record.match_classification, record.match_rule, {"public": (), "osm": ()}, record.lineage)
        no_rule = finalize_heights([record], policy=SEL_FIXED_10M_HEIGHT_POLICY)[0]
        approved_levels = HeightPolicy("SEL_APPROVED_LEVELS", "USER_APPROVED", "USER_APPROVED_POLICY", fixed_fallback_height_m=10.0, levels_derived_height_m=3.0)
        derived = finalize_heights([record], policy=approved_levels)[0]
        self.assertEqual((no_rule.height_source, derived.height, derived.height_source), ("FIXED_10M_FALLBACK", 12.0, "LEVELS_DERIVED"))

    def test_tae_does_not_inherit_sel_fixed_10m_policy(self):
        record = self._tae_record({})[0]
        self.assertEqual(finalize_heights([record], policy=TAE_RC2_HEIGHT_POLICY)[0].height_source, "MOLIT_USE_CODE_MEDIAN_OR_ONE")

    def test_legacy_layer_contracts_are_deterministic(self):
        geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        roads = normalize_roads([{"id": "2", "properties": {"highway": "primary", "bridge": "yes"}, "geometry": geometry}])
        water = normalize_water([{"id": "1", "properties": {"natural": "water"}, "geometry": geometry}])
        parks = normalize_parks([{"id": "3", "properties": {"leisure": "park"}, "geometry": geometry}])
        self.assertEqual((roads[0]["properties"]["roadClass"], roads[0]["properties"]["structure"], water[0]["properties"]["sort_rank"], parks[0]["properties"]["kind"]), ("major", "bridge", 200, "park"))

    def test_water_depth_preserves_supported_osm_value_and_audits_minus5_fallbacks(self):
        geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        water = normalize_water([
            {"id": "source", "properties": {"natural": "water", "depth": "12 ft"}, "geometry": geometry},
            {"id": "missing", "properties": {"natural": "water"}, "geometry": {**geometry, "coordinates": [[[2, 0], [3, 0], [3, 1], [2, 0]]]}},
            {"id": "invalid", "properties": {"natural": "water", "depth": "deep"}, "geometry": {**geometry, "coordinates": [[[4, 0], [5, 0], [5, 1], [4, 0]]]}},
            {"id": "unsupported", "properties": {"natural": "water", "maxdepth": "8"}, "geometry": {**geometry, "coordinates": [[[6, 0], [7, 0], [7, 1], [6, 0]]]}},
        ])
        by_id = {item["properties"]["stable_id"]: item["properties"] for item in water}
        self.assertEqual((by_id["source"]["sourceDepthM"], by_id["source"]["finalizedDepthM"], by_id["source"]["depthSource"]), (-3.6576000000000004, -3.6576000000000004, "OSM_DEPTH"))
        self.assertEqual(by_id["missing"]["finalizedDepthM"], -5.0)
        self.assertEqual(water_depth_metrics(water), {"SOURCE_DEPTH_GEOMETRY_COUNT": 1, "MINUS5_FALLBACK_GEOMETRY_COUNT": 3, "INVALID_DEPTH_COUNT": 1, "UNSUPPORTED_DEPTH_ATTRIBUTE_COUNT": 1})

    def test_foundation_engine_accepts_only_explicitly_approved_generic_policy(self):
        rendered = finalize_heights(self._tae_record({"A16": "12"}), policy=TAE_RC2_HEIGHT_POLICY)
        approved = FoundationPolicy("CITY_APPROVED", "USER_APPROVED", "USER_APPROVED_POLICY", depth_ratio=.2, minimum_depth=1, maximum_depth=10)
        self.assertAlmostEqual(build_foundation_features(rendered, policy=approved)[0]["properties"]["foundationDepth"], 2.4)
        with self.assertRaisesRegex(ValueError, "not approved"):
            build_foundation_features(rendered, policy=FoundationPolicy("blocked", "REVIEW_REQUIRED"))

    def test_mapping_rejects_automatic_romanization_and_applies_approved_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mapping.json"
            path.write_text(json.dumps({"mappings": [{"feature_key": "x", "name_en": "Verified", "status": "APPROVED"}]}), encoding="utf-8")
            mapping, digest = load_approved_bilingual_mapping(path)
            self.assertEqual(len(digest), 64)
            output = apply_bilingual_mapping([{"type": "Feature", "properties": {"stable_id": "x", "name": "한글"}, "geometry": None}], mapping)
            self.assertEqual((output[0]["properties"]["name"], output[0]["properties"]["name_ko"], output[0]["properties"]["name_en"]), ("한글\nVerified", "한글", "Verified"))
            path.write_text(json.dumps({"mappings": [{"feature_key": "x", "name_en": "Candidate", "status": "ROMANIZATION_CANDIDATE"}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "forbidden"):
                load_approved_bilingual_mapping(path)

    def test_bilingual_composer_uses_source_english_and_preserves_explicit_fallback(self):
        geometry = {"type": "Point", "coordinates": [0, 0]}
        output = apply_bilingual_mapping([
            {"id": "a", "properties": {"stable_id": "a", "name": "광주", "name:ko": "광주", "name:en": "Gwangju"}, "geometry": geometry},
            {"id": "b", "properties": {"stable_id": "b", "name": "한글만"}, "geometry": geometry},
            {"id": "c", "properties": {"stable_id": "c", "name": "English", "name:en": "English"}, "geometry": geometry},
        ], {})
        by_id = {row["properties"]["stable_id"]: row["properties"] for row in output}
        self.assertEqual(by_id["a"]["name"], "광주\nGwangju")
        self.assertEqual(by_id["b"]["name"], "한글만")
        self.assertNotIn("name_en", by_id["b"])
        self.assertEqual(by_id["c"]["name"], "English")

    def test_source_english_takes_precedence_over_reviewed_missing_value_mapping(self):
        output = apply_bilingual_mapping([
            {"id": "a", "properties": {"stable_id": "a", "name": "광주", "name:en": "Gwangju"}, "geometry": None},
        ], {"a": {"name_en": "Mapping Must Not Override", "status": "APPROVED"}})
        self.assertEqual(output[0]["properties"]["name"], "광주\nGwangju")
        self.assertNotIn("bilingual_mapping_status", output[0]["properties"])

    def test_kwj_reviewed_bilingual_mapping_is_declared_and_complete(self):
        root = Path(__file__).parents[1]
        profile = json.loads((root / "cities/KWJ/map.json").read_text(encoding="utf-8"))
        reference = profile["labels"]["bilingual_mapping"]
        mapping, digest = load_approved_bilingual_mapping(root / reference)
        self.assertEqual((len(mapping), len(digest)), (14, 64))
        features = [{"id": key, "properties": {"stable_id": key, "name": f"한국어-{index}"}, "geometry": None} for index, key in enumerate(mapping)]
        output = apply_bilingual_mapping(features, mapping)
        self.assertEqual(sum("\n" in row["properties"]["name"] for row in output), 14)

    def test_bilingual_mapping_fails_on_unresolved_stable_id(self):
        with self.assertRaisesRegex(ValueError, "TARGET_UNRESOLVED"):
            apply_bilingual_mapping([{"id": "a", "properties": {"stable_id": "a", "name": "광주"}, "geometry": None}], {"missing": {"name_en": "Missing", "status": "APPROVED"}})

    def test_retained_mapgen_place_categories_route_to_canonical_label_layers(self):
        geometry = {"type": "Point", "coordinates": [0, 0]}
        labels = normalize_labels([
            {"id": "city", "properties": {"name": "도시", "place": "city"}, "geometry": geometry},
            {"id": "suburb", "properties": {"name": "구", "place": "borough"}, "geometry": geometry},
            {"id": "neighborhood", "properties": {"name": "동", "place": "neighbourhood"}, "geometry": geometry},
        ])
        routed = route_canonical_label_layers(labels)
        self.assertEqual({key: [row["properties"]["stable_id"] for row in value] for key, value in routed.items()}, {"city_labels": ["city"], "suburb_labels": ["suburb"], "neighborhood_labels": ["neighborhood"]})
        with self.assertRaisesRegex(ValueError, "place category"):
            route_canonical_label_layers(normalize_labels([{"id": "bad", "properties": {"name": "X", "place": "island"}, "geometry": geometry}]))

    def test_generic_labels_only_cannot_pass_canonical_metadata_validation(self):
        profile = json.loads((Path(__file__).parents[1] / "cities" / "SEL" / "map.json").read_text())
        metadata = {"maxzoom": 15, "vector_layers": [{"id": "buildings", "fields": {"height": "Number"}}, {"id": "water", "fields": {}}, {"id": "landuse", "fields": {"kind": "String"}}, {"id": "labels", "fields": {"name": "String"}}], "tilestats": {"layers": [{"layer": "buildings", "count": 1}, {"layer": "water", "count": 1}, {"layer": "landuse", "count": 1}, {"layer": "labels", "count": 1}]}}
        self.assertEqual(validate_pmtiles_metadata(profile, metadata)["status"], "FAIL")

    def test_manifest_validator_rejects_missing_required_provenance(self):
        self.assertEqual(validate_stage1_manifest({"city": "SEL"})["status"], "FAIL")

    def test_binary_osm_pbf_uses_legacy_osmium_adapter_not_json_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); pbf = self._write_tiny_pbf(root)
            result = load_osm_pbf_buildings(pbf, workdir=root / "work")
            self.assertEqual((result.lineage["source_type"], result.lineage["adapter"]), ("OSM_PBF", "osmium_tags_filter_export"))
            self.assertTrue(any(item.get("properties", {}).get("building") == "yes" for item in result.features))

    def test_binary_osm_pbf_bbox_first_adapter_preserves_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); pbf = self._write_tiny_pbf(root)
            result = load_osm_pbf_buildings(pbf, workdir=root / "work", bbox=(-1, -1, 2, 2))
            self.assertEqual(result.lineage["adapter"], "osmium_bbox_extract_tags_filter_export")
            self.assertTrue(any(item.get("properties", {}).get("building") == "yes" for item in result.features))

    def test_approved_label_override_preserves_all_canonical_routes(self):
        geometry = {"type": "Point", "coordinates": [0, 0]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "override.json"
            path.write_text(json.dumps({"schema_version": "override/v1", "override_id": "fixture-label", "city": "SEL", "target_version": "fixture", "domain": "label", "target": {"object_ids": ["city", "suburb", "neighborhood"], "spatial_scope": None}, "after": {"name_en": "Approved"}, "reason": {"source": "creator", "verified_on": "2026-08-21", "notes": None}, "validation": {"result": "PASS", "audit_id": "fixture"}, "approval": {"record_id": "approved", "approved_at": "2026-08-21"}, "rollback": {"method": "fixture", "baseline_sha256": None}}), encoding="utf-8")
            labels = normalize_labels([{"id": "city", "properties": {"name": "시", "place": "city"}, "geometry": geometry}, {"id": "suburb", "properties": {"name": "구", "place": "borough"}, "geometry": geometry}, {"id": "neighborhood", "properties": {"name": "동", "place": "neighbourhood"}, "geometry": geometry}])
            overrides, report = load_approved_label_override(path)
            applied, metrics = apply_label_override(labels, overrides)
            routed = route_canonical_label_layers(applied)
            self.assertEqual(({key: value[0]["properties"]["name_en"] for key, value in routed.items()}, report["record_count"], metrics["applied_count"]), ({"city_labels": "Approved", "suburb_labels": "Approved", "neighborhood_labels": "Approved"}, 3, 3))
            with self.assertRaisesRegex(ValueError, "USER_LABEL_OVERRIDE_TARGET_UNRESOLVED"):
                apply_label_override(labels, {"missing": {"name": "No"}})

    def test_creator_exclusion_requires_explicit_ids_and_never_uses_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selection.json"
            path.write_text(json.dumps({"stable_ids": ["b", "a"]}), encoding="utf-8")
            ids, report = load_creator_exclusion(path)
            kept, metrics = apply_feature_exclusions([{"properties": {"stable_id": "a"}}, {"properties": {"stable_id": "b"}}], ids)
            self.assertEqual((report["record_count"], len(kept), metrics["excluded_count"]), (2, 0, 2))
            path.write_text(json.dumps({"historical_resolved_removal_id_count": 106}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "USER_CREATOR_OVERRIDE_REQUIRED"):
                load_creator_exclusion(path)

    def test_pmtiles_toolchain_commands_are_legacy_compatible(self):
        base = Path("work/base.mbtiles"); source = Path("work/buildings.geojson"); output = Path("work/SEL.pmtiles")
        command = tippecanoe_command(output=base, layers={"buildings": source, "water": Path("work/water.geojson")}, name="SEL Basemap")
        self.assertEqual(command[:7], ("tippecanoe", "-o", "work/base.mbtiles", "-Z0", "-z15", "--force", "--no-tile-size-limit"))
        self.assertEqual(pmtiles_convert_command(base, output), ("pmtiles", "convert", "work/base.mbtiles", "work/SEL.pmtiles"))
        self.assertIn("foundations:work/buildings.geojson", foundation_command(output=base, source=source, name="TAE Foundations", minimum_zoom=8))
        self.assertEqual(osmium_command("city.pbf", "roads.pbf", selector="w/highway=primary")[0:2], ("osmium", "tags-filter"))

    def test_public_primary_subset_consumes_only_approved_inputs(self):
        records = self._tae_record({"A16": "12", "A26": "4"})
        geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mapping = root / "mapping.json"; mapping.write_text(json.dumps({"mappings": [{"feature_key": "label", "name_en": "Verified", "status": "APPROVED"}]}), encoding="utf-8")
            exclusion = root / "exclude.json"; exclusion.write_text(json.dumps({"stable_ids": [records[0].merged_id]}), encoding="utf-8")
            result = build_subset(merged_buildings=records, height_policy=TAE_RC2_HEIGHT_POLICY, foundation_policy=TAE_LEGACY_FOUNDATION_POLICY, road_features=[{"id": "road", "properties": {"highway": "primary"}, "geometry": geometry}], water_features=[{"id": "water", "properties": {"natural": "water"}, "geometry": geometry}], park_features=[{"id": "park", "properties": {"leisure": "park"}, "geometry": geometry}], label_features=[{"id": "label", "properties": {"name": "한글", "place": "neighbourhood"}, "geometry": geometry}], bilingual_mapping=mapping, building_exclusion=exclusion)
            self.assertEqual((len(result.buildings), result.labels["neighborhood_labels"][0]["properties"]["name_en"], len(result.foundations)), (0, "Verified", 0))
            self.assertEqual(result.provenance["building_exclusion"]["excluded_count"], 1)

    def test_source_to_output_orchestrator_calls_executor_validator_and_manifest(self):
        profile = json.loads((Path(__file__).parents[1] / "cities" / "SEL" / "map.json").read_text())
        geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = self._write_tiny_pbf(root)
            for name in ("roads", "water", "parks"):
                (root / f"{name}.json").write_text(json.dumps({"features": [{"id": name, "properties": {"highway": "primary", "natural": "water", "leisure": "park"}, "geometry": geometry}]}), encoding="utf-8")
            (root / "labels.json").write_text(json.dumps({"features": [{"id": "city", "properties": {"name": "도시", "place": "city"}, "geometry": geometry}, {"id": "suburb", "properties": {"name": "구", "place": "borough"}, "geometry": geometry}, {"id": "neighborhood", "properties": {"name": "동", "place": "neighbourhood"}, "geometry": geometry}]}), encoding="utf-8")
            mapping = root / "mapping.json"; mapping.write_text(json.dumps({"mappings": [{"feature_key": "city", "name_en": "Verified", "status": "APPROVED"}]}), encoding="utf-8")
            pbf_feature = next(item for item in load_osm_pbf_buildings(source, workdir=root / "inspect").features if item.get("geometry", {}).get("type") in {"Polygon", "MultiPolygon"})
            source_id = str(pbf_feature.get("properties", {}).get("@id", pbf_feature.get("id")))
            exclusion = root / "exclude.json"; exclusion.write_text(json.dumps({"stable_ids": [f"osm:SEL_STAGE1_OSM_PBF_LEGACY_RUNNER:{source_id}"]}), encoding="utf-8")
            label_override = root / "label-override.json"; label_override.write_text(json.dumps({"schema_version": "override/v1", "override_id": "fixture-label", "city": "SEL", "target_version": "fixture", "domain": "label", "target": {"object_ids": ["city"], "spatial_scope": None}, "after": {"name": "서울"}, "reason": {"source": "creator", "verified_on": "2026-08-21", "notes": None}, "validation": {"result": "PASS", "audit_id": "fixture"}, "approval": {"record_id": "fixture-approved", "approved_at": "2026-08-21"}, "rollback": {"method": "fixture", "baseline_sha256": None}}), encoding="utf-8")
            calls = []
            def executor(command, workdir):
                calls.append(command)
                if command[0] == "pmtiles": Path(command[-1]).write_bytes(b"fixture")
                else: Path(command[2]).write_bytes(b"fixture")
            result = run_stage1(profile=profile, city_config={"spatial": {"bbox": [-1, -1, 2, 2]}}, data_root=root, run_directory=root / "run", osm_source=source, public_source=None, road_source=root / "roads.json", water_source=root / "water.json", park_source=root / "parks.json", label_source=root / "labels.json", geometry_ops=OPS, matching_policy=None, height_policy=SEL_FIXED_10M_HEIGHT_POLICY, foundation_policy=TAE_LEGACY_FOUNDATION_POLICY, bilingual_mapping=mapping, building_exclusion=exclusion, label_override=label_override, executor=executor, validator=lambda _: {"status": "PASS"})
            manifest = json.loads(result.manifest.read_text())
            command = " ".join(calls[0])
            self.assertEqual((len(calls), result.base_pmtiles.is_file(), result.foundation_pmtiles.is_file(), result.manifest.is_file()), (4, True, True, True))
            self.assertTrue(all(name in command for name in ("city_labels", "suburb_labels", "neighborhood_labels")))
            self.assertEqual(validate_stage1_manifest(manifest)["status"], "PASS")
            self.assertEqual((manifest["bbox"], manifest["height_policy"]["policy_basis"], manifest["bilingual"]["mapping_sha256"] == __import__("hashlib").sha256(mapping.read_bytes()).hexdigest(), manifest["validation"]["status"]), ([-1, -1, 2, 2], "USER_APPROVED_POLICY", True, "PASS"))
            self.assertEqual((json.loads((root / "run" / "layers" / "buildings.geojson").read_text())["features"], json.loads((root / "run" / "layers" / "foundations.geojson").read_text())["features"], manifest["overrides"]["building_exclusion"]["excluded_count"], manifest["overrides"]["label_override"]["applied_count"], manifest["source_lineage"]["osm"]["source_type"]), ([], [], 1, 1, "OSM_PBF"))

    def test_public_primary_orchestrator_accepts_binary_pbf_osm_side(self):
        profile = json.loads((Path(__file__).parents[1] / "cities" / "TAE" / "map.json").read_text())
        geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); osm_source = self._write_tiny_pbf(root)
            def write(name, features): (root / name).write_text(json.dumps({"features": features}), encoding="utf-8")
            write("public.json", [{"id": "p1", "properties": {"A1": "P1", "A16": "12", "A26": "4"}, "geometry": geometry}])
            write("roads.json", [{"id": "road", "properties": {"highway": "primary"}, "geometry": geometry}]); write("water.json", [{"id": "water", "properties": {"natural": "water"}, "geometry": geometry}]); write("parks.json", [{"id": "park", "properties": {"leisure": "park"}, "geometry": geometry}]); write("labels.json", [{"id": "city", "properties": {"name": "대구", "place": "city"}, "geometry": geometry}, {"id": "suburb", "properties": {"name": "구", "place": "borough"}, "geometry": geometry}, {"id": "neighborhood", "properties": {"name": "동", "place": "neighbourhood"}, "geometry": geometry}])
            mapping = root / "mapping.json"; mapping.write_text(json.dumps({"mappings": [{"feature_key": "city", "name_en": "Daegu", "status": "APPROVED"}]}), encoding="utf-8")
            exclusion = root / "exclude.json"; exclusion.write_text(json.dumps({"stable_ids": ["public:TAE_STAGE1_MOLIT_GIS_BUILDING_RC2:P1"]}), encoding="utf-8")
            calls = []
            def executor(command, workdir):
                calls.append(command); Path(command[-1] if command[0] == "pmtiles" else command[2]).write_bytes(b"fixture")
            metric_ops = PbfFixtureOps()
            output = run_stage1(profile=profile, city_config={"spatial": {"bbox": [-1, -1, 2, 2]}}, data_root=root, run_directory=root / "run", osm_source=osm_source, public_source=root / "public.json", road_source=root / "roads.json", water_source=root / "water.json", park_source=root / "parks.json", label_source=root / "labels.json", geometry_ops=metric_ops, matching_policy=TAE_RC2_LEGACY_POLICY, height_policy=TAE_RC2_HEIGHT_POLICY, foundation_policy=TAE_LEGACY_FOUNDATION_POLICY, bilingual_mapping=mapping, building_exclusion=exclusion, executor=executor, validator=lambda _: {"status": "PASS"}, transform=lambda x, y, *_: (x, y), allocation_context=AllocationPreparationContext((AllocationUsageFeature(geometry, {"amenity": "school"}),)), allocation_geometry_ops=metric_ops)
            manifest = json.loads(output.manifest.read_text())
            self.assertEqual((len(calls), manifest["building_strategy"], manifest["source_lineage"]["osm"]["source_type"], manifest["metrics"]["matched_pair_count"]), (4, "PUBLIC_PRIMARY_OSM_SUPPLEMENT", "OSM_PBF", 1))
            self.assertEqual((output.allocation_inventory.metrics["excluded_count"], output.allocation_inventory.metrics["final_approved"]), (1, True))
