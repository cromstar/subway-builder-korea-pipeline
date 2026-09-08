import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage04_university.certification import validate_stage4_certification_receipt


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


class Stage04CertificationTests(unittest.TestCase):
    def test_valid_receipt_passes_and_tampered_demand_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); (root/'candidate/data').mkdir(parents=True); (root/'audit').mkdir(); (root/'cities/X').mkdir(parents=True)
            profile={"schema_version":"stage04-university-profile/v1","city_code":"X","demand_unit":"DAILY_ONE_WAY_STUDENT_COMMUTE_EQUIVALENTS","expected_campus_count":1,"expected_enrollment_total":1,"expected_stage4_flow":1,"campuses":[{"campus_id":"A","institution_name":"I","campus_name":"C","longitude":"1","latitude":"2","anchor_source":"fixture","official_enrollment":1,"source_file":"fixture.xlsx","source_sha256":"0"*64,"source_period":"2026","selected_metric":"active","leave_of_absence_excluded":True}]}
            profile_path=root/'cities/X/university.json'; profile_path.write_text(json.dumps(profile))
            payload={"points":[{"id":"R","location":[1,2],"jobs":0,"residents":1,"popIds":["UNI_A__UORIGIN_00000000__SHARD_0000"]},{"id":"UNI_A","location":[1,2],"jobs":1,"residents":0,"popIds":["UNI_A__UORIGIN_00000000__SHARD_0000"]}],"pops":[{"id":"UNI_A__UORIGIN_00000000__SHARD_0000","size":1,"residenceId":"R","jobId":"UNI_A","drivingDistance":1,"drivingSeconds":1,"stage":"UNIVERSITY_SPECIAL_DEMAND","campusId":"A"}]}
            demand=root/'candidate/data/demand_data.json.gz'; demand.write_bytes(gzip.compress(json.dumps(payload).encode(),mtime=0))
            candidate_manifest=root/'candidate/stage4_manifest.json'; candidate_manifest.write_text(json.dumps({"schema_version":"stage04-university-manifest/v1","profile_sha256":digest(profile_path),"route_count":1,"stage4_flow":1,"final_flow":1}))
            approval=root/'audit/approval.json'; approval.write_text(json.dumps({"status":"APPROVED","approval_source":"USER_EXPLICIT_APPROVAL","final_ready_count":1,"final_unresolved_count":0}))
            inventory=root/'audit/inventory.json'; inventory.write_text(json.dumps({"final_ready":[{}],"final_excluded":[]}))
            certification_manifest=root/'audit/manifest.json'; certification_manifest.write_text(json.dumps({"schema_version":"stage04-university-certification-manifest/v1","candidate_manifest_sha256":digest(candidate_manifest),"demand_sha256":digest(demand),"final_total":1}))
            artifact=lambda path:{"path":str(path.relative_to(root)),"sha256":digest(path)}
            receipt={"schema_version":"stage04-certification/v1","city":"X","stage":4,"status":"CERTIFIED","lock_state":"LOCKED_LOCAL","candidate_path":"candidate","artifacts":{"demand_data":artifact(demand),"candidate_manifest":artifact(candidate_manifest),"certification_manifest":artifact(certification_manifest),"university_profile":artifact(profile_path),"human_review":artifact(approval),"inventory":artifact(inventory)},"stage3_boundary":{"git_commit":"abc","manifest_sha256":"a"*64},"counts":{"production_universities":1,"excluded_universities":0,"unresolved_universities":0,"active_students":1,"routing_pairs":1,"routing_success_count":1,"routing_failure_count":0,"base_total":0,"special_total":1,"final_total":1},"provenance":{"facility_provenance_complete_count":1,"facility_provenance_missing_count":0},"rollback_boundary":{"type":"IMMUTABLE_MANIFEST_SHA256","manifest_sha256":digest(certification_manifest)},"audit_path":"audit"}
            self.assertEqual(validate_stage4_certification_receipt(receipt,repo_root=root)['status'],'PASS')
            demand.write_bytes(b'bad')
            self.assertEqual(validate_stage4_certification_receipt(receipt,repo_root=root)['status'],'FAIL')
