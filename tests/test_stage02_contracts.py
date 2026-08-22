import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage02_commute.contracts import (
    OSRMRuntimeConfig, Stage1OutputReference, Stage2Output, Stage2SourceType,
    preflight_required_receipts, receipt_from_mapping, resolve_receipt,
    validate_osrm_runtime, validate_profile_contract, validate_stage1_output_reference,
    verify_receipt_hash,
)
from pipeline.stage02_commute.production import run_stage2

ROOT = Path(__file__).resolve().parents[1]

def profile(city: str) -> dict:
    return json.loads((ROOT / "cities" / city / "commute.json").read_text())

def approved_receipt(source_type: str, path_template: str | None = None, sha: str | None = None) -> dict:
    return {"source_type": source_type, "source_id": "fixture", "version": "v1", "provider": "test", "format": "fixture", "required": True, "approval_status": "APPROVED", "path_template": path_template, "expected_sha256": sha}

class Stage2ContractTests(unittest.TestCase):
    def test_all_declared_source_types_validate(self):
        for source_type in Stage2SourceType:
            receipt = receipt_from_mapping(approved_receipt(source_type.value, "${SUBWAY_BUILDER_DATA}/fixture.bin", "0" * 64))
            self.assertEqual(receipt.source_type.value, source_type.value)

    def test_unknown_and_machine_local_source_paths_rejected(self):
        with self.assertRaisesRegex(ValueError, "INVALID_STAGE2_TYPED_SOURCE_RECEIPT"):
            receipt_from_mapping(approved_receipt("UNKNOWN", "${SUBWAY_BUILDER_DATA}/fixture", "0" * 64))
        with self.assertRaisesRegex(ValueError, "STAGE2_SOURCE_PATH_MUST_BE_PORTABLE"):
            receipt_from_mapping(approved_receipt("COMMUTE_OD", "/home/tedws/private", "0" * 64))

    def test_approved_receipt_resolves_and_verifies_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); source = root / "sources" / "fixture.bin"; source.parent.mkdir(); source.write_bytes(b"stage2")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            receipt = receipt_from_mapping(approved_receipt("COMMUTE_OD", "${SUBWAY_BUILDER_DATA}/sources/fixture.bin", digest))
            self.assertEqual(resolve_receipt(receipt, data_root=root), source)
            self.assertEqual(verify_receipt_hash(source, receipt), digest)

    def test_missing_receipts_use_explicit_prerequisites(self):
        missing = preflight_required_receipts(profile("SEL"))
        self.assertEqual(set(missing), {"MISSING_SGIS_RESIDENT_SOURCE", "MISSING_SGIS_EMPLOYMENT_SOURCE", "MISSING_GRID_BOUNDARY", "MISSING_ADMIN_BOUNDARY", "MISSING_OD_SOURCE", "MISSING_OD_CODEBOOK", "MISSING_STAGE1_OUTPUT"})

    def test_sel_tae_and_template_profile_policies_validate(self):
        for city in ("SEL", "TAE", "TEMPLATE"):
            self.assertEqual(validate_profile_contract(profile(city))["status"], "PASS")
        self.assertEqual(profile("SEL")["production"]["point_budget"], 15000)
        tae = profile("TAE")["production"]
        self.assertEqual(tae["point_budget"], 5000)
        self.assertEqual(tae["external_flow_policy"], {"policy_type": "INTERNAL_INTERNAL_ONLY", "include_scope": "INTERNAL_INTERNAL_ONLY", "represent_external_gateway": False, "redistribute_external_flow": False})
        self.assertEqual(tae["zero_marginal_overrides"], {"140": "JOB_ONLY_ZERO_ORIGIN", "141": "JOB_ONLY_ZERO_ORIGIN", "238": "INACTIVE_ZERO_MARGINAL"})

    def test_stage1_dependency_and_osrm_output_contracts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); buildings = root / "buildings.json"; buildings.write_text("[]")
            manifest = root / "manifest.json"; manifest.write_text(json.dumps({"city": "SEL"}))
            reference = Stage1OutputReference(manifest, buildings, hashlib.sha256(buildings.read_bytes()).hexdigest(), "SEL")
            validate_stage1_output_reference(reference)
            config = OSRMRuntimeConfig("http://localhost:5000", "driving", 30, 64, 1, 3, "RUN_DIRECTORY_CHECKPOINT")
            validate_osrm_runtime(config)
            self.assertEqual(Stage2Output(None, None, None, None, root).run_directory, root)

    def test_future_entrypoint_stops_at_typed_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); buildings = root / "buildings"; buildings.write_text("[]")
            manifest = root / "manifest"; manifest.write_text(json.dumps({"city": "SEL"}))
            ref = Stage1OutputReference(manifest, buildings, hashlib.sha256(buildings.read_bytes()).hexdigest(), "SEL")
            config = OSRMRuntimeConfig("http://localhost:5000", "driving", 30, 64, 1, 3, "RUN_DIRECTORY_CHECKPOINT")
            with self.assertRaisesRegex(ValueError, "MISSING_"):
                run_stage2(profile=profile("SEL"), stage1_output=ref, source_root=root, work_root=root, output_root=root, runtime_config=config)

    def test_no_sel_or_tae_city_branching_in_contracts(self):
        source = (ROOT / "pipeline" / "stage02_commute" / "contracts.py").read_text()
        self.assertNotIn('city_code") == "SEL"', source)
        self.assertNotIn('city_code") == "TAE"', source)
