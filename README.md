# City Map Pipeline

Portable, approval-gated methodology and validation for building Subway Builder
Modded Korean city maps and demand layers. Git stores code, city profiles,
schemas, compact reference metadata, documentation, and small tests. Approved
raw source data, generated artifacts, and canonical binaries stay outside Git.

## Canonical references

The current migrated reference cities are:

- **SEL — Seoul:** `SEL-v0.5.8`
- **TAE — Daegu:** `TAE-v0.2.1`

These are read-only regression/provenance references. This repository does not
distribute canonical game ZIPs, PMTiles, raw national datasets, or generated
demand payloads.

## Pipeline stages

1. [Stage 0 — Config / BBOX](docs/00_config_bbox.md)
2. [Stage 1 — Base Map / Visual Completion](docs/01_base_map.md)
3. [Stage 2 — Commute Demand](docs/02_commute_demand.md)
4. [Stage 3 — Terminal Demand](docs/03_terminal_demand.md) — **AIRPORT ONLY**
5. [Stage 4 — University Demand](docs/04_university_demand.md)
6. [Stage 5 — Hospital Demand](docs/05_hospital_demand.md)

Each stage is validated and approved before its commit boundary. Compact Golden
Baselines record exact, semantic, or informational regression expectations;
they do not replace the external canonical binaries.

## Scope and limitations

- Stage 3 currently implements airport demand only. Railway terminals, bus
  terminals, ferry/passenger terminals, and other transport hubs are
  **NOT_IMPLEMENTED** and must not inherit airport methodology.
- Tourism demand is outside the current pipeline scope.
- Surface railway-station building removal is a `MANUAL_AUTHORING_STEP`: a
  creator selects features in QGIS; the pipeline does not decide selections.
- Full production builds require approved external source data and
  stage-specific build tooling. Full OSRM routing is not part of normal unit
  testing.

## External data contract

Use the portable `SUBWAY_BUILDER_DATA` root for approved external data:

```text
${SUBWAY_BUILDER_DATA}/
  canonical/
  national/
  derived/
```

Typical source categories include OSM, SGIS, KTDB, buildings, universities,
hospitals, and transport data. Do not add those raw datasets, canonical ZIPs,
PMTiles, OSRM graphs, or generated demand outputs to Git.

The repository's tests and profile validation run without
`SUBWAY_BUILDER_DATA`. Production source resolution requires an approved data
root and fails clearly when it is absent or incomplete.

## Quick validation

Current validation/test paths use the Python standard library. From repository
root, run:

```bash
python -m compileall pipeline common tests
python -m unittest discover -s tests -v
```

The tests use small synthetic fixtures, do not require raw national data, and
do not run full OSRM routing. Stage-specific production tooling remains
external; for example, Stage 1 binary metadata validation uses `pmtiles` only
when an explicitly supplied PMTiles file is being checked.

## Adding a new city

`cities/TEMPLATE/` is a starting point, not an executable city profile.

1. Define Stage 0 identity, BBOX, and approved source references.
2. Complete Stage 1 base-map and visual contracts.
3. Supply Stage 2 approved commute source, point-budget, and O/D policy.
4. Configure Stage 3 airport demand only if applicable; unsupported terminal
   types remain unsupported.
5. Supply approved Stage 4 campus/enrollment evidence and allocation policy.
6. Supply approved Stage 5 hospital activity, internal-share, and conversion
   policies.
7. Validate, obtain the stage approval gate, and create the next commit
   boundary.

Do not blindly inherit city-specific values. In particular, the Stage 5
TEMPLATE has `internal_share: null`,
`internal_share_basis: REQUIRED_APPROVED_INPUT`, empty conversion rules, and a
non-executable status until an approved city policy is supplied.

## Reproducibility philosophy

Reproducibility comes from approved source provenance, portable city profiles,
validation contracts, compact Golden Baselines, explicit regression modes, and
external-data isolation. Git provides the portable pipeline contracts and
verification surface; it alone does not provide the approved external data or
all production build tools.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
