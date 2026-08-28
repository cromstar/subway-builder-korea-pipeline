"""P0-B3 policy integration for normalized Stage 2 sources only."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping

from .core import integerize_supported, ipf_balance, largest_remainder, require_marginals
from .sources import Stage2NormalizedSources


class Stage2PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Stage2BalancedZoneDemand:
    resident_marginals: Mapping[str, int]
    job_marginals: Mapping[str, int]
    float_od: Mapping[tuple[str, str], float]
    integer_od: Mapping[tuple[str, str], int]
    active_zones: tuple[str, ...]
    excluded_zones: tuple[str, ...]
    protected_pairs: tuple[tuple[str, str], ...]
    policy_metrics: Mapping[str, object]
    balance_metrics: Mapping[str, object]
    provenance: Mapping[str, object]
    stage1_dependency: Mapping[str, object]
    point_budget: int
    # Retained source-normalized grid lineage is a P0-B4 handoff input, not a
    # request to reread SGIS.  Zone totals remain authoritative here.
    grid_demand_records: tuple[object, ...]


def aggregate_zone_marginals(normalized: Stage2NormalizedSources) -> tuple[dict[str, int], dict[str, int]]:
    zones = {item.feature_id for item in normalized.zone_records} | {item.zone_id for item in normalized.grid_demand_records}
    residents = {zone: 0 for zone in zones}; jobs = {zone: 0 for zone in zones}
    for row in normalized.grid_demand_records:
        if row.resident_source_value < 0 or row.employment_source_value < 0: raise Stage2PolicyError("NEGATIVE_SOURCE_MARGINAL")
        residents[row.zone_id] = residents.get(row.zone_id, 0) + row.resident_source_value
        jobs[row.zone_id] = jobs.get(row.zone_id, 0) + row.employment_source_value
    return dict(sorted(residents.items())), dict(sorted(jobs.items()))


def scale_marginal(raw: Mapping[str, int], target: int) -> dict[str, int]:
    if not isinstance(target, int) or target < 0 or any(not isinstance(value, int) or value < 0 for value in raw.values()): raise Stage2PolicyError("INVALID_NORMALIZATION_TARGET_OR_SOURCE")
    if sum(raw.values()) == 0:
        if target: raise Stage2PolicyError("POSITIVE_TARGET_WITH_ZERO_SOURCE")
        return dict(sorted(raw.items()))
    result = largest_remainder(target, dict(raw))
    return dict(sorted(result.items()))


def normalize_marginals(
    raw_residents: Mapping[str, int], raw_jobs: Mapping[str, int], policy: Mapping[str, object]
) -> tuple[dict[str, int], dict[str, int]]:
    """Apply an explicit profile normalization policy before IPF.

    IPF requires equal origin and destination totals.  ``PRESERVE_SOURCE_TOTALS``
    is therefore valid only when the two authoritative raw totals already agree;
    it never silently chooses a replacement target.  ``NORMALIZE_TO_JOB_TOTAL``
    is the explicit policy for retaining the employment total while scaling the
    resident distribution to that same total.
    """
    policy_type = policy.get("policy_type")
    resident_total = sum(raw_residents.values())
    job_total = sum(raw_jobs.values())
    if policy_type == "FIXED_TARGETS":
        return (
            scale_marginal(raw_residents, policy.get("resident_total_target")),
            scale_marginal(raw_jobs, policy.get("job_total_target")),
        )
    if policy_type in {"NORMALIZE_TO_JOB_TOTAL", "EMPLOYMENT_TOTAL_AS_COMMON_TARGET"}:
        return scale_marginal(raw_residents, job_total), scale_marginal(raw_jobs, job_total)
    if policy_type == "PRESERVE_SOURCE_TOTALS":
        if resident_total != job_total:
            raise Stage2PolicyError("PRESERVE_SOURCE_TOTALS_REQUIRES_EQUAL_MARGINAL_TOTALS")
        return dict(sorted(raw_residents.items())), dict(sorted(raw_jobs.items()))
    raise Stage2PolicyError("UNSUPPORTED_NORMALIZATION_POLICY")


def apply_zero_marginal_overrides(residents: Mapping[str, int], jobs: Mapping[str, int], overrides: Mapping[str, str]) -> tuple[dict[str, int], dict[str, int], tuple[str, ...]]:
    residents, jobs = dict(residents), dict(jobs); inactive = []
    for zone, policy in sorted(overrides.items()):
        if zone not in residents or zone not in jobs: raise Stage2PolicyError(f"ZERO_MARGINAL_ZONE_NOT_REGISTERED:{zone}")
        if policy == "JOB_ONLY_ZERO_ORIGIN":
            if residents[zone] != 0: raise Stage2PolicyError(f"JOB_ONLY_ZONE_HAS_RESIDENTS:{zone}")
        elif policy in {"INACTIVE_ZERO_MARGINAL", "INACTIVE_ZERO_MARGINAL_EXCLUDE_FROM_ACTIVE_IPF_MATRIX"}:
            if residents[zone] != 0 or jobs[zone] != 0: raise Stage2PolicyError(f"INACTIVE_ZONE_HAS_DEMAND:{zone}")
            inactive.append(zone)
        else: raise Stage2PolicyError(f"UNKNOWN_ZERO_MARGINAL_POLICY:{policy}")
    return residents, jobs, tuple(inactive)


def execute_external_flow_policy(records, policy: Mapping[str, object]) -> tuple[list, dict]:
    policy_type = policy.get("policy_type")
    if policy_type not in {"INTERNAL_INTERNAL_ONLY", "EXCLUDE_EXTERNAL_FLOWS"}: raise Stage2PolicyError("UNSUPPORTED_EXTERNAL_FLOW_POLICY")
    if policy.get("represent_external_gateway") is not False or policy.get("redistribute_external_flow") is not False: raise Stage2PolicyError("EXTERNAL_GATEWAY_OR_REDISTRIBUTION_NOT_APPROVED")
    if any(row.classification == "UNMATCHED" for row in records): raise Stage2PolicyError("UNMATCHED_OD_CODE_FOR_POLICY")
    classes = ("INTERNAL_INTERNAL", "INTERNAL_EXTERNAL", "EXTERNAL_INTERNAL", "EXTERNAL_EXTERNAL")
    totals = {name: sum(row.flow for row in records if row.classification == name) for name in classes}
    retained = [row for row in records if row.classification == "INTERNAL_INTERNAL"]
    raw_total = sum(totals.values()); retained_total = sum(row.flow for row in retained)
    return retained, {"policy_type": policy_type, "raw_total_flow": raw_total, "internal_internal_flow": totals["INTERNAL_INTERNAL"], "internal_external_flow": totals["INTERNAL_EXTERNAL"], "external_internal_flow": totals["EXTERNAL_INTERNAL"], "external_external_flow": totals["EXTERNAL_EXTERNAL"], "retained_flow": retained_total, "excluded_flow": raw_total - retained_total, "retention_ratio": retained_total / raw_total if raw_total else 0.0, "exclusion_ratio": (raw_total - retained_total) / raw_total if raw_total else 0.0, "gateway_created": False, "redistributed_flow": 0.0}


def build_supported_seed(records, active_zones: Iterable[str], protected_pairs: Iterable[tuple[str, str]]) -> tuple[dict[tuple[str, str], float], tuple[tuple[str, str], ...]]:
    active = set(active_zones); seed: dict[tuple[str, str], float] = {}
    for row in records:
        if row.origin_zone_id not in active or row.destination_zone_id not in active: continue
        if not isinstance(row.flow, (int, float)) or not math.isfinite(row.flow) or row.flow < 0: raise Stage2PolicyError("INVALID_OD_FLOW")
        if row.flow > 0: seed[(row.origin_zone_id, row.destination_zone_id)] = seed.get((row.origin_zone_id, row.destination_zone_id), 0.0) + row.flow
    protected = tuple(sorted(set(protected_pairs)))
    if any(pair not in seed for pair in protected): raise Stage2PolicyError("PROTECTED_PAIR_NOT_IN_SUPPORTED_SEED")
    return dict(sorted(seed.items())), protected


def add_explicit_zero_support(records, seed, residents, jobs, source_metrics, policy):
    """Add floors only for explicit internal zeros in a verified complete matrix."""
    if policy.get("policy_type") != "KTDB_EXPLICIT_ZERO_AS_ELIGIBLE_MODELED_ZERO":
        return seed, set(), {"eligible_internal_zero_cells": 0, "selected_support_cells": 0}
    od = source_metrics.get("od", {})
    rows = int(od.get("input_od_rows", 0)); origins = int(od.get("unique_origin_codes", 0)); dests = int(od.get("unique_destination_codes", 0))
    if rows != origins * dests:
        raise Stage2PolicyError("ZERO_CELL_SOURCE_NOT_COMPLETE_MATRIX")
    floor = float(policy.get("floor", 1e-12))
    if not math.isfinite(floor) or floor <= 0: raise Stage2PolicyError("INVALID_ZERO_CELL_SUPPORT_FLOOR")
    eligible = set(); result = dict(seed)
    for row in records:
        if row.classification != "INTERNAL_INTERNAL" or row.flow != 0: continue
        origin, destination = row.origin_zone_id, row.destination_zone_id
        if origin in residents and destination in jobs and residents[origin] > 0 and jobs[destination] > 0:
            eligible.add((origin, destination)); result.setdefault((origin, destination), floor)
    return dict(sorted(result.items())), eligible, {"eligible_internal_zero_cells": len(eligible), "selected_support_cells": len(eligible), "floor": floor}


def validate_seed_feasibility(seed: Mapping[tuple[str, str], float], residents: Mapping[str, int], jobs: Mapping[str, int]) -> None:
    for zone, value in residents.items():
        if value > 0 and not any(origin == zone for origin, _ in seed): raise Stage2PolicyError(f"UNSUPPORTED_POSITIVE_ORIGIN:{zone}")
    for zone, value in jobs.items():
        if value > 0 and not any(destination == zone for _, destination in seed): raise Stage2PolicyError(f"UNSUPPORTED_POSITIVE_DESTINATION:{zone}")


def balance_zone_demand(normalized: Stage2NormalizedSources, profile: Mapping[str, object], *, protected_pairs: Iterable[tuple[str, str]] = ()) -> Stage2BalancedZoneDemand:
    production = profile["production"]
    raw_residents, raw_jobs = aggregate_zone_marginals(normalized)
    norm = production["normalization_policy"]
    residents, jobs = normalize_marginals(raw_residents, raw_jobs, norm)
    residents, jobs, inactive = apply_zero_marginal_overrides(residents, jobs, production.get("zero_marginal_overrides", {}))
    active = tuple(zone for zone in residents if zone not in inactive)
    active_residents = {zone: residents[zone] for zone in active}; active_jobs = {zone: jobs[zone] for zone in active}
    require_marginals(active_residents, active_jobs)
    retained, external_metrics = execute_external_flow_policy(normalized.od_records, production["external_flow_policy"])
    protected_policy = production.get("protected_pair_policy", {"type": "NONE", "approval_status": "APPROVED"})
    declared_protected = tuple(protected_pairs)
    if protected_policy.get("type") == "NONE" and declared_protected: raise Stage2PolicyError("PROTECTED_PAIR_POLICY_FORBIDS_INPUT")
    if protected_policy.get("type") == "EXPLICIT_PAIRS_ONLY" and protected_policy.get("approval_status") != "APPROVED" and not declared_protected: raise Stage2PolicyError("MISSING_PROTECTED_PAIR_POLICY_INPUT")
    if protected_policy.get("type") not in {"NONE", "EXPLICIT_PAIRS_ONLY"}: raise Stage2PolicyError("UNKNOWN_PROTECTED_PAIR_POLICY")
    seed, protected = build_supported_seed(retained, active, declared_protected)
    seed, zero_support, zero_metrics = add_explicit_zero_support(retained, seed, active_residents, active_jobs, normalized.source_metrics, production.get("zero_cell_policy", {}))
    validate_seed_feasibility(seed, active_residents, active_jobs)
    ipf_policy = production.get("ipf_policy", {"iterations": 1000, "tolerance": 1e-9})
    float_od, ipf_metrics = ipf_balance(seed, active_residents, active_jobs, iterations=ipf_policy["iterations"], tolerance=ipf_policy["tolerance"], return_metrics=True)
    integer_od = integerize_supported(float_od, active_residents, active_jobs)
    zero_final = {pair: flow for pair, flow in float_od.items() if pair in zero_support and flow > 0}
    policy_metrics = {"raw_resident_total": sum(raw_residents.values()), "raw_job_total": sum(raw_jobs.values()), "resident_target": sum(residents.values()), "job_target": sum(jobs.values()), "normalization_policy": dict(norm), "external_flow": external_metrics, "zero_marginal_overrides": dict(production.get("zero_marginal_overrides", {})), "protected_pair_policy": dict(protected_policy), "protected_pair_count": len(protected), "protected_flow_before_balance": sum(seed[pair] for pair in protected), "same_zone_supported_pairs": sum(origin == destination for origin, destination in seed), "same_zone_integer_flow": sum(flow for (origin, destination), flow in integer_od.items() if origin == destination), "zero_cell_support": {**zero_metrics, "originally_zero_cells_used_after_ipf": len(zero_final), "flow_assigned_to_originally_zero_cells": sum(zero_final.values()), "max_final_flow_on_originally_zero_cell": max(zero_final.values(), default=0.0)}}
    balance_metrics = {**ipf_metrics, "supported_pairs": len(seed), "integer_pairs": len(integer_od), "integer_total": sum(integer_od.values()), "integer_row_exact": all(sum(flow for (origin, _), flow in integer_od.items() if origin == zone) == value for zone, value in active_residents.items()), "integer_column_exact": all(sum(flow for (_, destination), flow in integer_od.items() if destination == zone) == value for zone, value in active_jobs.items())}
    if not balance_metrics["integer_row_exact"] or not balance_metrics["integer_column_exact"]: raise Stage2PolicyError("INTEGER_MARGINAL_CLOSURE_FAILURE")
    return Stage2BalancedZoneDemand(dict(sorted(residents.items())), dict(sorted(jobs.items())), dict(sorted(float_od.items())), dict(sorted(integer_od.items())), active, inactive, protected, policy_metrics, balance_metrics, normalized.source_provenance, production["stage1_dependency"], production["point_budget"], tuple(normalized.grid_demand_records))
