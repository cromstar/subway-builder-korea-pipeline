"""P0-B6 deterministic Stage-2-only demand-data projection."""
from __future__ import annotations
import gzip, hashlib, json
from pathlib import Path
from .routing import Stage2RoutedNodeOD
from .nodes import Stage2DemandNodes

RECOMMENDED_GROUP_MAX = 200
ACCEPTABLE_GROUP_MAX = 400

def write_demand_data(nodes: Stage2DemandNodes, routed: Stage2RoutedNodeOD, path: Path, *, max_group_size:int=200):
    if not isinstance(max_group_size, int) or not 0 < max_group_size <= ACCEPTABLE_GROUP_MAX:
        raise ValueError("INVALID_POPULATION_GROUP_MAX")
    by={n.node_id:n for n in nodes.nodes}; points=[]; pops=[]
    for n in sorted(nodes.nodes,key=lambda x:x.node_id): points.append({"id":n.node_id,"location":[n.longitude,n.latitude],"jobs":n.jobs,"residents":n.residents,"popIds":[]})
    point={p['id']:p for p in points}; index=0
    for r in routed.routing_results:
        if r.routing_status!='SUCCESS': raise ValueError('UNROUTED_NODE_OD')
        left=r.flow; split=0
        while left:
            size=min(left,max_group_size); pid=str(index) if split==0 else f'{index}__split_{split:04d}'
            pops.append({"id":pid,"size":size,"residenceId":r.origin_node_id,"jobId":r.destination_node_id,"drivingSeconds":int(round(r.duration_s)),"drivingDistance":int(round(r.distance_m))})
            # The game discovers residents through the residence point's popIds.
            # Keep the job-point association as well, matching established package
            # semantics, without duplicating same-location population IDs.
            point[r.origin_node_id]['popIds'].append(pid)
            if r.destination_node_id != r.origin_node_id:
                point[r.destination_node_id]['popIds'].append(pid)
            left-=size;split+=1
        index+=1
    payload={"points":points,"pops":pops}; validate_demand_data(payload,nodes,routed,max_group_size)
    raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode(); path.parent.mkdir(parents=True,exist_ok=True)
    # gzip.compress with mtime=0 avoids embedding the destination filename.
    path.write_bytes(gzip.compress(raw,mtime=0))
    return hashlib.sha256(path.read_bytes()).hexdigest(),payload
def validate_demand_data(data,nodes,routed,max_group_size=200):
    if not isinstance(max_group_size, int) or not 0 < max_group_size <= ACCEPTABLE_GROUP_MAX:
        raise ValueError("INVALID_POPULATION_GROUP_MAX")
    pts=data.get('points');pops=data.get('pops')
    if not isinstance(pts,list) or not isinstance(pops,list):raise ValueError('INVALID_DEMAND_SCHEMA')
    ids={p['id'] for p in pts};pop_by_id={p['id']:p for p in pops};popids=set(pop_by_id)
    if len(ids)!=len(pts) or len(popids)!=len(pops):raise ValueError('DUPLICATE_DEMAND_ID')
    if any(x['size']<=0 or x['size']>max_group_size or x['residenceId'] not in ids or x['jobId'] not in ids for x in pops):raise ValueError('INVALID_DEMAND_LINK')
    if any(len(p['popIds']) != len(set(p['popIds'])) or any(i not in popids for i in p['popIds']) for p in pts):raise ValueError('INVALID_POP_LINK')
    point={p['id']:p for p in pts}
    links={point_id:set(value['popIds']) for point_id,value in point.items()}
    if any(x['id'] not in links[x['residenceId']] for x in pops):raise ValueError('MISSING_RESIDENCE_POP_LINK')
    if any(x['id'] not in links[x['jobId']] for x in pops):raise ValueError('MISSING_JOB_POP_LINK')
    if any(any(point_id not in (pop_by_id[pop_id]['residenceId'],pop_by_id[pop_id]['jobId']) for pop_id in p['popIds']) for point_id,p in point.items()):raise ValueError('INVALID_POP_LINK_ENDPOINT')
    if sum(p['size'] for p in pops)!=sum(r.flow for r in routed.routing_results):raise ValueError('ROUTE_FLOW_MISMATCH')
    if sum(p['residents'] for p in pts)!=nodes.resident_total or sum(p['jobs'] for p in pts)!=nodes.job_total:raise ValueError('NODE_TOTAL_MISMATCH')
