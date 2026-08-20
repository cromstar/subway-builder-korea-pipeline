# Stage 1 — Base Map / Visual Completion Migration Report

## Result

Stage 1 is ready for HQ review. No PMTiles build, OSRM run, demand generation, runtime change, Stage 2–5 implementation, commit, or push was performed.

## Canonical findings

SEL v0.5.8 and TAE v0.2.1 base and foundation PMTiles pass structural verification. Both base maps confirm maxzoom 15; required buildings, water, landuse, and three administrative label layers are non-empty. Parks are `landuse.kind=park`. SEL uses a confirmed Korean `name` label field. TAE has confirmed bilingual `name`, `name_ko`, and `name_en` administrative anchors. Foundation/depth flags and separate foundation PMTiles are confirmed for both cities.

## Contract and city overrides

The common contract is metadata validation plus a data-driven stable-ID exclusion utility. Map generation/release assembly scripts were not copied. Surface railway-station removal is `MANUAL_REQUIRED`: the creator selects features in QGIS, saves a separate selection file, removes those features from the working building dataset, regenerates/merges PMTiles, and completes manual visual smoke testing. The utility may apply that creator-provided file but never selects features. Historical TAE removal count 106 is informational provenance only; a portable manifest is optional. SEL has no final selection evidence.

## Stage 0 deferred items

Maxzoom is confirmed as 15. Building filter, road-language policy, and raw map source version are deferred because final canonical config does not establish them. No Stage 0 config was changed.

## Validation

`validate --city SEL` and `validate --city TAE` passed against read-only extracted canonical PMTiles. Six focused unit tests passed. The regression JSON records exact PMTiles SHA-256/layer contracts and informational metadata counts.

## Manual visual checks

Map load, label legibility, building/water/park rendering, creator-selected station-removal visibility, and initial-view quality require manual runtime confirmation. Runtime integration is expressly out of scope.

## Safety

No raw/large artifacts, secrets, local paths in config/reference, or downstream implementation were introduced. See `stage1_deferred_items.md` for non-blocking scope guards.
