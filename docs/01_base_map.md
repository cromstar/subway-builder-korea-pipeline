# Stage 1 — Base Map / Visual Completion

Stage 1 defines a renderer-usable vector base map: structurally valid PMTiles, non-empty buildings, water, landuse/park semantics, city/suburb/neighborhood labels, and compatible foundation/depth assets. It depends on the approved Stage 0 BBOX and does not generate demand or run OSRM.

SEL `v0.5.8` and TAE `v0.2.1` PMTiles verify, use maxzoom 15, and expose the required layers. Parks are represented by `landuse.kind=park`, not a standalone layer. `cities/<CITY>/map.json` records only confirmed facts.

SEL confirms the Korean `name` label field. TAE confirms bilingual administrative anchor fields (`name`, `name_ko`, `name_en`). Road-name language and a common building-filter policy remain deferred. TAE building attributes evidence city-specific MOLIT/OSM integration and are not generalized.

## Production-build contract (P0-A1/P0-A2)

P0-A1 added the contract/profile layer. P0-A2 adds source-normalization
adapters only: OSM and public-building inputs can be converted to deterministic
WGS84 normalized building records with source receipt, feature ID, raw
height/levels/type/name fields, geometry status, and lineage. TAE public
features use their declared EPSG:5186 source CRS and require an approved
transform adapter before WGS84 BBOX intersection. Invalid polygonal geometry
is rejected unless an approved repair adapter is supplied.

P0-A2 does **not** parse a PBF itself, run GIS tools, match public and OSM
features, deduplicate, merge attributes, construct PMTiles, repack tiles, or
perform a full production build. The normalized records are deliberately
separate inputs to P0-A3's matching/deduplication work.

For large-city execution, the adapter can write sorted normalized records as
`stage01-normalized-buildings-ndjson/v1` to a caller-selected external work
path (normally under `${SUBWAY_BUILDER_DATA}/work/`). It never selects a local
machine path or stores intermediates in Git.

## Public/OSM merge contract (P0-A3)

P0-A3 ports the retained TAE RC2 policy for
`PUBLIC_PRIMARY_OSM_SUPPLEMENT`: intersecting candidates use IoU `>= 0.10`,
minimum intersection coverage `>= 0.50`, or containment with coverage
`>= 0.20`. Each OSM feature chooses the highest score, with the public ID as a
stable tie-break; unmatched candidates may use the legacy `<= 1 m` nearest-edge
fallback. Public geometry remains authoritative. Public A1 groups are dissolved
before exact-geometry deduplication; unmatched valid OSM buildings remain OSM
supplements.

The merge output preserves public and OSM IDs, raw source attributes, matching
classification/rule, and geometry source. Raw public height/levels/type take
precedence when present; matched OSM name/tags are retained. This phase does
not derive final renderer height. `OSM_PRIMARY` bypasses all cross-source work.

`PUBLIC_PRIMARY_OSM_SUPPLEMENT` requires an explicit approved matching policy;
it has no national or SEL fallback. Matching receives a production
geometry-operations adapter. That adapter must
implement the legacy spatial-index/intersection/metric-distance semantics (the
TAE legacy script used GeoPandas spatial joins and Shapely in EPSG:5179). No
GIS dependency or full-city matching run is bundled or performed by this phase.
PMTiles, foundations, labels, and orchestration remain pending.

## Production contracts resumed (P0-A4)

The retained TAE RC2 effective-level policy is executable: MOLIT `A26` ground
levels, then matched OSM levels, then MOLIT `A16 / 3`, then a MOLIT use-code
median or one level; output height is levels times three metres. TAE foundation
features use the retained height-quarter rule, clamped to 1–30.

Road, water, and park records preserve the retained osmium tag filters and
renderer fields. Tippecanoe and pmtiles command construction is portable and
external; it does not run a tool or write generated data to Git. A creator
selection file is required before a required building exclusion is applied;
historical exclusion counts never choose targets.

SEL and TAE bilingual rendering are enabled only through a creator-approved
mapping artifact. Mapping entries must be approved, official-confirmed, or
manually verified. Candidate or automatic Romanization is rejected. Full-city
SEL/TAE regression remains pending P0-A5.

SEL now has the explicit SEL-only `FIXED_10M` final fallback policy. It uses
an explicit source height first, an approved levels rule when declared, then a
creator-approved override, and otherwise 10.0 m. Its basis is
`USER_APPROVED_POLICY`, not legacy evidence; TAE and TEMPLATE never inherit it.

The Stage 1 production orchestrator is implemented as
`pipeline.stage01_base_map.production.run_stage1`. It connects explicit
external source inputs through build, validation, and manifest output; full
production certification remains pending P0-A5 recertification.

Production labels retain the canonical MapGen partition: `city` labels write
to `city_labels`, `borough`/`county`/`town`/`suburb` to `suburb_labels`, and
`quarter`/`village`/`neighbourhood`/`hamlet` to `neighborhood_labels`. A
generic `labels` production layer is not valid. Approved bilingual mappings
enrich the routed feature without changing its layer.

Creator building exclusions define the authoritative final building set before
both building and foundation features are emitted. Stage 1 manifests record
bbox, profile, strategy, source and mapping hashes, height-policy provenance,
override provenance, output hashes, and the passing validation result. Full
production certification remains pending P0-A5 recertification.

`OSM_PBF` is an explicit runtime source type: the retained `osmium
tags-filter`/`osmium export` building adapter consumes it before normalization;
it never enters the JSON fixture reader. Creator label overrides use approved
legacy `override/v1` artifacts with exact stable label IDs. They are applied
after approved bilingual mapping, preserve the canonical label layer, and add
their hash and application metrics to Stage 1 provenance. Production
certification remains pending P0-A5 recertification.

