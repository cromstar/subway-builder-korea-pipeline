"""Legacy-backed renderer-height finalization policies.

Only policies with retained, executable evidence live here. SEL's MapGen
fallback remains deliberately unavailable until its legacy semantics recover.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any, Iterable

from .matching import MergedBuilding


@dataclass(frozen=True)
class HeightPolicy:
    policy_id: str
    status: str
    policy_basis: str = "LEGACY_BACKED"
    metres_per_level: float = 3.0
    minimum_levels: float = 1.0
    maximum_levels: float = 60.0
    fixed_fallback_height_m: float | None = None
    levels_derived_height_m: float | None = None


TAE_RC2_HEIGHT_POLICY = HeightPolicy("TAE_RC2_EFFECTIVE_LEVELS_V1", "LEGACY_BACKED")
SEL_FIXED_10M_HEIGHT_POLICY = HeightPolicy(
    "SEL_FIXED_10M_V1", "USER_APPROVED", "USER_APPROVED_POLICY",
    fixed_fallback_height_m=10.0,
)


@dataclass(frozen=True)
class RendererBuilding:
    building: MergedBuilding
    height: float
    effective_levels: float
    height_source: str
    height_rule: str


def finalize_heights(records: Iterable[MergedBuilding], *, policy: HeightPolicy, height_overrides: dict[str, float] | None = None) -> tuple[RendererBuilding, ...]:
    """Apply a retained policy, failing closed for evidence-blocked policies."""
    if policy.status == "USER_APPROVED":
        return _finalize_user_approved(records, policy, height_overrides or {})
    if policy.status != "LEGACY_BACKED":
        raise ValueError("height policy is not approved")
    ordered = tuple(sorted(records, key=lambda record: record.merged_id))
    observed: dict[str, list[float]] = {}
    for record in ordered:
        levels, _ = _observed_levels(record)
        if levels is not None:
            observed.setdefault(_use_code(record), []).append(levels)
    medians = {code: float(median(values)) for code, values in observed.items()}
    result = []
    for record in ordered:
        levels, source = _observed_levels(record)
        if levels is None:
            levels = medians.get(_use_code(record), policy.minimum_levels)
            source = "MOLIT_USE_CODE_MEDIAN_OR_ONE"
        levels = min(max(float(levels), policy.minimum_levels), policy.maximum_levels)
        result.append(RendererBuilding(record, levels * policy.metres_per_level, levels, source, policy.policy_id))
    return tuple(result)


def _finalize_user_approved(records: Iterable[MergedBuilding], policy: HeightPolicy, overrides: dict[str, float]) -> tuple[RendererBuilding, ...]:
    if policy.fixed_fallback_height_m is None or policy.policy_basis != "USER_APPROVED_POLICY":
        raise ValueError("USER_APPROVED height policy needs an explicit fallback")
    result = []
    for record in sorted(records, key=lambda item: item.merged_id):
        explicit = _numeric(record.raw_height)
        if explicit is not None and explicit > 0:
            result.append(RendererBuilding(record, explicit, explicit / policy.metres_per_level, "EXPLICIT_SOURCE", policy.policy_id)); continue
        levels = _numeric(record.raw_levels)
        if levels is not None and levels > 0 and policy.levels_derived_height_m is not None:
            result.append(RendererBuilding(record, levels * policy.levels_derived_height_m, levels, "LEVELS_DERIVED", policy.policy_id)); continue
        if record.merged_id in overrides:
            height = _numeric(overrides[record.merged_id])
            if height is None or height <= 0:
                raise ValueError("manual height override must be positive")
            result.append(RendererBuilding(record, height, height / policy.metres_per_level, "MANUAL_OVERRIDE", policy.policy_id)); continue
        fallback = float(policy.fixed_fallback_height_m)
        result.append(RendererBuilding(record, fallback, fallback / policy.metres_per_level, "FIXED_10M_FALLBACK", policy.policy_id))
    return tuple(result)


def _observed_levels(record: MergedBuilding) -> tuple[float | None, str | None]:
    public = record.raw_source_attributes.get("public", ())
    domestic_levels = _first_number(public, "A26")
    if domestic_levels and domestic_levels > 0:
        return domestic_levels, "MOLIT_A26_GROUND_LEVELS"
    osm_levels = _first_number(record.raw_source_attributes.get("osm", ()), "building:levels", "levels")
    if osm_levels and osm_levels > 0:
        return osm_levels, "OSM_BUILDING_LEVELS"
    domestic_height = _first_number(public, "A16")
    if domestic_height and domestic_height > 0:
        return domestic_height / 3.0, "MOLIT_A16_HEIGHT_DIV_3M"
    return None, None


def _first_number(records: Iterable[dict[str, Any]], *keys: str) -> float | None:
    for record in records:
        for key in keys:
            try:
                value = float(record.get(key))
            except (TypeError, ValueError):
                continue
            return value
    return None


def _numeric(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _use_code(record: MergedBuilding) -> str:
    for attrs in record.raw_source_attributes.get("public", ()):
        value = attrs.get("A8")
        if value is not None and str(value).strip():
            return str(value).upper()
    return str(record.raw_building_type or "").upper()
