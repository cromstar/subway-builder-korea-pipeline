"""P0-B5 deterministic node O/D decomposition and resumable OSRM routing."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from .core import largest_remainder, parse_route_response
from .nodes import DemandNode, Stage2DemandNodes


class NodeRoutingError(ValueError): pass


def _split_complete_marginals(rows: Mapping[str, int], columns: Mapping[str, int]) -> dict[tuple[str, str], int]:
    """Deterministically allocate complete-support integer marginals.

    Applying largest remainder to every zone-pair independently can round the
    same node up multiple times.  This joint allocation keeps the row and
    column marginals exact before the pair-local node matching step.
    """
    rows = {key: int(value) for key, value in sorted(rows.items()) if value}
    columns = {key: int(value) for key, value in sorted(columns.items()) if value}
    if sum(rows.values()) != sum(columns.values()):
        raise NodeRoutingError("NODE_OD_MARGINAL_INCONSISTENCY")
    total = sum(rows.values())
    if not total:
        return {}
    result = {(row, column): rows[row] * columns[column] // total for row in rows for column in columns}
    row_left = {row: rows[row] - sum(result[(row, column)] for column in columns) for row in rows}
    column_left = {column: columns[column] - sum(result[(row, column)] for row in rows) for column in columns}
    ranked = sorted(result, key=lambda key: (-(rows[key[0]] * columns[key[1]] % total), key))
    while any(row_left.values()):
        progressed = False
        for row, column in ranked:
            if row_left[row] and column_left[column]:
                result[(row, column)] += 1
                row_left[row] -= 1
                column_left[column] -= 1
                progressed = True
        if not progressed:
            raise NodeRoutingError("NODE_OD_INTEGER_SPLIT_INFEASIBLE")
    if any(column_left.values()):
        raise NodeRoutingError("NODE_OD_INTEGER_SPLIT_INFEASIBLE")
    return {key: value for key, value in sorted(result.items()) if value}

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
    outgoing = {}
    for origin in sorted(by_zone):
        zone_flows = {destination: value for (row, destination), value in integer_od.items() if row == origin and value}
        parts = _split_complete_marginals({node.node_id: node.residents for node in by_zone[origin]}, zone_flows)
        for (node_id, destination), value in parts.items():
            outgoing.setdefault((origin, destination), {})[node_id] = value
    incoming = {}
    for destination in sorted(by_zone):
        zone_flows = {origin: value for (origin, column), value in integer_od.items() if column == destination and value}
        parts = _split_complete_marginals(zone_flows, {node.node_id: node.jobs for node in by_zone[destination]})
        for (origin, node_id), value in parts.items():
            incoming.setdefault((origin, destination), {})[node_id] = value
    result: dict[tuple[str,str],int]={}
    for pair, origin_parts in sorted(outgoing.items()):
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
    pending_checkpoint_records = 0; snapshot_interval=max(config.batch_size,4096); journal=_open_checkpoint_journal(checkpoint,identity)
    try:
        for record in records:
            key=(record.origin_node_id,record.destination_node_id)
            if key in output: continue
            if key[0]==key[1]:
                output[key]=RoutedNodeODRecord(*key,record.flow,"SUCCESS",0.0,0.0,0)
            else:
                a,b=node_by_id[key[0]],node_by_id[key[1]]; attempts=0; result=None; status="FAILED_AFTER_RETRIES"
                while attempts <= config.retry_limit:
                    attempts+=1
                    try:
                        payload=(transport or _http_transport)(f"{config.endpoint}/route/v1/{config.profile}/{a.longitude},{a.latitude};{b.longitude},{b.latitude}?overview=false&steps=false&alternatives=false",config.timeout_seconds)
                        if payload.get("code")=="NoRoute": status="NO_ROUTE"; break
                        parsed=parse_route_response(payload); result=(parsed["drivingDistance"],parsed["drivingSeconds"]); status="SUCCESS"; break
                    except (URLError,HTTPError,TimeoutError): continue
                    except ValueError: status="INVALID_RESPONSE"; break
                output[key]=RoutedNodeODRecord(*key,record.flow,status,None if result is None else result[0],None if result is None else result[1],attempts)
            _append_checkpoint_result(journal,key,output[key]); pending_checkpoint_records += 1
            # Keep every completed route in an append-only journal and fsync
            # at the configured batch boundary.  Full snapshots are compacted
            # periodically rather than rewritten per route, avoiding O(N^2)
            # checkpoint I/O while preserving deterministic resume behavior.
            if pending_checkpoint_records >= config.batch_size:
                _flush_checkpoint_journal(journal); pending_checkpoint_records = 0
            if len(output) % snapshot_interval == 0:
                _flush_checkpoint_journal(journal); journal.close(); _write_checkpoint(checkpoint,identity,output); journal=_open_checkpoint_journal(checkpoint,identity)
        _flush_checkpoint_journal(journal); journal.close(); _write_checkpoint(checkpoint,identity,output)
    finally:
        if not journal.closed:
            _flush_checkpoint_journal(journal); journal.close()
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
    data={"results":{}} if not path.exists() else json.loads(path.read_text())
    if data["results"] and any(data.get(k)!=v for k,v in identity.items()): raise NodeRoutingError("ROUTING_CHECKPOINT_SIGNATURE_MISMATCH")
    journal_path=_checkpoint_journal_path(path)
    if journal_path.exists():
        lines=journal_path.read_text(encoding="utf-8").splitlines()
        if lines:
            header=json.loads(lines[0])
            if header.get("identity") != identity: raise NodeRoutingError("ROUTING_CHECKPOINT_SIGNATURE_MISMATCH")
            for line in lines[1:]:
                row=json.loads(line); data["results"][row["key"]]=row["result"]
    return data
def _write_checkpoint(path,identity,results):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix(path.suffix+".tmp")
    data={**identity,"results":{"|".join(k):asdict(v) for k,v in sorted(results.items())}}
    tmp.write_text(json.dumps(data,sort_keys=True),encoding="utf-8"); tmp.replace(path); _checkpoint_journal_path(path).unlink(missing_ok=True)
def _checkpoint_journal_path(path): return path.with_suffix(path.suffix+".journal")
def _open_checkpoint_journal(path,identity):
    journal_path=_checkpoint_journal_path(path); journal_path.parent.mkdir(parents=True,exist_ok=True)
    if not journal_path.exists() or not journal_path.stat().st_size:
        journal_path.write_text(json.dumps({"identity":identity},sort_keys=True)+"\n",encoding="utf-8")
    return journal_path.open("a",encoding="utf-8")
def _append_checkpoint_result(journal,key,result): journal.write(json.dumps({"key":"|".join(key),"result":asdict(result)},sort_keys=True,separators=(",",":"))+"\n")
def _flush_checkpoint_journal(journal):
    journal.flush(); os.fsync(journal.fileno())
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
