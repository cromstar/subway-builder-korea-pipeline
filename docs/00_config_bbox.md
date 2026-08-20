# Stage 0 — Config / BBOX

## Purpose

Stage 0 defines reviewed city identity, WGS84 spatial boundary, initial view, supported renderer flags, baseline-linked demand parameters, and the source-metadata boundary. It does not build a map, route demand, or modify any Stage 1–5 artifact.

## Inputs and required sources

The authoritative inputs are read-only canonical package `config.json`, the frozen Golden Baseline manifest, and `MIGRATION_SCOPE_v1`. Final payload structure may supply observational regression metrics. Raw OSM, SGIS, KTDB, building data, OSRM graphs, and release binaries are not repository inputs.

Each city has `city.json` and `sources.json`. When final evidence does not establish source vintage or identifier, `sources.json` retains `INFORMATIONAL_TBD` with an empty source list; it must not invent a URL, version, checksum, or machine path.

## City identity and BBOX policy

`spatial.bbox` and `thumbnail_bbox` are `[west, south, east, north]` in WGS84. `initial_view` is a renderer-visible camera state. All values compared directly to canonical config are exact.

## Configuration fields

The supported map flags are `has_foundation_tiles` and `has_ocean_depth`, because both occur in canonical configs. No maxzoom, building-filter, or label/road-language setting is asserted: canonical config does not establish one. `base_point_budget` is the reviewed pre-downstream budget; `final_payload_point_count` and `population_group_max_observed_final` are final-payload observations, not permission to rerun demand generation.

## Paths and validation

Canonical package references use `${SUBWAY_BUILDER_DATA}/canonical/...`. Machine-local absolute paths, traversal, secret-like field names, unsupported fields, invalid BBOX ordering/ranges, and invalid numeric values fail validation.

```bash
python -m pipeline.stage00_config.validate --city SEL
python -m pipeline.stage00_config.validate --city TAE
```

## Freeze / approval gate

After Stage 0 approval, city identity, BBOX, thumbnail BBOX, initial view, canonical version, and supported renderer flags are frozen. A BBOX change invalidates the assumption that downstream Stage 1–5 artifacts remain valid and requires a new downstream review.

## City-specific overrides and known exceptions

SEL and TAE values are independently extracted from their canonical packages. TAE’s observed final maximum population-group size is 220; the older DAEGU 200 policy is not promoted as a TAE-v0.2.1 canonical cap. Source metadata remains a frozen information gap for both cities.

## Provenance

See `reference/<CITY>/final_manifest.json`, `reference/<CITY>/stage_baselines/stage00.json`, and `migration/stage0_migration_report.md`.
