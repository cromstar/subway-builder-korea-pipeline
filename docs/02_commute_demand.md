# Stage 02 — Commute Demand

## Purpose

Stage 2 converts approved resident and job marginals plus an observed commute seed into a commute-only base demand. It does not add terminal, university, or hospital demand, and it does not regenerate Stage 1 map artifacts.

## Inputs and boundary

Inputs are approved source receipts, building/node records, administrative crosswalks, commute-purpose O/D seed data, and an environment-provided routing service when routing is explicitly authorized. Source data stays outside Git. Profiles use source identifiers and portable references only. Full-city preprocessing, demand rebuilds, and full OSRM reruns are outside this migration.

## Component contract

| Component | Contract | Cheap regression |
| --- | --- | --- |
| 2A marginal preparation | Equal, non-negative resident/job zone marginals with receipt metadata. | Exact totals |
| 2B building allocation | Supplied suitability weights, deterministic fallback, and conservation. | Allocation total |
| 2C nodes | Aggregate to the configured base-point budget without changing totals. | Budget and totals |
| 2D zones | Deterministically map every node to one approved zone. | Unique complete mapping |
| 2E O/D preparation | Retain only approved O/D scope and supported seed pairs. | Selected pair set |
| 2F IPF/RAS | Balance supported positive cells; do not create structural-zero cells. | Row/column residual |
| 2G integerization | Retain supported cells and preserve integer marginals exactly. | Exact marginals |
| 2H disaggregation | Split each administrative pair across supplied node weights exactly. | Pair conservation |
| 2I routing | Parse/cache environment-provided routing responses; mock or existing artifacts only. | Mock parser |
| 2J assembly | Commute-only point/population links, route fields, no orphan IDs. | Structural validation |

The compact implementation is dependency-free and operates only on supplied records. Production adapters may supply geospatial/table inputs, but must retain these invariants.

## Portable adapters and orchestration

`adapters.py` defines the external-data boundary: source-row canonicalization, portable `${SUBWAY_BUILDER_DATA}` template expansion, building input validation and allocation, building-to-node aggregation, deterministic zone assignment and frozen mapping serialization, node weights, and commute-only payload assembly. `orchestrate.py` documents the executable sequence from source adapters through validation. Missing external data raises a portable source/config error; no machine-local path is embedded in Git. `stage02_typed_source_receipt.schema.json` defines the P0-B1 receipt metadata contract.

## Typed receipts and future production contract

P0-B1 establishes the production input contract without parsing SGIS or KTDB data. A city profile declares typed receipts for `SGIS_RESIDENT_GRID`, `SGIS_EMPLOYMENT_GRID`, `SGIS_GRID_BOUNDARY`, `ADMIN_ZONE_BOUNDARY`, `COMMUTE_OD`, `COMMUTE_OD_CODEBOOK`, and `STAGE1_BUILDING_OUTPUT`. Source type comes from the receipt, never a filename extension.

Tracked source paths are portable `${SUBWAY_BUILDER_DATA}` references. Approved receipts carry an expected SHA-256; missing or unapproved required receipts raise typed prerequisites such as `MISSING_OD_SOURCE`. Stage 2 consumes the certified Stage 1 building artifact and its manifest, rather than reprocessing Stage 1 raw OSM or public-building sources.

Profiles hold approved external-flow, normalization, point-budget, grid-inclusion, and zero-marginal policies. SEL declares fixed resident/job targets of 9,854,918 and a 15,000 point budget. TAE declares `INTERNAL_INTERNAL_ONLY`, no external gateway or redistribution, fixed targets of 1,095,792, a 5,000 point budget, and its zone exceptions as profile data.

The future interface is `pipeline.stage02_commute.production.run_stage2(profile, stage1_output, source_root, work_root, output_root, runtime_config) -> Stage2Output`. The OSRM endpoint belongs to runtime configuration; the city profile holds routing policy only. SGIS/KTDB parsing, O/D reconciliation, allocation, optimization, routing, demand-data writing, and full orchestration remain later P0-B work.

## P0-B2 raw source adapters and reconciliation

P0-B2 adds receipt-dispatched runtime readers for SGIS resident/employment 100m tables, SGIS grid and administrative boundary vectors, commute O/D tables, and O/D codebooks/crosswalks. The retained SEL SGIS reader preserves the legacy CP949, headerless `year, GRID_CD, item_code, value` form and metric codes; the commute O/D reader preserves UTF-8-SIG header fields, direction, same-zone rows, and raw flow. Vector readers require an explicit CRS and normalize centroids/geometries to WGS84 through the legacy GIS runtime.

