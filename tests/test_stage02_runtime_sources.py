import copy
import hashlib
import importlib.util
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from pipeline.stage02_commute.contracts import OSRMRuntimeConfig, Stage1OutputReference, Stage2SourceType, TypedSourceReceipt, preflight_required_receipts
from pipeline.stage02_commute.handoffs import run_b2
from pipeline.stage02_commute.production import run_stage2
from pipeline.stage02_commute.sources import (
    Stage2NormalizedSources, Stage2SourceRuntime, build_normalized_sources_from_runtime,
)


ROOT = Path(__file__).resolve().parents[1]
HAS_GEOSPATIAL_RUNTIME = importlib.util.find_spec("geopandas") is not None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _geojson(features):
    return json.dumps({"type": "FeatureCollection", "features": features}, sort_keys=True)


def _feature(properties, coordinates):
    return {"type": "Feature", "properties": properties, "geometry": {"type": "Polygon", "coordinates": [coordinates]}}


def _semantic(normalized: Stage2NormalizedSources) -> str:
    value = {
        "grids": [asdict(row) for row in normalized.grid_demand_records],
        "zones": [
            {
                "feature_id": row.feature_id,
                "geometry": row.geometry.__geo_interface__,
                "source_crs": row.source_crs,
                "longitude": row.longitude,
                "latitude": row.latitude,
                "zone_name": row.zone_name,
                "source_receipt_id": row.source_receipt_id,
            }
            for row in normalized.zone_records
        ],
        "od": [asdict(row) for row in normalized.od_records],
        "metrics": normalized.source_metrics,
        "provenance": normalized.source_provenance,
    }
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@unittest.skipUnless(HAS_GEOSPATIAL_RUNTIME, "requires the documented Stage 2 GIS runtime")
class Stage2RawRuntimeSourceTests(unittest.TestCase):
    def _fixture(self):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        files = {
            "resident": root / "resident.csv",
            "employment": root / "employment.csv",
            "grid": root / "grid.geojson",
            "admin": root / "admin.geojson",
            "od": root / "od.csv",
            "codebook": root / "codebook.csv",
        }
        files["resident"].write_bytes("2024,G1,to_in_001,10\n2024,G2,to_in_001,10\n".encode("cp949"))
        files["employment"].write_bytes("2024,G1,to_em_020,8\n2024,G2,to_em_020,12\n".encode("cp949"))
        files["grid"].write_text(_geojson([
            _feature({"GRID_CD": "G1"}, [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]),
            _feature({"GRID_CD": "G2"}, [[1.1, 0], [2.1, 0], [2.1, 1], [1.1, 1], [1.1, 0]]),
        ]), encoding="utf-8")
        files["admin"].write_text(_geojson([
            _feature({"ADM_CD": "ZA", "ADM_NM": "Zone A"}, [[-0.1, -0.1], [1.05, -0.1], [1.05, 1.1], [-0.1, 1.1], [-0.1, -0.1]]),
            _feature({"ADM_CD": "ZB", "ADM_NM": "Zone B"}, [[1.05, -0.1], [2.2, -0.1], [2.2, 1.1], [1.05, 1.1], [1.05, -0.1]]),
        ]), encoding="utf-8")
        files["od"].write_text("o_admdong_cd,d_admdong_cd,cnt\nA,A,5\nA,B,5\nB,A,5\nB,B,5\nA,X,1\n", encoding="utf-8-sig")
        files["codebook"].write_text("source_zone_code,canonical_zone_id,zone_name,is_internal\nA,ZA,Zone A,true\nB,ZB,Zone B,true\nX,ZX,Outside,false\n", encoding="utf-8-sig")
        rows = [
            (Stage2SourceType.SGIS_RESIDENT_GRID, "resident", "SGIS_100M_LEGACY_CSV"),
            (Stage2SourceType.SGIS_EMPLOYMENT_GRID, "employment", "SGIS_100M_LEGACY_CSV"),
            (Stage2SourceType.SGIS_GRID_BOUNDARY, "grid", "SGIS_GRID_BOUNDARY"),
            (Stage2SourceType.ADMIN_ZONE_BOUNDARY, "admin", "ADMIN_BOUNDARY"),
            (Stage2SourceType.COMMUTE_OD, "od", "KTDB_PURPOSE_OD_CSV"),
            (Stage2SourceType.COMMUTE_OD_CODEBOOK, "codebook", "KTDB_ZONE_CODEBOOK_CSV"),
        ]
        receipts = tuple(TypedSourceReceipt(kind, source_id, "fixture-v1", "test", fmt, True, "APPROVED", f"${{SUBWAY_BUILDER_DATA}}/{files[source_id].name}", _sha(files[source_id]), "EPSG:4326") for kind, source_id, fmt in rows)
        runtime = Stage2SourceRuntime(receipts, root, (-1.0, -1.0, 3.0, 2.0))
        profile = copy.deepcopy(json.loads((ROOT / "cities" / "SEL" / "commute.json").read_text()))
        receipt_by_type = {receipt.source_type: receipt for receipt in receipts}
        profile["production"]["source_receipts"] = [
            {
                "source_type": row["source_type"], "source_id": receipt_by_type[Stage2SourceType(row["source_type"])].source_id,
                "version": "fixture-v1", "provider": "test", "format": receipt_by_type[Stage2SourceType(row["source_type"])].format,
                "required": row["required"], "approval_status": "APPROVED", "path_template": receipt_by_type[Stage2SourceType(row["source_type"])].path_template,
                "expected_sha256": receipt_by_type[Stage2SourceType(row["source_type"])].expected_sha256,
            }
            if Stage2SourceType(row["source_type"]) in receipt_by_type else row
            for row in profile["production"]["source_receipts"]
        ]
        return temporary, runtime, profile

    def test_raw_runtime_composition_uses_actual_readers_reconciliation_and_constructor(self):
        temporary, runtime, _ = self._fixture()
        self.addCleanup(temporary.cleanup)
        with patch("pipeline.stage02_commute.sources.load_runtime_source", wraps=__import__("pipeline.stage02_commute.sources", fromlist=["load_runtime_source"]).load_runtime_source) as loader, \
             patch("pipeline.stage02_commute.sources.reconcile_grid_admin", wraps=__import__("pipeline.stage02_commute.sources", fromlist=["reconcile_grid_admin"]).reconcile_grid_admin) as spatial, \
             patch("pipeline.stage02_commute.sources.reconcile_od_codebook", wraps=__import__("pipeline.stage02_commute.sources", fromlist=["reconcile_od_codebook"]).reconcile_od_codebook) as od, \
             patch("pipeline.stage02_commute.sources.build_normalized_sources", wraps=__import__("pipeline.stage02_commute.sources", fromlist=["build_normalized_sources"]).build_normalized_sources) as construct:
            result = run_b2(runtime=runtime)
        self.assertIsInstance(result, Stage2NormalizedSources)
        self.assertEqual(loader.call_count, 6)
        spatial.assert_called_once(); od.assert_called_once(); construct.assert_called_once()
        self.assertEqual([row.zone_id for row in result.grid_demand_records], ["ZA", "ZB"])
        self.assertEqual(sum(row.resident_source_value for row in result.grid_demand_records), 20)
        self.assertEqual(sum(row.employment_source_value for row in result.grid_demand_records), 20)
        self.assertIn(("ZA", "ZA"), {(row.origin_zone_id, row.destination_zone_id) for row in result.od_records})
        self.assertIn(("ZA", "ZB"), {(row.origin_zone_id, row.destination_zone_id) for row in result.od_records})
        self.assertIn("INTERNAL_EXTERNAL", {row.classification for row in result.od_records})

    def test_preflight_uses_the_same_runtime_receipts_that_b2_parses(self):
        temporary, runtime, profile = self._fixture()
        self.addCleanup(temporary.cleanup)
        self.assertEqual(preflight_required_receipts(profile, runtime_receipts=runtime.receipts, source_types={r.source_type for r in runtime.receipts}), [])
        result = build_normalized_sources_from_runtime(runtime)
        self.assertEqual(set(result.source_provenance), {receipt.source_id for receipt in runtime.receipts})
        incomplete = Stage2SourceRuntime(runtime.receipts[1:], runtime.data_root, runtime.grid_bbox)
        self.assertEqual(preflight_required_receipts(profile, runtime_receipts=incomplete.receipts, source_types={r.source_type for r in runtime.receipts}), ["MISSING_SGIS_RESIDENT_SOURCE"])
        with self.assertRaisesRegex(Exception, "MISSING_STAGE2_RUNTIME_SOURCE"):
            run_b2(runtime=incomplete)

    def test_invalid_runtime_receipt_fails_deterministically_without_fallback(self):
        temporary, runtime, _ = self._fixture()
        self.addCleanup(temporary.cleanup)
        invalid = Stage2SourceRuntime((replace(runtime.receipts[0], expected_sha256="0" * 64), *runtime.receipts[1:]), runtime.data_root, runtime.grid_bbox)
        with self.assertRaisesRegex(ValueError, "STAGE2_SOURCE_SHA256_MISMATCH"):
            run_b2(runtime=invalid)

    def test_run_stage2_accepts_runtime_context_and_cannot_bypass_preflight_with_constructor_kwargs(self):
        temporary, runtime, profile = self._fixture()
        self.addCleanup(temporary.cleanup)
        stage1 = Stage1OutputReference(Path(temporary.name) / "manifest.json", Path(temporary.name) / "buildings.json", "0" * 64, "SEL")
        config = OSRMRuntimeConfig("http://localhost:5000", "driving", 1, 1, 1, 1, "CHECKPOINT")
        with patch("pipeline.stage02_commute.production.compose_stage2", return_value="composed") as compose:
            self.assertEqual(run_stage2(profile=profile, stage1_output=stage1, source_root=runtime.data_root, work_root=runtime.data_root, output_root=runtime.data_root, runtime_config=config, source_runtime=runtime), "composed")
            self.assertIs(compose.call_args.kwargs["b2_runtime"], runtime)
        with self.assertRaisesRegex(ValueError, "MISSING_"):
            run_stage2(profile=profile, stage1_output=stage1, source_root=runtime.data_root, work_root=runtime.data_root, output_root=runtime.data_root, runtime_config=config, b2_kwargs={"grid_demand_records": ()})

    def test_raw_runtime_two_run_semantic_determinism(self):
        temporary, runtime, _ = self._fixture()
        self.addCleanup(temporary.cleanup)
        first, second = run_b2(runtime=runtime), run_b2(runtime=runtime)
        self.assertEqual(_semantic(first), _semantic(second))
        self.assertEqual(hashlib.sha256(_semantic(first).encode()).hexdigest(), hashlib.sha256(_semantic(second).encode()).hexdigest())
