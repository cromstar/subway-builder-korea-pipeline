"""Retained TAE foundation feature contract; renderer depth remains external."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .height import RendererBuilding


@dataclass(frozen=True)
class FoundationPolicy:
    policy_id: str
    status: str
    policy_basis: str = "LEGACY_BACKED"
    depth_ratio: float = 0.25
    minimum_depth: float = 1.0
    maximum_depth: float = 30.0


TAE_LEGACY_FOUNDATION_POLICY = FoundationPolicy("TAE_LEGACY_HEIGHT_QUARTER_V1", "LEGACY_BACKED")


FOUNDATION_POLICY_SCHEMA_VERSION = "stage01-foundation-policy/v1"


def foundation_policy_from_config(data: object) -> FoundationPolicy:
    """Load renderer-derived foundation metadata policy from typed city data."""
    if not isinstance(data, dict):
        raise ValueError("INVALID_FOUNDATION_POLICY_CONFIG")
    required = {"schema_version", "policy_id", "status", "policy_basis", "policy", "depth_ratio", "minimum_depth_m", "maximum_depth_m", "semantics", "evidence"}
    if set(data) != required or data.get("schema_version") != FOUNDATION_POLICY_SCHEMA_VERSION:
        raise ValueError("INVALID_FOUNDATION_POLICY_CONFIG")
    if data.get("status") != "USER_APPROVED" or data.get("policy_basis") != "USER_APPROVED_POLICY" or data.get("policy") != "RENDERER_DERIVED_RATIO_CLAMP" or data.get("semantics") != "RENDERER_VISUAL_METADATA":
        raise ValueError("UNAPPROVED_FOUNDATION_POLICY")
    try:
        ratio, minimum, maximum = (float(data[key]) for key in ("depth_ratio", "minimum_depth_m", "maximum_depth_m"))
    except (TypeError, ValueError):
        raise ValueError("INVALID_FOUNDATION_POLICY_CONFIG") from None
    if not isinstance(data.get("policy_id"), str) or not data["policy_id"].strip() or not isinstance(data.get("evidence"), str) or not data["evidence"].startswith("audit/") or not (ratio > 0 and minimum >= 0 and minimum <= maximum):
        raise ValueError("INVALID_FOUNDATION_POLICY_CONFIG")
    return FoundationPolicy(data["policy_id"], "USER_APPROVED", "USER_APPROVED_POLICY", ratio, minimum, maximum)


def build_foundation_features(records: Iterable[RendererBuilding], *, policy: FoundationPolicy) -> tuple[dict, ...]:
    if policy.status == "LEGACY_BACKED":
        pass
    elif policy.status == "USER_APPROVED" and policy.policy_basis == "USER_APPROVED_POLICY":
        pass
    else:
        raise ValueError("foundation policy is not approved")
    if not (0 < policy.depth_ratio and 0 <= policy.minimum_depth <= policy.maximum_depth):
        raise ValueError("foundation policy has invalid depth bounds")
    result = []
    for record in sorted(records, key=lambda item: item.building.merged_id):
        depth = min(max(record.height * policy.depth_ratio, policy.minimum_depth), policy.maximum_depth)
        result.append({"type": "Feature", "properties": {"stable_id": record.building.merged_id, "foundationDepth": depth, "foundationPolicy": policy.policy_id, "foundationSemantics": "RENDERER_VISUAL_METADATA"}, "geometry": record.building.geometry})
    return tuple(result)
