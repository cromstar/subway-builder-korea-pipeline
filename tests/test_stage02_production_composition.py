import copy
import hashlib
import importlib.util
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from pipeline.stage01_base_map.allocation_companion import write_allocation_companion
from pipeline.stage01_base_map.allocation_inventory import ALLOCATION_INVENTORY_SCHEMA_VERSION, AllocationInventory, LosslessAllocationBuilding, _signature
from pipeline.stage02_commute.contracts import OSRMRuntimeConfig, Stage1OutputReference, Stage2SourceType, TypedSourceReceipt
from pipeline.stage02_commute.handoffs import Stage2Composition
from pipeline.stage02_commute.production import run_stage2
from pipeline.stage02_commute.sources import Stage2SourceRuntime


ROOT = Path(__file__).resolve().parents[1]
HAS_GEOSPATIAL_RUNTIME = importlib.util.find_spec("geopandas") is not None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _feature(properties, coordinates):
    return {"type": "Feature", "properties": properties, "geometry": {"type": "Polygon", "coordinates": [coordinates]}}


def _geojson(features):
    return json.dumps({"type": "FeatureCollection", "features": features}, sort_keys=True)


def _semantic(result: Stage2Composition) -> str:
    value = {
        "normalized": {
            "grids": [asdict(row) for row in result.normalized.grid_demand_records],
            "zones": [(row.feature_id, row.longitude, row.latitude, row.zone_name) for row in result.normalized.zone_records],
            "od": [asdict(row) for row in result.normalized.od_records],
            "metrics": result.normalized.source_metrics,
            "provenance": result.normalized.source_provenance,
        },
        "balanced": {
            "residents": result.balanced.resident_marginals,
            "jobs": result.balanced.job_marginals,
            "integer_od": sorted((origin, destination, flow) for (origin, destination), flow in result.balanced.integer_od.items()),
        },
        "nodes": [(node.node_id, node.zone_id, node.longitude, node.latitude, node.residents, node.jobs) for node in result.nodes.nodes],
        "node_od": [asdict(row) for row in result.routed.node_od_records],
        "routes": [asdict(row) for row in result.routed.routing_results],
        "signatures": (result.normalized_sources_signature, result.balanced_zone_signature, result.node_signature, result.routed_od_signature),
    }
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@unittest.skipUnless(HAS_GEOSPATIAL_RUNTIME, "requires the documented Stage 2 GIS runtime")
class Stage2ProductionCompositionTests(unittest.TestCase):
    def _fixture(self):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        files = {name: root / filename for name, filename in {
            "resident": "resident.csv", "employment": "employment.csv", "grid": "grid.geojson",
            "admin": "admin.geojson", "od": "od.csv", "codebook": "codebook.csv",
        }.items()}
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
        definitions = (
            (Stage2SourceType.SGIS_RESIDENT_GRID, "resident", "SGIS_100M_LEGACY_CSV"),
            (Stage2SourceType.SGIS_EMPLOYMENT_GRID, "employment", "SGIS_100M_LEGACY_CSV"),
            (Stage2SourceType.SGIS_GRID_BOUNDARY, "grid", "SGIS_GRID_BOUNDARY"),
            (Stage2SourceType.ADMIN_ZONE_BOUNDARY, "admin", "ADMIN_BOUNDARY"),
            (Stage2SourceType.COMMUTE_OD, "od", "KTDB_PURPOSE_OD_CSV"),
            (Stage2SourceType.COMMUTE_OD_CODEBOOK, "codebook", "KTDB_ZONE_CODEBOOK_CSV"),
        )
        receipts = tuple(TypedSourceReceipt(kind, source_id, "fixture-v1", "test", fmt, True, "APPROVED", f"${{SUBWAY_BUILDER_DATA}}/{files[source_id].name}", _sha(files[source_id]), "EPSG:4326") for kind, source_id, fmt in definitions)
        runtime = Stage2SourceRuntime(receipts, root, (-1.0, -1.0, 3.0, 2.0))
        profile = copy.deepcopy(json.loads((ROOT / "cities" / "TAE" / "commute.json").read_text()))
        by_type = {receipt.source_type: receipt for receipt in receipts}
        profile["production"]["source_receipts"] = [
            {"source_type": row["source_type"], "source_id": by_type[Stage2SourceType(row["source_type"])].source_id, "version": "fixture-v1", "provider": "test", "format": by_type[Stage2SourceType(row["source_type"])].format, "required": row["required"], "approval_status": "APPROVED", "path_template": by_type[Stage2SourceType(row["source_type"])].path_template, "expected_sha256": by_type[Stage2SourceType(row["source_type"])].expected_sha256}
            if Stage2SourceType(row["source_type"]) in by_type else row
            for row in profile["production"]["source_receipts"]
        ]
        profile["production"]["normalization_policy"] = {"policy_type": "FIXED_TARGETS", "resident_total_target": 20, "job_total_target": 20, "basis": "CONTROLLED_RUNTIME_FIXTURE"}
        profile["production"]["protected_pair_policy"] = {"type": "NONE", "approval_status": "APPROVED", "provenance_note": "fixture uses no protected-pair exception"}
        profile["production"]["zero_marginal_overrides"] = {}
        profile["production"]["point_budget"] = 10
        reference = self._companion_reference(root)
        config = OSRMRuntimeConfig("http://controlled.invalid", "driving", 1, 16, 1, 1, "RUN_DIRECTORY_CHECKPOINT")
        return temporary, runtime, profile, reference, config

    def _companion_reference(self, root: Path) -> Stage1OutputReference:
        records = []
        for grid, offset in (("G1", 0.25), ("G2", 1.35)):
            for suffix, adjustment in (("a", 0.0), ("b", 0.2)):
                geometry = {"type": "Polygon", "coordinates": [[[offset + adjustment, 0.25], [offset + adjustment + 0.1, 0.25], [offset + adjustment + 0.1, 0.35], [offset + adjustment, 0.35], [offset + adjustment, 0.25]]]}
                data = {"allocation_strategy_id": "TAE_RC3_PUBLIC_PRIMARY_REPAIRED_V1", "allocation_eligible": True, "residential_suitable": True, "workplace_suitable": True, "general_suitable": False, "excluded_structure": False, "classification": "FIXTURE", "effective_levels": 1.0, "levels_source": "FIXTURE", "usable_floor_area_m2": 100.0, "area_abnormal_large": False, "contextual_workplace_repair": False, "repaired_workplace_suitable": True, "classification_repair_policy": "BASELINE_CLASSIFICATION", "weight_derivation": "fixture", "grid_id": grid}
                records.append(LosslessAllocationBuilding(f"building-{grid}-{suffix}", geometry, (0.0, 0.0), "EPSG:5179", 100.0, {"fixture": "p0b6c"}, "PUBLIC_PRIMARY_OSM_SUPPLEMENT", data))
        ordered = tuple(sorted(records, key=lambda row: row.building_id))
        inventory = AllocationInventory(ALLOCATION_INVENTORY_SCHEMA_VERSION, "PUBLIC_PRIMARY_OSM_SUPPLEMENT", ordered, _signature(ordered), {"final_approved": True})
        artifact = write_allocation_companion(inventory, root / "layers" / "allocation_buildings.ndjson")
        manifest = root / "stage1_manifest.json"
        manifest.write_text(json.dumps({"city": "TAE", "allocation_companion": artifact.manifest_entry(relative_to=root)}), encoding="utf-8")
        return Stage1OutputReference(manifest, root / "renderer-not-used.geojson", "not-used", "TAE")

    @staticmethod
    def _transport(url, timeout):
        return {"code": "Ok", "routes": [{"distance": 1000.0, "duration": 100.0}]}

    def _run(self, *, trace=None):
        temporary, runtime, profile, reference, config = self._fixture()
        self.addCleanup(temporary.cleanup)
        if trace is None:
            return run_stage2(profile=profile, stage1_output=reference, source_root=runtime.data_root, work_root=runtime.data_root / "run", output_root=runtime.data_root / "out", runtime_config=config, source_runtime=runtime, routing_transport=self._transport, routing_mode="CONTROLLED_FIXTURE")
        import pipeline.stage02_commute.handoffs as handoffs
        import pipeline.stage02_commute.nodes as node_module
        def spy(label, callable_):
            def invoke(*args, **kwargs):
                trace.setdefault("calls", []).append(label)
                return callable_(*args, **kwargs)
            return invoke
        with patch.object(handoffs, "run_b2", side_effect=spy("B2", handoffs.run_b2)) as b2, patch.object(handoffs, "run_b3", side_effect=spy("B3", handoffs.run_b3)) as b3, patch.object(handoffs, "run_b4", side_effect=spy("B4", handoffs.run_b4)) as b4, patch.object(handoffs, "run_b5", side_effect=spy("B5", handoffs.run_b5)) as b5, patch.object(node_module, "load_stage1_allocation_companion", wraps=node_module.load_stage1_allocation_companion) as companion:
            result = run_stage2(profile=profile, stage1_output=reference, source_root=runtime.data_root, work_root=runtime.data_root / "run", output_root=runtime.data_root / "out", runtime_config=config, source_runtime=runtime, routing_transport=self._transport, routing_mode="CONTROLLED_FIXTURE")
            trace.update({"b2": b2.call_args.args[0] if b2.call_args.args else b2.call_args.kwargs["runtime"], "b3": b3.call_args.args[0], "b4": b4.call_args.args[0], "b5_nodes": b5.call_args.args[0], "b5_balanced": b5.call_args.args[1], "companion": companion.call_args.args[0]})
            return result

    def test_real_production_composition_has_exact_order_and_typed_data_flow(self):
        trace = {}
        result = self._run(trace=trace)
        self.assertIsInstance(result, Stage2Composition)
        self.assertEqual(trace["calls"], ["B2", "B3", "B4", "B5"])
        self.assertIs(trace["b3"], result.normalized)
        self.assertIs(trace["b4"], result.balanced)
        self.assertIs(trace["b5_nodes"], result.nodes)
        self.assertIs(trace["b5_balanced"], result.balanced)
        self.assertEqual(set(result.normalized.source_provenance), {"resident", "employment", "grid", "admin", "od", "codebook"})
        self.assertEqual(trace["companion"].manifest_path, Path(result.stage1_provenance["manifest"]))
        self.assertEqual(result.routed.routing_metrics["failure_count"], 0)
        self.assertEqual(result.routed.routing_metrics["success_count"], len(result.routed.routing_results))
        self.assertIsNotNone(result.b3_integer_od_handoff)
        self.assertTrue(result.b3_integer_od_handoff.path.is_file())
        self.assertEqual(result.b3_integer_od_handoff.integer_od, result.balanced.integer_od)

    def test_multizone_same_cross_flow_conservation_and_standard_controlled_routing(self):
        result = self._run()
        self.assertEqual({row.feature_id for row in result.normalized.zone_records}, {"ZA", "ZB"})
        self.assertEqual((result.nodes.resident_total, result.nodes.job_total), (20, 20))
        self.assertGreater(result.nodes.final_node_count, 1)
        self.assertEqual(sum(result.balanced.integer_od.values()), sum(row.flow for row in result.routed.node_od_records))
        nodes = {node.node_id: node for node in result.nodes.nodes}
        zone_flows = {}
        for row in result.routed.node_od_records:
            key = (nodes[row.origin_node_id].zone_id, nodes[row.destination_node_id].zone_id)
            zone_flows[key] = zone_flows.get(key, 0) + row.flow
        self.assertEqual(zone_flows, dict(result.balanced.integer_od))
        self.assertGreater(zone_flows[("ZA", "ZA")], 0)
        self.assertGreater(zone_flows[("ZA", "ZB")], 0)
        self.assertEqual(sum(row.flow for row in result.routed.routing_results), sum(result.balanced.integer_od.values()))
        self.assertTrue(all(row.routing_status == "SUCCESS" for row in result.routed.routing_results))
        self.assertTrue(all(row.distance_m is not None and row.duration_s is not None for row in result.routed.routing_results))

    def test_two_run_full_production_composition_is_semantically_deterministic(self):
        first, second = self._run(), self._run()
        self.assertEqual(_semantic(first), _semantic(second))
        self.assertEqual((first.normalized_sources_signature, first.balanced_zone_signature, first.node_signature, first.routed_od_signature), (second.normalized_sources_signature, second.balanced_zone_signature, second.node_signature, second.routed_od_signature))
