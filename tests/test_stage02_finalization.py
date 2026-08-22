"""P0-B6E controlled source-to-final and atomic-publication coverage."""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage02_commute.final_output import validate_demand_data
from pipeline.stage02_commute.manifest import load_stage2_manifest
from pipeline.stage02_commute.production import Stage2FinalOutput, run_stage2_to_final
import tests.test_stage02_production_composition as composition_test


HAS_GEOSPATIAL_RUNTIME = importlib.util.find_spec("geopandas") is not None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(HAS_GEOSPATIAL_RUNTIME, "requires the documented Stage 2 GIS runtime")
class Stage2FinalizationTests(unittest.TestCase):
    def _inputs(self):
        fixture = composition_test.Stage2ProductionCompositionTests()
        temporary, runtime, profile, reference, config = fixture._fixture()
        self.addCleanup(temporary.cleanup)
        return {
            "profile": profile,
            "stage1_output": reference,
            "source_root": runtime.data_root,
            "work_root": runtime.data_root / "run",
            "output_root": runtime.data_root / "out",
            "runtime_config": config,
            "source_runtime": runtime,
            "routing_transport": fixture._transport,
            "routing_mode": "CONTROLLED_FIXTURE",
        }

    @staticmethod
    def _final_hashes(directory: Path):
        if not directory.exists():
            return None
        return tuple(_sha(directory / name) for name in ("demand_data.json.gz", "stage2_manifest.json"))

    @staticmethod
    def _alternate_transport(url, timeout):
        return {"code": "Ok", "routes": [{"distance": 2000.0, "duration": 200.0}]}

    def test_controlled_source_to_final_writes_coherent_valid_generation(self):
        inputs = self._inputs()
        final = inputs["source_root"] / "final"
        result = run_stage2_to_final(final_output_directory=final, **inputs)
        self.assertIsInstance(result, Stage2FinalOutput)
        self.assertEqual(sorted(path.name for path in final.iterdir()), ["demand_data.json.gz", "stage2_manifest.json"])
        payload = json.loads(gzip.decompress(result.demand_data_path.read_bytes()).decode("utf-8"))
        validate_demand_data(payload, result.composition.nodes, result.composition.routed)
        manifest = load_stage2_manifest(result.manifest_path)
        self.assertEqual(manifest["artifact"]["sha256"], _sha(result.demand_data_path))
        self.assertEqual(manifest["artifact"]["byte_size"], result.demand_data_path.stat().st_size)
        self.assertEqual(len(result.composition.normalized.zone_records), 2)
        self.assertEqual(sum(row.flow for row in result.composition.routed.routing_results), 20)
        self.assertTrue(all(row.routing_status == "SUCCESS" for row in result.composition.routed.routing_results))

    def test_failure_matrix_preserves_existing_final_and_never_publishes_partial(self):
        inputs = self._inputs()
        final = inputs["source_root"] / "final"
        run_stage2_to_final(final_output_directory=final, **inputs)
        before = self._final_hashes(final)
        for failure in ("computation", "serializer", "artifact_validation", "manifest_writer", "manifest_validation", "hash_mismatch", "before_promote"):
            with self.subTest(failure=failure), self.assertRaises((RuntimeError, ValueError)):
                run_stage2_to_final(final_output_directory=final, _failure_at=failure, **inputs)
            self.assertEqual(self._final_hashes(final), before)
            self.assertEqual(sorted(path.name for path in final.iterdir()), ["demand_data.json.gz", "stage2_manifest.json"])
        empty = inputs["source_root"] / "empty-final"
        with self.assertRaises(RuntimeError):
            run_stage2_to_final(final_output_directory=empty, _failure_at="before_promote", **inputs)
        self.assertFalse(empty.exists())

    def test_atomic_replacement_and_two_run_path_independent_bytes(self):
        first_inputs = self._inputs()
        first = first_inputs["source_root"] / "first-final"
        run_stage2_to_final(final_output_directory=first, **first_inputs)
        first_hashes = self._final_hashes(first)
        second_inputs = self._inputs()
        second = second_inputs["source_root"] / "second-final"
        run_stage2_to_final(final_output_directory=second, **second_inputs)
        self.assertEqual(self._final_hashes(second), first_hashes)
        # Generation B is a material routing-result change and must replace A
        # as one coherent pair.  A later failed C run must leave B byte-identical.
        changed = dict(first_inputs)
        changed["routing_transport"] = self._alternate_transport
        # A new routing configuration/run directory prevents intentional B5
        # checkpoint reuse from turning this material routing change into a no-op.
        changed["work_root"] = first_inputs["source_root"] / "run-generation-b"
        run_stage2_to_final(final_output_directory=first, **changed)
        generation_b = self._final_hashes(first)
        self.assertNotEqual(generation_b, first_hashes)
        manifest = load_stage2_manifest(first / "stage2_manifest.json")
        self.assertEqual(manifest["artifact"]["sha256"], _sha(first / "demand_data.json.gz"))
        with self.assertRaises(RuntimeError):
            run_stage2_to_final(final_output_directory=first, _failure_at="before_promote", **changed)
        self.assertEqual(self._final_hashes(first), generation_b)
