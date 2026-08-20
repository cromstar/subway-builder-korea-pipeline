"""Merge university-only demand additively with a prior-stage payload."""
from __future__ import annotations
import copy

def validate_payload(payload:dict, base_ids:set[str]|None=None)->list[str]:
    points,pops=payload.get("points"),payload.get("populations")
    if not isinstance(points,list) or not isinstance(pops,list): return ["points and populations must be arrays"]
    ids={p.get("id") for p in points if isinstance(p,dict)}; popids={p.get("id") for p in pops if isinstance(p,dict)}; errors=[]
    if len(ids)!=len(points) or len(popids)!=len(pops): errors.append("duplicate identifiers")
    valid_origins=ids if base_ids is None else base_ids
    for pop in pops:
        if not isinstance(pop,dict) or pop.get("residenceId") not in valid_origins or pop.get("jobId") not in ids: errors.append("orphan linkage"); continue
        if not isinstance(pop.get("size"),int) or pop["size"]<=0: errors.append("invalid size")
        if not all(isinstance(pop.get(k),(int,float)) and pop[k]>=0 for k in ("drivingDistance","drivingSeconds")): errors.append("missing route fields")
    if any(not isinstance(p,dict) or not all(x in popids for x in p.get("popIds",[])) for p in points): errors.append("orphan popId")
    return errors

def merge_university(base:dict, layer:dict)->dict:
    if validate_payload(base): raise ValueError("invalid base")
    base_copy,layer_copy=copy.deepcopy(base),copy.deepcopy(layer); base_ids={p["id"] for p in base_copy["points"]}
    if validate_payload(layer_copy,base_ids): raise ValueError("invalid university layer")
    if base_ids & {p["id"] for p in layer_copy["points"]} or {p["id"] for p in base_copy["populations"]}&{p["id"] for p in layer_copy["populations"]}: raise ValueError("duplicate additive IDs")
    by_id={p["id"]:p for p in base_copy["points"]}
    for pop in layer_copy["populations"]: by_id[pop["residenceId"]].setdefault("popIds",[]).append(pop["id"])
    result={"points":sorted(base_copy["points"]+layer_copy["points"],key=lambda p:p["id"]),"populations":sorted(base_copy["populations"]+layer_copy["populations"],key=lambda p:p["id"])}
    if validate_payload(result): raise ValueError("invalid merged payload")
    return result
