"""Stage 1 base-map contracts and source-normalization adapters."""

from .buildings import NormalizedBuilding, normalize_osm_buildings, normalize_public_buildings, write_normalized_ndjson
from .matching import MatchingPolicy, MergedBuilding, merge_building_sources
from .strategies import BuildingStrategy

__all__ = ["BuildingStrategy", "MatchingPolicy", "MergedBuilding", "NormalizedBuilding", "merge_building_sources", "normalize_osm_buildings", "normalize_public_buildings", "write_normalized_ndjson"]
