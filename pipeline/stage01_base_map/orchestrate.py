"""Small Stage 1 subset orchestration over already approved external inputs.

It deliberately does not discover sources, run GIS tools, or choose manual
inputs. Those activities are caller-owned external production prerequisites.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .foundations import FoundationPolicy, build_foundation_features
from .allocation_inventory import AllocationInventory, AllocationMetricOps, AllocationPreparationContext, apply_inventory_exclusions, prepare_allocation_inventory
from .height import HeightPolicy, RendererBuilding, finalize_heights
from .labels import apply_bilingual_mapping, apply_label_override, load_approved_bilingual_mapping, load_approved_label_override, normalize_labels, route_canonical_label_layers
from .layers import normalize_parks, normalize_roads, normalize_water, water_depth_metrics
from .matching import MergedBuilding
from .matching import GeometryOps
from .strategies import BuildingStrategy
from .overrides import apply_feature_exclusions, load_creator_exclusion


@dataclass(frozen=True)
class Stage1SubsetResult:
    buildings: tuple[dict, ...]
    roads: tuple[dict, ...]
    water: tuple[dict, ...]
    parks: tuple[dict, ...]
    labels: dict[str, tuple[dict, ...]]
    foundations: tuple[dict, ...]
    allocation_inventory: AllocationInventory | None
    provenance: dict


def build_subset(*, merged_buildings: Iterable[MergedBuilding], height_policy: HeightPolicy, foundation_policy: FoundationPolicy, road_features: Iterable[dict], water_features: Iterable[dict], park_features: Iterable[dict], label_features: Iterable[dict], bilingual_mapping: Path | None = None, label_override: Path | None = None, building_exclusion: Path | None = None, height_overrides: dict[str, float] | None = None, allocation_strategy: BuildingStrategy | str | None = None, allocation_geometry_ops: AllocationMetricOps | None = None, allocation_context: AllocationPreparationContext | None = None) -> Stage1SubsetResult:
    materialized = tuple(merged_buildings)
    inventory = None
    if allocation_strategy is not None:
        if allocation_geometry_ops is None or allocation_context is None:
            raise ValueError("MISSING_ALLOCATION_PREPARATION_CONTEXT")
        inventory = prepare_allocation_inventory(records=materialized, strategy=allocation_strategy, geometry_ops=allocation_geometry_ops, context=allocation_context)
    rendered: tuple[RendererBuilding, ...] = finalize_heights(materialized, policy=height_policy, height_overrides=height_overrides)
    final_rendered = rendered
    buildings = [{"type": "Feature", "properties": {"stable_id": item.building.merged_id, "height": item.height, "heightSource": item.height_source, "heightRule": item.height_rule, **item.provenance}, "geometry": item.building.geometry} for item in final_rendered]
    provenance: dict = {"height_policy": height_policy.policy_id, "bilingual_mapping": None, "label_override": None, "building_exclusion": None}
    if building_exclusion is not None:
        excluded, report = load_creator_exclusion(building_exclusion)
        buildings, metrics = apply_feature_exclusions(buildings, excluded)
        retained_ids = {str(item["properties"]["stable_id"]) for item in buildings}
        final_rendered = tuple(item for item in rendered if item.building.merged_id in retained_ids)
        if inventory is not None:
            inventory = apply_inventory_exclusions(inventory, excluded)
        provenance["building_exclusion"] = {**report, **metrics}
    elif inventory is not None:
        inventory = apply_inventory_exclusions(inventory, ())
    labels = normalize_labels(label_features)
    if bilingual_mapping is not None:
        mapping, digest = load_approved_bilingual_mapping(bilingual_mapping)
        labels = apply_bilingual_mapping(labels, mapping)
        provenance["bilingual_mapping"] = {"sha256": digest, "mapping_count": len(mapping)}
    if label_override is not None:
        override, report = load_approved_label_override(label_override)
        labels, metrics = apply_label_override(labels, override)
        provenance["label_override"] = {**report, **metrics}
    water = normalize_water(water_features)
    provenance["water_depth"] = water_depth_metrics(water)
    return Stage1SubsetResult(tuple(buildings), normalize_roads(road_features), water, normalize_parks(park_features), route_canonical_label_layers(labels), build_foundation_features(final_rendered, policy=foundation_policy), inventory, provenance)
