import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage01_base_map.certification import LOCK_STATE, SCHEMA_VERSION, validate_stage1_certification_receipt


class CertificationReceiptTests(unittest.TestCase):
    def test_valid_local_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); candidate=root/"audit/candidate"; candidate.mkdir(parents=True)
            paths={}
            for name in ("BSN.pmtiles","BSN_foundations.pmtiles","layers/allocation.ndjson","layers/buildings.geojson","layers/foundations.geojson"):
                path=candidate/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_text("x"); paths[name]=path
            manifest={"city":"BSN","profile":{},"bbox":[1,2,3,4],"building_strategy":"OSM_PRIMARY","source_receipts":{},"source_hashes":{},"source_lineage":{"osm":{"source_type":"OSM_PBF"}},"height_policy":{"policy_id":"x","policy_basis":"x","fallback_height_m":1},"bilingual":{"enabled":False,"mapping_reference":None,"mapping_sha256":None},"overrides":{},"toolchain":{},"metrics":{},"outputs":{},"validation":{"status":"PASS"},"bathymetry_enabled":False}
            mp=candidate/"stage1_manifest.json"; mp.write_text(json.dumps(manifest)); paths["stage1_manifest.json"]=mp
            approval=root/"audit/approval.md"; approval.parent.mkdir(exist_ok=True); approval.write_text("approved")
            def item(path): return {"path":str(path.relative_to(root)),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
            receipt={"schema_version":SCHEMA_VERSION,"city":"BSN","stage":1,"status":"CERTIFIED","lock_state":LOCK_STATE,"candidate_path":"audit/candidate","audit_path":"audit","counts":{"buildings":1,"foundations":1,"allocation_records":1},"user_approval":{**item(approval),"status":"FINAL_QGIS_ACCEPTED"},"rollback_boundary":{"type":"IMMUTABLE_MANIFEST_SHA256","manifest_sha256":item(mp)["sha256"]},"artifacts":{"base_pmtiles":item(paths["BSN.pmtiles"]),"foundation_pmtiles":item(paths["BSN_foundations.pmtiles"]),"manifest":item(mp),"allocation_companion":item(paths["layers/allocation.ndjson"]),"buildings":item(paths["layers/buildings.geojson"]),"foundations":item(paths["layers/foundations.geojson"])}}
            self.assertEqual(validate_stage1_certification_receipt(receipt,repo_root=root)["status"],"PASS")

    def test_hash_mismatch_fails_closed(self):
        self.assertEqual(validate_stage1_certification_receipt({},repo_root=Path("."))["status"],"FAIL")
