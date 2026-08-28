import hashlib
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from pipeline.stage02_commute.contracts import Stage2SourceType, TypedSourceReceipt
from pipeline.stage02_commute.sources import (
    AllocationGeometryRecord, BoundaryRecord, CodebookRecord, GridDemandRecord, GridValueRecord, NormalizedODRecord,
    Stage2ReconciliationError, Stage2SourceSchemaError, ZoneCentroidRecord, classify_codebook_map_scope, classify_codebook_map_scope_by_geometry, dispatch_source,
    build_normalized_sources,
    load_runtime_source,
    load_commute_od, load_ktdb_zone_centroids, load_od_codebook, load_sgis_metric_csv,
    load_grid_boundary,
    reconcile_grid_admin, reconcile_grid_ktdb_allocation, reconcile_od_codebook,
)


def receipt(source_type, format):
    return TypedSourceReceipt(Stage2SourceType(source_type), "fixture", "v1", "test", format, True, "APPROVED", "${SUBWAY_BUILDER_DATA}/fixture", "0" * 64)


def receipt_with_options(source_type, format, options):
    return TypedSourceReceipt(Stage2SourceType(source_type), "fixture", "v1", "test", format, True, "APPROVED", "${SUBWAY_BUILDER_DATA}/fixture", "0" * 64, parser_options=options)


class Point:
    def __init__(self, x, y): self.x, self.y = x, y


class Zone:
    def __init__(self, west, south, east, north): self.bounds = (west, south, east, north)
    def covers(self, point):
        west, south, east, north = self.bounds
        return west <= point.x <= east and south <= point.y <= north


