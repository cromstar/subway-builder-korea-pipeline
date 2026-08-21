# Stage 1 base-map validation

Validates read-only PMTiles metadata and applies reviewed stable-ID exclusions in memory. It does not build PMTiles.

P0-A1 defines profile-only building strategies: `OSM_PRIMARY` and
`PUBLIC_PRIMARY_OSM_SUPPLEMENT`. SEL and TAE select one explicitly; TEMPLATE
is intentionally non-executable until a creator supplies an approved strategy,
source declarations, and reviewed manual inputs.

P0-A2 ports source-normalization adapters for OSM and public-building inputs.
They emit deterministic WGS84 `NormalizedBuilding` records with raw source
attributes and lineage preserved. For non-WGS84 inputs, callers must provide
the approved CRS transform adapter (the TAE legacy public source is EPSG:5186).
Geometry is accepted only when polygonal and valid, or when an approved repair
adapter repairs it. Public/OSM matching, deduplication, attribute precedence,
and a final combined building set remain pending P0-A3. No PMTiles production
build/repack is implemented here. The adapter can write deterministic NDJSON
records to a caller-selected external work path; it does not write generated
data into this repository.