The only executable-city building strategies are `OSM_PRIMARY` and
`PUBLIC_PRIMARY_OSM_SUPPLEMENT`. SEL explicitly declares `OSM_PRIMARY`; TAE
explicitly declares `PUBLIC_PRIMARY_OSM_SUPPLEMENT`. There is no national
default: TEMPLATE is non-executable until a creator supplies an approved
strategy, source receipts, and policy inputs.

`OSM_PRIMARY` requires an OSM PBF declaration and does not require public
building footprints. `PUBLIC_PRIMARY_OSM_SUPPLEMENT` requires both OSM and
public-building declarations plus its explicit approved matching policy. Source
declarations are identities and receipts, not raw data, and any declared path template must start with
`${SUBWAY_BUILDER_DATA}/`.

Manual creator judgment is a reproducible input, never an automatic selection
algorithm. Supported declarations are reviewed surface-station building stable
ID exclusions, label overrides, and building-attribute overrides. A required
override must reference a portable `cities/<CITY>/overrides/` artifact. QGIS
continues to select surface-station buildings; the pipeline only validates and
later consumes that reviewed selection.

Foundation/depth asset flags remain Stage 1 profile semantics. Renderer
behavior, including inland-water/ocean-foundation limitations, remains a
runtime limitation and is verified through manual smoke rather than claimed as
solved by this contract.

## City-specific post-processing decisions

After Stage 0 finalizes the BBOX and before Stage 1 execution/final
certification, the producer must report both decisions with a concise
rationale:

```
SURFACE_STATION_REMOVAL = REQUIRED / NOT_REQUIRED / REVIEW_REQUIRED
INLAND_WATER_DEPTH = REQUIRED / NOT_REQUIRED / REVIEW_REQUIRED
```

These decisions do not block initial BBOX definition. A `REQUIRED` or
`REVIEW_REQUIRED` result must be resolved with the appropriate city-specific
receipt before Stage 1 final certification. They are Stage 1 map operations,
not Stage 2 commute or Stage 3–5 special-demand operations.

This rule applies prospectively. Existing certified packages, including the
current KWJ package, are not retroactively changed: both decisions remain
`DEFERRED / NOT RETROACTIVELY REQUIRED` until a separately approved
city-specific Stage 1 post-processing pass.

### Surface railway-station building removal

This is city-specific and never inferred globally from railway tags. When
needed, a creator loads the approved building layer in QGIS and selects only
real, above-ground surface-station buildings, platform roofs, and connecting
passages. The reviewed receipt must use stable building IDs (or an equally
deterministic identifier). The production rebuild removes only those building
features, rebuilds dependent building/foundation indexes, and verifies that
the selected IDs are absent from both visual-building and foundation assets.
It preserves all unrelated map layers and railway lines/tracks. It never
changes Stage 3 transport-hub destinations, special-demand groups, or routes.

If no removal is needed, record `SURFACE_STATION_REMOVAL = NOT_REQUIRED`.
The historical TAE count of 106 is informational only and never selects
another city's targets.

### Inland-water -5 m treatment

This is city-specific and begins with review of the final BBOX and approved
water geometry. When needed, select the applicable inland-water geometry and
encode physical five-metre depth as `d = -5`. Under the proven method, the
original base-map `water` MVT layer is preserved; `ocean_depth_index.json.gz`
is created or updated; matching `ocean_foundations` features carry
`depth_min = -5`; and `hasOceanDepth` is set to `true`. Validation must prove
that every depth geometry is contained by the selected water geometry.

If the BBOX includes coastline or marine geometry, the producer must review
the local geometry and obtain the city decision; there is no automatic global
coastline classifier. If treatment is not needed, record
`INLAND_WATER_DEPTH = NOT_REQUIRED`.

Run `python -m pipeline.stage01_base_map.validate --city <SEL|TAE> --pmtiles <read-only file>`. Manual confirmation remains required for map load, label legibility, building/water/park rendering, removal visibility, and initial view. Full rebuilds and runtime/Railyard changes require separate approval.

## Lossless allocation inventory (P0-A6R)

Stage 1 now has a strategy-specific internal `stage01-lossless-allocation-inventory/v1` after matching/enrichment and before its lean renderer projection. It is the authoritative input for the future P0-A6 allocation companion; `layers/buildings.geojson` remains renderer-facing and must never be reverse-engineered into an allocation model.

`OSM_PRIMARY` retains the SEL-approved metric footprint, usage class/match source, and class/confidence inputs for later SGIS-cell-dependent weights. It does not synthesize universal eligibility or resident/job suitability booleans. `PUBLIC_PRIMARY_OSM_SUPPLEMENT` retains the TAE RC3 metric area, eligibility, suitability, effective levels, usable floor area and contextual workplace repair result/policy. Raw landuse is derivation provenance, not a universal allocation column. Legacy usage-area context is explicit preparation input. Creator exclusions are applied before final inventory, renderer, and foundation projections. Companion artifact packaging is P0-A6 work.

## Allocation companion (P0-A6)

P0-A6 serializes the final approved lossless inventory as deterministic
`layers/allocation_buildings.ndjson` (`stage01-allocation-companion/v1`). It is
a lossless strategy-specific projection, not an extension of the renderer
GeoJSON and not a raw-source reread. The Stage 1 manifest records its relative
path, SHA-256, record count, strategy, authoritative-inventory signature and
stable-ID-set signature. Current historical canonical ZIP packages predate this
additive artifact and therefore report it as not present. Stage 2 allocation
must resolve this manifest entry and may not fall back to renderer fields.
