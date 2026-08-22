# Stage 02 — Commute

Portable Stage 2 primitives and profile validation. They intentionally do not
read source datasets, build a city demand payload, or call a routing service.
See `docs/02_commute_demand.md` for the approval contract.

P0-B1 adds typed Stage 2 source receipts, profile policy validation, certified
Stage 1 building dependency validation, typed prerequisites, and the future
`run_stage2` / `Stage2Output` interface. Receipts use declared source types and
`${SUBWAY_BUILDER_DATA}` paths; the OSRM endpoint remains runtime-local. No
SGIS/KTDB parsing, demand allocation, routing, or production demand-data writer
is implemented at this contract phase.

P0-B2 supplies typed raw-source adapters and deterministic SGIS grid/admin plus
O/D/codebook reconciliation. They return `Stage2NormalizedSources` for P0-B3;
they preserve raw totals and O/D classifications without scaling, policy
filtering, IPF/RAS, allocation, routing, or final demand-data production.

P0-B3 adds normalized-source-only policy integration: profile-driven marginal
targets, external-flow handling, zero-marginal overrides, seed feasibility,
existing IPF/RAS reuse, and deterministic integerization. It returns
`Stage2BalancedZoneDemand` for P0-B4 and still performs no building allocation,
node generation, point optimization, routing, or demand-data writing.

P0-B4 adds certified Stage 1 FeatureCollection building intake (manifest/city/
SHA checks), separate deterministic resident/job allocation, legacy-backed
same-grid → 250m → grid-centroid fallback metrics, zone-preserving 200m raw
nodes, and profile-budgeted deterministic `sqrt_demand` node clustering. Its
`Stage2DemandNodes` handoff retains integer zone O/D unchanged. It does not
decompose O/D to nodes, call OSRM, route, or write final demand data.
