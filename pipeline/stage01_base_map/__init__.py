"""Stage 1 base-map contracts and source-normalization adapters."""

from .buildings import NormalizedBuilding, normalize_osm_buildings, normalize_public_buildings, write_normalized_ndjson
from .strategies import BuildingStrategy

__all__ = ["BuildingStrategy", "NormalizedBuilding", "normalize_osm_buildings", "normalize_public_buildings", "write_normalized_ndjson"]