`reconcile_grid_admin` uses profile-supplied centroid BBOX inclusion (inclusive edge behavior) and a single deterministic zone covering the centroid. It does not add clipping or area weighting. `reconcile_od_codebook` retains every input O/D row, reports unmatched codes, and emits `INTERNAL_INTERNAL`, `INTERNAL_EXTERNAL`, `EXTERNAL_INTERNAL`, `EXTERNAL_EXTERNAL`, or `UNMATCHED`; it does not execute external-flow policy.

The P0-B3 handoff is `Stage2NormalizedSources`: sorted grid demand records, zones, reconciled O/D records, raw-source metrics, and compact receipt provenance. It contains raw values only—no final normalization, IPF/RAS, integerization, building allocation, point optimization, routing, or demand-data assembly has occurred.

## P0-B3 zone policy and balancing boundary

`balance_zone_demand(Stage2NormalizedSources, profile)` aggregates raw zone marginals, applies the profile normalization targets with the existing deterministic largest-remainder primitive, executes the declared external-flow policy, applies profile-driven zero-marginal states, validates supported seed feasibility, then reuses the existing `ipf_balance` and `integerize_supported` cores. The output is `Stage2BalancedZoneDemand`: final zone marginals, float/integer administrative O/D, active/inactive zones, policy/convergence metrics, provenance, Stage 1 dependency reference, and point budget for P0-B4.

`EMPLOYMENT_TOTAL_AS_COMMON_TARGET` is the common pre-special-demand base policy: the actual SGIS employment total is preserved as the common marginal target, and the resident spatial distribution is proportionally rescaled to that total with deterministic largest-remainder rounding. Special demand is additive only after this base-demand stage. This policy is profile data, never city-name branching.

TAE retains only `INTERNAL_INTERNAL` O/D and creates neither a gateway nor redistributed flow. `JOB_ONLY_ZERO_ORIGIN` and inactive zero-marginal handling are profile entries, not zone-number branches. SEL protected pairs are explicit approved input only; their absence is a typed prerequisite rather than an automatically invented set. Same-zone support is retained.

P0-B3 does not allocate residents/jobs to buildings, create or optimize nodes, call OSRM, or write demand data.

## P0-B4 Stage 1 building allocation and nodes

P0-B4 consumes `Stage2BalancedZoneDemand` plus the certified Stage 1
`buildings.geojson` FeatureCollection and its manifest/hash. It never rereads
raw OSM or public-building sources. The retained normalized grid lineage is
carried through the P0-B3 handoff solely to distribute approved zone marginals;
it is not a raw-source reread.

Resident and job allocations are independently measured. The profile-driven
legacy strategy uses Stage 1 building grid identity when available, then a
250m eligible-building search, then the reviewed grid-centroid fallback point.
Allocation is deterministic, weighted by Stage 1-provided area/height where
present, and preserves exact grid, zone, and city totals. A no-target condition
fails explicitly rather than dropping demand.

Allocations aggregate into zone-preserving 200m raw nodes. The city point
budget is profile policy (SEL 15,000; TAE 5,000). Where merging is required,
the retained strategy is deterministic zone-preserving
`sqrt(residents + jobs)` clustering with stable IDs and merge-distance metrics.
`Stage2DemandNodes` carries optimized nodes and unchanged integer zone O/D to
P0-B5. P0-B4 performs no node-level O/D decomposition, OSRM call, routing
batching, or demand-data writing.

P0-A6R corrects the future Stage 1 input boundary: Stage 2 will consume a post-exclusion allocation companion projected from Stage 1's strategy-specific lossless inventory, not renderer `buildings.geojson` and never raw OSM/public sources. SEL supplies approved usage-class/match inputs for SGIS-dependent weights; TAE supplies exact eligibility/suitability/effective-level/repair fields. A flat universal boolean contract is invalid for both strategies.

P0-A6 makes that boundary executable: P0-B4 resolves the manifest-declared
`stage01-allocation-companion/v1` NDJSON artifact, verifies its SHA, schema,
record count and signatures, then dispatches by building strategy. SEL requires
its legacy footprint/class-factor/confidence inputs—not invented universal
booleans. TAE requires its exact eligibility, resident/job fields and repair
provenance. Landuse remains provenance-only. Missing or invalid companions fail
explicitly; renderer and raw-source fallbacks are prohibited. This is only the
P0-B4 compatibility boundary; it does not execute a full allocation run.