class Stage2SourceTests(unittest.TestCase):
    def test_ktdb_centroid_scope_classification_is_id_keyed_deterministic_and_inclusive(self):
        codebook = (
            CodebookRecord("A", "A", "obsolete name one", True, "book", "book:1", "1"),
            CodebookRecord("B", "B", "obsolete name two", True, "book", "book:2", "1"),
            CodebookRecord("X", "X", "aggregate", False, "book", "book:3", "2"),
        )
        centroids = (
            ZoneCentroidRecord("B", 2.0, 1.0, "EPSG:4326", "centroid", "centroid:2"),
            ZoneCentroidRecord("A", 0.0, 0.0, "EPSG:4326", "centroid", "centroid:1"),
        )
        classified, metrics = classify_codebook_map_scope(reversed(codebook), reversed(centroids), bbox=(0.0, 0.0, 1.0, 1.0))
        self.assertEqual([(row.source_zone_code, row.source_scope, row.map_scope) for row in classified], [("A", "1", "MAP_INTERNAL"), ("B", "1", "OUT_OF_BBOX_SCOPE1"), ("X", "2", "EXTERNAL_AGGREGATE")])
        self.assertEqual(metrics["centroid_zone_ids_matched"], 2)
        self.assertEqual(metrics["scope2_external_zones"], 1)

    def test_scope_classification_preserves_exact_codebook_hierarchy(self):
        row = CodebookRecord("A", "A", "A B C", True, "book", "book:1", "1", None, ("A", "B", "C"))
        centroid = ZoneCentroidRecord("A", 0.0, 0.0, "EPSG:4326", "centroid", "centroid:1")
        classified, _ = classify_codebook_map_scope((row,), (centroid,), bbox=(-1, -1, 1, 1))
        self.assertEqual(classified[0].administrative_hierarchy, ("A", "B", "C"))

    def test_polygon_scope_evidence_precedes_centroid_and_marks_partial_internal(self):
        from shapely.geometry import box
        rows = (CodebookRecord("A", "A", "A B C", True, "book", "book:1", "1", None, ("A", "B", "C")), CodebookRecord("X", "X", "external", False, "book", "book:2", "2"))
        geometry = (AllocationGeometryRecord("g", box(-1, -1, .5, .5), "EPSG:4326", ("A", "B", "C"), "geometry"),)
        classified, metrics = classify_codebook_map_scope_by_geometry(rows, geometry, bbox=(0, 0, 1, 1))
        self.assertEqual([row.map_scope for row in classified], ["MAP_INTERNAL", "EXTERNAL_AGGREGATE"])
        self.assertEqual(metrics["scope1_partially_internal"], 1)

    def test_ktdb_centroid_classifier_rejects_missing_duplicate_and_unknown_ids(self):
        codebook = (CodebookRecord("A", "A", "A", True, "book", "book:1", "1"),)
        centroid = ZoneCentroidRecord("A", 0.0, 0.0, "EPSG:4326", "centroid", "centroid:1")
        with self.assertRaisesRegex(Stage2ReconciliationError, "DUPLICATE_KTDB_CENTROID_ZONE_ID"):
            classify_codebook_map_scope(codebook, (centroid, centroid), bbox=(-1, -1, 1, 1))
        with self.assertRaisesRegex(Stage2ReconciliationError, "MISSING_KTDB_SCOPE1_CENTROID"):
            classify_codebook_map_scope(codebook, (), bbox=(-1, -1, 1, 1))
        unknown = ZoneCentroidRecord("UNKNOWN", 0.0, 0.0, "EPSG:4326", "centroid", "centroid:2")
        with self.assertRaisesRegex(Stage2ReconciliationError, "UNKNOWN_KTDB_CENTROID_ZONE_ID"):
            classify_codebook_map_scope(codebook, (centroid, unknown), bbox=(-1, -1, 1, 1))

    def test_ktdb_centroid_reader_transforms_declared_crs_and_rejects_duplicate_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "network.in"
            path.write_bytes("t 노드 init\na* Z1 126.9 35.1 0\n".encode("cp949"))
            configured = TypedSourceReceipt(Stage2SourceType.KTDB_ZONE_CENTROID, "centroid", "v1", "KTDB", "KTDB_EMME_NETWORK_CENTROIDS", True, "APPROVED", "${SUBWAY_BUILDER_DATA}/fixture", "0" * 64, "EPSG:4326", parser_options={"record_prefix": "a*", "zone_id_field_position": 1, "x_field_position": 2, "y_field_position": 3, "encoding": "cp949"})
            rows = load_ktdb_zone_centroids(configured, path)
            self.assertEqual((rows[0].source_zone_code, rows[0].longitude, rows[0].latitude), ("Z1", 126.9, 35.1))
            path.write_bytes("a* Z1 126.9 35.1\na* Z1 126.8 35.2\n".encode("cp949"))
            with self.assertRaisesRegex(Stage2ReconciliationError, "DUPLICATE_KTDB_CENTROID_ZONE_ID"):
                load_ktdb_zone_centroids(configured, path)

    def test_sgis_cp949_resident_and_employment_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sgis.csv"
            path.write_bytes("2024,G2,to_in_001,7\n2024,G1,to_in_001,3\n2024,G1,to_em_020,5\n".encode("cp949"))
            resident = dispatch_source(receipt("SGIS_RESIDENT_GRID", "SGIS_100M_LEGACY_CSV"), path)
            employment = dispatch_source(receipt("SGIS_EMPLOYMENT_GRID", "SGIS_100M_LEGACY_CSV"), path)
            self.assertEqual([(x.grid_id, x.value) for x in resident], [("G1", 3), ("G2", 7)])
            self.assertEqual([(x.grid_id, x.value) for x in employment], [("G1", 5)])

    def test_dispatch_applies_typed_admin_parser_options(self):
        configured = receipt_with_options(
            "ADMIN_ZONE_BOUNDARY", "SGIS_ADMIN_SHAPEFILE",
            {"zone_code_field": "DISTRICT_I", "zone_name_field": "DISTRICT_N", "hierarchy_field": "DISTRICT_T", "hierarchy_values": ["4"]},
        )
        with patch("pipeline.stage02_commute.sources.load_admin_boundary", return_value=()) as loader:
            dispatch_source(configured, Path("not-used"))
        self.assertEqual(loader.call_args.kwargs["zone_code_field"], "DISTRICT_I")
        self.assertEqual(loader.call_args.kwargs["zone_name_field"], "DISTRICT_N")
        self.assertEqual(loader.call_args.kwargs["hierarchy_field"], "DISTRICT_T")
        self.assertEqual(loader.call_args.kwargs["hierarchy_values"], ["4"])

    def test_runtime_source_resolution_hash_and_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); source = root / "fixture"; source.write_bytes("2024,G1,to_in_001,3\n".encode("cp949"))
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            row = TypedSourceReceipt(Stage2SourceType.SGIS_RESIDENT_GRID, "fixture", "v", "test", "SGIS_100M_LEGACY_CSV", True, "APPROVED", "${SUBWAY_BUILDER_DATA}/fixture", digest)
            self.assertEqual(load_runtime_source(row, data_root=root)[0].value, 3)

    def test_sgis_schema_duplicate_and_missing_crs_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sgis.csv"; path.write_bytes("2024,G1,to_in_001,1\n2024,G1,to_in_001,2\n".encode("cp949"))
            with self.assertRaisesRegex(Stage2ReconciliationError, "DUPLICATE_GRID_KEY"):
                load_sgis_metric_csv(receipt("SGIS_RESIDENT_GRID", "SGIS_100M_LEGACY_CSV"), path, metric_code="to_in_001", metric_name="resident")
        with self.assertRaisesRegex(Stage2SourceSchemaError, "DISPATCH"):
            load_sgis_metric_csv(receipt("COMMUTE_OD", "OD_TABLE"), Path("not-used"), metric_code="to_in_001", metric_name="resident")
        no_crs = type("NoCrs", (), {"crs": None})()
        with patch("pipeline.stage02_commute.sources._read_vector", return_value=no_crs):
            with self.assertRaisesRegex(Stage2SourceSchemaError, "MISSING_SOURCE_CRS"):
                load_grid_boundary(receipt("SGIS_GRID_BOUNDARY", "SGIS_100M_SHAPEFILE"), Path("not-used"))

    def test_grid_admin_centroid_reconciliation_preserves_raw_totals_without_scaling(self):
        resident = (GridValueRecord("A", 7, "resident", "r", "r:1"), GridValueRecord("B", 2, "resident", "r", "r:2"))
        jobs = (GridValueRecord("A", 3, "employment", "j", "j:1"), GridValueRecord("B", 4, "employment", "j", "j:2"))
        grids = (BoundaryRecord("A", Point(0, 0), "EPSG:4326", 0, 0), BoundaryRecord("B", Point(2, 0), "EPSG:4326", 2, 0), BoundaryRecord("C", Point(5, 0), "EPSG:4326", 5, 0))
        zones = (BoundaryRecord("Z1", Zone(-1, -1, 1, 1), "EPSG:4326"), BoundaryRecord("Z2", Zone(1, -1, 3, 1), "EPSG:4326"))
        output, metrics = reconcile_grid_admin(resident, jobs, grids, zones, bbox=(-1, -1, 3, 1))
        self.assertEqual([(x.grid_id, x.zone_id, x.resident_source_value, x.employment_source_value) for x in output], [("A", "Z1", 7, 3), ("B", "Z2", 2, 4)])
        self.assertEqual(metrics["resident_source_total"], 9); self.assertEqual(metrics["employment_source_total"], 7)
        self.assertEqual(metrics["retained_bbox_count"], 2); self.assertEqual(metrics["dropped_bbox_count"], 1)

    def test_exact_hierarchy_allocation_is_inclusive_deterministic_and_fails_closed(self):
        from shapely.geometry import Point as ShapelyPoint, box
        resident = (GridValueRecord("G1", 7, "resident", "r", "r:1"),)
        employment = (GridValueRecord("G1", 3, "employment", "j", "j:1"),)
        grids = (BoundaryRecord("G1", ShapelyPoint(0, 0), "EPSG:4326", 0, 0),)
        codebook = (CodebookRecord("source-a", "Z1", "A B C", True, "book", "book:1", "1", None, ("A", "B", "C")),)
        geometries = (AllocationGeometryRecord("official-1", box(0, 0, 1, 1), "EPSG:4326", ("A", "B", "C"), "geometry"),)
        rows, zones, metrics = reconcile_grid_ktdb_allocation(resident, employment, grids, geometries, codebook, bbox=(0, 0, 1, 1))
        self.assertEqual([(row.grid_id, row.zone_id) for row in rows], [("G1", "Z1")])
        self.assertEqual([row.feature_id for row in zones], ["Z1"])
        self.assertEqual(metrics["membership_rule"], "GRID_REPRESENTATIVE_POINT_COVERS_OFFICIAL_ALLOCATION_POLYGON")
        self.assertEqual(metrics["resident_matched_total"], 7)
        missing = (AllocationGeometryRecord("official-2", box(0, 0, 1, 1), "EPSG:4326", ("A", "B", "different"), "geometry"),)
        with self.assertRaisesRegex(Stage2ReconciliationError, "MISSING_KTDB_ALLOCATION_GEOMETRY_HIERARCHY"):
            reconcile_grid_ktdb_allocation(resident, employment, grids, missing, codebook, bbox=(0, 0, 1, 1))

    def test_od_csv_and_codebook_reconciliation_preserves_direction_and_external_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); od = root / "od.csv"; codebook = root / "codebook.csv"
            od.write_text("o_admdong_cd,d_admdong_cd,cnt\nA,A,1\nA,X,2\nX,A,3\nX,Y,4\n", encoding="utf-8-sig")
            codebook.write_text("source_zone_code,canonical_zone_id,zone_name,is_internal\nA,ZA,A,1\nX,ZX,X,0\nY,ZY,Y,false\n", encoding="utf-8-sig")
            rows = load_commute_od(receipt("COMMUTE_OD", "KTDB_PURPOSE_OD_CSV"), od)
            codes = load_od_codebook(receipt("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_CSV"), codebook)
            out, metrics = reconcile_od_codebook(rows, codes)
            self.assertEqual([x.classification for x in out], ["INTERNAL_INTERNAL", "INTERNAL_EXTERNAL", "EXTERNAL_INTERNAL", "EXTERNAL_EXTERNAL"])
            self.assertTrue(out[0].same_zone); self.assertEqual((out[1].origin_source_code, out[2].origin_source_code), ("A", "X"))
            self.assertEqual(metrics["flow_totals_by_classification"]["EXTERNAL_EXTERNAL"], 4)

    def test_unmatched_and_duplicate_codebook_are_not_silent(self):
        rows = (NormalizedODRecord("A", "MISSING", 1, False),)
        codes = (CodebookRecord("A", "ZA", "A", True, "c", "c:1"),)
        out, metrics = reconcile_od_codebook(rows, codes)
        self.assertEqual(out[0].classification, "UNMATCHED"); self.assertEqual(metrics["unmatched_destination_codes"], ("MISSING",))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "c.csv"; path.write_text("source_zone_code,canonical_zone_id,zone_name,is_internal\nA,1,A,true\nA,2,A2,false\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(Stage2ReconciliationError, "DUPLICATE_CODEBOOK_MAPPING"):
                load_od_codebook(receipt("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_CSV"), path)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "od.csv"; path.write_text("o_admdong_cd,d_admdong_cd,cnt\nA,B,not-a-number\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(Stage2SourceSchemaError, "INVALID_OD_FLOW"):
                load_commute_od(receipt("COMMUTE_OD", "KTDB_PURPOSE_OD_CSV"), path)

    def test_generic_xlsx_commute_and_scope_codebook_adapters_preserve_normalized_contract(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); csv_path = root / "od.csv"; xlsx_path = root / "od.xlsx"; codebook_path = root / "codebook.xlsx"
            csv_path.write_text("o_admdong_cd,d_admdong_cd,cnt\n01,02,1.5\n02,01,2\n", encoding="utf-8-sig")
            workbook = Workbook(); sheet = workbook.active; sheet.title = "base-year"
            sheet.append(["origin", "destination", "commute"]); sheet.append(["01", "02", 1.5]); sheet.append(["02", "01", 2])
            workbook.save(xlsx_path)
            workbook = Workbook(); sheet = workbook.active; sheet.title = "zone-system"
            sheet.append(["sido", "sigungu", "dong", "zone", "national", "scope"])
            sheet.append(["A", "A", "A1", "01", "ZA", 1]); sheet.append(["B", "B", "B1", "02", "ZB", 2])
            workbook.save(codebook_path)
            csv_rows = load_commute_od(receipt("COMMUTE_OD", "KTDB_PURPOSE_OD_CSV"), csv_path)
            xlsx_rows = load_commute_od(receipt_with_options("COMMUTE_OD", "KTDB_PURPOSE_OD_XLSX", {"sheet": "base-year", "origin_column": "origin", "destination_column": "destination", "flow_column": "commute"}), xlsx_path)
            self.assertEqual([(row.origin_source_code, row.destination_source_code, row.flow, row.same_zone) for row in xlsx_rows], [(row.origin_source_code, row.destination_source_code, row.flow, row.same_zone) for row in csv_rows])
            codebook = load_od_codebook(receipt_with_options("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_XLSX", {"sheet": "zone-system", "internal_scope_values": [1], "external_scope_values": [2]}), codebook_path)
            self.assertEqual([(row.source_zone_code, row.is_internal) for row in codebook], [("01", True), ("02", False)])
            detailed = load_od_codebook(receipt_with_options("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_XLSX", {"sheet": "zone-system", "internal_scope_values": [1], "external_scope_values": [2], "canonical_zone_id_source": "zone_id"}), codebook_path)
            self.assertEqual([row.canonical_zone_id for row in detailed], ["01", "02"])
            reconciled, metrics = reconcile_od_codebook(xlsx_rows, codebook)
            self.assertEqual([row.classification for row in reconciled], ["INTERNAL_EXTERNAL", "EXTERNAL_INTERNAL"])
            self.assertEqual(metrics["matched_rows"], 2)

    def test_xlsx_adapter_rejects_missing_columns_unknown_scope_and_missing_scope_options(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); od_path = root / "od.xlsx"; codebook_path = root / "codebook.xlsx"
            workbook = Workbook(); sheet = workbook.active; sheet.title = "year"
            sheet.append(["origin", "destination", "not_commute"]); sheet.append(["A", "B", 1]); workbook.save(od_path)
            with self.assertRaisesRegex(Stage2SourceSchemaError, "MISSING_OD_REQUIRED_COLUMNS"):
                load_commute_od(receipt_with_options("COMMUTE_OD", "KTDB_PURPOSE_OD_XLSX", {"sheet": "year", "origin_column": "origin", "destination_column": "destination", "flow_column": "commute"}), od_path)
            workbook = Workbook(); sheet = workbook.active; sheet.title = "zones"
            sheet.append(["sido", "sigungu", "dong", "zone", "national", "scope"]); sheet.append(["A", "A", "A", "1", "1", 3]); workbook.save(codebook_path)
            configured = receipt_with_options("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_XLSX", {"sheet": "zones", "internal_scope_values": [1], "external_scope_values": [2]})
            with self.assertRaisesRegex(Stage2SourceSchemaError, "INVALID_CODEBOOK_ROW"):
                load_od_codebook(configured, codebook_path)
            with self.assertRaisesRegex(Stage2SourceSchemaError, "INVALID_CODEBOOK_SCOPE_OPTIONS"):
                load_od_codebook(receipt_with_options("COMMUTE_OD_CODEBOOK", "KTDB_ZONE_CODEBOOK_XLSX", {"sheet": "zones", "internal_scope_values": [1]}), codebook_path)

    def test_zip_vector_member_selection_is_explicit_and_generic(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); archive = root / "tiles.zip"
            with zipfile.ZipFile(archive, "w") as output:
                for stem in ("tile_a_100M", "tile_b_100M"):
                    for suffix in (".shp", ".shx", ".dbf", ".prj"):
                        output.writestr(stem + suffix, b"fixture")
            selected = receipt_with_options("SGIS_GRID_BOUNDARY", "SGIS_100M_SHAPEFILE", {"member": "tile_b_100M.shp"})
            with patch("pipeline.stage02_commute.sources._geodataframe", return_value="selected") as reader:
                from pipeline.stage02_commute.sources import _read_vector, _vector_member
                self.assertEqual(_read_vector(archive, member=_vector_member(selected)), "selected")
                self.assertTrue(str(reader.call_args.args[0]).endswith("tile_b_100M.shp"))
            with self.assertRaisesRegex(Stage2SourceSchemaError, "AMBIGUOUS_VECTOR_SOURCE"):
                from pipeline.stage02_commute.sources import _read_vector
                _read_vector(archive)

    def test_p0_b3_handoff_is_sorted_and_needs_no_raw_source_reread(self):
        handoff = build_normalized_sources(
            grid_demand_records=(GridDemandRecord("B", "Z", 2, 3, 1, 1, ("x",)), GridDemandRecord("A", "Z", 1, 1, 0, 0, ("y",))),
            zones=(), od_records=(NormalizedODRecord("B", "A", 1, False),),
            sgis_metrics={"resident_source_total": 3}, od_metrics={"input_od_rows": 1},
            receipts=(receipt("SGIS_RESIDENT_GRID", "SGIS_100M_LEGACY_CSV"),),
        )
        self.assertEqual([row.grid_id for row in handoff.grid_demand_records], ["A", "B"])
        self.assertEqual(handoff.source_metrics["sgis"]["resident_source_total"], 3)
        self.assertIn("fixture", handoff.source_provenance)
