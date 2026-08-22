import copy
import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage02_commute.final_output import write_demand_data
from pipeline.stage02_commute.manifest import (
    STAGE2_MANIFEST_SCHEMA, load_stage2_manifest, validate_stage2_manifest,
    write_stage2_manifest,
)
from tests import test_stage02_production_composition as composition_test


@unittest.skipUnless(composition_test.HAS_GEOSPATIAL_RUNTIME, "requires the documented Stage 2 GIS runtime")
class Stage2ManifestTests(unittest.TestCase):
    def _run_and_write(self):
        case = composition_test.Stage2ProductionCompositionTests()
        temporary, runtime, profile, reference, config = case._fixture()
        self.addCleanup(temporary.cleanup)
        # Build from this fixture so the explicit runtime/reference are the
        # provenance inputs for this exact production composition.
        from pipeline.stage02_commute.production import run_stage2
        result = run_stage2(profile=profile, stage1_output=reference, source_root=runtime.data_root, work_root=runtime.data_root / "run", output_root=runtime.data_root / "out", runtime_config=config, source_runtime=runtime, routing_transport=case._transport, routing_mode="CONTROLLED_FIXTURE")
        demand = runtime.data_root / "out" / "demand_data.json.gz"
        demand_sha, _ = write_demand_data(result.nodes, result.routed, demand)
        manifest = runtime.data_root / "out" / "stage2_manifest.json"
        output = write_stage2_manifest(source_runtime=runtime, stage1_output=reference, profile=profile, runtime_config=config, composition=result, demand_data_path=demand, output_path=manifest)
        return runtime, profile, reference, config, result, demand, demand_sha, manifest, output

    def test_controlled_b2_to_b6_provenance_smoke_and_roundtrip(self):
        runtime, profile, reference, config, result, demand, demand_sha, manifest, output = self._run_and_write()
        payload = load_stage2_manifest(manifest)
        self.assertEqual(payload["schema"], STAGE2_MANIFEST_SCHEMA)
        self.assertEqual(payload["artifact"]["sha256"], demand_sha)
        self.assertEqual(payload["composition"]["final_node_count"], result.nodes.final_node_count)
        self.assertEqual(payload["composition"]["node_od_count"], len(result.routed.node_od_records))
        self.assertEqual(payload["routing"]["mode"], "CONTROLLED_FIXTURE")
        self.assertEqual({row["source_id"] for row in payload["sources"]}, {row.source_id for row in runtime.receipts})
        self.assertEqual(payload["stage1"]["companion"]["sha256"], json.loads(reference.manifest_path.read_text())["allocation_companion"]["sha256"])
        self.assertEqual(output.sha256, hashlib.sha256(manifest.read_bytes()).hexdigest())
        self.assertNotIn(str(runtime.data_root), manifest.read_text())

    def test_two_run_byte_determinism_and_path_independence(self):
        first = self._run_and_write()
        second = self._run_and_write()
        first_bytes, second_bytes = first[7].read_bytes(), second[7].read_bytes()
        self.assertEqual(first_bytes, second_bytes)
        self.assertEqual(hashlib.sha256(first_bytes).hexdigest(), hashlib.sha256(second_bytes).hexdigest())
        self.assertNotEqual(first[0].data_root, second[0].data_root)

    def test_material_mutations_change_provenance_and_malformed_schema_fails(self):
        runtime, profile, reference, config, result, demand, _, manifest, output = self._run_and_write()
        baseline = manifest.read_bytes()
        changed_profile = copy.deepcopy(profile)
        changed_profile["production"]["point_budget"] = 11
        changed = runtime.data_root / "out" / "changed_policy_manifest.json"
        write_stage2_manifest(source_runtime=runtime, stage1_output=reference, profile=changed_profile, runtime_config=config, composition=result, demand_data_path=demand, output_path=changed)
        self.assertNotEqual(baseline, changed.read_bytes())
        changed_artifact = runtime.data_root / "out" / "changed_demand.json.gz"
        changed_artifact.write_bytes(gzip.compress(json.dumps({"points": [], "pops": []}, sort_keys=True, separators=(",", ":")).encode(), mtime=0))
        changed_output = runtime.data_root / "out" / "changed_artifact_manifest.json"
        write_stage2_manifest(source_runtime=runtime, stage1_output=reference, profile=profile, runtime_config=config, composition=result, demand_data_path=changed_artifact, output_path=changed_output)
        self.assertNotEqual(baseline, changed_output.read_bytes())
        malformed = json.loads(baseline)
        malformed["schema"] = "stage02-manifest/v999"
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED"):
            validate_stage2_manifest(malformed)
