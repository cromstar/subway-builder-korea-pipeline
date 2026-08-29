"""Atomic generic production runner for Stage 3 transport-hub demand."""
from __future__ import annotations
import gzip, hashlib, json, os, shutil, tempfile
from pathlib import Path
from urllib.request import urlopen
from .transport_hub import (Stage3Error, allocate_origins, build_unrouted_od, facilities_from_profile,
    largest_remainder, load_profile, merge_transport_hub_layer, payload_sha256, resident_weights,
    verify_receipt_files)


def _route(endpoint, a_lon, a_lat, b_lon, b_lat):
    url=f"{endpoint}/route/v1/driving/{a_lon},{a_lat};{b_lon},{b_lat}?overview=false&steps=false&alternatives=false"
    with urlopen(url,timeout=30) as response: data=json.loads(response.read().decode())
    if data.get("code")!="Ok" or not data.get("routes"): raise Stage3Error("STAGE3_ROUTE_FAILED")
    route=data["routes"][0]; return route["distance"],route["duration"]


def _load_checkpoint(path):
    if not path.exists(): return {}
    return {row["key"]:row for row in json.loads(path.read_text(encoding="utf-8"))}


def _write_checkpoint(path, rows):
    tmp=path.with_suffix(".tmp"); tmp.write_text(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(",",":")),encoding="utf-8"); os.replace(tmp,path)


def run_transport_hub(*, profile_path: Path, audit_source_root: Path, stage2_package: Path, output_directory: Path, endpoint: str, checkpoint: Path) -> dict:
    """Route an approved profile and atomically publish a copied, additive candidate.

    `stage2_package` is copied into a sibling staging directory; it is never
    written in place. Checkpoints contain only completed, deterministic O/D
    results and permit safe rerun after interruption.
    """
    profile=load_profile(profile_path); facilities=facilities_from_profile(profile); verify_receipt_files(facilities,audit_source_root)
    source_demand=stage2_package/"data"/"demand_data.json.gz"
    stage2=json.loads(gzip.decompress(source_demand.read_bytes()).decode())
    capacities=largest_remainder({f.facility_id:f.capacity() for f in facilities})
    allocations=allocate_origins(capacities,resident_weights(stage2)); records=build_unrouted_od(allocations)
    points={p["id"]:p for p in stage2["points"]}; by_facility={f.facility_id:f for f in facilities}; done=_load_checkpoint(checkpoint); routed=[]
    for index, record in enumerate(records,1):
        key=f"{record['facility_id']}|{record['origin_id']}"
        saved=done.get(key)
        if saved is None:
            origin=points[record["origin_id"]]; facility=by_facility[record["facility_id"]]
            distance,seconds=_route(endpoint,*origin["location"],float(facility.longitude),float(facility.latitude))
            saved={"key":key,"drivingDistance":int(round(distance)),"drivingSeconds":int(round(seconds))}; done[key]=saved
            if index % 100 == 0: _write_checkpoint(checkpoint,[done[k] for k in sorted(done)])
        routed.append({**record,"routing_status":"SUCCESS","drivingDistance":saved["drivingDistance"],"drivingSeconds":saved["drivingSeconds"]})
    _write_checkpoint(checkpoint,[done[k] for k in sorted(done)])
    merged=merge_transport_hub_layer(stage2,by_facility,routed)
    base_flow=sum(p["size"] for p in stage2["pops"]); stage3_flow=sum(r["flow"] for r in routed); final_flow=sum(p["size"] for p in merged["pops"])
    if stage3_flow != sum(capacities.values()) or final_flow != base_flow+stage3_flow: raise Stage3Error("ADDITIVE_CONSERVATION_FAILURE")
    parent=output_directory.parent; parent.mkdir(parents=True,exist_ok=True); stage=Path(tempfile.mkdtemp(prefix=".stage3-staging-",dir=parent))
    try:
        shutil.copytree(stage2_package,stage,dirs_exist_ok=True)
        raw=json.dumps(merged,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode(); demand=stage/"data"/"demand_data.json.gz"; demand.write_bytes(gzip.compress(raw,mtime=0))
        manifest={"schema_version":"stage03-transport-hub-manifest/v1","profile_sha256":hashlib.sha256(profile_path.read_bytes()).hexdigest(),"stage2_demand_sha256":hashlib.sha256(source_demand.read_bytes()).hexdigest(),"capacities":capacities,"route_count":len(routed),"base_flow":base_flow,"stage3_flow":stage3_flow,"final_flow":final_flow,"demand_sha256":hashlib.sha256(demand.read_bytes()).hexdigest(),"payload_sha256":payload_sha256(merged),"checkpoint_contract":"EXTERNAL_DETERMINISTIC_RESUME_CHECKPOINT"}
        (stage/"stage3_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+"\n",encoding="utf-8")
        if output_directory.exists(): raise Stage3Error("STAGE3_OUTPUT_ALREADY_EXISTS")
        os.replace(stage,output_directory)
    except Exception:
        shutil.rmtree(stage,ignore_errors=True); raise
    return {"manifest":manifest,"routed":routed,"allocations":allocations,"output_directory":str(output_directory)}
