"""Generic deterministic manual building intake and OSM structure matching."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Iterable, Mapping

import fiona
from shapely.geometry import Point
from shapely.ops import transform


@dataclass(frozen=True)
class StructureMatchPolicy:
    nearest_radius_m: float = 25.0
    ambiguity_distance_m: float = 0.5

    def __post_init__(self):
        if not math.isfinite(self.nearest_radius_m) or self.nearest_radius_m <= 0 or not math.isfinite(self.ambiguity_distance_m) or self.ambiguity_distance_m < 0:
            raise ValueError('INVALID_STRUCTURE_MATCH_POLICY')


def read_stable_ids(path: Path) -> tuple[list[str], int]:
    ids=[]; count=0
    with fiona.open(path) as source:
        if source.crs.to_epsg()!=4326: raise ValueError('MANUAL_SELECTION_CRS_MUST_BE_EPSG4326')
        for feature in source:
            count+=1; p=feature['properties']; sid=p.get('stable_id') or p.get('STABLE_ID')
            if not isinstance(sid,str) or not sid.strip() or sid!=sid.strip() or any(c in sid for c in '\r\n'):
                raise ValueError('UNRESOLVABLE_STABLE_ID')
            ids.append(sid)
    return ids,count


def resolve_removals(aggressive: Iterable[str], manual: Mapping[str,Iterable[str]], restores: Iterable[str]):
    aggressive=set(aggressive); restore=set(restores); provenance={}
    for sid in aggressive: provenance.setdefault(sid,set()).add('aggressive_building_remove_ids.txt')
    manual_ids=set()
    for filename,values in sorted(manual.items()):
        for sid in values: manual_ids.add(sid);provenance.setdefault(sid,set()).add(filename)
    for sid in restore: provenance.setdefault(sid,set()).add('remove_cancel.geojson')
    final=(aggressive|manual_ids)-restore
    return final,provenance,{'aggressive':aggressive,'manual':manual_ids,'restore':restore}


def osm_stable_id(source_identity: str, osm_id: str) -> str:
    if not source_identity or not isinstance(osm_id,str) or len(osm_id)<2 or osm_id[0] not in 'nwa' or not osm_id[1:].isdigit():
        raise ValueError('INVALID_OSM_IDENTITY')
    return f'osm:{source_identity}:{osm_id}'


def plausible_structure(properties: Mapping) -> bool:
    return any(properties.get(k) not in (None,'','no') for k in ('building','building:part','man_made','covered'))


def match_structure(point_lonlat, candidates, project, policy=StructureMatchPolicy()):
    """Candidates are (osm_id, polygon WGS84, tags); no geometry fabrication."""
    point=transform(project,Point(*point_lonlat)); evaluated=[]
    for osm_id,geometry,tags in candidates:
        if geometry.geom_type not in ('Polygon','MultiPolygon') or geometry.is_empty or not geometry.is_valid or not plausible_structure(tags): continue
        metric=transform(project,geometry); distance=point.distance(metric)
        evaluated.append((not metric.contains(point),distance,osm_id,geometry,dict(tags)))
    contained=sorted(x for x in evaluated if not x[0])
    if len(contained)==1:return {'status':'EXACT_CONTAINMENT','candidate':contained[0]}
    if len(contained)>1:return {'status':'AMBIGUOUS','candidates':contained}
    near=sorted(x for x in evaluated if x[1]<=policy.nearest_radius_m)
    if not near:return {'status':'NOT_FOUND','candidates':[]}
    if len(near)>1 and near[1][1]-near[0][1]<=policy.ambiguity_distance_m:return {'status':'AMBIGUOUS','candidates':near}
    return {'status':'NEAREST_UNAMBIGUOUS','candidate':near[0]}


def building_override(properties: Mapping, *, height_m=10.0):
    if not math.isfinite(height_m) or height_m<=0:raise ValueError('INVALID_MANUAL_HEIGHT')
    return {**properties,'height':height_m,'heightSource':'MANUAL_OSM_OVERRIDE','heightRule':'MANUAL_FIXED_10M'}


def foundation_override(properties: Mapping, *, depth_m=10.0):
    if not math.isfinite(depth_m) or depth_m<=0:raise ValueError('INVALID_MANUAL_FOUNDATION_DEPTH')
    return {**properties,'foundationDepth':depth_m,'foundationPolicy':'MANUAL_FIXED_10M','foundationSemantics':'RENDERER_VISUAL_METADATA'}


def merge_feature_stream(existing, additions: Mapping[str,dict], removals:set[str], overrides:Mapping[str,dict]):
    """Merge canonical source stream and bounded additions without materializing source."""
    pending=iter(sorted(additions)); next_id=next(pending,None); previous=None
    for feature in existing:
        sid=feature['properties']['stable_id']
        if previous is not None and sid<=previous:raise ValueError('SOURCE_STREAM_NOT_CANONICAL')
        while next_id is not None and next_id<sid:
            if next_id not in removals:yield additions[next_id]
            previous=next_id;next_id=next(pending,None)
        if next_id==sid:raise ValueError('ADDITION_DUPLICATES_EXISTING_ID')
        if sid not in removals:
            if sid in overrides:feature={'type':'Feature','geometry':feature['geometry'],'properties':overrides[sid]}
            yield feature
        previous=sid
    while next_id is not None:
        if next_id not in removals:yield additions[next_id]
        next_id=next(pending,None)


def neutral_allocation_properties(stable_id, osm_id, area_m2, point_xy, strategy):
    if area_m2<=0 or len(point_xy)!=2:raise ValueError('INVALID_NEUTRAL_ALLOCATION_GEOMETRY')
    return {'schema_version':'stage01-allocation-companion/v1','building_id':stable_id,
      'allocation_point':[float(point_xy[0]),float(point_xy[1])],'allocation_point_crs':'EPSG:5179','footprint_area_m2':float(area_m2),
      'source_lineage':{'geometry_precedence':'MANUAL_OSM_OVERRIDE','match_classification':'MANUAL_VISUAL_ONLY',
        'matching_policy':'MANUAL_EXPLICIT_STRUCTURE','osm_source_ids':osm_id[1:],'primary_source':'OSM','public_source_ids':''},
      'building_strategy':strategy,'strategy_data':{'allocation_strategy_id':'TAE_RC3_PUBLIC_PRIMARY_REPAIRED_V1',
        'allocation_eligible':False,'residential_suitable':False,'workplace_suitable':False,'general_suitable':False,
        'excluded_structure':True,'classification':'MANUAL_VISUAL_ONLY_NO_DEMAND','effective_levels':1.0,
        'levels_source':'MANUAL_VISUAL_ONLY_NO_DEMAND','usable_floor_area_m2':float(area_m2),'area_abnormal_large':False,
        'contextual_workplace_repair':False,'repaired_workplace_suitable':False,
        'classification_repair_policy':'MANUAL_VISUAL_ONLY_NO_DEMAND','weight_derivation':'NONE_ALLOCATION_INELIGIBLE'}}
