"""Physical-campus enrollment and additive-layer primitives."""
from __future__ import annotations
from collections import defaultdict

ALLOCATION_MODES={"OFFICIAL_CAMPUS_VALUE","APPROVED_EQUAL_SPLIT","APPROVED_HISTORICAL_RATIO","EXCLUDED_UNVERIFIED"}
COMMUTE_NUMERATOR=4; COMMUTE_DENOMINATOR=5

def validate_campus(record: dict) -> None:
    required=("institution_id","campus_id","physical_location","allocation_mode","provenance_status")
    if any(not record.get(key) for key in required) or record.get("allocation_mode") not in ALLOCATION_MODES: raise ValueError("invalid physical campus record")
    location=record["physical_location"]
    if not isinstance(location,list) or len(location)!=2 or not all(isinstance(v,(int,float)) for v in location): raise ValueError("physical_location must be [lon,lat]")
    if not (-180<=location[0]<=180 and -90<=location[1]<=90): raise ValueError("campus location outside WGS84")

def _allocate(total: int, weights: dict[str,float]) -> dict[str,int]:
    if total<0 or not weights or sum(weights.values())<=0: raise ValueError("invalid allocation")
    raw={k:total*v/sum(weights.values()) for k,v in weights.items()}; out={k:int(v) for k,v in raw.items()}
    for key in sorted(weights,key=lambda k:(-(raw[k]-out[k]),k))[:total-sum(out.values())]: out[key]+=1
    return out

def reconcile_enrollment(campuses: list[dict]) -> dict[str,int]:
    """Allocate only an approved campus value/proxy; unverified is zero."""
    seen=set(); groups=defaultdict(list)
    for row in campuses:
        validate_campus(row)
        if row["campus_id"] in seen: raise ValueError("duplicate physical campus")
        seen.add(row["campus_id"]); groups[row["institution_id"]].append(row)
    result={}
    for institution, rows in groups.items():
        modes={row["allocation_mode"] for row in rows}
        if modes=={"OFFICIAL_CAMPUS_VALUE"}:
            for row in rows:
                value=row.get("verified_enrollment")
                if not isinstance(value,int) or value<0: raise ValueError("official enrollment required")
                result[row["campus_id"]]=value
        elif modes=={"EXCLUDED_UNVERIFIED"}:
            result.update({row["campus_id"]:0 for row in rows})
        elif modes in ({"APPROVED_EQUAL_SPLIT"},{"APPROVED_HISTORICAL_RATIO"}):
            if not all(row.get("approved_proxy") is True for row in rows): raise ValueError("unapproved campus proxy must not allocate demand")
            totals={row.get("institution_enrollment") for row in rows}
            if len(totals)!=1 or not isinstance(next(iter(totals)),int) or next(iter(totals))<0: raise ValueError("approved proxy requires one institution total")
            weights={row["campus_id"]:(1 if modes=={"APPROVED_EQUAL_SPLIT"} else row.get("approved_ratio",0)) for row in rows}
            result.update(_allocate(next(iter(totals)),weights))
        else: raise ValueError(f"mixed/unapproved allocation policy for {institution}")
    return dict(sorted(result.items()))

def convert_student_demand(enrollment: dict[str,int]) -> dict[str,int]:
    """Approved 0.80 policy with deterministic half-up integerization."""
    if any(not isinstance(v,int) or v<0 for v in enrollment.values()): raise ValueError("enrollment must be non-negative integer")
    return {key:(value*COMMUTE_NUMERATOR + COMMUTE_DENOMINATOR//2)//COMMUTE_DENOMINATOR for key,value in sorted(enrollment.items())}

def distribute_origins(total: int, weights: dict[str,int]) -> dict[str,int]: return _allocate(total,weights)

def university_layer(destinations: list[dict], routed_od: list[dict], base_point_ids: set[str]) -> dict:
    points=[{"id":d["id"],"popIds":[]} for d in sorted(destinations,key=lambda d:d["id"])]; by_id={p["id"]:p for p in points}
    if len(by_id)!=len(points): raise ValueError("duplicate university destination")
    populations=[]
    for index,row in enumerate(sorted(routed_od,key=lambda r:(r["origin_id"],r["destination_id"]))):
        if row.get("origin_id") not in base_point_ids or row.get("destination_id") not in by_id or not isinstance(row.get("size"),int) or row["size"]<=0: raise ValueError("invalid university O/D")
        if not all(isinstance(row.get(k),(int,float)) and row[k]>=0 for k in ("drivingDistance","drivingSeconds")): raise ValueError("route fields required")
        pop={"id":f"university-{index:08d}","size":row["size"],"residenceId":row["origin_id"],"jobId":row["destination_id"],"drivingDistance":row["drivingDistance"],"drivingSeconds":row["drivingSeconds"]}
        populations.append(pop); by_id[row["destination_id"]]["popIds"].append(pop["id"])
    return {"points":points,"populations":populations}
