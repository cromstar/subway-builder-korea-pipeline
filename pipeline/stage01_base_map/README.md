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

P0-A3 adds strategy-driven public/OSM merge logic. The retained TAE RC2 policy
uses overlap/coverage/containment scoring, a deterministic public-ID tie-break,
and a one-metre nearest-edge fallback. It preserves public geometry, raw source
lineage, matched OSM tags/name, and unmatched OSM supplements. Public A1
dissolve plus exact-geometry deduplication is explicit. SEL `OSM_PRIMARY`
bypasses cross-source matching; public-primary requires its policy explicitly,
with no city/default fallback. Final height derivation, PMTiles, labels,
foundations, and full orchestration remain unimplemented.

P0-A4 resumes legacy-backed production contracts: TAE RC2 height finalization,
TAE foundation feature depth, retained osmium layer field mapping, and
tippecanoe/pmtiles command plans. `build_subset` connects already approved
external inputs for synthetic/subset validation. It never discovers sources or
station targets. Bilingual labels consume an approved mapping only; automatic
Romanization is rejected.

That evidence gap is now resolved by the explicit SEL-only user policy in
`cities/SEL/stage01_height_policy.json`: unresolved height is 10.0 m with
`FIXED_10M_FALLBACK` provenance and `USER_APPROVED_POLICY` basis. It does not
claim legacy equivalence and is not inherited by TAE or TEMPLATE.

`production.run_stage1` is the source-to-output entrypoint. It requires
approved external inputs and records output/validation/manifest paths. Full
production certification remains pending P0-A5 recertification.

The production path emits canonical `city_labels`, `suburb_labels`, and
`neighborhood_labels`, not a generic labels layer. Approved bilingual entries
preserve the routed layer. Creator exclusions form the authoritative final
building set used by both building and foundation outputs. The final Stage 1
manifest records bbox, profile/strategy, source/mapping/override provenance,
height policy, output hashes, and validation status. Full production
certification remains pending P0-A5 recertification.

## P0-A6R internal allocation contract

`allocation_inventory.py` provides the lossless internal allocation inventory; it is not a renderer artifact. SEL's OSM-primary usage-class inputs are not converted into fake universal suitability booleans. TAE's public-primary inventory retains its exact eligibility, suitability, effective-level and repair fields. An approved legacy usage-area context is explicit preparation input. P0-A6 will project the post-exclusion inventory into a companion artifact for Stage 2.

At runtime, an `OSM_PBF` receipt is dispatched explicitly to the retained
`osmium tags-filter`/`osmium export` adapter; JSON readers are used only for
declared JSON feature inputs. A creator label override is an approved
`override/v1` artifact keyed by stable label ID. It is applied after approved
bilingual mapping, preserves `city_labels`/`suburb_labels`/
`neighborhood_labels`, and records hash plus application metrics in the Stage
1 manifest. Full production certification remains pending P0-A5
recertification.
