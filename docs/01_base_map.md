# Stage 1 — Base Map / Visual Completion

Stage 1 defines a renderer-usable vector base map: structurally valid PMTiles, non-empty buildings, water, landuse/park semantics, city/suburb/neighborhood labels, and compatible foundation/depth assets. It depends on the approved Stage 0 BBOX and does not generate demand or run OSRM.

SEL `v0.5.8` and TAE `v0.2.1` PMTiles verify, use maxzoom 15, and expose the required layers. Parks are represented by `landuse.kind=park`, not a standalone layer. `cities/<CITY>/map.json` records only confirmed facts.

SEL confirms the Korean `name` label field. TAE confirms bilingual administrative anchor fields (`name`, `name_ko`, `name_en`). Road-name language and a common building-filter policy remain deferred. TAE building attributes evidence city-specific MOLIT/OSM integration and are not generalized.

Surface railway-station building removal is `MANUAL_REQUIRED`: a creator loads the building layer in QGIS, visually selects surface-station buildings, saves the selection as a separate file, removes those features from the working building dataset, regenerates/merges PMTiles, then performs the manual visual smoke test. `apply_feature_exclusions` may apply that creator-provided selection file but never decides or reconstructs a selection. The historical TAE count of 106 is informational only; no SEL removal is inferred.

Run `python -m pipeline.stage01_base_map.validate --city <SEL|TAE> --pmtiles <read-only file>`. Manual confirmation remains required for map load, label legibility, building/water/park rendering, removal visibility, and initial view. Full rebuilds and runtime/Railyard changes require separate approval.
