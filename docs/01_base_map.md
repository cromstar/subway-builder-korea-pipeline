# Stage 1 — Base Map / Visual Completion

Stage 1 defines a renderer-usable vector base map: structurally valid PMTiles, non-empty buildings, water, landuse/park semantics, city/suburb/neighborhood labels, and compatible foundation/depth assets. It depends on the approved Stage 0 BBOX and does not generate demand or run OSRM.

SEL `v0.5.8` and TAE `v0.2.1` PMTiles verify, use maxzoom 15, and expose the required layers. Parks are represented by `landuse.kind=park`, not a standalone layer. `cities/<CITY>/map.json` records only confirmed facts.

SEL confirms the Korean `name` label field. TAE confirms bilingual administrative anchor fields (`name`, `name_ko`, `name_en`). Road-name language and a common building-filter policy remain deferred. TAE building attributes evidence city-specific MOLIT/OSM integration and are not generalized.

## Production-build contract (P0-A1)

P0-A1 adds the contract/profile layer only; it does **not** yet implement PBF
processing, public/OSM matching, PMTiles construction, repacking, or a full
production build.

The only executable-city building strategies are `OSM_PRIMARY` and
`PUBLIC_PRIMARY_OSM_SUPPLEMENT`. SEL explicitly declares `OSM_PRIMARY`; TAE
explicitly declares `PUBLIC_PRIMARY_OSM_SUPPLEMENT`. There is no national
default: TEMPLATE is non-executable until a creator supplies an approved
strategy, source receipts, and policy inputs.

`OSM_PRIMARY` requires an OSM PBF declaration and does not require public
building footprints. `PUBLIC_PRIMARY_OSM_SUPPLEMENT` requires both OSM and
public-building declarations; a later phase will port the approved TAE
matching/enrichment/supplement behavior. Source declarations are identities and
receipts, not raw data, and any declared path template must start with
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

Surface railway-station building removal is `MANUAL_REQUIRED`: a creator loads the building layer in QGIS, visually selects surface-station buildings, saves the selection as a separate file, removes those features from the working building dataset, regenerates/merges PMTiles, then performs the manual visual smoke test. `apply_feature_exclusions` may apply that creator-provided selection file but never decides or reconstructs a selection. The historical TAE count of 106 is informational only; no SEL removal is inferred.

Run `python -m pipeline.stage01_base_map.validate --city <SEL|TAE> --pmtiles <read-only file>`. Manual confirmation remains required for map load, label legibility, building/water/park rendering, removal visibility, and initial view. Full rebuilds and runtime/Railyard changes require separate approval.
