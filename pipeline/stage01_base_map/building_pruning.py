"""Deterministic aggressive pruning for a DERIVED review candidate only.

This module is not connected to production orchestration. Geometry, height,
allocation and source policies are never modified here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import csv
import math
from pathlib import Path
from typing import Callable, Iterable

import fiona


REASON_ORDER = ('ROAD_INTRUSION', 'TINY_BUILDING', 'BUILDING_OVERLAP')


@dataclass(frozen=True)
class PruningPolicy:
    policy_name: str = 'AGGRESSIVE_VISUAL_BUILDING_PRUNING'
    road_rule: str = 'FIRST_PASS_MATERIAL_INTRUSION_REMOVE'
    tiny_threshold_m2: float = 10.0
    overlap_rule: str = 'REMOVE_SMALLER_AFTER_PREEXISTING_REMOVALS'
    area_crs: str = 'EPSG:5179'
    tie_break: str = 'LEXICOGRAPHIC_STABLE_ID'
    area_tie_absolute_tolerance_m2: float = 1e-6
    area_tie_relative_tolerance: float = 0.0
    pair_processing_order: str = 'LEXICOGRAPHIC_CANONICAL_STABLE_ID_PAIR'
    policy_scope: str = 'DERIVED_REVIEW_CANDIDATE_NOT_PRODUCTION'

    def __post_init__(self):
        fixed = {'policy_name': 'AGGRESSIVE_VISUAL_BUILDING_PRUNING',
                 'road_rule': 'FIRST_PASS_MATERIAL_INTRUSION_REMOVE',
                 'overlap_rule': 'REMOVE_SMALLER_AFTER_PREEXISTING_REMOVALS',
                 'area_crs': 'EPSG:5179', 'tie_break': 'LEXICOGRAPHIC_STABLE_ID',
                 'pair_processing_order': 'LEXICOGRAPHIC_CANONICAL_STABLE_ID_PAIR',
                 'policy_scope': 'DERIVED_REVIEW_CANDIDATE_NOT_PRODUCTION'}
        if any(getattr(self, k) != v for k, v in fixed.items()):
            raise ValueError('UNSUPPORTED_PRUNING_CONTRACT')
        if not math.isfinite(self.tiny_threshold_m2) or self.tiny_threshold_m2 <= 0:
            raise ValueError('INVALID_TINY_THRESHOLD')
        if any(not math.isfinite(v) or v < 0 for v in
               (self.area_tie_absolute_tolerance_m2, self.area_tie_relative_tolerance)):
            raise ValueError('INVALID_TIE_TOLERANCE')

    def receipt(self):
        return {'schema_version': 'building-pruning-review-policy/v1', **asdict(self)}


@dataclass
class PruningPlan:
    reasons: dict[str, tuple[str, ...]]
    pair_decisions: list[dict]
    total: int
    raw_counts: dict[str, int]

    @property
    def surviving_count(self):
        return self.total - len(self.reasons)


def canonical_pairs(pairs: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """Only the existing candidate graph is held, not the building inventory."""
    result = set()
    for a, b in pairs:
        if not a or not b or a == b:
            raise ValueError('INVALID_OVERLAP_PAIR')
        pair = tuple(sorted((a, b)))
        if pair in result:
            raise ValueError('DUPLICATE_OVERLAP_PAIR')
        result.add(pair)
    return sorted(result)


def _valid_area(area):
    if not math.isfinite(area) or area <= 0:
        raise ValueError('INVALID_METRIC_AREA')
    return area


def plan_pruning(*, inventory: Iterable[tuple[str, float]], road_ids: Iterable[str],
                 overlap_pairs: Iterable[tuple[str, str]], area_lookup: Callable[[str], float],
                 policy: PruningPolicy = PruningPolicy()) -> PruningPlan:
    """Stream a unique canonical inventory, then visit a canonical pair graph.

    REMOVE_OVERLAP means an *additional deletion at step 3*, not simple
    membership in an overlapping pair. Earlier removals are never reinstated.
    """
    roads = set(road_ids)
    if any(not isinstance(s, str) or not s for s in roads):
        raise ValueError('INVALID_ROAD_ID')
    missing_roads = set(roads)
    removed: dict[str, tuple[str, ...]] = {}
    total = tiny_count = 0
    previous = None
    for sid, area in inventory:
        if not isinstance(sid, str) or not sid or any(c in sid for c in '\r\n'):
            raise ValueError('INVALID_STABLE_ID')
        if previous is not None and sid <= previous:
            raise ValueError('INVENTORY_NOT_UNIQUE_CANONICAL_ORDER')
        previous = sid
        area = _valid_area(area); total += 1
        reasons = []
        if sid in roads:
            reasons.append('ROAD_INTRUSION'); missing_roads.discard(sid)
        if area < policy.tiny_threshold_m2:
            reasons.append('TINY_BUILDING'); tiny_count += 1
        if reasons: removed[sid] = tuple(reasons)
    if missing_roads:
        raise ValueError('ROAD_ID_MISSING_FROM_FINAL_INVENTORY')
    decisions = []
    overlap_count = 0
    for a, b in canonical_pairs(overlap_pairs):
        area_a, area_b = _valid_area(area_lookup(a)), _valid_area(area_lookup(b))
        prior_a, prior_b = a in removed, b in removed
        loser = None
        if prior_a or prior_b:
            rule = 'ALREADY_COVERED_BY_PRIOR_REMOVAL'
        else:
            equal = math.isclose(area_a, area_b, rel_tol=policy.area_tie_relative_tolerance,
                                 abs_tol=policy.area_tie_absolute_tolerance_m2)
            loser = b if equal else a if area_a < area_b else b
            removed[loser] = ('BUILDING_OVERLAP',)
            overlap_count += 1
            rule = 'AREA_TIE_LEXICOGRAPHIC' if equal else 'REMOVE_SMALLER'
        decisions.append({'STABLE_ID_A': a, 'STABLE_ID_B': b, 'AREA_A_M2': area_a, 'AREA_B_M2': area_b,
                          'A_ALREADY_REMOVED': prior_a, 'B_ALREADY_REMOVED': prior_b,
                          'NEW_REMOVED_ID': loser, 'PAIR_RULE': rule})
        if a not in removed and b not in removed:
            raise ValueError('OVERLAP_POSTCONDITION_FAILED')
    return PruningPlan(removed, decisions, total,
                       {'ROAD_INTRUSION': len(roads), 'TINY_BUILDING': tiny_count, 'BUILDING_OVERLAP': overlap_count})


def removal_fields(reasons, area):
    ordered = [r for r in REASON_ORDER if r in reasons]
    if not ordered or set(reasons) - set(REASON_ORDER):
        raise ValueError('INVALID_REMOVAL_REASONS')
    return {'AREA_M2': area,
            'REMOVE_ROAD_INTRUSION': 'YES' if 'ROAD_INTRUSION' in ordered else 'NO',
            'REMOVE_TINY': 'YES' if 'TINY_BUILDING' in ordered else 'NO',
            'REMOVE_OVERLAP': 'YES' if 'BUILDING_OVERLAP' in ordered else 'NO',
            'PRIMARY_REMOVE_REASON': ordered[0], 'ALL_REMOVE_REASONS': ';'.join(ordered)}


def write_removal_receipts(plan, area_lookup, id_path: Path, csv_path: Path):
    fields = ['STABLE_ID', 'AREA_M2', 'REMOVE_ROAD_INTRUSION', 'REMOVE_TINY', 'REMOVE_OVERLAP',
              'PRIMARY_REMOVE_REASON', 'ALL_REMOVE_REASONS']
    if id_path.exists() or csv_path.exists():
        raise ValueError('REMOVAL_RECEIPT_ALREADY_EXISTS')
    with id_path.open('x', encoding='utf-8', newline='\n') as ids, csv_path.open('x', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=fields); writer.writeheader()
        for sid in sorted(plan.reasons):
            ids.write(sid + '\n')
            writer.writerow({'STABLE_ID': sid, **removal_fields(plan.reasons[sid], area_lookup(sid))})


def write_partitioned_review(*, source: Path, output: Path, plan: PruningPlan,
                             area_lookup: Callable[[str], float], provenance_lookup=None, batch_size=1000):
    """Two indexed layers, exact source geometries/attributes, bounded batches.

    Additional audit fields do not replace production properties. Preserve the
    production `stable_id` spelling (SQLite column names are case-insensitive).
    Layers are written sequentially to avoid competing SQLite writers. Source
    scans are streaming, not new production processing. Validate independently.
    """
    if output.exists() or batch_size <= 0:
        raise ValueError('INVALID_REVIEW_OUTPUT_OR_BATCH')
    counts = {'buildings_pruned': 0, 'buildings_removed': 0}
    with fiona.open(source) as src:
        original = dict(src.schema['properties'])
        geometry_type = src.schema['geometry']
        crs = src.crs
        removed_extra = {'AREA_M2': 'float', 'REMOVE_ROAD_INTRUSION': 'str', 'REMOVE_TINY': 'str',
                         'REMOVE_OVERLAP': 'str', 'PRIMARY_REMOVE_REASON': 'str', 'ALL_REMOVE_REASONS': 'str',
                         'SOURCE_TYPE': 'str', 'PUBLIC_ID': 'str', 'OSM_ID': 'str'}
        if {k.lower() for k in original} & {k.lower() for k in removed_extra}:
            raise ValueError('AUDIT_FIELD_COLLISION_WITH_PRODUCTION_SCHEMA')
    for layer in counts:
        is_removed_layer = layer == 'buildings_removed'
        fields = {**original, **removed_extra} if is_removed_layer else original
        schema = {'geometry': geometry_type, 'properties': fields}
        with fiona.open(source) as src, fiona.open(output, 'w', driver='GPKG', layer=layer, crs=crs,
                        schema=schema, append_subdataset=True, SPATIAL_INDEX='YES') as target:
            batch = []
            for feature in src:
                properties = dict(feature['properties'])
                sid = properties.get('stable_id')
                if not isinstance(sid, str) or not sid: raise ValueError('MISSING_SOURCE_STABLE_ID')
                if (sid in plan.reasons) != is_removed_layer:
                    continue
                item = {'geometry': dict(feature['geometry']), 'properties': properties}
                if is_removed_layer:
                    provenance = provenance_lookup(sid) if provenance_lookup else {}
                    item['properties'].update(removal_fields(plan.reasons[sid], area_lookup(sid)))
                    item['properties'].update({k: provenance.get(k) for k in ('SOURCE_TYPE', 'PUBLIC_ID', 'OSM_ID')})
                batch.append(item); counts[layer] += 1
                if len(batch) >= batch_size:
                    target.writerecords(batch); batch.clear()
            if batch: target.writerecords(batch)
    if counts != {'buildings_pruned': plan.surviving_count, 'buildings_removed': len(plan.reasons)}:
        raise ValueError('PARTITION_COUNT_MISMATCH')
    return counts
