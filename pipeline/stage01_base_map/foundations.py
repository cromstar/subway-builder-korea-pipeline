"""Retained TAE foundation feature contract; renderer depth remains external."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .height import RendererBuilding


@dataclass(frozen=True)
class FoundationPolicy:
    policy_id: str
    status: str
    depth_ratio: float = 0.25
    minimum_depth: float = 1.0
    maximum_depth: float = 30.0


TAE_LEGACY_FOUNDATION_POLICY = FoundationPolicy("TAE_LEGACY_HEIGHT_QUARTER_V1", "LEGACY_BACKED")


def build_foundation_features(records: Iterable[RendererBuilding], *, policy: FoundationPolicy) -> tuple[dict, ...]:
    if policy.status != "LEGACY_BACKED":
        raise ValueError("foundation policy is not legacy-backed")
    result = []
    for record in sorted(records, key=lambda item: item.building.merged_id):
        depth = min(max(record.height * policy.depth_ratio, policy.minimum_depth), policy.maximum_depth)
        result.append({"type": "Feature", "properties": {"stable_id": record.building.merged_id, "foundationDepth": depth}, "geometry": record.building.geometry})
    return tuple(result)
