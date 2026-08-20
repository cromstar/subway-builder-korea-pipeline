# Migration unresolved items

This document records decisions that must be made before any refactor, move, deletion, commit, or push.

## 1. Repository boundary

`standardization/city-map-pipeline` is the proposed canonical repository root. It has reusable code, schemas, tests, documentation, and SEL/DAEGU profiles, but it was not detected as an independent Git repository during the read-only inspection. Confirm that a new repository should be initialized from this directory rather than from the larger `SubwayBuilderMap` root.

## 2. Stage mapping for legacy scripts

The active `scripts/` directory is predominantly SEL-specific. The standardization package already implements reusable Stage 0-5 contracts, so legacy scripts must not be bulk-copied into the new repository. For each candidate script, approve one of: port behavior into a stage module, retain only as a regression reference, or deprecate.

Airport-additive scripts are especially unresolved. They may support Stage 3 Terminal, but their Stage ownership and any dependency on separate optimization work need explicit confirmation. University and hospital materials must likewise map only to Stage 4 and Stage 5 respectively.

## 3. SEL and TAE regression baselines

Preserve the known-good SEL/TAE results locally. The repository should contain compact baseline manifests, checksums, approvals, source receipts, and validation summaries—not PMTiles, PBF, GeoJSON, Parquet, OSRM graphs, or release ZIPs.

Required confirmation: select the single canonical SEL release/baseline and the single canonical TAE release/baseline for future regression comparisons.

## 4. Generated artifacts and duplicate releases

Multiple SEL release candidates and backups share artifacts or represent historical experiments. They are deletion candidates only after an explicit checksum-based retention plan. No deletion is authorized by this inventory.

## 5. Separate repositories/tools

`depot/` and `tools/map-manager/` are separate or nested project candidates. Their ownership, licensing, and relationship to the Stage 0-5 pipeline are unknown. They are excluded from the initial migration.

## 6. Secrets and local configuration

Four `.env` files were detected under optimization workspaces. Their contents were not read. Keep every `.env`, API key, token, credential cache, and machine-local path outside the repository. Add only a reviewed `.env.example` later if needed, with no secret values.

## 7. Explicit exclusions

The recent OSM-only and cartographic synthetic-demand discussion is outside this migration. Do not introduce its models, files, or requirements into the Stage 0-5 repository scope.

## Next approval gate

After the repository boundary and SEL/TAE baselines are approved, the next safe step is to create a new repository from the proposed canonical root, add an ignore policy for generated/local/secret data, and run only lightweight contract tests. No full SEL or TAE rebuild is required.
