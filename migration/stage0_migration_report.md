# Stage 0 — Config / BBOX Migration Report

## Result

Stage 0 is ready for HQ review. This change defines and validates the Git-safe config/BBOX contract only. No Stage 1–5 implementation, map build, PMTiles generation, OSRM run, demand-data regeneration, canonical ZIP, or legacy workspace was modified.

## Sources inspected

- Read-only canonical packages: SEL `v0.5.8` and TAE `v0.2.1`, using `config.json` and a structural summary of `demand_data.json.gz`.
- Frozen Golden Baseline: `reference/<CITY>/final_manifest.json` and `stage_baselines/stage00.json`.
- Frozen scope: `migration/MIGRATION_SCOPE_v1.md`.
- Legacy/reference-only evidence: SEL city profile and reviewed 15,000-point policy; DAEGU G3 policy/lock for the 5,000-point budget; historical profiles and candidate config were not allowed to override the canonical packages.

## Files created or modified

- `schemas/city.schema.json`
- `pipeline/stage00_config/__init__.py`, `validate.py`, and README
- `cities/{SEL,TAE,TEMPLATE}/city.json` and `sources.json`
- `docs/00_config_bbox.md`
- `tests/test_stage00_config.py`
- `migration/stage0_regression.json`, this report, and `stage0_deferred_items.md`

## Existing Stage 0 inventory audit

The initialized repository contained only Stage 0 placeholder documentation and no reusable implementation, schema, city config, or validator. The legacy standardization profile/schema implementation was inspected as reference only: it was incomplete for the frozen SEL/TAE baselines, permits absolute external paths, and uses the historical `DAEGU` identity. It was therefore not copied. The new dependency-free validator is a minimal Stage 0-only implementation with no Stage 1–5 imports.

## Canonical comparison

SEL and TAE identity, version, bbox, thumbnail bbox, initial view, population target, and the two supported renderer flags match the corresponding canonical `config.json` exactly. The regression JSON records all exact, semantic, and informational checks.

The SEL 15,000 and TAE 5,000 values are reviewed base-point budgets, not final point counts. Final payload counts are 15,119 and 5,033 respectively because downstream demand additions exist. SEL’s observed final group maximum is 200; TAE’s is 220, so the older DAEGU 200 policy was not copied as a TAE final cap.

## Schema, validator, and tests

- `city.schema.json` parses as JSON Schema draft 2020-12.
- The dependency-free validator checks schema-shaped required fields, BBOX ordering/ranges, view ranges, positive demand values, code/reference consistency, portable paths, secret-like field names, and unsupported fields.
- `python -m pipeline.stage00_config.validate --city SEL` and `--city TAE` both passed.
- `python -m unittest -v tests.test_stage00_config` passed all 8 focused tests.
- Initialization-manifest SHA-256 comparison confirms all ten Stage 1–5 placeholder files remain unchanged.

## Known constraints / unresolved items

Source metadata is intentionally `INFORMATIONAL_TBD` for both cities; no raw source version, URL, checksum, or local path was inferred. Canonical config does not establish maxzoom, building filter, or label/road-language policy, so those fields are intentionally absent. Deferred items are recorded in `stage0_deferred_items.md`; none block Stage 0 review.

## Safety confirmation

No secret, raw artifact, machine-local absolute path, or large generated output was introduced. All canonical binary access was read-only. No commit, remote change, or push was performed.
