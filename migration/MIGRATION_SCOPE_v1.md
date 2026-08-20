# MIGRATION_SCOPE_v1 (frozen)

Status: **READY_FOR_REPO_INITIALIZATION**. Frozen on 2026-08-20 from read-only inventories and Stage 3–5 provenance audits.

## Scope

The initial repository covers Korea city-map pipeline behavior for Stage 0 Config/BBOX, Stage 1 Base Map/visual contract, Stage 2 Commute demand, Stage 3 Terminal demand, Stage 4 University demand, and Stage 5 Hospital demand. It contains reusable code, schemas, city configuration, compact provenance and regression metadata—not source datasets or release packages.

## Explicit exclusions

- Railyard, depot, and map-manager integration
- OSM-only and cartographic synthetic-demand initiatives
- Raw OSM/SGIS/KTDB/HIRA/GIS data, OSRM graphs, PBF/PMTiles, large GeoJSON/Parquet, ZIP releases, and generated workspaces
- Credentials, `.env`, tokens, machine-specific absolute paths, backups and temporary files

## Frozen classification rules

`KEEP_GITHUB` is for reusable implementation/contracts/configuration; `KEEP_REFERENCE` for compact final-behavior evidence; `KEEP_LOCAL_SOURCE` for raw/large/regenerable assets; `DEPRECATED` for replaced entrypoints/package-install tooling; `DELETE_CANDIDATE` for duplicate/temporary artifacts only (never delete in this phase); `EXCLUDED` for out-of-scope systems; `UNRESOLVED` for evidence gaps.

## Canonical baselines (READ_ONLY / NEVER_DELETE)

| City | Version | SHA-256 | Status |
| --- | --- | --- | --- |
| SEL | 0.5.8 | `98962ee43bdb7e073132d948a1314d1c4775bb7b53d3d338b8423ae692cdc33e` | verified |
| TAE | 0.2.1 | `d8efa387a7e0a361aa1e174cc1b4de9f39f0924cbf3099a3e780fa1e5fd22c34` | verified |

## Frozen decisions

- Stage 3: SEL airport is a strong but partial canonical incorporation; retain methodology and release references separately. The -1,418 same-pop-ID total delta is `DEFERRED_UNRESOLVED`, not a blocker.
- Stage 4: retain city-specific campus allocation policies as configuration/override candidates. SEL is partial (444,314 canonical vs 454,733 methodology); TAE is exact (118,057).
- Stage 5: SEL and TAE hospital increments are exactly present in canonical packages. Share parameters are recorded as preserved policy/planning values, not inferred raw-data derivations. TAE's conversion is activity-specific, therefore SEL 0.45 is not common behavior.
- Stage 0–2 have only verified compact metadata in this freeze; unknown metrics are expressly `INFORMATIONAL`/`TBD`, never invented.

## Deletion prohibition

This freeze authorizes no deletion, move, refactor, repository initialization, commit, or push. `DELETE_CANDIDATE` is a future review label only.