## P0-B5 node O/D and routing runtime

P0-B5 consumes only final P0-B4 nodes and P0-B3 integer zone O/D. It uses
deterministic largest-remainder node splits and stable pair matching to retain
every zone pair and every node resident/job marginal exactly. Same-zone and
self-node pairs remain records; self-node routes are zero distance/duration.
OSRM requests use the declared runtime configuration, bounded synchronous
execution, configurable timeout/retry, canonical checkpoint signatures and
atomic resume writes. It records flow-weighted route metrics for P0-B6 but does
not assemble final demand data.

## Game-facing population groups

The Stage 2 point budget limits unique spatial points, not population records.
After a node O/D record has a successful route, the deterministic final writer
splits its flow into same-origin/same-destination population groups. The
recommended writer cap is 200 and the release hard maximum is 400; requests
above 400 fail validation. This sharding neither creates spatial points nor
changes node, zone, or O/D totals.

## City profiles

`cities/<CITY>/commute.json` holds city-specific totals, base-point budget, O/D scope, and zero-zone policy. No `if city == ...` branch is permitted in common behavior.

SEL uses resident/job total `9,854,918` and a 15,000 base-point budget. Its reviewed administrative balancing preserved same-zone support and excluded external flows. TAE uses normalized resident/job total `1,095,792`, a 5,000 base-point budget, and internal/internal KTDB commute seed scope. TAE does not model external gateways or redistribute excluded external flows.

The historical TAE final population-group observation of 220 is INFORMATIONAL. It is neither a Stage 2 cap nor a profile parameter.

## Validation and approval gate

Run `python -m pipeline.stage02_commute.validate --city SEL` (and `TAE`) and the small unit suite. A production candidate additionally needs exact marginal/pair conservation, valid route fields, and no orphan links. Compare it to `reference/<CITY>/stage_baselines/stage02.json` by the stated mode.

Stage 2 approval freezes approved O/D scope, marginals, crosswalk policy, and node-linkage semantics. Changing any of them invalidates downstream Stage 3–5 assumptions.

## Provenance and limitations

The SEL contract was extracted from final representative seed, IPF, integerization, and node-disaggregation summaries. The TAE contract was extracted from the approved G3 policy lock and canonical v0.2.1 configuration. City production routing remains a runtime-gated operation; KWJ is the certified fresh-city source-to-staged-payload example.

## Certified fresh-city runtime contracts

The typed receipt base set is resident grid, employment grid, grid boundary,
administrative boundary, commute O/D, codebook, and Stage 1 building output.
Two conditional spatial receipts extend that base only when declared policy
requires them: `KTDB_ZONE_CENTROID` and `KTDB_ZONE_ALLOCATION_GEOMETRY`.
Multi-member SGIS receipts retain ordered member hashes and reject duplicate
grid keys.

`SOURCE_SCOPE` and `MAP_SCOPE` are distinct. A detailed KTDB zone is not
map-internal merely because it is source scope 1. Map scope uses the best
authoritative evidence in this order: official zone polygon, official zone
centroid, then fail closed. A polygon intersecting the city bbox may retain
observed KTDB support, while only selected in-bbox SGIS grids contribute
resident and employment marginals. Scope-2 aggregate zones remain external.
Exact hierarchy matching is allowed only when declared by the official source
contract; names are never a fallback spatial join.

For a complete official O/D matrix, an explicitly present zero-valued
internal cell is an eligible modeled zero, not automatically a structural
zero. Positive cells remain the primary seed. A tiny declared floor may close
support only for retained internal pairs with positive required marginals;
missing, invalid, excluded, and external pairs remain structural zeros.

The B5 checkpoint is identity-bound to node, O/D, and routing configuration
signatures. Results append to a durable journal, fsync at the declared batch
boundary, and compact deterministically to an atomic full snapshot. Resume
rejects mismatched identity and cannot silently reuse another city’s routes.

## Fresh-city certification workflow

1. Validate Stage 0 config and typed receipts.
2. Run Stage 1 from raw sources; validate its manifest, inventory, and
   allocation companion.
3. Construct Stage 2 runtime, run B2 reconciliation, then B3 balancing and
   B4 node allocation with exact conservation.
4. Build a city-specific OSRM graph from certified OSM lineage using the
   declared profile and buffered extraction convention; record graph hashes.
5. Run B5 with a local runtime endpoint and write only a staged final payload
   until publication is approved.
