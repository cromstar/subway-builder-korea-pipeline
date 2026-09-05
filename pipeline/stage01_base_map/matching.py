"""Legacy-backed public/OSM building matching before final height or PMTiles work.

The RC2 policy is preserved as data.  Geometry operations are supplied by a
spatial adapter so this repository does not bundle a GIS runtime dependency.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Protocol, Sequence

from .buildings import NormalizedBuilding
from .strategies import BuildingStrategy, parse_building_strategy


@dataclass(frozen=True)
class MatchingPolicy:
    policy_id: str
    iou_minimum: float
    minimum_coverage_minimum: float
    containment_coverage_minimum: float
    nearest_edge_distance_maximum_m: float
    geometry_precedence: str = "PUBLIC"


TAE_RC2_LEGACY_POLICY = MatchingPolicy(
    policy_id="TAE_RC2_LEGACY_PUBLIC_OSM_V1",
    iou_minimum=0.10,
    minimum_coverage_minimum=0.50,
    containment_coverage_minimum=0.20,
    nearest_edge_distance_maximum_m=1.0,
)


MATCHING_POLICY_SCHEMA_VERSION = "stage01-building-matching-policy/v1"


def matching_policy_from_config(data: object, *, expected_strategy: BuildingStrategy | str | None = None) -> MatchingPolicy:
    """Read an explicitly approved, city-supplied matching policy.

    The policy is data, not a city-name switch.  Production callers may still
    pass a legacy policy explicitly, but a declared typed policy is validated
    here before it reaches the generic matcher.
    """
    if not isinstance(data, dict):
        raise ValueError("INVALID_MATCHING_POLICY_CONFIG")
    required = {
        "schema_version", "policy_id", "status", "policy_type", "selection",
        "source_strategy", "iou_minimum", "minimum_coverage_minimum",
        "containment_coverage_minimum", "nearest_edge_distance_maximum_m",
        "geometry_precedence", "evidence_audit",
    }
    if set(data) != required or data.get("schema_version") != MATCHING_POLICY_SCHEMA_VERSION:
        raise ValueError("INVALID_MATCHING_POLICY_CONFIG")
    if data.get("status") != "USER_APPROVED" or data.get("policy_type") != "BUILDING_MATCHING":
        raise ValueError("UNAPPROVED_MATCHING_POLICY")
    try:
        strategy = parse_building_strategy(data["source_strategy"])
        expected = None if expected_strategy is None else parse_building_strategy(expected_strategy)
        values = tuple(float(data[name]) for name in (
            "iou_minimum", "minimum_coverage_minimum", "containment_coverage_minimum",
            "nearest_edge_distance_maximum_m",
        ))
    except (KeyError, TypeError, ValueError):
        raise ValueError("INVALID_MATCHING_POLICY_CONFIG") from None
    if strategy is not BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT or (expected is not None and strategy is not expected):
        raise ValueError("MATCHING_POLICY_STRATEGY_MISMATCH")
    if not isinstance(data["policy_id"], str) or not data["policy_id"].strip() or not isinstance(data["selection"], str) or not data["selection"].strip() or not isinstance(data["evidence_audit"], str) or not data["evidence_audit"].startswith("audit/") or data["geometry_precedence"] != "PUBLIC":
        raise ValueError("INVALID_MATCHING_POLICY_CONFIG")
    iou, coverage, containment, nearest = values
    if not (0.0 <= iou <= 1.0 and 0.0 <= coverage <= 1.0 and 0.0 <= containment <= 1.0 and nearest >= 0.0):
        raise ValueError("INVALID_MATCHING_POLICY_CONFIG")
    return MatchingPolicy(data["policy_id"], iou, coverage, containment, nearest, data["geometry_precedence"])


class GeometryOps(Protocol):
    """Spatial implementation boundary; production adapters must use metric distance.

    ``candidate_indices`` must be spatial-index backed for production-sized
    inputs and return only geometries intersecting the query geometry, matching
    the legacy GeoPandas ``sjoin(..., predicate='intersects')`` boundary.
    """

    def candidate_indices(self, geometry: dict[str, Any], candidates: Sequence[dict[str, Any]]) -> Iterable[int]: ...
    def area(self, geometry: dict[str, Any]) -> float: ...
    def intersection_area(self, left: dict[str, Any], right: dict[str, Any]) -> float: ...
    def point_on_surface(self, geometry: dict[str, Any]) -> tuple[float, float]: ...
    def covers_point(self, geometry: dict[str, Any], point: tuple[float, float]) -> bool: ...
    def nearest_indices(self, geometry: dict[str, Any], candidates: Sequence[dict[str, Any]], maximum_distance_m: float) -> Iterable[tuple[int, float]]: ...
    def union(self, geometries: Sequence[dict[str, Any]]) -> dict[str, Any]: ...
    def geometry_key(self, geometry: dict[str, Any]) -> str: ...


@dataclass(frozen=True)
class MatchAudit:
    osm_source_id: str
    candidate_public_ids: tuple[str, ...]
    accepted_public_id: str | None
    rule: str
    classification: str
    score: float | None


@dataclass(frozen=True)
class MergedBuilding:
    merged_id: str
    primary_source: str
    geometry: dict[str, Any]
    geometry_source: str
    raw_height: Any
    raw_levels: Any
    raw_building_type: Any
    raw_name: Any
    public_source_ids: tuple[str, ...]
    osm_source_ids: tuple[str, ...]
    match_classification: str
    match_rule: str
    raw_source_attributes: dict[str, tuple[dict[str, Any], ...]]
    lineage: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MergeResult:
    records: tuple[MergedBuilding, ...]
    audits: tuple[MatchAudit, ...]
    metrics: dict[str, int | str]


@dataclass(frozen=True)
class _PublicRecord:
    merged_id: str
    record: NormalizedBuilding
    source_ids: tuple[str, ...]
    source_attributes: tuple[dict[str, Any], ...]


def merge_building_sources(
    *, strategy: BuildingStrategy | str, public_records: Iterable[NormalizedBuilding] | None,
    osm_records: Iterable[NormalizedBuilding] | None, geometry_ops: GeometryOps,
    policy: MatchingPolicy | None = None,
) -> MergeResult:
    """Apply only the selected building strategy; never branch on city identity."""
    selected = parse_building_strategy(strategy)
    osm = _sorted_records(osm_records, "OSM")
    if selected is BuildingStrategy.OSM_PRIMARY:
        return _osm_primary_result(osm)
    if public_records is None or osm_records is None:
        raise ValueError("PUBLIC_PRIMARY_OSM_SUPPLEMENT requires both public and OSM source sets")
    if policy is None:
        raise ValueError("PUBLIC_PRIMARY_OSM_SUPPLEMENT requires an explicit approved matching policy")
    public = _sorted_records(public_records, "PUBLIC")
    prepared, public_dedup_count = _prepare_public_records(public, geometry_ops)
    return _public_primary_result(prepared, osm, geometry_ops, policy, public_dedup_count, len(public))


class PublicPrimaryComposer:
    """Bounded public-primary matcher.

    The legacy implementation is intentionally retained above as the semantic
    oracle for small, controlled inputs.  This object has the same matching
    rules, but owns only the prepared public primary set while OSM supplements
    are supplied one-at-a-time.  It prevents the production caller from
    retaining a normalized OSM collection alongside the MOLIT collection.
    """

    def __init__(self, *, public: tuple[_PublicRecord, ...], geometry_ops: GeometryOps,
                 policy: MatchingPolicy, public_dedup_count: int, public_input_count: int,
                 progress: Callable[[str, int | None], None] | None = None):
        self.public = public
        self.geometry_ops = geometry_ops
        self.policy = policy
        self.public_dedup_count = public_dedup_count
        self.public_input_count = public_input_count
        self.public_geometries = tuple(item.record.geometry for item in public)
        self.accepted: dict[int, list[tuple[NormalizedBuilding, MatchAudit]]] = {}
        self.unmatched: list[NormalizedBuilding] = []
        self.audits: list[MatchAudit] = []
        self.intersection_pairs = self.ambiguous = self.nearest_matches = self.osm_input_count = 0
        self.progress = progress

    @classmethod
    def from_public_records(cls, records: Iterable[NormalizedBuilding], *, geometry_ops: GeometryOps,
                            policy: MatchingPolicy, progress: Callable[[str, int | None], None] | None = None) -> "PublicPrimaryComposer":
        # Public A1 dissolve and geometry de-duplication are necessarily global;
        # the raw normalized collection is released by the caller immediately
        # after this constructor returns.
        prepared, dedup_count, input_count = _prepare_public_records_streaming(records, geometry_ops, progress=progress)
        return cls(public=prepared, geometry_ops=geometry_ops, policy=policy,
                   public_dedup_count=dedup_count, public_input_count=input_count, progress=progress)

    def add_osm(self, osm_record: NormalizedBuilding) -> None:
        if osm_record.source_kind != "OSM":
            raise ValueError("expected only OSM normalized records")
        self.osm_input_count += 1
        if self.progress is not None and self.osm_input_count % 10000 == 0:
            self.progress("OSM_PROCESSED", self.osm_input_count)
        candidates = _intersection_candidates(osm_record, self.public, self.public_geometries,
                                               self.geometry_ops, self.policy)
        self.intersection_pairs += len(candidates)
        accepted_candidates = [candidate for candidate in candidates if candidate[2]]
        if accepted_candidates:
            accepted_candidates.sort(key=lambda item: (-item[1], self.public[item[0]].merged_id))
            public_index, score, _, _ = accepted_candidates[0]
            candidate_ids = tuple(self.public[index].merged_id for index, _, _, _ in candidates)
            is_ambiguous = len(accepted_candidates) > 1
            self.ambiguous += int(is_ambiguous)
            audit = MatchAudit(osm_record.source_feature_id, candidate_ids, self.public[public_index].merged_id,
                               "INTERSECTION", "AMBIGUOUS" if is_ambiguous else "MATCHED_ONE_TO_ONE", score)
            self.accepted.setdefault(public_index, []).append((osm_record, audit)); self.audits.append(audit)
            return
        nearest = sorted(self.geometry_ops.nearest_indices(osm_record.geometry, self.public_geometries,
                                                            self.policy.nearest_edge_distance_maximum_m),
                         key=lambda item: (item[1], self.public[item[0]].merged_id))
        candidate_ids = tuple(self.public[index].merged_id for index, _, _, _ in candidates)
        if nearest:
            public_index, distance = nearest[0]
            score = 1.0 - distance / 1000.0
            audit = MatchAudit(osm_record.source_feature_id, candidate_ids, self.public[public_index].merged_id,
                               "NEAREST_EDGE_1M", "AMBIGUOUS" if len(nearest) > 1 else "MATCHED_ONE_TO_ONE", score)
            self.accepted.setdefault(public_index, []).append((osm_record, audit)); self.audits.append(audit)
            self.nearest_matches += 1; self.ambiguous += int(len(nearest) > 1)
            return
        audit = MatchAudit(osm_record.source_feature_id, candidate_ids, None, "UNMATCHED", "OSM_ONLY", None)
        self.unmatched.append(osm_record); self.audits.append(audit)

    def finish(self) -> MergeResult:
        merged = [_merge_public_record(record, self.accepted.get(index, []), self.policy)
                  for index, record in enumerate(self.public)]
        merged.extend(_osm_supplement(record) for record in self.unmatched)
        merged.sort(key=lambda record: record.merged_id); _ensure_unique_ids(merged)
        counts = [len(self.accepted.get(index, ())) for index in range(len(self.public))]
        metrics: dict[str, int | str] = {
            "public_input_count": self.public_input_count, "public_prepared_count": len(self.public),
            "osm_input_count": self.osm_input_count, "intersection_candidate_pairs": self.intersection_pairs,
            "matched_pair_count": sum(counts), "one_to_one_count": sum(count == 1 for count in counts),
            "one_to_many_count": sum(count > 1 for count in counts), "many_to_one_count": self.ambiguous,
            "ambiguous_count": self.ambiguous, "public_only_count": sum(count == 0 for count in counts),
            "osm_only_count": len(self.unmatched), "merged_output_count": len(merged),
            "public_geometry_deduplicated": self.public_dedup_count, "nearest_edge_matches": self.nearest_matches,
            "geometry_source_public": sum(record.geometry_source == "PUBLIC" for record in merged),
            "geometry_source_osm": sum(record.geometry_source == "OSM" for record in merged),
            "attribute_precedence": "PUBLIC_RAW_HEIGHT_LEVELS_TYPE; OSM_MATCHED_NAME_AND_TAGS; NO_FINAL_HEIGHT_DERIVATION",
            "policy_id": self.policy.policy_id,
        }
        return MergeResult(tuple(merged), tuple(sorted(self.audits, key=lambda audit: audit.osm_source_id)), metrics)


def merge_public_primary_partitioned(*, public_records: Iterable[NormalizedBuilding],
                                     osm_records: Iterable[NormalizedBuilding], geometry_ops: GeometryOps,
                                     policy: MatchingPolicy) -> MergeResult:
    """Semantically equivalent bounded public-primary composition entry point."""
    composer = PublicPrimaryComposer.from_public_records(public_records, geometry_ops=geometry_ops, policy=policy)
    for record in osm_records:
        composer.add_osm(record)
    return composer.finish()


def _prepare_public_records_streaming(records: Iterable[NormalizedBuilding], ops: GeometryOps, *, progress: Callable[[str, int | None], None] | None = None) -> tuple[tuple[_PublicRecord, ...], int, int]:
    """Prepare the primary collection without a second sorted input tuple.

    Groups are sorted by their stable integrated key exactly as in the legacy
    path.  Singleton groups reuse their normalized record rather than making a
    duplicate dataclass/attribute dictionary; the resulting merged output is
    unchanged because ``_PublicRecord.merged_id`` is the public identity used
    by all downstream policy decisions.
    """
    groups: dict[str, list[NormalizedBuilding]] = {}
    count = 0
    for record in records:
        if record.source_kind != "PUBLIC":
            raise ValueError("expected only PUBLIC normalized records")
        count += 1
        if progress is not None and count % 100_000 == 0:
            progress("PUBLIC_NORMALIZED", count)
        integrated = record.source_attributes.get("A1")
        key = str(integrated).strip() if integrated is not None and str(integrated).strip() else record.source_feature_id
        groups.setdefault(key, []).append(record)
    prepared: list[_PublicRecord] = []
    for key in sorted(groups):
        group = sorted(groups.pop(key), key=lambda record: record.normalized_id)
        first = group[0]
        if len(group) == 1:
            record = first
        else:
            geometry = ops.union([item.geometry for item in group])
            record = NormalizedBuilding(
                normalized_id=f"public:{first.source_receipt_id}:{key}", source_kind="PUBLIC",
                source_receipt_id=first.source_receipt_id, source_feature_id=key,
                source_crs=first.source_crs, normalized_crs=first.normalized_crs, geometry=geometry,
                raw_height=_maximum_raw(group, "raw_height"), raw_levels=_maximum_raw(group, "raw_levels"),
                raw_building_type=_first_present(group, "raw_building_type"), raw_name=_first_present(group, "raw_name"),
                source_attributes=first.source_attributes,
                lineage={"normalization": "P0A2_SOURCE_NORMALIZATION", "public_integrated_key": key},
                geometry_status="PUBLIC_A1_DISSOLVED",
            )
        prepared.append(_PublicRecord(merged_id=f"public:{first.source_receipt_id}:{key}", record=record,
                                      source_ids=tuple(item.source_feature_id for item in group),
                                      source_attributes=tuple(item.source_attributes for item in group)))
    unique: list[_PublicRecord] = []
    seen_geometry: set[str] = set()
    for record in sorted(prepared, key=lambda item: item.merged_id):
        key = ops.geometry_key(record.record.geometry)
        if key not in seen_geometry:
            seen_geometry.add(key); unique.append(record)
    return tuple(unique), len(prepared) - len(unique), count


def _sorted_records(records: Iterable[NormalizedBuilding] | None, expected_source: str) -> tuple[NormalizedBuilding, ...]:
    if records is None:
        return ()
    materialized = tuple(sorted(records, key=lambda record: record.normalized_id))
    if any(record.source_kind != expected_source for record in materialized):
        raise ValueError(f"expected only {expected_source} normalized records")
    return materialized


def _prepare_public_records(records: tuple[NormalizedBuilding, ...], ops: GeometryOps) -> tuple[tuple[_PublicRecord, ...], int]:
    groups: dict[str, list[NormalizedBuilding]] = {}
    for record in records:
        integrated = record.source_attributes.get("A1")
        key = str(integrated).strip() if integrated is not None and str(integrated).strip() else record.source_feature_id
        groups.setdefault(key, []).append(record)
    prepared: list[_PublicRecord] = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda record: record.normalized_id)
        first = group[0]
        geometry = ops.union([record.geometry for record in group])
        prepared.append(_PublicRecord(
            merged_id=f"public:{first.source_receipt_id}:{key}",
            record=NormalizedBuilding(
                normalized_id=f"public:{first.source_receipt_id}:{key}", source_kind="PUBLIC",
                source_receipt_id=first.source_receipt_id, source_feature_id=key,
                source_crs=first.source_crs, normalized_crs=first.normalized_crs, geometry=geometry,
                raw_height=_maximum_raw(group, "raw_height"), raw_levels=_maximum_raw(group, "raw_levels"),
                raw_building_type=_first_present(group, "raw_building_type"), raw_name=_first_present(group, "raw_name"),
                source_attributes=dict(first.source_attributes),
                lineage={"normalization": "P0A2_SOURCE_NORMALIZATION", "public_integrated_key": key},
                geometry_status="PUBLIC_A1_DISSOLVED" if len(group) > 1 else first.geometry_status,
            ),
            source_ids=tuple(record.source_feature_id for record in group),
            source_attributes=tuple(dict(record.source_attributes) for record in group),
        ))
    unique: list[_PublicRecord] = []
    seen_geometry: set[str] = set()
    for record in sorted(prepared, key=lambda item: item.merged_id):
        key = ops.geometry_key(record.record.geometry)
        if key not in seen_geometry:
            seen_geometry.add(key)
            unique.append(record)
    return tuple(unique), len(prepared) - len(unique)


def _public_primary_result(public: tuple[_PublicRecord, ...], osm: tuple[NormalizedBuilding, ...], ops: GeometryOps,
                           policy: MatchingPolicy, public_dedup_count: int, public_input_count: int) -> MergeResult:
    public_geometries = [record.record.geometry for record in public]
    accepted: dict[int, list[tuple[NormalizedBuilding, MatchAudit]]] = {index: [] for index in range(len(public))}
    unmatched: list[NormalizedBuilding] = []
    audits: list[MatchAudit] = []
    intersection_pairs = ambiguous = nearest_matches = 0
    for osm_record in osm:
        candidates = _intersection_candidates(osm_record, public, public_geometries, ops, policy)
        intersection_pairs += len(candidates)
        accepted_candidates = [candidate for candidate in candidates if candidate[2]]
        if accepted_candidates:
            accepted_candidates.sort(key=lambda item: (-item[1], public[item[0]].merged_id))
            public_index, score, _, _ = accepted_candidates[0]
            candidate_ids = tuple(public[index].merged_id for index, _, _, _ in candidates)
            is_ambiguous = len(accepted_candidates) > 1
            ambiguous += int(is_ambiguous)
            audit = MatchAudit(osm_record.source_feature_id, candidate_ids, public[public_index].merged_id,
                               "INTERSECTION", "AMBIGUOUS" if is_ambiguous else "MATCHED_ONE_TO_ONE", score)
            accepted[public_index].append((osm_record, audit)); audits.append(audit)
            continue
        nearest = sorted(ops.nearest_indices(osm_record.geometry, public_geometries, policy.nearest_edge_distance_maximum_m),
                         key=lambda item: (item[1], public[item[0]].merged_id))
        candidate_ids = tuple(public[index].merged_id for index, _, _, _ in candidates)
        if nearest:
            public_index, distance = nearest[0]
            score = 1.0 - distance / 1000.0
            audit = MatchAudit(osm_record.source_feature_id, candidate_ids, public[public_index].merged_id,
                               "NEAREST_EDGE_1M", "AMBIGUOUS" if len(nearest) > 1 else "MATCHED_ONE_TO_ONE", score)
            accepted[public_index].append((osm_record, audit)); audits.append(audit)
            nearest_matches += 1; ambiguous += int(len(nearest) > 1)
        else:
            audit = MatchAudit(osm_record.source_feature_id, candidate_ids, None, "UNMATCHED", "OSM_ONLY", None)
            unmatched.append(osm_record); audits.append(audit)
    merged = [_merge_public_record(record, accepted[index], policy) for index, record in enumerate(public)]
    merged.extend(_osm_supplement(record) for record in unmatched)
    merged.sort(key=lambda record: record.merged_id)
    _ensure_unique_ids(merged)
    public_match_counts = [len(items) for items in accepted.values()]
    metrics: dict[str, int | str] = {
        "public_input_count": public_input_count, "public_prepared_count": len(public), "osm_input_count": len(osm), "intersection_candidate_pairs": intersection_pairs,
        "matched_pair_count": sum(public_match_counts), "one_to_one_count": sum(count == 1 for count in public_match_counts),
        "one_to_many_count": sum(count > 1 for count in public_match_counts), "many_to_one_count": ambiguous,
        "ambiguous_count": ambiguous, "public_only_count": sum(count == 0 for count in public_match_counts),
        "osm_only_count": len(unmatched), "merged_output_count": len(merged), "public_geometry_deduplicated": public_dedup_count,
        "nearest_edge_matches": nearest_matches, "geometry_source_public": sum(record.geometry_source == "PUBLIC" for record in merged),
        "geometry_source_osm": sum(record.geometry_source == "OSM" for record in merged),
        "attribute_precedence": "PUBLIC_RAW_HEIGHT_LEVELS_TYPE; OSM_MATCHED_NAME_AND_TAGS; NO_FINAL_HEIGHT_DERIVATION",
        "policy_id": policy.policy_id,
    }
    return MergeResult(tuple(merged), tuple(sorted(audits, key=lambda audit: audit.osm_source_id)), metrics)


def _intersection_candidates(osm: NormalizedBuilding, public: tuple[_PublicRecord, ...], public_geometries: Sequence[dict[str, Any]],
                             ops: GeometryOps, policy: MatchingPolicy) -> list[tuple[int, float, bool, str]]:
    candidates: list[tuple[int, float, bool, str]] = []
    for index in sorted(set(ops.candidate_indices(osm.geometry, public_geometries))):
        public_record = public[index].record
        intersection = ops.intersection_area(osm.geometry, public_record.geometry)
        osm_area, public_area = ops.area(osm.geometry), ops.area(public_record.geometry)
        union = osm_area + public_area - intersection
        iou = intersection / union if union > 0 else 0.0
        coverage = intersection / min(osm_area, public_area) if min(osm_area, public_area) > 0 else 0.0
        containment = ops.covers_point(public_record.geometry, ops.point_on_surface(osm.geometry)) or ops.covers_point(osm.geometry, ops.point_on_surface(public_record.geometry))
        accepted = iou >= policy.iou_minimum or coverage >= policy.minimum_coverage_minimum or (containment and coverage >= policy.containment_coverage_minimum)
        score = iou * 2.0 + coverage + float(containment)
        candidates.append((index, score, accepted, "INTERSECTION"))
    return candidates


def _merge_public_record(public: _PublicRecord, matched: list[tuple[NormalizedBuilding, MatchAudit]], policy: MatchingPolicy) -> MergedBuilding:
    osm = [item[0] for item in sorted(matched, key=lambda item: (-float(item[1].score or 0), item[0].normalized_id))]
    source_ids = tuple(record.source_feature_id for record in osm)
    classification = "PUBLIC_ONLY" if not osm else ("MATCHED_ONE_TO_ONE" if len(osm) == 1 else "MATCHED_ONE_PUBLIC_TO_MANY_OSM")
    rules = "PUBLIC_ONLY" if not osm else "|".join(sorted({item[1].rule for item in matched}))
    first_osm_name = _first_present(osm, "raw_name") if osm else None
    return MergedBuilding(
        merged_id=public.merged_id, primary_source="PUBLIC", geometry=public.record.geometry, geometry_source=policy.geometry_precedence,
        raw_height=public.record.raw_height if public.record.raw_height is not None else _first_present(osm, "raw_height"),
        raw_levels=public.record.raw_levels if public.record.raw_levels is not None else _first_present(osm, "raw_levels"),
        raw_building_type=public.record.raw_building_type,
        raw_name=first_osm_name if first_osm_name is not None else public.record.raw_name,
        public_source_ids=public.source_ids, osm_source_ids=source_ids, match_classification=classification, match_rule=rules,
        raw_source_attributes={"public": public.source_attributes, "osm": tuple(dict(record.source_attributes) for record in osm)},
        lineage={"primary_source": "PUBLIC", "public_source_ids": "|".join(public.source_ids), "osm_source_ids": "|".join(source_ids),
                 "match_classification": classification, "matching_policy": policy.policy_id, "geometry_precedence": policy.geometry_precedence},
    )


def _osm_supplement(record: NormalizedBuilding) -> MergedBuilding:
    return MergedBuilding(
        merged_id=f"osm:{record.source_receipt_id}:{record.source_feature_id}", primary_source="OSM", geometry=record.geometry,
        geometry_source="OSM", raw_height=record.raw_height, raw_levels=record.raw_levels,
        raw_building_type=record.raw_building_type, raw_name=record.raw_name,
        public_source_ids=(), osm_source_ids=(record.source_feature_id,), match_classification="OSM_ONLY",
        match_rule="OSM_NONOVERLAPPING_SUPPLEMENT", raw_source_attributes={"public": (), "osm": (dict(record.source_attributes),)},
        lineage={"primary_source": "OSM", "public_source_ids": "", "osm_source_ids": record.source_feature_id,
                 "match_classification": "OSM_ONLY", "matching_policy": "NOT_APPLIED", "geometry_precedence": "OSM"},
    )


def _osm_primary_result(osm: tuple[NormalizedBuilding, ...]) -> MergeResult:
    records = tuple(sorted((_osm_supplement(record) for record in osm), key=lambda record: record.merged_id))
    _ensure_unique_ids(records)
    return MergeResult(records, (), {"public_input_count": 0, "osm_input_count": len(osm), "matched_pair_count": 0,
                                      "one_to_one_count": 0, "one_to_many_count": 0, "many_to_one_count": 0,
                                      "ambiguous_count": 0, "public_only_count": 0, "osm_only_count": len(osm),
                                      "merged_output_count": len(records), "strategy": "OSM_PRIMARY", "cross_source_matching": "BYPASSED"})


def _maximum_raw(records: Sequence[NormalizedBuilding], field: str) -> Any:
    values = [getattr(record, field) for record in records if getattr(record, field) is not None]
    numeric: list[tuple[float, Any]] = []
    for value in values:
        try:
            numeric.append((float(value), value))
        except (TypeError, ValueError):
            pass
    return max(numeric, default=(float("-inf"), None), key=lambda item: item[0])[1] if numeric else _first_present(records, field)


def _first_present(records: Sequence[NormalizedBuilding], field: str) -> Any:
    for record in records:
        value = getattr(record, field)
        if value is not None and str(value).strip() not in {"", "nan", "None"}:
            return value
    return None


def _ensure_unique_ids(records: Sequence[MergedBuilding]) -> None:
    identifiers = [record.merged_id for record in records]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("merged building IDs must be unique")
