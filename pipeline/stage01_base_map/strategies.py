"""Stage 1 building-strategy identifiers; execution is intentionally deferred."""
from __future__ import annotations

from enum import Enum


class BuildingStrategy(str, Enum):
    OSM_PRIMARY = "OSM_PRIMARY"
    PUBLIC_PRIMARY_OSM_SUPPLEMENT = "PUBLIC_PRIMARY_OSM_SUPPLEMENT"


def parse_building_strategy(value: object) -> BuildingStrategy:
    """Return an approved strategy or raise a clear profile-contract error."""
    try:
        return BuildingStrategy(value)
    except (TypeError, ValueError) as error:
        raise ValueError("building_strategy must be OSM_PRIMARY or PUBLIC_PRIMARY_OSM_SUPPLEMENT") from error
