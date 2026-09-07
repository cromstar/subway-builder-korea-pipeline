import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage03_terminal.certification import validate_stage3_certification_receipt


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Stage03CertificationTests(unittest.TestCase):
    def make_receipt(self, root):
        (root / 'candidate/data').mkdir(parents=True); (root / 'audit').mkdir(); (root / 'cities/X').mkdir(parents=True)
        profile={"schema_version":"stage03-transport-hub-profile/v1","city_code":"X","demand_unit":"DAILY_ONE_WAY_PASSENGER_TRIP_EQUIVALENTS","facility_selection_policy":"ALL_INTERREGIONAL_PASSENGER_TERMINALS_PLUS_HUMAN_REVIEW","catchment_policy":"FULL_MAP_ATTRIBUTION","human_review":{"status":"APPROVED"},"facilities":[{"facility_id":"X_AIR","facility_name":"X","facility_type":"AIRPORT","longitude":"1","latitude":"2","anchor_source":"fixture","receipts":[{"source_id":"fixture","source_file":None,"sha256":None,"source_period":"daily","source_metric":"ARRIVALS_PLUS_DEPARTURES","source_directionality":"BIDIRECTIONAL","raw_activity":2,"period_days":1,"divide_by_2":True}]}]}
        profile_path=root/'cities/X/transport_hub.json'; profile_path.write_text(json.dumps(profile))
        payload={"points":[{"id":"R","location":[1,2],"residents":1,"jobs":0,"popIds":["s"]},{"id":"AIR_X_AIR","location":[1,2],"residents":0,"jobs":1,"popIds":["s"]}],"pops":[{"id":"s","size":1,"residenceId":"R","jobId":"AIR_X_AIR","drivingDistance":1,"drivingSeconds":1,"stage":"TRANSPORT_HUB_SPECIAL_DEMAND","facilityId":"X_AIR"}]}
        demand=root/'candidate/data/demand_data.json.gz'; demand.write_bytes(gzip.compress(json.dumps(payload).encode(),mtime=0))
        manifest={"schema_version":"stage03-transport-hub-manifest/v1","profile_sha256":digest(profile_path),"route_count":1,"base_flow":0,"stage3_flow":1,"final_flow":1,"demand_sha256":digest(demand)}
        manifest_path=root/'candidate/stage3_manifest.json'; manifest_path.write_text(json.dumps(manifest))
        approval={"review_type":"TRANSPORT_HUB_ANCHOR","status":"APPROVED","approved_facility_count":1,"approval_source":"USER_EXPLICIT_APPROVAL"}
        approval_path=root/'audit/approval.json'; approval_path.write_text(json.dumps(approval))
        stage2={"status":"CERTIFIED","lock_state":"LOCKED_LOCAL","rollback_boundary":{"manifest_sha256":"a"*64}}
        stage2_path=root/'audit/stage02.json'; stage2_path.write_text(json.dumps(stage2))
        paths={"demand_data":demand,"manifest":manifest_path,"transport_hub_profile":profile_path,"human_review":approval_path}
        receipt={"schema_version":"stage03-certification/v1","city":"X","stage":3,"status":"CERTIFIED","lock_state":"LOCKED_LOCAL","candidate_path":"candidate","artifacts":{name:{"path":str(path.relative_to(root)),"sha256":digest(path)} for name,path in paths.items()},"stage2_boundary":{"git_commit":"abc","manifest_sha256":"a"*64,"certificate_path":"audit/stage02.json"},"counts":{"production_facilities":1,"resident_origins":1,"logical_route_pairs":1,"routing_pairs":1,"routing_success_count":1,"routing_failure_count":0,"base_total":0,"special_total":1,"final_total":1},"provenance":{"facility_provenance_complete_count":1,"facility_provenance_missing_count":0},"rollback_boundary":{"type":"IMMUTABLE_MANIFEST_SHA256","manifest_sha256":digest(manifest_path)},"audit_path":"audit"}
        return receipt, demand

    def test_valid_receipt_passes_and_hash_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); receipt,demand=self.make_receipt(root)
            self.assertEqual(validate_stage3_certification_receipt(receipt,repo_root=root)['status'],'PASS')
            demand.write_bytes(b'bad')
            self.assertEqual(validate_stage3_certification_receipt(receipt,repo_root=root)['status'],'FAIL')

    def test_unapproved_review_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); receipt,_=self.make_receipt(root)
            approval=root/'audit/approval.json'; data=json.loads(approval.read_text()); data['status']='PENDING'; approval.write_text(json.dumps(data)); receipt['artifacts']['human_review']['sha256']=digest(approval)
            self.assertEqual(validate_stage3_certification_receipt(receipt,repo_root=root)['status'],'FAIL')
