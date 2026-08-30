# Packaging and Release Contract

Smoke and release packages use the same package contract. A package is built
only from a certified candidate; packaging never changes demand, routes, map
assets, or source receipts.

## `config.json` version

`config.json.version` is numeric dotted `major.minor` or
`major.minor.patch` only:

```
^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){1,2}$
```

Prefixes, suffixes, prerelease text, city names, leading zero components, and
one- or four-component versions fail closed. A package builder and an archive
auditor both validate this field; invalid input is never silently sanitized.
Smoke-only labels belong in the package directory or filename, never in
`config.json.version`.

## Flat ZIP root

Every archive member is a direct filename at the ZIP root. Wrapper directories
and nested paths such as `data/config.json` or `tiles/CITY.pmtiles` are
invalid, as are traversal, absolute, and backslash paths. Members are written
in stable lexical order with deterministic ZIP metadata.

The direct required package files are:

- `config.json`
- `demand_data.json.gz`
- `buildings_index.bin.gz`
- the city base PMTiles file (for example `KWJ.pmtiles`)
- `railyard_asset` when required by the game package contract

Direct optional files are included only when the certified Stage-1/candidate
contract declares them, for example the foundations PMTiles file,
`roads.geojson.gz`, `runways_taxiways.geojson.gz`, and
`ocean_depth_index.json.gz`.

Validation fails closed for an invalid version, malformed or absent
`config.json`, nested/wrapper members, unsafe paths, duplicate member names,
and a package directory that is not flat. Smoke and release artifacts differ
only by certified input and distribution purpose, not by ZIP structure.

Raw source files, route checkpoints, OSRM graphs, audit directories, candidate
work trees, and smoke ZIPs are local evidence and are not Git inputs by
default.

## Final city lifecycle

1. Stage 0 — config, bbox, and source intake.
2. Stage 1 — base map, including any city-specific post-processing.
3. Stage 2 — commute/base demand.
4. Stage 3 — transport-hub special demand.
5. Stage 4 — university special demand.
6. Stage 5 — hospital special demand.
7. Package — build a flat smoke or release artifact from the certified final
   candidate.
8. Final validation — run full regression and required game smoke.
9. Git — certify authorized local commits, then publish only by normal
   fast-forward after fresh remote verification.

Surface railway-station building removal and inland-water `d = -5` treatment
remain city-specific Stage-1 post-processing decisions. They are never
universal package requirements and are not retroactively imposed on a
certified city.

## Certification and publication

Validate package structure and the candidate before smoke. After human smoke,
run full regression and change-scope checks, create authorized local commits,
then publish only through a fresh-fetch normal fast-forward verification. No
force publication or history rewrite is part of this contract.
