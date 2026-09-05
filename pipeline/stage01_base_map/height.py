"""Legacy-backed renderer-height finalization policies.

Only policies with retained, executable evidence live here. SEL's MapGen
fallback remains deliberately unavailable until its legacy semantics recover.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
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
    policy: str | None = None
    a16_max_m: float | None = None
    min_height_per_floor_m: float | None = None
    max_height_per_floor_m: float | None = None
    source_precedence: tuple[str, ...] = ()


HEIGHT_POLICY_SCHEMA_VERSION = "stage01-height-policy/v2"


def height_policy_from_config(data: object) -> HeightPolicy:
    """Read a city-supplied approved height policy without city-name logic."""
    if not isinstance(data, dict):
        raise ValueError("INVALID_HEIGHT_POLICY_CONFIG")
    required = {"schema_version", "policy_id", "status", "policy_basis", "policy", "a16_max_m", "min_height_per_floor_m", "max_height_per_floor_m", "floor_height_coefficient_m", "fixed_fallback_height_m", "source_precedence", "evidence_audit"}
    if set(data) != required or data.get("schema_version") != HEIGHT_POLICY_SCHEMA_VERSION:
        raise ValueError("INVALID_HEIGHT_POLICY_CONFIG")
    if data.get("status") != "USER_APPROVED" or data.get("policy_basis") != "USER_APPROVED_POLICY" or data.get("policy") != "HYBRID_CONSISTENCY":
        raise ValueError("UNAPPROVED_HEIGHT_POLICY")
    try:
        a16_max, min_ratio, max_ratio, coefficient, fallback = (float(data[key]) for key in ("a16_max_m", "min_height_per_floor_m", "max_height_per_floor_m", "floor_height_coefficient_m", "fixed_fallback_height_m"))
    except (TypeError, ValueError):
        raise ValueError("INVALID_HEIGHT_POLICY_CONFIG") from None
    precedence = data.get("source_precedence")
    expected = ("PUBLIC_A16", "PUBLIC_A26_LEVELS", "OSM_EXPLICIT_HEIGHT", "OSM_LEVELS", "FIXED_FALLBACK")
    if not isinstance(data.get("policy_id"), str) or not data["policy_id"].strip() or not isinstance(precedence, list) or tuple(precedence) != expected or not isinstance(data.get("evidence_audit"), str) or not data["evidence_audit"].startswith("audit/") or not (a16_max > 0 and 0 < min_ratio <= max_ratio and coefficient > 0 and fallback > 0):
        raise ValueError("INVALID_HEIGHT_POLICY_CONFIG")
    return HeightPolicy(data["policy_id"], "USER_APPROVED", "USER_APPROVED_POLICY", coefficient, fixed_fallback_height_m=fallback, levels_derived_height_m=coefficient, policy="HYBRID_CONSISTENCY", a16_max_m=a16_max, min_height_per_floor_m=min_ratio, max_height_per_floor_m=max_ratio, source_precedence=expected)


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
    provenance: dict[str, Any] = field(default_factory=dict)


def finalize_heights(records: Iterable[MergedBuilding], *, policy: HeightPolicy, height_overrides: dict[str, float] | None = None) -> tuple[RendererBuilding, ...]:
    """Apply a retained policy, failing closed for evidence-blocked policies."""
    if policy.status == "USER_APPROVED":
        if policy.policy == "HYBRID_CONSISTENCY":
            return _finalize_hybrid_consistency(records, policy)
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


def _finalize_hybrid_consistency(records: Iterable[MergedBuilding], policy: HeightPolicy) -> tuple[RendererBuilding, ...]:
    """Generic approved public-primary height policy with explicit rejection audit."""
    if None in (policy.a16_max_m, policy.min_height_per_floor_m, policy.max_height_per_floor_m, policy.levels_derived_height_m, policy.fixed_fallback_height_m):
        raise ValueError("HYBRID_HEIGHT_POLICY_INCOMPLETE")
    result = []
    for record in sorted(records, key=lambda item: item.merged_id):
        public, osm = record.raw_source_attributes.get("public", ()), record.raw_source_attributes.get("osm", ())
        raw_a16, raw_a26 = _first_raw(public, "A16"), _first_raw(public, "A26")
        raw_osm_height = _first_raw(osm, "height")
        raw_osm_levels = _first_raw(osm, "building:levels", "levels")
        a16, a16_reason = _positive_number(raw_a16)
        a26, _ = _positive_number(raw_a26)
        provenance = {"RAW_A16": raw_a16, "RAW_A26": raw_a26, "RAW_OSM_HEIGHT": raw_osm_height, "RAW_OSM_LEVELS": raw_osm_levels, "A16_REJECTION_REASON": None}
        if a16 is not None:
            if a16 > float(policy.a16_max_m):
                a16, a16_reason = None, "OUT_OF_ABSOLUTE_RANGE"
            elif a26 is not None:
                ratio = a16 / a26
                if not float(policy.min_height_per_floor_m) <= ratio <= float(policy.max_height_per_floor_m):
                    a16, a16_reason = None, "INCONSISTENT_WITH_A26"
        if a16 is not None:
            result.append(RendererBuilding(record, a16, a16 / float(policy.levels_derived_height_m), "PUBLIC_A16", policy.policy_id, provenance)); continue
        provenance["A16_REJECTION_REASON"] = a16_reason
        if a26 is not None:
            result.append(RendererBuilding(record, a26 * float(policy.levels_derived_height_m), a26, "PUBLIC_A26_LEVELS", policy.policy_id, provenance)); continue
        osm_height = _normalized_osm_height(raw_osm_height)
        if osm_height is not None:
            result.append(RendererBuilding(record, osm_height, osm_height / float(policy.levels_derived_height_m), "OSM_EXPLICIT_HEIGHT", policy.policy_id, provenance)); continue
        osm_levels, _ = _positive_number(raw_osm_levels)
        if osm_levels is not None:
            result.append(RendererBuilding(record, osm_levels * float(policy.levels_derived_height_m), osm_levels, "OSM_LEVELS", policy.policy_id, provenance)); continue
        fallback = float(policy.fixed_fallback_height_m)
        result.append(RendererBuilding(record, fallback, fallback / float(policy.levels_derived_height_m), "FIXED_FALLBACK", policy.policy_id, provenance))
    return tuple(result)


def _first_raw(records: Iterable[dict[str, Any]], *keys: str) -> Any:
    for record in records:
        for key in keys:
            if key in record and record[key] is not None and str(record[key]).strip() not in {"", "nan", "None"}:
                return record[key]
    return None


def _positive_number(value: Any) -> tuple[float | None, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, "INVALID_NUMERIC"
    if not math.isfinite(number):
        return None, "INVALID_NUMERIC"
    if number <= 0:
        return None, "NON_POSITIVE"
    return number, None


def _normalized_osm_height(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) and float(value) > 0 else None
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*([+]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:m|meter|meters|metre|metres)?\s*", value, flags=re.IGNORECASE)
    if match is None:
        return None
    number = float(match.group(1))
    return number if math.isfinite(number) and number > 0 else None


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
