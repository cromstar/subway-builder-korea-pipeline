# Repository Initialization Report

## Status

READY_FOR_STAGE0_MIGRATION. Repository initialization only; no Stage 0 migration, legacy migration/refactor, Git add, commit, remote, or push was performed.

## Repository boundary

- Canonical repository target: `/home/tedws/SubwayBuilderPipeline/city-map-pipeline`
- Git initialization: initialized empty repository with branch `main`
- Source frozen scope: `/home/tedws/SubwayBuilderMap/migration_handoff/v1/MIGRATION_SCOPE_v1.md`
- Frozen handoff snapshot: read-only and not modified.

The earlier target `/home/tedws/SubwayBuilderMap/standardization/city-map-pipeline` remains untouched as a legacy/reference workspace. It was rejected because it contains approximately 10.7 GB of legacy/generated material, including ZIP, PMTiles, PBF, Parquet, and large GeoJSON artifacts. Addendum A records the physical-target correction; scope, policy, baselines, and classifications are unchanged.

## Materialized contents

- Git-safe skeleton: README, docs, Stage 0–5 placeholder directories, common, cities, schemas, tests, reference, and migration.
- Golden Baseline metadata: SEL `v0.5.8` and TAE `v0.2.1` final manifests, expected metrics, critical SHA-256 records, and Stage 0–5 baseline JSON.
- Compact migration metadata: frozen scope/classification, baseline plan, unresolved summaries, Stage 3–5 provenance, semantic signatures, and incorporation/policy audits.
- `.gitignore`: based on frozen `proposed_gitignore.txt`, with the requested size/purpose addendum for GeoJSON. It excludes secrets, raw data, release binaries, OSRM/generated assets, caches, and backups without blanket-excluding JSON, CSV, or GeoJSON.

## Validation results

- Tree: all expected top-level entries present.
- JSON: 23 JSON files parsed successfully; no schema-validation suite was available in the frozen skeleton.
- Secret audit: no `.env`, credential/token/key-named files, or secret-like text matches found.
- Forbidden artifact audit: no PBF, PMTiles, Parquet, ZIP, SQLite/DB, or OSRM artifacts found.
- Path audit: copied canonical paths were normalized to `${SUBWAY_BUILDER_DATA}`. Historical SEL airport work/output paths are labeled `historical-local-path:`. Addendum A intentionally records the old and new physical repository locations.
- Size audit: repository candidate is under 120 KB; the largest non-manifest candidate is the compact Stage 4 provenance TSV (about 9 KB). No GitHub-inappropriate large files found.
- Git state: branch `main`; zero tracked files; all materialized files remain untracked candidates.

## Conflicts and unresolved items

- New target was absent before initialization; no target conflict occurred.
- No blocker-level unresolved item remains for repository initialization. Deferred provenance items are preserved verbatim in `migration/`.

## Safety confirmation

No canonical binary, raw/generated artifact, credential, legacy implementation, optimization output, release candidate, or existing legacy workspace file was copied, moved, deleted, or modified.
