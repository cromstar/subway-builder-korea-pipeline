"""Profile-driven additive Stage 5 hospital special-demand producer."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from decimal import Decimal
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

from pipeline.stage03_terminal.transport_hub import DEFAULT_GROUP_MAX, HARD_GROUP_MAX, allocate_origins, largest_remainder, payload_sha256, resident_weights


class Stage5Error(ValueError):
    pass


@dataclass(frozen=True)
class Hospital:
    hospital_id: str
    institution_name: str
    hospital_type: str
    longitude: Decimal
    latitude: Decimal
    permitted_beds: int
    source_file: str
    source_sha256: str
    source_period: str

    @property
    def destination_id(self) -> str:
        return f"HOSP_{self.hospital_id}"


def _decimal(policy: dict, key: str) -> Decimal:
    try:
        value = Decimal(str(policy[key]))
    except Exception as error:
        raise Stage5Error("INVALID_PROXY_COEFFICIENT") from error
    if value < 0:
        raise Stage5Error("INVALID_PROXY_COEFFICIENT")
    return value


def hospital_exact_demand(hospital: Hospital, proxy: dict) -> Decimal:
    """Recovered SEL bed proxy, with city-approved external attribution policy."""
    beds = Decimal(hospital.permitted_beds)
    outpatient = beds * _decimal(proxy, "outpatient_per_permitted_bed_daily")
    admissions = beds * _decimal(proxy, "bed_occupancy_rate") / _decimal(proxy, "average_length_of_stay_days")
    discharges = admissions
    emergency = beds * _decimal(proxy, "nonambulance_emergency_per_permitted_bed_daily")
    guardians = (outpatient * _decimal(proxy, "outpatient_guardian_rate") + (admissions + discharges) * _decimal(proxy, "admission_discharge_guardian_rate") + emergency * _decimal(proxy, "emergency_guardian_rate"))
    return (outpatient + admissions + discharges + emergency + guardians) * _decimal(proxy, "transit_conversion_rate") * _decimal(proxy, "external_attribution_rate")


def load_stage5_config(path: Path) -> tuple[dict, tuple[Hospital, ...]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "stage05-hospital-profile/v2" or not isinstance(data.get("demand_method"), str) or not data["demand_method"]:
        raise Stage5Error("INVALID_STAGE5_PROFILE")
    if data.get("external_flow_policy") != "FULL_MAP_ATTRIBUTION" or str(data.get("proxy", {}).get("external_attribution_rate")) != "1.0":
        raise Stage5Error("EXTERNAL_FLOW_POLICY_MISMATCH")
    hospitals = []
    for row in data.get("hospitals", []):
        required = ("hospital_id", "institution_name", "hospital_type", "longitude", "latitude", "permitted_beds", "source_file", "source_sha256", "source_period", "inclusion_status")
        if any(k not in row for k in required) or row["inclusion_status"] != "INCLUDE":
            raise Stage5Error("INVALID_HOSPITAL_RECEIPT")
        hospitals.append(Hospital(str(row["hospital_id"]), str(row["institution_name"]), str(row["hospital_type"]), Decimal(str(row["longitude"])), Decimal(str(row["latitude"])), int(row["permitted_beds"]), str(row["source_file"]), str(row["source_sha256"]), str(row["source_period"])))
    if len(hospitals) != data.get("expected_hospital_count") or len({x.hospital_id for x in hospitals}) != len(hospitals):
        raise Stage5Error("INVALID_APPROVED_HOSPITAL_SET")
    if sum(x.permitted_beds for x in hospitals) != data.get("expected_permitted_bed_total"):
        raise Stage5Error("PERMITTED_BED_TOTAL_MISMATCH")
    return data, tuple(sorted(hospitals, key=lambda x: x.hospital_id))


def verify_receipts(hospitals: tuple[Hospital, ...], source_root: Path) -> None:
    for hospital in hospitals:
        receipt = source_root / hospital.source_file
        if not receipt.is_file() or hashlib.sha256(receipt.read_bytes()).hexdigest() != hospital.source_sha256:
            raise Stage5Error("HOSPITAL_RECEIPT_VERIFICATION_FAILED")


def _route(endpoint: str, origin: list[float], hospital: Hospital) -> tuple[int, int]:
    url = f"{endpoint}/route/v1/driving/{origin[0]},{origin[1]};{float(hospital.longitude)},{float(hospital.latitude)}?overview=false&steps=false&alternatives=false"
    with urlopen(url, timeout=30) as response:
        result = json.loads(response.read().decode())
    if result.get("code") != "Ok" or not result.get("routes"):
        raise Stage5Error("STAGE5_ROUTE_FAILED")
    route = result["routes"][0]
    return int(round(route["distance"])), int(round(route["duration"]))


def _checkpoint_read(path: Path) -> dict:
    return {r["key"]: r for r in json.loads(path.read_text(encoding="utf-8"))} if path.exists() else {}


def _checkpoint_write(path: Path, rows: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps([rows[k] for k in sorted(rows)], ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)


def merge_hospital_layer(stage4: dict, hospitals: dict[str, Hospital], routed: list[dict], *, max_group_size: int = DEFAULT_GROUP_MAX) -> dict:
    if not 0 < max_group_size <= HARD_GROUP_MAX:
        raise Stage5Error("INVALID_GROUP_SIZE_LIMIT")
    payload = copy.deepcopy(stage4)
    points = {p["id"]: p for p in payload.get("points", [])}
    if len(points) != len(payload.get("points", [])) or not isinstance(payload.get("pops"), list):
        raise Stage5Error("INVALID_STAGE4_PAYLOAD")
    for hospital in hospitals.values():
        if hospital.destination_id in points:
            raise Stage5Error("STAGE5_DESTINATION_COLLISION")
        payload["points"].append({"id": hospital.destination_id, "location": [float(hospital.longitude), float(hospital.latitude)], "jobs": 0, "residents": 0, "popIds": []})
    points = {p["id"]: p for p in payload["points"]}; incoming = {x: 0 for x in hospitals}; existing = {p["id"] for p in payload["pops"]}; new_pops=[]
    for index, row in enumerate(sorted(routed, key=lambda x: (x["hospital_id"], x["origin_id"]))):
        hospital = hospitals[row["hospital_id"]]
        if row["flow"] <= 0 or row["routing_status"] != "SUCCESS":
            raise Stage5Error("UNROUTED_STAGE5_FLOW")
        incoming[hospital.hospital_id] += row["flow"]
        left, shard = row["flow"], 0
        while left:
            size = min(left, max_group_size); pop_id=f"{hospital.destination_id}__HORIGIN_{index:08d}__SHARD_{shard:04d}"
            if pop_id in existing: raise Stage5Error("STAGE5_POP_ID_COLLISION")
            pop={"id":pop_id,"size":size,"residenceId":row["origin_id"],"jobId":hospital.destination_id,"drivingDistance":row["drivingDistance"],"drivingSeconds":row["drivingSeconds"],"stage":"HOSPITAL_SPECIAL_DEMAND","hospitalId":hospital.hospital_id}
            new_pops.append(pop); points[row["origin_id"]].setdefault("popIds", []).append(pop_id); points[hospital.destination_id]["popIds"].append(pop_id); existing.add(pop_id); left-=size; shard+=1
    for hospital_id, flow in incoming.items(): points[hospitals[hospital_id].destination_id]["jobs"] = flow
    payload["points"] = sorted(payload["points"], key=lambda p:p["id"]); payload["pops"] = sorted(payload["pops"]+new_pops,key=lambda p:p["id"])
    validate_stage5_payload(payload, max_group_size=max_group_size)
    return payload


def validate_stage5_payload(payload: dict, *, max_group_size: int = DEFAULT_GROUP_MAX) -> None:
    points,pops=payload.get("points"),payload.get("pops")
    if not isinstance(points,list) or not isinstance(pops,list): raise Stage5Error("INVALID_DEMAND_SCHEMA")
    by={p.get("id"):p for p in points}; ids={p.get("id") for p in pops}
    if len(by)!=len(points) or len(ids)!=len(pops): raise Stage5Error("DUPLICATE_IDS")
    incoming={}
    for pop in pops:
        limit=max_group_size if pop.get("stage")=="HOSPITAL_SPECIAL_DEMAND" else HARD_GROUP_MAX
        if not isinstance(pop.get("size"),int) or not 0<pop["size"]<=limit: raise Stage5Error("INVALID_POPULATION_GROUP")
        if pop.get("residenceId") not in by or pop.get("jobId") not in by: raise Stage5Error("DANGLING_POPULATION_GROUP")
        if pop["id"] not in by[pop["residenceId"]].get("popIds",[]) or pop["id"] not in by[pop["jobId"]].get("popIds",[]): raise Stage5Error("MISSING_ENDPOINT_POP_LINK")
        if pop.get("stage")=="HOSPITAL_SPECIAL_DEMAND":
            if not str(pop["id"]).startswith("HOSP_") or not str(pop["jobId"]).startswith("HOSP_"): raise Stage5Error("HOSPITAL_IDENTITY_CONTRACT_MISMATCH")
            incoming[pop["jobId"]]=incoming.get(pop["jobId"],0)+pop["size"]
    if any(by[k].get("jobs")!=v for k,v in incoming.items()): raise Stage5Error("HOSPITAL_DESTINATION_JOBS_MISMATCH")


def run_stage5(*, profile_path: Path, source_root: Path, stage4_package: Path, output_directory: Path, endpoint: str, checkpoint: Path) -> dict:
    profile,hospital_rows=load_stage5_config(profile_path); verify_receipts(hospital_rows,source_root)
    source_demand=stage4_package/'data'/'demand_data.json.gz'; stage4=json.loads(gzip.decompress(source_demand.read_bytes()).decode())
    capacities=largest_remainder({x.hospital_id:hospital_exact_demand(x,profile['proxy']) for x in hospital_rows})
    if sum(capacities.values()) != profile['expected_stage5_flow']: raise Stage5Error('STAGE5_CAPACITY_TOTAL_MISMATCH')
    allocations=allocate_origins(capacities,resident_weights(stage4)); records=[{'hospital_id':h,'origin_id':o,'flow':n} for h,origins in allocations.items() for o,n in origins.items()]
    hospitals={x.hospital_id:x for x in hospital_rows}; points={p['id']:p for p in stage4['points']}; done=_checkpoint_read(checkpoint); routed=[]
    for index,record in enumerate(records,1):
        key=f"{record['hospital_id']}|{record['origin_id']}"; saved=done.get(key)
        if saved is None:
            distance,seconds=_route(endpoint,points[record['origin_id']]['location'],hospitals[record['hospital_id']]); saved={'key':key,'drivingDistance':distance,'drivingSeconds':seconds}; done[key]=saved
            if index%100==0:_checkpoint_write(checkpoint,done)
        routed.append({**record,**saved,'routing_status':'SUCCESS'})
    _checkpoint_write(checkpoint,done); final=merge_hospital_layer(stage4,hospitals,routed)
    stage2_flow=sum(p['size'] for p in stage4['pops'] if p.get('stage') not in {'TRANSPORT_HUB_SPECIAL_DEMAND','UNIVERSITY_SPECIAL_DEMAND','HOSPITAL_SPECIAL_DEMAND'})
    stage3_flow=sum(p['size'] for p in stage4['pops'] if p.get('stage')=='TRANSPORT_HUB_SPECIAL_DEMAND'); stage4_flow=sum(p['size'] for p in stage4['pops'] if p.get('stage')=='UNIVERSITY_SPECIAL_DEMAND'); stage5_flow=sum(p['size'] for p in final['pops'] if p.get('stage')=='HOSPITAL_SPECIAL_DEMAND'); final_flow=sum(p['size'] for p in final['pops'])
    if stage5_flow != profile['expected_stage5_flow'] or final_flow != stage2_flow+stage3_flow+stage4_flow+stage5_flow: raise Stage5Error('ADDITIVE_CONSERVATION_FAILURE')
    parent=output_directory.parent; parent.mkdir(parents=True,exist_ok=True); staging=Path(tempfile.mkdtemp(prefix='.stage5-staging-',dir=parent))
    try:
        shutil.copytree(stage4_package,staging,dirs_exist_ok=True); raw=json.dumps(final,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode(); (staging/'data'/'demand_data.json.gz').write_bytes(gzip.compress(raw,mtime=0))
        manifest={'schema_version':'stage05-hospital-manifest/v1','profile_sha256':hashlib.sha256(profile_path.read_bytes()).hexdigest(),'stage4_demand_sha256':hashlib.sha256(source_demand.read_bytes()).hexdigest(),'capacities':capacities,'route_count':len(routed),'stage2_flow':stage2_flow,'stage3_flow':stage3_flow,'stage4_flow':stage4_flow,'stage5_flow':stage5_flow,'final_flow':final_flow,'payload_sha256':payload_sha256(final),'external_flow_policy':profile['external_flow_policy']}
        (staging/'stage5_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')
        if output_directory.exists(): raise Stage5Error('STAGE5_OUTPUT_ALREADY_EXISTS')
        os.replace(staging,output_directory)
    except Exception: shutil.rmtree(staging,ignore_errors=True); raise
    return {'manifest':manifest,'routed':routed,'allocations':allocations,'hospitals':hospital_rows,'output_directory':str(output_directory)}
