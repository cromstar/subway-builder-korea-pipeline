"""P0-B5 deterministic node O/D decomposition and resumable OSRM routing."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from pathlib import Path
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from .core import largest_remainder, parse_route_response
from .nodes import DemandNode, Stage2DemandNodes


class NodeRoutingError(ValueError): pass

@dataclass(frozen=True)
class NodeODRecord:
    origin_node_id: str; destination_node_id: str; flow: int

@dataclass(frozen=True)
class RoutedNodeODRecord:
    origin_node_id: str; destination_node_id: str; flow: int; routing_status: str
    distance_m: float | None; duration_s: float | None; attempt_count: int

@dataclass(frozen=True)
class Stage2RoutedNodeOD:
    node_od_records: tuple[NodeODRecord, ...]; routing_results: tuple[RoutedNodeODRecord, ...]
    node_set_signature: str; od_signature: str; routing_config_signature: str
    routing_metrics: Mapping[str, object]; checkpoint_metadata: Mapping[str, object]; provenance: Mapping[str, object]


def decompose_node_od(demand: Stage2DemandNodes, integer_od: Mapping[tuple[str, str], int]) -> tuple[NodeODRecord, ...]:
    nodes = tuple(sorted(demand.nodes, key=lambda x:x.node_id)); by_zone: dict[str,list[DemandNode]] = {}
    for node in nodes: by_zone.setdefault(node.zone_id,[]).append(node)
    rows = {z:sum(n.residents for n in ns) for z,ns in by_zone.items()}; cols={z:sum(n.jobs for n in ns) for z,ns in by_zone.items()}
    if {z:sum(v for (o,_),v in integer_od.items() if o==z) for z in rows} != rows or {z:sum(v for (_,d),v in integer_od.items() if d==z) for z in cols} != cols: raise NodeRoutingError("NODE_OD_MARGINAL_INCONSISTENCY")
    # Allocate each origin-zone's fixed row across its nodes, then each
    # destination-zone's fixed column across its nodes; pair matching preserves
    # the already fixed integer zone cell exactly.
    outgoing={(o,d):largest_remainder(v,{n.node_id:n.residents for n in by_zone[o]}) for (o,d),v in sorted(integer_od.items()) if v}
    incoming={(o,d):largest_remainder(v,{n.node_id:n.jobs for n in by_zone[d]}) for (o,d),v in sorted(integer_od.items()) if v}
    result: dict[tuple[str,str],int]={}
    for pair, origin_parts in outgoing.items():
        destination_parts=incoming[pair]; origins=[[k,v] for k,v in sorted(origin_parts.items()) if v]; dests=[[k,v] for k,v in sorted(destination_parts.items()) if v]; i=j=0
        while i<len(origins) and j<len(dests):
            amount=min(origins[i][1],dests[j][1]); key=(origins[i][0],dests[j][0]); result[key]=result.get(key,0)+amount; origins[i][1]-=amount;dests[j][1]-=amount
            if not origins[i][1]: i+=1
            if not dests[j][1]: j+=1
    records=tuple(NodeODRecord(o,d,v) for (o,d),v in sorted(result.items()) if v)
    _validate_decomposition(nodes, integer_od, records); return records


def route_node_od(records: tuple[NodeODRecord,...], nodes: tuple[DemandNode,...], config, checkpoint: Path, transport: Callable[[str,float],dict] | None=None) -> Stage2RoutedNodeOD:
    node_by_id={n.node_id:n for n in nodes}; _validate_coordinates(node_by_id,records)
    node_sig=_signature([(n.node_id,n.zone_id,n.longitude,n.latitude,n.residents,n.jobs) for n in sorted(nodes,key=lambda x:x.node_id)]); od_sig=_signature([asdict(r) for r in records]); config_sig=_signature([config.endpoint,config.profile,config.timeout_seconds,config.batch_size,config.concurrency,config.retry_limit])
    identity={"node_set_signature":node_sig,"od_signature":od_sig,"routing_config_signature":config_sig}; saved=_load_checkpoint(checkpoint,identity); output={tuple(k.split("|")):RoutedNodeODRecord(**v) for k,v in saved.get("results",{}).items()}
    for record in records:
        key=(record.origin_node_id,record.destination_node_id)
        if key in output: continue
        if key[0]==key[1]: output[key]=RoutedNodeODRecord(*key,record.flow,"SUCCESS",0.0,0.0,0); continue
        a,b=node_by_id[key[0]],node_by_id[key[1]]; attempts=0; result=None; status="FAILED_AFTER_RETRIES"
        while attempts <= config.retry_limit:
            attempts+=1
            try:
                payload=(transport or _http_transport)(f"{config.endpoint}/route/v1/{config.profile}/{a.longitude},{a.latitude};{b.longitude},{b.latitude}?overview=false&steps=false&alternatives=false",config.timeout_seconds)
                if payload.get("code")=="NoRoute": status="NO_ROUTE"; break
                parsed=parse_route_response(payload); result=(parsed["drivingDistance"],parsed["drivingSeconds"]); status="SUCCESS"; break
            except (URLError,HTTPError,TimeoutError): continue
            except ValueError: status="INVALID_RESPONSE"; break
        output[key]=RoutedNodeODRecord(*key,record.flow,status,None if result is None else result[0],None if result is None else result[1],attempts); _write_checkpoint(checkpoint,identity,output)
    ordered=tuple(output[(r.origin_node_id,r.destination_node_id)] for r in records); metrics=_metrics(ordered); return Stage2RoutedNodeOD(records,ordered,node_sig,od_sig,config_sig,metrics,{**identity,"path":str(checkpoint),"completed":len(ordered)},{"raw_source_reprocessing":"FORBIDDEN","zone_od_rebalance":"FORBIDDEN"})

def _validate_decomposition(nodes, zone_od, records):
    ids={n.node_id:n for n in nodes}; out={i:0 for i in ids}; inc={i:0 for i in ids}; zones={}
    for r in records:
        if r.flow<=0 or (r.origin_node_id,r.destination_node_id) in zones: raise NodeRoutingError("INVALID_NODE_OD")
        zones[(r.origin_node_id,r.destination_node_id)]=1; out[r.origin_node_id]+=r.flow;inc[r.destination_node_id]+=r.flow
    if any(out[n.node_id]!=n.residents or inc[n.node_id]!=n.jobs for n in nodes): raise NodeRoutingError("NODE_OD_MARGINAL_INCONSISTENCY")
    actual={}
    for r in records: actual[(ids[r.origin_node_id].zone_id,ids[r.destination_node_id].zone_id)]=actual.get((ids[r.origin_node_id].zone_id,ids[r.destination_node_id].zone_id),0)+r.flow
    if dict(sorted(actual.items())) != {k:v for k,v in sorted(zone_od.items()) if v}: raise NodeRoutingError("NODE_OD_ZONE_PAIR_MISMATCH")

def _validate_coordinates(nodes, records):
    for r in records:
        for i in (r.origin_node_id,r.destination_node_id):
            n=nodes.get(i)
            if n is None or not (-180<=n.longitude<=180 and -90<=n.latitude<=90): raise NodeRoutingError("INVALID_ROUTING_NODE_COORDINATE")
def _signature(value): return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def _http_transport(url,timeout):
    with urlopen(url,timeout=timeout) as response: return json.loads(response.read().decode())
def _load_checkpoint(path,identity):
    if not path.exists(): return {"results":{}}
    data=json.loads(path.read_text());
    if any(data.get(k)!=v for k,v in identity.items()): raise NodeRoutingError("ROUTING_CHECKPOINT_SIGNATURE_MISMATCH")
    return data
def _write_checkpoint(path,identity,results):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix(path.suffix+".tmp")
    data={**identity,"results":{"|".join(k):asdict(v) for k,v in sorted(results.items())}}
    tmp.write_text(json.dumps(data,sort_keys=True),encoding="utf-8"); tmp.replace(path)
def _metrics(records):
    success=[r for r in records if r.routing_status=="SUCCESS"]; flow=sum(r.flow for r in records); covered=sum(r.flow for r in success)
    def weighted(key):
        vals=sorted((getattr(r,key),r.flow) for r in success); total=sum(w for _,w in vals)
        if not total:return None,None
        mean=sum(v*w for v,w in vals)/total; target=total*.9; cur=0
        for v,w in vals:
            cur+=w
            if cur>=target:return mean,v
    dm,dp=weighted("distance_m"); tm,tp=weighted("duration_s")
    return {"pair_count":len(records),"success_count":len(success),"failure_count":len(records)-len(success),"success_flow_coverage":covered/flow if flow else 1.0,"weighted_distance_mean_m":dm,"weighted_distance_p90_m":dp,"weighted_duration_mean_s":tm,"weighted_duration_p90_s":tp}
