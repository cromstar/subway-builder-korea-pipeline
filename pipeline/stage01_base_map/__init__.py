"""Stage 1 base-map contracts and source-normalization adapters."""

from .buildings import NormalizedBuilding, normalize_osm_buildings, normalize_public_buildings, write_normalized_ndjson
from .height import HeightPolicy, RendererBuilding, SEL_FIXED_10M_HEIGHT_POLICY, finalize_heights
from .matching import MatchingPolicy, MergedBuilding, merge_building_sources
from .strategies import BuildingStrategy
from .allocation_inventory import AllocationInventory, AllocationMetricOps, AllocationPreparationContext, AllocationUsageFeature, LosslessAllocationBuilding, apply_inventory_exclusions, prepare_allocation_inventory, validate_allocation_inventory
from .allocation_companion import ALLOCATION_COMPANION_SCHEMA_VERSION, AllocationCompanionArtifact, AllocationCompanionError, read_allocation_companion, validate_allocation_companion, write_allocation_companion
from .orchestrate import Stage1SubsetResult, build_subset

__all__ = ["ALLOCATION_COMPANION_SCHEMA_VERSION", "AllocationCompanionArtifact", "AllocationCompanionError", "AllocationInventory", "AllocationMetricOps", "AllocationPreparationContext", "AllocationUsageFeature", "BuildingStrategy", "HeightPolicy", "LosslessAllocationBuilding", "MatchingPolicy", "MergedBuilding", "NormalizedBuilding", "RendererBuilding", "SEL_FIXED_10M_HEIGHT_POLICY", "Stage1SubsetResult", "apply_inventory_exclusions", "build_subset", "finalize_heights", "merge_building_sources", "normalize_osm_buildings", "normalize_public_buildings", "prepare_allocation_inventory", "read_allocation_companion", "validate_allocation_companion", "validate_allocation_inventory", "write_allocation_companion", "write_normalized_ndjson"]
