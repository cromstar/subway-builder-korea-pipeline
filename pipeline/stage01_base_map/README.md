# Stage 1 base-map validation

Validates read-only PMTiles metadata and applies reviewed stable-ID exclusions in memory. It does not build PMTiles.

P0-A1 also defines profile-only building strategies: `OSM_PRIMARY` and
`PUBLIC_PRIMARY_OSM_SUPPLEMENT`. SEL and TAE select one explicitly; TEMPLATE
is intentionally non-executable until a creator supplies an approved strategy,
source declarations, and reviewed manual inputs. Source adapters, GIS/matching
logic, and PMTiles production build/repack remain pending P0-A2/P0-A3 work.
