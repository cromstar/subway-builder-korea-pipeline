import hashlib
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.stage02_commute.contracts import Stage2SourceType, TypedSourceReceipt
from pipeline.stage02_commute.sources import (
    BoundaryRecord, CodebookRecord, GridDemandRecord, GridValueRecord, NormalizedODRecord,
    Stage2ReconciliationError, Stage2SourceSchemaError, dispatch_source,
    build_normalized_sources,
    load_runtime_source,
    load_commute_od, load_od_codebook, load_sgis_metric_csv,
    load_grid_boundary,
    reconcile_grid_admin, reconcile_od_codebook,
)


def receipt(source_type, format):
    return TypedSourceReceipt(Stage2SourceType(source_type), "fixture", "v1", "test", format, True, "APPROVED", "${SUBWAY_BUILDER_DATA}/fixture", "0" * 64)


class Point:
    def __init__(self, x, y): self.x, self.y = x, y


class Zone:
    def __init__(self, west, south, east, north): self.bounds = (west, south, east, north)
    def covers(self, point):
        west, south, east, north = self.bounds
        return west <= point.x <= east and south <= point.y <= north


class Stage2SourceTests(unittest.TestCase):
    def test_sgis_cp949_resident_and_employment_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sgis.csv"
            path.write_bytes("2024,G2,to_in_001,7\n2024,G1,to_in_001,3\n2024,G1,to_em_020,5\n".encode("cp949"))
            resident = dispatch_source(receipt("SGIS_RESIDENT_GRID", "SGIS_100M_LEGACY_CSV"), path)
            employment = dispatch_source(receipt("SGIS_EMPLOYMENT_GRID", "SGIS_100M_LEGACY_CSV"), path)
            self.assertEqual([(x.grid_id, x.value) for x in resident], [("G1", 3), ("G2", 7)])
            self.assertEqual([(x.grid_id, x.value) for x in employment], [("G1", 5)])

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
