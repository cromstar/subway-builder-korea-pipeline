"""Stage 1 base-map contracts and source-normalization adapters."""

from .buildings import NormalizedBuilding, normalize_osm_buildings, normalize_public_buildings, write_normalized_ndjson
from .height import HeightPolicy, RendererBuilding, SEL_FIXED_10M_HEIGHT_POLICY, finalize_heights
from .matching import MatchingPolicy, MergedBuilding, merge_building_sources
from .strategies import BuildingStrategy
from .orchestrate import Stage1SubsetResult, build_subset

__all__ = ["BuildingStrategy", "HeightPolicy", "MatchingPolicy", "MergedBuilding", "NormalizedBuilding", "RendererBuilding", "SEL_FIXED_10M_HEIGHT_POLICY", "Stage1SubsetResult", "build_subset", "finalize_heights", "merge_building_sources", "normalize_osm_buildings", "normalize_public_buildings", "write_normalized_ndjson"]
